from django.contrib.gis.db import models as gis_models
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('professionals', '0004_professionalavailability_full_week'),
    ]

    operations = [
        migrations.AddField(
            model_name='professionalprofile',
            name='current_location',
            field=gis_models.PointField(blank=True, null=True, srid=4326),
        ),
    ]
