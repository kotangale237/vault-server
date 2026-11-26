import os
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from vault_review.dump_safety import UnsafeDumpError, validate_dump_file
from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, SyncBatch, Tier, TrackedTable, UserProfile,
)


class DumpSafetyTests(SimpleTestCase):
    def _check(self, text):
        fd, path = tempfile.mkstemp(suffix='.sql')
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(text.encode('utf-8'))
            validate_dump_file(path)
        finally:
            os.remove(path)

    def assertRejected(self, text):
        with self.assertRaises(UnsafeDumpError):
            self._check(text)

    def test_ordinary_pg_dump_passes(self):
        self._check(
            "--\n-- PostgreSQL database dump\n--\n\n"
            "SET statement_timeout = 0;\nSET standard_conforming_strings = on;\n\n"
            "CREATE TABLE public.grades (id integer, roll text, note text);\n\n"
            "COPY public.grades (id, roll, note) FROM stdin;\n"
            "1\tA1\tplain\n"
            "2\tA2\thas a \\\\ backslash and a tab\\there\n"
            "3\tA3\t\\N\n"
            "\\.\n\n"
            "SELECT pg_catalog.setval('public.seq', 3, true);\n"
        )

    def test_quoted_table_name_with_space_and_empty_copy_pass(self):
        # Fusion really has tables like "Cpda Application"; empty tables give a bare `\.`.
        self._check(
            'COPY public."Cpda Application" (id, status) FROM stdin;\n\\.\n\n'
            'COPY public."CourseRequested" (id) FROM stdin;\n1\n\\.\n'
        )

    def test_escaped_backslash_followed_by_command_chars_is_just_data(self):
        # `\\!` in COPY data is a literal backslash then "!", not a shell escape.
        self._check("COPY public.t (a) FROM stdin;\n\\\\! not a command\n\\\\c still data\n\\.\n")

    def test_pg_dump_restrict_lines_pass(self):
        self._check("\\restrict AbC123xyz\nSELECT 1;\n\\unrestrict AbC123xyz\n")

    def test_shell_escape_rejected(self):
        self.assertRejected("SELECT 1;\n\\! calc.exe\n")

    def test_connect_to_other_database_rejected(self):
        self.assertRejected("\\c vault_baseline\nDELETE FROM grades;\n")

    def test_mid_line_meta_command_rejected(self):
        self.assertRejected("SELECT 1 \\gexec\n")

    def test_meta_command_in_comment_rejected(self):
        self.assertRejected("-- harmless? \\! calc.exe\nSELECT 1;\n")

    def test_restrict_lookalike_rejected(self):
        self.assertRejected("\\restrict key; \\! calc.exe\n")

    def test_meta_command_inside_copy_data_rejected(self):
        self.assertRejected("COPY public.t (a) FROM stdin;\n1\n\\! calc.exe\n\\.\n")
        self.assertRejected("COPY public.t (a) FROM stdin;\n\\c vault_baseline\n\\.\n")

    def test_fake_copy_inside_block_comment_does_not_hide_commands(self):
        self.assertRejected("/*\nCOPY public.t (a) FROM stdin;\n*/\n\\! calc.exe\n\\.\n")

    def test_fake_copy_inside_string_does_not_hide_commands(self):
        self.assertRejected("SELECT '\nCOPY public.t (a) FROM stdin;\n';\n\\! calc.exe\n")

    def test_fake_copy_inside_dollar_quote_does_not_hide_commands(self):
        self.assertRejected("DO $x$\nCOPY public.t (a) FROM stdin;\n$x$;\n\\! calc.exe\n")

    def test_fake_copy_in_line_comment_does_not_hide_commands(self):
        self.assertRejected("-- COPY public.t (a) FROM stdin;\n\\! calc.exe\n")

    def test_terminator_lookalike_inside_copy_rejected(self):
        self.assertRejected("COPY public.t (a) FROM stdin;\n\\. \n\\! calc.exe\n")

    def test_truncated_inside_copy_rejected(self):
        self.assertRejected("COPY public.t (a) FROM stdin;\n1\n2\n")

    def test_truncated_inside_string_rejected(self):
        self.assertRejected("INSERT INTO t VALUES ('abc\n")

    def test_carriage_return_is_not_a_line_break(self):
        # psql only splits on \n; a lone \r must not let a command hide on "its own line".
        self.assertRejected("-- note\r\\! calc.exe\n")


class VoteTests(TestCase):
    """Dual control: one vote never applies; two matching votes apply exactly once."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.u1, cls.u2, cls.u3 = (User.objects.create_user(f'reviewer{i}', password='x') for i in (1, 2, 3))
        for user in (cls.u1, cls.u2, cls.u3):
            UserProfile.objects.create(user=user, full_name=user.username, role=UserProfile.ROLE_REVIEWER)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.table = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])
        cls.batch = SyncBatch.objects.create(
            source_filename='d.sql', dump_file='sync_uploads/d.sql', uploaded_by=cls.u1,
        )

    def setUp(self):
        self.record = DiffRecord.objects.create(
            batch=self.batch, tracked_table=self.table, tier_at_diff_time=self.tier.name,
            natural_key={'roll': 'A1'}, change_type=DiffRecord.CHANGE_NEW, new_value={'roll': 'A1'},
        )
        patcher = mock.patch('vault_review.pipeline.apply_resolution')
        self.apply = patcher.start()
        self.addCleanup(patcher.stop)

    def vote(self, user, status=DiffRecord.STATUS_ACCEPTED, record=None):
        client = APIClient()
        client.force_authenticate(user)
        return client.post(f'/api/diff-records/{(record or self.record).pk}/resolve/', {'status': status})

    def test_single_vote_waits_for_second(self):
        res = self.vote(self.u1)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['vote_outcome'], 'awaiting_second')
        self.apply.assert_not_called()

    def test_same_admin_voting_twice_is_not_two_votes(self):
        self.vote(self.u1)
        res = self.vote(self.u1)
        self.assertEqual(res.data['vote_outcome'], 'awaiting_second')
        self.apply.assert_not_called()

    def test_two_matching_votes_apply_once(self):
        self.vote(self.u1)
        res = self.vote(self.u2)
        self.assertEqual(res.data['vote_outcome'], 'applied')
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, DiffRecord.STATUS_ACCEPTED)
        self.apply.assert_called_once()

    def test_third_matching_vote_does_not_apply_again(self):
        # Regression: a third admin's matching vote used to re-run the baseline write.
        self.vote(self.u1)
        self.vote(self.u2)
        res = self.vote(self.u3)
        self.assertEqual(res.status_code, 409)
        self.apply.assert_called_once()
        self.assertEqual(DiffRecordDecision.objects.filter(diff_record=self.record).count(), 2)

    def test_vote_on_resolved_record_is_not_logged(self):
        self.vote(self.u1)
        self.vote(self.u2)
        before = AuditLogEntry.objects.count()
        self.vote(self.u3)
        self.assertEqual(AuditLogEntry.objects.count(), before)

    def test_disagreement_stays_pending_and_applies_nothing(self):
        self.vote(self.u1, DiffRecord.STATUS_ACCEPTED)
        res = self.vote(self.u2, DiffRecord.STATUS_REJECTED_BREACH)
        self.assertEqual(res.data['vote_outcome'], 'disputed')
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, DiffRecord.STATUS_PENDING)
        self.apply.assert_not_called()

    def test_unknown_record_is_404_not_500(self):
        client = APIClient()
        client.force_authenticate(self.u1)
        res = client.post('/api/diff-records/999999/resolve/', {'status': DiffRecord.STATUS_ACCEPTED})
        self.assertEqual(res.status_code, 404)

    def test_failed_apply_leaves_record_pending(self):
        self.apply.side_effect = RuntimeError('boom')
        self.vote(self.u1)
        res = self.vote(self.u2)
        self.assertEqual(res.status_code, 500)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, DiffRecord.STATUS_PENDING)

    def test_bulk_approve_counts_votes_and_skips_nothing_unresolved(self):
        with mock.patch('vault_review.pipeline.baseline_connection'):
            client = APIClient()
            client.force_authenticate(self.u1)
            first = client.post('/api/diff-records/bulk_approve_new/', {})
            self.assertEqual(first.data['awaiting_second'], 1)
            client.force_authenticate(self.u2)
            second = client.post('/api/diff-records/bulk_approve_new/', {})
            self.assertEqual(second.data['applied'], 1)
            client.force_authenticate(self.u3)
            third = client.post('/api/diff-records/bulk_approve_new/', {})
        self.assertEqual(third.data['applied'], 0)
        self.apply.assert_called_once()
