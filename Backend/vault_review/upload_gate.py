"""Pre-flight checks on an upload, and undoing one that got through.

An upload is loaded into a scratch database and compared with the baseline
inside a transaction. Before that transaction is committed, a report is built
and a few "does this look like the right file?" tests run. If any fails, the
transaction is rolled back instead: nothing enters the review queue, and no
item already waiting is touched, until an admin confirms or discards the
upload. A clean upload goes straight through, so a normal day needs no extra
clicks.

Warnings are about what is *new*. A table that has been gone from Fusion for
months, or rows Fusion deleted and the Vault deliberately keeps, would
otherwise trip the same warning on every upload and teach people to click
"Confirm" without reading.

Withdraw is the safety net for a wrong file that looked plausible enough to
pass: it removes that upload's pending items and brings back any earlier items
it had replaced.
"""
import logging
import shutil
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import pipeline
from .models import AuditLogEntry, DiffRecord, DiffSighting, SyncBatch, TrackedTable

logger = logging.getLogger(__name__)

DEFAULTS = {
    'MAX_MISSING_FRACTION': 0.2,   # warn if more than this share of a table's rows newly went missing
    'MAX_CHANGED_FRACTION': 0.5,   # ... or newly changed / appeared
    'MIN_ROWS_FOR_RATIOS': 20,     # tables smaller than this are too small for percentages to mean anything
    'STUCK_BATCH_MINUTES': 30,     # an upload still "in progress" after this long is treated as interrupted
    'FREE_SPACE_FACTOR': 3,        # need this many times the file's size free to load it
}


def _setting(name):
    return {**DEFAULTS, **getattr(settings, 'UPLOAD_GATE', {})}[name]


@dataclass
class GateResult:
    held: bool
    report: dict
    summary: dict


class _HoldForConfirmation(Exception):
    pass


def _public_tables(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        )
        return {row[0] for row in cur.fetchall()}


def _previous_diffed_batch(batch):
    return (
        SyncBatch.objects.filter(batch_type=SyncBatch.TYPE_DIFF, status=SyncBatch.STATUS_DIFFED)
        .exclude(pk=batch.pk).order_by('-uploaded_at').first()
    )


def _pct(part, whole):
    return f'{round(100 * part / whole)}%'


def build_report(batch, staging_conn, baseline_conn, table_stats, restore_report):
    warnings, info = [], []
    previous = _previous_diffed_batch(batch)
    previous_report = (previous.preflight if previous else None) or {}

    active = list(TrackedTable.objects.filter(is_active=True).values_list('table_name', flat=True))
    missing = sorted(name for name in active if name not in table_stats)
    found = len(active) - len(missing)

    # 1. Tracked tables that aren't in this file. Leaving a table out of an
    #    export is also exactly how a change in it would be hidden.
    if active and found == 0:
        warnings.append({
            'code': 'no_tracked_tables',
            'message': f'None of the {len(active)} tracked tables are in this file. It is very likely not a Fusion dump.',
        })
    else:
        newly_missing = [name for name in missing if name not in previous_report.get('tables_missing', [])]
        if newly_missing:
            warnings.append({
                'code': 'tables_missing',
                'message': f'{len(newly_missing)} tracked table(s) are not in this file, so they were not checked at all.',
                'items': newly_missing[:50],
            })

    # 2. Large, sudden shifts inside a table (counting only what is new: not
    #    already decided, not already waiting from an earlier upload).
    min_rows = _setting('MIN_ROWS_FOR_RATIOS')
    mostly_missing, many_changes = [], []
    for name, stats in table_stats.items():
        base = stats['baseline_rows']
        if base < min_rows:
            continue
        fresh = stats['fresh']
        if fresh['missing'] / base > _setting('MAX_MISSING_FRACTION'):
            empty = ' (the table is empty in this file)' if stats['dump_rows'] == 0 else ''
            mostly_missing.append(f"{name}: {fresh['missing']} of {base} rows are missing ({_pct(fresh['missing'], base)}){empty}")
        changed = fresh['conflict'] + fresh['new']
        if changed / base > _setting('MAX_CHANGED_FRACTION'):
            many_changes.append(f'{name}: {changed} rows changed or appeared ({_pct(changed, base)} of {base})')
    if mostly_missing:
        warnings.append({
            'code': 'mostly_missing',
            'message': 'A large share of rows is missing. This can mean a partial dump or the wrong file.',
            'items': mostly_missing[:50],
        })
    if many_changes:
        warnings.append({
            'code': 'many_changes',
            'message': 'A large share of rows changed. This can mean the wrong database or an old dump.',
            'items': many_changes[:50],
        })

    # 3. Table structure changed at Fusion (compared with the last accepted upload,
    #    so a permanent change is reported once, not forever).
    drift = {}
    for name in table_stats:
        staging_cols = set(pipeline._table_columns(staging_conn, name))
        baseline_cols = set(pipeline._table_columns(baseline_conn, name))
        added, removed = sorted(staging_cols - baseline_cols), sorted(baseline_cols - staging_cols)
        if added or removed:
            drift[name] = {'added': added, 'removed': removed}
    previous_drift = previous_report.get('schema_drift', {})
    new_drift = {name: d for name, d in drift.items() if d != previous_drift.get(name)}
    if new_drift:
        warnings.append({
            'code': 'schema_changed',
            'message': 'The structure of some tables differs from the Vault (columns added or removed at Fusion).',
            'items': [
                f"{name}: " + ', '.join(
                    [f'+{c}' for c in d['added']] + [f'-{c}' for c in d['removed']]
                ) for name, d in sorted(new_drift.items())
            ][:50],
        })

    # 4. Errors while loading the file (the harmless ones are not counted).
    restore_report = restore_report or {}
    if restore_report.get('unexpected_count'):
        warnings.append({
            'code': 'restore_errors',
            'message': f"{restore_report['unexpected_count']} error(s) occurred while loading the file; "
                       'some data may not have loaded.',
            'items': restore_report.get('unexpected', [])[:5],
        })

    # 5a. An archive names the database it came from. A different one than last time is the
    #     "wrong file" mistake that otherwise looks plausible.
    source = (batch.preflight or {}).get('source') or {}
    previous_source = previous_report.get('source') or {}
    if source.get('database') and previous_source.get('database') and source['database'] != previous_source['database']:
        warnings.append({
            'code': 'different_database',
            'message': f"This archive came from the database \"{source['database']}\", but the last upload came from "
                       f"\"{previous_source['database']}\".",
        })

    # 5. Things noticed when the file was uploaded (repeat file, older dump).
    upload_warnings = (batch.preflight or {}).get('upload_warnings', [])
    warnings.extend(upload_warnings)

    # Information only: not a reason to stop.
    known_names = set(TrackedTable.objects.values_list('table_name', flat=True))
    new_tables = sorted(_public_tables(staging_conn) - known_names)
    if new_tables:
        info.append({
            'code': 'new_tables',
            'message': f'{len(new_tables)} table(s) in this file are not tracked by the Vault.',
            'items': new_tables[:50],
        })
    if restore_report.get('ignored'):
        info.append({
            'code': 'harmless_errors',
            'message': f"{restore_report['ignored']} harmless loading message(s) ignored (for example, an unknown owner role).",
        })

    ranked = sorted(
        table_stats.items(), key=lambda item: sum(item[1]['fresh'].values()), reverse=True,
    )[:15]
    return {
        'warnings': warnings,
        'info': info,
        'tracked_total': len(active),
        'tracked_found': found,
        'tables_missing': missing,
        'schema_drift': drift,
        'restore_errors': {k: restore_report.get(k) for k in ('total', 'ignored', 'unexpected_count')},
        'upload_warnings': upload_warnings,
        'source': source or None,
        'top_tables': [
            {'table': name, 'baseline_rows': s['baseline_rows'], 'dump_rows': s['dump_rows'], **s['fresh']}
            for name, s in ranked if any(s['fresh'].values())
        ],
    }


def diff_with_gate(batch, staging_conn, baseline_conn, staging_db_name, restore_report=None, skip_gate=False):
    """Diff the upload and decide whether it may enter review.

    Everything happens in one transaction. If the report has warnings (and the
    gate isn't skipped by an admin's confirmation) the transaction is rolled
    back so the review queue and earlier items are left exactly as they were."""
    report = {}
    try:
        with transaction.atomic():
            summary, table_stats = pipeline.run_diff_with_stats(batch, staging_conn, baseline_conn, staging_db_name)
            report = build_report(batch, staging_conn, baseline_conn, table_stats, restore_report)
            if report['warnings'] and not skip_gate:
                raise _HoldForConfirmation
    except _HoldForConfirmation:
        return GateResult(held=True, report=report, summary={})
    return GateResult(held=False, report=report, summary=summary)


# --- keeping uploads from getting stuck ---------------------------------------

def check_free_space(file_size):
    """Best effort: make sure the disk the database lives on can hold the load.
    Needs permission to read the data directory setting; quietly skipped without it."""
    try:
        with pipeline._maintenance_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT setting FROM pg_settings WHERE name = 'data_directory'")
            row = cur.fetchone()
        if not row or not row[0]:
            return
        needed = file_size * _setting('FREE_SPACE_FACTOR')
        free = shutil.disk_usage(row[0]).free
    except Exception:  # noqa: BLE001 -- a failed check must never block an upload on its own
        logger.info('Free-space check skipped', exc_info=True)
        return
    if free < needed:
        raise RuntimeError(
            f'Not enough free disk space to load this file: about {needed // 2**20} MB needed, '
            f'{free // 2**20} MB free on the database drive.'
        )


def recover_stuck_batches():
    """Mark uploads that have been "in progress" too long as failed, and remove
    the scratch database they left behind. Safe to call often (e.g. on every
    upload): it only touches uploads older than the threshold, so a worker that
    is genuinely busy is left alone."""
    cutoff = timezone.now() - timedelta(minutes=_setting('STUCK_BATCH_MINUTES'))
    recovered = []
    for batch in SyncBatch.objects.filter(status__in=SyncBatch.IN_FLIGHT, uploaded_at__lt=cutoff):
        batch.status = SyncBatch.STATUS_FAILED
        batch.error_message = 'This upload was interrupted (the server restarted or the job stalled). Use Retry.'
        batch.save(update_fields=['status', 'error_message'])
        if batch.staging_db_name:
            try:
                pipeline.drop_database(batch.staging_db_name)
            except Exception:  # noqa: BLE001
                logger.exception('Could not drop leftover staging database %s', batch.staging_db_name)
        recovered.append(batch.pk)
    return recovered


# --- undoing an upload ----------------------------------------------------------

class WithdrawError(Exception):
    pass


@transaction.atomic
def withdraw_batch(batch, user, note=''):
    """Undo the most recent upload. Its still-pending items are removed from
    review, decisions on it that left the baseline alone are forgotten, and
    anything it had replaced comes back with its votes. Changes that were
    already applied to the baseline stay: the baseline can't be un-written
    from here."""
    batch = SyncBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.batch_type != SyncBatch.TYPE_DIFF or batch.status != SyncBatch.STATUS_DIFFED:
        raise WithdrawError('Only an upload that is ready for review can be withdrawn.')
    latest = (
        SyncBatch.objects.filter(batch_type=SyncBatch.TYPE_DIFF, status=SyncBatch.STATUS_DIFFED)
        .order_by('-uploaded_at').first()
    )
    if latest.pk != batch.pk:
        raise WithdrawError('Only the most recent upload can be withdrawn.')

    created = DiffRecord.objects.filter(batch=batch)
    removable = created.filter(status__in=[DiffRecord.STATUS_PENDING, *DiffRecord.KNOWN_STATUSES])
    removed = removable.count()
    kept = created.filter(status__in=[DiffRecord.STATUS_ACCEPTED, DiffRecord.STATUS_REMOVED]).count()
    removable.update(status=DiffRecord.STATUS_WITHDRAWN)

    restored = DiffRecord.objects.filter(superseded_by=batch, status=DiffRecord.STATUS_SUPERSEDED)
    restored_count = restored.count()
    restored.update(status=DiffRecord.STATUS_PENDING, superseded_by=None)

    DiffSighting.objects.filter(batch=batch).delete()
    batch.status = SyncBatch.STATUS_WITHDRAWN
    batch.save(update_fields=['status'])
    details = {
        'note': note, 'removed_from_review': removed, 'earlier_items_restored': restored_count,
        'already_applied_and_kept': kept,
    }
    AuditLogEntry.objects.create(actor=user, action='batch_withdrawn', batch=batch, details=details)
    return details
