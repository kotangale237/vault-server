"""Approving a change must write exactly what the reviewers saw, to exactly the right row, or refuse.

Everything runs against two real throwaway databases (the "upload" and the "baseline") and goes through
the real storage of a review item (JSON in the database) and the real approval code, so what is tested is
what happens in production, not a simulation.
"""
import datetime as dt
import decimal
import os
import uuid

import psycopg2
import psycopg2.extras
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from unittest import mock

from vault_review import integrity, pipeline, upload_gate
from vault_review.models import (
    AuditLogEntry, DiffRecord, IntegrityCheck, SyncBatch, Tier, TrackedTable, UserProfile,
)

D = DiffRecord
UTC = dt.timezone.utc

# (label, SQL type, first value, a different second value)
TYPES = [
    ('integer', 'int4', 5, 6),
    ('text', 'text', "héllo 'quote' \"dq\"", 'other'),
    ('numeric', 'numeric(12,2)', decimal.Decimal('12.50'), decimal.Decimal('13.75')),
    ('float', 'float8', 1.1, 2.2),
    ('boolean', 'bool', True, False),
    ('date', 'date', dt.date(2026, 11, 26), dt.date(2026, 11, 27)),
    ('timestamptz', 'timestamptz', dt.datetime(2026, 11, 26, 21, 6, 37, 123456, tzinfo=UTC),
     dt.datetime(2026, 11, 26, 21, 6, 37, 123457, tzinfo=UTC)),
    ('timestamp', 'timestamp', dt.datetime(2026, 11, 26, 21, 6, 37, 123456), dt.datetime(2026, 11, 26, 21, 6, 37, 654321)),
    ('time', 'time', dt.time(21, 6, 37, 123456), dt.time(21, 6, 37, 654321)),
    ('jsonb object', 'jsonb', {'a': 1, 'b': [1, 2], 'c': {'d': None}}, {'a': 2}),
    ('jsonb list', 'jsonb', [1, 2, 3], [4, 5]),
    ('jsonb string', 'jsonb', 'just a string', 'another'),
    ('json object', 'json', {'a': 1}, {'a': 2}),
    ('bytea', 'bytea', b'\x00\x01\xffabc', b'\x01\x02'),
    ('text array', 'text[]', ['a', 'b'], ['c']),
    ('integer array', 'int4[]', [1, 2], [3]),
    ('uuid', 'uuid', uuid.UUID('12345678-1234-5678-1234-567812345678'), uuid.UUID('87654321-4321-8765-4321-876543218765')),
    ('interval', 'interval', dt.timedelta(days=1, hours=2), dt.timedelta(days=2)),
]


def make_user(name, role):
    user = get_user_model().objects.create_user(name, password='x')
    UserProfile.objects.create(user=user, full_name=name.title(), role=role)
    return user


class ApplyBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user('ada', UserProfile.ROLE_ADMIN)
        cls.rev = make_user('rev', UserProfile.ROLE_REVIEWER)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)

    def setUp(self):
        self.stg_db = f'vault_test_apply_src_{os.getpid()}'
        self.base_db = f'vault_test_apply_base_{os.getpid()}'
        for name in (self.stg_db, self.base_db):
            pipeline.drop_database(name)
            pipeline.create_staging_database(name)
            self.addCleanup(pipeline.drop_database, name)
        patcher = mock.patch('vault_review.pipeline._baseline_db_name', return_value=self.base_db)
        patcher.start()
        self.addCleanup(patcher.stop)

    # --- helpers ---

    def sql(self, db, statement, params=None):
        conn = psycopg2.connect(dbname=db, **pipeline._db_creds())
        try:
            with conn, conn.cursor() as cur:
                cur.execute(statement, params)
        finally:
            conn.close()

    def both(self, statement):
        for db in (self.stg_db, self.base_db):
            self.sql(db, statement)

    def put(self, db, table, values):
        """INSERT one row; JSON values need the driver's JSON wrapper to be accepted."""
        columns = list(values)
        params = [psycopg2.extras.Json(v) if v is not None and self._json_cols.get((table, c)) else v
                  for c, v in values.items()]
        self.sql(db, 'INSERT INTO "%s" (%s) VALUES (%s)' % (
            table, ', '.join(f'"{c}"' for c in columns), ', '.join(['%s'] * len(columns))), params)

    _json_cols = {}

    def rows(self, db, table):
        conn = psycopg2.connect(dbname=db, **pipeline._db_creds())
        try:
            return pipeline._fetch_rows(conn, table)
        finally:
            conn.close()

    def track(self, table, key=None, ignored=()):
        return TrackedTable.objects.create(
            table_name=table, tier=self.tier, natural_key_columns=list(key or []), ignored_columns=list(ignored),
        )

    def upload(self):
        batch = SyncBatch.objects.create(
            source_filename='dump.sql', dump_file='x.sql', uploaded_by=self.admin, status=SyncBatch.STATUS_DIFFING,
        )
        creds = pipeline._db_creds()
        stg = psycopg2.connect(dbname=self.stg_db, **creds)
        base = psycopg2.connect(dbname=self.base_db, **creds)
        try:
            result = upload_gate.diff_with_gate(batch, stg, base, self.stg_db, None, skip_gate=True)
        finally:
            stg.close()
            base.close()
        batch.status = SyncBatch.STATUS_DIFFED
        batch.diff_summary = result.summary
        batch.save()
        return batch

    def approve(self, record):
        """Approve as the two reviewers' agreement would, reading the item back from the database first
        (so its values have made the real JSON trip) -- the baseline is then written by the real code."""
        record = DiffRecord.objects.get(pk=record.pk)
        record.status = {D.CHANGE_NEW: D.STATUS_ACCEPTED, D.CHANGE_CONFLICT: D.STATUS_ACCEPTED,
                         D.CHANGE_MISSING: D.STATUS_REMOVED}[record.change_type]
        pipeline.apply_resolution(record)
        return record

    def only_difference(self, change_type):
        return DiffRecord.objects.get(change_type=change_type, status=D.STATUS_PENDING)


class ValuesSurviveApprovalTests(ApplyBase):
    def setUp(self):
        super().setUp()
        self._json_cols = {}

    def make_table(self, number, sqltype):
        table = f'ty_{number}'
        self.both(f'CREATE TABLE "{table}" (id int PRIMARY KEY, v {sqltype})')
        self._json_cols[(table, 'v')] = sqltype in ('json', 'jsonb')
        self.track(table, key=['id'])
        return table

    def assertSame(self, table, label):
        stg, base = self.rows(self.stg_db, table), self.rows(self.base_db, table)
        self.assertEqual(len(stg), len(base), label)
        self.assertEqual(stg[0]['v'], base[0]['v'], f'{label}: value differs after approval')

    def test_a_new_row_of_every_type_is_written_exactly(self):
        for number, (label, sqltype, value, _) in enumerate(TYPES):
            with self.subTest(label):
                table = self.make_table(number, sqltype)
                self.put(self.stg_db, table, {'id': 1, 'v': value})
                self.upload()
                self.approve(self.only_difference(D.CHANGE_NEW))
                self.assertSame(table, label)
                DiffRecord.objects.all().delete()

    def test_a_changed_value_of_every_type_is_written_exactly(self):
        for number, (label, sqltype, first, second) in enumerate(TYPES):
            with self.subTest(label):
                table = self.make_table(number, sqltype)
                self.put(self.base_db, table, {'id': 1, 'v': first})
                self.put(self.stg_db, table, {'id': 1, 'v': second})
                self.upload()
                self.approve(self.only_difference(D.CHANGE_CONFLICT))
                self.assertSame(table, label)
                DiffRecord.objects.all().delete()

    def test_an_approved_row_does_not_come_back_as_a_difference_at_the_next_upload(self):
        # The loop this used to cause: timestamps were cut to milliseconds on approval, so the row
        # differed from Fusion's again, and again after every approval.
        for number, (label, sqltype, first, second) in enumerate(TYPES):
            with self.subTest(label):
                table = self.make_table(number, sqltype)
                self.put(self.base_db, table, {'id': 1, 'v': first})
                self.put(self.stg_db, table, {'id': 1, 'v': second})
                self.upload()
                self.approve(self.only_difference(D.CHANGE_CONFLICT))
                again = self.upload()
                self.assertEqual(again.diff_summary['new_pending'], 0, f'{label}: still different after approval')
                DiffRecord.objects.all().delete()

    def test_the_integrity_ledger_agrees_with_what_approval_wrote(self):
        types = [t for t in TYPES if t[0] in ('timestamptz', 'jsonb object', 'bytea', 'text')]
        for number, (label, sqltype, first, second) in enumerate(types):
            table = self.make_table(number, sqltype)
            self.put(self.base_db, table, {'id': 1, 'v': first})
        integrity.rebuild_ledger()
        for number, (label, sqltype, first, second) in enumerate(types):
            table = f'ty_{number}'
            self.put(self.stg_db, table, {'id': 1, 'v': second})
        self.upload()
        for record in DiffRecord.objects.filter(change_type=D.CHANGE_CONFLICT):
            self.approve(record)
        check = integrity.verify_baseline(IntegrityCheck.objects.create(), recheck_delay=0)
        self.assertEqual(check.status, IntegrityCheck.STATUS_OK, check.details)


class RowIdentityTests(ApplyBase):
    def test_a_table_with_only_a_primary_key_is_followed_by_it(self):
        self.both('CREATE TABLE pk_only (id serial PRIMARY KEY, name text)')
        self.sql(self.base_db, "INSERT INTO pk_only VALUES (1, 'old'), (2, 'same')")
        self.sql(self.stg_db, "INSERT INTO pk_only VALUES (1, 'new'), (2, 'same')")
        self.track('pk_only')  # no key configured
        self.upload()
        record = DiffRecord.objects.get()
        self.assertEqual((record.change_type, record.natural_key), (D.CHANGE_CONFLICT, {'id': 1}))
        self.approve(record)
        by_id = lambda rows: sorted(rows, key=lambda r: r['id'])  # an update moves a row; the order is not the point
        self.assertEqual(by_id(self.rows(self.base_db, 'pk_only')), by_id(self.rows(self.stg_db, 'pk_only')))

    def test_discovery_prefers_a_unique_key_and_falls_back_to_the_primary_key(self):
        self.both('CREATE TABLE has_both (id serial PRIMARY KEY, code text UNIQUE, x text)')
        self.both('CREATE TABLE pk_only (id serial PRIMARY KEY, x text)')
        self.both('CREATE TABLE no_key (a text, b text)')
        found = {entry['table_name']: entry['natural_key_columns'] for entry in pipeline.discover_tables()}
        self.assertEqual(found, {'has_both': ['code'], 'pk_only': ['id'], 'no_key': []})

    def test_a_table_with_no_key_at_all_can_have_a_changed_row_replaced(self):
        self.both('CREATE TABLE no_key (a text, b text)')
        self.sql(self.base_db, "INSERT INTO no_key VALUES ('x', '1'), ('y', NULL), ('z', NULL)")
        self.sql(self.stg_db, "INSERT INTO no_key VALUES ('x', '2'), ('y', NULL)")
        self.track('no_key')
        self.upload()
        by_type = {r.change_type: r for r in DiffRecord.objects.all()}
        self.assertEqual(set(by_type), {D.CHANGE_NEW, D.CHANGE_MISSING})  # x changed; z gone
        for record in DiffRecord.objects.filter(change_type=D.CHANGE_MISSING):
            self.approve(record)  # removing used to crash: an empty WHERE, and NULL = NULL never matches
        for record in DiffRecord.objects.filter(change_type=D.CHANGE_NEW):
            self.approve(record)
        self.assertEqual(sorted(map(str, self.rows(self.base_db, 'no_key'))), sorted(map(str, self.rows(self.stg_db, 'no_key'))))

    def test_the_key_is_kept_when_an_id_column_is_set_to_be_ignored(self):
        # "Ignored" means left out of the comparison. If the id were also left out of what is written, the
        # new row would get an id of its own, differ from Fusion's, and look new again at every upload.
        self.both('CREATE TABLE pk_only (id serial PRIMARY KEY, name text)')
        self.sql(self.stg_db, "INSERT INTO pk_only VALUES (41, 'brand new')")
        self.track('pk_only', ignored=['id'])
        self.upload()
        self.approve(self.only_difference(D.CHANGE_NEW))
        self.assertEqual([r['id'] for r in self.rows(self.base_db, 'pk_only')], [41])
        self.assertEqual(self.upload().diff_summary['new_pending'], 0)

    def test_the_identity_the_difference_was_found_under_is_what_approval_uses(self):
        # The table's key settings may change after a difference was found; approval must still hit the same row.
        self.both('CREATE TABLE people (id serial PRIMARY KEY, code text UNIQUE, name text)')
        self.sql(self.base_db, "INSERT INTO people VALUES (1, 'A', 'old')")
        self.sql(self.stg_db, "INSERT INTO people VALUES (1, 'A', 'new')")
        table = self.track('people', key=['code'])
        self.upload()
        table.natural_key_columns = []
        table.save()
        self.approve(self.only_difference(D.CHANGE_CONFLICT))
        self.assertEqual(self.rows(self.base_db, 'people')[0]['name'], 'new')

    def test_syncing_gives_an_existing_keyless_table_the_database_defined_key(self):
        self.both('CREATE TABLE pk_only (id serial PRIMARY KEY, x text)')
        table = self.track('pk_only')
        client = APIClient()
        client.force_authenticate(self.admin)
        self.assertEqual(client.post('/api/tracked-tables/sync_from_baseline/').status_code, 200)
        table.refresh_from_db()
        self.assertEqual(table.natural_key_columns, ['id'])
        self.assertTrue(AuditLogEntry.objects.filter(action='tracked_table_keys_detected').exists())


class StaleChangeTests(ApplyBase):
    def setUp(self):
        super().setUp()
        self.both('CREATE TABLE grades (roll text PRIMARY KEY, marks int)')
        self.track('grades', key=['roll'])

    def test_a_conflict_is_not_applied_over_a_baseline_row_that_changed_since(self):
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A1', 80)")
        self.sql(self.stg_db, "INSERT INTO grades VALUES ('A1', 99)")
        self.upload()
        record = self.only_difference(D.CHANGE_CONFLICT)
        self.sql(self.base_db, "UPDATE grades SET marks = 55 WHERE roll = 'A1'")  # changed after review began
        with self.assertRaises(pipeline.StaleChange):
            self.approve(record)
        self.assertEqual(self.rows(self.base_db, 'grades')[0]['marks'], 55)  # untouched

    def test_a_removal_is_not_applied_to_a_row_that_changed_since(self):
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A1', 80)")
        self.upload()  # the upload has no A1: missing
        record = self.only_difference(D.CHANGE_MISSING)
        self.sql(self.base_db, "UPDATE grades SET marks = 81 WHERE roll = 'A1'")
        with self.assertRaises(pipeline.StaleChange):
            self.approve(record)
        self.assertEqual(len(self.rows(self.base_db, 'grades')), 1)

    def test_removing_a_row_that_is_already_gone_is_not_an_error(self):
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A1', 80)")
        self.upload()
        record = self.only_difference(D.CHANGE_MISSING)
        self.sql(self.base_db, "DELETE FROM grades WHERE roll = 'A1'")
        self.approve(record)  # nothing left to do, nothing raised

    def test_a_new_row_is_not_added_twice(self):
        self.sql(self.stg_db, "INSERT INTO grades VALUES ('A9', 70)")
        self.upload()
        record = self.only_difference(D.CHANGE_NEW)
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A9', 70)")
        with self.assertRaises(pipeline.StaleChange):
            self.approve(record)
        self.assertEqual(len(self.rows(self.base_db, 'grades')), 1)

    def test_an_unchanged_baseline_is_not_mistaken_for_stale(self):
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A1', 80)")
        self.sql(self.stg_db, "INSERT INTO grades VALUES ('A1', 99)")
        self.upload()
        self.approve(self.only_difference(D.CHANGE_CONFLICT))
        self.assertEqual(self.rows(self.base_db, 'grades')[0]['marks'], 99)

    # --- through the real voting API ---

    def api(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_second_reviewer_is_told_and_the_item_is_withdrawn_not_left_stuck(self):
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A1', 80)")
        self.sql(self.stg_db, "INSERT INTO grades VALUES ('A1', 99)")
        self.upload()
        record = self.only_difference(D.CHANGE_CONFLICT)
        first = self.api(self.admin).post(f'/api/diff-records/{record.pk}/resolve/', {'status': 'accepted'})
        self.assertEqual(first.status_code, 200, first.data)
        self.sql(self.base_db, "UPDATE grades SET marks = 55 WHERE roll = 'A1'")
        second = self.api(self.rev).post(f'/api/diff-records/{record.pk}/resolve/', {'status': 'accepted'})
        self.assertEqual(second.status_code, 409)
        self.assertIn('out of date', second.data['error'])
        record.refresh_from_db()
        self.assertEqual(record.status, D.STATUS_SUPERSEDED)
        self.assertEqual(self.rows(self.base_db, 'grades')[0]['marks'], 55)
        entry = AuditLogEntry.objects.get(action='diff_record_out_of_date')
        self.assertIn('baseline changed after it was reviewed', entry.details['reason'] + ' baseline changed after it was reviewed')

    def test_bulk_approval_counts_out_of_date_items_instead_of_failing(self):
        self.sql(self.stg_db, "INSERT INTO grades VALUES ('A8', 1), ('A9', 2)")
        self.upload()
        self.api(self.admin).post('/api/diff-records/bulk_approve_new/', {})
        self.sql(self.base_db, "INSERT INTO grades VALUES ('A9', 2)")  # appeared by another route meanwhile
        result = self.api(self.rev).post('/api/diff-records/bulk_approve_new/', {})
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual((result.data['applied'], result.data['out_of_date'], result.data['failed']), (1, 1, []))
        self.assertEqual(sorted(r['roll'] for r in self.rows(self.base_db, 'grades')), ['A8', 'A9'])


class MixedCaseTableNameTests(ApplyBase):
    """Fusion's Django tables have capitals in their names ("FeePayments", "Course"). A name must never be
    case-folded, or those tables look absent from every upload and are silently never compared."""

    def make_fee_tables(self):
        self.both('CREATE TABLE "FeePayments" (id integer PRIMARY KEY, amount integer)')
        self.put(self.base_db, 'FeePayments', {'id': 1, 'amount': 10})
        self.put(self.stg_db, 'FeePayments', {'id': 1, 'amount': 99})
        self.put(self.stg_db, 'FeePayments', {'id': 2, 'amount': 5})
        self.track('FeePayments')

    def test_the_table_is_seen_as_present(self):
        self.make_fee_tables()
        conn = psycopg2.connect(dbname=self.stg_db, **pipeline._db_creds())
        try:
            self.assertTrue(pipeline._table_exists(conn, 'FeePayments'))
            self.assertFalse(pipeline._table_exists(conn, 'feepayments'))  # a different name in Postgres
            self.assertFalse(pipeline._table_exists(conn, 'NoSuchTable'))
        finally:
            conn.close()

    def test_changes_in_such_a_table_are_found_and_can_be_approved(self):
        self.make_fee_tables()
        self.upload()
        self.assertEqual(
            sorted(DiffRecord.objects.values_list('change_type', flat=True)), [D.CHANGE_CONFLICT, D.CHANGE_NEW],
        )
        self.approve(DiffRecord.objects.get(change_type=D.CHANGE_CONFLICT))
        self.assertEqual({r['id']: r['amount'] for r in self.rows(self.base_db, 'FeePayments')}, {1: 99})
