import os
from unittest import mock

import psycopg2
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from vault_review import decision_memory, pipeline
from vault_review.models import AuditLogEntry, DiffRecord, DiffRecordDecision, SyncBatch, Tier, TrackedTable, UserProfile

D = DiffRecord


class FingerprintTests(SimpleTestCase):
    def test_pair_hash_depends_on_both_states_and_the_row(self):
        base = decision_memory.pair_hash(1, {'roll': 'A1'}, 'v', 'i')
        self.assertNotEqual(base, decision_memory.pair_hash(1, {'roll': 'A1'}, 'v', 'changed'))
        self.assertNotEqual(base, decision_memory.pair_hash(1, {'roll': 'A1'}, 'changed', 'i'))
        self.assertNotEqual(base, decision_memory.pair_hash(1, {'roll': 'A2'}, 'v', 'i'))
        self.assertNotEqual(base, decision_memory.pair_hash(2, {'roll': 'A1'}, 'v', 'i'))

    def test_pair_hash_is_stable_regardless_of_key_order(self):
        self.assertEqual(
            decision_memory.pair_hash(1, {'a': 1, 'b': 2}, 'v', 'i'),
            decision_memory.pair_hash(1, {'b': 2, 'a': 1}, 'v', 'i'),
        )

    def test_hashes_depend_on_the_secret_key(self):
        before = decision_memory.pair_hash(1, {'roll': 'A1'}, 'v', 'i')
        with self.settings(INTEGRITY_KEY='a-different-key'):
            self.assertNotEqual(before, decision_memory.pair_hash(1, {'roll': 'A1'}, 'v', 'i'))


class DecisionMemoryTests(TestCase):
    """Uploads are run against real throwaway staging + baseline databases."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user('ada', password='x')
        UserProfile.objects.create(user=cls.admin, full_name='Ada', role=UserProfile.ROLE_ADMIN)
        cls.rev = User.objects.create_user('rev', password='x')
        UserProfile.objects.create(user=cls.rev, full_name='Rev', role=UserProfile.ROLE_REVIEWER)
        cls.aud = User.objects.create_user('aud', password='x')
        UserProfile.objects.create(user=cls.aud, full_name='Aud', role=UserProfile.ROLE_AUDITOR)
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
        self.set_baseline([('A1', 80), ('A2', 90)])
        self.set_dump([('A1', 80), ('A2', 90)])

    # --- helpers ---

    def sql(self, db, statement, params=None):
        conn = psycopg2.connect(dbname=db, **pipeline._db_creds())
        try:
            with conn, conn.cursor() as cur:
                cur.execute(statement, params)
        finally:
            conn.close()

    def _load(self, db, rows):
        self.sql(db, 'TRUNCATE grades')
        for roll, marks in rows:
            self.sql(db, 'INSERT INTO grades VALUES (%s, %s, NULL)', (roll, marks))

    def set_baseline(self, rows):
        self._load(self.base_db, rows)

    def set_dump(self, rows):
        self._load(self.stg_db, rows)

    def upload(self):
        batch = SyncBatch.objects.create(
            source_filename='dump.sql', dump_file='x.sql', uploaded_by=self.admin, status=SyncBatch.STATUS_DIFFED,
        )
        creds = pipeline._db_creds()
        stg = psycopg2.connect(dbname=self.stg_db, **creds)
        base = psycopg2.connect(dbname=self.base_db, **creds)
        try:
            summary = pipeline.run_diff(batch, stg, base, self.stg_db)
        finally:
            stg.close()
            base.close()
        batch.diff_summary = summary
        batch.save()
        return batch, summary

    def pending(self):
        return DiffRecord.objects.filter(status=D.STATUS_PENDING)

    def decide(self, record, status):
        record.status = status
        record.save()
        return record

    def api(self, user=None):
        client = APIClient()
        client.force_authenticate(user or self.admin)
        return client

    def known_ids(self):
        res = self.api().get('/api/diff-records/known/')
        self.assertEqual(res.status_code, 200)
        return [row['id'] for row in res.data['results']]

    # --- the scenario from the request: deleted at Fusion, retained, uploaded again ---

    def test_retained_deletion_is_not_asked_about_again(self):
        self.set_dump([('A2', 90)])  # Fusion lost A1
        batch1, summary1 = self.upload()
        self.assertEqual(summary1['new_pending'], 1)
        (record,) = self.pending()
        self.assertEqual(record.change_type, D.CHANGE_MISSING)
        self.decide(record, D.STATUS_RETAINED)

        batch2, summary2 = self.upload()  # same situation, next upload
        self.assertEqual((summary2['new_pending'], summary2['known']), (0, 1))
        self.assertEqual(self.pending().count(), 0)
        record.refresh_from_db()
        self.assertEqual(record.sightings.count(), 2)
        self.assertTrue(record.sightings.filter(batch=batch2).exists())
        self.assertEqual(self.known_ids(), [record.id])

        batch3, summary3 = self.upload()
        self.assertEqual((summary3['known'], self.pending().count()), (1, 0))
        self.assertEqual(record.sightings.count(), 3)

    def test_it_comes_back_if_the_vault_row_changed_meanwhile(self):
        self.set_dump([('A2', 90)])
        self.upload()
        self.decide(self.pending().get(), D.STATUS_RETAINED)
        self.set_baseline([('A1', 81), ('A2', 90)])  # the Vault's own row is no longer what was decided on
        _, summary = self.upload()
        self.assertEqual((summary['new_pending'], summary['known']), (1, 0))

    # --- other cases ---

    def test_rejected_conflict_is_remembered_until_fusions_value_changes(self):
        self.set_dump([('A1', 99), ('A2', 90)])
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_REJECTED_BREACH)
        self.assertEqual(self.upload()[1]['known'], 1)
        self.set_dump([('A1', 77), ('A2', 90)])  # tampered value changed again: a different difference
        _, summary = self.upload()
        self.assertEqual((summary['new_pending'], summary['known']), (1, 0))
        self.assertEqual(self.pending().get().new_value['marks'], 77)
        self.assertNotIn(record.id, self.known_ids())  # no longer what the latest upload shows

    def test_value_that_goes_a_then_b_then_back_to_a_reuses_the_decision_on_a(self):
        self.set_dump([('A1', 99), ('A2', 90)])  # A: decided as a breach
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_REJECTED_BREACH)
        self.set_dump([('A1', 55), ('A2', 90)])  # B: a different difference, left unreviewed
        self.upload()
        self.assertEqual(self.pending().count(), 1)
        self.set_dump([('A1', 99), ('A2', 90)])  # back to A
        _, summary = self.upload()
        self.assertEqual((summary['known'], summary['new_pending']), (1, 0))
        self.assertEqual(self.pending().count(), 0)  # B's leftover item was cleaned up
        self.assertEqual(self.known_ids(), [record.id])

    def test_rejected_fake_new_row_is_remembered(self):
        self.set_dump([('A1', 80), ('A2', 90), ('A9', 100)])
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_REJECTED_BREACH)
        self.assertEqual(record.change_type, D.CHANGE_NEW)
        self.assertEqual(self.upload()[1]['known'], 1)
        self.assertEqual(self.pending().count(), 0)

    def test_accepted_change_does_not_come_back(self):
        self.set_dump([('A1', 85), ('A2', 90)])
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_ACCEPTED)
        pipeline.apply_resolution(record)
        self.assertEqual(self.upload()[1], {'new_pending': 0, 'known': 0, 'carried_over': 0, 'superseded': 0})

    def test_unreviewed_item_is_carried_over_with_its_votes(self):
        self.set_dump([('A2', 90)])
        self.upload()
        record = self.pending().get()
        DiffRecordDecision.objects.create(diff_record=record, actor=self.admin, decision=D.STATUS_RETAINED)
        batch2, summary = self.upload()  # uploaded again before anyone finished reviewing
        self.assertEqual((summary['carried_over'], summary['new_pending'], summary['superseded']), (1, 0, 0))
        self.assertEqual(DiffRecord.objects.count(), 1)  # not duplicated
        record.refresh_from_db()
        self.assertEqual((record.status, record.sightings.count()), (D.STATUS_PENDING, 2))
        self.assertEqual(record.decisions.count(), 1)  # the first reviewer's vote is kept

    def test_pending_item_whose_situation_moved_on_is_superseded(self):
        self.set_dump([('A1', 99), ('A2', 90)])
        self.upload()
        old = self.pending().get()
        self.set_dump([('A1', 55), ('A2', 90)])
        _, summary = self.upload()
        self.assertEqual((summary['new_pending'], summary['superseded']), (1, 1))
        old.refresh_from_db()
        self.assertEqual(old.status, D.STATUS_SUPERSEDED)
        self.assertEqual(self.pending().get().new_value['marks'], 55)

    def test_pending_item_that_no_longer_differs_is_superseded(self):
        self.set_dump([('A1', 99), ('A2', 90)])
        self.upload()
        old = self.pending().get()
        self.set_dump([('A1', 80), ('A2', 90)])  # Fusion put it back
        _, summary = self.upload()
        self.assertEqual((summary['new_pending'], summary['superseded']), (0, 1))
        old.refresh_from_db()
        self.assertEqual(old.status, D.STATUS_SUPERSEDED)

    def test_voting_on_a_superseded_item_is_refused(self):
        self.set_dump([('A1', 99), ('A2', 90)])
        self.upload()
        old = self.pending().get()
        self.set_dump([('A1', 80), ('A2', 90)])
        self.upload()
        res = self.api().post(f'/api/diff-records/{old.id}/resolve/', {'status': D.STATUS_ACCEPTED})
        self.assertEqual(res.status_code, 409)

    def test_known_list_only_shows_what_the_latest_upload_still_has(self):
        self.set_dump([('A2', 90)])
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_RETAINED)
        self.upload()
        self.assertEqual(self.known_ids(), [record.id])
        self.set_dump([('A1', 80), ('A2', 90)])  # Fusion restored the row
        self.upload()
        self.assertEqual(self.known_ids(), [])

    def test_table_without_a_key_is_remembered_too(self):
        for db in (self.stg_db, self.base_db):
            self.sql(db, 'CREATE TABLE plain (a text)')
        self.sql(self.base_db, "INSERT INTO plain VALUES ('x')")
        TrackedTable.objects.create(table_name='plain', tier=self.tier, natural_key_columns=[])
        self.upload()
        record = self.pending().get()
        self.assertEqual(record.change_type, D.CHANGE_MISSING)
        self.decide(record, D.STATUS_RETAINED)
        self.assertEqual(self.upload()[1]['known'], 1)

    # --- reopening ---

    def test_reopen_returns_it_to_review_with_fresh_votes(self):
        self.set_dump([('A2', 90)])
        self.upload()
        record = self.pending().get()
        DiffRecordDecision.objects.create(diff_record=record, actor=self.admin, decision=D.STATUS_RETAINED)
        DiffRecordDecision.objects.create(diff_record=record, actor=self.rev, decision=D.STATUS_RETAINED)
        self.decide(record, D.STATUS_RETAINED)

        res = self.api(self.rev).post(f'/api/diff-records/{record.id}/reopen/')
        self.assertEqual(res.status_code, 200, res.data)
        record.refresh_from_db()
        self.assertEqual((record.status, record.decisions.count(), record.resolved_by), (D.STATUS_PENDING, 0, None))
        self.assertTrue(AuditLogEntry.objects.filter(action='diff_record_reopened').exists())

        _, summary = self.upload()  # now it is waiting for review again, so it is carried, not "known"
        self.assertEqual((summary['carried_over'], summary['known']), (1, 0))

    def test_only_decided_items_can_be_reopened(self):
        self.set_dump([('A2', 90)])
        self.upload()
        self.assertEqual(self.api().post(f'/api/diff-records/{self.pending().get().id}/reopen/').status_code, 409)

    def test_auditor_cannot_reopen(self):
        self.set_dump([('A2', 90)])
        self.upload()
        record = self.decide(self.pending().get(), D.STATUS_RETAINED)
        self.assertEqual(self.api(self.aud).post(f'/api/diff-records/{record.id}/reopen/').status_code, 403)

    # --- safety ---

    def test_forged_decision_without_the_key_hides_nothing(self):
        # Someone with database write access plants a "retained" record for the tampered row, hashing it
        # with a key they guessed. It must not suppress the real difference.
        self.set_dump([('A1', 99), ('A2', 90)])
        with self.settings(INTEGRITY_KEY='attacker-guessed-key'):
            vault = decision_memory.state_fingerprint('grades', {'roll': 'A1', 'marks': 80, 'note': None}, [])
            incoming = decision_memory.state_fingerprint('grades', {'roll': 'A1', 'marks': 99, 'note': None}, [])
            forged = decision_memory.pair_hash(self.grades.id, {'roll': 'A1'}, vault, incoming)
        batch = SyncBatch.objects.create(source_filename='old.sql', dump_file='x.sql', uploaded_by=self.admin)
        DiffRecord.objects.create(
            batch=batch, tracked_table=self.grades, tier_at_diff_time='Critical', natural_key={'roll': 'A1'},
            change_type=D.CHANGE_CONFLICT, status=D.STATUS_RETAINED, pair_hash=forged,
        )
        _, summary = self.upload()
        self.assertEqual((summary['known'], summary['new_pending']), (0, 1))

    def test_a_failed_upload_leaves_no_partial_differences(self):
        for db in (self.stg_db, self.base_db):
            self.sql(db, 'CREATE TABLE plain (a text)')
        TrackedTable.objects.create(table_name='plain', tier=self.tier, natural_key_columns=[])
        self.set_dump([('A1', 99), ('A2', 90)])
        real, calls = pipeline._diff_table, []

        def flaky(*args, **kwargs):
            if calls:
                raise RuntimeError('boom on the second table')
            calls.append(1)
            return real(*args, **kwargs)

        with mock.patch('vault_review.pipeline._diff_table', side_effect=flaky):
            with self.assertRaises(RuntimeError):
                self.upload()
        self.assertEqual(DiffRecord.objects.count(), 0)

    def test_differences_from_before_this_feature_are_replaced_not_duplicated(self):
        batch = SyncBatch.objects.create(source_filename='old.sql', dump_file='x.sql', uploaded_by=self.admin)
        legacy = DiffRecord.objects.create(
            batch=batch, tracked_table=self.grades, tier_at_diff_time='Critical', natural_key={'roll': 'A1'},
            change_type=D.CHANGE_MISSING, old_value={'roll': 'A1', 'marks': 80}, status=D.STATUS_PENDING,
        )
        self.set_dump([('A2', 90)])
        _, summary = self.upload()
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, D.STATUS_SUPERSEDED)
        self.assertEqual((self.pending().count(), summary['new_pending']), (1, 1))

    def test_summary_is_reported_on_the_batch_endpoint(self):
        self.set_dump([('A2', 90)])
        batch, _ = self.upload()
        res = self.api().get('/api/sync-batches/')
        row = next(r for r in res.data if r['id'] == batch.id)
        self.assertEqual(row['diff_summary']['new_pending'], 1)
