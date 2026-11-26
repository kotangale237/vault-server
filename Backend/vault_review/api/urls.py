from django.urls import path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from .views import (
    AuditLogEntryViewSet, DiffRecordViewSet, IntegrityCheckViewSet, SyncBatchViewSet, TierViewSet, TrackedTableViewSet,
    UserViewSet, change_password, whoami,
)

router = DefaultRouter()
router.register('tiers', TierViewSet, basename='tier')
router.register('tracked-tables', TrackedTableViewSet, basename='tracked-table')
router.register('sync-batches', SyncBatchViewSet, basename='sync-batch')
router.register('diff-records', DiffRecordViewSet, basename='diff-record')
router.register('audit-log', AuditLogEntryViewSet, basename='audit-log')
router.register('integrity', IntegrityCheckViewSet, basename='integrity')
router.register('users', UserViewSet, basename='user')

urlpatterns = [
    path('auth/login/', obtain_auth_token, name='api-login'),
    path('auth/whoami/', whoami, name='api-whoami'),
    path('auth/change-password/', change_password, name='api-change-password'),
] + router.urls
