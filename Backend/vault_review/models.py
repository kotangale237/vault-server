from django.conf import settings
from django.db import models


class TrackedTable(models.Model):
    """Configuration for one Fusion table the Vault watches for changes.

    Table/column names refer to the *source* Postgres schema (the dump from
    Fusion's live database), not a Django model here -- the Vault never
    defines Django models for Fusion's tables, since which tables matter is
    meant to be configurable data, not code.
    """

    TIER_CRITICAL = 'critical'
    TIER_REVIEW_OPTIONAL = 'review_optional'
    TIER_ROUTINE = 'routine'
    TIER_CHOICES = [
        (TIER_CRITICAL, 'Critical'),
        (TIER_REVIEW_OPTIONAL, 'Review-optional'),
        (TIER_ROUTINE, 'Routine'),
    ]

    table_name = models.CharField(max_length=255, unique=True)
    display_name = models.CharField(max_length=255, blank=True)
    tier = models.CharField(max_length=20, choices=TIER_CHOICES, default=TIER_REVIEW_OPTIONAL)
    natural_key_columns = models.JSONField(
        help_text='Ordered list of column names that uniquely identify a row, '
                   'e.g. ["roll_no", "course_id", "semester", "academic_year"]. '
                   'Required because Fusion\'s auto-increment ids are not portable.'
    )
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['tier', 'table_name']

    def __str__(self):
        return self.display_name or self.table_name


class SyncBatch(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_STAGING = 'staging'
    STATUS_DIFFING = 'diffing'
    STATUS_DIFFED = 'diffed'
    STATUS_FAILED = 'failed'
    STATUS_APPLIED = 'applied'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_STAGING, 'Restoring to staging'),
        (STATUS_DIFFING, 'Diffing'),
        (STATUS_DIFFED, 'Diffed, awaiting review'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_APPLIED, 'Applied to baseline'),
    ]

    source_filename = models.CharField(max_length=500)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='sync_batches')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    staging_db_name = models.CharField(max_length=255, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f'{self.source_filename} ({self.uploaded_at:%Y-%m-%d %H:%M})'


class DiffRecord(models.Model):
    CHANGE_NEW = 'new'
    CHANGE_CONFLICT = 'conflict'
    CHANGE_MISSING = 'missing'
    CHANGE_CHOICES = [
        (CHANGE_NEW, 'New row'),
        (CHANGE_CONFLICT, 'Conflicting value'),
        (CHANGE_MISSING, 'Missing (deleted on source)'),
    ]

    STATUS_PENDING = 'pending'
    STATUS_AUTO_APPLIED = 'auto_applied'
    STATUS_ACCEPTED = 'accepted'
    STATUS_REJECTED_BREACH = 'rejected_breach'
    STATUS_RETAINED = 'retained'
    STATUS_REMOVED = 'removed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending review'),
        (STATUS_AUTO_APPLIED, 'Auto-applied'),
        (STATUS_ACCEPTED, 'Accepted'),
        (STATUS_REJECTED_BREACH, 'Rejected -- logged as possible breach'),
        (STATUS_RETAINED, 'Retained on Vault'),
        (STATUS_REMOVED, 'Removed from Vault'),
    ]

    batch = models.ForeignKey(SyncBatch, on_delete=models.CASCADE, related_name='diff_records')
    tracked_table = models.ForeignKey(TrackedTable, on_delete=models.PROTECT, related_name='diff_records')
    tier_at_diff_time = models.CharField(max_length=20, choices=TrackedTable.TIER_CHOICES)
    natural_key = models.JSONField(help_text='Natural-key column/value pairs identifying this row.')
    change_type = models.CharField(max_length=20, choices=CHANGE_CHOICES)
    old_value = models.JSONField(null=True, blank=True, help_text='Row snapshot from the Vault baseline, if any.')
    new_value = models.JSONField(null=True, blank=True, help_text='Row snapshot from the uploaded dump, if any.')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='resolved_diffs'
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['batch', 'tracked_table', 'status']),
        ]

    def __str__(self):
        return f'{self.tracked_table.table_name}: {self.change_type} ({self.natural_key})'


class AuditLogEntry(models.Model):
    """Append-only log. Nothing in this app should ever update or delete a row here."""

    timestamp = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_entries'
    )
    action = models.CharField(max_length=100)
    batch = models.ForeignKey(SyncBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_entries')
    diff_record = models.ForeignKey(
        DiffRecord, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_entries'
    )
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f'{self.timestamp:%Y-%m-%d %H:%M:%S} {self.action}'
