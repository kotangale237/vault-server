from django.conf import settings
from django.db import migrations


def give_existing_users_a_role(apps, schema_editor):
    """Before roles existed, every account had full access. Keep exactly that:
    each existing user becomes an Admin, so nobody loses access and the system
    can't be left with no one able to manage users. Admins can then lower
    people to Reviewer/Auditor from the Users page."""
    app_label, model_name = settings.AUTH_USER_MODEL.split('.')
    User = apps.get_model(app_label, model_name)
    UserProfile = apps.get_model('vault_review', 'UserProfile')
    for user in User.objects.filter(profile__isnull=True):
        full_name = f'{user.first_name} {user.last_name}'.strip() or user.username
        UserProfile.objects.create(user=user, full_name=full_name, role='admin')


class Migration(migrations.Migration):
    dependencies = [
        ('vault_review', '0011_user_profile'),
    ]

    operations = [
        migrations.RunPython(give_existing_users_a_role, migrations.RunPython.noop),
    ]
