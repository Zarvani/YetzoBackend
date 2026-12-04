from django.db import migrations, models


def add_pg_slot_exclusion(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    schema_editor.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
    schema_editor.execute(
        """
        ALTER TABLE professional_time_slots
        ADD CONSTRAINT pro_slot_no_overlap
        EXCLUDE USING gist (
            professional_id WITH =,
            tsrange((date + start_time), (date + end_time), '[)') WITH &&
        );
        """
    )


def remove_pg_slot_exclusion(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    schema_editor.execute(
        "ALTER TABLE professional_time_slots DROP CONSTRAINT IF EXISTS pro_slot_no_overlap;"
    )


class Migration(migrations.Migration):

    dependencies = [
        ('scheduling', '0002_professionaltimeslot'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='professionaltimeslot',
            constraint=models.CheckConstraint(
                condition=models.Q(('end_time__gt', models.F('start_time'))),
                name='slot_end_after_start',
            ),
        ),
        migrations.RunPython(add_pg_slot_exclusion, reverse_code=remove_pg_slot_exclusion),
    ]
