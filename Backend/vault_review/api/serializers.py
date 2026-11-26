from rest_framework import serializers

from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, IntegrityCheck, SyncBatch, Tier, TrackedTable,
)


class TierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tier
        fields = ['id', 'name', 'order']


class TrackedTableSerializer(serializers.ModelSerializer):
    tier_name = serializers.CharField(source='tier.name', read_only=True)

    class Meta:
        model = TrackedTable
        fields = [
            'id', 'table_name', 'display_name', 'tier', 'tier_name', 'natural_key_columns', 'ignored_columns',
            'is_active', 'notes', 'created_at', 'updated_at',
        ]


class SyncBatchSerializer(serializers.ModelSerializer):
    uploaded_by = serializers.StringRelatedField()

    class Meta:
        model = SyncBatch
        fields = ['id', 'batch_type', 'source_filename', 'uploaded_by', 'uploaded_at', 'status', 'error_message']


class DiffRecordDecisionSerializer(serializers.ModelSerializer):
    actor = serializers.StringRelatedField()

    class Meta:
        model = DiffRecordDecision
        fields = ['id', 'actor', 'decision', 'note', 'created_at', 'updated_at']


class DiffRecordSerializer(serializers.ModelSerializer):
    tracked_table_name = serializers.SerializerMethodField()
    batch_filename = serializers.CharField(source='batch.source_filename', read_only=True)
    resolved_by = serializers.StringRelatedField()
    decisions = DiffRecordDecisionSerializer(many=True, read_only=True)
    is_disputed = serializers.SerializerMethodField()

    def get_tracked_table_name(self, obj):
        return obj.tracked_table.display_name or obj.tracked_table.table_name

    def get_is_disputed(self, obj):
        decisions = list(obj.decisions.all())
        return len({d.actor_id for d in decisions}) >= 2 and len({d.decision for d in decisions}) > 1

    class Meta:
        model = DiffRecord
        fields = [
            'id', 'batch', 'batch_filename', 'tracked_table', 'tracked_table_name', 'tier_at_diff_time',
            'natural_key', 'change_type', 'old_value', 'new_value', 'status',
            'resolved_by', 'resolved_at', 'resolution_note', 'created_at',
            'decisions', 'is_disputed',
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

class IntegrityCheckSerializer(serializers.ModelSerializer):
    triggered_by = serializers.StringRelatedField()

    class Meta:
        model = IntegrityCheck
        fields = ['id', 'started_at', 'finished_at', 'triggered_by', 'status', 'tables_checked', 'rows_checked', 'details']
