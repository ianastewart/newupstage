import colorsys
import html as html_lib
import re

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.html import strip_tags

link_url = RegexValidator(
    r"^(https?://\S+|/\S*)$", "Enter a full web address (https://...) or a path on this site, e.g. /page/about/."
)
# As link_url, or a #anchor: a block on the same page.
button_link = RegexValidator(
    r"^(https?://\S+|/\S*|#\S+)$",
    "Enter #anchor (a block on this page), a path on this site, e.g. /page/about/, or a full web address (https://...).",
)
hex_colour = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Enter a colour as #rrggbb, e.g. #7a1f2b.")


_MEDIA_TAG = re.compile(r"<(?:img|iframe|video|audio|embed|object)\b", re.IGNORECASE)


def html_has_content(html):
    """
    Whether some rich text shows anything. The editor can leave "<p></p>", "<p><br></p>" or "<p>&nbsp;</p>" behind
    when the text is cleared: that is nothing to show. An image or video counts as something.
    """
    if not html:
        return False
    if _MEDIA_TAG.search(html):
        return True
    return bool(html_lib.unescape(strip_tags(html)).replace("\xa0", " ").strip())


# Blank lines at the end of some rich text: spaces, line breaks, comments (pasted text brings them) and empty paragraphs.
_BLANK = r"(?:\s|&nbsp;|<br\s*/?>|<!--(?:(?!-->).)*-->)"
_TRAILING_BLANKS = re.compile(rf"(?:{_BLANK}|<p\b[^>]*>{_BLANK}*</p>)+\Z", re.IGNORECASE | re.DOTALL)


def default_diary_shows():
    return ["upcoming_stage"]


class WebPage(models.Model):
    """A web page built from a sequence of blocks."""

    title = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    background_colour = models.CharField(
        max_length=7, blank=True, validators=[hex_colour], help_text="#rrggbb; leave blank for the theme's colour."
    )
    blocks = models.ManyToManyField("Block", through="PageBlock", related_name="pages", blank=True)
    # The page this one was copied from (set by copy(), and editable in the admin); empty if it wasn't copied, or the original has been deleted.
    copied_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="copies"
    )

    # Set for the page of blocks that belongs to a production's public page: it is edited from the production, is not
    # one of the site's pages (no address of its own, not in the list of pages) and goes when the production does.
    production = models.OneToOneField(
        "backstage.Production", null=True, blank=True, on_delete=models.CASCADE, related_name="page"
    )

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        if self.production_id:
            return reverse("public-production", args=[self.production_id])
        return reverse("webpage", args=[self.slug])

    @classmethod
    def for_production(cls, production):
        """The production's page of blocks (shown on its public page), made the first time it is asked for."""
        page = cls.objects.filter(production=production).first()
        if page is None:
            page = cls.objects.create(
                production=production, title=f"{production.title} (public page)"[:255], slug=f"production-{production.pk}"
            )
        return page

    def page_blocks(self):
        """The page's blocks in order, as PageBlocks (each has .block and .position)."""
        return (
            self.pageblock_set.select_related("block__image", "block__production")
            .prefetch_related("block__columns__image")
            .order_by("position", "id")
        )

    def add_block(self, block):
        """Put a block at the end of the page."""
        last = self.pageblock_set.aggregate(last=models.Max("position"))["last"] or 0
        return PageBlock.objects.create(page=self, block=block, position=last + 1)

    def copy(self):
        """
        A copy of the page: the title with " (copy)" added, a slug not in use, the same background colour, and its own
        copy of each block (named with " (copy)" added too, columns included) in the same order, so that editing the
        copy leaves this page alone.
        """
        with transaction.atomic():
            slug, number = f"{self.slug}-copy"[:50], 1
            while WebPage.objects.filter(slug=slug).exists():
                number += 1
                slug = f"{self.slug[:40]}-copy-{number}"
            page = WebPage.objects.create(
                title=f"{self.title} (copy)"[:255], slug=slug, background_colour=self.background_colour,
                copied_from=self,
            )
            for page_block in self.page_blocks():
                page.add_block(page_block.block.copy())
        return page

    def delete_with_blocks(self):
        """Delete the page and its blocks, except any that are also on another page."""
        with transaction.atomic():
            block_pks = list(self.blocks.values_list("pk", flat=True))
            self.delete()  # its place on each block goes too
            Block.objects.filter(pk__in=block_pks, pages__isnull=True).delete()

    def replace_original(self, delete_page, delete_blocks=False):
        """
        Make this copy take the place of the page it was copied from (`copied_from`): it gets that page's title and slug,
        and its blocks lose the " (copy)" from their names. The original is then either deleted (and, with
        `delete_blocks`, so are its blocks, except any that are also on another page) or kept, with " (old)" added to
        its title and slug and to the names of all its blocks. Nothing is done if the page was not copied.
        """
        original = self.copied_from
        if original is None:
            return
        with transaction.atomic():
            title, slug = original.title, original.slug
            original_blocks = list(original.blocks.all())
            if delete_page:
                original.delete()  # its place on each block goes too
                if delete_blocks:
                    Block.objects.filter(pk__in=[block.pk for block in original_blocks], pages__isnull=True).delete()
            else:
                old_slug, number = f"{slug}-old"[:50], 1
                while WebPage.objects.filter(slug=old_slug).exists():
                    number += 1
                    old_slug = f"{slug[:42]}-old-{number}"
                original.title, original.slug = f"{title} (old)"[:255], old_slug
                original.save(update_fields=["title", "slug"])
                for block in original_blocks:
                    block.name = f"{block.name} (old)"[:255]
                    block.save(update_fields=["name"])
            for block in self.blocks.all():
                if block.name.endswith(" (copy)"):
                    block.name = block.name[: -len(" (copy)")]
                    block.save(update_fields=["name"])
            self.title, self.slug, self.copied_from = title, slug, None
            self.save(update_fields=["title", "slug", "copied_from"])

    def move_block(self, page_block_id, offset):
        """Move one of the page's blocks up (offset -1) or down (+1); positions end up as 1, 2, 3..."""
        with transaction.atomic():
            order = list(self.pageblock_set.select_for_update().order_by("position", "id"))
            index = next((i for i, pb in enumerate(order) if pb.pk == page_block_id), None)
            if index is None or not 0 <= index + offset < len(order):
                return
            order[index], order[index + offset] = order[index + offset], order[index]
            self._renumber(order)

    def remove_block(self, page_block_id):
        """Take a block off the page (the block itself is kept: other pages may use it)."""
        with transaction.atomic():
            self.pageblock_set.filter(pk=page_block_id).delete()
            self._renumber(list(self.pageblock_set.order_by("position", "id")))

    @staticmethod
    def _renumber(page_blocks):
        for position, page_block in enumerate(page_blocks, start=1):
            page_block.position = position
        PageBlock.objects.bulk_update(page_blocks, ["position"])


class Block(models.Model):
    """A piece of page content. The same block can appear on several pages."""

    class BlockType(models.TextChoices):
        TEXT = "text", "Text"
        IMAGE = "image", "Image"
        TEXT_IMAGE = "text_image", "Text and image"
        CAST = "cast", "Cast list"
        HERO_IMAGE = "hero_image", "Hero image"
        SPLIT = "split", "Split text and image"
        COLUMNS_2 = "columns_2", "Two columns"
        COLUMNS_3 = "columns_3", "Three columns"
        COLUMNS_4 = "columns_4", "Four columns"
        AUDITIONS = "auditions", "Auditions"
        PROMOTION = "promotion", "Promotion"
        DIARY = "diary", "Diary"
        CONTACT = "contact", "Contact form"
        PEOPLE = "people", "People"

    class GradientDirection(models.TextChoices):
        TO_BOTTOM = "to bottom", "Top to bottom"
        TO_RIGHT = "to right", "Left to right"
        TO_BOTTOM_RIGHT = "to bottom right", "Diagonal, top left to bottom right"
        TO_BOTTOM_LEFT = "to bottom left", "Diagonal, top right to bottom left"

    class DiaryShow(models.TextChoices):
        RECENT_RADIO = "recent_radio", "Recent radio plays"
        UPCOMING_RADIO = "upcoming_radio", "Upcoming radio plays"
        UPCOMING_STAGE = "upcoming_stage", "Upcoming stage plays"

    class ImageSize(models.TextChoices):
        SMALL = "small", "Small"
        MEDIUM = "medium", "Medium"
        LARGE = "large", "Large"
        FULL = "full", "Full width"

    class Layout(models.TextChoices):
        TEXT_LEFT = "text_left", "Text left, image right"
        IMAGE_LEFT = "image_left", "Image left, text right"
        IMAGE_TOP = "image_top", "Image top, text bottom"

    # The template fragment that renders each type of block.
    TEMPLATES = {
        BlockType.TEXT: "home/blocks/text.html",
        BlockType.IMAGE: "home/blocks/image.html",
        BlockType.TEXT_IMAGE: "home/blocks/text_image.html",
        BlockType.CAST: "home/blocks/cast.html",
        BlockType.HERO_IMAGE: "home/blocks/hero_image.html",
        BlockType.SPLIT: "home/blocks/split.html",
        BlockType.COLUMNS_2: "home/blocks/columns.html",
        BlockType.COLUMNS_3: "home/blocks/columns.html",
        BlockType.COLUMNS_4: "home/blocks/columns.html",
        BlockType.AUDITIONS: "home/blocks/auditions.html",
        BlockType.PROMOTION: "home/blocks/promotion.html",
        BlockType.DIARY: "home/blocks/diary.html",
        BlockType.CONTACT: "home/blocks/contact.html",
        BlockType.PEOPLE: "home/blocks/people.html",
    }

    name = models.CharField(max_length=255, help_text="Identifies the block when adding it to pages.")
    block_type = models.CharField(max_length=20, choices=BlockType.choices, default=BlockType.TEXT)
    title = models.CharField(max_length=255, blank=True)
    subtitle = models.CharField(max_length=255, blank=True)
    anchor = models.SlugField(
        max_length=50, blank=True,
        help_text="Optional. Link to this block from a link or button with #anchor, e.g. #tickets; the page scrolls smoothly to it.",
    )
    people = models.ManyToManyField(
        "backstage.Person", blank=True, related_name="+",
        help_text="People blocks: the people to show, in a grid, each with their photo and name.",
    )
    text = models.TextField(blank=True, help_text="HTML. Used by text, text and image, hero image (optional) and auditions (optional) blocks.")
    background_colour = models.CharField(
        max_length=7, blank=True, validators=[hex_colour], help_text="#rrggbb; leave blank for the theme's colour."
    )
    background_colour_2 = models.CharField(
        "Gradient colour", max_length=7, blank=True, validators=[hex_colour],
        help_text="#rrggbb; to fade the background colour into this one. Leave blank for a plain background.",
    )
    gradient_direction = models.CharField(
        max_length=20, choices=GradientDirection.choices, default=GradientDirection.TO_BOTTOM,
        help_text="Which way the background colour fades into the gradient colour.",
    )
    text_colour = models.CharField(
        max_length=7, blank=True, validators=[hex_colour], help_text="#rrggbb; leave blank for the theme's colour."
    )
    title_colour = models.CharField(
        max_length=7, blank=True, validators=[hex_colour],
        help_text="#rrggbb; the colour of the title and subtitle. Leave blank to use the text colour.",
    )
    title_background = models.CharField(
        max_length=7, blank=True, validators=[hex_colour],
        help_text="#rrggbb; a background behind the title and subtitle. Leave blank for none "
                  "(a widescreen banner then uses the block's own background).",
    )
    card_background = models.CharField(
        "Card background", max_length=7, blank=True, validators=[hex_colour],
        help_text="#rrggbb; the background of each production's card in a diary or auditions block. Leave blank for "
                  "the usual dark colour (the cards' text is white).",
    )
    image = models.ForeignKey(
        "backstage.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="blocks"
    )
    url = models.CharField(
        "Image link", max_length=500, blank=True, validators=[link_url],
        help_text="Where clicking the image goes: a web address, or a path on this site such as /page/about/. "
                  "Used by text and image, and split, blocks.",
    )
    image_size = models.CharField(max_length=10, choices=ImageSize.choices, default=ImageSize.MEDIUM)
    layout = models.CharField(
        max_length=20, choices=Layout.choices, default=Layout.TEXT_LEFT,
        help_text="Used by text and image, split, and cast list, blocks (the cast list takes the text's place).",
    )
    separate_columns = models.BooleanField(
        "Separate columns", default=False,
        help_text="Columns blocks: each column is its own card with a gap between, instead of sharing the block's card.",
    )
    flush_images = models.BooleanField(
        "Images with no margin", default=False,
        help_text="Columns blocks: images run to the edges of their card, with the text padded underneath. "
                  "For separate columns, or equal height columns (where the columns are in cards or boxes).",
    )
    match_image_heights = models.BooleanField(
        "Images the same height", default=False,
        help_text="Columns blocks: every image is as tall as the shortest one; the taller images are cropped to match.",
    )
    centre_heading = models.BooleanField(
        "Centre the title and subtitle", default=False,
        help_text="The title and subtitle are centred instead of at the left.",
    )
    border = models.BooleanField(
        "Border", default=False,
        help_text="Diary blocks: a border round each production, one step lighter than the block's background colour.",
    )
    widescreen_banner = models.BooleanField(
        "Widescreen banner", default=False,
        help_text="The title (and subtitle) is shown as a band across the full width of the screen, in the block's "
                  "background colour or gradient and its text colour, with the rest of the block below it.",
    )
    title_gradient = models.BooleanField(
        "Title gradient", default=False,
        help_text="Widescreen banner: the band keeps its colour across the width of the page's content and fades to black "
                  "at the sides, where the screen is wider than that.",
    )
    full_width = models.BooleanField(
        "Full width", default=False,
        help_text="Text blocks: the background runs the full width of the page, with the content still lined up with the other blocks.",
    )
    title_above = models.BooleanField(
        "Title above", default=True,
        help_text="Columns blocks: each column's title is above its image; if off, it is under the image.",
    )
    equal_height = models.BooleanField(
        "Equal height columns", default=False,
        help_text="Columns blocks: make all the columns as tall as the tallest one (they are drawn in boxes, unless separate).",
    )
    fade_in_seconds = models.FloatField(
        "Fade-in time (seconds)", default=5, validators=[MinValueValidator(0), MaxValueValidator(30)],
        help_text="Hero image blocks: how long the image, subtitle and text take to fade in. 0 for no fade.",
    )
    diary_shows = models.JSONField(
        "Show", default=default_diary_shows, blank=True,
        help_text="Diary blocks: which kinds of event to list (a list of DiaryShow values).",
    )
    production = models.ForeignKey(
        "backstage.Production", null=True, blank=True, on_delete=models.SET_NULL, related_name="blocks",
        help_text="Cast list blocks show this production's cast (and its default image if no image is chosen).",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_block_type_display()})"

    @property
    def template(self):
        return self.TEMPLATES[self.block_type]

    # How many columns each of the column block types has.
    COLUMN_COUNTS = {BlockType.COLUMNS_2: 2, BlockType.COLUMNS_3: 3, BlockType.COLUMNS_4: 4}
    MAX_COLUMNS = 4

    @property
    def column_count(self):
        """How many columns this type of block shows (0 if it isn't a columns block)."""
        return self.COLUMN_COUNTS.get(self.block_type, 0)

    def visible_columns(self):
        """The columns to show: the first few, as many as the type of block has."""
        return list(self.columns.all())[: self.column_count]

    def upcoming_auditions(self):
        """For an auditions block: the productions with an audition still to come (see home.auditions)."""
        from .auditions import upcoming_auditions
        from .views import with_public_urls  # Imported here: the views import this module.

        productions = upcoming_auditions()
        for production in productions:
            with_public_urls(production.writers, production)
        return productions

    @property
    def contact_form(self):
        """For a contact block: a new, empty form."""
        from backstage.forms import ContactForm

        return ContactForm()

    def diary_productions(self):
        """For a diary block: the productions with a published event still to come (see home.diary)."""
        from .diary import diary_productions

        return diary_productions(self.diary_shows)

    @property
    def image_ratio(self):
        """
        For "images the same height": the CSS aspect-ratio ("400 / 300") of the shortest image among the columns shown.
        Using it for every image makes them all as tall as that one, as the columns are equally wide. Empty if the
        option is off, or no column has an image whose size can be read.
        """
        if not self.match_image_heights:
            return ""
        shortest = None  # (width, height) of the image with the smallest height for its width
        for column in self.visible_columns():
            if not column.image_id or not column.image.image:
                continue
            try:
                width, height = column.image.image.width, column.image.image.height
            except (OSError, ValueError):  # the file is missing or isn't an image
                continue
            if width and height and (shortest is None or height * shortest[0] < shortest[1] * width):
                shortest = (width, height)
        return f"{shortest[0]} / {shortest[1]}" if shortest else ""

    @property
    def has_visible_text(self):
        """Whether the block's text shows anything (an empty paragraph from the editor does not count)."""
        return html_has_content(self.text)

    @property
    def background_css(self):
        """The block's background as CSS: its colour, or a gradient from it to the gradient colour (it needs the first)."""
        if not self.background_colour:
            return ""
        if not self.background_colour_2:
            return f"background-color: {self.background_colour};"
        direction = self.GradientDirection(self.gradient_direction).value  # only a known direction ever reaches the CSS
        return (
            f"background-color: {self.background_colour}; "
            f"background-image: linear-gradient({direction}, {self.background_colour}, {self.background_colour_2});"
        )

    @property
    def banner_css(self):
        """
        A widescreen banner's background: the title background, else the block's own colour or gradient. With
        "Title gradient" ticked it is instead the title background (else the block's background colour, else the theme's
        panel colour) across the width of the page's content (max-w-6xl, 72rem), fading to black at both sides only
        where the screen is wider than that.
        """
        if not self.title_gradient:
            return f"background-color: {self.title_background};" if self.title_background else self.background_css
        centre = self.title_background or self.background_colour or "var(--color-base-200)"
        return (
            f"background-color: {centre}; background-image: linear-gradient(to right, #000000, "
            f"{centre} calc(50% - 36rem), {centre} calc(50% + 36rem), #000000);"
        )

    @property
    def border_css(self):
        """
        The colour of the border round each diary entry as CSS (empty unless the block has a Border): the background colour made one step lighter,
        a step being a tenth of the way up the scale of lightness. With no background colour, a faint touch of the text colour.
        """
        if not self.border:
            return ""
        if not self.background_colour:
            return "border-color: color-mix(in srgb, currentColor 25%, transparent);"
        r, g, b = (int(self.background_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
        hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
        r, g, b = colorsys.hls_to_rgb(hue, min(1.0, lightness + 0.1), saturation)
        return f"border-color: #{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x};"

    @property
    def has_text(self):
        return self.block_type in (self.BlockType.TEXT, self.BlockType.TEXT_IMAGE, self.BlockType.SPLIT)

    @property
    def has_image(self):
        return self.block_type in (
            self.BlockType.IMAGE, self.BlockType.TEXT_IMAGE, self.BlockType.CAST, self.BlockType.HERO_IMAGE,
            self.BlockType.SPLIT,
        )

    @property
    def link_url(self):
        """Where clicking the image goes, for the types of block that link their image."""
        if self.block_type in (self.BlockType.TEXT_IMAGE, self.BlockType.SPLIT):
            return self.url
        return ""

    @cached_property
    def promotion_view(self):
        """
        For a promotion block: what the public page of the next promoted production shows (see home.views.production_view),
        with the parts switched off on its Public view tab left out; None if no production is promoted.
        """
        from .promotions import next_promotion
        from .views import PUBLIC_VIEW_PARTS, production_view, public_view_queryset  # Imported here: the views import this module.

        promoted = next_promotion()
        if promoted is None:
            return None
        production = public_view_queryset().get(pk=promoted.pk)
        return production_view(production, {part: part not in production.public_hidden_parts for part in PUBLIC_VIEW_PARTS})

    @property
    def display_image(self):
        """The image to show: the block's own, or for a cast list, the production's default image."""
        if self.image_id or self.block_type != self.BlockType.CAST or not self.production_id:
            return self.image
        default = self.production.default_image
        return default.image if default else None

    @property
    def heading(self):
        """The title to show: the block's own, or for a cast list, the production's title."""
        if self.title or self.block_type != self.BlockType.CAST or not self.production_id:
            return self.title
        return self.production.title

    def cast_members(self):
        """For a cast list: the production's characters and actors, in the order they were added."""
        if not self.production_id:
            return []
        from .views import with_public_urls  # Imported here: the views import this module.

        members = list(self.production.cast.select_related("actor").order_by("id"))
        with_public_urls([member.actor for member in members], self.production)
        return members

    def people_list(self):
        """For a people block: the people chosen (by last name), each with `public_url`: their public page, or ""."""
        from .views import with_public_urls  # Imported here: the views import this module.

        people = list(self.people.select_related("image"))
        with_public_urls(people)
        return people

    def copy(self):
        """A copy of the block, with " (copy)" added to its name, and a copy of its columns and people."""
        columns = list(self.columns.all())
        people = list(self.people.all())
        block = Block.objects.get(pk=self.pk)
        block.pk = None
        block.name = f"{self.name} (copy)"[:255]
        block.save()
        block.people.set(people)
        for column in columns:
            column.pk = None
            column.block = block
            column.save()
        return block

    def clean(self):
        errors = {}
        if self.block_type == self.BlockType.TEXT:
            # The text is optional: a text block can be just a title and subtitle, but not nothing at all.
            if not (self.title or self.subtitle or self.has_visible_text):
                errors["text"] = "Give this block a title, a subtitle or some text."
        elif self.has_text and not self.has_visible_text:
            errors["text"] = "This type of block needs some text."
        if self.block_type == self.BlockType.CAST:
            if not self.production_id:
                errors["production"] = "A cast list block needs a production."
            elif not self.display_image:
                errors["image"] = "Choose an image: this production has no default image to use."
        elif self.has_image and not self.image_id:
            errors["image"] = "This type of block needs an image."
        if errors:
            raise ValidationError(errors)


class BlockColumn(models.Model):
    """One column of a columns block: an image and some text, side by side with the block's other columns."""

    block = models.ForeignKey(Block, on_delete=models.CASCADE, related_name="columns")
    position = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=255, blank=True, help_text="Shown centred at the top of the column, above the image.")
    image = models.ForeignKey(
        "backstage.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="block_columns"
    )
    text = models.TextField(blank=True, help_text="HTML.")
    url = models.CharField(
        "Image link", max_length=500, blank=True, validators=[link_url],
        help_text="Where clicking the image goes: a web address, or a path on this site such as /page/about/.",
    )
    button_text = models.CharField(
        max_length=100, blank=True,
        help_text="Three columns blocks: shows a button with this text at the bottom of the column.",
    )
    button_url = models.CharField(
        "Button link", max_length=500, blank=True, validators=[button_link],
        help_text="Where the button goes: #anchor for a block on this page, a path such as /page/about/, or a web address.",
    )

    class Meta:
        ordering = ["position", "id"]

    @property
    def has_title(self):
        """Whether the column has a title with some text in it (spaces alone do not count)."""
        return bool(self.title.strip())

    @property
    def has_visible_text(self):
        return html_has_content(self.text)

    @property
    def text_before_button(self):
        """The text without any blank lines at its end, which would hold a button away from it."""
        return _TRAILING_BLANKS.sub("", self.text)

    @property
    def has_button(self):
        """Whether the column has a button: it needs some text (spaces alone do not count) and somewhere to go."""
        return bool(self.button_text.strip() and self.button_url)

    def __str__(self):
        return f"{self.block}: column {self.position + 1}"


class PageBlock(models.Model):
    """A block's place on a page: blocks are shown in order of position."""

    page = models.ForeignKey(WebPage, on_delete=models.CASCADE)
    block = models.ForeignKey(Block, on_delete=models.CASCADE)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.page}: {self.position}. {self.block}"
