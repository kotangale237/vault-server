from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models


class Tier(models.Model):
    """A reviewer-defined priority bucket (e.g. "Critical", "Routine").

    Deliberately not a fixed enum: the original design doc calls the tier
    classification "configurable and can evolve as institutional
    requirements change," so tiers are user-created/renamable data, not
    hardcoded choices.
    """

    name = models.CharField(max_length=100, unique=True)
    order = models.PositiveIntegerField(default=0, help_text='Left-to-right tab position.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return self.name


class TrackedTable(models.Model):
    """Configuration for one Fusion table the Vault watches for changes.

    Table/column names refer to the *source* Postgres schema (the dump from
    Fusion's live database), not a Django model here -- the Vault never
    defines Django models for Fusion's tables, since which tables matter is
    meant to be configurable data, not code.
    """

    table_name = models.CharField(max_length=255, unique=True)
    display_name = models.CharField(max_length=255, blank=True)
    tier = models.ForeignKey(Tier, on_delete=models.PROTECT, related_name='tracked_tables')
    natural_key_columns = models.JSONField(
        default=list, blank=True,
        help_text='Ordered list of column names that uniquely identify a row, '
                   'e.g. ["roll_no", "course_id", "semester", "academic_year"]. '
                   'Needed because Fusion\'s auto-increment ids are not portable -- '
                   'a table discovered from the baseline with no key set yet is skipped '
                   'by the diff engine until one is configured.'
    )
    ignored_columns = models.JSONField(
        default=list, blank=True,
        help_text='Columns excluded from both change comparison and baseline inserts -- '
                   'typically the table\'s own surrogate id column, which is meaningless '
                   'across systems and would otherwise register as a false conflict on '
                   'every sync (or collide with the baseline\'s own sequence on insert).'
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
    TYPE_DIFF = 'diff'
    TYPE_SEED_BASELINE = 'seed_baseline'
    TYPE_CHOICES = [
        (TYPE_DIFF, 'Compare against baseline'),
        (TYPE_SEED_BASELINE, 'Set as baseline'),
    ]

    STATUS_PENDING = 'pending'
    STATUS_STAGING = 'staging'
    STATUS_DIFFING = 'diffing'
    STATUS_DIFFED = 'diffed'
    STATUS_SEEDED = 'seeded'
    STATUS_FAILED = 'failed'
    STATUS_APPLIED = 'applied'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_STAGING, 'Restoring to staging'),
        (STATUS_DIFFING, 'Diffing'),
        (STATUS_DIFFED, 'Diffed, awaiting review'),
        (STATUS_SEEDED, 'Baseline seeded'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_APPLIED, 'Applied to baseline'),
    ]

    batch_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_DIFF)
    source_filename = models.CharField(max_length=500)
    dump_file = models.FileField(upload_to='sync_uploads/')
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
    tier_at_diff_time = models.CharField(
        max_length=100, help_text="Snapshot of the tracked table's tier name at diff time -- "
                                   "tiers can be renamed/reordered later without rewriting history."
    )
    natural_key = models.JSONField(
        encoder=DjangoJSONEncoder, help_text='Natural-key column/value pairs identifying this row.'
    )
    change_type = models.CharField(max_length=20, choices=CHANGE_CHOICES)
    old_value = models.JSONField(
        encoder=DjangoJSONEncoder, null=True, blank=True, help_text='Row snapshot from the Vault baseline, if any.'
    )
    new_value = models.JSONField(
        encoder=DjangoJSONEncoder, null=True, blank=True, help_text='Row snapshot from the uploaded dump, if any.'
    )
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


class DiffRecordDecision(models.Model):
    """One admin's individual vote on a diff record -- dual control.

    A row never gets applied off a single admin's click; it takes two
    different admins independently recording the same decision (see
    apply_resolution() callers in api/views.py, which only touch the
    baseline once every distinct actor's decision here agrees). Visible
    by design (not blind): a second reviewer sees the first one's choice
    before casting their own.
    """

    diff_record = models.ForeignKey(DiffRecord, on_delete=models.CASCADE, related_name='decisions')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='diff_decisions')
    decision = models.CharField(max_length=20, choices=DiffRecord.STATUS_CHOICES)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('diff_record', 'actor')
        ordering = ['created_at']

    def __str__(self):
        return f'{self.actor}: {self.decision} on diff {self.diff_record_id}'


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


class BaselineRowHash(models.Model):
    """The integrity ledger: one signed fingerprint per distinct baseline row.

    Only the Vault's own code writes here, at the same moment it writes the
    baseline (see integrity.record_change). Anything in the baseline that
    isn't accounted for by this ledger got there some other way.
    `count` exists because keyless tables can legitimately hold identical rows.
    """

    table_name = models.CharField(max_length=255)
    row_hash = models.CharField(max_length=64)
    count = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['table_name', 'row_hash'], name='uniq_ledger_table_hash')]


class IntegrityCheck(models.Model):
    STATUS_RUNNING = 'running'
    STATUS_OK = 'ok'
    STATUS_TAMPERED = 'tampered'
    STATUS_ERROR = 'error'
    STATUS_CHOICES = [
        (STATUS_RUNNING, 'Running'),
        (STATUS_OK, 'Baseline matches ledger'),
        (STATUS_TAMPERED, 'Baseline differs from ledger'),
        (STATUS_ERROR, 'Check failed to run'),
    ]

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='integrity_checks',
        help_text='Empty when run from the scheduled command.',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RUNNING)
    tables_checked = models.PositiveIntegerField(default=0)
    rows_checked = models.PositiveIntegerField(default=0)
    details = models.JSONField(encoder=DjangoJSONEncoder, default=dict, blank=True)

    class Meta:
        ordering = ['-started_at']
