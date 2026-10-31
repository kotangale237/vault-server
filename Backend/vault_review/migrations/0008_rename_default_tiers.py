from django.db import migrations

RENAMES = [
    ('Tier 1', 'Critical'),
    ('Tier 2', 'Sensitive'),
    ('Tier 3', 'Routine'),
]


def rename_tiers(apps, schema_editor):
    Tier = apps.get_model('vault_review', 'Tier')
    DiffRecord = apps.get_model('vault_review', 'DiffRecord')
    for old_name, new_name in RENAMES:
        Tier.objects.filter(name=old_name).update(name=new_name)
        # Only pending records -- tier_at_diff_time on already-resolved
        # records is an intentional historical snapshot of what tier a
        # decision was made under, and shouldn't be rewritten by a later
        # rename.
        DiffRecord.objects.filter(tier_at_diff_time=old_name, status='pending').update(
            tier_at_diff_time=new_name,
        )


def rename_back(apps, schema_editor):
    Tier = apps.get_model('vault_review', 'Tier')
    DiffRecord = apps.get_model('vault_review', 'DiffRecord')
    for old_name, new_name in RENAMES:
        Tier.objects.filter(name=new_name).update(name=old_name)
        DiffRecord.objects.filter(tier_at_diff_time=new_name, status='pending').update(
            tier_at_diff_time=old_name,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('vault_review', '0007_diffrecorddecision'),
    ]

    operations = [
        migrations.RunPython(rename_tiers, rename_back),
    ]
