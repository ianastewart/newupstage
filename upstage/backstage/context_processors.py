import os

from django.contrib.staticfiles import finders
from django.urls import reverse
from django.utils.functional import SimpleLazyObject
from django.utils.http import urlencode

from backstage.models import Image, Palette, Production, SiteSettings
from backstage.themes import PUBLIC_PALETTE, THEMES, is_theme

# The palette (in the admin) whose colours are the colour picker's fixed row.
PICKER_PALETTE_NAME = "Background 1"

# The image library entry shown on the left of the navbar.
NAVBAR_LOGO_DESCRIPTION = "Christmas logo" #"Upstage Surrey Logo"
# The backstage navbar shows this one instead on light themes.
NAVBAR_LOGO_LIGHT_DESCRIPTION = "Upstage big bw"


def navbar_logo(request):
    """`navbar_logo`: the site logo from the image library, or None (the navbar then shows a home icon)."""

    def find_logo():
        return (
            Image.objects.filter(image_type=Image.ImageType.LOGO, description__iexact=NAVBAR_LOGO_DESCRIPTION)
            .exclude(image="")
            .order_by("-id")
            .first()
        )

    def find_light_logo():
        return Image.objects.filter(description__iexact=NAVBAR_LOGO_LIGHT_DESCRIPTION).exclude(image="").order_by("-id").first()

    return {"navbar_logo": SimpleLazyObject(find_logo), "navbar_logo_light": SimpleLazyObject(find_light_logo)}


# The public lists of one type of production, and the type each shows.
PUBLIC_PRODUCTION_LISTS = {"stage-shows": "stage", "radio-archive": "radio", "films": "film"}


def backstage_link(request):
    """
    `backstage_url`: where the public navbar's Backstage link goes: the backstage version of the public page being
    shown (a production, an actor or team member, the same type of published productions, or the auditions), else the list of productions.
    """
    match = request.resolver_match
    name = match.url_name if match else None
    if name in ("public-production", "audition-detail"):
        return {"backstage_url": reverse("production-detail", args=[match.kwargs["pk"]])}
    if name in ("public-actor", "public-team-member"):  # a person's page: their backstage page
        return {"backstage_url": reverse("person-detail", args=[match.kwargs["pk"]])}
    if name == "auditions":
        return {"backstage_url": reverse("backstage-auditions")}
    url = reverse("production-list")
    if name in PUBLIC_PRODUCTION_LISTS:
        query = {"type": PUBLIC_PRODUCTION_LISTS[name], "published": "published"}
        if name == "radio-archive" and (search := request.GET.get("q", "").strip()):
            query["q"] = search
        url += "?" + urlencode(query)
    return {"backstage_url": url}


# The backstage pages about one production (their address has its pk).
BACKSTAGE_PRODUCTION_PAGES = {
    "production-detail", "production-update", "production-images", "production-public", "production-events",
    "production-cast", "production-team",
}


def public_link(request):
    """
    `public_url`: where the logo of the backstage navbar goes: the public version of the backstage page being shown
    (a production, the list of one type of production, or the auditions), else the home page. The reverse of backstage_link.
    """
    match = request.resolver_match
    name = match.url_name if match else None
    if name in BACKSTAGE_PRODUCTION_PAGES:
        return {"public_url": reverse("public-production", args=[match.kwargs["pk"]])}
    if name == "page-edit":  # the editor of a production's blocks (its Blocks tab), or of a page of its own
        from home.models import WebPage  # Imported here: home's models import backstage's.

        if page := WebPage.objects.filter(pk=match.kwargs["pk"], production__isnull=False).first():
            return {"public_url": reverse("public-production", args=[page.production_id])}
    if name == "backstage-auditions":
        return {"public_url": reverse("auditions")}
    lists = {production_type: url_name for url_name, production_type in PUBLIC_PRODUCTION_LISTS.items()}
    if name == "production-list" and (url_name := lists.get(request.GET.get("type"))):
        url = reverse(url_name)
        if url_name == "radio-archive" and (search := request.GET.get("q", "").strip()):
            url += "?" + urlencode({"q": search})
        return {"public_url": url}
    return {"public_url": reverse("home")}


def css_version(request):
    """
    `css_version`: when the compiled stylesheet last changed. base.html puts it on the stylesheet's address, so a
    rebuilt stylesheet (new themes, say) is fetched at once instead of the browser's cached copy being used.
    """
    path = finders.find("css/src/output.css")
    try:
        return {"css_version": int(os.path.getmtime(path))}
    except (TypeError, OSError):
        return {"css_version": 0}


def themes(request):
    """
    `themes`: every theme the site offers, as (name, label). `public_theme`: the theme chosen for the public pages
    (a name, or "" for automatic). It is only looked up when a template uses it.
    """

    def find_public_theme():
        chosen = SiteSettings.load().public_theme
        return chosen if is_theme(chosen) else ""

    def find_auditions_background():
        return SiteSettings.load().auditions_background

    return {
        "themes": THEMES,
        "public_theme": SimpleLazyObject(find_public_theme),
        # The background colour of the audition cards (a #rrggbb, or "" for the usual navy); looked up when a template uses it.
        "auditions_background": SimpleLazyObject(find_auditions_background),
    }


def colour_palette(request):
    """
    The colour picker's two rows. `colour_palette`: the fixed row, themes.PUBLIC_PALETTE as [(name, #rrggbb)].
    `colour_saved`: the saved row, the 8 places of the palette PICKER_PALETTE_NAME (a (name, #rrggbb) or None for an
    empty place). The saved row is only looked up when a template uses it.
    """

    def find_saved():
        palette = Palette.objects.filter(name=PICKER_PALETTE_NAME).first()
        return palette.slots() if palette else [None] * Palette.SIZE

    return {"colour_palette": PUBLIC_PALETTE, "colour_saved": SimpleLazyObject(find_saved)}


def production_types(request):
    """`production_types`: the types of production as (value, title in the plural), for the backstage menu."""
    return {"production_types": [(value, Production.TYPE_TITLES[value]) for value, _ in Production.ProductionType.choices]}
