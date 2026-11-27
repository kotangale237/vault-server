import os
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

import psycopg2
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from vault_review import pipeline, upload_gate
from vault_review.models import AuditLogEntry, DiffRecord, DiffSighting, SyncBatch, Tier, TrackedTable, UserProfile
from vault_review.upload_checks import UploadRejected, inspect_upload

D = DiffRecord
S = SyncBatch

GOOD_DUMP = (
    '--\n-- PostgreSQL database dump\n--\n\nSET statement_timeout = 0;\n'
    'CREATE TABLE public.grades (roll text PRIMARY KEY, marks integer, note text);\n'
    'COPY public.grades (roll, marks, note) FROM stdin;\nA1\t80\t\\N\n\\.\n'
)


def dump_text(rows, extra='', table='grades'):
    body = ''.join(f'{roll}\t{marks}\t\\N\n' for roll, marks in rows)
    return (
        '--\n-- PostgreSQL database dump\n--\n\nSET statement_timeout = 0;\n'
        f'CREATE TABLE public.{table} (roll text PRIMARY KEY, marks integer, note text);\n'
        f'COPY public.{table} (roll, marks, note) FROM stdin;\n{body}\\.\n{extra}'
    )


def upload_file(content, name='dump.sql'):
    if isinstance(content, str):
        content = content.encode('utf-8')
    return SimpleUploadedFile(name, content)


class InspectUploadTests(SimpleTestCase):
    def reject(self, content):
        with self.assertRaises(UploadRejected) as ctx:
            inspect_upload(upload_file(content))
        return str(ctx.exception)

    def test_accepts_a_plain_dump_and_returns_its_fingerprint(self):
        info = inspect_upload(upload_file(GOOD_DUMP))
        self.assertEqual((info.format, info.archive), ('plain', None))
        digest = info.sha256
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, inspect_upload(upload_file(GOOD_DUMP)).sha256)
        self.assertNotEqual(digest, inspect_upload(upload_file(GOOD_DUMP + '-- changed\n')).sha256)

    def test_empty_file(self):
        self.assertIn('empty', self.reject(b''))

    def test_powershell_utf16_file(self):
        self.assertIn('UTF-16', self.reject(GOOD_DUMP.encode('utf-16')))

    def test_gzip_file(self):
        self.assertIn('compressed', self.reject(b'\x1f\x8b\x08\x00' + b'x' * 50))

    def test_zip_or_office_file(self):
        self.assertIn('zip', self.reject(b'PK\x03\x04' + b'x' * 50))

    def test_a_file_that_claims_to_be_an_archive_but_is_not_readable(self):
        # Real archives are accepted (see test_archives.py); this one has the right first bytes and nothing else.
        self.assertIn('archive', self.reject(b'PGDMP\x01\x0e' + b'x' * 50))

    def test_binary_file(self):
        self.assertIn('binary', self.reject(b'abc\x00\x01\x02def' * 20))

    def test_plain_text_that_is_not_a_dump(self):
        self.assertIn('does not look like', self.reject('name,marks\nAsha,80\nRavi,90\n'))

    def test_dump_without_header_but_with_sql_is_accepted(self):
        inspect_upload(upload_file('CREATE TABLE t (a int);\nINSERT INTO t VALUES (1);\n'))


class RestoreErrorTests(SimpleTestCase):
    def test_owner_role_errors_are_harmless(self):
        report = pipeline.classify_restore_errors(
            'psql:d.sql:9: ERROR:  role "fusion_admin" does not exist\n'
            'psql:d.sql:10: ERROR:  unrecognized configuration parameter "transaction_timeout"\n'
        )
        self.assertEqual((report['total'], report['ignored'], report['unexpected_count']), (2, 2, 0))

    def test_other_errors_are_reported(self):
        report = pipeline.classify_restore_errors(
            'psql:d.sql:9: ERROR:  role "x" does not exist\n'
            'psql:d.sql:30: ERROR:  invalid input syntax for type integer: "abc"\n'
            'CONTEXT:  COPY grades, line 2\n'
        )
        self.assertEqual((report['total'], report['unexpected_count']), (2, 1))
        self.assertIn('invalid input syntax', report['unexpected'][0])

    def test_clean_output(self):
        self.assertEqual(pipeline.classify_restore_errors('')['total'], 0)


class UploadApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)
        cls.rev = User.objects.create_user('rev', password='x')
        UserProfile.objects.create(user=cls.rev, full_name='Rev', role=UserProfile.ROLE_REVIEWER)
        cls.aud = User.objects.create_user('aud', password='x')
        UserProfile.objects.create(user=cls.aud, full_name='Aud', role=UserProfile.ROLE_AUDITOR)

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        for patcher in (
            override_settings(MEDIA_ROOT=self.media),
            mock.patch('vault_review.pipeline.baseline_is_empty', return_value=False),
        ):
            patcher.enable() if hasattr(patcher, 'enable') else patcher.start()
            self.addCleanup(patcher.disable if hasattr(patcher, 'disable') else patcher.stop)
        starter = mock.patch('vault_review.pipeline.start_batch_processing')
        self.start = starter.start()
        self.addCleanup(starter.stop)

    def api(self, user=None):
        client = APIClient()
        client.force_authenticate(user or self.admin)
        return client

    def upload(self, content=GOOD_DUMP, user=None, **data):
        return self.api(user).post(
            '/api/sync-batches/upload/', {'file': upload_file(content), **data}, format='multipart',
        )

    def make_batch(self, status, **extra):
        return SyncBatch.objects.create(
            source_filename='old.sql', dump_file='x.sql', uploaded_by=self.admin, status=status, **extra,
        )

    # --- instant checks ---

    def test_good_dump_is_accepted_and_fingerprinted(self):
        res = self.upload(dump_date='2026-11-01')
        self.assertEqual(res.status_code, 201, res.data)
        batch = SyncBatch.objects.get()
        self.assertEqual(len(batch.file_sha256), 64)
        self.assertEqual(batch.dump_date, date(2026, 11, 1))
        self.start.assert_called_once_with(batch.id)

    def test_wrong_files_are_refused_with_a_reason_and_nothing_is_stored(self):
        for content, fragment in (
            (b'', 'empty'),
            (GOOD_DUMP.encode('utf-16'), 'UTF-16'),
            (b'\x1f\x8b\x08' + b'x' * 40, 'compressed'),
            ('a,b\n1,2\n', 'does not look like'),
        ):
            res = self.upload(content)
            self.assertEqual(res.status_code, 400)
            self.assertIn(fragment, res.data['error'])
        self.assertEqual(SyncBatch.objects.count(), 0)
        self.start.assert_not_called()

    def test_bad_or_future_dump_date_is_refused(self):
        self.assertEqual(self.upload(dump_date='yesterday').status_code, 400)
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.assertEqual(self.upload(dump_date=tomorrow).status_code, 400)

    def test_set_baseline_refuses_wrong_files_too(self):
        with mock.patch('vault_review.pipeline.baseline_is_empty', return_value=True):
            res = self.api().post(
                '/api/sync-batches/set_baseline/', {'file': upload_file('a,b\n1,2\n')}, format='multipart',
            )
        self.assertEqual(res.status_code, 400)

    # --- warnings noted at upload time ---

    def test_repeat_file_is_flagged(self):
        self.upload()
        SyncBatch.objects.update(status=S.STATUS_DIFFED)
        self.upload()
        newest = SyncBatch.objects.order_by('-id').first()
        codes = [w['code'] for w in newest.preflight['upload_warnings']]
        self.assertEqual(codes, ['duplicate_file'])

    def test_older_dump_is_flagged(self):
        self.make_batch(S.STATUS_DIFFED, dump_date=date(2026, 11, 10))
        self.upload(content=GOOD_DUMP + '-- other\n', dump_date='2026-11-01')
        newest = SyncBatch.objects.order_by('-id').first()
        self.assertEqual([w['code'] for w in newest.preflight['upload_warnings']], ['older_dump'])

    def test_a_newer_dump_has_no_warnings(self):
        self.make_batch(S.STATUS_DIFFED, dump_date=date(2026, 11, 1))
        self.upload(content=GOOD_DUMP + '-- other\n', dump_date='2026-11-10')
        self.assertEqual(SyncBatch.objects.order_by('-id').first().preflight['upload_warnings'], [])

    # --- where the dump date comes from (the screen no longer asks for it) ---

    def test_a_plain_file_uses_its_own_last_modified_date(self):
        self.assertEqual(self.upload(file_modified='2026-11-01').status_code, 201)
        batch = SyncBatch.objects.get()
        self.assertEqual(batch.dump_date, date(2026, 11, 1))
        self.assertEqual(batch.preflight['source']['date_from'], 'file')

    def test_a_date_that_is_entered_still_wins_over_the_files(self):
        self.upload(dump_date='2026-11-05', file_modified='2026-11-01')
        batch = SyncBatch.objects.get()
        self.assertEqual((batch.dump_date, batch.preflight['source']['date_from']), (date(2026, 11, 5), 'entered'))

    def test_a_file_date_that_is_unusable_is_ignored_not_refused(self):
        in_future = (timezone.localdate() + timedelta(days=3)).isoformat()
        for number, bad in enumerate(('yesterday', in_future, '')):
            res = self.upload(content=GOOD_DUMP + f'-- variant {number}\n', file_modified=bad)
            self.assertEqual(res.status_code, 201, (bad, res.data))
            SyncBatch.objects.update(status=S.STATUS_DIFFED)  # let the next upload start
        self.assertEqual({b.dump_date for b in SyncBatch.objects.all()}, {None})

    def test_no_date_anywhere_is_allowed(self):
        self.assertEqual(self.upload().status_code, 201)
        batch = SyncBatch.objects.get()
        self.assertEqual((batch.dump_date, batch.preflight['source']['date_from']), (None, ''))

    def test_an_old_file_date_triggers_the_older_dump_warning(self):
        self.make_batch(S.STATUS_DIFFED, dump_date=date(2026, 11, 10))
        self.upload(content=GOOD_DUMP + '-- other\n', file_modified='2026-11-01')
        newest = SyncBatch.objects.order_by('-id').first()
        self.assertEqual([w['code'] for w in newest.preflight['upload_warnings']], ['older_dump'])

    # --- one at a time, and stuck uploads ---

    def test_second_upload_is_refused_while_one_is_running(self):
        self.make_batch(S.STATUS_STAGING)
        res = self.upload()
        self.assertEqual(res.status_code, 409)
        self.assertIn('still being processed', res.data['error'])

    def test_upload_is_refused_while_one_waits_for_confirmation(self):
        self.make_batch(S.STATUS_AWAITING)
        res = self.upload()
        self.assertEqual(res.status_code, 409)
        self.assertIn('confirm or discard', res.data['error'].lower())

    def test_an_interrupted_upload_is_cleaned_up_and_does_not_block_forever(self):
        stuck = self.make_batch(S.STATUS_STAGING, staging_db_name='vault_staging_999')
        SyncBatch.objects.filter(pk=stuck.pk).update(uploaded_at=timezone.now() - timedelta(hours=2))
        with mock.patch('vault_review.pipeline.drop_database') as drop:
            res = self.upload()
        self.assertEqual(res.status_code, 201)
        stuck.refresh_from_db()
        self.assertEqual(stuck.status, S.STATUS_FAILED)
        self.assertIn('interrupted', stuck.error_message)
        drop.assert_called_once_with('vault_staging_999')

    def test_a_recent_upload_in_progress_is_left_alone(self):
        recent = self.make_batch(S.STATUS_STAGING)
        self.assertEqual(upload_gate.recover_stuck_batches(), [])
        recent.refresh_from_db()
        self.assertEqual(recent.status, S.STATUS_STAGING)

    # --- confirm / discard / retry ---

    def held(self):
        return self.make_batch(S.STATUS_AWAITING, preflight={'warnings': [{'code': 'tables_missing', 'message': 'x'}]})

    def test_confirm_needs_a_reason_and_restarts_without_the_gate(self):
        batch = self.held()
        url = f'/api/sync-batches/{batch.id}/confirm/'
        self.assertEqual(self.api().post(url, {}).status_code, 400)
        res = self.api().post(url, {'note': 'Fusion was upgraded; expected.'})
        self.assertEqual(res.status_code, 200, res.data)
        batch.refresh_from_db()
        self.assertEqual(batch.status, S.STATUS_PENDING)
        self.start.assert_called_once_with(batch.id, skip_gate=True)
        entry = AuditLogEntry.objects.get(action='batch_confirmed')
        self.assertEqual(entry.details['note'], 'Fusion was upgraded; expected.')
        self.assertEqual(entry.details['warnings'], ['tables_missing'])

    def test_confirm_only_works_on_a_held_upload(self):
        batch = self.make_batch(S.STATUS_DIFFED)
        res = self.api().post(f'/api/sync-batches/{batch.id}/confirm/', {'note': 'because'})
        self.assertEqual(res.status_code, 409)

    def test_discard(self):
        batch = self.held()
        res = self.api().post(f'/api/sync-batches/{batch.id}/discard/', {'note': 'wrong file'})
        self.assertEqual(res.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.status, S.STATUS_DISCARDED)
        self.start.assert_not_called()

    def test_retry_only_failed_uploads(self):
        failed = self.make_batch(S.STATUS_FAILED, error_message='boom')
        res = self.api().post(f'/api/sync-batches/{failed.id}/retry/')
        self.assertEqual(res.status_code, 200, res.data)
        failed.refresh_from_db()
        self.assertEqual((failed.status, failed.error_message), (S.STATUS_PENDING, ''))
        self.start.assert_called_once_with(failed.id)
        done = self.make_batch(S.STATUS_DIFFED)
        self.assertEqual(self.api().post(f'/api/sync-batches/{done.id}/retry/').status_code, 409)

    def test_retry_is_refused_while_another_upload_runs(self):
        failed = self.make_batch(S.STATUS_FAILED)
        self.make_batch(S.STATUS_DIFFING)
        self.assertEqual(self.api().post(f'/api/sync-batches/{failed.id}/retry/').status_code, 409)

    def test_only_admins_can_upload_confirm_discard_retry_or_withdraw(self):
        held, failed, done = self.held(), self.make_batch(S.STATUS_FAILED), self.make_batch(S.STATUS_DIFFED)
        for user in (self.rev, self.aud):
            self.assertEqual(self.upload(user=user).status_code, 403)
            for url in (f'{held.id}/confirm', f'{held.id}/discard', f'{failed.id}/retry', f'{done.id}/withdraw'):
                self.assertEqual(self.api(user).post(f'/api/sync-batches/{url}/', {'note': 'xx yy'}).status_code, 403, url)


class ScratchDatabaseCase(TestCase):
    """Uploads run against real throwaway staging + baseline databases."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.grades = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])

    def setUp(self):
        self.stg_db = f'vault_test_stg_{os.getpid()}'
        self.base_db = f'vault_test_base_{os.getpid()}'
        for name in (self.stg_db, self.base_db):
            pipeline.drop_database(name)
            pipeline.create_staging_database(name)
            self.addCleanup(pipeline.drop_database, name)
        patcher = mock.patch('vault_review.pipeline._baseline_db_name', return_value=self.base_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        for db in (self.stg_db, self.base_db):
            self.sql(db, 'CREATE TABLE grades (roll text PRIMARY KEY, marks integer, note text)')

    def sql(self, db, statement, params=None):
        conn = psycopg2.connect(dbname=db, **pipeline._db_creds())
        try:
            with conn, conn.cursor() as cur:
                cur.execute(statement, params)
        finally:
            conn.close()

    def load(self, db, rows, table='grades'):
        self.sql(db, f'TRUNCATE {table}')
        for roll, marks in rows:
            self.sql(db, f'INSERT INTO {table} VALUES (%s, %s, NULL)', (roll, marks))

    def rows(self, count, marks=80, prefix='R'):
        return [(f'{prefix}{i:03d}', marks) for i in range(count)]

    def run_upload(self, skip_gate=False, restore_report=None, preflight=None):
        """What process_batch does after loading the file: gate, then record the outcome."""
        batch = SyncBatch.objects.create(
            source_filename='dump.sql', dump_file='x.sql', uploaded_by=self.admin, status=S.STATUS_DIFFING,
            preflight=preflight or {},
        )
        creds = pipeline._db_creds()
        stg = psycopg2.connect(dbname=self.stg_db, **creds)
        base = psycopg2.connect(dbname=self.base_db, **creds)
        try:
            result = upload_gate.diff_with_gate(batch, stg, base, self.stg_db, restore_report, skip_gate=skip_gate)
        finally:
            stg.close()
            base.close()
        batch.preflight = result.report
        if result.held:
            batch.status = S.STATUS_AWAITING
        else:
            batch.status = S.STATUS_DIFFED
            batch.diff_summary = result.summary
        batch.save()
        return batch, result

    def pending(self):
        return DiffRecord.objects.filter(status=D.STATUS_PENDING)

    def codes(self, result):
        return [w['code'] for w in result.report['warnings']]


class PreflightGateTests(ScratchDatabaseCase):
    def test_a_normal_upload_goes_straight_through(self):
        self.load(self.base_db, self.rows(30))
        self.load(self.stg_db, self.rows(30))
        batch, result = self.run_upload()
        self.assertFalse(result.held)
        self.assertEqual(result.report['warnings'], [])
        self.assertEqual(batch.status, S.STATUS_DIFFED)

    def test_a_file_with_none_of_the_tracked_tables_is_held(self):
        self.load(self.base_db, self.rows(30))
        self.sql(self.stg_db, 'DROP TABLE grades')
        self.sql(self.stg_db, 'CREATE TABLE unrelated (a text)')
        batch, result = self.run_upload()
        self.assertTrue(result.held)
        self.assertEqual(self.codes(result), ['no_tracked_tables'])
        self.assertEqual(batch.status, S.STATUS_AWAITING)
        self.assertEqual(DiffRecord.objects.count(), 0)

    def test_held_upload_leaves_items_already_waiting_untouched(self):
        self.load(self.base_db, [('A1', 80), ('A2', 90)])
        self.load(self.stg_db, [('A1', 99), ('A2', 90)])
        self.run_upload()
        waiting = self.pending().get()
        self.sql(self.stg_db, 'DROP TABLE grades')  # now someone uploads the wrong file
        _, result = self.run_upload()
        self.assertTrue(result.held)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, D.STATUS_PENDING)
        self.assertEqual(waiting.sightings.count(), 1)

    def test_a_missing_tracked_table_is_held_then_not_repeated(self):
        for db in (self.stg_db, self.base_db):
            self.sql(db, 'CREATE TABLE plain (a text)')
        TrackedTable.objects.create(table_name='plain', tier=self.tier, natural_key_columns=[])
        self.sql(self.stg_db, 'DROP TABLE plain')  # the export left a table out
        _, result = self.run_upload()
        self.assertTrue(result.held)
        self.assertEqual(self.codes(result), ['tables_missing'])
        self.assertEqual(result.report['warnings'][0]['items'], ['plain'])
        self.run_upload(skip_gate=True)  # an admin confirmed it
        _, again = self.run_upload()
        self.assertFalse(again.held)  # permanent, already acknowledged: no new warning

    def test_mostly_missing_rows_are_held(self):
        self.load(self.base_db, self.rows(30))
        self.load(self.stg_db, self.rows(10))
        _, result = self.run_upload()
        self.assertEqual(self.codes(result), ['mostly_missing'])
        self.assertIn('20 of 30', result.report['warnings'][0]['items'][0])

    def test_an_emptied_table_is_called_out(self):
        self.load(self.base_db, self.rows(30))
        _, result = self.run_upload()
        self.assertEqual(self.codes(result), ['mostly_missing'])
        self.assertIn('empty in this file', result.report['warnings'][0]['items'][0])

    def test_many_changed_rows_are_held(self):
        self.load(self.base_db, self.rows(30, marks=80))
        self.load(self.stg_db, self.rows(30, marks=55))
        _, result = self.run_upload()
        self.assertEqual(self.codes(result), ['many_changes'])

    def test_rows_already_decided_do_not_trigger_the_warning_again(self):
        self.load(self.base_db, self.rows(30))
        self.load(self.stg_db, self.rows(15))  # Fusion purged half its rows
        self.run_upload(skip_gate=True)  # an admin confirmed that upload
        self.pending().update(status=D.STATUS_RETAINED)  # and reviewers chose to keep them all
        _, again = self.run_upload()
        self.assertFalse(again.held)
        self.assertEqual(again.summary['known'], 15)

    def test_small_tables_are_not_judged_by_percentages(self):
        self.load(self.base_db, self.rows(5))
        self.load(self.stg_db, self.rows(1))
        self.assertFalse(self.run_upload()[1].held)

    def test_table_structure_change_is_held_then_not_repeated(self):
        self.load(self.base_db, self.rows(3))
        self.load(self.stg_db, self.rows(3))
        self.sql(self.stg_db, 'ALTER TABLE grades ADD COLUMN extra text')
        _, result = self.run_upload()
        self.assertEqual(self.codes(result), ['schema_changed'])
        self.assertIn('+extra', result.report['warnings'][0]['items'][0])
        self.run_upload(skip_gate=True)
        self.assertFalse(self.run_upload()[1].held)

    def test_unexpected_loading_errors_are_held_and_harmless_ones_are_not(self):
        self.load(self.base_db, self.rows(3))
        self.load(self.stg_db, self.rows(3))
        bad = pipeline.classify_restore_errors('psql:d.sql:3: ERROR:  invalid input syntax for type integer: "abc"\n')
        _, held = self.run_upload(restore_report=bad)
        self.assertEqual(self.codes(held), ['restore_errors'])
        fine = pipeline.classify_restore_errors('psql:d.sql:3: ERROR:  role "fusion_admin" does not exist\n')
        _, ok = self.run_upload(restore_report=fine)
        self.assertFalse(ok.held)
        self.assertEqual([i['code'] for i in ok.report['info']], ['harmless_errors'])

    def test_warnings_noted_at_upload_time_hold_the_upload(self):
        self.load(self.base_db, self.rows(3))
        self.load(self.stg_db, self.rows(3))
        note = {'code': 'duplicate_file', 'message': 'This exact file was already uploaded.'}
        _, result = self.run_upload(preflight={'upload_warnings': [note]})
        self.assertEqual(self.codes(result), ['duplicate_file'])

    def test_new_untracked_tables_are_reported_but_do_not_hold(self):
        self.load(self.base_db, self.rows(3))
        self.load(self.stg_db, self.rows(3))
        self.sql(self.stg_db, 'CREATE TABLE brand_new (a text)')
        _, result = self.run_upload()
        self.assertFalse(result.held)
        self.assertEqual(result.report['info'][0]['items'], ['brand_new'])

    def test_confirming_lets_the_same_upload_through(self):
        self.load(self.base_db, self.rows(30))
        self.load(self.stg_db, self.rows(10))
        batch, held = self.run_upload()
        self.assertTrue(held.held)
        self.assertEqual(DiffRecord.objects.count(), 0)
        _, through = self.run_upload(skip_gate=True)
        self.assertFalse(through.held)
        self.assertEqual(self.pending().count(), 20)
        self.assertEqual(through.report['warnings'][0]['code'], 'mostly_missing')  # still recorded


class WithdrawTests(ScratchDatabaseCase):
    def test_withdraw_undoes_a_wrong_upload_completely(self):
        self.load(self.base_db, [('A1', 80), ('A2', 90), ('A3', 70)])
        # Upload 1 (right): one pending item, A1 changed.
        self.load(self.stg_db, [('A1', 99), ('A2', 90), ('A3', 70)])
        first, _ = self.run_upload()
        original = self.pending().get()
        DiffRecord.objects.filter(pk=original.pk).update(status=D.STATUS_PENDING)
        # Upload 2 (wrong file): A1 differently changed, A2 now different too.
        self.load(self.stg_db, [('A1', 11), ('A2', 22), ('A3', 70)])
        second, _ = self.run_upload()
        original.refresh_from_db()
        self.assertEqual((original.status, original.superseded_by_id), (D.STATUS_SUPERSEDED, second.id))
        wrong_items = DiffRecord.objects.filter(batch=second)
        self.assertEqual(wrong_items.count(), 2)
        # A reviewer rejected one of the wrong file's items, so it is "remembered".
        remembered = wrong_items.get(natural_key={'roll': 'A2'})
        remembered.status = D.STATUS_REJECTED_BREACH
        remembered.save()

        details = upload_gate.withdraw_batch(second, self.admin, 'wrong file')

        self.assertEqual(details['removed_from_review'], 2)
        self.assertEqual(details['earlier_items_restored'], 1)
        original.refresh_from_db()
        self.assertEqual((original.status, original.superseded_by_id), (D.STATUS_PENDING, None))
        self.assertFalse(wrong_items.exclude(status=D.STATUS_WITHDRAWN).exists())
        self.assertEqual(DiffSighting.objects.filter(batch=second).count(), 0)
        second.refresh_from_db()
        self.assertEqual(second.status, S.STATUS_WITHDRAWN)
        self.assertTrue(AuditLogEntry.objects.filter(action='batch_withdrawn').exists())

        # The wrong file's "remembered" decision is gone: the same difference shows up as new again.
        self.load(self.stg_db, [('A1', 99), ('A2', 22), ('A3', 70)])
        _, summary = self.run_upload()
        self.assertEqual(summary.summary['known'], 0)

    def test_changes_already_applied_to_the_baseline_are_kept_and_reported(self):
        self.load(self.base_db, [('A1', 80), ('A2', 90)])
        self.load(self.stg_db, [('A1', 99), ('A2', 90)])
        batch, _ = self.run_upload()
        record = self.pending().get()
        record.status = D.STATUS_ACCEPTED
        record.save()
        pipeline.apply_resolution(record)
        details = upload_gate.withdraw_batch(batch, self.admin)
        self.assertEqual((details['removed_from_review'], details['already_applied_and_kept']), (0, 1))
        record.refresh_from_db()
        self.assertEqual(record.status, D.STATUS_ACCEPTED)

    def test_only_the_most_recent_upload_can_be_withdrawn(self):
        self.load(self.base_db, [('A1', 80)])
        self.load(self.stg_db, [('A1', 81)])
        older, _ = self.run_upload()
        self.load(self.stg_db, [('A1', 82)])
        self.run_upload()
        with self.assertRaises(upload_gate.WithdrawError):
            upload_gate.withdraw_batch(older, self.admin)

    def test_only_a_reviewable_upload_can_be_withdrawn(self):
        batch = SyncBatch.objects.create(
            source_filename='d.sql', dump_file='x.sql', uploaded_by=self.admin, status=S.STATUS_AWAITING,
        )
        with self.assertRaises(upload_gate.WithdrawError):
            upload_gate.withdraw_batch(batch, self.admin)

    def test_withdrawing_does_not_change_what_the_known_list_shows(self):
        self.load(self.base_db, [('A1', 80), ('A2', 90)])
        self.load(self.stg_db, [('A2', 90)])  # A1 deleted at Fusion
        self.run_upload()
        record = self.pending().get()
        record.status = D.STATUS_RETAINED
        record.save()
        self.run_upload()  # upload 2: still known
        self.run_upload()  # upload 3: still known
        latest = SyncBatch.objects.order_by('-id').first()
        upload_gate.withdraw_batch(latest, self.admin)
        client = APIClient()
        client.force_authenticate(self.admin)
        res = client.get('/api/diff-records/known/')
        # upload 3 is gone; upload 2 is now the latest, and it did see the difference.
        self.assertEqual([r['id'] for r in res.data['results']], [record.id])
        self.assertEqual(res.data['results'][0]['times_seen'], 2)


class ProcessBatchEndToEndTests(TestCase):
    """Real small dump files pushed through psql, the scratch database and the gate."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        self.settings_override = override_settings(MEDIA_ROOT=self.media)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.base_db = f'vault_test_e2e_base_{os.getpid()}'
        pipeline.drop_database(self.base_db)
        pipeline.create_staging_database(self.base_db)
        self.addCleanup(pipeline.drop_database, self.base_db)
        patcher = mock.patch('vault_review.pipeline._baseline_db_name', return_value=self.base_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        # process_batch closes its database connections when it finishes, which is right for a
        # background thread but would close the connection this test itself is using.
        keep_open = mock.patch('vault_review.pipeline.close_old_connections')
        keep_open.start()
        self.addCleanup(keep_open.stop)
        conn = psycopg2.connect(dbname=self.base_db, **pipeline._db_creds())
        with conn, conn.cursor() as cur:
            cur.execute('CREATE TABLE grades (roll text PRIMARY KEY, marks integer, note text)')
            cur.execute("INSERT INTO grades VALUES ('A1', 80, NULL), ('A2', 90, NULL)")
        conn.close()

    def run_file(self, text):
        batch = SyncBatch.objects.create(
            source_filename='dump.sql', dump_file=upload_file(text), uploaded_by=self.admin,
        )
        pipeline.process_batch(batch.id)
        batch.refresh_from_db()
        return batch

    def staging_exists(self, batch):
        with pipeline._maintenance_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (f'vault_staging_{batch.id}',))
            return cur.fetchone() is not None

    def test_a_clean_dump_goes_to_review(self):
        batch = self.run_file(dump_text([('A1', 80), ('A2', 95)]))
        self.assertEqual(batch.status, S.STATUS_DIFFED, batch.error_message)
        self.assertEqual(batch.diff_summary['new_pending'], 1)
        self.assertEqual(batch.preflight['warnings'], [])
        self.assertFalse(self.staging_exists(batch))

    def test_the_usual_owner_error_is_harmless(self):
        batch = self.run_file(dump_text([('A1', 80), ('A2', 90)], extra='ALTER TABLE public.grades OWNER TO fusion_admin;\n'))
        self.assertEqual(batch.status, S.STATUS_DIFFED, (batch.error_message, batch.preflight))
        self.assertEqual(batch.preflight['restore_errors']['ignored'], 1)

    def test_a_dump_from_some_other_database_is_held(self):
        batch = self.run_file(dump_text([('x', 1)], table='something_else'))
        self.assertEqual(batch.status, S.STATUS_AWAITING)
        self.assertEqual([w['code'] for w in batch.preflight['warnings']], ['no_tracked_tables'])
        self.assertEqual(DiffRecord.objects.count(), 0)
        self.assertFalse(self.staging_exists(batch))

    def test_a_dump_that_lost_data_while_loading_is_held(self):
        text = dump_text([('A1', 80)]).replace('A1\t80', 'A1\tnot-a-number')
        batch = self.run_file(text)
        self.assertEqual(batch.status, S.STATUS_AWAITING)
        self.assertIn('restore_errors', [w['code'] for w in batch.preflight['warnings']])

    def test_a_dump_with_hidden_commands_fails_and_cleans_up(self):
        batch = self.run_file(dump_text([('A1', 80)], extra='\\! echo hacked\n'))
        self.assertEqual(batch.status, S.STATUS_FAILED)
        self.assertIn('backslash', batch.error_message)
        self.assertFalse(self.staging_exists(batch))
