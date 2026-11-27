from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from vault_review import audit_text
from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, DiffSighting, IntegrityCheck, SyncBatch, Tier, TrackedTable,
    UserProfile,
)

D = DiffRecord


def make_user(name, role, full_name=None):
    user = get_user_model().objects.create_user(name, password='x')
    if role:
        UserProfile.objects.create(user=user, full_name=full_name or name.title(), role=role)
    return user


class OverviewBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = make_user('ada', UserProfile.ROLE_ADMIN, 'Ada Lovelace')
        cls.rev = make_user('rev', UserProfile.ROLE_REVIEWER)
        cls.rev2 = make_user('rev2', UserProfile.ROLE_REVIEWER)
        cls.aud = make_user('aud', UserProfile.ROLE_AUDITOR)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.table = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])
        cls.batch = SyncBatch.objects.create(
            source_filename='fusion_26_11.sql', dump_file='x.sql', uploaded_by=cls.ada, status=SyncBatch.STATUS_DIFFED,
        )

    def api(self, user=None):
        client = APIClient()
        client.force_authenticate(user or self.ada)
        return client

    def record(self, key='A1', status=D.STATUS_PENDING, change=D.CHANGE_CONFLICT):
        return DiffRecord.objects.create(
            batch=self.batch, tracked_table=self.table, tier_at_diff_time=self.tier.name,
            natural_key={'roll': key}, change_type=change, status=status,
        )

    def entry(self, action, details=None, **extra):
        extra.setdefault('actor', self.ada)  # pass actor=None explicitly for a system entry
        return AuditLogEntry.objects.create(action=action, details=details or {}, **extra)


class AuditTextTests(OverviewBase):
    def test_sentences_for_the_common_actions(self):
        rec = self.record('A1')
        cases = [
            (self.entry('diff_record_vote_accepted', diff_record=rec, details={'note': 'checked with registrar'}),
             'decided "Accept" on grades: roll = A1 (reason: checked with registrar)'),
            (self.entry('diff_record_rejected_breach', diff_record=rec, details={'consensus_of': ['ada', 'rev']}),
             'resolved grades: roll = A1 as "Reject (possible breach)" (agreed by ada and rev)'),
            (self.entry('sync_batch_uploaded', batch=self.batch), 'uploaded "fusion_26_11.sql"'),
            (self.entry('batch_confirmed', batch=self.batch, details={'note': 'Fusion upgraded'}),
             'confirmed "fusion_26_11.sql" and sent it to review (reason: Fusion upgraded)'),
            (self.entry('integrity_ledger_initialized', details={'rows': 15}),
             'set up the integrity ledger from the current baseline (15 rows)'),
            (self.entry('user_created', details={'username': 'priya', 'role': 'reviewer'}),
             'created the account priya (reviewer)'),
            (self.entry('user_updated', details={'username': 'priya', 'role': {'from': 'reviewer', 'to': 'auditor'}}),
             'updated the account priya (role reviewer to auditor)'),
            (self.entry('password_changed'), 'changed their own password'),
            (self.entry('tracked_table_updated', details={'table_name': 'grades', 'tier': 'Critical'}),
             'changed the settings of grades (tier Critical)'),
            (self.entry('diff_records_bulk_voted_accept_new', details={'applied': 3, 'awaiting_second': 7}),
             'chose Accept for all new rows: 3 applied, 7 waiting for a second person'),
        ]
        for entry, expected in cases:
            self.assertEqual(audit_text.describe(entry), expected, entry.action)

    def test_integrity_failure_names_the_tables(self):
        entry = self.entry('integrity_check_tampered', details={'summary': ['grades: 1 unexpected, 1 missing']})
        self.assertIn('grades: 1 unexpected, 1 missing', audit_text.describe(entry))

    def test_an_unknown_action_falls_back_to_readable_text(self):
        self.assertEqual(audit_text.describe(self.entry('some_future_thing')), 'some future thing')

    def test_categories_and_alerts(self):
        self.assertEqual(audit_text.category_of('diff_record_vote_accepted'), 'review')
        self.assertEqual(audit_text.category_of('diff_records_bulk_voted_accept_new'), 'review')
        self.assertEqual(audit_text.category_of('sync_batch_uploaded'), 'uploads')
        self.assertEqual(audit_text.category_of('batch_withdrawn'), 'uploads')
        self.assertEqual(audit_text.category_of('integrity_check_tampered'), 'integrity')
        self.assertEqual(audit_text.category_of('user_password_reset'), 'users')
        self.assertEqual(audit_text.category_of('tier_created'), 'settings')
        self.assertEqual(audit_text.category_of('mystery'), 'other')
        self.assertEqual(audit_text.severity_of('integrity_check_tampered'), 'alert')
        self.assertEqual(audit_text.severity_of('password_changed'), 'normal')


class AuditApiTests(OverviewBase):
    def get(self, **params):
        res = self.api().get('/api/audit-log/', params)
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def test_is_paginated_newest_first(self):
        for i in range(120):
            self.entry('password_changed', details={'n': i})
        data = self.get()
        self.assertEqual((data['count'], len(data['results'])), (120, 50))
        self.assertEqual(data['results'][0]['details']['n'], 119)
        self.assertEqual(len(self.get(page=3)['results']), 20)

    def test_entries_carry_a_sentence_and_the_actors_full_name(self):
        self.entry('sync_batch_uploaded', batch=self.batch)
        self.entry('batch_diffed', actor=None, details={'new_pending': 2}, batch=self.batch)
        rows = {r['action']: r for r in self.get()['results']}
        self.assertEqual(rows['sync_batch_uploaded']['actor_name'], 'Ada Lovelace')
        self.assertEqual(rows['sync_batch_uploaded']['summary'], 'uploaded "fusion_26_11.sql"')
        self.assertEqual(rows['batch_diffed']['actor_name'], 'Vault')

    def test_filter_by_category_actor_and_alerts(self):
        self.entry('sync_batch_uploaded', batch=self.batch)
        self.entry('password_changed', actor=self.rev)
        self.entry('integrity_check_tampered', details={'summary': ['x']})
        self.assertEqual([r['action'] for r in self.get(category='uploads')['results']], ['sync_batch_uploaded'])
        self.assertEqual([r['action'] for r in self.get(actor='rev')['results']], ['password_changed'])
        self.assertEqual([r['action'] for r in self.get(alerts='1')['results']], ['integrity_check_tampered'])

    def test_filter_by_date(self):
        old = self.entry('password_changed', details={'which': 'old'})
        AuditLogEntry.objects.filter(pk=old.pk).update(timestamp=timezone.now() - timedelta(days=10))
        self.entry('password_changed', details={'which': 'new'})
        today = timezone.localdate()
        recent = self.get(date_from=(today - timedelta(days=2)).isoformat())
        self.assertEqual([r['details']['which'] for r in recent['results']], ['new'])
        earlier = self.get(date_to=(today - timedelta(days=5)).isoformat())
        self.assertEqual([r['details']['which'] for r in earlier['results']], ['old'])
        self.assertEqual(self.get(date_from='not-a-date')['count'], 2)  # a bad date is ignored, not an error

    def test_search_finds_people_files_tables_and_details(self):
        rec = self.record('A1')
        self.entry('sync_batch_uploaded', batch=self.batch)
        self.entry('diff_record_vote_accepted', actor=self.rev, diff_record=rec)
        self.entry('tier_created', details={'name': 'Quarterly'})
        self.assertEqual(self.get(q='fusion_26_11')['count'], 1)   # by upload file name
        self.assertEqual(self.get(q='grades')['count'], 1)         # table name via the row
        self.assertEqual(self.get(q='Quarterly')['count'], 1)      # inside details
        self.assertEqual(self.get(q='Ada Lovelace')['count'], 2)   # by full name (ada made two entries)
        self.assertEqual(self.get(q='zzz-nothing')['count'], 0)

    def test_actors_list(self):
        self.entry('password_changed', actor=self.rev)
        self.entry('password_changed')
        self.entry('batch_diffed', actor=None)
        res = self.api().get('/api/audit-log/actors/')
        self.assertEqual(res.data, ['ada', 'rev'])

    def test_an_auditor_can_read_the_log(self):
        self.entry('password_changed')
        self.assertEqual(self.api(self.aud).get('/api/audit-log/').status_code, 200)


class DashboardTests(OverviewBase):
    def setUp(self):
        patcher = mock.patch('vault_review.pipeline.baseline_is_empty', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dash(self, user=None):
        res = self.api(user).get('/api/dashboard/')
        self.assertEqual(res.status_code, 200, res.data)
        return res.data

    def vote(self, record, user, decision=D.STATUS_ACCEPTED):
        DiffRecordDecision.objects.create(diff_record=record, actor=user, decision=decision)

    def test_review_counts_are_personal(self):
        untouched = self.record('A1')
        voted_by_rev = self.record('A2')
        self.vote(voted_by_rev, self.rev)
        disputed = self.record('A3')
        self.vote(disputed, self.rev, D.STATUS_ACCEPTED)
        self.vote(disputed, self.rev2, D.STATUS_REJECTED_BREACH)
        self.record('A4', status=D.STATUS_ACCEPTED)  # finished: not counted

        me = self.dash(self.rev)['review']
        self.assertEqual((me['pending'], me['disputed']), (3, 1))
        self.assertEqual(me['my_turn'], 1)          # A1: nobody has voted yet
        self.assertEqual(me['waiting_for_me'], 0)   # A2 and A3 already have rev's vote

        other = self.dash(self.ada)['review']
        self.assertEqual(other['my_turn'], 1)        # A1
        self.assertEqual(other['waiting_for_me'], 2)  # A2 (one vote) and A3 (two votes, disputed) wait on someone else
        self.assertEqual(untouched.status, D.STATUS_PENDING)

    def test_an_auditor_is_never_asked_to_vote(self):
        self.record('A1')
        review = self.dash(self.aud)['review']
        self.assertEqual((review['pending'], review['my_turn'], review['waiting_for_me']), (1, 0, 0))

    def test_pending_by_tier(self):
        self.record('A1')
        self.record('A2')
        self.assertEqual(self.dash()['review']['by_tier'], [{'tier': self.tier.name, 'count': 2}])

    def test_latest_and_held_uploads(self):
        data = self.dash()
        self.assertEqual(data['uploads']['latest']['filename'], 'fusion_26_11.sql')
        self.assertIsNone(data['uploads']['held'])
        held = SyncBatch.objects.create(
            source_filename='odd.sql', dump_file='y.sql', uploaded_by=self.ada, status=SyncBatch.STATUS_AWAITING,
        )
        data = self.dash()
        self.assertEqual(data['uploads']['held'], {'id': held.id, 'filename': 'odd.sql'})
        self.assertEqual(data['uploads']['latest']['status'], 'needs_confirmation')

    def test_known_differences_are_counted_from_the_latest_upload(self):
        rec = self.record('A1', status=D.STATUS_RETAINED)
        self.assertEqual(self.dash()['known_differences'], 0)
        DiffSighting.objects.create(record=rec, batch=self.batch)
        self.assertEqual(self.dash()['known_differences'], 1)

    def test_integrity_status_and_voter_count(self):
        data = self.dash()
        self.assertFalse(data['integrity']['ledger_initialized'])
        self.assertIsNone(data['integrity']['latest'])
        self.assertEqual(data['voters'], 3)  # ada, rev, rev2 (the auditor cannot vote)
        IntegrityCheck.objects.create(status=IntegrityCheck.STATUS_OK, finished_at=timezone.now())
        self.assertEqual(self.dash()['integrity']['latest']['status'], 'ok')
        self.rev2.is_active = False
        self.rev2.save()
        self.assertEqual(self.dash()['voters'], 2)

    def test_only_admins_get_integrity_detail_everyone_is_told_about_tampering(self):
        IntegrityCheck.objects.create(status=IntegrityCheck.STATUS_OK, finished_at=timezone.now())
        for user in (self.rev, self.aud):
            self.assertEqual(self.dash(user)['integrity'], {'tampered': False})
        self.assertEqual(self.dash()['integrity']['tampered'], False)
        self.assertEqual(self.dash()['integrity']['latest']['status'], 'ok')

        IntegrityCheck.objects.create(status=IntegrityCheck.STATUS_TAMPERED, finished_at=timezone.now())
        for user in (self.rev, self.aud):
            self.assertEqual(self.dash(user)['integrity'], {'tampered': True})  # no tables, no samples, nothing more
        admin_view = self.dash()['integrity']
        self.assertEqual((admin_view['tampered'], admin_view['latest']['status']), (True, 'tampered'))

    def test_empty_system_does_not_crash(self):
        SyncBatch.objects.all().delete()
        data = self.dash()
        self.assertIsNone(data['uploads']['latest'])
        self.assertEqual(data['known_differences'], 0)

    def test_everyone_with_a_role_can_see_it_and_nobody_else(self):
        for user in (self.ada, self.rev, self.aud):
            self.assertEqual(self.api(user).get('/api/dashboard/').status_code, 200)
        self.assertEqual(self.api(make_user('norole', None)).get('/api/dashboard/').status_code, 403)
        self.assertEqual(APIClient().get('/api/dashboard/').status_code, 401)
