"""Read-only access to what the baseline holds, for the Baseline screen.

Nothing here writes. Table and column names only ever come from the baseline's own schema (a request that
names something else is refused), values are always passed as query parameters, and every query has a time
limit so a huge table cannot hang the server. Binary files are summarised exactly as on a review item and
fetched one at a time; long text is cut in lists and complete in the single-row view.
"""
import re
from contextlib import contextmanager

import psycopg2
import psycopg2.errors
import psycopg2.extras
from psycopg2 import sql

from vault_review import binary_files, pipeline

PAGE_SIZE_MAX = 100
LIST_TRUNCATE_AT = 2000      # characters of text kept per cell in a list; the row view has it all
LIST_PREVIEW = 300
COUNT_TIMEOUT_MS = 4000
PAGE_TIMEOUT_MS = 8000
SEARCH_TIMEOUT_MS = 8000

_CTID = re.compile(r'^\(\d+,\d+\)$')
_ROW_ID = '__vault_ctid'


class TableNotFound(Exception):
    pass


class BadRequest(Exception):
    pass


class TooSlow(Exception):
    pass


@contextmanager
def _open():
    """A connection to the baseline that is read-only at the database level, whatever the code does."""
    conn = psycopg2.connect(dbname=pipeline._baseline_db_name(), **pipeline._db_creds())
    try:
        conn.set_session(readonly=True, autocommit=True)
        yield conn
    finally:
        conn.close()


def _timeout(cur, ms):
    cur.execute(f'SET statement_timeout = {int(ms)}')


def _columns(conn, table):
    """[(name, data_type)] in table order; TableNotFound if the baseline has no such table."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT c.column_name, c.data_type FROM information_schema.columns c "
            "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
            "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.table_name = %s "
            "ORDER BY c.ordinal_position", (table,),
        )
        found = cur.fetchall()
    if not found:
        raise TableNotFound(table)
    return found


def list_tables():
    """Every table in the baseline: name, columns, exact row count (None if it took too long)."""
    with _open() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT t.table_name, count(c.column_name) FROM information_schema.tables t "
            "LEFT JOIN information_schema.columns c ON c.table_schema = t.table_schema AND c.table_name = t.table_name "
            "WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE' GROUP BY t.table_name ORDER BY lower(t.table_name)"
        )
        tables = [{'name': name, 'columns': columns} for name, columns in cur.fetchall()]
        _timeout(cur, COUNT_TIMEOUT_MS)
        for table in tables:
            try:
                cur.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table['name'])))
                table['rows'] = cur.fetchone()[0]
            except psycopg2.errors.QueryCanceled:
                table['rows'] = None
    return tables


def _order_sql(conn, table, columns, ordering):
    names = [c for c, _ in columns]
    if ordering:
        column = ordering[1:] if ordering.startswith('-') else ordering
        if column not in names:
            raise BadRequest(f'"{column}" is not a column of this table.')
        direction = sql.SQL(' DESC') if ordering.startswith('-') else sql.SQL('')
        return sql.SQL(' ORDER BY {}{} NULLS LAST, ctid').format(sql.Identifier(column), direction)
    key = pipeline.detect_row_key(conn, table)
    if key:
        return sql.SQL(' ORDER BY {}, ctid').format(sql.SQL(', ').join(sql.Identifier(k) for k in key))
    return sql.SQL(' ORDER BY ctid')


def _search_sql(columns, search):
    """WHERE clause matching the text on any non-binary column, and its parameter."""
    if not search:
        return sql.SQL(''), []
    text_columns = [sql.SQL('{}::text').format(sql.Identifier(c)) for c, t in columns if t != 'bytea']
    if not text_columns:
        return sql.SQL(' WHERE false'), []
    escaped = search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return sql.SQL(" WHERE concat_ws(' ', {}) ILIKE %s").format(sql.SQL(', ').join(text_columns)), [f'%{escaped}%']


def _shape(raw, columns, truncate):
    """A database row as JSON-safe values: exact types, files summarised, long text optionally cut."""
    bytea = {c for c, t in columns if t == 'bytea'}
    row = {k: pipeline._bytes_to_hex(v) for k, v in raw.items()}
    row = binary_files.summarise_row(row, bytea)
    row = pipeline._as_stored(row)
    if truncate:
        for k, v in row.items():
            if isinstance(v, str) and len(v) > LIST_TRUNCATE_AT:
                row[k] = {'__truncated__': True, 'length': len(v), 'preview': v[:LIST_PREVIEW]}
    return row


def fetch_rows(table, page=1, page_size=50, search='', ordering=''):
    page_size = max(1, min(int(page_size), PAGE_SIZE_MAX))
    page = max(1, int(page))
    with _open() as conn:
        columns = _columns(conn, table)
        order = _order_sql(conn, table, columns, ordering)
        where, params = _search_sql(columns, search)
        ident = sql.Identifier(table)
        timeout = SEARCH_TIMEOUT_MS if search else PAGE_TIMEOUT_MS
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                _timeout(cur, timeout)
                # One row beyond the page tells us whether there is a next page without counting everything.
                cur.execute(
                    sql.SQL('SELECT ctid::text AS {}, * FROM {}{}{} LIMIT %s OFFSET %s').format(
                        sql.Identifier(_ROW_ID), ident, where, order),
                    [*params, page_size + 1, (page - 1) * page_size],
                )
                fetched = cur.fetchall()
            total = None
            with conn.cursor() as cur:
                _timeout(cur, COUNT_TIMEOUT_MS)
                try:
                    cur.execute(sql.SQL('SELECT count(*) FROM {}{}').format(ident, where), params)
                    total = cur.fetchone()[0]
                except psycopg2.errors.QueryCanceled:
                    total = None
        except psycopg2.errors.QueryCanceled:
            raise TooSlow('That took too long. Try a more specific search, or open a smaller table.')
        key = pipeline.detect_row_key(conn, table)
    rows = []
    for raw in fetched[:page_size]:
        ctid = raw.pop(_ROW_ID)
        rows.append({'ctid': ctid, 'values': _shape(raw, columns, truncate=True)})
    return {
        'columns': [{'name': c, 'type': t} for c, t in columns],
        'key_columns': list(key or []),
        'rows': rows, 'page': page, 'page_size': page_size,
        'total': total, 'has_more': len(fetched) > page_size,
    }


def _checked_ctid(ctid):
    if not isinstance(ctid, str) or not _CTID.match(ctid):
        raise BadRequest('That is not a row location.')
    return ctid


def fetch_row(table, ctid):
    """One complete row (nothing cut), and which columns identify it. TableNotFound if there is no such row."""
    ctid = _checked_ctid(ctid)
    with _open() as conn:
        columns = _columns(conn, table)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            _timeout(cur, PAGE_TIMEOUT_MS)
            cur.execute(sql.SQL('SELECT * FROM {} WHERE ctid = %s::tid').format(sql.Identifier(table)), (ctid,))
            raw = cur.fetchone()
        key = pipeline.detect_row_key(conn, table)
    if raw is None:
        raise TableNotFound(f'{table} {ctid}')
    return {
        'columns': [{'name': c, 'type': t} for c, t in columns],
        'key_columns': list(key or []),
        'values': _shape(dict(raw), columns, truncate=False),
    }


def fetch_file(table, ctid, column):
    """The bytes of one binary column of one row."""
    ctid = _checked_ctid(ctid)
    with _open() as conn:
        columns = _columns(conn, table)
        if dict(columns).get(column) != 'bytea':
            raise BadRequest(f'"{column}" is not a file column of this table.')
        with conn.cursor() as cur:
            _timeout(cur, PAGE_TIMEOUT_MS)
            cur.execute(
                sql.SQL('SELECT {} FROM {} WHERE ctid = %s::tid').format(sql.Identifier(column), sql.Identifier(table)),
                (ctid,),
            )
            found = cur.fetchone()
    if found is None or found[0] is None:
        raise TableNotFound(f'{table} {ctid} {column}')
    return bytes(found[0])
