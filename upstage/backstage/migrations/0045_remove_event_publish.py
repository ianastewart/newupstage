from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("backstage", "0044_production_flags_from_events"),
    ]

    operations = [
        migrations.RemoveField(model_name="event", name="publish"),
    ]
