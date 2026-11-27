"""Sign-in sessions that end after a period of inactivity.

DRF's built-in tokens never expire: whoever holds one is signed in until they
sign out, even on a computer left unattended. Here a token also remembers when
it was last used, and one that has been idle longer than
settings.AUTH_IDLE_TIMEOUT_HOURS is deleted and refused. Active use keeps a
session alive; stopping ends it.

(The login view lives in api/login.py: it needs parts of DRF that themselves load
this module at start-up, so importing them here would be circular.)
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import TokenAuthentication

from .models import TokenActivity

# "Last seen" is refreshed at most this often, not on every request: the screens poll every
# few seconds, and a database write per poll would be needless load.
TOUCH_INTERVAL = timedelta(minutes=1)


def idle_limit():
    return timedelta(hours=settings.AUTH_IDLE_TIMEOUT_HOURS)


class IdleExpiringTokenAuthentication(TokenAuthentication):
    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        now = timezone.now()
        # A token from before this feature has no record yet: it starts its idle clock now.
        activity, _ = TokenActivity.objects.get_or_create(token=token, defaults={'last_seen': now})
        if now - activity.last_seen > idle_limit():
            token.delete()  # takes its activity record with it
            raise exceptions.AuthenticationFailed('Your session ended after a period of inactivity. Please sign in again.')
        if now - activity.last_seen > TOUCH_INTERVAL:
            TokenActivity.objects.filter(pk=activity.pk).update(last_seen=now)
        return user, token
