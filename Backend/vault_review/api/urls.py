from django.urls import path
from rest_framework.routers import DefaultRouter

from .login import LoginView
from .views import (
    AuditLogEntryViewSet, BaselineViewSet, DiffRecordViewSet, IntegrityCheckViewSet, SyncBatchViewSet, TierViewSet, TrackedTableViewSet,
    UserViewSet, change_password, dashboard, whoami,
)

router = DefaultRouter()
router.register('tiers', TierViewSet, basename='tier')
router.register('tracked-tables', TrackedTableViewSet, basename='tracked-table')
router.register('sync-batches', SyncBatchViewSet, basename='sync-batch')
router.register('diff-records', DiffRecordViewSet, basename='diff-record')
router.register('audit-log', AuditLogEntryViewSet, basename='audit-log')
router.register('integrity', IntegrityCheckViewSet, basename='integrity')
router.register('users', UserViewSet, basename='user')
router.register('baseline', BaselineViewSet, basename='baseline')

urlpatterns = [
    path('auth/login/', LoginView.as_view(), name='api-login'),
    path('auth/whoami/', whoami, name='api-whoami'),
    path('dashboard/', dashboard, name='api-dashboard'),
    path('auth/change-password/', change_password, name='api-change-password'),
] + router.urls
