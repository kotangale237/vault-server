import logging

from django.db import transaction
from django.db.models import Count
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from vault_review import integrity, pipeline
from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, IntegrityCheck, SyncBatch, Tier, TrackedTable,
)

from .serializers import (
    AuditLogEntrySerializer,
    DiffRecordSerializer,
    IntegrityCheckSerializer,
    SyncBatchSerializer,
    TierSerializer,
    TrackedTableSerializer,
)

logger = logging.getLogger(__name__)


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

        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({'error': 'file is required'}, status=400)

        batch = SyncBatch.objects.create(
            batch_type=SyncBatch.TYPE_DIFF,
            source_filename=uploaded_file.name,
            dump_file=uploaded_file,
            uploaded_by=request.user,
        )
        AuditLogEntry.objects.create(
            actor=request.user,
            action='sync_batch_uploaded',
            batch=batch,
            details={'filename': uploaded_file.name},
        )
        pipeline.start_batch_processing(batch.id)
        return Response(SyncBatchSerializer(batch).data, status=201)

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def set_baseline(self, request):
        """Load a dump directly as the trusted baseline -- no categorization
        needed, no diffing, since there's nothing yet to compare against.
        Only usable while the baseline is empty; pipeline.seed_baseline()
        re-checks this itself before touching anything."""
        if not pipeline.baseline_is_empty():
            return Response({'error': 'Baseline already has data -- use Upload instead.'}, status=400)

        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({'error': 'file is required'}, status=400)

        batch = SyncBatch.objects.create(
            batch_type=SyncBatch.TYPE_SEED_BASELINE,
            source_filename=uploaded_file.name,
            dump_file=uploaded_file,
            uploaded_by=request.user,
        )
        AuditLogEntry.objects.create(
            actor=request.user,
            action='baseline_seed_uploaded',
            batch=batch,
            details={'filename': uploaded_file.name},
        )
        pipeline.start_baseline_seed(batch.id)
        return Response(SyncBatchSerializer(batch).data, status=201)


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


class DiffRecordViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DiffRecordSerializer
    pagination_class = DiffRecordPagination

    def get_queryset(self):
        queryset = DiffRecord.objects.select_related('tracked_table', 'resolved_by', 'batch') \
            .prefetch_related('decisions__actor')
        for param, field in (
            ('batch', 'batch_id'), ('tier', 'tier_at_diff_time'), ('status', 'status'),
            ('change_type', 'change_type'), ('tracked_table', 'tracked_table_id'),
        ):
            value = self.request.query_params.get(param)
            if value:
                queryset = queryset.filter(**{field: value})
        return queryset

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
        if outcome == 'error':
            return Response({'error': f'Could not apply to baseline: {error}'}, status=500)

        diff_record = self.get_queryset().get(pk=diff_record.pk)
        return Response({**DiffRecordSerializer(diff_record).data, 'vote_outcome': outcome})

    @action(detail=False, methods=['post'])
    def bulk_approve_new(self, request):
        """Cast this admin's Accept vote on every pending "new" row at once
        (optionally scoped to one batch). Still subject to dual control --
        a row only actually applies once a second admin has also voted
        Accept on it. Reserved for new rows only; conflicts and missing
        rows always need individual review regardless of tier."""
        queryset = self.get_queryset().filter(
            change_type=DiffRecord.CHANGE_NEW,
            status=DiffRecord.STATUS_PENDING,
        ).exclude(
            decisions__actor=request.user,
            decisions__decision=DiffRecord.STATUS_ACCEPTED,
        )
        batch_id = request.data.get('batch')
        if batch_id:
            queryset = queryset.filter(batch_id=batch_id)

        applied, awaiting_second, disputed, skipped, failed = 0, 0, 0, 0, []
        with pipeline.baseline_connection() as conn:
            for diff_record in queryset:
                outcome, error = _cast_vote(diff_record, request.user, DiffRecord.STATUS_ACCEPTED, '', conn=conn)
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

        summary = {
            'applied': applied, 'awaiting_second': awaiting_second, 'disputed': disputed,
            'skipped': skipped, 'failed': failed,
        }
        AuditLogEntry.objects.create(
            actor=request.user,
            action='diff_records_bulk_voted_accept_new',
            batch_id=batch_id or None,
            details=summary,
        )
        return Response(summary)


class IntegrityCheckViewSet(viewsets.ReadOnlyModelViewSet):
    """Baseline integrity: is the baseline exactly what the Vault itself wrote?
    See integrity.py for how the ledger works."""

    queryset = IntegrityCheck.objects.select_related('triggered_by')
    serializer_class = IntegrityCheckSerializer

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


class AuditLogEntryViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLogEntry.objects.select_related('actor', 'batch', 'diff_record')
    serializer_class = AuditLogEntrySerializer


@api_view(['GET'])
@permission_classes([])
def whoami(request):
    if not request.user.is_authenticated:
        return Response({'authenticated': False})
    return Response({
        'authenticated': True,
        'username': request.user.username,
        'is_staff': request.user.is_staff,
        'is_superuser': request.user.is_superuser,
    })
