"""The Review Changes tools: search and filters, what-changed columns, history, and deciding in bulk."""
from contextlib import contextmanager
from unittest import mock

from django.test import TestCase

from vault_review.models import AuditLogEntry, DiffRecord, DiffRecordDecision, SyncBatch, Tier, TrackedTable, UserProfile
from vault_review.test_roles import client_for, make_user

D = DiffRecord


@contextmanager
def _no_baseline():
    yield mock.MagicMock()


class ReviewToolsBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = make_user('ada', UserProfile.ROLE_ADMIN)
        cls.rev = make_user('rev', UserProfile.ROLE_REVIEWER)
        cls.aud = make_user('aud', UserProfile.ROLE_AUDITOR)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.grades = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])
        cls.fees = TrackedTable.objects.create(table_name='fees', tier=cls.tier, natural_key_columns=['id'])
        cls.batch = SyncBatch.objects.create(source_filename='d.sql', dump_file='x.sql', uploaded_by=cls.ada)

    def make(self, key, change_type=D.CHANGE_NEW, old=None, new=None, table=None, status=D.STATUS_PENDING):
        return D.objects.create(
            batch=self.batch, tracked_table=table or self.grades, tier_at_diff_time=self.tier.name,
            natural_key={'roll': key}, change_type=change_type, status=status,
            old_value=old, new_value=new if new is not None else {'roll': key},
        )

    def decide(self, record, user, decision):
        DiffRecordDecision.objects.create(diff_record=record, actor=user, decision=decision)

    def ids(self, user, **params):
        response = client_for(user).get('/api/diff-records/', {**params, 'page_size': 200})
        self.assertEqual(response.status_code, 200, response.data)
        return [r['natural_key']['roll'] for r in response.data['results']]


class FilterTests(ReviewToolsBase):
    def test_search_finds_rows_by_key_or_value(self):
        self.make('A1', new={'roll': 'A1', 'name': 'Priya Nair'})
        self.make('B2', new={'roll': 'B2', 'name': 'Omar Khan'})
        self.assertEqual(self.ids(self.ada, search='priya'), ['A1'])
        self.assertEqual(self.ids(self.ada, search='B2'), ['B2'])
        self.assertEqual(sorted(self.ids(self.ada, search='')), ['A1', 'B2'])

    def test_search_matches_the_old_side_of_a_conflict_too(self):
        self.make('A1', D.CHANGE_CONFLICT, old={'roll': 'A1', 'name': 'Old Name'}, new={'roll': 'A1', 'name': 'New'})
        self.assertEqual(self.ids(self.ada, search='old name'), ['A1'])

    def test_search_treats_percent_and_underscore_literally(self):
        self.make('A1', new={'roll': 'A1', 'note': '100% done'})
        self.make('B2', new={'roll': 'B2', 'note': 'nothing'})
        self.assertEqual(self.ids(self.ada, search='100%'), ['A1'])
        self.assertEqual(self.ids(self.ada, search='_'), [])

    def test_review_filters_are_from_the_signed_in_persons_point_of_view(self):
        mine = self.make('mine')
        self.decide(mine, self.ada, D.STATUS_ACCEPTED)
        theirs = self.make('theirs')
        self.decide(theirs, self.rev, D.STATUS_ACCEPTED)
        self.make('untouched')
        fight = self.make('fight')
        self.decide(fight, self.ada, D.STATUS_ACCEPTED)
        self.decide(fight, self.rev, D.STATUS_REJECTED_BREACH)

        self.assertEqual(sorted(self.ids(self.ada, review='undecided_by_me')), ['theirs', 'untouched'])
        self.assertEqual(self.ids(self.ada, review='waiting_for_me'), ['theirs'])
        self.assertEqual(self.ids(self.rev, review='waiting_for_me'), ['mine'])
        self.assertEqual(self.ids(self.ada, review='disputed'), ['fight'])

    def test_combined_filters_narrow_together(self):
        self.make('A1', table=self.grades)
        self.make('A2', table=self.fees)
        self.assertEqual(self.ids(self.ada, tracked_table=self.fees.pk, search='A'), ['A2'])

    def test_history_lists_only_settled_changes_with_the_latest_first(self):
        old = self.make('old', status=D.STATUS_ACCEPTED)
        old.resolved_at = '2026-01-01T00:00:00Z'
        old.save()
        new = self.make('new', status=D.STATUS_REMOVED, new=None)
        new.resolved_at = '2026-02-01T00:00:00Z'
        new.save()
        self.make('waiting')
        self.make('withdrawn', status=D.STATUS_SUPERSEDED)
        self.assertEqual(self.ids(self.ada, status='decided', ordering='recent_decision'), ['new', 'old'])

    def test_status_accepts_a_list(self):
        self.make('a', status=D.STATUS_ACCEPTED)
        self.make('r', status=D.STATUS_RETAINED)
        self.make('p')
        self.assertEqual(sorted(self.ids(self.ada, status='accepted,retained')), ['a', 'r'])

    def test_ordering(self):
        for key in ('B', 'A', 'C'):
            self.make(key)
        self.assertEqual(self.ids(self.ada, ordering='key'), ['A', 'B', 'C'])
        self.assertEqual(self.ids(self.ada, ordering='newest'), ['C', 'A', 'B'])
        self.assertEqual(self.ids(self.ada, ordering='oldest'), ['B', 'A', 'C'])

    def test_a_conflict_says_which_columns_changed(self):
        self.make('A1', D.CHANGE_CONFLICT,
                  old={'roll': 'A1', 'marks': 80, 'tags': {'a': 1}, 'note': None},
                  new={'roll': 'A1', 'marks': 99, 'tags': {'a': 1}})
        data = client_for(self.ada).get('/api/diff-records/').data['results'][0]
        self.assertEqual(data['changed_fields'], ['marks'])  # same JSON is not a change; null vs absent is not a change

    def test_other_kinds_of_change_list_no_changed_columns(self):
        self.make('A1')
        self.assertEqual(client_for(self.ada).get('/api/diff-records/').data['results'][0]['changed_fields'], [])


@mock.patch('vault_review.pipeline.baseline_connection', _no_baseline)
@mock.patch('vault_review.pipeline.apply_resolution')
class BulkDecisionTests(ReviewToolsBase):
    def bulk(self, user, change_type, decision, params=None, **body):
        return client_for(user).post(
            f'/api/diff-records/bulk_decide/?change_type={change_type}' + ''.join(f'&{k}={v}' for k, v in (params or {}).items()),
            {'decision': decision, **body}, format='json',
        )

    def test_two_people_choosing_the_same_thing_applies_every_row(self, apply):
        for i in range(5):
            self.make(f'R{i}')
        first = self.bulk(self.ada, 'new', 'accepted')
        self.assertEqual((first.data['handled'], first.data['awaiting_second'], first.data['remaining']), (5, 5, 0))
        apply.assert_not_called()
        second = self.bulk(self.rev, 'new', 'accepted')
        self.assertEqual((second.data['applied'], second.data['remaining']), (5, 0))
        self.assertEqual(D.objects.filter(status=D.STATUS_ACCEPTED).count(), 5)

    def test_it_works_through_the_rows_in_chunks_until_none_remain(self, apply):
        for i in range(7):
            self.make(f'R{i}')
        first = self.bulk(self.ada, 'new', 'accepted', limit=3)
        self.assertEqual((first.data['handled'], first.data['remaining']), (3, 4))
        second = self.bulk(self.ada, 'new', 'accepted', limit=3)
        self.assertEqual((second.data['handled'], second.data['remaining']), (3, 1))
        third = self.bulk(self.ada, 'new', 'accepted', limit=3)
        self.assertEqual((third.data['handled'], third.data['remaining']), (1, 0))
        self.assertEqual(DiffRecordDecision.objects.filter(actor=self.ada).count(), 7)

    def test_a_row_the_person_already_decided_the_same_way_is_left_alone(self, apply):
        done = self.make('done')
        self.decide(done, self.ada, D.STATUS_ACCEPTED)
        self.make('todo')
        result = self.bulk(self.ada, 'new', 'accepted')
        self.assertEqual(result.data['handled'], 1)

    def test_it_only_touches_what_the_filters_match(self, apply):
        self.make('A1', new={'roll': 'A1', 'name': 'Priya'})
        self.make('B2', new={'roll': 'B2', 'name': 'Omar'})
        self.make('F1', table=self.fees, new={'roll': 'F1', 'name': 'Priya'})
        result = self.bulk(self.ada, 'new', 'accepted', params={'search': 'priya', 'tracked_table': self.grades.pk})
        self.assertEqual(result.data['handled'], 1)
        self.assertEqual(list(DiffRecordDecision.objects.values_list('diff_record__natural_key__roll', flat=True)), ['A1'])

    def test_it_only_touches_the_chosen_kind_of_change(self, apply):
        self.make('N')
        self.make('C', D.CHANGE_CONFLICT, old={'roll': 'C', 'v': 1}, new={'roll': 'C', 'v': 2})
        result = self.bulk(self.ada, 'conflict', 'rejected_breach')
        self.assertEqual(result.data['handled'], 1)
        self.assertEqual(DiffRecordDecision.objects.get().diff_record.natural_key, {'roll': 'C'})

    def test_missing_rows_take_retain_or_remove_and_nothing_else(self, apply):
        self.make('M', D.CHANGE_MISSING, old={'roll': 'M'}, new=None)
        self.assertEqual(self.bulk(self.ada, 'missing', 'accepted').status_code, 400)
        self.assertEqual(self.bulk(self.ada, 'new', 'retained').status_code, 400)
        self.assertEqual(self.bulk(self.ada, 'missing', 'retained').status_code, 200)

    def test_the_kind_of_change_must_be_named(self, apply):
        response = client_for(self.ada).post('/api/diff-records/bulk_decide/', {'decision': 'accepted'}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_disagreement_is_reported_not_applied(self, apply):
        self.make('X')
        self.bulk(self.ada, 'new', 'accepted')
        result = self.bulk(self.rev, 'new', 'rejected_breach')
        self.assertEqual((result.data['disputed'], result.data['applied']), (1, 0))
        apply.assert_not_called()

    def test_an_auditor_cannot_decide(self, apply):
        self.make('X')
        self.assertEqual(self.bulk(self.aud, 'new', 'accepted').status_code, 403)
        self.assertFalse(DiffRecordDecision.objects.exists())

    def test_the_audit_log_records_what_was_chosen_and_describes_it(self, apply):
        from vault_review import audit_text
        self.make('X')
        self.bulk(self.ada, 'new', 'rejected_breach')
        entry = AuditLogEntry.objects.get(action='diff_records_bulk_voted_rejected_breach')
        self.assertEqual(entry.details['decision'], 'rejected_breach')
        self.assertEqual(audit_text.describe(entry), 'chose Reject (possible breach) for 1 new rows at once: 1 waiting for a second person')
        self.assertEqual(audit_text.severity_of(entry.action), 'alert')
        self.assertEqual(audit_text.category_of(entry.action), 'review')

    def test_a_bad_limit_is_refused(self, apply):
        self.make('X')
        self.assertEqual(self.bulk(self.ada, 'new', 'accepted', limit='lots').status_code, 400)
