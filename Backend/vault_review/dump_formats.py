"""Telling the kinds of PostgreSQL dump apart, and reading an archive's own metadata.

pg_dump can write three formats the Vault accepts:

* plain  -- a text file of SQL, loaded with psql (this was the Vault's only format at first);
* custom -- a compressed binary archive (`pg_dump -Fc`, usually named *.dump), loaded with pg_restore;
* tar    -- an uncompressed archive (`pg_dump -Ft`), also loaded with pg_restore.

The kind is decided by the file's *contents*, never its name: a *.dump file is not necessarily an
archive and a *.sql file is not necessarily text.

An archive also carries facts about itself -- exactly when it was made, which database it came from,
which PostgreSQL versions were involved -- that a plain file doesn't. `pg_restore --list` prints them
(and the table of contents) without restoring anything, so they are read from there.
"""
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime

PLAIN = 'plain'
CUSTOM = 'custom'
TAR = 'tar'
ARCHIVE_FORMATS = (CUSTOM, TAR)

LIST_TIMEOUT_SECONDS = 300


class ArchiveInvalid(ValueError):
    """The file can't be read as a PostgreSQL archive; the message is shown to the user."""


def detect_format(head):
    """Format from the first bytes of a file (at least the first 512)."""
    if head.startswith(b'PGDMP'):
        return CUSTOM
    if len(head) >= 262 and head[257:262] == b'ustar':
        return TAR
    return PLAIN


def detect_file(path):
    with open(path, 'rb') as handle:
        return detect_format(handle.read(512))


@dataclass
class ArchiveInfo:
    format: str
    database: str = ''
    created_at: datetime = None          # as printed by pg_dump: local time of the machine that made it
    server_version: str = ''             # the PostgreSQL server the data came from
    dump_tool_version: str = ''          # the pg_dump that wrote it
    toc_entries: int = 0
    tables: list = field(default_factory=list)  # public table names

    def as_dict(self):
        """JSON-safe summary kept with the upload (the table names themselves are not stored)."""
        return {
            'format': self.format,
            'database': self.database,
            'created_at': self.created_at.isoformat(sep=' ') if self.created_at else '',
            'server_version': self.server_version,
            'dump_tool_version': self.dump_tool_version,
            'toc_entries': self.toc_entries,
            'tables_in_archive': len(self.tables),
        }


_HEADER = {
    'created_at': re.compile(r'^;\s*Archive created at (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)'),
    'database': re.compile(r'^;\s*dbname: (.+)$'),
    'toc_entries': re.compile(r'^;\s*TOC Entries: (\d+)'),
    'server_version': re.compile(r'^;\s*Dumped from database version: (.+)$'),
    'dump_tool_version': re.compile(r'^;\s*Dumped by pg_dump version: (.+)$'),
}
# "123; 1259 16421 TABLE public student_student fusion_admin" (a TABLE DATA entry is not a table).
# The name may contain spaces, so it is everything between the schema and the final owner word.
_TABLE_ENTRY = re.compile(r'^\d+; \d+ \d+ TABLE (?!DATA)(\S+) (.+) (\S+)$')


def parse_listing(text, fmt=CUSTOM):
    info = ArchiveInfo(format=fmt)
    for line in text.splitlines():
        if line.startswith(';'):
            for key, pattern in _HEADER.items():
                match = pattern.match(line)
                if not match:
                    continue
                value = match.group(1).strip()
                if key == 'created_at':
                    info.created_at = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
                elif key == 'toc_entries':
                    info.toc_entries = int(value)
                else:
                    setattr(info, key, value)
            continue
        match = _TABLE_ENTRY.match(line)
        if match and match.group(1) == 'public':
            info.tables.append(match.group(2))
    return info


def _friendly(stderr):
    lowered = stderr.lower()
    if 'text format dump' in lowered or 'not a valid archive' in lowered or 'does not appear to be a valid archive' in lowered:
        return 'This file is not a PostgreSQL archive.'
    if 'unsupported version' in lowered:
        return (
            "This archive was made by a newer PostgreSQL than this server's pg_restore can read. "
            'Install the matching (or a newer) PostgreSQL client tools, or ask for the dump to be made again.'
        )
    last = next((line.strip() for line in reversed(stderr.splitlines()) if line.strip()), '')
    return f'This PostgreSQL archive could not be read. It may be damaged or cut off. ({last[:200]})'


def list_archive(path, fmt=CUSTOM):
    """Read an archive's header and contents list without restoring anything.

    Raises ArchiveInvalid if pg_restore can't make sense of it."""
    try:
        result = subprocess.run(
            ['pg_restore', '--list', str(path)], capture_output=True, text=True, errors='replace',
            timeout=LIST_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        raise ArchiveInvalid(
            'pg_restore was not found on this server, so archives (.dump files) cannot be read. '
            'Install the PostgreSQL client tools and make sure they are on the PATH.'
        ) from None
    except subprocess.TimeoutExpired:
        raise ArchiveInvalid('Reading this archive took too long; it may be damaged.') from None
    if result.returncode != 0:
        raise ArchiveInvalid(_friendly(result.stderr))
    return parse_listing(result.stdout, fmt)
