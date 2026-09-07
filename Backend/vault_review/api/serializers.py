from rest_framework import serializers

from vault_review.models import AuditLogEntry, DiffRecord, SyncBatch, TrackedTable


class TrackedTableSerializer(serializers.ModelSerializer):
    class Meta:
        model = TrackedTable
        fields = [
            'id', 'table_name', 'display_name', 'tier', 'natural_key_columns',
            'is_active', 'notes', 'created_at', 'updated_at',
        ]


class SyncBatchSerializer(serializers.ModelSerializer):
    uploaded_by = serializers.StringRelatedField()

    class Meta:
        model = SyncBatch
        fields = ['id', 'source_filename', 'uploaded_by', 'uploaded_at', 'status', 'error_message']


class DiffRecordSerializer(serializers.ModelSerializer):
    tracked_table_name = serializers.CharField(source='tracked_table.display_name', read_only=True)
    resolved_by = serializers.StringRelatedField()

    class Meta:
        model = DiffRecord
        fields = [
            'id', 'batch', 'tracked_table', 'tracked_table_name', 'tier_at_diff_time',
            'natural_key', 'change_type', 'old_value', 'new_value', 'status',
            'resolved_by', 'resolved_at', 'resolution_note', 'created_at',
        ]
        read_only_fields = [
            'batch', 'tracked_table', 'tier_at_diff_time', 'natural_key',
            'change_type', 'old_value', 'new_value', 'created_at',
        ]


class AuditLogEntrySerializer(serializers.ModelSerializer):
    actor = serializers.StringRelatedField()

    class Meta:
        model = AuditLogEntry
        fields = ['id', 'timestamp', 'actor', 'action', 'batch', 'diff_record', 'details']
