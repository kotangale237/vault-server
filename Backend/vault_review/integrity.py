"""Baseline integrity ledger: detect baseline changes that bypassed review.

Every write the Vault itself makes to the baseline (an approved new row, an
accepted conflict, a confirmed removal, or the initial seed) also updates a
ledger of signed per-row fingerprints in the Vault's own database. Verifying
re-reads the baseline and compares it to that ledger: a row that's present but
not in the ledger, or in the ledger but gone, was changed some other way --
direct SQL, a crafted dump, a compromised account.

Fingerprints are HMAC-SHA256 under settings.INTEGRITY_KEY, which lives in the
environment rather than the database, so someone who can only reach the
database can't forge ledger entries to cover their tracks.

Not covered: schema changes (columns added/altered) -- only row contents.
"""
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections import Counter

import psycopg2.extras
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from psycopg2 import sql

from .models import AuditLogEntry, BaselineRowHash, IntegrityCheck

logger = logging.getLogger(__name__)

SAMPLE_ROWS_PER_TABLE = 20
FETCH_BATCH = 5000


def _jsonable(value):
    if isinstance(value, (memoryview, bytes)):
        return bytes(value).hex()
    return value


def row_digest(table_name, row):
    """Signed fingerprint of one row.

    NULL columns are left out, so adding a column (all NULL for existing rows)
    doesn't change any fingerprint -- the same equivalence the diff engine uses.
    The table name is signed in too, so a row can't be moved between tables.
    """
    present = {k: _jsonable(v) for k, v in row.items() if v is not None}
    canonical = json.dumps(present, sort_keys=True, separators=(',', ':'), default=str)
    message = f'{table_name}\x00{canonical}'.encode('utf-8')
    return hmac.new(settings.INTEGRITY_KEY.encode('utf-8'), message, hashlib.sha256).hexdigest()


# --- ledger writes ---------------------------------------------------------

def _ledger_add(table_name, digest):
    updated = BaselineRowHash.objects.filter(table_name=table_name, row_hash=digest).update(count=F('count') + 1)
    if updated:
        return
    try:
        with transaction.atomic():
            BaselineRowHash.objects.create(table_name=table_name, row_hash=digest, count=1)
    except IntegrityError:  # created concurrently between the update and the insert
        BaselineRowHash.objects.filter(table_name=table_name, row_hash=digest).update(count=F('count') + 1)


def _ledger_remove(table_name, digest):
    BaselineRowHash.objects.filter(table_name=table_name, row_hash=digest).update(count=F('count') - 1)
    BaselineRowHash.objects.filter(table_name=table_name, row_hash=digest, count__lte=0).delete()


def record_change(table_name, removed_rows=(), added_rows=()):
    """Mirror one baseline write into the ledger. Rows must be exactly as the
    database stored them (RETURNING *), not the values that were sent -- the
    two can differ in type formatting, which would look like tampering later."""
    for row in removed_rows:
        _ledger_remove(table_name, row_digest(table_name, row))
    for row in added_rows:
        _ledger_add(table_name, row_digest(table_name, row))


def ledger_is_empty():
    return not BaselineRowHash.objects.exists()


# --- baseline reads --------------------------------------------------------

def _baseline_tables(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
        )
        return [r[0] for r in cur.fetchall()]


def _stream_rows(conn, table_name):
    """Yield rows without loading the whole table: a server-side cursor."""
    with conn.cursor(name=f'integrity_{uuid.uuid4().hex}', cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.itersize = FETCH_BATCH
        cur.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(table_name)))
        yield from cur


def _observed_counts(conn, table_name):
    counts = Counter()
    for row in _stream_rows(conn, table_name):
        counts[row_digest(table_name, row)] += 1
    return counts


def _ledger_counts(table_name):
    return Counter(dict(BaselineRowHash.objects.filter(table_name=table_name).values_list('row_hash', 'count')))


def _sample_unexpected(conn, table_name, unexpected):
    samples = []
    for row in _stream_rows(conn, table_name):
        if row_digest(table_name, row) in unexpected:
            samples.append({k: _jsonable(v) for k, v in row.items()})
            if len(samples) >= SAMPLE_ROWS_PER_TABLE:
                break
    return samples


# --- build / verify --------------------------------------------------------

@transaction.atomic
def rebuild_ledger():
    """Fingerprint the whole baseline as it stands. Only for establishing trust
    from scratch: right after the baseline is seeded from a reviewed first
    dump, or the one-time initialisation of an existing baseline. Running it
    later would bless whatever is in there, tampering included."""
    from . import pipeline

    BaselineRowHash.objects.all().delete()
    total = 0
    with pipeline.baseline_connection() as conn:
        for table_name in _baseline_tables(conn):
            counts = _observed_counts(conn, table_name)
            BaselineRowHash.objects.bulk_create(
                [BaselineRowHash(table_name=table_name, row_hash=h, count=c) for h, c in counts.items()],
                batch_size=2000,
            )
            total += sum(counts.values())
    return total


def _diff_table(conn, table_name):
    observed = _observed_counts(conn, table_name)
    ledger = _ledger_counts(table_name)
    unexpected = observed - ledger   # in the baseline, not accounted for by the ledger
    missing = ledger - observed      # the ledger says it should be there, but it isn't
    return observed, unexpected, missing


def _vanished_tables(current_tables):
    """Tables the ledger knows rows for that the baseline no longer has."""
    ledger_tables = set(BaselineRowHash.objects.values_list('table_name', flat=True).distinct())
    return sorted(ledger_tables - set(current_tables))


def verify_baseline(check, recheck_delay=2.0):
    """Compare the baseline with the ledger and fill in `check`.

    A mismatch is re-examined after a short pause before it's reported: an
    approval being applied at the same moment writes the baseline and the
    ledger a few milliseconds apart, and shouldn't raise a false alarm."""
    from . import pipeline

    problems = []
    rows_checked = 0
    try:
        if ledger_is_empty():
            check.status = IntegrityCheck.STATUS_ERROR
            check.details = {'error': 'No ledger yet -- initialise it first (nothing to compare against).'}
            return check

        with pipeline.baseline_connection() as conn:
            tables = _baseline_tables(conn)
            suspect = []
            for table_name in tables:
                observed, unexpected, missing = _diff_table(conn, table_name)
                rows_checked += sum(observed.values())
                if unexpected or missing:
                    suspect.append(table_name)

            vanished_tables = _vanished_tables(tables)
            if suspect or vanished_tables:
                time.sleep(recheck_delay)
                vanished_tables = _vanished_tables(_baseline_tables(conn))
            for table_name in suspect:
                _, unexpected, missing = _diff_table(conn, table_name)
                if not (unexpected or missing):
                    continue  # it was a write in flight, now settled
                problems.append({
                    'table': table_name,
                    'unexpected_rows': sum(unexpected.values()),
                    'missing_rows': sum(missing.values()),
                    'unexpected_samples': _sample_unexpected(conn, table_name, set(unexpected)),
                })

        check.tables_checked = len(tables)
        check.rows_checked = rows_checked
        if problems or vanished_tables:
            check.status = IntegrityCheck.STATUS_TAMPERED
            check.details = {'tables_with_differences': problems, 'tables_missing_from_baseline': vanished_tables}
        else:
            check.status = IntegrityCheck.STATUS_OK
            check.details = {}
    except Exception as exc:  # noqa: BLE001 -- a failed check must be recorded, never silently lost
        logger.exception('Integrity check %s failed to run', check.pk)
        check.status = IntegrityCheck.STATUS_ERROR
        check.details = {'error': str(exc)[:2000]}
    finally:
        check.finished_at = timezone.now()
        check.save()
        if check.status in (IntegrityCheck.STATUS_TAMPERED, IntegrityCheck.STATUS_ERROR):
            AuditLogEntry.objects.create(
                actor=check.triggered_by, action=f'integrity_check_{check.status}',
                details={'check_id': check.pk, 'summary': _summary(check)},
            )
    return check


def _summary(check):
    if check.status == IntegrityCheck.STATUS_TAMPERED:
        return [f"{p['table']}: {p['unexpected_rows']} unexpected, {p['missing_rows']} missing"
                for p in check.details.get('tables_with_differences', [])] + \
               [f'{t}: table gone' for t in check.details.get('tables_missing_from_baseline', [])]
    return check.details.get('error', '')


def run_check_in_background(check_id):
    """Same pattern as the sync pipeline: a plain thread is enough for an
    occasional, operator-triggered check."""
    import threading

    from django.db import close_old_connections

    def _run():
        close_old_connections()
        try:
            verify_baseline(IntegrityCheck.objects.get(pk=check_id))
        finally:
            close_old_connections()

    threading.Thread(target=_run, daemon=True).start()
