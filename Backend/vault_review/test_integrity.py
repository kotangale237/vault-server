import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from vault_review import integrity, pipeline
from vault_review.integrity import row_digest
from vault_review.models import (
    AuditLogEntry, DiffRecord, IntegrityCheck, SyncBatch, Tier, TrackedTable, UserProfile,
)


class RowDigestTests(SimpleTestCase):
    def test_ignores_null_columns_and_key_order(self):
        self.assertEqual(row_digest('t', {'a': 1, 'b': 2, 'c': None}), row_digest('t', {'b': 2, 'a': 1}))

    def test_changes_with_value_and_table(self):
        self.assertNotEqual(row_digest('t', {'a': 1}), row_digest('t', {'a': 2}))
        self.assertNotEqual(row_digest('t', {'a': 1}), row_digest('u', {'a': 1}))

    def test_depends_on_secret_key(self):
        before = row_digest('t', {'a': 1})
        with self.settings(INTEGRITY_KEY='some-other-key'):
            self.assertNotEqual(before, row_digest('t', {'a': 1}))


class IntegrityLedgerTests(TestCase):
    """Run against a real throwaway Postgres database standing in for the baseline."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('integrity-admin', password='x')
        UserProfile.objects.create(user=cls.user, full_name='Integrity Admin', role=UserProfile.ROLE_ADMIN)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.table = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])
        cls.batch = SyncBatch.objects.create(
            source_filename='d.sql', dump_file='sync_uploads/d.sql', uploaded_by=cls.user,
        )

    def setUp(self):
        self.db_name = f'vault_test_baseline_{os.getpid()}'
        pipeline.drop_database(self.db_name)
        pipeline.create_staging_database(self.db_name)
        self.addCleanup(pipeline.drop_database, self.db_name)
        patcher = mock.patch('vault_review.pipeline._baseline_db_name', return_value=self.db_name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sql(
            "CREATE TABLE grades (roll text PRIMARY KEY, marks integer, note text);"
            "INSERT INTO grades VALUES ('A1', 80, NULL), ('A2', 90, 'ok'), ('A3', 70, NULL);"
            "CREATE TABLE plain (a text);"
            "INSERT INTO plain VALUES ('x'), ('x'), ('y');"
        )

    def sql(self, statement):
        with pipeline.baseline_connection() as conn, conn.cursor() as cur:
            cur.execute(statement)

    def verify(self):
        return integrity.verify_baseline(IntegrityCheck.objects.create(), recheck_delay=0)

    def initialised(self):
        integrity.rebuild_ledger()

    def diff(self, change_type, status, key, new_value=None):
        return DiffRecord.objects.create(
            batch=self.batch, tracked_table=self.table, tier_at_diff_time=self.tier.name,
            natural_key={'roll': key}, change_type=change_type, new_value=new_value, status=status,
        )

    # --- detecting changes the Vault didn't make ---

    def test_untouched_baseline_verifies_ok(self):
        self.initialised()
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_OK, check.details)
        self.assertEqual(check.rows_checked, 6)

    def test_no_ledger_is_an_error_not_a_pass(self):
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_ERROR)

    def test_edited_row_is_detected(self):
        self.initialised()
        self.sql("UPDATE grades SET marks = 99 WHERE roll = 'A1'")
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_TAMPERED)
        (problem,) = check.details['tables_with_differences']
        self.assertEqual(problem['table'], 'grades')
        self.assertEqual((problem['unexpected_rows'], problem['missing_rows']), (1, 1))
        self.assertEqual(problem['unexpected_samples'][0]['marks'], 99)

    def test_injected_row_is_detected(self):
        self.initialised()
        self.sql("INSERT INTO grades VALUES ('A9', 100, 'planted')")
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_TAMPERED)
        self.assertEqual(check.details['tables_with_differences'][0]['unexpected_rows'], 1)

    def test_deleted_row_is_detected(self):
        self.initialised()
        self.sql("DELETE FROM grades WHERE roll = 'A2'")
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_TAMPERED)
        self.assertEqual(check.details['tables_with_differences'][0]['missing_rows'], 1)

    def test_dropped_table_is_detected(self):
        self.initialised()
        self.sql('DROP TABLE plain')
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_TAMPERED)
        self.assertEqual(check.details['tables_missing_from_baseline'], ['plain'])

    def test_duplicate_rows_in_keyless_table_are_counted(self):
        self.initialised()
        self.sql("DELETE FROM plain WHERE ctid = (SELECT ctid FROM plain WHERE a = 'x' LIMIT 1)")
        check = self.verify()
        self.assertEqual(check.status, IntegrityCheck.STATUS_TAMPERED)
        self.assertEqual(check.details['tables_with_differences'][0]['missing_rows'], 1)

    def test_adding_a_column_is_not_tampering(self):
        self.initialised()
        self.sql('ALTER TABLE grades ADD COLUMN extra text')
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_OK)

    def test_tampering_is_written_to_the_audit_log(self):
        self.initialised()
        self.sql('UPDATE grades SET marks = 1')
        self.verify()
        self.assertTrue(AuditLogEntry.objects.filter(action='integrity_check_tampered').exists())

    # --- the Vault's own approved writes must NOT look like tampering ---

    def test_approved_new_row_keeps_ledger_consistent(self):
        self.initialised()
        record = self.diff(DiffRecord.CHANGE_NEW, DiffRecord.STATUS_ACCEPTED, 'A4', {'roll': 'A4', 'marks': 55, 'note': None})
        pipeline.apply_resolution(record)
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_OK)

    def test_approved_conflict_keeps_ledger_consistent(self):
        self.initialised()
        record = self.diff(
            DiffRecord.CHANGE_CONFLICT, DiffRecord.STATUS_ACCEPTED, 'A1', {'roll': 'A1', 'marks': 85, 'note': 'regraded'},
        )
        pipeline.apply_resolution(record)
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_OK)

    def test_approved_removal_keeps_ledger_consistent(self):
        self.initialised()
        pipeline.apply_resolution(self.diff(DiffRecord.CHANGE_MISSING, DiffRecord.STATUS_REMOVED, 'A3'))
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_OK)

    def test_unapproved_change_after_approved_ones_is_still_caught(self):
        self.initialised()
        pipeline.apply_resolution(
            self.diff(DiffRecord.CHANGE_NEW, DiffRecord.STATUS_ACCEPTED, 'A4', {'roll': 'A4', 'marks': 55}),
        )
        self.sql("UPDATE grades SET marks = 0 WHERE roll = 'A4'")
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_TAMPERED)

    # --- API rules ---

    def api(self):
        client = APIClient()
        client.force_authenticate(self.user)
        return client

    def test_initialize_works_once_then_refuses(self):
        first = self.api().post('/api/integrity/initialize/')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.data['rows'], 6)
        self.assertEqual(self.api().post('/api/integrity/initialize/').status_code, 409)

    def test_ledger_cannot_be_rebuilt_to_hide_tampering(self):
        self.initialised()
        self.sql('UPDATE grades SET marks = 0')
        self.assertEqual(self.api().post('/api/integrity/initialize/').status_code, 409)
        self.assertEqual(self.verify().status, IntegrityCheck.STATUS_TAMPERED)

    def test_verify_requires_a_ledger(self):
        self.assertEqual(self.api().post('/api/integrity/verify/').status_code, 400)

    def test_verify_refuses_while_another_check_runs(self):
        self.initialised()
        IntegrityCheck.objects.create(status=IntegrityCheck.STATUS_RUNNING)
        self.assertEqual(self.api().post('/api/integrity/verify/').status_code, 409)

    def test_status_endpoint(self):
        res = self.api().get('/api/integrity/status/')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.data['ledger_initialized'])
