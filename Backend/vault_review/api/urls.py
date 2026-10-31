from django.urls import path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from .views import AuditLogEntryViewSet, DiffRecordViewSet, SyncBatchViewSet, TierViewSet, TrackedTableViewSet, whoami

router = DefaultRouter()
router.register('tiers', TierViewSet, basename='tier')
router.register('tracked-tables', TrackedTableViewSet, basename='tracked-table')
router.register('sync-batches', SyncBatchViewSet, basename='sync-batch')
router.register('diff-records', DiffRecordViewSet, basename='diff-record')
router.register('audit-log', AuditLogEntryViewSet, basename='audit-log')

urlpatterns = [
    path('auth/login/', obtain_auth_token, name='api-login'),
    path('auth/whoami/', whoami, name='api-whoami'),
] + router.urls
