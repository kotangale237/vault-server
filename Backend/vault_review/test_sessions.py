from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from vault_review.models import TokenActivity, UserProfile


class SessionExpiryTests(TestCase):
    """Sign-ins end after a period of inactivity. These use real token headers (not force_authenticate)."""

    PASSWORD = 'Correct-Horse-Battery-9'

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('ada', password=cls.PASSWORD)
        UserProfile.objects.create(user=cls.user, full_name='Ada', role=UserProfile.ROLE_ADMIN)

    def sign_in(self, **headers):
        client = APIClient()
        client.credentials(**headers)
        return client.post('/api/auth/login/', {'username': 'ada', 'password': self.PASSWORD}, format='json')

    def client_with(self, key):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {key}')
        return client

    def token(self):
        return Token.objects.get(user=self.user)

    def age(self, **delta):
        TokenActivity.objects.filter(token__user=self.user).update(last_seen=timezone.now() - timedelta(**delta))

    def whoami(self, key):
        return self.client_with(key).get('/api/auth/whoami/')

    # --- the ordinary path ---

    def test_signing_in_starts_a_working_session(self):
        res = self.sign_in()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(TokenActivity.objects.filter(token__user=self.user).exists())
        self.assertTrue(self.whoami(res.data['token']).data['authenticated'])

    def test_wrong_password_is_still_a_400(self):
        res = APIClient().post('/api/auth/login/', {'username': 'ada', 'password': 'nope'}, format='json')
        self.assertEqual(res.status_code, 400)

    # --- ending idle sessions ---

    def test_an_idle_session_is_refused_and_removed(self):
        key = self.sign_in().data['token']
        self.age(hours=9)
        res = self.whoami(key)
        self.assertEqual(res.status_code, 401)
        self.assertIn('inactivity', res.data['detail'])
        self.assertFalse(Token.objects.filter(key=key).exists())

    def test_a_session_just_inside_the_limit_still_works(self):
        key = self.sign_in().data['token']
        self.age(hours=7, minutes=59)
        self.assertEqual(self.whoami(key).status_code, 200)

    def test_using_the_session_keeps_it_alive(self):
        key = self.sign_in().data['token']
        self.age(hours=7)
        self.assertEqual(self.whoami(key).status_code, 200)       # used after 7 idle hours: clock restarts
        activity = TokenActivity.objects.get(token__user=self.user)
        self.assertLess(timezone.now() - activity.last_seen, timedelta(minutes=1))
        self.age(hours=7)                                          # idle another 7 hours: still fine
        self.assertEqual(self.whoami(key).status_code, 200)

    def test_last_seen_is_not_rewritten_on_every_request(self):
        key = self.sign_in().data['token']
        recent = timezone.now() - timedelta(seconds=10)
        TokenActivity.objects.filter(token__user=self.user).update(last_seen=recent)
        self.whoami(key)
        self.assertEqual(TokenActivity.objects.get(token__user=self.user).last_seen, recent)

    def test_the_limit_comes_from_settings(self):
        key = self.sign_in().data['token']
        self.age(hours=2)
        with override_settings(AUTH_IDLE_TIMEOUT_HOURS=1):
            self.assertEqual(self.whoami(key).status_code, 401)

    def test_a_token_from_before_this_feature_gets_a_fresh_clock(self):
        token = Token.objects.create(user=self.user)
        self.assertFalse(TokenActivity.objects.exists())
        self.assertEqual(self.whoami(token.key).status_code, 200)
        self.assertTrue(TokenActivity.objects.filter(token=token).exists())

    def test_a_deactivated_user_is_refused(self):
        key = self.sign_in().data['token']
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.whoami(key).status_code, 401)

    # --- signing in again afterwards ---

    def test_signing_in_after_expiry_works_even_with_the_stale_token_still_in_the_browser(self):
        old_key = self.sign_in().data['token']
        self.age(hours=9)
        self.assertEqual(self.whoami(old_key).status_code, 401)
        # The browser still sends the dead token along with the new sign-in.
        res = self.sign_in(HTTP_AUTHORIZATION=f'Token {old_key}')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.whoami(res.data['token']).status_code, 200)

    def test_a_garbage_token_header_does_not_block_signing_in(self):
        self.assertEqual(self.sign_in(HTTP_AUTHORIZATION='Token not-a-real-token').status_code, 200)

    def test_signing_in_restarts_the_clock_of_a_reused_token(self):
        # The same token is reused across sign-ins. If the clock were not restarted,
        # an old token would be refused again the moment it was handed back.
        first = self.sign_in().data['token']
        self.age(hours=20)  # long idle, but nothing has used the token yet, so it still exists
        second = self.sign_in().data['token']
        self.assertEqual(first, second)
        self.assertEqual(self.whoami(second).status_code, 200)

    def test_an_expired_token_on_a_data_page_is_a_401_the_frontend_can_act_on(self):
        key = self.sign_in().data['token']
        self.age(hours=9)
        self.assertEqual(self.client_with(key).get('/api/dashboard/').status_code, 401)
