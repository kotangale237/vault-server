from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.response import Response

from vault_review.models import TokenActivity


class LoginView(ObtainAuthToken):
    """Username + password in, token out. Differs from DRF's own view in two ways:

    * It ignores any token sent along with the request. Otherwise a stale or expired
      token left in the browser would make the sign-in itself fail.
    * Signing in restarts the idle clock. The same token is reused across sign-ins,
      so without this an expired session's old token would be refused again at once.
    """

    authentication_classes = []

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        token, _ = Token.objects.get_or_create(user=serializer.validated_data['user'])
        TokenActivity.objects.update_or_create(token=token, defaults={'last_seen': timezone.now()})
        return Response({'token': token.key})
