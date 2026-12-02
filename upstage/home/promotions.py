"""The promotion block: the promotion image of the next promoted production."""
from django.db.models import Exists, F, Min, OuterRef, Q
from django.utils import timezone

from backstage.models import Event, EventDateTime, Image, Production

# The events whose dates say whether a production is still to come.
SHOW_KINDS = [Event.EventType.PERFORMANCE, Event.EventType.BROADCAST]


def promoted_productions():
    """
    The published, promoted productions that are still to come, soonest first: those with a performance (or broadcast)
    date still to come, and those with no performance at all (last, newest first). One whose performances are all past
    is left out.
    """
    return (
        Production.objects.filter(published=True, promoted=True)
        .annotate(
            next_date=Min(
                "events__datetimes__datetime",
                filter=Q(events__event_type__in=SHOW_KINDS, events__datetimes__datetime__gte=timezone.now()),
            ),
            has_shows=Exists(Event.objects.filter(productions=OuterRef("pk"), event_type__in=SHOW_KINDS)),
        )
        .filter(Q(next_date__isnull=False) | Q(has_shows=False))
        .order_by(F("next_date").asc(nulls_last=True), "-pk")
    )


def promotion_image(production):
    """
    A production's image of type promotion: its default image if that is a promotion image, else the first one added.
    None if it has none.
    """
    link = (
        production.images.filter(image__image_type=Image.ImageType.PROMOTION)
        .select_related("image")
        .order_by("-is_default", "id")
        .first()
    )
    return link.image if link else None


def next_promotion():
    """
    What the promotion block shows: (the promotion image, the address to buy tickets) of the first promoted production
    (see promoted_productions), or (None, "") if there is none or it has no promotion image.
    """
    production = promoted_productions().first()
    if production and (image := promotion_image(production)):
        return image, production_ticket_url(production)
    return None, ""


def production_ticket_url(production):
    """
    Where to buy tickets for a production: the ticket site address of its soonest event that
    still has a date to come and a ticket site with an address. Empty if there is none.
    """
    date = (
        EventDateTime.objects.filter(
            event__productions=production,
            event__ticket_site__url__gt="",
            datetime__gte=timezone.now(),
        )
        .select_related("event__ticket_site")
        .order_by("datetime", "pk")
        .first()
    )
    return date.event.ticket_site.url if date else ""


def production_venue(production):
    """
    The venue to show for a production: that of its soonest event still to come, or failing that
    of its latest one before now, among those whose venue has a logo. None if there is none.
    """
    now = timezone.now()
    dates = list(
        EventDateTime.objects.filter(
            event__productions=production,
            event__venue__logo__isnull=False,
        ).select_related("event__venue__logo")
    )
    upcoming = sorted((d for d in dates if d.datetime >= now), key=lambda d: d.datetime)
    past = sorted((d for d in dates if d.datetime < now), key=lambda d: d.datetime, reverse=True)
    chosen = (upcoming or past or [None])[0]
    return chosen.event.venue if chosen else None
