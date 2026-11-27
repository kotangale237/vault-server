import logging
import re
from datetime import date

from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction
from django.db.models import Count, Exists, Max, OuterRef, Q, TextField
from django.db.models.functions import Cast
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from vault_review import audit_text, baseline_browser, binary_files, decision_memory, integrity, pipeline, upload_checks, upload_gate
from vault_review.permissions import ADMIN_ONLY, VOTERS, role_of
from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, DiffSighting, IntegrityCheck, SyncBatch, Tier, TrackedTable,
    UserProfile,
)

from .serializers import (
    AuditLogEntrySerializer,
    DiffRecordSerializer,
    IntegrityCheckSerializer,
    SyncBatchSerializer,
    TierSerializer,
    TrackedTableSerializer,
    UserSerializer,
)

logger = logging.getLogger(__name__)

ROLE_ADMIN = UserProfile.ROLE_ADMIN
ROLE_REVIEWER = UserProfile.ROLE_REVIEWER


class TierViewSet(viewsets.ModelViewSet):
    queryset = Tier.objects.all()
    serializer_class = TierSerializer

    def perform_create(self, serializer):
        if serializer.validated_data.get('order') is None:
            max_order = Tier.objects.count()
            serializer.validated_data['order'] = max_order
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user, action='tier_created', details={'name': instance.name},
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user, action='tier_updated', details={'name': instance.name},
        )

    def destroy(self, request, *args, **kwargs):
        tier = self.get_object()
        if tier.tracked_tables.exists():
            return Response(
                {'error': 'Move or delete every table in this tier first.'}, status=400,
            )
        AuditLogEntry.objects.create(actor=request.user, action='tier_deleted', details={'name': tier.name})
        return super().destroy(request, *args, **kwargs)


class TrackedTableViewSet(viewsets.ModelViewSet):
    queryset = TrackedTable.objects.select_related('tier')
    serializer_class = TrackedTableSerializer

    def perform_create(self, serializer):
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user,
            action='tracked_table_created',
            details={'table_name': instance.table_name, 'tier': instance.tier.name},
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user,
            action='tracked_table_updated',
            details={'table_name': instance.table_name, 'tier': instance.tier.name},
        )

    @action(detail=False, methods=['post'])
    def sync_from_baseline(self, request):
        """Discover tables that exist in the baseline but have no
        TrackedTable entry yet, and create one for each -- dropped into the
        first tier by default. If the table already has a real UNIQUE
        constraint in Postgres, that becomes its natural key automatically;
        otherwise it's left empty, which means the diff engine falls back to
        whole-row identity rather than a manually-set key. Existing entries,
        and their tier assignment, are left untouched."""
        first_tier = Tier.objects.order_by('order', 'id').first()
        if first_tier is None:
            return Response({'error': 'No tiers exist yet.'}, status=400)

        existing_names = set(TrackedTable.objects.values_list('table_name', flat=True))
        discovered = pipeline.discover_tables()
        created = []
        keyed = []
        # A table already tracked with no key (added before the primary key was used as a fallback) gets
        # the key the database itself defines, so its changed rows are recognised as changes to the same row.
        for entry in discovered:
            if entry['table_name'] in existing_names and entry['natural_key_columns']:
                updated = TrackedTable.objects.filter(
                    table_name=entry['table_name'], natural_key_columns=[],
                ).update(natural_key_columns=entry['natural_key_columns'])
                if updated:
                    keyed.append(entry['table_name'])
        if keyed:
            AuditLogEntry.objects.create(
                actor=request.user, action='tracked_table_keys_detected', details={'tables': keyed},
            )
        for entry in discovered:
            if entry['table_name'] in existing_names:
                continue
            table = TrackedTable.objects.create(
                table_name=entry['table_name'], tier=first_tier,
                natural_key_columns=entry['natural_key_columns'],
            )
            created.append(table.table_name)

        if created:
            AuditLogEntry.objects.create(
                actor=request.user, action='tracked_tables_discovered',
                details={'tier': first_tier.name, 'tables': created},
            )
        return Response(TrackedTableSerializer(self.get_queryset(), many=True).data)


class SyncBatchViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = SyncBatch.objects.all()
    serializer_class = SyncBatchSerializer

    @action(detail=False, methods=['get'])
    def baseline_status(self, request):
        return Response({'is_empty': pipeline.baseline_is_empty()})

    def _export_baseline_response(self, request):
        try:
            output_path, filename = pipeline.create_baseline_export()
        except ValueError as exc:
            return Response({'error': str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001 -- endpoint should return controlled error payload
            logger.exception('Failed to export baseline')
            return Response({'error': f'Could not export baseline: {exc}'}, status=500)

        AuditLogEntry.objects.create(
            actor=request.user,
            action='baseline_exported',
            details={'filename': filename},
        )
        return FileResponse(
            open(output_path, 'rb'),
            as_attachment=True,
            filename=filename,
            content_type='application/sql',
        )

    @action(detail=False, methods=['post'])
    def export_baseline(self, request):
        return self._export_baseline_response(request)

    @action(detail=False, methods=['post'])
    def save_snapshot(self, request):
        return self._export_baseline_response(request)

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def upload(self, request):
        if pipeline.baseline_is_empty():
            return Response({'error': 'Baseline is empty -- use Set Baseline first.'}, status=400)

        checked, error = _check_uploaded_file(request)
        if error:
            return error
        uploaded_file, info, dump_date, typed_date, date_from = checked

        with transaction.atomic():
            _serialize_uploads()
            upload_gate.recover_stuck_batches()
            busy = _busy_batch(include_waiting=True)
            if busy:
                return busy
            batch = SyncBatch.objects.create(
                batch_type=SyncBatch.TYPE_DIFF,
                source_filename=uploaded_file.name,
                dump_file=uploaded_file,
                uploaded_by=request.user,
                file_sha256=info.sha256,
                dump_date=dump_date,
                preflight={
                    'upload_warnings': _upload_warnings(info, dump_date, typed_date),
                    'source': _source_summary(info, date_from),
                },
            )
            AuditLogEntry.objects.create(
                actor=request.user,
                action='sync_batch_uploaded',
                batch=batch,
                details={
                    'filename': uploaded_file.name, 'sha256': info.sha256, 'dump_date': str(dump_date or ''),
                    'format': info.format, 'dump_date_from': date_from,
                },
            )
        pipeline.start_batch_processing(batch.id)  # after the commit, so the worker can see the row
        return Response(SyncBatchSerializer(batch).data, status=201)

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def set_baseline(self, request):
        """Load a dump directly as the trusted baseline -- no categorization
        needed, no diffing, since there's nothing yet to compare against.
        Only usable while the baseline is empty; pipeline.seed_baseline()
        re-checks this itself before touching anything."""
        if not pipeline.baseline_is_empty():
            return Response({'error': 'Baseline already has data -- use Upload instead.'}, status=400)

        checked, error = _check_uploaded_file(request)
        if error:
            return error
        uploaded_file, info, dump_date, typed_date, date_from = checked

        with transaction.atomic():
            _serialize_uploads()
            upload_gate.recover_stuck_batches()
            busy = _busy_batch(include_waiting=False)
            if busy:
                return busy
            batch = SyncBatch.objects.create(
                batch_type=SyncBatch.TYPE_SEED_BASELINE,
                source_filename=uploaded_file.name,
                dump_file=uploaded_file,
                uploaded_by=request.user,
                file_sha256=info.sha256,
                dump_date=dump_date,
                preflight={'source': _source_summary(info, date_from)},
            )
            AuditLogEntry.objects.create(
                actor=request.user,
                action='baseline_seed_uploaded',
                batch=batch,
                details={
                    'filename': uploaded_file.name, 'sha256': info.sha256, 'dump_date': str(dump_date or ''),
                    'format': info.format, 'dump_date_from': date_from,
                },
            )
        pipeline.start_baseline_seed(batch.id)
        return Response(SyncBatchSerializer(batch).data, status=201)

    # --- what an admin can do with an upload that was held, failed, or was a mistake ---

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Let a held upload into review anyway, after reading its warnings."""
        note = str(request.data.get('note') or '').strip()
        if len(note) < 3:
            return Response({'error': 'Please type a short reason for confirming this upload.'}, status=400)
        with transaction.atomic():
            batch = get_object_or_404(SyncBatch.objects.select_for_update(), pk=pk)
            if batch.status != SyncBatch.STATUS_AWAITING:
                return Response({'error': 'This upload is not waiting for confirmation.'}, status=409)
            batch.status = SyncBatch.STATUS_PENDING
            batch.error_message = ''
            batch.save(update_fields=['status', 'error_message'])
            AuditLogEntry.objects.create(
                actor=request.user, action='batch_confirmed', batch=batch,
                details={'note': note, 'warnings': [w.get('code') for w in batch.preflight.get('warnings', [])]},
            )
        pipeline.start_batch_processing(batch.id, skip_gate=True)
        return Response(SyncBatchSerializer(batch).data)

    @action(detail=True, methods=['post'])
    def discard(self, request, pk=None):
        """Throw away a held upload. Nothing from it ever reached review."""
        with transaction.atomic():
            batch = get_object_or_404(SyncBatch.objects.select_for_update(), pk=pk)
            if batch.status != SyncBatch.STATUS_AWAITING:
                return Response({'error': 'This upload is not waiting for confirmation.'}, status=409)
            batch.status = SyncBatch.STATUS_DISCARDED
            batch.save(update_fields=['status'])
            AuditLogEntry.objects.create(
                actor=request.user, action='batch_discarded', batch=batch,
                details={'note': str(request.data.get('note') or '').strip()},
            )
        return Response(SyncBatchSerializer(batch).data)

    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        """Run a failed upload again without uploading the file a second time."""
        with transaction.atomic():
            _serialize_uploads()
            upload_gate.recover_stuck_batches()
            batch = get_object_or_404(SyncBatch.objects.select_for_update(), pk=pk)
            if batch.status != SyncBatch.STATUS_FAILED or batch.batch_type != SyncBatch.TYPE_DIFF:
                return Response({'error': 'Only a failed upload can be retried.'}, status=409)
            busy = _busy_batch(include_waiting=True)
            if busy:
                return busy
            batch.status = SyncBatch.STATUS_PENDING
            batch.error_message = ''
            batch.save(update_fields=['status', 'error_message'])
            AuditLogEntry.objects.create(actor=request.user, action='batch_retried', batch=batch, details={})
        pipeline.start_batch_processing(batch.id)
        return Response(SyncBatchSerializer(batch).data)

    @action(detail=True, methods=['post'])
    def withdraw(self, request, pk=None):
        """Undo the most recent upload because it was the wrong file."""
        batch = get_object_or_404(SyncBatch, pk=pk)
        try:
            details = upload_gate.withdraw_batch(batch, request.user, str(request.data.get('note') or '').strip())
        except upload_gate.WithdrawError as exc:
            return Response({'error': str(exc)}, status=409)
        return Response({**SyncBatchSerializer(SyncBatch.objects.get(pk=pk)).data, 'withdrawn': details})


# One lock number for "something is starting an upload", so two requests can't both pass the
# "nothing else is running" check at the same instant.
_UPLOAD_LOCK_ID = 7_201_001


def _serialize_uploads():
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [_UPLOAD_LOCK_ID])


def _busy_batch(include_waiting):
    """A 409 response if another upload is in progress (or waiting on an admin), else None."""
    if SyncBatch.objects.filter(status__in=SyncBatch.IN_FLIGHT).exists():
        return Response({'error': 'Another upload is still being processed. Wait for it to finish.'}, status=409)
    if include_waiting and SyncBatch.objects.filter(status=SyncBatch.STATUS_AWAITING).exists():
        return Response(
            {'error': 'An earlier upload is waiting for confirmation. Confirm or discard it first.'}, status=409,
        )
    return None


def _check_uploaded_file(request):
    """Validate the file and any date typed with it.

    Returns ((file, info, dump_date, typed_date), None) or (None, error response). `dump_date` is the
    date typed in if there is one, otherwise the date stored inside an archive."""
    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        return None, Response({'error': 'file is required'}, status=400)
    typed_date = None
    raw_date = request.data.get('dump_date')
    if raw_date:
        try:
            typed_date = date.fromisoformat(str(raw_date))
        except ValueError:
            return None, Response({'error': 'The dump date must look like 2026-11-26.'}, status=400)
        if typed_date > timezone.localdate():
            return None, Response({'error': 'The dump date cannot be in the future.'}, status=400)
    try:
        info = upload_checks.inspect_upload(uploaded_file)
    except upload_checks.UploadRejected as exc:
        return None, Response({'error': str(exc)}, status=400)
    archive_date = info.archive.created_at.date() if info.archive and info.archive.created_at else None
    modified_date = _optional_past_date(request.data.get('file_modified'))
    # Where the dump date comes from, best evidence first: a date someone deliberately entered (API
    # use only; the screen no longer asks), the date an archive records about itself, and finally the
    # file's own last-modified date as read by the browser (plain .sql files carry no date at all).
    if typed_date:
        dump_date, date_from = typed_date, 'entered'
    elif archive_date:
        dump_date, date_from = archive_date, 'archive'
    elif modified_date:
        dump_date, date_from = modified_date, 'file'
    else:
        dump_date, date_from = None, ''
    return (uploaded_file, info, dump_date, typed_date, date_from), None


def _optional_past_date(raw):
    """The date the browser read off the file. It is only a fallback, so anything unusable (not a date, or
    in the future because a clock is wrong) is ignored rather than refused."""
    try:
        value = date.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    return value if value <= timezone.localdate() else None


def _source_summary(info, date_from=''):
    """What the file says about itself (archives record their database, time and versions), and where
    the dump date came from ('archive', 'file' = its last-modified date, or 'entered')."""
    summary = info.archive.as_dict() if info.archive else {'format': info.format}
    summary['date_from'] = date_from
    return summary


def _upload_warnings(info, dump_date, typed_date):
    """Things worth a second look that only need the file's fingerprint and dates."""
    warnings = []
    repeat = (
        SyncBatch.objects.filter(file_sha256=info.sha256).exclude(status=SyncBatch.STATUS_FAILED)
        .order_by('-uploaded_at').first()
    )
    if repeat:
        warnings.append({
            'code': 'duplicate_file',
            'message': f'This exact file was already uploaded on {timezone.localtime(repeat.uploaded_at):%d %b %Y} '
                       f'as "{repeat.source_filename}" ({repeat.get_status_display().lower()}).',
        })
    last = (
        SyncBatch.objects.filter(dump_date__isnull=False, status__in=[SyncBatch.STATUS_DIFFED, SyncBatch.STATUS_SEEDED])
        .order_by('-dump_date').first()
    )
    if dump_date and last and dump_date < last.dump_date:
        warnings.append({
            'code': 'older_dump',
            'message': f'This dump is dated {dump_date:%d %b %Y}, which is older than the last upload '
                       f'({last.dump_date:%d %b %Y}). Old values would look like new changes.',
        })
    archive_date = info.archive.created_at.date() if info.archive and info.archive.created_at else None
    if typed_date and archive_date and abs((typed_date - archive_date).days) > 1:
        warnings.append({
            'code': 'dump_date_mismatch',
            'message': f'The date entered ({typed_date:%d %b %Y}) is different from the date stored inside the file '
                       f'({archive_date:%d %b %Y}). Check that this is the file you meant.',
        })
    return warnings


VALID_DECISIONS = {
    DiffRecord.STATUS_ACCEPTED,
    DiffRecord.STATUS_REJECTED_BREACH,
    DiffRecord.STATUS_RETAINED,
    DiffRecord.STATUS_REMOVED,
}


def _cast_vote(diff_record, user, decision, note, conn=None):
    """Dual control: one admin's decision alone never applies anything --
    it just records their vote. Only once a second, different admin
    independently records the *same* decision does this actually touch
    the baseline. Disagreeing votes leave the row disputed rather than
    picking a side automatically.

    Returns one of 'awaiting_second', 'applied', 'disputed',
    'already_resolved', or 'error' (with an accompanying message) for the
    caller to report back.

    The record is row-locked and its status re-checked inside the lock, so a
    record that has already been applied can never be applied again (a third
    matching vote used to re-run the baseline write), and two concurrent
    "second" votes can't both apply it.
    """
    with transaction.atomic():
        diff_record = DiffRecord.objects.select_for_update().get(pk=diff_record.pk)
        if diff_record.status != DiffRecord.STATUS_PENDING:
            return 'already_resolved', None

        DiffRecordDecision.objects.update_or_create(
            diff_record=diff_record, actor=user, defaults={'decision': decision, 'note': note},
        )
        AuditLogEntry.objects.create(
            actor=user, action=f'diff_record_vote_{decision}', batch=diff_record.batch,
            diff_record=diff_record, details={'note': note},
        )

        decisions = list(DiffRecordDecision.objects.filter(diff_record=diff_record))
        distinct_actors = {d.actor_id for d in decisions}
        if len(distinct_actors) < 2:
            return 'awaiting_second', None

        distinct_decisions = {d.decision for d in decisions}
        if len(distinct_decisions) > 1:
            return 'disputed', None

        diff_record.status = decision
        diff_record.resolution_note = note
        try:
            pipeline.apply_resolution(diff_record, conn=conn)
        except pipeline.StaleChange as exc:
            # The baseline moved on after this was found. Nothing was written. The item is withdrawn
            # (a fresh upload raises it again if it still applies) rather than left stuck: with two
            # matching decisions already recorded, nobody could ever apply it.
            diff_record.status = DiffRecord.STATUS_SUPERSEDED
            diff_record.resolution_note = str(exc)
            diff_record.save()
            AuditLogEntry.objects.create(
                actor=user, action='diff_record_out_of_date', batch=diff_record.batch, diff_record=diff_record,
                details={'reason': str(exc)},
            )
            return 'out_of_date', str(exc)
        except Exception as exc:  # noqa: BLE001
            return 'error', str(exc)

        diff_record.resolved_by = user
        diff_record.resolved_at = timezone.now()
        diff_record.save()
        AuditLogEntry.objects.create(
            actor=user, action=f'diff_record_{decision}', batch=diff_record.batch,
            diff_record=diff_record, details={'note': note, 'consensus_of': [str(a) for a in distinct_actors]},
        )
        return 'applied', None


class DiffRecordPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 200


# The decisions that mean "this change has been dealt with" -- the history view's contents.
DECIDED_STATUSES = (
    DiffRecord.STATUS_ACCEPTED, DiffRecord.STATUS_REJECTED_BREACH, DiffRecord.STATUS_RETAINED, DiffRecord.STATUS_REMOVED,
)

# What a person may choose, by kind of change. Used to check a bulk decision makes sense.
DECISIONS_FOR = {
    DiffRecord.CHANGE_NEW: {DiffRecord.STATUS_ACCEPTED, DiffRecord.STATUS_REJECTED_BREACH},
    DiffRecord.CHANGE_CONFLICT: {DiffRecord.STATUS_ACCEPTED, DiffRecord.STATUS_REJECTED_BREACH},
    DiffRecord.CHANGE_MISSING: {DiffRecord.STATUS_RETAINED, DiffRecord.STATUS_REMOVED},
}

RECORD_ORDERINGS = {
    'newest': ('-created_at', '-id'),
    'oldest': ('created_at', 'id'),
    'key': ('natural_key', 'id'),
    'recent_decision': ('-resolved_at', '-id'),
}

BULK_DEFAULT_CHUNK = 200
BULK_MAX_CHUNK = 1000


def filter_records(queryset, params, user):
    """The filters the Review Changes screen offers, shared by the list and by bulk decisions so that
    "decide all of these" always means exactly the rows the person is looking at.

    batch / tier / change_type / tracked_table: exact match.
    status: one status, a comma-separated list, or "decided" (everything a person has settled).
    search: text found in the row's key or values.
    review: undecided_by_me | waiting_for_me (someone else decided, I have not) | disputed.
    """
    for param, field in (
        ('batch', 'batch_id'), ('tier', 'tier_at_diff_time'),
        ('change_type', 'change_type'), ('tracked_table', 'tracked_table_id'),
    ):
        value = params.get(param)
        if value:
            queryset = queryset.filter(**{field: value})

    status = params.get('status')
    if status == 'decided':
        queryset = queryset.filter(status__in=DECIDED_STATUSES)
    elif status:
        queryset = queryset.filter(status__in=[s for s in status.split(',') if s])

    search = (params.get('search') or '').strip()
    if search:
        queryset = queryset.annotate(
            _key_text=Cast('natural_key', TextField()),
            _old_text=Cast('old_value', TextField()),
            _new_text=Cast('new_value', TextField()),
        ).filter(Q(_key_text__icontains=search) | Q(_old_text__icontains=search) | Q(_new_text__icontains=search))

    review = params.get('review')
    if review:
        mine = Exists(DiffRecordDecision.objects.filter(diff_record=OuterRef('pk'), actor=user))
        if review == 'undecided_by_me':
            queryset = queryset.filter(~mine)
        elif review == 'waiting_for_me':
            others = Exists(DiffRecordDecision.objects.filter(diff_record=OuterRef('pk')).exclude(actor=user))
            queryset = queryset.filter(others, ~mine)
        elif review == 'disputed':
            disagrees = Exists(
                DiffRecordDecision.objects.filter(diff_record=OuterRef('diff_record_id'))
                .exclude(decision=OuterRef('decision')),
            )
            queryset = queryset.filter(Exists(
                DiffRecordDecision.objects.filter(diff_record=OuterRef('pk')).filter(disagrees),
            ))
    return queryset


class DiffRecordViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DiffRecordSerializer
    pagination_class = DiffRecordPagination

    def get_queryset(self):
        params = self.request.query_params
        queryset = DiffRecord.objects.select_related('tracked_table', 'resolved_by', 'batch') \
            .prefetch_related('decisions__actor') \
            .annotate(times_seen=Count('sightings', distinct=True))
        queryset = filter_records(queryset, params, self.request.user)
        return queryset.order_by(*RECORD_ORDERINGS.get(params.get('ordering'), RECORD_ORDERINGS['newest']))

    @action(detail=False, methods=['get'])
    def counts(self, request):
        """Pending diff counts per change_type, optionally scoped to a tier
        and/or a single table -- so the UI can show "New (7862)" etc. as
        section headers without fetching (or counting client-side)
        potentially thousands of rows."""
        queryset = DiffRecord.objects.filter(status=DiffRecord.STATUS_PENDING)
        tier = request.query_params.get('tier')
        if tier:
            queryset = queryset.filter(tier_at_diff_time=tier)
        tracked_table = request.query_params.get('tracked_table')
        if tracked_table:
            queryset = queryset.filter(tracked_table_id=tracked_table)
        counts = {choice: 0 for choice, _ in DiffRecord.CHANGE_CHOICES}
        for row in queryset.values('change_type').annotate(count=Count('id')):
            counts[row['change_type']] = row['count']
        return Response(counts)

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Global pending/disputed totals for the sidebar badge -- computed
        with DB-side aggregation (not a Python loop over every diff record)
        since a tracked table can easily have thousands of pending rows."""
        pending = DiffRecord.objects.filter(status=DiffRecord.STATUS_PENDING)
        disputed = pending.annotate(
            voter_count=Count('decisions', distinct=True),
            decision_variety=Count('decisions__decision', distinct=True),
        ).filter(voter_count__gte=2, decision_variety__gt=1).count()
        return Response({'pending': pending.count(), 'disputed': disputed})

    @action(detail=False, methods=['get'])
    def table_summary(self, request):
        """Pending-change counts grouped by table, optionally scoped to a
        tier -- the table-first drill-down view: which tables have changes,
        ranked by how much changed, before diving into individual rows."""
        queryset = DiffRecord.objects.filter(status=DiffRecord.STATUS_PENDING)
        tier = request.query_params.get('tier')
        if tier:
            queryset = queryset.filter(tier_at_diff_time=tier)

        rows = queryset.values(
            'tracked_table_id', 'tracked_table__table_name', 'tracked_table__display_name', 'change_type',
        ).annotate(count=Count('id'))

        tables = {}
        for row in rows:
            tid = row['tracked_table_id']
            if tid not in tables:
                name = row['tracked_table__display_name'] or row['tracked_table__table_name']
                tables[tid] = {'tracked_table': tid, 'tracked_table_name': name, 'new': 0, 'conflict': 0, 'missing': 0}
            tables[tid][row['change_type']] = row['count']

        result = list(tables.values())
        for table in result:
            table['total'] = table['new'] + table['conflict'] + table['missing']
        result.sort(key=lambda t: t['total'], reverse=True)
        return Response(result)

    @action(detail=True, methods=['post'])
    def resolve(self, request, pk=None):
        """Record this admin's decision on one diff -- dual control, see
        _cast_vote(). One vote alone never applies anything; it takes a
        second, different admin recording the same decision."""
        diff_record = get_object_or_404(self.get_queryset(), pk=pk)
        decision = request.data.get('status')
        note = request.data.get('note', '')

        if decision not in VALID_DECISIONS:
            return Response({'error': f'status must be one of {sorted(VALID_DECISIONS)}'}, status=400)

        outcome, error = _cast_vote(diff_record, request.user, decision, note)
        if outcome == 'already_resolved':
            return Response({'error': 'This change has already been resolved.'}, status=409)
        if outcome == 'out_of_date':
            return Response({
                'error': f'This change is out of date. {error} It has been withdrawn; the next upload will '
                         'raise it again if it still applies.',
            }, status=409)
        if outcome == 'error':
            return Response({'error': f'Could not apply to baseline: {error}'}, status=500)

        diff_record = self.get_queryset().get(pk=diff_record.pk)
        return Response({**DiffRecordSerializer(diff_record).data, 'vote_outcome': outcome})

    @action(detail=True, methods=['get'])
    def file(self, request, pk=None):
        """One binary file (PDF, photo, signature...) from a difference, for viewing or downloading.

        ?side=old|new&column=<name>[&download=1]. The type is decided from the file's own bytes, and only
        types a browser can show safely are ever served inline; the rest are always a download. A download
        is recorded in the audit log, since these files can hold personal data."""
        record = get_object_or_404(DiffRecord.objects.select_related('tracked_table', 'batch'), pk=pk)
        side, column = request.query_params.get('side'), request.query_params.get('column', '')
        if side not in ('old', 'new'):
            return Response({'error': 'side must be "old" or "new".'}, status=400)
        row = (record.old_value if side == 'old' else record.new_value) or {}
        if column not in binary_files.binary_columns_of(record.tracked_table.table_name):
            return Response({'error': f'"{column}" is not a file column of this table.'}, status=400)
        data = binary_files.from_hex(row.get(column))
        if data is None:
            return Response({'error': 'There is no file in that column for this change.'}, status=404)

        info = binary_files.describe(data)
        download = request.query_params.get('download') in ('1', 'true')
        key = '_'.join(str(v) for v in (record.natural_key or {}).values())
        stem = f'{record.tracked_table.table_name}-{key}-{column}-{side}'

        if download:
            AuditLogEntry.objects.create(
                actor=request.user, action='diff_record_file_downloaded', batch=record.batch, diff_record=record,
                details={'column': column, 'side': side, 'size': info['size'], 'sha256': info['sha256']},
            )
        return binary_files.file_response(data, info, stem, download)

    # Voting is open to reviewers as well as admins; auditors only look.
    action_roles = {'resolve': VOTERS, 'bulk_approve_new': VOTERS, 'bulk_decide': VOTERS, 'reopen': VOTERS}

    @action(detail=False, methods=['get'])
    def known(self, request):
        """Differences already decided in an earlier upload (retained, or
        rejected as a breach) that the latest upload still shows. They are not
        in the review queue -- there is nothing new to decide -- but they stay
        visible here, because the underlying difference at Fusion still exists."""
        latest = SyncBatch.objects.filter(
            batch_type=SyncBatch.TYPE_DIFF, status=SyncBatch.STATUS_DIFFED,
        ).order_by('-uploaded_at').first()
        queryset = self.get_queryset().filter(status__in=DiffRecord.KNOWN_STATUSES)
        if latest:
            seen = DiffSighting.objects.filter(batch=latest).values('record_id')
            queryset = queryset.filter(id__in=seen)
        else:
            queryset = queryset.none()
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @action(detail=True, methods=['post'])
    def reopen(self, request, pk=None):
        """Put a remembered decision back in the review queue, e.g. because
        the original decision is now in doubt. It needs two fresh votes."""
        with transaction.atomic():
            record = get_object_or_404(DiffRecord.objects.select_for_update(), pk=pk)
            if record.status not in DiffRecord.KNOWN_STATUSES:
                return Response({'error': 'Only a decided, still-different change can be reopened.'}, status=409)
            previous = record.status
            decision_memory.reopen(record)
            AuditLogEntry.objects.create(
                actor=request.user, action='diff_record_reopened', batch=record.batch, diff_record=record,
                details={'previous_decision': previous},
            )
        return Response(DiffRecordSerializer(self.get_queryset().get(pk=record.pk)).data)

    def _bulk_vote(self, request, queryset, decision, limit, audit_action, audit_details=None, batch_id=None):
        """Cast this person's decision on each row of `queryset`, at most `limit` rows (None = all).
        Still dual control: a row only applies once a second, different person made the same decision.

        Rows this person already decided the same way are left out, and every row handled either leaves
        the pending set or gains this person's decision, so calling again always makes progress.
        `remaining` says how many rows are still left for another call."""
        already_mine = Exists(DiffRecordDecision.objects.filter(
            diff_record=OuterRef('pk'), actor=request.user, decision=decision,
        ))
        queryset = queryset.filter(status=DiffRecord.STATUS_PENDING).filter(~already_mine).order_by('id')
        chosen = list(queryset[:limit] if limit else queryset)

        applied, awaiting_second, disputed, skipped, out_of_date, failed = 0, 0, 0, 0, 0, []
        with pipeline.baseline_connection() as conn:
            for diff_record in chosen:
                outcome, error = _cast_vote(diff_record, request.user, decision, '', conn=conn)
                if outcome == 'error':
                    failed.append({'id': diff_record.id, 'error': error})
                elif outcome == 'applied':
                    applied += 1
                elif outcome == 'awaiting_second':
                    awaiting_second += 1
                elif outcome == 'disputed':
                    disputed += 1
                elif outcome == 'already_resolved':
                    skipped += 1  # resolved by someone else mid-run
                elif outcome == 'out_of_date':
                    out_of_date += 1  # the baseline changed since it was found; withdrawn, not applied

        summary = {
            'handled': len(chosen), 'applied': applied, 'awaiting_second': awaiting_second, 'disputed': disputed,
            'skipped': skipped, 'out_of_date': out_of_date, 'failed': failed,
        }
        AuditLogEntry.objects.create(
            actor=request.user, action=audit_action, batch_id=batch_id or None,
            details={**summary, **(audit_details or {})},
        )
        summary['remaining'] = queryset.count() if limit else 0
        return summary

    @action(detail=False, methods=['post'])
    def bulk_approve_new(self, request):
        """Cast this person's Accept decision on every pending "new" row at once (optionally scoped to
        one batch). Kept for older callers; bulk_decide is the general form."""
        queryset = self.get_queryset().filter(change_type=DiffRecord.CHANGE_NEW)
        batch_id = request.data.get('batch')
        if batch_id:
            queryset = queryset.filter(batch_id=batch_id)
        return Response(self._bulk_vote(
            request, queryset, DiffRecord.STATUS_ACCEPTED, None, 'diff_records_bulk_voted_accept_new',
            batch_id=batch_id,
        ))

    @action(detail=False, methods=['post'])
    def bulk_decide(self, request):
        """Make the same decision on many pending rows -- exactly the rows the current filters match
        (tier, table, search, ...), one kind of change at a time. Works in chunks (`limit`, default
        200) so one request never runs long; the response's `remaining` says whether to call again."""
        change_type = request.query_params.get('change_type')
        decision = request.data.get('decision')
        if change_type not in DECISIONS_FOR:
            return Response({'error': 'Say which kind of change to decide: new, conflict or missing.'}, status=400)
        if decision not in DECISIONS_FOR[change_type]:
            return Response({'error': f'"{decision}" is not a decision that applies to {change_type} changes.'}, status=400)
        try:
            limit = max(1, min(int(request.data.get('limit') or BULK_DEFAULT_CHUNK), BULK_MAX_CHUNK))
        except (TypeError, ValueError):
            return Response({'error': 'limit must be a number.'}, status=400)

        queryset = filter_records(DiffRecord.objects.all(), request.query_params, request.user)
        details = {
            'decision': decision, 'change_type': change_type,
            'filters': {k: v for k, v in request.query_params.items() if k in ('tier', 'tracked_table', 'search', 'review')},
        }
        return Response(self._bulk_vote(
            request, queryset, decision, limit, f'diff_records_bulk_voted_{decision}', details,
        ))


class IntegrityCheckViewSet(viewsets.ReadOnlyModelViewSet):
    """Baseline integrity: is the baseline exactly what the Vault itself wrote?
    See integrity.py for how the ledger works."""

    queryset = IntegrityCheck.objects.select_related('triggered_by')
    serializer_class = IntegrityCheckSerializer
    # Admin only: the results, running a check and setting up the ledger. Everyone else is only told, on the
    # dashboard, that a check found tampering (see dashboard()), without any detail.
    read_roles = ADMIN_ONLY
    write_roles = ADMIN_ONLY

    @action(detail=False, methods=['get'])
    def status(self, request):
        latest = IntegrityCheck.objects.select_related('triggered_by').first()
        return Response({
            'baseline_empty': pipeline.baseline_is_empty(),
            'ledger_initialized': not integrity.ledger_is_empty(),
            'latest': IntegrityCheckSerializer(latest).data if latest else None,
        })

    @action(detail=False, methods=['post'])
    def verify(self, request):
        if integrity.ledger_is_empty():
            return Response({'error': 'No ledger yet -- initialise it first.'}, status=400)
        # Starting a second scan while one runs just doubles the database load.
        if IntegrityCheck.objects.filter(status=IntegrityCheck.STATUS_RUNNING).exists():
            return Response({'error': 'A check is already running.'}, status=409)
        check = IntegrityCheck.objects.create(triggered_by=request.user)
        AuditLogEntry.objects.create(actor=request.user, action='integrity_check_started', details={'check_id': check.pk})
        integrity.run_check_in_background(check.pk)
        return Response(IntegrityCheckSerializer(check).data, status=202)

    @action(detail=False, methods=['post'])
    def initialize(self, request):
        """One-time: fingerprint a baseline that already exists but predates
        the ledger. Refused once a ledger exists, because rebuilding later
        would simply bless whatever is in the baseline at that moment --
        tampering included. (A freshly seeded baseline gets its ledger
        automatically.)"""
        if pipeline.baseline_is_empty():
            return Response({'error': 'Baseline is empty -- set the baseline first.'}, status=400)
        if not integrity.ledger_is_empty():
            return Response({'error': 'A ledger already exists and cannot be rebuilt.'}, status=409)
        rows = integrity.rebuild_ledger()
        AuditLogEntry.objects.create(actor=request.user, action='integrity_ledger_initialized', details={'rows': rows})
        return Response({'rows': rows}, status=201)


class BaselineViewSet(viewsets.ViewSet):
    """A read-only look at what the baseline holds. Admin only. Opening a table (its first page, or a new
    search or sort) and opening a row are recorded in the audit log; paging further on is not."""

    read_roles = ADMIN_ONLY
    write_roles = ADMIN_ONLY

    def _guard(self, call):
        try:
            return call()
        except baseline_browser.TableNotFound:
            return Response({'error': 'That table or row is not in the baseline.'}, status=404)
        except (baseline_browser.BadRequest, baseline_browser.TooSlow) as exc:
            return Response({'error': str(exc)}, status=400)

    @action(detail=False, methods=['get'])
    def tables(self, request):
        tables = baseline_browser.list_tables()
        tracked = {t.table_name: t for t in TrackedTable.objects.select_related('tier')}
        last_change = {
            row['tracked_table__table_name']: row['last']
            for row in DiffRecord.objects.filter(status__in=DECIDED_STATUSES)
            .values('tracked_table__table_name').annotate(last=Max('resolved_at'))
        }
        for table in tables:
            entry = tracked.get(table['name'])
            table['display_name'] = (entry.display_name if entry else '') or table['name']
            table['tier'] = entry.tier.name if entry else None
            table['last_change'] = last_change.get(table['name'])
        return Response(tables)

    @action(detail=False, methods=['get'])
    def rows(self, request):
        params = request.query_params
        table = params.get('table', '')
        try:
            page, page_size = int(params.get('page', 1)), int(params.get('page_size', 50))
        except ValueError:
            return Response({'error': 'page and page_size must be numbers.'}, status=400)
        search, ordering = (params.get('search') or '').strip(), params.get('ordering', '')

        def fetch():
            result = baseline_browser.fetch_rows(table, page, page_size, search, ordering)
            if result['page'] == 1:
                AuditLogEntry.objects.create(
                    actor=request.user, action='baseline_table_viewed',
                    details={'table': table, 'search': search, 'ordering': ordering},
                )
            return Response(result)
        return self._guard(fetch)

    @action(detail=False, methods=['get'])
    def row(self, request):
        table, ctid = request.query_params.get('table', ''), request.query_params.get('ctid', '')

        def fetch():
            result = baseline_browser.fetch_row(table, ctid)
            values = result['values']
            key = {c: values.get(c) for c in result['key_columns']}
            tracked = TrackedTable.objects.filter(table_name=table).first()
            history = []
            if tracked and key:
                records = (
                    DiffRecord.objects.filter(tracked_table=tracked, natural_key=key, status__in=DECIDED_STATUSES)
                    .select_related('batch').prefetch_related('decisions__actor').order_by('-resolved_at', '-id')
                )
                for record in records:
                    history.append({
                        'id': record.id, 'change_type': record.change_type, 'status': record.status,
                        'resolved_at': record.resolved_at, 'note': record.resolution_note,
                        'batch_filename': record.batch.source_filename,
                        'decided_by': [d.actor.username for d in record.decisions.all()],
                    })
            AuditLogEntry.objects.create(
                actor=request.user, action='baseline_row_viewed',
                details={'table': table, 'key': key or {'location': ctid}},
            )
            return Response({
                'columns': result['columns'], 'key_columns': result['key_columns'], 'values': values, 'history': history,
            })
        return self._guard(fetch)

    @action(detail=False, methods=['get'])
    def file(self, request):
        """One binary column of one row, for viewing or (with download=1, which is logged) saving."""
        table, ctid = request.query_params.get('table', ''), request.query_params.get('ctid', '')
        column = request.query_params.get('column', '')
        download = request.query_params.get('download') in ('1', 'true')

        def fetch():
            data = baseline_browser.fetch_file(table, ctid, column)
            info = binary_files.describe(data)
            if download:
                AuditLogEntry.objects.create(
                    actor=request.user, action='baseline_file_downloaded',
                    details={'table': table, 'column': column, 'size': info['size'], 'sha256': info['sha256']},
                )
            return binary_files.file_response(data, info, f'{table}-{column}', download)
        return self._guard(fetch)


class AuditLogPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200


class AuditLogEntryViewSet(viewsets.ReadOnlyModelViewSet):
    """The audit log, newest first. Filters (all optional, all combinable):
    category (uploads/review/integrity/users/settings), actor (username), alerts=1,
    q (text search), date_from / date_to (YYYY-MM-DD)."""

    serializer_class = AuditLogEntrySerializer
    pagination_class = AuditLogPagination

    def get_queryset(self):
        params = self.request.query_params
        queryset = AuditLogEntry.objects.select_related(
            'actor', 'actor__profile', 'batch', 'diff_record', 'diff_record__tracked_table',
        ).order_by('-timestamp', '-id')

        prefixes = audit_text.CATEGORIES.get(params.get('category', ''))
        if prefixes:
            condition = Q()
            for prefix in prefixes:
                condition |= Q(action__startswith=prefix)
            queryset = queryset.filter(condition)
        if params.get('actor'):
            queryset = queryset.filter(actor__username=params['actor'])
        if params.get('alerts') in ('1', 'true'):
            queryset = queryset.filter(action__in=audit_text.ALERT_ACTIONS)
        for name, lookup in (('date_from', 'timestamp__date__gte'), ('date_to', 'timestamp__date__lte')):
            parsed = parse_date(params.get(name, ''))
            if parsed:
                queryset = queryset.filter(**{lookup: parsed})
        term = params.get('q', '').strip()
        if term:
            queryset = queryset.annotate(details_text=Cast('details', TextField())).filter(
                Q(action__icontains=term) | Q(actor__username__icontains=term)
                | Q(actor__profile__full_name__icontains=term) | Q(batch__source_filename__icontains=term)
                | Q(diff_record__tracked_table__table_name__icontains=term) | Q(details_text__icontains=term)
            )
        return queryset

    @action(detail=False, methods=['get'])
    def actors(self, request):
        """Everyone who appears in the log, for the filter drop-down."""
        names = (
            AuditLogEntry.objects.exclude(actor__isnull=True)
            .values_list('actor__username', flat=True).distinct().order_by('actor__username')
        )
        return Response(list(names))


@api_view(['GET'])
def dashboard(request):
    """Everything the home screen needs, in one request."""
    user = request.user
    role = role_of(user)
    can_vote = role in VOTERS
    pending = DiffRecord.objects.filter(status=DiffRecord.STATUS_PENDING)

    disputed = pending.annotate(
        voter_count=Count('decisions', distinct=True), decision_variety=Count('decisions__decision', distinct=True),
    ).filter(voter_count__gte=2, decision_variety__gt=1).count()
    my_turn = waiting_for_me = 0
    if can_vote:
        not_voted_by_me = pending.exclude(decisions__actor=user)
        my_turn = not_voted_by_me.filter(decisions__isnull=True).count()
        # One colleague has already voted; it takes a second, different person to apply it.
        waiting_for_me = not_voted_by_me.filter(decisions__isnull=False).distinct().count()
    by_tier = [
        {'tier': row['tier_at_diff_time'], 'count': row['count']}
        for row in pending.values('tier_at_diff_time').annotate(count=Count('id')).order_by('-count')
    ]

    latest_upload = SyncBatch.objects.select_related('uploaded_by').first()
    held = SyncBatch.objects.filter(status=SyncBatch.STATUS_AWAITING).first()
    last_diffed = SyncBatch.objects.filter(
        batch_type=SyncBatch.TYPE_DIFF, status=SyncBatch.STATUS_DIFFED,
    ).order_by('-uploaded_at').first()
    known = 0
    if last_diffed:
        seen = DiffSighting.objects.filter(batch=last_diffed).values('record_id')
        known = DiffRecord.objects.filter(status__in=DiffRecord.KNOWN_STATUSES, id__in=seen).count()

    latest_check = IntegrityCheck.objects.first()
    # Only admins see integrity detail. Everyone is told if the last check found tampering, because anyone
    # deciding on changes should not carry on unaware that the baseline may have been altered.
    integrity_summary = {'tampered': bool(latest_check and latest_check.status == IntegrityCheck.STATUS_TAMPERED)}
    if role == ROLE_ADMIN:
        integrity_summary.update({
            'ledger_initialized': not integrity.ledger_is_empty(),
            'latest': {
                'status': latest_check.status, 'started_at': latest_check.started_at,
                'finished_at': latest_check.finished_at,
            } if latest_check else None,
        })
    return Response({
        'role': role,
        'baseline_empty': pipeline.baseline_is_empty(),
        'review': {'pending': pending.count(), 'disputed': disputed, 'my_turn': my_turn,
                   'waiting_for_me': waiting_for_me, 'by_tier': by_tier},
        'known_differences': known,
        'uploads': {
            'latest': {
                'id': latest_upload.id, 'filename': latest_upload.source_filename, 'status': latest_upload.status,
                'uploaded_at': latest_upload.uploaded_at, 'uploaded_by': str(latest_upload.uploaded_by),
                'diff_summary': latest_upload.diff_summary, 'error_message': latest_upload.error_message,
            } if latest_upload else None,
            'held': {'id': held.id, 'filename': held.source_filename} if held else None,
        },
        'integrity': integrity_summary,
        'voters': UserProfile.objects.filter(
            user__is_active=True, role__in=[ROLE_ADMIN, ROLE_REVIEWER],
        ).count(),
    })


class UserViewSet(viewsets.ModelViewSet):
    """Admin-only user management. No delete: a person who has voted or acted
    is part of the audit trail, so accounts are deactivated, never removed."""

    queryset = get_user_model().objects.select_related('profile').order_by('username')
    serializer_class = UserSerializer
    read_roles = ADMIN_ONLY
    write_roles = ADMIN_ONLY
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']

    def perform_create(self, serializer):
        user = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user, action='user_created',
            details={'username': user.username, 'role': user.profile.role},
        )

    def perform_update(self, serializer):
        before_role = role_of(serializer.instance)
        before_active = serializer.instance.is_active
        before_username = serializer.instance.username
        resetting_password = bool(serializer.validated_data.get('password'))
        user = serializer.save()
        details = {'username': user.username}
        if user.profile.role != before_role:
            details['role'] = {'from': before_role, 'to': user.profile.role}
        if user.is_active != before_active:
            details['is_active'] = user.is_active
        AuditLogEntry.objects.create(actor=self.request.user, action='user_updated', details=details)
        renamed = user.username != before_username
        if renamed:
            AuditLogEntry.objects.create(
                actor=self.request.user, action='user_renamed', details={'from': before_username, 'to': user.username},
            )
        if resetting_password or renamed or not user.is_active:
            # Sign them out everywhere: old sessions must not outlive a reset, a rename or a deactivation.
            Token.objects.filter(user=user).delete()
            if resetting_password:
                AuditLogEntry.objects.create(
                    actor=self.request.user, action='user_password_reset', details={'username': user.username},
                )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password(request):
    """Anyone may change their own password, whatever their role. This also works while a
    password is still temporary, which is the one thing such an account is allowed to do.

    The starting admin of a fresh install (profile.initial_setup) additionally chooses their
    own full name and username in the same step."""
    user = request.user
    profile = getattr(user, 'profile', None)
    old_password = request.data.get('old_password', '')
    new_password = request.data.get('new_password', '')
    if not user.check_password(old_password):
        return Response({'error': 'Current password is incorrect.'}, status=400)
    if new_password == old_password:
        return Response({'error': 'Choose a password that is different from the current one.'}, status=400)

    first_setup = bool(profile and profile.initial_setup)
    username_before = user.username
    if first_setup:
        full_name = str(request.data.get('full_name') or '').strip()
        new_username = str(request.data.get('username') or '').strip()
        if not full_name:
            return Response({'error': 'Please enter your full name.'}, status=400)
        if not new_username:
            return Response({'error': 'Please choose a username.'}, status=400)
        try:
            UnicodeUsernameValidator()(new_username)
        except DjangoValidationError as exc:
            return Response({'error': ' '.join(exc.messages)}, status=400)
        if get_user_model().objects.filter(username__iexact=new_username).exclude(pk=user.pk).exists():
            return Response({'error': 'That username is already taken.'}, status=400)
        user.username = new_username  # in memory first, so the password check can compare against it

    try:
        password_validation.validate_password(new_password, user)
    except DjangoValidationError as exc:
        return Response({'error': ' '.join(exc.messages)}, status=400)

    was_required = bool(profile and profile.must_change_password)
    with transaction.atomic():
        user.set_password(new_password)
        user.save()
        if profile is not None:
            if first_setup:
                profile.full_name = full_name
            profile.must_change_password = False
            profile.initial_setup = False
            profile.save()
        Token.objects.filter(user=user).delete()
        token = Token.objects.create(user=user)
        details = {'was_required': True} if was_required else {}
        AuditLogEntry.objects.create(actor=user, action='password_changed', details=details)
        if first_setup:
            AuditLogEntry.objects.create(
                actor=user, action='initial_setup_completed',
                details={'full_name': full_name, 'username_from': username_before, 'username_to': user.username},
            )
    return Response({'token': token.key})


@api_view(['GET'])
@permission_classes([])
def whoami(request):
    if not request.user.is_authenticated:
        return Response({'authenticated': False})
    profile = getattr(request.user, 'profile', None)
    return Response({
        'authenticated': True,
        'username': request.user.username,
        'full_name': profile.full_name if profile else '',
        'role': role_of(request.user),
        'must_change_password': bool(profile and profile.must_change_password),
        'initial_setup': bool(profile and profile.initial_setup),
        'is_staff': request.user.is_staff,
        'is_superuser': request.user.is_superuser,
    })
