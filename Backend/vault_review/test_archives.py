"""PostgreSQL archives (*.dump, made with pg_dump -Fc / -Ft) as well as plain SQL dumps.

The archives here are real: each is made by pg_dump from a throwaway database, then restored with
pg_restore through the Vault's own code.
"""
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import date, timedelta
from unittest import mock

import psycopg2
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from vault_review import dump_formats, pipeline
from vault_review.models import DiffRecord, SyncBatch, Tier, TrackedTable, UserProfile
from vault_review.upload_checks import UploadRejected, inspect_upload

S = SyncBatch


class ArchiveMaker:
    """Builds real archives from throwaway source databases. Mix into a TestCase."""

    def setUpArchives(self):
        self.archive_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.archive_dir, True)

    def enter(self, context_manager):
        """TestCase.enterContext needs Python 3.11; this project runs on 3.8."""
        value = context_manager.__enter__()
        self.addCleanup(context_manager.__exit__, None, None, None)
        return value

    def make_archive(self, rows, fmt='c', table='grades', source_db=None, extra_tables=()):
        """Create a source database holding `rows` in `table`, dump it with `pg_dump -F<fmt>`, drop it.

        Returns (path, source database name)."""
        name = source_db or f'vault_test_src_{uuid.uuid4().hex[:8]}'
        pipeline.drop_database(name)
        pipeline.create_staging_database(name)
        try:
            conn = psycopg2.connect(dbname=name, **pipeline._db_creds())
            with conn, conn.cursor() as cur:
                for t in (table, *extra_tables):
                    cur.execute(f'CREATE TABLE "{t}" (roll text PRIMARY KEY, marks integer, note text)')
                for roll, marks in rows:
                    cur.execute(f'INSERT INTO "{table}" VALUES (%s, %s, NULL)', (roll, marks))
            conn.close()
            path = os.path.join(self.archive_dir, f'{name}.{"dump" if fmt == "c" else "tar"}')
            creds = pipeline._db_creds()
            subprocess.run(
                ['pg_dump', f'-F{fmt}', '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'],
                 '-d', name, '-f', path],
                env={**os.environ, 'PGPASSWORD': creds['password']}, check=True, capture_output=True,
            )
        finally:
            pipeline.drop_database(name)
        return path, name

    @staticmethod
    def upload_of(path, name=None):
        with open(path, 'rb') as handle:
            return SimpleUploadedFile(name or os.path.basename(path), handle.read())


class FormatDetectionTests(SimpleTestCase):
    def test_formats_are_told_apart_by_contents(self):
        self.assertEqual(dump_formats.detect_format(b'PGDMP\x01\x0e\x00' + b'\x00' * 100), dump_formats.CUSTOM)
        self.assertEqual(dump_formats.detect_format(b'x' * 257 + b'ustar' + b'\x00' * 300), dump_formats.TAR)
        self.assertEqual(dump_formats.detect_format(b'--\n-- PostgreSQL database dump\n--\n'), dump_formats.PLAIN)

    def test_the_file_name_does_not_matter(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, content, expected in (
                ('really_plain.dump', b'-- PostgreSQL database dump\nCREATE TABLE t (a int);\n', dump_formats.PLAIN),
                ('really_archive.sql', b'PGDMP\x01\x0e\x00' + b'\x00' * 50, dump_formats.CUSTOM),
            ):
                path = os.path.join(folder, name)
                with open(path, 'wb') as handle:
                    handle.write(content)
                self.assertEqual(dump_formats.detect_file(path), expected, name)

    LISTING = (
        ';\n; Archive created at 2026-11-26 21:06:37\n;     dbname: fusion_newui_prod\n;     TOC Entries: 2396\n'
        ';     Compression: gzip\n;     Format: CUSTOM\n'
        ';     Dumped from database version: 14.24 (Ubuntu 14.24-0ubuntu0.22.04.1)\n'
        ';     Dumped by pg_dump version: 14.24 (Ubuntu 14.24-0ubuntu0.22.04.1)\n;\n; Selected TOC Entries:\n;\n'
        '215; 1259 16421 TABLE public student_student fusion_admin\n'
        '216; 1259 16430 TABLE public Cpda Application fusion_admin\n'
        '3801; 0 16421 TABLE DATA public student_student fusion_admin\n'
        '217; 1259 16440 TABLE other_schema hidden fusion_admin\n'
        '218; 1259 16450 SEQUENCE public student_student_id_seq fusion_admin\n'
    )

    def test_the_header_and_table_list_are_read(self):
        info = dump_formats.parse_listing(self.LISTING)
        self.assertEqual(info.database, 'fusion_newui_prod')
        self.assertEqual(str(info.created_at), '2026-11-26 21:06:37')
        self.assertEqual(info.toc_entries, 2396)
        self.assertTrue(info.server_version.startswith('14.24'))
        self.assertTrue(info.dump_tool_version.startswith('14.24'))
        self.assertEqual(info.tables, ['student_student', 'Cpda Application'])  # only public tables, no TABLE DATA
        summary = info.as_dict()
        self.assertEqual((summary['database'], summary['created_at'], summary['tables_in_archive']),
                         ('fusion_newui_prod', '2026-11-26 21:06:37', 2))


class ArchiveReadingTests(ArchiveMaker, TestCase):
    def setUp(self):
        self.setUpArchives()

    def test_a_real_archive_is_read(self):
        path, name = self.make_archive([('A1', 80), ('A2', 90)])
        info = dump_formats.list_archive(path)
        self.assertEqual((info.format, info.database, info.tables), ('custom', name, ['grades']))
        self.assertIsNotNone(info.created_at)
        self.assertTrue(info.server_version)

    def test_a_tar_archive_is_read_too(self):
        path, name = self.make_archive([('A1', 80)], fmt='t')
        self.assertEqual(dump_formats.detect_file(path), 'tar')
        self.assertEqual(dump_formats.list_archive(path, 'tar').database, name)

    def test_plain_text_is_not_an_archive(self):
        path = os.path.join(self.archive_dir, 'plain.dump')
        with open(path, 'w') as handle:
            handle.write('-- PostgreSQL database dump\nCREATE TABLE t (a int);\n')
        with self.assertRaisesMessage(dump_formats.ArchiveInvalid, 'not a PostgreSQL archive'):
            dump_formats.list_archive(path)

    def test_garbage_with_the_right_first_bytes_is_refused(self):
        path = os.path.join(self.archive_dir, 'junk.dump')
        with open(path, 'wb') as handle:
            handle.write(b'PGDMP\x01\x0e\x00' + b'junk' * 100)
        with self.assertRaises(dump_formats.ArchiveInvalid):
            dump_formats.list_archive(path)


class ArchiveUploadChecksTests(ArchiveMaker, TestCase):
    def setUp(self):
        self.setUpArchives()

    def test_archives_are_accepted_and_described(self):
        for fmt, label in (('c', 'custom'), ('t', 'tar')):
            path, name = self.make_archive([('A1', 80)], fmt=fmt)
            info = inspect_upload(self.upload_of(path))
            self.assertEqual((info.format, info.archive.database), (label, name))
            self.assertEqual(len(info.sha256), 64)

    def test_the_file_name_is_irrelevant_to_acceptance(self):
        path, name = self.make_archive([('A1', 80)])
        self.assertEqual(inspect_upload(self.upload_of(path, 'whatever.sql')).archive.database, name)

    def test_a_damaged_archive_is_refused_with_a_reason(self):
        with self.assertRaises(UploadRejected) as ctx:
            inspect_upload(SimpleUploadedFile('x.dump', b'PGDMP\x01\x0e\x00' + b'\x00' * 40))
        self.assertIn('archive', str(ctx.exception))


class ArchiveUploadApiTests(ArchiveMaker, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)

    def setUp(self):
        self.setUpArchives()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        self.enter(override_settings(MEDIA_ROOT=self.media))
        self.enter(mock.patch('vault_review.pipeline.baseline_is_empty', return_value=False))
        self.start = self.enter(mock.patch('vault_review.pipeline.start_batch_processing'))

    def post(self, path, **data):
        client = APIClient()
        client.force_authenticate(self.admin)
        return client.post('/api/sync-batches/upload/', {'file': self.upload_of(path), **data}, format='multipart')

    def test_a_dump_file_is_accepted_and_its_own_facts_are_recorded(self):
        path, name = self.make_archive([('A1', 80)])
        res = self.post(path)
        self.assertEqual(res.status_code, 201, res.data)
        batch = SyncBatch.objects.get()
        self.assertEqual(batch.dump_date, date.today())  # taken from inside the archive: no date was typed
        source = batch.preflight['source']
        self.assertEqual((source['format'], source['database']), ('custom', name))
        self.assertEqual(source['date_from'], 'archive')
        self.assertEqual(batch.preflight['upload_warnings'], [])
        self.start.assert_called_once_with(batch.id)

    def test_an_archives_own_date_beats_the_files_last_modified_date(self):
        # A file copied around has a recent last-modified date whatever its contents; the date the
        # archive records about itself is the truth, and the file's date must not cause a warning.
        path, _ = self.make_archive([('A1', 80)])
        copied_long_after = (date.today() - timedelta(days=10)).isoformat()
        self.post(path, file_modified=copied_long_after)
        batch = SyncBatch.objects.get()
        self.assertEqual((batch.dump_date, batch.preflight['source']['date_from']), (date.today(), 'archive'))
        self.assertEqual(batch.preflight['upload_warnings'], [])

    def test_a_typed_date_that_agrees_with_the_archive_is_fine(self):
        path, _ = self.make_archive([('A1', 80)])
        self.post(path, dump_date=date.today().isoformat())
        self.assertEqual(SyncBatch.objects.get().preflight['upload_warnings'], [])

    def test_a_typed_date_that_disagrees_with_the_archive_is_flagged(self):
        path, _ = self.make_archive([('A1', 80)])
        wrong = (date.today() - timedelta(days=10)).isoformat()
        self.post(path, dump_date=wrong)
        batch = SyncBatch.objects.get()
        self.assertEqual([w['code'] for w in batch.preflight['upload_warnings']], ['dump_date_mismatch'])
        self.assertEqual(batch.dump_date.isoformat(), wrong)  # what the person typed wins

    def test_a_damaged_archive_is_refused_and_nothing_is_stored(self):
        junk = os.path.join(self.archive_dir, 'junk.dump')
        with open(junk, 'wb') as handle:
            handle.write(b'PGDMP\x01\x0e\x00' + b'\x00' * 60)
        res = self.post(junk)
        self.assertEqual(res.status_code, 400)
        self.assertIn('archive', res.data['error'])
        self.assertEqual(SyncBatch.objects.count(), 0)
        self.start.assert_not_called()


class ArchiveProcessingTests(ArchiveMaker, TestCase):
    """Whole uploads: archive in, review items (or a held upload) out, through the real loader."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])

    def setUp(self):
        self.setUpArchives()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        self.enter(override_settings(MEDIA_ROOT=self.media))
        self.base_db = f'vault_test_arcbase_{os.getpid()}'
        pipeline.drop_database(self.base_db)
        pipeline.create_staging_database(self.base_db)
        self.addCleanup(pipeline.drop_database, self.base_db)
        self.enter(mock.patch('vault_review.pipeline._baseline_db_name', return_value=self.base_db))
        self.enter(mock.patch('vault_review.pipeline.close_old_connections'))
        conn = psycopg2.connect(dbname=self.base_db, **pipeline._db_creds())
        with conn, conn.cursor() as cur:
            cur.execute('CREATE TABLE grades (roll text PRIMARY KEY, marks integer, note text)')
            cur.execute("INSERT INTO grades VALUES ('A1', 80, NULL), ('A2', 90, NULL)")
        conn.close()

    def process(self, path, filename=None):
        with open(path, 'rb') as handle:
            batch = SyncBatch.objects.create(
                source_filename=filename or os.path.basename(path), dump_file=SimpleUploadedFile('d.dump', handle.read()),
                uploaded_by=self.admin,
            )
        info = inspect_upload(self.upload_of(path))
        batch.preflight = {'upload_warnings': [], 'source': info.archive.as_dict()}
        batch.save()
        pipeline.process_batch(batch.id)
        batch.refresh_from_db()
        return batch

    def staging_exists(self, batch):
        with pipeline._maintenance_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (f'vault_staging_{batch.id}',))
            return cur.fetchone() is not None

    def test_a_dump_file_goes_to_review(self):
        path, _ = self.make_archive([('A1', 80), ('A2', 95)])  # A2 changed
        batch = self.process(path)
        self.assertEqual(batch.status, S.STATUS_DIFFED, (batch.error_message, batch.preflight))
        self.assertEqual(batch.diff_summary['new_pending'], 1)
        record = DiffRecord.objects.get()
        self.assertEqual((record.change_type, record.new_value['marks']), ('conflict', 95))
        self.assertEqual(batch.preflight['warnings'], [])
        self.assertEqual(batch.preflight['source']['format'], 'custom')
        self.assertFalse(self.staging_exists(batch))

    def test_a_tar_archive_works_the_same_way(self):
        path, _ = self.make_archive([('A1', 80), ('A2', 95)], fmt='t')
        batch = self.process(path)
        self.assertEqual(batch.status, S.STATUS_DIFFED, batch.error_message)
        self.assertEqual(batch.diff_summary['new_pending'], 1)

    def test_an_archive_without_any_tracked_table_is_held(self):
        path, _ = self.make_archive([('x', 1)], table='something_else')
        batch = self.process(path)
        self.assertEqual(batch.status, S.STATUS_AWAITING)
        self.assertEqual([w['code'] for w in batch.preflight['warnings']], ['no_tracked_tables'])
        self.assertEqual(DiffRecord.objects.count(), 0)
        self.assertFalse(self.staging_exists(batch))

    def test_an_archive_from_a_different_database_than_last_time_is_held(self):
        first, _ = self.make_archive([('A1', 80), ('A2', 90)], source_db='vault_test_src_fusion_a')
        self.assertEqual(self.process(first).status, S.STATUS_DIFFED)
        second, _ = self.make_archive([('A1', 80), ('A2', 91)], source_db='vault_test_src_some_other')
        batch = self.process(second)
        self.assertEqual(batch.status, S.STATUS_AWAITING)
        codes = [w['code'] for w in batch.preflight['warnings']]
        self.assertEqual(codes, ['different_database'])
        self.assertIn('vault_test_src_fusion_a', batch.preflight['warnings'][0]['message'])

    def test_the_same_database_again_is_not_flagged(self):
        first, _ = self.make_archive([('A1', 80), ('A2', 90)], source_db='vault_test_src_fusion_same')
        self.process(first)
        second, _ = self.make_archive([('A1', 80), ('A2', 91)], source_db='vault_test_src_fusion_same')
        self.assertEqual(self.process(second).status, S.STATUS_DIFFED)

    def test_errors_while_restoring_hold_the_upload_instead_of_failing_silently(self):
        # Restore the same archive into a database that already has its tables: pg_restore reports
        # errors but carries on (exit code 1, "errors ignored on restore"), which must be reported.
        path, _ = self.make_archive([('A1', 80)])
        target = f'vault_test_twice_{os.getpid()}'
        pipeline.drop_database(target)
        pipeline.create_staging_database(target)
        self.addCleanup(pipeline.drop_database, target)
        self.assertEqual(pipeline.restore_dump(target, path)['unexpected_count'], 0)
        again = pipeline.restore_dump(target, path)
        self.assertGreater(again['unexpected_count'], 0)
        self.assertTrue(any('already exists' in line for line in again['unexpected']))

    def test_a_truncated_archive_does_not_slip_through_as_clean(self):
        path, _ = self.make_archive([('A%03d' % i, i) for i in range(200)])
        cut = os.path.join(self.archive_dir, 'cut.dump')
        with open(path, 'rb') as src, open(cut, 'wb') as dst:
            dst.write(src.read(os.path.getsize(path) // 2))
        # A cut-off file may be refused at once or fail while loading; either way it is not "diffed".
        try:
            batch = self.process(cut)
        except UploadRejected:
            return
        self.assertIn(batch.status, (S.STATUS_FAILED, S.STATUS_AWAITING))

    def test_an_archive_can_seed_the_baseline(self):
        with pipeline._maintenance_connection() as conn, conn.cursor() as cur:
            pass  # (the baseline database already exists; start it empty again)
        conn = psycopg2.connect(dbname=self.base_db, **pipeline._db_creds())
        with conn, conn.cursor() as cur:
            cur.execute('DROP TABLE grades')
        conn.close()
        path, _ = self.make_archive([('A1', 80), ('A2', 90), ('A3', 70)])
        with open(path, 'rb') as handle:
            batch = SyncBatch.objects.create(
                batch_type=S.TYPE_SEED_BASELINE, source_filename='first.dump',
                dump_file=SimpleUploadedFile('first.dump', handle.read()), uploaded_by=self.admin,
            )
        pipeline.seed_baseline(batch.id)
        batch.refresh_from_db()
        self.assertEqual(batch.status, S.STATUS_SEEDED, batch.error_message)
        conn = psycopg2.connect(dbname=self.base_db, **pipeline._db_creds())
        with conn, conn.cursor() as cur:
            cur.execute('SELECT count(*) FROM grades')
            self.assertEqual(cur.fetchone()[0], 3)
        conn.close()
