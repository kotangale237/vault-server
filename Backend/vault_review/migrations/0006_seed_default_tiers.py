from django.db import migrations


def seed_tiers(apps, schema_editor):
    Tier = apps.get_model('vault_review', 'Tier')
    for order, name in enumerate(['Tier 1', 'Tier 2', 'Tier 3']):
        Tier.objects.get_or_create(name=name, defaults={'order': order})


def unseed_tiers(apps, schema_editor):
    Tier = apps.get_model('vault_review', 'Tier')
    Tier.objects.filter(name__in=['Tier 1', 'Tier 2', 'Tier 3']).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('vault_review', '0005_tier_alter_diffrecord_tier_at_diff_time_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_tiers, unseed_tiers),
    ]
