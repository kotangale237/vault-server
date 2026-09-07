from django.contrib import admin

from .models import AuditLogEntry, DiffRecord, SyncBatch, TrackedTable


@admin.register(TrackedTable)
class TrackedTableAdmin(admin.ModelAdmin):
    list_display = ('table_name', 'display_name', 'tier', 'is_active', 'updated_at')
    list_filter = ('tier', 'is_active')
    search_fields = ('table_name', 'display_name')


@admin.register(SyncBatch)
class SyncBatchAdmin(admin.ModelAdmin):
    list_display = ('source_filename', 'uploaded_by', 'uploaded_at', 'status')
    list_filter = ('status',)
    readonly_fields = ('uploaded_at',)


@admin.register(DiffRecord)
class DiffRecordAdmin(admin.ModelAdmin):
    list_display = ('tracked_table', 'batch', 'change_type', 'tier_at_diff_time', 'status', 'created_at')
    list_filter = ('change_type', 'status', 'tier_at_diff_time', 'tracked_table')
    readonly_fields = ('created_at',)


@admin.register(AuditLogEntry)
class AuditLogEntryAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'actor', 'action', 'batch', 'diff_record')
    list_filter = ('action',)
    readonly_fields = [f.name for f in AuditLogEntry._meta.fields]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
