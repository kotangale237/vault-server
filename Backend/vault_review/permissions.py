"""Who may do what.

Admin    full access: users, table/tier settings, uploads, baseline export,
         integrity setup, and voting.
Reviewer votes on changes (including bulk accept of new rows) and may run an
         integrity check. Read-only everywhere else.
Auditor  read-only everywhere. Can see everything, change nothing.

Each API view declares its rules with three attributes, read by RolePermission:

    read_roles    roles allowed on safe (GET/HEAD/OPTIONS) requests
    write_roles   roles allowed on every other request
    action_roles  {action name: roles} overrides for specific actions

A user whose password is still a temporary one is refused everywhere except the screens for
choosing a new one. A user with no profile, other than a superuser (treated as admin so a fresh
`createsuperuser` can always get in and create the first accounts), has no
access. Failing closed matters here: a forgotten profile must never mean
"full access".
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import UserProfile

ADMIN = UserProfile.ROLE_ADMIN
REVIEWER = UserProfile.ROLE_REVIEWER
AUDITOR = UserProfile.ROLE_AUDITOR

EVERYONE = frozenset({ADMIN, REVIEWER, AUDITOR})
ADMIN_ONLY = frozenset({ADMIN})
VOTERS = frozenset({ADMIN, REVIEWER})


def role_of(user):
    if not user or not user.is_authenticated or not user.is_active:
        return None
    profile = getattr(user, 'profile', None)
    if profile is not None:
        return profile.role
    return ADMIN if user.is_superuser else None


class RolePermission(BasePermission):
    message = 'Your role does not allow this action.'

    def has_permission(self, request, view):
        role = role_of(request.user)
        if role is None:
            return False
        profile = getattr(request.user, 'profile', None)
        if profile is not None and profile.must_change_password:
            # Temporary password: nothing else works until the person has chosen their own.
            # (whoami and change-password don't use this class, so they stay reachable.)
            self.message = 'You must choose a new password before you can continue.'
            return False
        action_roles = getattr(view, 'action_roles', {})
        action = getattr(view, 'action', None)
        if action in action_roles:
            allowed = action_roles[action]
        elif request.method in SAFE_METHODS:
            allowed = getattr(view, 'read_roles', EVERYONE)
        else:
            allowed = getattr(view, 'write_roles', ADMIN_ONLY)
        return role in allowed
