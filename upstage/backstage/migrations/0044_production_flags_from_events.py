from django.db import migrations

SHOWN = ["published", "promoted"]


def events_to_production(apps, schema_editor):
    """A production with a Published (or Promoted) event is Published; one with a Promoted event is also Promoted."""
    Production = apps.get_model("backstage", "Production")
    Production.objects.filter(events__publish__in=SHOWN).distinct().update(published=True)
    Production.objects.filter(events__publish="promoted").distinct().update(promoted=True)


def production_to_events(apps, schema_editor):
    """Backwards (approximate): the events of a published production are Published, of a promoted one Promoted."""
    Event = apps.get_model("backstage", "Event")
    Event.objects.filter(productions__published=True).distinct().update(publish="published")
    Event.objects.filter(productions__promoted=True).distinct().update(publish="promoted")


class Migration(migrations.Migration):

    dependencies = [
        ("backstage", "0043_production_published_promoted"),
    ]

    operations = [
        migrations.RunPython(events_to_production, production_to_events),
    ]
