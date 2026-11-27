from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from vault_review.models import AuditLogEntry, DiffRecord, SyncBatch, Tier, TrackedTable, UserProfile

User = get_user_model()
STRONG = 'Correct-Horse-Battery-9'


def make_user(username, role, password=STRONG, **extra):
    user = User.objects.create_user(username, password=password, **extra)
    if role:
        UserProfile.objects.create(user=user, full_name=username.title(), role=role)
    return user


def client_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class RoleAccessTests(TestCase):
    """What each role may and may not do, checked through the real API."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user('ada', UserProfile.ROLE_ADMIN)
        cls.reviewer = make_user('rev', UserProfile.ROLE_REVIEWER)
        cls.auditor = make_user('aud', UserProfile.ROLE_AUDITOR)
        cls.norole = make_user('nobody', None)
        cls.tier = Tier.objects.first() or Tier.objects.create(name='Critical', order=0)
        cls.table = TrackedTable.objects.create(table_name='grades', tier=cls.tier, natural_key_columns=['roll'])
        batch = SyncBatch.objects.create(source_filename='d.sql', dump_file='x.sql', uploaded_by=cls.admin)
        cls.record = DiffRecord.objects.create(
            batch=batch, tracked_table=cls.table, tier_at_diff_time=cls.tier.name,
            natural_key={'roll': 'A1'}, change_type=DiffRecord.CHANGE_NEW, new_value={'roll': 'A1'},
        )

    def status(self, user, method, url, data=None):
        return getattr(client_for(user), method)(url, data or {}, format='json').status_code

    def assertAllowed(self, user, method, url, data=None):
        code = self.status(user, method, url, data)
        self.assertNotIn(code, (401, 403), f'{user.username} should be allowed {method.upper()} {url}, got {code}')

    def assertDenied(self, user, method, url, data=None):
        self.assertEqual(self.status(user, method, url, data), 403, f'{user.username} {method.upper()} {url}')

    # --- everyone with a role can read ---

    def test_all_roles_can_read(self):
        for user in (self.admin, self.reviewer, self.auditor):
            for url in ('/api/tiers/', '/api/tracked-tables/', '/api/sync-batches/', '/api/diff-records/',
                        '/api/audit-log/'):
                self.assertAllowed(user, 'get', url)

    # --- voting ---

    def test_admin_and_reviewer_can_vote_auditor_cannot(self):
        url = f'/api/diff-records/{self.record.pk}/resolve/'
        with mock.patch('vault_review.pipeline.apply_resolution'):
            self.assertAllowed(self.admin, 'post', url, {'status': 'accepted'})
            self.assertAllowed(self.reviewer, 'post', url, {'status': 'accepted'})
        self.assertDenied(self.auditor, 'post', url, {'status': 'accepted'})

    def test_auditor_cannot_bulk_approve(self):
        self.assertDenied(self.auditor, 'post', '/api/diff-records/bulk_approve_new/')

    # --- settings, uploads: admin only ---

    def test_only_admin_can_change_tiers_and_tables(self):
        self.assertAllowed(self.admin, 'post', '/api/tiers/', {'name': 'Extra'})
        for user in (self.reviewer, self.auditor):
            self.assertDenied(user, 'post', '/api/tiers/', {'name': 'Nope'})
            self.assertDenied(user, 'patch', f'/api/tracked-tables/{self.table.pk}/', {'ignored_columns': ['marks']})
            self.assertDenied(user, 'post', '/api/tracked-tables/sync_from_baseline/')

    def test_only_admin_can_upload_or_export(self):
        for user in (self.reviewer, self.auditor):
            for url in ('/api/sync-batches/upload/', '/api/sync-batches/set_baseline/',
                        '/api/sync-batches/export_baseline/', '/api/sync-batches/save_snapshot/'):
                self.assertDenied(user, 'post', url)

    # --- integrity ---

    def test_integrity_is_for_admins_only(self):
        for user in (self.reviewer, self.auditor):
            self.assertDenied(user, 'get', '/api/integrity/status/')
            self.assertDenied(user, 'get', '/api/integrity/')
            self.assertDenied(user, 'post', '/api/integrity/verify/')
            self.assertDenied(user, 'post', '/api/integrity/initialize/')
        self.assertEqual(self.status(self.admin, 'get', '/api/integrity/status/'), 200)
        self.assertEqual(self.status(self.admin, 'get', '/api/integrity/'), 200)
        # allowed through the role check (then fails on its own rule: no ledger yet -> 400)
        self.assertEqual(self.status(self.admin, 'post', '/api/integrity/verify/'), 400)

    # --- users page ---

    def test_only_admin_can_see_or_manage_users(self):
        self.assertAllowed(self.admin, 'get', '/api/users/')
        for user in (self.reviewer, self.auditor):
            self.assertDenied(user, 'get', '/api/users/')
            self.assertDenied(user, 'post', '/api/users/', {
                'username': 'x', 'full_name': 'X', 'role': 'admin', 'password': STRONG,
            })

    # --- no role means no access (fail closed) ---

    def test_user_without_a_role_gets_nothing(self):
        for url in ('/api/tiers/', '/api/diff-records/', '/api/audit-log/', '/api/users/'):
            self.assertDenied(self.norole, 'get', url)

    def test_superuser_without_profile_is_treated_as_admin(self):
        boss = User.objects.create_superuser('boss', password=STRONG)
        self.assertAllowed(boss, 'get', '/api/users/')

    def test_deactivated_user_loses_access(self):
        gone = make_user('gone', UserProfile.ROLE_ADMIN)
        gone.is_active = False
        gone.save()
        self.assertEqual(self.status(gone, 'get', '/api/tiers/'), 403)

    def test_anonymous_gets_401(self):
        self.assertEqual(APIClient().get('/api/tiers/').status_code, 401)

    def test_whoami_reports_role_and_name(self):
        data = client_for(self.reviewer).get('/api/auth/whoami/').data
        self.assertEqual((data['role'], data['full_name']), ('reviewer', 'Rev'))


class UserManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user('ada', UserProfile.ROLE_ADMIN)

    def api(self, user=None):
        return client_for(user or self.admin)

    def new_user(self, **overrides):
        body = {'username': 'priya', 'full_name': 'Priya Sharma', 'role': 'reviewer', 'password': STRONG}
        body.update(overrides)
        return self.api().post('/api/users/', body, format='json')

    def test_create_user_with_name_role_and_password(self):
        res = self.new_user()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['full_name'], res.data['role']), ('Priya Sharma', 'reviewer'))
        self.assertNotIn('password', res.data)
        user = User.objects.get(username='priya')
        self.assertTrue(user.check_password(STRONG))
        self.assertNotEqual(user.password, STRONG)
        self.assertTrue(AuditLogEntry.objects.filter(action='user_created').exists())

    def test_new_user_can_log_in_and_sees_their_role(self):
        self.new_user()
        token = APIClient().post('/api/auth/login/', {'username': 'priya', 'password': STRONG}, format='json').data['token']
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(client.get('/api/auth/whoami/').data['role'], 'reviewer')

    def test_weak_password_rejected(self):
        self.assertEqual(self.new_user(password='12345').status_code, 400)

    def test_password_required_on_create(self):
        res = self.api().post('/api/users/', {'username': 'q', 'full_name': 'Q', 'role': 'auditor'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_bad_role_rejected(self):
        self.assertEqual(self.new_user(role='superhero').status_code, 400)

    def test_duplicate_username_rejected(self):
        self.new_user()
        self.assertEqual(self.new_user().status_code, 400)

    def test_change_role(self):
        user_id = self.new_user().data['id']
        res = self.api().patch(f'/api/users/{user_id}/', {'role': 'auditor'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['role'], 'auditor')

    def test_admin_cannot_demote_or_deactivate_themselves(self):
        other_admin = make_user('ben', UserProfile.ROLE_ADMIN)  # so "last admin" isn't the reason
        self.assertEqual(self.api().patch(f'/api/users/{self.admin.pk}/', {'role': 'reviewer'}, format='json').status_code, 400)
        self.assertEqual(self.api().patch(f'/api/users/{self.admin.pk}/', {'is_active': False}, format='json').status_code, 400)
        self.assertEqual(other_admin.profile.role, 'admin')

    def test_cannot_remove_the_last_admin(self):
        second = make_user('ben', UserProfile.ROLE_ADMIN)
        # ben tries to demote ada while ben is the only *other* admin -> allowed
        self.assertEqual(self.api(second).patch(f'/api/users/{self.admin.pk}/', {'role': 'auditor'}, format='json').status_code, 200)
        # now ben is the only admin; nobody else may remove him (ada is an auditor and can't, and he can't himself)
        self.assertEqual(self.api(second).patch(f'/api/users/{second.pk}/', {'role': 'auditor'}, format='json').status_code, 400)

    def test_deactivating_blocks_login_and_kills_sessions(self):
        user_id = self.new_user().data['id']
        APIClient().post('/api/auth/login/', {'username': 'priya', 'password': STRONG}, format='json')
        self.assertTrue(Token.objects.filter(user_id=user_id).exists())
        self.api().patch(f'/api/users/{user_id}/', {'is_active': False}, format='json')
        self.assertFalse(Token.objects.filter(user_id=user_id).exists())
        res = APIClient().post('/api/auth/login/', {'username': 'priya', 'password': STRONG}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_admin_password_reset_signs_user_out_and_logs_it(self):
        user_id = self.new_user().data['id']
        APIClient().post('/api/auth/login/', {'username': 'priya', 'password': STRONG}, format='json')
        new_pw = 'Another-Strong-Pass-7'
        self.assertEqual(self.api().patch(f'/api/users/{user_id}/', {'password': new_pw}, format='json').status_code, 200)
        self.assertFalse(Token.objects.filter(user_id=user_id).exists())
        self.assertTrue(User.objects.get(pk=user_id).check_password(new_pw))
        self.assertTrue(AuditLogEntry.objects.filter(action='user_password_reset').exists())

    def test_users_cannot_be_deleted(self):
        user_id = self.new_user().data['id']
        self.assertEqual(self.api().delete(f'/api/users/{user_id}/').status_code, 405)

    def test_list_includes_profileless_superuser(self):
        User.objects.create_superuser('boss', password=STRONG)
        res = self.api().get('/api/users/')
        self.assertEqual(res.status_code, 200)
        boss = next(u for u in res.data if u['username'] == 'boss')
        self.assertEqual(boss['role'], 'admin')

    # --- changing your own password ---

    def test_change_own_password(self):
        user = make_user('lee', UserProfile.ROLE_AUDITOR)
        res = client_for(user).post(
            '/api/auth/change-password/', {'old_password': STRONG, 'new_password': 'Brand-New-Pass-42'}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn('token', res.data)
        user.refresh_from_db()
        self.assertTrue(user.check_password('Brand-New-Pass-42'))

    def test_change_password_needs_correct_current_one(self):
        user = make_user('lee', UserProfile.ROLE_AUDITOR)
        res = client_for(user).post(
            '/api/auth/change-password/', {'old_password': 'wrong', 'new_password': 'Brand-New-Pass-42'}, format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_change_password_rejects_weak_new_password(self):
        user = make_user('lee', UserProfile.ROLE_AUDITOR)
        res = client_for(user).post(
            '/api/auth/change-password/', {'old_password': STRONG, 'new_password': '1234'}, format='json',
        )
        self.assertEqual(res.status_code, 400)
