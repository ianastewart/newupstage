"""Productions with an audition still to come: the auditions pages and the auditions block both use these."""
from django.db.models import Case, IntegerField, Min, Prefetch, Q, Value, When
from django.utils import timezone

from backstage.models import Event, EventDateTime, Production

from .models import Block


def upcoming_auditions(production_id=None):
    """
    The productions that have an audition event with a date still to come: stage shows first, then the rest (radio plays
    and so on), each group soonest first. Each has
    `audition_dates`: its upcoming audition dates, soonest first, as EventDateTimes (each with its event and venue), and
    `audition_days`: the days those fall on, each once (two audition times on one day are one day).
    With `production_id`, only that production (or nothing if it has no audition to come).
    """
    now = timezone.now()
    upcoming = Q(events__event_type=Event.EventType.AUDITION, events__datetimes__datetime__gte=now)
    productions = (
        Production.objects.filter(upcoming)
        .annotate(
            next_audition=Min("events__datetimes__datetime", filter=upcoming),
            stage_first=Case(
                When(type=Production.ProductionType.STAGE, then=Value(0)), default=Value(1), output_field=IntegerField()
            ),
        )
        .prefetch_related(
            "images__image",
            "team__person",
            "team__role",
            Prefetch(
                "events",
                queryset=Event.objects.filter(event_type=Event.EventType.AUDITION).select_related("venue").prefetch_related(
                    Prefetch("datetimes", queryset=EventDateTime.objects.filter(datetime__gte=now), to_attr="future_dates")
                ),
                to_attr="audition_events",
            ),
        )
        .order_by("stage_first", "next_audition", "title")
    )
    if production_id is not None:
        productions = productions.filter(pk=production_id)
    result = list(productions)
    for production in result:
        production.audition_dates = sorted(
            (date for event in production.audition_events for date in event.future_dates), key=lambda date: date.datetime
        )
        production.audition_days = list(dict.fromkeys(timezone.localtime(date.datetime).date() for date in production.audition_dates))
    return result


def audition_block(production):
    """The text for a production's audition view: a block named or titled "Audition: <production>", else "Audition"."""
    for label in (f"Audition: {production.title}", "Audition"):
        block = (
            Block.objects.filter(Q(name__iexact=label) | Q(title__iexact=label))
            .select_related("image", "production").order_by("id").first()
        )
        if block:
            return block
    return None


def audition_view(production):
    """Everything a production's audition view shows. Its writers and directors have `public_url`, their public page if they have one."""
    from .views import with_public_urls  # imported here: views imports this module

    writers = [m.person for m in production.team.all() if m.role.name == "Writer"]
    directors = [m.person for m in production.team.all() if m.role.name == "Director"]
    with_public_urls(writers + directors)
    return {
        "production": production,
        "block": audition_block(production),
        "dates": production.audition_dates,
        # What the audition event(s) say about themselves, each once, shown before the Audition block's text.
        "descriptions": list(dict.fromkeys(
            d.event.description.strip() for d in production.audition_dates if d.event.description.strip()
        )),
        "characters": production.cast.order_by("id"),
        "writers": writers,
        "directors": directors,
    }
