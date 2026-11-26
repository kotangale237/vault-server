"""Instant checks on an uploaded file, before anything is stored or restored.

The aim is to turn "I picked the wrong file" into a clear message right away,
instead of a silent empty result or a flood of fake differences later. Each
message says what is wrong and what to do about it.
"""
import hashlib

HEAD_BYTES = 64 * 1024

# A plain-format pg_dump always has one of these near the top.
_SQL_MARKERS = ('postgresql database dump', 'copy ', 'create table', 'insert into')


class UploadRejected(ValueError):
    """The file can't be a plain PostgreSQL dump; the message is shown to the user."""


def inspect_upload(uploaded_file):
    """Check the file looks like a plain-text PostgreSQL dump and return its SHA-256.

    Raises UploadRejected otherwise. Only reads the file; the caller saves it."""
    if uploaded_file.size == 0:
        raise UploadRejected('The file is empty.')

    digest = hashlib.sha256()
    head = b''
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
        if len(head) < HEAD_BYTES:
            head += chunk[:HEAD_BYTES - len(head)]
    uploaded_file.seek(0)

    if head.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise UploadRejected(
            'This file is saved as UTF-16 text, which is what PowerShell\'s ">" redirection produces. '
            'Export the dump again using pg_dump\'s -f option (pg_dump ... -f dump.sql) instead of ">".'
        )
    if head.startswith(b'\x1f\x8b'):
        raise UploadRejected('This file is compressed (gzip). Extract it first and upload the .sql file inside.')
    if head.startswith(b'PK\x03\x04'):
        raise UploadRejected('This looks like a zip file (or an Excel/Office document), not a database dump.')
    if head.startswith(b'PGDMP'):
        raise UploadRejected(
            'This is a PostgreSQL custom-format dump. Vault needs a plain SQL dump '
            '(pg_dump with --format=plain, the default).'
        )
    if b'\x00' in head:
        raise UploadRejected('This file contains binary data, so it is not a plain SQL dump.')

    text = head.decode('utf-8', errors='ignore').lower()
    if not any(marker in text for marker in _SQL_MARKERS):
        raise UploadRejected(
            'This does not look like a PostgreSQL dump (no table definitions or data found at the start). '
            'Check that you picked the right file.'
        )
    return digest.hexdigest()
