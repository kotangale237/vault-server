from django.db import migrations


DEFAULT_TIERS = [
    ('Critical', 0),
    ('Sensitive', 1),
    ('Routine', 2),
]


def ensure_default_tiers(apps, schema_editor):
    Tier = apps.get_model('vault_review', 'Tier')
    TrackedTable = apps.get_model('vault_review', 'TrackedTable')
    legacy_map = {'Tier 1': 'Critical', 'Tier 2': 'Sensitive', 'Tier 3': 'Routine'}

    for name, order in DEFAULT_TIERS:
        tier, created = Tier.objects.get_or_create(name=name, defaults={'order': order})
        if not created and tier.order != order:
            tier.order = order
            tier.save(update_fields=['order'])

    for legacy_name, canonical_name in legacy_map.items():
        legacy = Tier.objects.filter(name=legacy_name).first()
        canonical = Tier.objects.filter(name=canonical_name).first()

        if legacy and canonical and legacy.pk != canonical.pk:
            TrackedTable.objects.filter(tier=legacy).update(tier=canonical)
            legacy.delete()
            continue

        if legacy and not canonical:
            legacy.name = canonical_name
            legacy.save(update_fields=['name'])


class Migration(migrations.Migration):
    dependencies = [
        ('vault_review', '0008_rename_default_tiers'),
    ]

    operations = [
        migrations.RunPython(ensure_default_tiers, migrations.RunPython.noop),
    ]
