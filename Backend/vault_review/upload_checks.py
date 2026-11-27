"""Instant checks on an uploaded file, before anything is stored or restored.

The aim is to turn "I picked the wrong file" into a clear message right away,
instead of a silent empty result or a flood of fake differences later. Each
message says what is wrong and what to do about it.

Two kinds of dump are accepted (see dump_formats.py): plain SQL text, and PostgreSQL archives
(`pg_dump -Fc`, usually *.dump). Which one a file is comes from its contents, not its name.
"""
import hashlib
import os
import tempfile
from dataclasses import dataclass

from . import dump_formats

HEAD_BYTES = 64 * 1024

# A plain-format pg_dump always has one of these near the top.
_SQL_MARKERS = ('postgresql database dump', 'copy ', 'create table', 'insert into')


class UploadRejected(ValueError):
    """The file can't be a PostgreSQL dump; the message is shown to the user."""


@dataclass
class UploadInfo:
    sha256: str
    format: str                    # dump_formats.PLAIN / CUSTOM / TAR
    archive: object = None         # dump_formats.ArchiveInfo for archives, else None


def inspect_upload(uploaded_file):
    """Check the file looks like a PostgreSQL dump and describe it (fingerprint, format, archive facts).

    Raises UploadRejected otherwise. Only reads the file; the caller saves it."""
    if uploaded_file.size == 0:
        raise UploadRejected('The file is empty.')

    digest = hashlib.sha256()
    head = b''
    kind = None
    scratch = None  # an archive is copied here as it is read, so pg_restore can open it by name
    scratch_path = None
    try:
        for chunk in uploaded_file.chunks():
            digest.update(chunk)
            if len(head) < HEAD_BYTES:
                head += chunk[:HEAD_BYTES - len(head)]
            if kind is None:
                kind = dump_formats.detect_format(chunk[:512])
                if kind in dump_formats.ARCHIVE_FORMATS:
                    handle, scratch_path = tempfile.mkstemp(suffix='.dump')
                    scratch = os.fdopen(handle, 'wb')
            if scratch is not None:
                scratch.write(chunk)
        uploaded_file.seek(0)

        if kind in dump_formats.ARCHIVE_FORMATS:
            scratch.close()
            scratch = None
            try:
                archive = dump_formats.list_archive(scratch_path, kind)
            except dump_formats.ArchiveInvalid as exc:
                raise UploadRejected(str(exc)) from None
            return UploadInfo(sha256=digest.hexdigest(), format=kind, archive=archive)
    finally:
        if scratch is not None:
            scratch.close()
        if scratch_path:
            try:
                os.remove(scratch_path)
            except OSError:
                pass

    if head.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise UploadRejected(
            'This file is saved as UTF-16 text, which is what PowerShell\'s ">" redirection produces. '
            'Export the dump again using pg_dump\'s -f option (pg_dump ... -f dump.sql) instead of ">".'
        )
    if head.startswith(b'\x1f\x8b'):
        raise UploadRejected('This file is compressed (gzip). Extract it first and upload the file inside.')
    if head.startswith(b'PK\x03\x04'):
        raise UploadRejected('This looks like a zip file (or an Excel/Office document), not a database dump.')
    if b'\x00' in head:
        raise UploadRejected('This file contains binary data, so it is not a plain SQL dump or a PostgreSQL archive.')

    text = head.decode('utf-8', errors='ignore').lower()
    if not any(marker in text for marker in _SQL_MARKERS):
        raise UploadRejected(
            'This does not look like a PostgreSQL dump (no table definitions or data found at the start). '
            'Check that you picked the right file.'
        )
    return UploadInfo(sha256=digest.hexdigest(), format=dump_formats.PLAIN)
