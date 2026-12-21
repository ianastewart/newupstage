import logging

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.core import signing
from django.core.mail import EmailMessage
from django.db.models import Exists, F, Min, OuterRef, Q, Value
from django.db.models.functions import Coalesce, Lower, NullIf
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from django.views.decorators.clickjacking import xframe_options_sameorigin

from backstage.forms import ContactForm
from backstage.models import Event, EventDateTime, Image, ParentProduction, Person, PotentialCast, Production, Role, team_sort_key
from backstage.renditions import gallery_items
from backstage.views import person_productions

from .auditions import audition_view, upcoming_auditions
from .diary import diary_productions
from .promotions import production_ticket_url, production_venue, promotion_image
from .seo import event_ld, organization_ld, production_ld, script_json, seo
from .forms import BlockColumnFormSet, BlockForm, InterestForm, WebPageForm
from .models import Block, WebPage


@login_not_required
def home(request):
    return webpage(request, "home")


# The blocks whose text can describe the page.
SEO_TEXT_BLOCKS = (Block.BlockType.TEXT, Block.BlockType.TEXT_IMAGE, Block.BlockType.SPLIT, Block.BlockType.HERO_IMAGE)


@login_not_required
def robots_txt(request):
    """What search engines may crawl: the public pages, not the backstage ones; and where the sitemap is."""
    if settings.SITE_MODE == "sandbox":
        return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
    lines = [
        "User-agent: *",
        "Disallow: /backstage/",
        "Disallow: /admin/",
        "Disallow: /accounts/",
        "Disallow: /pages/",  # the page editor
        "",
        f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


def production_seo(request, production):
    """The tags for a production's page, with its structured data."""
    tags = seo(request, title=production.title, description=production.description, image=production_image(production))
    tags["json_ld"] = script_json(production_ld(request, production, tags["image"]))
    return tags


def event_seo(request, event, productions, dates):
    """The tags for an event's page, with one structured Event for each date."""
    first = productions[0] if productions else None
    title = " and ".join(production.title for production in productions) or event.get_event_type_display()
    description = event.description or (first.description if first else "")
    tags = seo(request, title=title, description=description, image=production_image(first) if first else None)
    if dates:
        ticket_url = event.ticket_site.url if event.ticket_site_id and event.event_type == "performance" else ""
        tags["json_ld"] = script_json(event_ld(request, event, title, dates, tags["image"], description, ticket_url))
    return tags


def person_seo(request, person):
    """The tags for a person's public page: their biography is the description, their photo the image."""
    return seo(request, title=str(person).strip(), description=person.biography, image=person.image, og_type="profile")


def production_image(production):
    """The image that stands for a production in link previews: the one chosen for its public page, else its promotion
    image, else its default image."""
    if production.public_image_id:
        return production.public_view_image
    link = production.default_image
    return promotion_image(production) or (link.image if link else None)


@login_not_required
def webpage(request, slug):
    """A page built from its blocks, in order."""
    slug = slug or 'home'
    page = get_object_or_404(WebPage, slug=slug, production__isnull=True)  # a production's blocks are on its own page
    page_blocks = list(page.page_blocks())
    # The page's first hero image block goes in the base template's hero area, above the content.
    hero = next((pb.block for pb in page_blocks if pb.block.block_type == Block.BlockType.HERO_IMAGE), None)
    content_blocks = [pb for pb in page_blocks if pb.block != hero]
    context = {"page": page, "hero": hero, "page_blocks": content_blocks}
    text_block = next((pb.block for pb in page_blocks if pb.block.text and pb.block.block_type in SEO_TEXT_BLOCKS), None)
    image_block = hero or next((pb.block for pb in page_blocks if pb.block.image_id), None)
    context["seo"] = seo(
        request,
        title="" if page.slug == "home" else page.title,
        description=text_block.text if text_block else "",
        image=image_block.image if image_block else None,
        noindex=page.copied_from_id is not None,  # a copy still being worked on
        canonical_path=reverse("home") if page.slug == "home" else None,  # the home page is the site's root
    )
    if page.slug == "home":
        context["seo"]["json_ld"] = script_json(organization_ld(request, context["seo"]["image"]))
    if request.method == "POST":
        # A contact block's form: the block it came from is posted with it.
        block_id = request.POST.get("contact_block", "")
        block = next((pb.block for pb in page_blocks if str(pb.block.pk) == block_id and pb.block.block_type == Block.BlockType.CONTACT), None)
        if block is None:
            raise Http404
        form = ContactForm(request.POST)
        if form.is_valid():
            known = False
            if not form.is_spam:
                known = find_contact(form.cleaned_data) is not None
                if known:  # already a contact: no need to prove their email address again
                    save_contact(form.cleaned_data)
                elif not send_contact_confirmation(form.cleaned_data, request):
                    form.add_error(None, "Sorry, we could not send the confirmation email just now. Please try again later.")
                    context.update(contact_block=block.pk, contact_form=form)
                    return render(request, "home/webpage.html", context)
            return redirect(f"{request.path}?sent={block.pk}{'&known=1' if known else ''}#contact-{block.pk}")
        context.update(contact_block=block.pk, contact_form=form)
    elif request.GET.get("sent", "").isdigit():
        context["contact_sent"] = int(request.GET["sent"])
        context["contact_known"] = "known" in request.GET
    return render(request, "home/webpage.html", context)


CONTACT_SALT = "contact-form"  # signs the details waiting for the person to confirm their email address
CONTACT_FIELDS = ("first_name", "last_name", "email", "mobile", "email_consent", "acting_interest", "backstage_interest", "writing_interest")
CONTACT_LINK_DAYS = 3


def send_contact_confirmation(details, request):
    """Email the person a link that adds them to the database when they click it. False if the email could not be sent."""
    token = signing.dumps({name: details.get(name) for name in CONTACT_FIELDS}, salt=CONTACT_SALT)
    link = request.build_absolute_uri(reverse("contact-confirm", args=[token]))
    body = "\n".join([
        f"Hello {details['first_name']},", "",
        "Thank you for getting in touch with Upstage Surrey. Please confirm your email address by opening this link:", "",
        link, "",
        f"The link works for {CONTACT_LINK_DAYS} days. If you did not ask for this, you can ignore this email and nothing will be saved.",
    ])
    try:
        EmailMessage(subject="Please confirm your email address", body=body, to=[details["email"]]).send()
    except Exception:
        logging.getLogger(__name__).exception("Could not send the contact form confirmation")
        return False
    return True


def notify_contact(person, new):
    """Tell the company someone confirmed a contact form. A mail problem is logged, never shown to the visitor."""
    interests = [label for flag, label in (
        (person.email_consent, "the newsletter"), (person.acting_interest, "acting"), (person.backstage_interest, "backstage roles"),
        (person.writing_interest, "writing"),
    ) if flag]
    body = "\n".join([
        "Someone completed the contact form on the website and confirmed their email address.", "",
        f"Name: {person.first_name} {person.last_name}", f"Email: {person.email}", f"Mobile: {person.mobile or '-'}",
        f"Interested in: {', '.join(interests)}", "Added as a new contact." if new else "Already a contact: their details were updated.",
    ])
    try:
        EmailMessage(
            subject=f"Website contact form: {person.first_name} {person.last_name}", body=body,
            to=[settings.CONTACT_NOTIFY_EMAIL], reply_to=[person.email],
        ).send()
    except Exception:
        logging.getLogger(__name__).exception("Could not send the contact form notification")


def find_contact(details):
    """The person already on file with this email and both names, if any."""
    return Person.objects.filter(
        email__iexact=details["email"], first_name__iexact=details["first_name"], last_name__iexact=details["last_name"],
    ).order_by("pk").first()


def save_contact(details):
    """Add the person, or add what they ticked to the person already on file, and tell the company if anything changed."""
    person = find_contact(details)
    new = person is None
    if new:
        person = Person(first_name=details["first_name"], last_name=details["last_name"], email=details["email"])
    changed = new
    for flag in ("email_consent", "acting_interest", "backstage_interest", "writing_interest"):
        if details[flag] and not getattr(person, flag):
            setattr(person, flag, True)
            changed = True
    if details["mobile"] and details["mobile"] != person.mobile:
        person.mobile = details["mobile"]
        changed = True
    if changed:  # sending the same details again changes nothing, so it sends nothing
        person.save()
        notify_contact(person, new)
    return person


@login_not_required
def contact_confirm(request, token):
    """The link in the confirmation email: add the person (or update them if already known) and tell the company."""
    try:
        details = signing.loads(token, salt=CONTACT_SALT, max_age=CONTACT_LINK_DAYS * 24 * 60 * 60)
    except signing.BadSignature:
        return render(request, "home/contact_confirmed.html", {"expired": True}, status=400)
    save_contact(details)
    return render(request, "home/contact_confirmed.html", {"expired": False})


def public_actors():
    """The actors shown on the public site: people with the Actor role who have a photo and agreed to be published."""
    return Person.objects.filter(roles__name="Actor", image__isnull=False, publish_consent=True).select_related("image").distinct()


def public_team_members():
    """
    The non-actors shown on the public site: people credited on a production team who have a photo or a biography
    and agreed to be published.
    """
    return (
        Person.objects.filter(productionteam__isnull=False, publish_consent=True)
        .exclude(pk__in=public_actors().values("pk"))
        .filter(Q(image__isnull=False) | ~Q(biography=""))
        .select_related("image")
        .distinct()
    )


def return_production(request):
    """The production a person's page was opened from (?production=<pk>), for its back link; None otherwise."""
    pk = request.GET.get("production", "")
    return Production.objects.filter(pk=pk).first() if pk.isdigit() else None


def with_public_urls(people, production=None):
    """Give each person (in `people`, any with the same person more than once) `public_url`: their public page, or ""."""
    actors = set(public_actors().values_list("pk", flat=True))
    team = set(public_team_members().values_list("pk", flat=True))
    for person in people:
        if person is None:
            continue
        if person.pk in actors:
            person.public_url = reverse("public-actor", args=[person.pk])
        elif person.pk in team:
            person.public_url = reverse("public-team-member", args=[person.pk])
        else:
            person.public_url = ""
        if person.public_url and production:
            person.public_url += f"?production={production.pk}"  # so the person's page can go back to it


@login_not_required
def team_member_detail(request, pk):
    """One production team member's public page (someone who is not a public actor): name, photo, biography and credits."""
    person = get_object_or_404(public_team_members(), pk=pk)
    cast_in, credits = person_productions(person)
    return render(
        request, "home/actor_detail.html",
        {"person": person, "cast_in": cast_in, "credits": credits, "back_production": return_production(request),
         "seo": person_seo(request, person)},
    )


def public_people_ordering():
    # People known by one name ("Divya") sort by that name.
    return Coalesce(NullIf(Lower("last_name"), Value("")), Lower("first_name")), Lower("first_name")


def public_people_page(request, people, title, description, empty):
    """A grid of people's photos and names (initials for those with no photo), each linked to their public page."""
    people = list(people)
    with_public_urls(people)
    return render(request, "home/people_list.html", {
        "people": people, "title": title, "empty": empty,
        "seo": seo(request, title=title, description=description),
    })


@login_not_required
def writer_list(request):
    """The public writers page: everyone with the Writer role who has agreed to be published and has a photo or a biography."""
    writers = (
        Person.objects.filter(roles__name="Writer", publish_consent=True).filter(Q(image__isnull=False) | ~Q(biography=""))
        .select_related("image").distinct().order_by(*public_people_ordering())
    )
    return public_people_page(request, writers, "Writers", "The writers of Upstage Surrey.", "No writers to show yet.")


@login_not_required
def crew_list(request):
    """The public crew page: everyone with a role other than Actor or Writer who has agreed to be published and has a photo or a biography."""
    crew = (
        Person.objects.filter(publish_consent=True, roles__in=Role.objects.exclude(name__in=["Actor", "Writer"]))
        .filter(Q(image__isnull=False) | ~Q(biography=""))
        .select_related("image").distinct().order_by(*public_people_ordering())
    )
    return public_people_page(request, crew, "Crew", "The crew of Upstage Surrey.", "No crew to show yet.")


def production_type_list(request, production_type, title, empty, dated=False, newest_added_first=False, archive_title=""):
    """
    The public page for one type of production: each one's image and title, linked to its page (a parent production, the
    evening that groups several plays, is left out: its plays are listed). With `dated`, newest
    first by the date of the first published performance or broadcast (shown under the image as month and year);
    productions with no date come last (alphabetical, or with `newest_added_first` the most recently added first).
    Otherwise alphabetical.

    With `archive_title`, the productions with a published performance or broadcast still to come are first shown in
    full (their public view) under Coming soon, soonest first, and the rest follow under that heading.
    """
    productions = (
        Production.objects.filter(type=production_type, published=True)
        .filter(~Exists(ParentProduction.objects.filter(pk=OuterRef("pk"))))  # the plays of an evening, not the evening
        .prefetch_related("images__image")
    )
    if dated:
        shown = [Event.EventType.PERFORMANCE, Event.EventType.BROADCAST]
        productions = productions.annotate(
            show_date=Min(
                "events__datetimes__datetime",
                filter=Q(events__event_type__in=shown),
            )
        ).order_by(
            F("show_date").desc(nulls_last=True), F("parent_id").asc(nulls_first=True), "-id" if newest_added_first else "title"
        )
    else:
        productions = productions.order_by("title")
    productions = list(productions)
    names = ", ".join(production.title for production in productions[:6])
    description = f"{title} from Upstage Surrey" + (f": {names}{' and more' if len(productions) > 6 else ''}." if names else ".")
    coming_soon = upcoming_productions([production.pk for production in productions]) if archive_title else []
    shown_above = {production.pk for production in coming_soon}
    return render(request, "home/production_grid.html", {
        "productions": [production for production in productions if production.pk not in shown_above],
        "coming_soon": [production_view(p, public_view_options(request, p)) for p in coming_soon],
        "title": title, "empty": empty, "archive_title": archive_title,
        "seo": seo(request, title=title, description=description),
    })


def upcoming_productions(pks):
    """Those of the productions `pks` with a published performance or broadcast date still to come, soonest first."""
    return list(
        public_view_queryset()
        .filter(pk__in=pks, published=True)
        .annotate(
            next_date=Min(
                "events__datetimes__datetime",
                filter=Q(
                    events__event_type__in=[Event.EventType.PERFORMANCE, Event.EventType.BROADCAST],
                    events__datetimes__datetime__gte=timezone.now(),
                ),
            )
        )
        .filter(next_date__isnull=False)
        .order_by("next_date", "title")
    )


@login_not_required
def moved(request):
    """Says the site has moved, then shows the home page after 10 seconds (for people with old bookmarks)."""
    return render(request, "home/moved.html")


@login_not_required
def stage_shows(request):
    return production_type_list(
        request, Production.ProductionType.STAGE, "Stage shows", "No stage shows to show yet.", dated=True,
        archive_title="Stage show archive",
    )


@login_not_required
def films(request):
    return production_type_list(
        request, Production.ProductionType.FILM, "Films", "No films to show yet.", dated=True, newest_added_first=True
    )


@login_not_required
def actor_list(request):
    """The public actors page: a grid of photos and names, alphabetical by surname."""
    # People known by one name ("Divya") sort by that name.
    actors = public_actors().order_by(
        Coalesce(NullIf(Lower("last_name"), Value("")), Lower("first_name")), Lower("first_name")
    )
    return render(request, "home/actor_list.html", {
        "actors": actors,
        "seo": seo(request, title="Actors", description="The actors of Upstage Surrey."),
    })


@login_not_required
def actor_detail(request, pk):
    """One actor's public page: name, photo and biography only."""
    person = get_object_or_404(public_actors(), pk=pk)
    cast_in, credits = person_productions(person)
    return render(
        request, "home/actor_detail.html",
        {"person": person, "cast_in": cast_in, "credits": credits, "back_to_actors": True,
         "back_production": return_production(request), "seo": person_seo(request, person)},
    )


def cast_by_actor_name(cast):
    """A cast list sorted by the actors' first names, then surnames; parts with no actor go last, in the order they were added."""
    return sorted(
        cast,
        key=lambda part: (
            part.actor is None,
            (part.actor.first_name.lower(), part.actor.last_name.lower()) if part.actor else ("", ""),
            part.id,
        ),
    )


def radio_plays():
    """Every published production that is a radio play, latest broadcast first (those with no date last)."""
    return (
        Production.objects.filter(type=Production.ProductionType.RADIO, published=True)
        .with_broadcast_date()
        .prefetch_related("images__image")
        .order_by(F("broadcast_at").desc(nulls_last=True), "title")
    )


@login_not_required
def radio_archive(request):
    """The public radio archive: each radio play's image, title and broadcast month, latest first, under those coming soon."""
    plays = radio_plays()
    query = request.GET.get("q", "").strip()
    if query:
        # Every word must match the title, strap line or the name of someone in the cast or team.
        for word in query.split():
            plays = plays.filter(
                Q(title__icontains=word) | Q(strap_line__icontains=word)
                | Q(cast__actor__first_name__icontains=word) | Q(cast__actor__last_name__icontains=word)
                | Q(team__person__first_name__icontains=word) | Q(team__person__last_name__icontains=word)
            )
        plays = plays.distinct()
    plays = list(plays)
    # Plays with a broadcast still to come are shown in full above the archive, and are not in it.
    # (the plays themselves are shown, as they have the broadcast date and image the tiles need; soonest broadcast first)
    by_pk = {play.pk: play for play in plays}
    coming_soon = [by_pk[production.pk] for production in diary_productions(["upcoming_radio"]) if production.pk in by_pk]
    shown_above = {production.pk for production in coming_soon}
    return render(request, "home/radio_archive.html", {
        "plays": [play for play in plays if play.pk not in shown_above],
        "coming_soon": coming_soon,
        "query": query,
        "seo": seo(request, title="Radio archive", description="Listen to the radio plays from Upstage Surrey."),
    })


# The parts of a production's public page that the backstage Public view tab can switch off.
PUBLIC_VIEW_PARTS = ("title", "strap_line", "description", "venue_logo", "cast", "team", "gallery")


def public_view_options(request, production):
    """
    Which parts of a production's public page to show: those not switched off on its backstage Public view tab. A
    request with `custom` (the tab's preview) shows only the parts named by its `show` values instead.
    """
    if "custom" not in request.GET:
        return {part: part not in production.public_hidden_parts for part in PUBLIC_VIEW_PARTS}
    chosen = set(request.GET.getlist("show"))
    return {part: part in chosen for part in PUBLIC_VIEW_PARTS}


def production_gallery(production, shown_image):
    """The production's gallery images, in the order they were added, each with its resized copy. The image already
    shown at the top of the page is left out."""
    links = sorted(production.images.all(), key=lambda link: link.pk)
    images = [
        link.image for link in links
        if link.image.image_type == Image.ImageType.GALLERY and (not shown_image or link.image_id != shown_image.pk)
    ]
    return gallery_items(images)


def public_view_queryset():
    """Productions with what their public view needs fetched along with them."""
    return Production.objects.prefetch_related("images__image", "cast__actor", "team__person", "team__role")


def production_view(production, show):
    """
    What a production's public view (home/_production_view.html) shows: its title, strap line and description, the image
    chosen on the backstage Public view tab (else the default image) with the Buy Tickets (or Listen) button under it,
    then the cast and the team. `show` says which parts are wanted (see public_view_options).
    """
    production.find_listen_url(cached=True)
    ticket_url = production_ticket_url(production)
    # A radio play's cast is kept back until it has a broadcast date.
    awaiting_date = production.type == Production.ProductionType.RADIO and production.broadcast_datetime is None
    if awaiting_date:
        show["cast"] = False
    team = sorted(production.team.all(), key=team_sort_key)
    cast = cast_by_actor_name(production.cast.all())
    # A cast with a part still to be filled is not shown at all.
    if any(part.actor is None for part in cast):
        show["cast"] = False
    # The people with a public page (see public_actors and public_team_members) are linked to it.
    with_public_urls([member.person for member in team] + [part.actor for part in cast], production)
    # The blocks added to the production's public page (a contact form is not offered here: nothing receives it).
    page = WebPage.objects.filter(production=production).first()
    page_blocks = [
        pb for pb in (page.page_blocks() if page else [])
        if pb.block.block_type != Block.BlockType.CONTACT
    ]
    shown_image = production.public_view_image
    return {
        "production": production,
        "page_blocks": page_blocks,
        "image": shown_image,
        "gallery": production_gallery(production, shown_image) if show["gallery"] else [],
        "show": show,
        "awaiting_date": awaiting_date,
        "ticket_url": ticket_url,
        # The Listen now button is only offered when there is no Buy Tickets one.
        "listen_url": "" if ticket_url else production.public_listen_url,
        # The Watch now button goes to the production's first video link, when it has one.
        "video_url": next((v.url for v in production.video_links.all()), ""),
        "venue": production_venue(production),
        "team": team,
        "cast": cast,
    }


@login_not_required
@xframe_options_sameorigin  # the backstage Public view tab shows it in a frame
def public_production(request, pk):
    """One production's public page: its public view (see production_view)."""
    # An unpublished production has no public page (a logged-in user may look: the backstage Public view tab does).
    queryset = public_view_queryset()
    if not request.user.is_authenticated:
        queryset = queryset.filter(published=True)
    production = get_object_or_404(queryset, pk=pk)
    return render(request, "home/production_detail.html", {
        **production_view(production, public_view_options(request, production)),
        # The Radio plays menu item is highlighted on a radio play's page.
        "nav_section": "radio-archive" if production.type == Production.ProductionType.RADIO else "",
        # The backstage Public view shows just the page's contents, the whole image fitting the window if it can.
        "bare": "custom" in request.GET,
        "base_template": "public_bare.html" if "custom" in request.GET else "public_base.html",
        "seo": production_seo(request, production),
    })


@login_not_required
def auditions(request):
    """Every production with an audition still to come, soonest first, each in its audition view."""
    return render(request, "home/auditions.html", {
        "audition_views": [audition_view(p) for p in upcoming_auditions()],
        "seo": seo(request, title="Auditions", description="Auditions coming up with Upstage Surrey."),
    })


@login_not_required
def event_detail(request, pk):
    """One event's public page: what it is, where, every date, who it is for and how to get tickets. Only events of a published production."""
    event = get_object_or_404(
        Event.objects.published()
        .select_related("venue__logo", "ticket_site")
        .prefetch_related("datetimes", "productions__images__image"),
        pk=pk,
    )
    now = timezone.now()
    dates = list(event.datetimes.all())
    productions = sorted(event.productions.all(), key=lambda production: production.title)
    first = productions[0] if productions else None
    return render(request, "home/event_detail.html", {
        "event": event,
        "dates": dates,
        "productions": productions,
        "upcoming": any(date.datetime >= now for date in dates),
        "seo": event_seo(request, event, productions, dates),
    })


INTEREST_SALT = "register-interest"  # signs who a new contact is, for their answers to the consent questions


def register_interest(person_details, production, roles):
    """
    Record that someone is interested in being cast in a production: (the person, whether they are new to us).
    They are known if their email and both names match. Someone new is added as a contact interested in acting.
    Anyone can send this form, so nothing already held about a person is overwritten.
    """
    email, first, last = (person_details[name] for name in ("email", "first_name", "last_name"))
    person = Person.objects.filter(email__iexact=email, first_name__iexact=first, last_name__iexact=last).order_by("pk").first()
    new = person is None
    if new:
        person = Person.objects.create(
            first_name=first, last_name=last, email=email, mobile=person_details["mobile"], acting_interest=True
        )
    else:
        person.acting_interest = True
        person.mobile = person.mobile or person_details["mobile"]
        person.save(update_fields=["acting_interest", "mobile"])
    entry, _ = PotentialCast.objects.get_or_create(production=production, person=person)
    # Characters chosen before are kept, and the new ones added.
    names = [name for name in entry.characters.split(", ") if name]
    chosen = production.cast.filter(pk__in=[pk for pk in roles if pk.isdigit()]).order_by("id")
    names += [part.character_name for part in chosen if part.character_name]
    entry.characters = ", ".join(dict.fromkeys(names))
    entry.save(update_fields=["characters"])
    return person, new


INTEREST_CONFIRM_SALT = "audition-interest-confirm"  # signs the details waiting for the person to confirm their email address


def send_interest_confirmation(details, production, roles, request):
    """Email the person a link that records their interest when they click it. False if the email could not be sent."""
    payload = {name: details.get(name) for name in ("first_name", "last_name", "email", "mobile")}
    token = signing.dumps({**payload, "roles": [pk for pk in roles if pk.isdigit()]}, salt=INTEREST_CONFIRM_SALT)
    link = request.build_absolute_uri(reverse("audition-interest-confirm", args=[production.pk, token]))
    body = "\n".join([
        f"Hello {details['first_name']},", "",
        f"Thank you for your interest in {production.title}. Please confirm your email address by opening this link, "
        "and we will record your interest:", "",
        link, "",
        f"The link works for {CONTACT_LINK_DAYS} days. If you did not ask for this, you can ignore this email and nothing will be saved.",
    ])
    try:
        EmailMessage(subject="Please confirm your email address", body=body, to=[details["email"]]).send()
    except Exception:
        logging.getLogger(__name__).exception("Could not send the audition interest confirmation")
        return False
    return True


def notify_interest(person, production, new):
    """Tell the company someone registered their interest in an audition. A mail problem is logged, never shown."""
    entry = PotentialCast.objects.filter(production=production, person=person).first()
    body = "\n".join([
        f"Someone registered their interest in the auditions for {production.title}.", "",
        f"Name: {person.first_name} {person.last_name}", f"Email: {person.email}", f"Mobile: {person.mobile or '-'}",
        f"Roles: {entry.characters if entry and entry.characters else '-'}",
        "Added as a new contact." if new else "Already a contact.",
    ])
    try:
        EmailMessage(
            subject=f"Audition interest: {person.first_name} {person.last_name} ({production.title})", body=body,
            to=[settings.CONTACT_NOTIFY_EMAIL], reply_to=[person.email],
        ).send()
    except Exception:
        logging.getLogger(__name__).exception("Could not send the audition interest notification")


@login_not_required
def audition_interest_confirm(request, pk, token):
    """The link in the confirmation email: record the interest, and for someone new ask the consent questions."""
    productions = upcoming_auditions(pk)
    if not productions:
        return render(request, "home/interest_confirmed.html", {"step": "gone"}, status=404)
    try:
        details = signing.loads(token, salt=INTEREST_CONFIRM_SALT, max_age=CONTACT_LINK_DAYS * 24 * 60 * 60)
    except signing.BadSignature:
        return render(request, "home/interest_confirmed.html", {"step": "expired", "production": productions[0]}, status=400)
    already = find_contact(details) is not None
    person, new = register_interest(details, productions[0], details["roles"])
    if not already:  # opening the link again finds them on file, and tells the company nothing new
        notify_interest(person, productions[0], new=True)
    context = {"production": productions[0], "step": "thanks"}
    if new:
        context.update(step="consent", token=signing.dumps(person.pk, salt=INTEREST_SALT))
    return render(request, "home/interest_confirmed.html", context)


@login_not_required
def audition_interest(request, pk):
    """
    The Register your interest popup posts here, and shows what comes back in place of what it had: for a new
    contact the consent questions (which post here again), otherwise the acknowledgement.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    productions = upcoming_auditions(pk)
    if not productions:
        raise Http404("This production has no audition coming up.")
    context = {"production": productions[0], "step": "thanks"}

    if token := request.POST.get("token"):
        try:
            person_pk = signing.loads(token, salt=INTEREST_SALT, max_age=60 * 60)
        except signing.BadSignature:
            return HttpResponseBadRequest("This form has expired.")
        person = get_object_or_404(Person, pk=person_pk)
        person.email_consent = "email_consent" in request.POST
        person.publish_consent = "publish_consent" in request.POST
        person.save(update_fields=["email_consent", "publish_consent"])
    else:
        form = InterestForm(request.POST)
        if not form.is_valid():
            context.update(step="errors", form=form)
            return render(request, "home/_interest_reply.html", context, status=400)
        if not form.cleaned_data["website"]:
            roles = request.POST.getlist("role")
            if find_contact(form.cleaned_data):  # already a contact: no need to prove their email address again
                person, _ = register_interest(form.cleaned_data, productions[0], roles)
                notify_interest(person, productions[0], new=False)
            elif send_interest_confirmation(form.cleaned_data, productions[0], roles, request):
                context.update(step="check_email")
            else:
                form.add_error(None, "Sorry, we could not send the confirmation email just now. Please try again later.")
                context.update(step="errors", form=form)
                return render(request, "home/_interest_reply.html", context, status=400)
    return render(request, "home/_interest_reply.html", context)


@login_not_required
def audition_detail(request, pk):
    """One production's audition view: its dates, who is wanted and what for. Only while an audition is still to come."""
    productions = upcoming_auditions(pk)
    if not productions:
        raise Http404("This production has no audition coming up.")
    production = productions[0]
    return render(request, "home/audition_detail.html", {
        "view": audition_view(production),
        "seo": seo(
            request, title=f"{production.title} auditions", description=production.description,
            image=production_image(production),
        ),
    })


def page_list(request):
    return render(request, "home/page_list.html", {"pages": WebPage.objects.filter(production__isnull=True)})


def page_copy(request, pk):
    """Copy a page (POST): the copy is the page's name with (copy) added, and opens in the page editor."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    return redirect("page-edit", pk=get_object_or_404(WebPage, pk=pk).copy().pk)


def page_delete(request, pk):
    """Delete a page (POST). Its blocks are kept, unless `delete_blocks` is ticked (blocks on another page are always kept)."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    page = get_object_or_404(WebPage, pk=pk)
    if request.POST.get("delete_blocks"):
        page.delete_with_blocks()
    else:
        page.delete()
    return redirect("page-list")


def page_replace_original(request, pk):
    """
    A copied page takes the place of its original (POST). `delete_page` deletes the original, and then `delete_blocks`
    deletes its blocks too; if the original is kept, it and its blocks are renamed with (old).
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    page = get_object_or_404(WebPage, pk=pk)
    delete_page = bool(request.POST.get("delete_page"))
    page.replace_original(delete_page, delete_blocks=delete_page and bool(request.POST.get("delete_blocks")))
    return redirect("page-edit", pk=page.pk)


def page_create(request):
    """Create a page (title and slug), then build it in the page editor."""
    form = WebPageForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        page = form.save()
        return redirect("page-edit", pk=page.pk)
    return render(request, "home/page_form.html", {"form": form})


def production_page_edit(request, pk):
    """Edit the blocks on a production's public page: its page of blocks (made when first wanted) in the page editor."""
    production = get_object_or_404(Production, pk=pk)
    return redirect("page-edit", pk=WebPage.for_production(production).pk)


def page_edit(request, pk):
    """
    Build a page: its blocks in order, each with move up / move down / remove,
    plus adding a new or existing block, and editing the title and slug.
    """
    page = get_object_or_404(WebPage, pk=pk)
    form = WebPageForm(instance=page)

    if request.method == "POST":
        action = request.POST.get("action")
        page_block_id = request.POST.get("page_block", "")
        page_block_id = int(page_block_id) if page_block_id.isdigit() else None
        anchor = ""
        if action == "details":
            form = WebPageForm(request.POST, instance=page)
            if form.is_valid():
                form.save()
                return redirect("page-edit", pk=page.pk)
        else:
            if action in ("up", "down") and page_block_id:
                page.move_block(page_block_id, -1 if action == "up" else 1)
                anchor = f"#page-block-{page_block_id}"
            elif action == "remove" and page_block_id:
                page.remove_block(page_block_id)
            elif action == "add_existing":
                block_id = request.POST.get("block", "")
                if block_id.isdigit() and (block := Block.objects.filter(pk=block_id).first()):
                    anchor = f"#page-block-{page.add_block(block).pk}"
            return redirect(reverse("page-edit", args=[page.pk]) + anchor)

    page_blocks = list(page.page_blocks())
    return render(request, "home/page_edit.html", {
        "page": page,
        "form": form,
        "page_blocks": page_blocks,
        # Blocks can be shared between pages: offer the ones not already on this page.
        "other_blocks": Block.objects.exclude(pk__in=[pb.block_id for pb in page_blocks]),
    })


def _save_block(request, block=None):
    """
    The block form and its columns formset, bound to the POST if there is one. Returns (form, formset, saved block
    or None). The columns are only checked and saved for the types of block that have columns.
    """
    form = BlockForm(request.POST or None, instance=block)
    formset = BlockColumnFormSet(request.POST or None, instance=block or Block(), prefix="col")
    if request.method != "POST":
        return form, formset, None
    columns = 0
    if form.is_valid():
        columns = Block.COLUMN_COUNTS.get(form.cleaned_data["block_type"], 0)
        formset.required_columns = columns
    if form.is_valid() and (not columns or formset.is_valid()):
        saved = form.save()
        if columns:
            formset.instance = saved
            formset.save_columns(saved)
        return form, formset, saved
    return form, formset, None


def block_create(request, page_pk):
    """Add a new block to the end of a page."""
    page = get_object_or_404(WebPage, pk=page_pk)
    form, formset, block = _save_block(request)
    if block:
        page_block = page.add_block(block)
        return redirect(reverse("page-edit", args=[page.pk]) + f"#page-block-{page_block.pk}")
    return render(request, "home/block_form.html", {"form": form, "formset": formset, "page": page})


def block_edit(request, page_pk, pk):
    """Edit a block (changes show on every page that uses it), then return to the page editor."""
    page = get_object_or_404(WebPage, pk=page_pk)
    block = get_object_or_404(Block, pk=pk)
    form, formset, saved = _save_block(request, block)
    if saved:
        page_block = page.pageblock_set.filter(block=block).first()
        return redirect(reverse("page-edit", args=[page.pk]) + (f"#page-block-{page_block.pk}" if page_block else ""))
    return render(request, "home/block_form.html", {
        "form": form, "formset": formset, "page": page, "block": block,
        "other_pages": block.pages.exclude(pk=page.pk),
    })
