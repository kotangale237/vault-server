"""The read-only look at the baseline: who may use it, what it shows, that it cannot change anything."""
from unittest import mock

import psycopg2
from django.utils import timezone

from vault_review import audit_text, baseline_browser
from vault_review.models import AuditLogEntry, DiffRecord, SyncBatch, UserProfile
from vault_review.test_apply_correctness import ApplyBase
from vault_review.test_roles import client_for, make_user

D = DiffRecord
PDF = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n'
LONG = 'x' * 5000


class BaselineBase(ApplyBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.auditor = make_user('aud', UserProfile.ROLE_AUDITOR)

    def setUp(self):
        super().setUp()
        self.sql(self.base_db, 'CREATE TABLE docs (id integer PRIMARY KEY, name text, note text, body bytea, meta jsonb, at timestamptz)')
        self._json_cols = {('docs', 'meta'): True}
        for i, name in enumerate(['delta', 'alpha', 'charlie', 'bravo', 'echo'], start=1):
            self.put(self.base_db, 'docs', {'id': i, 'name': name, 'note': f'note {i}', 'body': None, 'meta': {'n': i}, 'at': None})
        self.track('docs')

    def get(self, path, user=None, **params):
        return client_for(user or self.admin).get(f'/api/baseline/{path}/', params)

    def track_one(self):
        from vault_review.models import TrackedTable
        return TrackedTable.objects.get(table_name='docs')

    def page(self, user=None, **params):
        response = self.get('rows', user, table='docs', **params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def names(self, **params):
        return [r['values']['name'] for r in self.page(**params)['rows']]


class WhoMayLookTests(BaselineBase):
    def test_only_admins_can_use_any_of_it(self):
        ctid = self.page()['rows'][0]['ctid']
        calls = [('tables', {}), ('rows', {'table': 'docs'}), ('row', {'table': 'docs', 'ctid': ctid}),
                 ('file', {'table': 'docs', 'ctid': ctid, 'column': 'body'})]
        for user in (self.rev, self.auditor):
            for path, params in calls:
                self.assertEqual(self.get(path, user, **params).status_code, 403, f'{user.username} {path}')
        for path, params in calls:
            self.assertNotEqual(self.get(path, self.admin, **params).status_code, 403, path)

    def test_there_is_no_way_to_change_anything_through_it(self):
        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(client_for(self.admin), method)('/api/baseline/rows/?table=docs', {}, format='json')
            self.assertEqual(response.status_code, 405, method)

    def test_even_the_database_connection_refuses_to_write(self):
        with baseline_browser._open() as conn, conn.cursor() as cur:
            with self.assertRaises(psycopg2.errors.ReadOnlySqlTransaction):
                cur.execute('DELETE FROM docs')
        self.assertEqual(len(self.page()['rows']), 5)


class TableListTests(BaselineBase):
    def test_lists_tables_with_counts_columns_and_tier(self):
        self.both('CREATE TABLE "FeePayments" (id integer PRIMARY KEY, amount integer)')
        self.put(self.base_db, 'FeePayments', {'id': 1, 'amount': 5})
        data = {t['name']: t for t in self.get('tables').data}
        self.assertEqual((data['docs']['rows'], data['docs']['columns']), (5, 6))
        self.assertEqual(data['docs']['tier'], self.tier.name)
        self.assertEqual(data['FeePayments']['rows'], 1)  # capitals in a name are kept
        self.assertIsNone(data['FeePayments']['tier'])    # not a tracked table

    def test_shows_when_a_table_last_changed_through_an_approval(self):
        batch = SyncBatch.objects.create(source_filename='d.dump', dump_file='x', uploaded_by=self.admin)
        D.objects.create(batch=batch, tracked_table=self.track_one(), tier_at_diff_time='Critical', natural_key={'id': 1},
                         change_type=D.CHANGE_CONFLICT, status=D.STATUS_ACCEPTED, resolved_at=timezone.now(), new_value={'id': 1})
        data = {t['name']: t for t in self.get('tables').data}
        self.assertIsNotNone(data['docs']['last_change'])

    def test_views_are_not_listed(self):
        self.sql(self.base_db, 'CREATE VIEW docs_view AS SELECT * FROM docs')
        self.assertNotIn('docs_view', [t['name'] for t in self.get('tables').data])


class RowsTests(BaselineBase):
    def test_pages_and_says_whether_there_is_more(self):
        first = self.page(page_size=2)
        self.assertEqual((len(first['rows']), first['total'], first['has_more']), (2, 5, True))
        last = self.page(page_size=2, page=3)
        self.assertEqual((len(last['rows']), last['has_more']), (1, False))

    def test_the_default_order_follows_the_key_and_a_column_can_be_chosen(self):
        self.assertEqual(self.names(), ['delta', 'alpha', 'charlie', 'bravo', 'echo'])
        self.assertEqual(self.names(ordering='name'), ['alpha', 'bravo', 'charlie', 'delta', 'echo'])
        self.assertEqual(self.names(ordering='-name'), ['echo', 'delta', 'charlie', 'bravo', 'alpha'])

    def test_the_key_columns_are_reported(self):
        self.assertEqual(self.page()['key_columns'], ['id'])
        self.assertEqual([c['name'] for c in self.page()['columns']], ['id', 'name', 'note', 'body', 'meta', 'at'])

    def test_a_page_size_is_capped(self):
        self.assertEqual(self.page(page_size=100000)['page_size'], baseline_browser.PAGE_SIZE_MAX)

    def test_unknown_tables_and_columns_are_refused_without_touching_anything(self):
        for table in ('nope', 'docs"; DROP TABLE docs; --', 'pg_catalog.pg_class', 'information_schema.tables', ''):
            self.assertEqual(self.get('rows', table=table).status_code, 404, table)
        for ordering in ('nope', 'id; DROP TABLE docs', '-', 'name desc'):
            self.assertEqual(self.get('rows', table='docs', ordering=ordering).status_code, 400, ordering)
        self.assertEqual(self.get('rows', table='docs', page='x').status_code, 400)
        self.assertEqual(len(self.page()['rows']), 5)

    def test_search_finds_text_in_any_column_ignoring_case(self):
        self.assertEqual(self.names(search='CHARL'), ['charlie'])
        self.assertEqual(self.names(search='note 4'), ['bravo'])
        self.assertEqual(self.page(search='charl')['total'], 1)
        self.assertEqual(self.page(search='zzz')['rows'], [])

    def test_search_treats_percent_and_underscore_literally(self):
        self.sql(self.base_db, "UPDATE docs SET note = '100% done_ok' WHERE id = 1")
        self.assertEqual(self.names(search='100%'), ['delta'])
        self.assertEqual(self.names(search='done_ok'), ['delta'])
        self.assertEqual(self.names(search='%'), ['delta'])
        self.assertEqual(self.names(search='_'), ['delta'])  # the only row containing an underscore

    def test_search_does_not_look_inside_files(self):
        self.sql(self.base_db, 'UPDATE docs SET body = %s WHERE id = 2', (psycopg2.Binary(b'secretword'),))
        self.assertEqual(self.names(search='secretword'), [])
        self.assertEqual(self.names(search=b'secretword'.hex()), [])  # nor in the hex a file looks like as text

    def test_a_search_that_takes_too_long_is_stopped_with_a_clear_message(self):
        self.sql(self.base_db, "INSERT INTO docs SELECT g + 1000, 'n' || g, 'big', NULL, NULL, NULL FROM generate_series(1, 200000) g")
        with mock.patch.object(baseline_browser, 'SEARCH_TIMEOUT_MS', 1):
            response = self.get('rows', table='docs', search='zzz-nothing')
        self.assertEqual(response.status_code, 400)
        self.assertIn('took too long', response.data['error'])

    def test_values_keep_their_exact_types(self):
        self.sql(self.base_db, "UPDATE docs SET at = '2026-11-27 08:00:06.237335+00', body = %s WHERE id = 1", (psycopg2.Binary(PDF),))
        row = next(r for r in self.page()['rows'] if r['values']['id'] == 1)['values']
        self.assertEqual(row['at'], '2026-11-27T08:00:06.237335+00:00')
        self.assertEqual(row['meta'], {'n': 1})
        self.assertEqual((row['body']['kind'], row['body']['size']), ('pdf', len(PDF)))
        self.assertNotIn(PDF.hex(), str(self.page()))

    def test_long_text_is_cut_in_the_list_but_complete_in_the_row(self):
        self.sql(self.base_db, 'UPDATE docs SET note = %s WHERE id = 1', (LONG,))
        listed = next(r for r in self.page()['rows'] if r['values']['id'] == 1)
        cell = listed['values']['note']
        self.assertEqual((cell['__truncated__'], cell['length']), (True, 5000))
        full = self.get('row', table='docs', ctid=listed['ctid']).data
        self.assertEqual(full['values']['note'], LONG)


class RowViewTests(BaselineBase):
    def ctid_of(self, row_id):
        return next(r['ctid'] for r in self.page()['rows'] if r['values']['id'] == row_id)

    def test_a_row_comes_back_whole_with_its_history(self):
        batch = SyncBatch.objects.create(source_filename='d.dump', dump_file='x', uploaded_by=self.admin)
        record = D.objects.create(
            batch=batch, tracked_table=self.track_one(), tier_at_diff_time='Critical', natural_key={'id': 2},
            change_type=D.CHANGE_CONFLICT, status=D.STATUS_ACCEPTED, resolved_at=timezone.now(), resolution_note='checked',
            new_value={'id': 2},
        )
        from vault_review.models import DiffRecordDecision
        for user in (self.admin, self.rev):
            DiffRecordDecision.objects.create(diff_record=record, actor=user, decision='accepted')
        D.objects.create(batch=batch, tracked_table=self.track_one(), tier_at_diff_time='Critical', natural_key={'id': 3},
                         change_type=D.CHANGE_NEW, status=D.STATUS_ACCEPTED, resolved_at=timezone.now(), new_value={'id': 3})
        data = self.get('row', table='docs', ctid=self.ctid_of(2)).data
        self.assertEqual(data['values']['name'], 'alpha')
        self.assertEqual(len(data['history']), 1)  # row 3's history is not row 2's
        self.assertEqual((data['history'][0]['change_type'], data['history'][0]['note']), ('conflict', 'checked'))
        self.assertEqual(sorted(data['history'][0]['decided_by']), ['ada', 'rev'])

    def test_a_row_that_never_changed_has_no_history(self):
        self.assertEqual(self.get('row', table='docs', ctid=self.ctid_of(1)).data['history'], [])

    def test_bad_row_locations_are_refused(self):
        for ctid in ('', 'x', "(0,1);DROP TABLE docs", '(1,2', '0,1'):
            self.assertEqual(self.get('row', table='docs', ctid=ctid).status_code, 400, ctid)
        self.assertEqual(self.get('row', table='docs', ctid='(99,99)').status_code, 404)
        self.assertEqual(self.get('row', table='nope', ctid='(0,1)').status_code, 404)

    def test_a_file_is_served_for_viewing_and_a_download_is_recorded(self):
        self.sql(self.base_db, 'UPDATE docs SET body = %s WHERE id = 1', (psycopg2.Binary(PDF),))
        ctid = self.ctid_of(1)
        shown = self.get('file', table='docs', ctid=ctid, column='body')
        self.assertEqual((shown.status_code, shown.content, shown['Content-Type']), (200, PDF, 'application/pdf'))
        self.assertTrue(shown['Content-Disposition'].startswith('inline'))
        self.assertFalse(AuditLogEntry.objects.filter(action='baseline_file_downloaded').exists())
        saved = self.get('file', table='docs', ctid=ctid, column='body', download=1)
        self.assertTrue(saved['Content-Disposition'].startswith('attachment; filename="docs-body.pdf"'))
        self.assertEqual(AuditLogEntry.objects.get(action='baseline_file_downloaded').details['table'], 'docs')

    def test_only_file_columns_can_be_fetched_as_files(self):
        ctid = self.ctid_of(1)
        self.assertEqual(self.get('file', table='docs', ctid=ctid, column='note').status_code, 400)
        self.assertEqual(self.get('file', table='docs', ctid=ctid, column='nope').status_code, 400)
        self.assertEqual(self.get('file', table='docs', ctid=ctid, column='body').status_code, 404)  # no file in this row


class AuditTests(BaselineBase):
    def test_opening_a_table_is_recorded_but_turning_the_page_is_not(self):
        self.page(page_size=2)
        self.assertEqual(AuditLogEntry.objects.filter(action='baseline_table_viewed').count(), 1)
        self.page(page_size=2, page=2)
        self.assertEqual(AuditLogEntry.objects.filter(action='baseline_table_viewed').count(), 1)

    def test_a_search_and_a_sort_are_recorded_with_what_was_asked(self):
        self.page(search='alpha', ordering='-name')
        entry = AuditLogEntry.objects.get(action='baseline_table_viewed')
        self.assertEqual((entry.actor, entry.details['table'], entry.details['search'], entry.details['ordering']),
                         (self.admin, 'docs', 'alpha', '-name'))
        self.assertEqual(audit_text.describe(entry), 'opened the baseline table docs (searched for "alpha")')

    def test_opening_a_row_is_recorded_with_its_key(self):
        ctid = self.page()['rows'][0]['ctid']
        self.get('row', table='docs', ctid=ctid)
        entry = AuditLogEntry.objects.get(action='baseline_row_viewed')
        self.assertEqual(entry.details['key'], {'id': 1})
        self.assertEqual(audit_text.describe(entry), 'viewed a row of the baseline table docs (id = 1)')

    def test_failed_requests_are_not_recorded_as_views(self):
        self.get('rows', table='nope')
        self.get('row', table='docs', ctid='bad')
        self.assertFalse(AuditLogEntry.objects.filter(action__startswith='baseline_').exists())

    def test_the_entries_show_under_integrity_in_the_audit_log(self):
        for action in ('baseline_table_viewed', 'baseline_row_viewed', 'baseline_file_downloaded'):
            self.assertEqual(audit_text.category_of(action), 'integrity')
        self.assertEqual(audit_text.category_of('baseline_seed_uploaded'), 'uploads')  # existing grouping unchanged
