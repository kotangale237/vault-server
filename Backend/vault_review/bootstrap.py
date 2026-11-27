"""Setting up the very first account on a fresh install, and recovering access.

A freshly migrated database has the default tiers but no users, so nobody could sign in.
`create_first_admin` (the management command) calls into here to create one administrator
with a well-known starting password. That password is only a starting point: the account is
marked so the server refuses everything except choosing a new password, name and username
until that is done (see permissions.RolePermission and api/views.change_password).

Deliberately not done in a database migration: a migration would silently create a
known-password account on every blank database (test copies, restored backups) and can't be
re-run to recover access later. See management/commands/create_first_admin.py.
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.authtoken.models import Token

from .models import AuditLogEntry, UserProfile

DEFAULT_ADMIN_USERNAME = 'admin'
DEFAULT_ADMIN_PASSWORD = 'admin123'


def create_first_admin():
    """Create the starting administrator, but only if there are no users at all.

    Returns True if it created the account, False if users already exist (nothing is touched)."""
    User = get_user_model()
    with transaction.atomic():
        if User.objects.exists():
            return False
        user = User(username=DEFAULT_ADMIN_USERNAME)
        user.set_password(DEFAULT_ADMIN_PASSWORD)
        user.save()
        UserProfile.objects.create(
            user=user, full_name='Administrator', role=UserProfile.ROLE_ADMIN,
            must_change_password=True, initial_setup=True,
        )
        AuditLogEntry.objects.create(actor=None, action='initial_admin_created', details={'username': user.username})
    return True


def reset_admin_password(username):
    """Put an admin account back to the starting password (recovery, run from the server).

    The account must change it again at next sign-in. Everything the account was signed in with
    is ended, and an inactive account is switched back on, since the point is to get an admin back in."""
    User = get_user_model()
    with transaction.atomic():
        try:
            user = User.objects.select_related('profile').get(username=username)
        except User.DoesNotExist:
            raise ValueError(f'There is no account named "{username}".') from None
        profile = getattr(user, 'profile', None)
        if profile is None or profile.role != UserProfile.ROLE_ADMIN:
            raise ValueError(f'"{username}" is not an admin account.')
        reactivated = not user.is_active
        user.is_active = True
        user.set_password(DEFAULT_ADMIN_PASSWORD)
        user.save()
        profile.must_change_password = True
        profile.save(update_fields=['must_change_password'])
        Token.objects.filter(user=user).delete()
        AuditLogEntry.objects.create(
            actor=None, action='admin_password_reset_by_command',
            details={'username': user.username, 'reactivated': reactivated},
        )
    return user, reactivated


def admin_usernames():
    return list(
        get_user_model().objects.filter(profile__role=UserProfile.ROLE_ADMIN).order_by('username')
        .values_list('username', flat=True)
    )
