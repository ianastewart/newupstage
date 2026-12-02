from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("backstage", "0042_production_is_musical"),
    ]

    operations = [
        migrations.AddField(
            model_name="production",
            name="published",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="production",
            name="promoted",
            field=models.BooleanField(default=False),
        ),
    ]
