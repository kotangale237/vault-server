from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from vault_review.models import AuditLogEntry, DiffRecord, SyncBatch, TrackedTable

from .serializers import (
    AuditLogEntrySerializer,
    DiffRecordSerializer,
    SyncBatchSerializer,
    TrackedTableSerializer,
)


class TrackedTableViewSet(viewsets.ModelViewSet):
    queryset = TrackedTable.objects.all()
    serializer_class = TrackedTableSerializer

    def perform_create(self, serializer):
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user,
            action='tracked_table_created',
            details={'table_name': instance.table_name, 'tier': instance.tier},
        )

    def perform_update(self, serializer):
        instance = serializer.save()
        AuditLogEntry.objects.create(
            actor=self.request.user,
            action='tracked_table_updated',
            details={'table_name': instance.table_name, 'tier': instance.tier},
        )


class SyncBatchViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = SyncBatch.objects.all()
    serializer_class = SyncBatchSerializer


class DiffRecordViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DiffRecordSerializer

    def get_queryset(self):
        queryset = DiffRecord.objects.select_related('tracked_table', 'resolved_by')
        for param, field in (('batch', 'batch_id'), ('tier', 'tier_at_diff_time'), ('status', 'status'), ('change_type', 'change_type')):
            value = self.request.query_params.get(param)
            if value:
                queryset = queryset.filter(**{field: value})
        return queryset

    @action(detail=True, methods=['post'])
    def resolve(self, request, pk=None):
        """Record a reviewer's decision on one diff.

        `new_status` must be one of DiffRecord.STATUS_ACCEPTED,
        STATUS_REJECTED_BREACH, STATUS_RETAINED, STATUS_REMOVED depending on
        the record's change_type. Applying accepted changes to the Vault
        baseline happens in the ingestion/apply pipeline, not here.
        """
        diff_record = self.get_queryset().get(pk=pk)
        new_status = request.data.get('status')
        note = request.data.get('note', '')

        valid_statuses = {
            DiffRecord.STATUS_ACCEPTED,
            DiffRecord.STATUS_REJECTED_BREACH,
            DiffRecord.STATUS_RETAINED,
            DiffRecord.STATUS_REMOVED,
        }
        if new_status not in valid_statuses:
            return Response({'error': f'status must be one of {sorted(valid_statuses)}'}, status=400)

        diff_record.status = new_status
        diff_record.resolved_by = request.user
        diff_record.resolved_at = timezone.now()
        diff_record.resolution_note = note
        diff_record.save()

        AuditLogEntry.objects.create(
            actor=request.user,
            action=f'diff_record_{new_status}',
            batch=diff_record.batch,
            diff_record=diff_record,
            details={'note': note},
        )
        return Response(DiffRecordSerializer(diff_record).data)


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
