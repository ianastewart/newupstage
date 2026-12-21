from django import forms
from rmeditor.widgets import RichTextWidget

from backstage.models import Image, Person, Production

from .models import Block, BlockColumn, WebPage, default_diary_shows


class WebPageForm(forms.ModelForm):
    class Meta:
        model = WebPage
        fields = ["title", "slug", "background_colour"]
        widgets = {"background_colour": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": ""})}
        help_texts = {"slug": "Used in the page's address: /page/<slug>/. Letters, numbers and hyphens."}


# One set of editor icons for every rich-text box in a block (the block's text, which hero image blocks use, and each column's text).
BLOCK_TEXT_TOOLS = "bold underline italic bullist numlist indent outdent alignleft aligncenter alignright justify link unlink undo redo"


class BlockForm(forms.ModelForm):
    class Meta:
        model = Block
        fields = [
            "name", "block_type", "title", "subtitle", "anchor", "text", "people", "diary_shows", "production", "image", "url", "image_size", "layout", "separate_columns", "equal_height", "flush_images", "match_image_heights", "title_above", "centre_heading", "widescreen_banner", "title_gradient", "border", "full_width", "fade_in_seconds",
            "background_colour", "background_colour_2", "gradient_direction", "text_colour", "title_colour", "title_background", "card_background",
        ]
        widgets = {
            "text": RichTextWidget(attrs={"rows": 10, "data-tools": BLOCK_TEXT_TOOLS}),
            # Plain text rather than a colour picker, which can't be left blank (blank = theme colour); swatches fill it in.
            # data-modal: the form shows the colour and a Change button; the choices are in a pop-up window.
            "background_colour": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
            "url": forms.TextInput(attrs={"placeholder": "https://... or /page/about/"}),
            "fade_in_seconds": forms.NumberInput(attrs={"min": 0, "max": 30, "step": "0.5"}),
            "background_colour_2": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
            "text_colour": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
            "title_colour": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
            "title_background": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
            "card_background": forms.TextInput(attrs={"placeholder": "#rrggbb", "data-swatches": "", "data-modal": ""}),
        }

    def clean_gradient_direction(self):
        return self.cleaned_data["gradient_direction"] or Block.GradientDirection.TO_BOTTOM

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["image"].queryset = Image.objects.order_by("description")
        self.fields["production"].queryset = Production.objects.order_by("title")
        self.fields["people"].queryset = Person.objects.order_by("last_name", "first_name")
        self.fields["people"].widget.attrs["size"] = 12
        self.fields["fade_in_seconds"].required = False  # left blank, it is the usual 5 seconds
        self.fields["gradient_direction"].required = False  # left out, it is top to bottom
        self.fields["diary_shows"] = forms.MultipleChoiceField(
            label="Show", required=False, choices=Block.DiaryShow.choices, widget=forms.CheckboxSelectMultiple,
            initial=self.instance.diary_shows or default_diary_shows(),
            help_text=Block._meta.get_field("diary_shows").help_text.replace(" (a list of DiaryShow values)", ""),
        )  # none ticked is upcoming stage plays

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("block_type") == Block.BlockType.PEOPLE and not cleaned.get("people"):
            self.add_error("people", "Choose at least one person.")
        return cleaned

    def clean_diary_shows(self):
        return self.cleaned_data.get("diary_shows") or default_diary_shows()

    def clean_fade_in_seconds(self):
        seconds = self.cleaned_data.get("fade_in_seconds")
        return Block._meta.get_field("fade_in_seconds").get_default() if seconds is None else seconds


class BlockColumnForm(forms.ModelForm):
    """One column of a columns block: an image, some text and an optional link on the image."""

    class Meta:
        model = BlockColumn
        fields = ["title", "image", "text", "url", "button_text", "button_url"]
        widgets = {
            "text": RichTextWidget(attrs={"rows": 6, "data-tools": BLOCK_TEXT_TOOLS}),
            "url": forms.TextInput(attrs={"placeholder": "https://... or /page/about/"}),
            "button_url": forms.TextInput(attrs={"placeholder": "#anchor, /page/about/ or https://..."}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["image"].queryset = Image.objects.order_by("description")

    def is_blank(self):
        data = self.cleaned_data
        return not (
            data.get("image") or (data.get("title") or "").strip() or (data.get("text") or "").strip() or data.get("url")
            or (data.get("button_text") or "").strip()
        )


class BaseBlockColumnFormSet(forms.BaseInlineFormSet):
    """
    The columns of a block. There is room for the most any block has; a block shows only as many as its type
    has. `required_columns` (set before validating) is how many of the first columns must have something in them.
    """

    required_columns = 0

    def add_fields(self, form, index):
        super().add_fields(form, index)
        # Where the column is in the row, left to right. The page's Move left and Move right buttons change it.
        form.fields["order"] = forms.IntegerField(
            required=False, min_value=0, widget=forms.HiddenInput(attrs={"data-column-order": ""}), initial=index
        )

    def in_order(self):
        """The forms in the order the columns are to be in: by their order field, then as they came."""
        def key(item):
            index, form = item
            order = getattr(form, "cleaned_data", {}).get("order")
            return (index if order is None else order, index)

        return [form for _, form in sorted(enumerate(self.forms), key=key)]

    def clean(self):
        super().clean()
        for form in self.in_order()[: self.required_columns]:
            if hasattr(form, "cleaned_data") and form.is_blank():
                form.add_error(None, "This column needs an image, a title or some text.")
        if self.required_columns == 3:  # only three columns blocks have buttons
            for form in self.in_order()[:3]:
                data = getattr(form, "cleaned_data", {})
                # (A link that was refused already has its own message.)
                if data.get("button_text") and data.get("button_url") == "":
                    form.add_error("button_url", "Say where the button goes.")

    def save_columns(self, block):
        """Save the columns in order. A column that has been emptied is removed, and an empty new one skipped."""
        position = 0
        for form in self.in_order():
            if not hasattr(form, "cleaned_data"):
                continue
            if form.is_blank():
                if form.instance.pk:
                    form.instance.delete()
                continue
            column = form.save(commit=False)
            column.block, column.position = block, position
            column.save()
            position += 1


BlockColumnFormSet = forms.inlineformset_factory(
    Block, BlockColumn, form=BlockColumnForm, formset=BaseBlockColumnFormSet,
    extra=Block.MAX_COLUMNS, max_num=Block.MAX_COLUMNS, can_delete=False,
)


class InterestForm(forms.Form):
    """Register your interest, on an audition view. `website` is a trap for bots: people never see it."""

    first_name = forms.CharField(max_length=255)
    last_name = forms.CharField(max_length=255)
    email = forms.EmailField()
    mobile = forms.RegexField(r"^[0-9 ]*$", max_length=30, required=False, error_messages={"invalid": "Numbers and spaces only."})
    website = forms.CharField(required=False)
