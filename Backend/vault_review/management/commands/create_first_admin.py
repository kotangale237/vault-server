"""Create the starting administrator on a fresh install, or recover access.

Run once after `manage.py migrate`:

    python manage.py create_first_admin

If any user already exists it changes nothing, so it is safe to run again (for example every
time a new version is deployed). To get an admin back in after a forgotten password:

    python manage.py create_first_admin --reset            (the account named "admin")
    python manage.py create_first_admin --reset --username asha

That puts the account back to the starting password and makes the person choose a new one.
"""
from django.core.management.base import BaseCommand, CommandError

from vault_review import bootstrap


class Command(BaseCommand):
    help = 'Create the starting admin account on a fresh install (does nothing if users exist), or reset an admin with --reset.'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='Reset an existing admin account to the starting password.')
        parser.add_argument('--username', default=bootstrap.DEFAULT_ADMIN_USERNAME, help='Which admin to reset (default: admin).')

    def handle(self, *args, **options):
        if options['reset']:
            try:
                user, reactivated = bootstrap.reset_admin_password(options['username'])
            except ValueError as exc:
                admins = ', '.join(bootstrap.admin_usernames()) or 'none yet'
                raise CommandError(f'{exc} Admin accounts: {admins}. Use --username to pick one.') from None
            self.stdout.write(self.style.WARNING(
                f'The password for "{user.username}" is now {bootstrap.DEFAULT_ADMIN_PASSWORD}'
                f'{" and the account was switched back on" if reactivated else ""}. '
                'They must choose a new password at their next sign-in, and every session was ended.'
            ))
            return

        if bootstrap.create_first_admin():
            self.stdout.write(self.style.SUCCESS(
                f'Created the starting admin account.\n'
                f'  Username: {bootstrap.DEFAULT_ADMIN_USERNAME}\n'
                f'  Password: {bootstrap.DEFAULT_ADMIN_PASSWORD}\n'
                'Sign in now: you will be asked to set your own name, username and password straight away.'
            ))
        else:
            self.stdout.write('Users already exist, so nothing was changed.')
