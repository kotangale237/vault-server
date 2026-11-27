"""Dump upload -> staging restore -> diff engine -> baseline apply.

The Vault never defines Django models for Fusion's tables (which tables
matter is config data, see TrackedTable), so everything here talks to
Postgres directly via psycopg2 instead of the ORM.
"""
import json
import logging
import os
import re
import subprocess
import threading
import time
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone
from psycopg2 import sql

from . import decision_memory, dump_formats, integrity
from .dump_safety import validate_dump_file
from .json_encoding import ExactJSONEncoder
from .models import AuditLogEntry, DiffRecord, SyncBatch, TrackedTable

logger = logging.getLogger(__name__)


def _db_creds():
    cfg = settings.DATABASES['default']
    return {'user': cfg['USER'], 'password': cfg['PASSWORD'], 'host': cfg['HOST'], 'port': cfg['PORT']}


def _baseline_db_name():
    return settings.DATABASES['baseline']['NAME']


def _staging_db_name(batch_id):
    return f'vault_staging_{batch_id}'


@contextmanager
def _connection(dbname):
    conn = psycopg2.connect(dbname=dbname, **_db_creds())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def baseline_connection():
    """One reusable connection to the baseline, for callers that would
    otherwise open-and-close a connection per table/row in a loop."""
    conn = psycopg2.connect(dbname=_baseline_db_name(), **_db_creds())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _maintenance_connection():
    """Connect to the `postgres` maintenance DB -- CREATE/DROP DATABASE can't run inside a transaction."""
    conn = psycopg2.connect(dbname='postgres', **_db_creds())
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()


def _run(args, input_text=None):
    creds = _db_creds()
    env = {**os.environ, 'PGPASSWORD': creds['password']}
    result = subprocess.run(args, env=env, input=input_text, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f'{args[0]} failed (exit {result.returncode}): {result.stderr[-4000:]}')
    return result.stdout


def _run_capture(args, input_text=None):
    """Like _run, but also hands back stderr (psql reports SQL errors there while still exiting 0)."""
    creds = _db_creds()
    env = {**os.environ, 'PGPASSWORD': creds['password']}
    result = subprocess.run(args, env=env, input=input_text, capture_output=True, text=True, errors='replace')
    if result.returncode != 0:
        raise RuntimeError(f'{args[0]} failed (exit {result.returncode}): {result.stderr[-4000:]}')
    return result.stdout, result.stderr


# Errors a real Fusion dump always produces when restored somewhere else, and that
# lose no data: the original owner role doesn't exist here, or the dump was made
# by a newer PostgreSQL that sets a parameter this one doesn't know.
_BENIGN_RESTORE_ERRORS = (
    re.compile(r'role ".*" does not exist'),
    # PostgreSQL 16+ words the same "OWNER TO <role>" failure this way when the role
    # exists on this server but the loading user can't act as it.
    re.compile(r'must be able to SET ROLE ".*"'),
    re.compile(r'unrecognized configuration parameter'),
)


def classify_restore_errors(stderr):
    """Split psql's error output into harmless ones and ones that may mean lost data."""
    total, ignored, unexpected = 0, 0, []
    for line in stderr.splitlines():
        if 'ERROR:' not in line:
            continue
        total += 1
        message = line.split('ERROR:', 1)[1].strip()
        if any(pattern.search(message) for pattern in _BENIGN_RESTORE_ERRORS):
            ignored += 1
        elif len(unexpected) < 20:
            unexpected.append(line.strip()[:300])
    return {'total': total, 'ignored': ignored, 'unexpected_count': total - ignored, 'unexpected': unexpected}


def create_staging_database(db_name):
    with _maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(db_name)))


def drop_database(db_name, attempts=3):
    for attempt in range(1, attempts + 1):
        try:
            with _maintenance_connection() as conn, conn.cursor() as cur:
                # Refuse-to-drop-while-connected guard: terminate lingering backends first --
                # but only this role's own. Someone else's session (a database viewer a person
                # has open, say) isn't ours to kill, and trying aborts the whole drop with a
                # permission error; leaving it lets the retry below handle it instead.
                cur.execute(
                    'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                    'WHERE datname = %s AND pid <> pg_backend_pid() AND usename = current_user',
                    (db_name,),
                )
                cur.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(db_name)))
            return
        except psycopg2.errors.ObjectInUse:
            # pg_terminate_backend() signals termination but doesn't wait for
            # it to complete, so a DROP immediately after can still lose the
            # race against the connection actually closing.
            if attempt == attempts:
                raise
            time.sleep(1)


def restore_dump(db_name, dump_file_path):
    """Load a dump into `db_name` and report any errors. Both formats the Vault accepts go through
    here (see dump_formats.py): plain SQL via psql, PostgreSQL archives (*.dump) via pg_restore."""
    if dump_formats.detect_file(dump_file_path) in dump_formats.ARCHIVE_FORMATS:
        return _restore_archive(db_name, dump_file_path)
    # A plain file is a script psql will run, so this is the one place that must
    # refuse one carrying psql meta-commands (\! shell, \c, \i, ...).
    validate_dump_file(dump_file_path)
    creds = _db_creds()
    _, stderr = _run_capture([
        'psql', '-X', '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'],
        '-d', db_name, '-v', 'ON_ERROR_STOP=0', '-f', str(dump_file_path),
    ])
    return classify_restore_errors(stderr)


def _restore_archive(db_name, archive_path):
    """pg_restore an archive. Unlike a plain file, an archive is not a script: pg_restore sends its
    SQL straight to the server, so there are no psql meta-commands to worry about. The contents
    list is read first, which also refuses a file that is not an archive at all."""
    dump_formats.list_archive(archive_path)
    creds = _db_creds()
    env = {**os.environ, 'PGPASSWORD': creds['password']}
    result = subprocess.run(
        ['pg_restore', '--no-owner', '--no-privileges', '--no-tablespaces',
         '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'], '-d', db_name, str(archive_path)],
        env=env, capture_output=True, text=True, errors='replace',
    )
    # Exit code 1 with "errors ignored on restore" means it carried on past some errors (reported
    # below); anything else is a failure to restore at all.
    carried_on = result.returncode == 1 and 'errors ignored on restore' in result.stderr
    if result.returncode != 0 and not carried_on:
        raise RuntimeError(f'pg_restore failed (exit {result.returncode}): {result.stderr[-4000:]}')
    return classify_restore_errors(result.stderr)


def baseline_is_empty():
    with _connection(_baseline_db_name()) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
        return cur.fetchone()[0] == 0


def _baseline_export_filename_for_today(export_dir):
    date_part = timezone.localtime().strftime('%d_%m_%y')
    base_name = f'fusion_{date_part}'
    candidate = f'{base_name}.sql'
    if not os.path.exists(os.path.join(export_dir, candidate)):
        return candidate

    version = 1
    while True:
        candidate = f'{base_name}_{version:02d}.sql'
        if not os.path.exists(os.path.join(export_dir, candidate)):
            return candidate
        version += 1


def create_baseline_export():
    """Dump the current baseline DB to MEDIA_ROOT/baseline_exports."""
    if baseline_is_empty():
        raise ValueError('Baseline is empty -- nothing to export.')

    export_dir = os.path.join(settings.MEDIA_ROOT, 'baseline_exports')
    os.makedirs(export_dir, exist_ok=True)
    filename = _baseline_export_filename_for_today(export_dir)
    output_path = os.path.join(export_dir, filename)
    creds = _db_creds()

    try:
        _run([
            'pg_dump', '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'],
            '-d', _baseline_db_name(), '--no-owner', '--no-privileges', '-f', output_path,
        ])
    except Exception:
        if os.path.exists(output_path):
            os.remove(output_path)
        raise

    return output_path, filename


def _table_exists(conn, table_name):
    # An exact-name lookup. (to_regclass('Course') would fold the name to lower case and wrongly report
    # Fusion's capitalised tables as absent.)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name = %s)",
            (table_name,),
        )
        return cur.fetchone()[0]


def _table_columns(conn, table_name):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
            (table_name,),
        )
        return [row[0] for row in cur.fetchall()]


def _detect_unique_key(conn, table_name):
    """A real UNIQUE constraint already defined on this table in Postgres
    (not the primary key) -- an authoritative natural key straight from
    Fusion's own schema, needing no guesswork. Picks the smallest such
    constraint if more than one exists; returns None if there isn't one."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.conkey, c.oid
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE c.contype = 'u' AND n.nspname = 'public' AND t.relname = %s
            """,
            (table_name,),
        )
        rows = cur.fetchall()
        if not rows:
            return None
        conkey, oid = min(rows, key=lambda r: len(r[0]))
        cur.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = "
            "(SELECT conrelid FROM pg_constraint WHERE oid = %s) AND attnum = ANY(%s) "
            "ORDER BY array_position(%s, attnum)",
            (oid, conkey, conkey),
        )
        return [row[0] for row in cur.fetchall()]


def _detect_primary_key(conn, table_name):
    """The table's primary key columns, in order, or None.

    Fusion's tables are Django tables: most have only the auto-increment id and no UNIQUE constraint
    (in the real database, half of them). The id is still a perfectly good identity for comparing one
    database with itself over time. A row deleted and re-created gets a new id, which shows up as
    missing + new, as it should."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.attname
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
            JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
            WHERE c.contype = 'p' AND n.nspname = 'public' AND t.relname = %s
            ORDER BY k.ord
            """,
            (table_name,),
        )
        columns = [row[0] for row in cur.fetchall()]
    return columns or None


def detect_row_key(conn, table_name):
    """What identifies a row: a real UNIQUE constraint if there is one (a business key), otherwise the
    primary key. None only for a table with neither."""
    return _detect_unique_key(conn, table_name) or _detect_primary_key(conn, table_name)


def discover_tables():
    """Tables in the baseline, with row counts and an auto-detected natural
    key -- all over a single connection instead of one per table, since this
    runs across every table in the database (hundreds, typically)."""
    with _connection(_baseline_db_name()) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )
        table_names = [row[0] for row in cur.fetchall()]

        results = []
        for name in table_names:
            cur.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(name)))
            row_count = cur.fetchone()[0]
            key = detect_row_key(conn, name)
            results.append({'table_name': name, 'row_count': row_count, 'natural_key_columns': key or []})
        return results


def drop_all_foreign_keys(conn):
    """Baseline is a reference/comparison archive, not a live transactional
    system -- it shouldn't enforce cross-table referential integrity, and
    doing so actively breaks independent dual-control review: a child row
    (e.g. a student record) can legitimately get approved before its parent
    row (e.g. the linked user account) has been, since each tracked table's
    pending changes are reviewed on its own. Idempotent -- fine to call
    repeatedly, a no-op once there's nothing left to drop."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT t.relname, c.conname
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE c.contype = 'f' AND n.nspname = 'public'
        """)
        constraints = cur.fetchall()
    with conn.cursor() as cur:
        for table, name in constraints:
            cur.execute(sql.SQL('ALTER TABLE {} DROP CONSTRAINT {}').format(
                sql.Identifier(table), sql.Identifier(name),
            ))
    conn.commit()


def _ensure_baseline_table(baseline_conn, table_name, staging_db_name):
    """Clone just the schema (no data) for a tracked table from staging into
    baseline the first time it's seen -- the baseline starts out empty, with
    no schema of its own for any Fusion table."""
    if _table_exists(baseline_conn, table_name):
        return
    creds = _db_creds()
    schema_sql = _run([
        'pg_dump', '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'],
        '-d', staging_db_name, '--schema-only', '--no-owner', '--no-privileges', '-t', table_name,
    ])
    _run([
        'psql', '-h', creds['host'], '-p', str(creds['port']), '-U', creds['user'], '-d', _baseline_db_name(),
    ], input_text=schema_sql)
    drop_all_foreign_keys(baseline_conn)


def _bytes_to_hex(value):
    # psycopg2 returns bytea columns as memoryview, which is neither
    # hashable nor JSON-serializable -- Django's JSONField encoder can't
    # store it as-is ("Object of type memoryview is not JSON serializable").
    # Converting to hex still compares correctly (identical bytes -> identical
    # hex string) without needing a special case anywhere else.
    if isinstance(value, memoryview):
        return value.tobytes().hex()
    if isinstance(value, bytes):
        return value.hex()
    return value


def _fetch_rows(conn, table_name):
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(table_name)))
        return [{k: _bytes_to_hex(v) for k, v in row.items()} for row in cur.fetchall()]


def _hashable(value):
    # psycopg2 returns json/jsonb columns as native dicts/lists, which can't
    # sit inside a tuple used as a dict key (this bit a whole-row-identity
    # table with a jsonb column in production -- "unhashable type: 'dict'").
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str)
    return value


def _row_key(row, key_columns):
    return tuple(_hashable(row.get(col)) for col in key_columns)


def _without_ignored(row, ignored_columns):
    return {k: v for k, v in row.items() if k not in ignored_columns}


def _rows_equal(row_a, row_b, ignored_columns):
    """Compare two rows treating a column that's simply absent (baseline's
    schema hasn't caught up with a column Fusion added later) the same as
    one present with a null value -- both mean "no data here." Without
    this, a schema-only difference would flag every single row of a table
    as a conflict, forever, even when nothing meaningful actually changed."""
    a = _without_ignored(row_a, ignored_columns)
    b = _without_ignored(row_b, ignored_columns)
    return all(a.get(k) == b.get(k) for k in set(a) | set(b))


def _ensure_columns_exist(conn, table_name, columns):
    """Add any columns a row needs that baseline's table doesn't have yet --
    schema was cloned once, on first sight (see _ensure_baseline_table), but
    Fusion's live schema can grow columns afterward. Without this, inserting
    or updating a row with a newer column fails outright at the SQL level
    (not just a display/comparison quirk like _rows_equal handles) --
    "column ... does not exist". Added as TEXT since baseline only needs to
    store/compare/display values, not enforce a particular type."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s", (table_name,),
        )
        existing = {row[0] for row in cur.fetchall()}
    missing = [c for c in columns if c not in existing]
    if not missing:
        return
    with conn.cursor() as cur:
        for col in missing:
            cur.execute(sql.SQL('ALTER TABLE {} ADD COLUMN {} TEXT').format(
                sql.Identifier(table_name), sql.Identifier(col),
            ))
    conn.commit()


class StaleChange(Exception):
    """The baseline no longer looks the way it did when this difference was reviewed, so applying the
    decision could overwrite or delete something the reviewers never saw. The message is shown to them."""


def _column_types(conn, table_name):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s", (table_name,),
        )
        return dict(cur.fetchall())


def _adapt_value(value, data_type):
    """Turn a value kept as JSON back into something the column accepts.

    A row is stored as plain JSON, which flattens types: objects and lists arrive as dict/list (which the
    driver would refuse, or turn into a PostgreSQL array), and binary data arrives as a hex string (which
    would be stored as the *text* of the hex, corrupting it silently)."""
    if value is None:
        return None
    if data_type in ('json', 'jsonb'):
        return psycopg2.extras.Json(value)
    if data_type == 'bytea' and isinstance(value, str):
        try:
            return bytes.fromhex(value)
        except ValueError:
            return value
    if isinstance(value, dict) or (isinstance(value, list) and data_type != 'ARRAY'):
        return json.dumps(value)  # a structured value arriving in a plain text column
    return value


def _where(key_columns, key_values, types):
    """WHERE clause identifying a row by its key. NULL needs IS NULL (= NULL never matches), and the form
    `col = value` is kept for everything else so the table's index on the key can be used."""
    parts, params = [], []
    for column, value in zip(key_columns, key_values):
        ident = sql.Identifier(column)
        if value is None:
            parts.append(sql.SQL('{} IS NULL').format(ident))
        elif types.get(column) in ('json', 'jsonb'):
            parts.append(sql.SQL('{}::jsonb = %s::jsonb').format(ident))
            params.append(psycopg2.extras.Json(value))
        else:
            parts.append(sql.SQL('{} = %s').format(ident))
            params.append(_adapt_value(value, types.get(column)))
    return sql.SQL(' AND ').join(parts), params


def _select_rows(conn, table_name, key_columns, key_values, types):
    where, params = _where(key_columns, key_values, types)
    query = sql.SQL('SELECT * FROM {} WHERE {} FOR UPDATE').format(sql.Identifier(table_name), where)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]


def _as_stored(row):
    """A row as it would be kept on a review item: the same JSON trip, so the two can be compared."""
    return json.loads(json.dumps(row, cls=ExactJSONEncoder))


def _present(row, ignored):
    # An absent column and a NULL one mean the same ("no data here"), as everywhere else.
    return {k: v for k, v in row.items() if k not in ignored and v is not None}


def _matches_reviewed(current_row, reviewed_row, ignored):
    return _present(_as_stored(current_row), ignored) == _present(reviewed_row, ignored)


def _insert_baseline_row(conn, table_name, row, key_columns=(), key_values=()):
    columns = list(row.keys())
    _ensure_columns_exist(conn, table_name, columns)
    types = _column_types(conn, table_name)
    if key_columns and _select_rows(conn, table_name, key_columns, key_values, types):
        conn.rollback()
        raise StaleChange('A row with this key is now in the baseline already, so it was not added a second time.')
    query = sql.SQL('INSERT INTO {} ({}) VALUES ({}) RETURNING *').format(
        sql.Identifier(table_name),
        sql.SQL(', ').join(map(sql.Identifier, columns)),
        sql.SQL(', ').join([sql.Placeholder()] * len(columns)),
    )
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(query, [_adapt_value(row[c], types.get(c)) for c in columns])
        stored = [dict(r) for r in cur.fetchall()]
    conn.commit()
    return [], stored  # (removed rows, added rows) as the database stored them


def _update_baseline_row(conn, table_name, key_columns, key_values, new_row, reviewed_old=None, ignored=()):
    _ensure_columns_exist(conn, table_name, list(new_row.keys()))
    types = _column_types(conn, table_name)
    before = _select_rows(conn, table_name, key_columns, key_values, types)
    if len(before) != 1:
        conn.rollback()
        raise StaleChange(
            'The baseline row is no longer there, so it was not changed.' if not before
            else 'The key now matches several baseline rows, so nothing was changed.'
        )
    if reviewed_old is not None and not _matches_reviewed(before[0], reviewed_old, ignored):
        conn.rollback()
        raise StaleChange('The baseline row changed after this difference was found, so it was not overwritten.')
    set_columns = [c for c in new_row if c not in key_columns]  # the key is what finds the row; it is never rewritten
    if not set_columns:
        conn.rollback()
        return before, before
    set_clause = sql.SQL(', ').join(sql.SQL('{} = %s').format(sql.Identifier(c)) for c in set_columns)
    where, where_params = _where(key_columns, key_values, types)
    query = sql.SQL('UPDATE {} SET {} WHERE {} RETURNING *').format(sql.Identifier(table_name), set_clause, where)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(query, [_adapt_value(new_row[c], types.get(c)) for c in set_columns] + where_params)
        after = [dict(r) for r in cur.fetchall()]
    conn.commit()
    return before, after


def _delete_baseline_row(conn, table_name, key_columns, key_values, reviewed_old=None, ignored=()):
    types = _column_types(conn, table_name)
    current = _select_rows(conn, table_name, key_columns, key_values, types)
    if not current:
        conn.rollback()
        return [], []  # already gone: what was decided has effectively happened
    if reviewed_old is not None and not all(_matches_reviewed(row, reviewed_old, ignored) for row in current):
        conn.rollback()
        raise StaleChange('The baseline row changed after this difference was found, so it was not removed.')
    where, params = _where(key_columns, key_values, types)
    query = sql.SQL('DELETE FROM {} WHERE {} RETURNING *').format(sql.Identifier(table_name), where)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(query, params)
        deleted = [dict(r) for r in cur.fetchall()]
    conn.commit()
    return deleted, []


def _diff_table(batch, tracked_table, staging_conn, baseline_conn, staging_db_name):
    table_name = tracked_table.table_name
    if not _table_exists(staging_conn, table_name):
        # This particular dump doesn't include a table the Vault otherwise
        # tracks (a partial export, a table renamed/dropped upstream, ...).
        # One missing table shouldn't take the whole batch down -- skip it,
        # the rest of the tracked tables still get diffed normally.
        logger.info('Batch %s: %s not present in this upload, skipping', batch.id, table_name)
        return

    _ensure_baseline_table(baseline_conn, table_name, staging_db_name)
    ignored_cols = tracked_table.ignored_columns

    key_cols = tracked_table.natural_key_columns or detect_row_key(staging_conn, table_name)
    if not key_cols:
        # Neither a configured key nor a unique/primary key in the table -- fall back to whole-row identity (every
        # non-ignored column together) so the table is still diffable
        # rather than silently skipped. Less precise: changing even one
        # field makes a row look like a delete+insert instead of a clean
        # conflict, since the "key" itself no longer matches.
        key_cols = [c for c in _table_columns(staging_conn, table_name) if c not in ignored_cols]
    staging_by_key = {_row_key(r, key_cols): r for r in _fetch_rows(staging_conn, table_name)}
    baseline_by_key = {_row_key(r, key_cols): r for r in _fetch_rows(baseline_conn, table_name)}

    memory = decision_memory.TableMemory.load(tracked_table)
    new_records = []
    stats = {
        'baseline_rows': len(baseline_by_key), 'dump_rows': len(staging_by_key),
        'new': 0, 'conflict': 0, 'missing': 0,          # every difference found
        'fresh': {'new': 0, 'conflict': 0, 'missing': 0},  # of those, not already decided / waiting
    }

    def consider(natural_key, change_type, baseline_row, staging_row):
        stats[change_type] += 1
        action, pair, row_key = memory.classify(
            tracked_table.id, natural_key, baseline_row, staging_row, ignored_cols, table_name,
        )
        if action != 'new':
            return  # already decided earlier, or still waiting from an earlier upload
        stats['fresh'][change_type] += 1
        new_records.append(DiffRecord(
            batch=batch, tracked_table=tracked_table, tier_at_diff_time=tracked_table.tier.name,
            natural_key=natural_key, change_type=change_type, old_value=baseline_row, new_value=staging_row,
            status=DiffRecord.STATUS_PENDING, pair_hash=pair, row_key_hash=row_key,
        ))

    for key, row in staging_by_key.items():
        natural_key = dict(zip(key_cols, key))
        baseline_row = baseline_by_key.get(key)
        if baseline_row is None:
            # New rows wait for a manual accept/reject like everything else --
            # including on the very first sync, where every row is "new"
            # against an empty baseline. See apply_resolution() for where an
            # accepted new row actually gets inserted.
            consider(natural_key, DiffRecord.CHANGE_NEW, None, row)
        elif not _rows_equal(row, baseline_row, ignored_cols):
            consider(natural_key, DiffRecord.CHANGE_CONFLICT, baseline_row, row)

    for key, row in baseline_by_key.items():
        if key not in staging_by_key:
            consider(dict(zip(key_cols, key)), DiffRecord.CHANGE_MISSING, row, None)

    decision_memory.bulk_create_records(new_records, batch)
    return memory.finish(batch), stats


def run_diff_with_stats(batch, staging_conn, baseline_conn, staging_db_name):
    """Diff every active tracked table against the baseline, all or nothing.

    One transaction: if any table fails, no partial set of differences is left
    behind in the review queue (and earlier uploads' items aren't half-marked
    superseded). Returns (summary for the batch, {table name: statistics})."""
    summary = {'new_pending': 0, 'known': 0, 'carried_over': 0, 'superseded': 0}
    table_stats = {}
    with transaction.atomic():
        for tracked_table in TrackedTable.objects.filter(is_active=True).select_related('tier'):
            result = _diff_table(batch, tracked_table, staging_conn, baseline_conn, staging_db_name)
            if result:  # None means the table isn't in this upload
                counts, stats = result
                decision_memory.add_counts(summary, counts)
                table_stats[tracked_table.table_name] = stats
    return summary, table_stats


def run_diff(batch, staging_conn, baseline_conn, staging_db_name):
    return run_diff_with_stats(batch, staging_conn, baseline_conn, staging_db_name)[0]


def apply_resolution(diff_record, conn=None):
    """Write a reviewer's decision through to the baseline. Only a new row
    being accepted, a conflict being accepted, and a missing row being
    removed touch the baseline -- rejecting a new/conflicting row or
    retaining a missing one is a deliberate no-op (nothing needs to change,
    or the baseline already holds the value being kept).

    The row is found by the exact identity the difference was found under (diff_record.natural_key),
    not by whatever the table's key settings say today. Before anything is overwritten or deleted the
    baseline row is checked to still be what the reviewers saw; if not, StaleChange is raised and
    nothing is written.

    Pass an existing connection (see baseline_connection()) when calling
    this in a loop -- e.g. bulk-approving hundreds of new rows -- instead of
    opening one per row."""
    table_name = diff_record.tracked_table.table_name
    key = diff_record.natural_key or {}
    key_columns, key_values = list(key.keys()), list(key.values())
    all_ignored = set(diff_record.tracked_table.ignored_columns)
    # A column that identifies the row is never left out of what is written, even if it is "ignored" when
    # comparing: leaving the id out would give the new row a different id than Fusion's, and it would
    # look new again at every upload.
    written_ignored = all_ignored - set(key_columns)

    owns_connection = conn is None
    if owns_connection:
        conn = psycopg2.connect(dbname=_baseline_db_name(), **_db_creds())
    try:
        changed = None
        if diff_record.change_type == DiffRecord.CHANGE_NEW and diff_record.status == DiffRecord.STATUS_ACCEPTED:
            row = _without_ignored(diff_record.new_value, written_ignored)
            changed = _insert_baseline_row(conn, table_name, row, key_columns, key_values)
        elif diff_record.change_type == DiffRecord.CHANGE_CONFLICT and diff_record.status == DiffRecord.STATUS_ACCEPTED:
            new_row = _without_ignored(diff_record.new_value, written_ignored)
            changed = _update_baseline_row(
                conn, table_name, key_columns, key_values, new_row, diff_record.old_value, all_ignored,
            )
        elif diff_record.change_type == DiffRecord.CHANGE_MISSING and diff_record.status == DiffRecord.STATUS_REMOVED:
            changed = _delete_baseline_row(conn, table_name, key_columns, key_values, diff_record.old_value, all_ignored)
        if changed:
            # Mirror the write into the integrity ledger, so it isn't later
            # mistaken for tampering. See integrity.py.
            integrity.record_change(table_name, removed_rows=changed[0], added_rows=changed[1])
    finally:
        if owns_connection:
            conn.close()


def process_batch(batch_id, skip_gate=False):
    """Load an upload into a scratch database, diff it against the baseline, and
    either let it into review or hold it for an admin's confirmation (see
    upload_gate.py). `skip_gate` is set only when an admin has confirmed it."""
    from . import upload_gate

    close_old_connections()
    batch = SyncBatch.objects.get(id=batch_id)
    staging_db = _staging_db_name(batch.id)
    try:
        batch.status = SyncBatch.STATUS_STAGING
        batch.staging_db_name = staging_db
        batch.save(update_fields=['status', 'staging_db_name'])

        upload_gate.check_free_space(batch.dump_file.size)
        create_staging_database(staging_db)
        restore_report = restore_dump(staging_db, batch.dump_file.path)

        batch.status = SyncBatch.STATUS_DIFFING
        batch.save(update_fields=['status'])

        creds = _db_creds()
        staging_conn = psycopg2.connect(dbname=staging_db, **creds)
        baseline_conn = psycopg2.connect(dbname=_baseline_db_name(), **creds)
        try:
            result = upload_gate.diff_with_gate(
                batch, staging_conn, baseline_conn, staging_db, restore_report, skip_gate=skip_gate,
            )
        finally:
            staging_conn.close()
            baseline_conn.close()

        batch.preflight = result.report
        if result.held:
            batch.status = SyncBatch.STATUS_AWAITING
            batch.save(update_fields=['status', 'preflight'])
            AuditLogEntry.objects.create(
                actor=None, action='batch_held_for_confirmation', batch=batch,
                details={'warnings': [w['code'] for w in result.report['warnings']]},
            )
        else:
            batch.status = SyncBatch.STATUS_DIFFED
            batch.diff_summary = result.summary
            batch.save(update_fields=['status', 'diff_summary', 'preflight'])
            AuditLogEntry.objects.create(actor=None, action='batch_diffed', batch=batch, details=result.summary)
    except Exception as exc:  # noqa: BLE001 -- must never let a background thread die silently
        logger.exception('Sync batch %s failed', batch.id)
        batch.status = SyncBatch.STATUS_FAILED
        batch.error_message = str(exc)[:5000]
        batch.save(update_fields=['status', 'error_message'])
    finally:
        try:
            drop_database(staging_db)
        except Exception:
            logger.exception('Failed to drop staging database %s', staging_db)
        close_old_connections()


def start_batch_processing(batch_id, skip_gate=False):
    # A plain background thread is enough for a single-operator internal
    # tool with infrequent syncs; revisit with a real task queue (Celery,
    # as Fusion itself uses) if that stops being true.
    threading.Thread(target=process_batch, args=(batch_id, skip_gate), daemon=True).start()


def seed_baseline(batch_id):
    """Load a dump straight into the baseline, no staging/diff/review --
    only for establishing the *first* trusted reference point, when there's
    nothing yet to compare against. Guarded to refuse running against a
    baseline that already holds data, since this bypasses every review step
    the normal upload path has."""
    close_old_connections()
    batch = SyncBatch.objects.get(id=batch_id)
    try:
        if not baseline_is_empty():
            raise RuntimeError('Baseline already has data -- use Upload instead of Set Baseline.')

        batch.status = SyncBatch.STATUS_STAGING
        batch.save(update_fields=['status'])

        restore_report = restore_dump(_baseline_db_name(), batch.dump_file.path)
        # There is no review step for the first baseline, so loading errors are
        # recorded on the batch for the admin to see rather than blocking it.
        batch.preflight = {'restore_errors': restore_report}

        with baseline_connection() as conn:
            drop_all_foreign_keys(conn)

        # The first reviewed dump is the root of trust: fingerprint it now.
        integrity.rebuild_ledger()

        batch.status = SyncBatch.STATUS_SEEDED
        batch.save(update_fields=['status', 'preflight'])
    except Exception as exc:  # noqa: BLE001
        logger.exception('Baseline seed for batch %s failed', batch.id)
        batch.status = SyncBatch.STATUS_FAILED
        batch.error_message = str(exc)[:5000]
        batch.save(update_fields=['status', 'error_message'])
    finally:
        close_old_connections()


def start_baseline_seed(batch_id):
    threading.Thread(target=seed_baseline, args=(batch_id,), daemon=True).start()
