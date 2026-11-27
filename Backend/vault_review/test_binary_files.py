"""PDFs, photos and signatures held in database columns: how they are recognised, summarised and served."""
import hashlib

from django.test import SimpleTestCase

from vault_review import audit_text, binary_files
from vault_review.models import AuditLogEntry, DiffRecord, UserProfile
from vault_review.test_apply_correctness import ApplyBase
from vault_review.test_roles import client_for, make_user

D = DiffRecord
PDF = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n'
JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + b'\x01' * 50
JPEG_B = b'\xff\xd8\xff\xe1\x00\x10Exif\x00' + b'\x02' * 50
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 20
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
HTML = b'<html><script>alert(1)</script></html>'


class RecognisingFilesTests(SimpleTestCase):
    def test_files_are_recognised_by_their_own_first_bytes(self):
        self.assertEqual(binary_files.sniff_mime(PDF), 'application/pdf')
        self.assertEqual(binary_files.sniff_mime(JPEG), 'image/jpeg')
        self.assertEqual(binary_files.sniff_mime(PNG), 'image/png')
        self.assertEqual(binary_files.sniff_mime(b'GIF89a' + b'\x00' * 10), 'image/gif')
        self.assertEqual(binary_files.sniff_mime(b'RIFF\x00\x00\x00\x00WEBPVP8 '), 'image/webp')

    def test_anything_else_is_just_a_binary_file(self):
        # SVG and HTML can carry scripts, so they are never treated as something to display.
        for data in (SVG, HTML, b'\x00\x00\x00\x18ftypmp42', b'', b'plain text'):
            self.assertEqual(binary_files.sniff_mime(data), 'application/octet-stream')
            self.assertEqual(binary_files.kind_of(binary_files.sniff_mime(data)), 'other')

    def test_a_signature_buried_inside_other_data_does_not_make_it_a_pdf_or_picture(self):
        # Only the very start of a file says what it is: a web page that merely mentions "%PDF-" is not a PDF.
        for data in (b'<html>%PDF-1.4</html>', b'junk' + PDF, b'junk' + JPEG, b'\x00' + PNG):
            self.assertEqual(binary_files.sniff_mime(data), 'application/octet-stream', data[:12])

    def test_a_summary_has_the_size_type_and_fingerprint_but_not_the_data(self):
        info = binary_files.describe(PDF)
        self.assertEqual((info['size'], info['mime'], info['kind']), (len(PDF), 'application/pdf', 'pdf'))
        self.assertEqual(info['sha256'], hashlib.sha256(PDF).hexdigest())
        self.assertTrue(info[binary_files.BINARY_MARK])
        self.assertNotIn(PDF.hex(), str(info))

    def test_only_binary_columns_are_summarised_and_the_original_row_is_untouched(self):
        row = {'id': 1, 'body': PDF.hex(), 'note': PDF.hex()}  # same text in a text column stays text
        summary = binary_files.summarise_row(row, {'body'})
        self.assertEqual(summary['note'], PDF.hex())
        self.assertEqual(summary['body']['kind'], 'pdf')
        self.assertEqual(row['body'], PDF.hex())

    def test_empty_and_invalid_values_are_left_alone(self):
        self.assertEqual(binary_files.summarise_row({'body': None}, {'body'}), {'body': None})
        self.assertEqual(binary_files.summarise_row({'body': 'not hex!'}, {'body'}), {'body': 'not hex!'})
        self.assertIsNone(binary_files.summarise_row(None, {'body'}))
        self.assertIsNone(binary_files.from_hex('zz'))
        self.assertIsNone(binary_files.from_hex(12))


class FileOnAChangeTests(ApplyBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.auditor = make_user('aud', UserProfile.ROLE_AUDITOR)

    def setUp(self):
        super().setUp()
        self.both('CREATE TABLE docs (id integer PRIMARY KEY, body bytea, note text)')
        self.track('docs')

    def record(self, kind):
        return DiffRecord.objects.get(change_type=kind)

    def listing(self, user=None):
        response = client_for(user or self.admin).get('/api/diff-records/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['results']

    def file(self, record, user=None, **params):
        return client_for(user or self.admin).get(f'/api/diff-records/{record.pk}/file/', params)

    def new_row_with(self, data, note='n'):
        self.put(self.stg_db, 'docs', {'id': 1, 'body': data, 'note': note})
        self.upload()
        return self.record(D.CHANGE_NEW)

    # --- what the list and the window receive ---

    def test_the_review_item_carries_a_summary_instead_of_the_hex(self):
        self.new_row_with(PDF)
        value = self.listing()[0]['new_value']
        self.assertEqual(value['note'], 'n')
        self.assertEqual((value['body']['kind'], value['body']['size']), ('pdf', len(PDF)))
        self.assertNotIn(PDF.hex(), str(self.listing()))

    def test_what_is_stored_for_approval_is_still_the_exact_data(self):
        record = self.new_row_with(PDF)
        self.assertEqual(DiffRecord.objects.get(pk=record.pk).new_value['body'], PDF.hex())
        self.approve(record)
        self.assertEqual(self.rows(self.base_db, 'docs')[0]['body'], PDF.hex())

    def test_a_changed_picture_is_marked_changed_and_the_two_fingerprints_differ(self):
        self.put(self.base_db, 'docs', {'id': 1, 'body': JPEG, 'note': 'n'})
        self.put(self.stg_db, 'docs', {'id': 1, 'body': JPEG_B, 'note': 'n'})
        self.upload()
        item = self.listing()[0]
        self.assertEqual(item['changed_fields'], ['body'])
        self.assertNotEqual(item['old_value']['body']['sha256'], item['new_value']['body']['sha256'])

    def test_an_unchanged_picture_next_to_a_changed_note_has_equal_fingerprints(self):
        self.put(self.base_db, 'docs', {'id': 1, 'body': JPEG, 'note': 'old'})
        self.put(self.stg_db, 'docs', {'id': 1, 'body': JPEG, 'note': 'new'})
        self.upload()
        item = self.listing()[0]
        self.assertEqual(item['changed_fields'], ['note'])
        self.assertEqual(item['old_value']['body']['sha256'], item['new_value']['body']['sha256'])

    def test_a_row_without_a_file_still_lists(self):
        self.new_row_with(None)
        self.assertIsNone(self.listing()[0]['new_value']['body'])

    # --- the file itself ---

    def test_a_pdf_is_served_as_a_pdf_that_a_browser_may_show(self):
        response = self.file(self.new_row_with(PDF), side='new', column='body')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, PDF)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response['Content-Disposition'].startswith('inline'))
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertIn('sandbox', response['Content-Security-Policy'])
        self.assertFalse(AuditLogEntry.objects.filter(action='diff_record_file_downloaded').exists())

    def test_the_old_side_of_a_conflict_is_available_too(self):
        self.put(self.base_db, 'docs', {'id': 1, 'body': JPEG, 'note': 'n'})
        self.put(self.stg_db, 'docs', {'id': 1, 'body': JPEG_B, 'note': 'n'})
        self.upload()
        record = self.record(D.CHANGE_CONFLICT)
        self.assertEqual(self.file(record, side='old', column='body').content, JPEG)
        self.assertEqual(self.file(record, side='new', column='body').content, JPEG_B)

    def test_a_download_is_an_attachment_with_a_sensible_name_and_is_recorded(self):
        record = self.new_row_with(PNG)
        response = self.file(record, side='new', column='body', download='1')
        self.assertTrue(response['Content-Disposition'].startswith('attachment; filename="docs-1-body-new.png"'))
        entry = AuditLogEntry.objects.get(action='diff_record_file_downloaded')
        self.assertEqual(entry.actor, self.admin)
        self.assertEqual(entry.details['sha256'], hashlib.sha256(PNG).hexdigest())
        self.assertIn('downloaded the uploaded file in column body of docs: id = 1', audit_text.describe(entry))

    def test_a_file_that_is_not_a_safe_type_is_never_shown_in_the_browser(self):
        for data in (SVG, HTML, b'\x00\x00\x00\x18ftypmp42'):
            self.sql(self.stg_db, 'DELETE FROM docs')
            DiffRecord.objects.all().delete()
            record = self.new_row_with(data)
            response = self.file(record, side='new', column='body')  # asked to show it, not download it
            self.assertEqual(response['Content-Type'], 'application/octet-stream')
            self.assertTrue(response['Content-Disposition'].startswith('attachment'), data)
            self.assertEqual(response.content, data)

    def test_the_type_comes_from_the_bytes_not_from_the_column(self):
        # A PDF sitting in a "photo" column (this happens in Fusion's data) is still a PDF.
        self.assertEqual(self.file(self.new_row_with(PDF), side='new', column='body')['Content-Type'], 'application/pdf')

    def test_bad_requests_are_refused(self):
        record = self.new_row_with(PDF)
        self.assertEqual(self.file(record, side='sideways', column='body').status_code, 400)
        self.assertEqual(self.file(record, side='new', column='note').status_code, 400)    # not a file column
        self.assertEqual(self.file(record, side='new', column='nope').status_code, 400)
        self.assertEqual(self.file(record, side='new').status_code, 400)
        self.assertEqual(self.file(record, side='old', column='body').status_code, 404)    # a new row has no old side

    def test_a_row_with_no_file_gives_404(self):
        record = self.new_row_with(None)
        self.assertEqual(self.file(record, side='new', column='body').status_code, 404)

    def test_everyone_who_can_read_changes_can_open_files_but_signed_out_cannot(self):
        record = self.new_row_with(PDF)
        for user in (self.admin, self.rev, self.auditor):
            self.assertEqual(self.file(record, user, side='new', column='body').status_code, 200, user.username)
        from rest_framework.test import APIClient
        response = APIClient().get(f'/api/diff-records/{record.pk}/file/', {'side': 'new', 'column': 'body'})
        self.assertIn(response.status_code, (401, 403))
