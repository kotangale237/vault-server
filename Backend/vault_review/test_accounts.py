from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from vault_review import audit_text, bootstrap
from vault_review.models import AuditLogEntry, UserProfile

User = get_user_model()
STRONG = 'Correct-Horse-Battery-9'
NEW_STRONG = 'Another-Strong-Pass-7'


def make_user(username, role, password=STRONG, **flags):
    user = User.objects.create_user(username, password=password)
    UserProfile.objects.create(user=user, full_name=username.title(), role=role, **flags)
    return user


def sign_in(username, password):
    res = APIClient().post('/api/auth/login/', {'username': username, 'password': password}, format='json')
    return res


def authed(key):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {key}')
    return client


def forced(client, **extra):
    body = {'old_password': STRONG, 'new_password': NEW_STRONG}
    body.update(extra)
    return client.post('/api/auth/change-password/', body, format='json')


class FirstAdminCommandTests(TestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command('create_first_admin', *args, stdout=out)
        return out.getvalue()

    def test_creates_the_starting_admin_on_an_empty_database(self):
        output = self.run_command()
        user = User.objects.get()
        self.assertEqual(user.username, 'admin')
        self.assertTrue(user.check_password('admin123'))
        self.assertEqual(user.profile.role, UserProfile.ROLE_ADMIN)
        self.assertTrue(user.profile.must_change_password)
        self.assertTrue(user.profile.initial_setup)
        self.assertIn('Created the starting admin account', output)
        self.assertTrue(AuditLogEntry.objects.filter(action='initial_admin_created').exists())

    def test_the_starting_admin_gets_no_django_admin_site_powers(self):
        self.run_command()
        user = User.objects.get()
        self.assertFalse(user.is_superuser or user.is_staff)

    def test_the_starting_admin_can_sign_in_with_the_starting_password(self):
        self.run_command()
        self.assertEqual(sign_in('admin', 'admin123').status_code, 200)

    def test_does_nothing_when_users_already_exist(self):
        make_user('asha', UserProfile.ROLE_ADMIN)
        output = self.run_command()
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(User.objects.filter(username='admin').exists())
        self.assertTrue(User.objects.get().check_password(STRONG))
        self.assertIn('nothing was changed', output)

    def test_running_it_twice_creates_one_account(self):
        self.run_command()
        self.run_command()
        self.assertEqual(User.objects.count(), 1)

    def test_it_never_touches_an_existing_admin_without_reset(self):
        # The scenario that matters: re-running setup on a live system must not reset a real admin.
        self.run_command()
        admin = User.objects.get()
        admin.set_password(NEW_STRONG)
        admin.save()
        UserProfile.objects.filter(user=admin).update(must_change_password=False, initial_setup=False)
        self.run_command()
        admin.refresh_from_db()
        self.assertTrue(admin.check_password(NEW_STRONG))
        self.assertFalse(admin.profile.must_change_password)

    # --- recovery ---

    def test_reset_restores_the_starting_password_and_ends_sessions(self):
        admin = make_user('admin', UserProfile.ROLE_ADMIN)
        key = sign_in('admin', STRONG).data['token']
        self.run_command('--reset')
        admin.refresh_from_db()
        self.assertTrue(admin.check_password('admin123'))
        self.assertTrue(admin.profile.must_change_password)
        self.assertFalse(Token.objects.filter(key=key).exists())
        self.assertTrue(AuditLogEntry.objects.filter(action='admin_password_reset_by_command').exists())

    def test_reset_can_name_the_account_and_switches_it_back_on(self):
        make_user('admin', UserProfile.ROLE_ADMIN)
        asha = make_user('asha', UserProfile.ROLE_ADMIN)
        asha.is_active = False
        asha.save()
        output = self.run_command('--reset', '--username', 'asha')
        asha.refresh_from_db()
        self.assertTrue(asha.is_active)
        self.assertTrue(asha.check_password('admin123'))
        self.assertIn('switched back on', output)
        self.assertTrue(User.objects.get(username='admin').check_password(STRONG))  # the other admin is untouched

    def test_reset_refuses_unknown_and_non_admin_accounts(self):
        make_user('asha', UserProfile.ROLE_ADMIN)
        make_user('ravi', UserProfile.ROLE_REVIEWER)
        with self.assertRaisesMessage(CommandError, 'Admin accounts: asha'):
            self.run_command('--reset')  # no account is named "admin"
        with self.assertRaisesMessage(CommandError, 'not an admin account'):
            self.run_command('--reset', '--username', 'ravi')
        self.assertTrue(User.objects.get(username='ravi').check_password(STRONG))


class ForcedPasswordChangeTests(TestCase):
    """A temporary password lets someone sign in and do exactly one thing: choose their own."""

    def setUp(self):
        self.user = make_user('ravi', UserProfile.ROLE_REVIEWER, must_change_password=True)
        self.key = sign_in('ravi', STRONG).data['token']
        self.client = authed(self.key)

    def test_everything_else_is_refused_by_the_server(self):
        for url in ('/api/dashboard/', '/api/tiers/', '/api/diff-records/', '/api/audit-log/', '/api/sync-batches/',
                    '/api/integrity/status/', '/api/tracked-tables/'):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 403, url)
            self.assertIn('new password', res.data['detail'])

    def test_whoami_still_works_and_says_a_change_is_required(self):
        data = self.client.get('/api/auth/whoami/').data
        self.assertTrue(data['must_change_password'])
        self.assertFalse(data['initial_setup'])

    def test_choosing_a_password_unlocks_everything(self):
        res = forced(self.client)
        self.assertEqual(res.status_code, 200, res.data)
        new_client = authed(res.data['token'])
        self.assertEqual(new_client.get('/api/dashboard/').status_code, 200)
        self.assertFalse(new_client.get('/api/auth/whoami/').data['must_change_password'])
        self.assertEqual(sign_in('ravi', NEW_STRONG).status_code, 200)
        self.assertEqual(sign_in('ravi', STRONG).status_code, 400)  # the temporary one is dead

    def test_the_old_session_is_replaced(self):
        forced(self.client)
        self.assertEqual(authed(self.key).get('/api/auth/whoami/').status_code, 401)

    def test_the_new_password_must_be_different(self):
        res = forced(self.client, new_password=STRONG)
        self.assertEqual(res.status_code, 400)
        self.assertIn('different', res.data['error'])
        self.assertTrue(UserProfile.objects.get(user=self.user).must_change_password)

    def test_the_current_password_must_be_right(self):
        self.assertEqual(forced(self.client, old_password='wrong').status_code, 400)

    def test_a_weak_password_is_refused(self):
        self.assertEqual(forced(self.client, new_password='12345678').status_code, 400)
        self.assertTrue(UserProfile.objects.get(user=self.user).must_change_password)

    def test_it_is_recorded_as_a_required_change(self):
        forced(self.client)
        entry = AuditLogEntry.objects.get(action='password_changed')
        self.assertEqual(entry.details, {'was_required': True})
        self.assertEqual(audit_text.describe(entry), 'chose a new password')

    def test_an_ordinary_user_cannot_rename_themselves_here(self):
        res = forced(self.client, username='someone-else', full_name='Someone Else')
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'ravi')
        self.assertEqual(self.user.profile.full_name, 'Ravi')

    def test_a_normal_voluntary_change_still_works(self):
        free = make_user('lee', UserProfile.ROLE_AUDITOR)
        res = authed(sign_in('lee', STRONG).data['token']).post(
            '/api/auth/change-password/', {'old_password': STRONG, 'new_password': NEW_STRONG}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(AuditLogEntry.objects.filter(actor=free, action='password_changed').get().details, {})


class FirstSetupTests(TestCase):
    """The starting admin also chooses their own name and username."""

    def setUp(self):
        bootstrap.create_first_admin()
        self.client = authed(sign_in('admin', 'admin123').data['token'])

    def setup(self, **extra):
        body = {'old_password': 'admin123', 'new_password': NEW_STRONG, 'full_name': 'Asha Verma', 'username': 'asha'}
        body.update(extra)
        return self.client.post('/api/auth/change-password/', body, format='json')

    def test_whoami_says_this_is_the_first_setup(self):
        data = self.client.get('/api/auth/whoami/').data
        self.assertTrue(data['must_change_password'] and data['initial_setup'])

    def test_a_name_and_a_username_are_both_required(self):
        self.assertEqual(self.setup(full_name='  ').status_code, 400)
        self.assertEqual(self.setup(username='').status_code, 400)
        self.assertTrue(User.objects.get().profile.initial_setup)  # nothing half-applied

    def test_the_username_must_be_valid_and_free(self):
        self.assertEqual(self.setup(username='asha verma').status_code, 400)  # spaces are not allowed
        make_user('Ravi', UserProfile.ROLE_REVIEWER)
        res = self.setup(username='ravi')  # differs only by capitals
        self.assertEqual(res.status_code, 400)
        self.assertIn('taken', res.data['error'])

    def test_keeping_the_username_admin_is_allowed(self):
        self.assertEqual(self.setup(username='admin').status_code, 200)

    def test_success_renames_the_account_and_clears_both_flags(self):
        res = self.setup()
        self.assertEqual(res.status_code, 200, res.data)
        user = User.objects.get()
        self.assertEqual((user.username, user.profile.full_name), ('asha', 'Asha Verma'))
        self.assertFalse(user.profile.must_change_password or user.profile.initial_setup)
        self.assertEqual(authed(res.data['token']).get('/api/dashboard/').status_code, 200)

    def test_signing_in_afterwards_uses_the_new_name_and_password(self):
        self.setup()
        self.assertEqual(sign_in('asha', NEW_STRONG).status_code, 200)
        self.assertEqual(sign_in('admin', NEW_STRONG).status_code, 400)
        self.assertEqual(sign_in('admin', 'admin123').status_code, 400)

    def test_the_password_is_checked_against_the_new_username(self):
        res = self.setup(username='asharma', new_password='asharma99')
        self.assertEqual(res.status_code, 400)

    def test_it_is_written_to_the_audit_log(self):
        self.setup()
        entry = AuditLogEntry.objects.get(action='initial_setup_completed')
        self.assertEqual(entry.details, {'full_name': 'Asha Verma', 'username_from': 'admin', 'username_to': 'asha'})
        self.assertEqual(
            audit_text.describe(entry), 'completed first-time setup as Asha Verma (username admin changed to asha)',
        )
        self.assertEqual(audit_text.category_of(entry.action), 'users')


class AdminManagesAccountsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user('ada', UserProfile.ROLE_ADMIN)

    def api(self):
        client = APIClient()
        client.force_authenticate(self.admin)
        return client

    def create(self, **overrides):
        body = {'username': 'priya', 'full_name': 'Priya Sharma', 'role': 'reviewer', 'password': STRONG}
        body.update(overrides)
        return self.api().post('/api/users/', body, format='json')

    # --- temporary passwords ---

    def test_a_new_account_starts_with_a_temporary_password(self):
        res = self.create()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(res.data['must_change_password'])
        self.assertTrue(User.objects.get(username='priya').profile.must_change_password)

    def test_the_new_person_is_made_to_choose_a_password_at_first_sign_in(self):
        self.create()
        client = authed(sign_in('priya', STRONG).data['token'])
        self.assertEqual(client.get('/api/dashboard/').status_code, 403)
        self.assertEqual(forced(client).status_code, 200)

    def test_an_admin_resetting_someone_elses_password_makes_it_temporary(self):
        user = make_user('ravi', UserProfile.ROLE_REVIEWER)
        key = sign_in('ravi', STRONG).data['token']
        res = self.api().patch(f'/api/users/{user.pk}/', {'password': NEW_STRONG}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        user.refresh_from_db()
        self.assertTrue(user.profile.must_change_password)
        self.assertFalse(Token.objects.filter(key=key).exists())
        self.assertTrue(AuditLogEntry.objects.filter(action='user_password_reset').exists())

    def test_an_admin_changing_their_own_password_here_is_not_temporary(self):
        res = self.api().patch(f'/api/users/{self.admin.pk}/', {'password': NEW_STRONG}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.profile.must_change_password)

    def test_editing_a_person_without_a_password_does_not_make_it_temporary(self):
        user = make_user('ravi', UserProfile.ROLE_REVIEWER)
        self.api().patch(f'/api/users/{user.pk}/', {'full_name': 'Ravi Kumar'}, format='json')
        user.refresh_from_db()
        self.assertFalse(user.profile.must_change_password)

    def test_the_users_list_shows_who_still_has_a_temporary_password(self):
        make_user('ravi', UserProfile.ROLE_REVIEWER)
        self.create()
        rows = {row['username']: row for row in self.api().get('/api/users/').data}
        self.assertTrue(rows['priya']['must_change_password'])
        self.assertFalse(rows['ravi']['must_change_password'])

    # --- renaming ---

    def test_an_admin_can_rename_an_account_and_it_is_recorded(self):
        user = make_user('pirya', UserProfile.ROLE_REVIEWER)
        key = sign_in('pirya', STRONG).data['token']
        res = self.api().patch(f'/api/users/{user.pk}/', {'username': 'priya'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        entry = AuditLogEntry.objects.get(action='user_renamed')
        self.assertEqual(entry.details, {'from': 'pirya', 'to': 'priya'})
        self.assertEqual(audit_text.describe(entry), 'renamed the account pirya to priya')
        self.assertFalse(Token.objects.filter(key=key).exists())  # signed out: sign in again with the new name
        self.assertEqual(sign_in('priya', STRONG).status_code, 200)
        self.assertEqual(sign_in('pirya', STRONG).status_code, 400)

    def test_a_rename_that_clashes_is_refused_even_by_capitals(self):
        make_user('Priya', UserProfile.ROLE_REVIEWER)
        user = make_user('ravi', UserProfile.ROLE_REVIEWER)
        res = self.api().patch(f'/api/users/{user.pk}/', {'username': 'priya'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(User.objects.get(pk=user.pk).username, 'ravi')

    def test_a_rename_with_invalid_characters_is_refused(self):
        user = make_user('ravi', UserProfile.ROLE_REVIEWER)
        self.assertEqual(self.api().patch(f'/api/users/{user.pk}/', {'username': 'ravi kumar'}, format='json').status_code, 400)

    def test_keeping_the_same_username_is_not_a_rename(self):
        user = make_user('ravi', UserProfile.ROLE_REVIEWER)
        key = sign_in('ravi', STRONG).data['token']
        self.api().patch(f'/api/users/{user.pk}/', {'username': 'ravi', 'full_name': 'Ravi K'}, format='json')
        self.assertFalse(AuditLogEntry.objects.filter(action='user_renamed').exists())
        self.assertTrue(Token.objects.filter(key=key).exists())

    def test_an_admin_renaming_themselves_is_signed_out(self):
        key = sign_in('ada', STRONG).data['token']
        client = authed(key)
        res = client.patch(f'/api/users/{self.admin.pk}/', {'username': 'ada-lovelace'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(client.get('/api/auth/whoami/').status_code, 401)
        self.assertEqual(sign_in('ada-lovelace', STRONG).status_code, 200)


class AuditSentenceTests(TestCase):
    def test_recovery_reset_is_worded_and_flagged_as_important(self):
        user = make_user('asha', UserProfile.ROLE_ADMIN)
        bootstrap.reset_admin_password('asha')
        entry = AuditLogEntry.objects.get(action='admin_password_reset_by_command')
        self.assertEqual(audit_text.describe(entry), 'reset the password of asha to the starting password (run from the server)')
        self.assertEqual(audit_text.severity_of(entry.action), 'alert')
        self.assertEqual(audit_text.category_of(entry.action), 'users')
        self.assertIsNotNone(user)

    def test_starting_admin_creation_is_worded(self):
        bootstrap.create_first_admin()
        entry = AuditLogEntry.objects.get(action='initial_admin_created')
        self.assertEqual(audit_text.describe(entry), 'created the starting admin account (admin)')
