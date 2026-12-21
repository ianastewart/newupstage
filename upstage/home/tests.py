import re
from unittest import mock
from datetime import timedelta

from django.template.loader import render_to_string
from accounts.testing import backstage_user
from django.conf import settings
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from backstage.models import Cast, Image, Person, Production, ProductionImage, ProductionTeam, Role


class RadioArchiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        # Only the image's file name is stored: nothing is written to the media folder.
        cls.image = Image.objects.create(description="Cover", image="images/test-cover.jpg")
        cls.old = Production.objects.create(title="Old Play", published=True)
        cls.old.set_broadcast(now - timedelta(days=100))
        cls.new = Production.objects.create(title="New Play", published=True)
        cls.new.set_broadcast(now - timedelta(days=1))
        cls.undated = Production.objects.create(title="Undated Play", published=True)
        cls.stage = Production.objects.create(title="A Stage Play", type=Production.ProductionType.STAGE, published=True)
        ProductionImage.objects.create(production=cls.new, image=cls.image, is_default=True)

        writer, director = Role.objects.get_or_create(name="Writer")[0], Role.objects.get_or_create(name="Director")[0]
        ProductionTeam.objects.create(production=cls.new, role=writer, person=Person.objects.create(first_name="Wendy", last_name="Writer"))
        ProductionTeam.objects.create(production=cls.new, role=director, person=Person.objects.create(first_name="Dan", last_name="Director"))
        Cast.objects.create(production=cls.new, character_name="Hamlet", actor=Person.objects.create(first_name="Ann", last_name="Actor"))

    def test_archive_is_public_lists_radio_plays_latest_first(self):
        response = self.client.get(reverse("radio-archive"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "A Stage Play")
        titles = [play.title for play in response.context["plays"]]
        self.assertEqual(titles, ["New Play", "Old Play", "Undated Play"])
        self.assertContains(response, "images/test-cover.jpg")

    def test_each_archive_entry_shows_its_broadcast_month_and_year(self):
        response = self.client.get(reverse("radio-archive"))
        self.assertContains(response, (timezone.now() - timedelta(days=100)).strftime("%B %Y"))
        self.assertContains(response, (timezone.now() - timedelta(days=1)).strftime("%B %Y"))

    def test_plays_still_to_be_broadcast_are_coming_soon_and_not_in_the_archive(self):
        soon = Production.objects.create(title="Soon Play", published=True)
        soon.set_broadcast(timezone.now() + timedelta(days=10))
        response = self.client.get(reverse("radio-archive"))
        self.assertEqual([production.title for production in response.context["coming_soon"]], ["Soon Play"])
        self.assertEqual([play.title for play in response.context["plays"]], ["New Play", "Old Play", "Undated Play"])
        html = response.content.decode()
        self.assertIn("Radio plays</h1>", html)
        self.assertLess(html.index("Radio plays</h1>"), html.index(">Coming soon</h2>"))
        self.assertLess(html.index('type="search"') - html.index(">Coming soon</h2>"), 400)  # the search is on the Coming soon line
        self.assertLess(html.index('type="search"'), html.index("Soon Play"))
        self.assertLess(html.index("Soon Play"), html.index('>Radio archive</h2>'))
        self.assertEqual(html.count('type="search"'), 1)
        self.assertLess(html.index("Soon Play"), html.index("New Play"))

    def test_coming_soon_plays_are_tiles_like_the_archive_with_the_full_broadcast_date_soonest_first(self):
        later = Production.objects.create(title="Later Play", published=True)
        later_date = timezone.now() + timedelta(days=40)
        later.set_broadcast(later_date)
        soon = Production.objects.create(title="Soon Play", published=True)
        soon_date = timezone.now() + timedelta(days=10)
        soon.set_broadcast(soon_date)
        response = self.client.get(reverse("radio-archive"))
        self.assertEqual([play.title for play in response.context["coming_soon"]], ["Soon Play", "Later Play"])
        html = response.content.decode()
        self.assertNotIn("Broadcast on", html)  # not the diary cards
        coming = html[html.index(">Coming soon</h2>"):html.index(">Radio archive</h2>")]
        self.assertEqual(coming.count("data-radio-tile"), 2)  # the archive's tiles
        self.assertIn(soon_date.strftime("%A ") + str(soon_date.day) + soon_date.strftime(" %B %Y"), coming)
        self.assertIn(later_date.strftime("%A ") + str(later_date.day) + later_date.strftime(" %B %Y"), coming)
        archive = html[html.index(">Radio archive</h2>"):]
        self.assertNotIn(soon_date.strftime("%A "), archive)  # the archive keeps month and year only

    def test_no_coming_soon_heading_when_nothing_is_coming(self):
        response = self.client.get(reverse("radio-archive"))
        self.assertEqual(response.context["coming_soon"], [])
        self.assertNotContains(response, "Coming soon")

    def test_search_matches_title_strap_line_and_names(self):
        def found(q):
            return [play.title for play in self.client.get(reverse("radio-archive"), {"q": q}).context["plays"]]

        self.assertEqual(found("new"), ["New Play"])
        self.assertEqual(found("wendy writer"), ["New Play"])  # every word must match, here the writer
        self.assertEqual(found("hamlet"), [])  # character names aren't searched, actors' names are
        self.assertEqual(found("ann"), ["New Play"])
        self.assertEqual(found("zzz"), [])
        self.assertContains(self.client.get(reverse("radio-archive"), {"q": "zzz"}), 'No radio plays match "zzz"')
        self.assertEqual(len(found("")), 3)

    def test_a_play_links_to_its_production_page(self):
        self.assertContains(self.client.get(reverse("radio-archive")), reverse("public-production", args=[self.new.pk]))

    def test_the_old_radio_archive_address_redirects_to_the_production_page(self):
        response = self.client.get(f"/radio-archive/{self.new.pk}/")
        self.assertRedirects(response, reverse("public-production", args=[self.new.pk]), status_code=301)

    def test_production_page_shows_image_team_and_cast(self):
        response = self.client.get(reverse("public-production", args=[self.new.pk]))
        self.assertEqual(response.status_code, 200)
        for text in ("images/test-cover.jpg", "Wendy Writer", "Dan Director", "Hamlet", "Ann Actor"):
            self.assertContains(response, text)

    def test_a_play_with_no_broadcast_date_hides_its_cast_and_awaits_a_date(self):
        Cast.objects.create(production=self.undated, character_name="Ophelia", actor=Person.objects.create(first_name="Bea", last_name="Actor"))
        response = self.client.get(reverse("public-production", args=[self.undated.pk]))
        self.assertContains(response, "Awaiting broadcast date")
        self.assertNotContains(response, "Ophelia")
        self.assertNotContains(self.client.get(reverse("public-production", args=[self.new.pk])), "Awaiting broadcast date")

    def test_the_cast_is_sorted_by_actor_first_name_with_unplayed_parts_last(self):
        Cast.objects.create(production=self.new, character_name="Unfilled", actor=None)
        Cast.objects.create(production=self.new, character_name="Ghost", actor=Person.objects.create(first_name="Zed", last_name="Aaa"))
        Cast.objects.create(production=self.new, character_name="Maid", actor=Person.objects.create(first_name="bea", last_name="Zzz"))
        response = self.client.get(reverse("public-production", args=[self.new.pk]))
        self.assertEqual([part.character_name for part in response.context["cast"]], ["Hamlet", "Maid", "Ghost", "Unfilled"])

    def test_play_without_image_still_renders(self):
        self.assertEqual(self.client.get(reverse("public-production", args=[self.old.pk])).status_code, 200)

    def test_watch_now_button_only_when_there_is_a_video_link(self):
        from backstage.models import VideoLink

        url = reverse("public-production", args=[self.new.pk])
        self.assertNotContains(self.client.get(url), "Watch now")
        VideoLink.objects.create(production=self.new, url="https://www.youtube.com/watch?v=abc")
        response = self.client.get(url)
        self.assertContains(response, "Watch now")
        self.assertContains(response, 'href="https://www.youtube.com/watch?v=abc"')

    def test_a_sound_file_listen_url_shows_a_media_player_on_the_page(self):
        from backstage.models import Event

        url = reverse("public-production", args=[self.new.pk])
        event = Event.objects.create(event_type="broadcast", listen_url="https://example.com/play.mp3")
        event.productions.add(self.new)
        response = self.client.get(url)
        self.assertContains(response, f'<audio id="listen-player-{self.new.pk}" controls preload="none" src="https://example.com/play.mp3"')
        html = response.content.decode()
        self.assertNotContains(response, "Listen now")  # the player is all there is: no button
        self.assertLess(html.index("<img"), html.index("<audio"))  # straight under the image
        self.assertIn("Broadcast on", html)
        self.assertLess(html.index("<audio"), html.index("Broadcast on"))
        event.listen_url = "https://example.com/listen-now#page"  # a web page can't be played here: it stays a link
        event.save()
        response = self.client.get(url)
        self.assertContains(response, "Listen now")
        self.assertNotContains(response, "<audio")

    def test_listen_now_button_only_when_there_is_a_listen_url(self):
        url = reverse("public-production", args=[self.new.pk])
        self.assertNotContains(self.client.get(url), "Listen now")
        from backstage.models import Event

        event = Event.objects.create(event_type="broadcast", listen_url="https://example.com/listen")
        event.productions.add(self.new)
        response = self.client.get(url)
        self.assertContains(response, "Listen now")
        self.assertContains(response, 'href="https://example.com/listen"')
        self.new.published = False  # an unpublished production has no public page, so no address is offered
        self.new.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.new.public_listen_url, "")

    def test_the_radio_plays_menu_item_is_highlighted_on_a_radio_plays_page(self):
        response = self.client.get(reverse("public-production", args=[self.new.pk]))
        self.assertContains(response, f'<a href="{reverse("radio-archive")}" class="menu-active">Radio plays</a>', count=2)
        response = self.client.get(reverse("public-production", args=[self.stage.pk]))
        self.assertNotContains(response, 'class="menu-active">Radio plays')


class PublicNavTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from home.models import WebPage

        # The home view shows the page with the slug "home".
        WebPage.objects.create(title="Home", slug="home")

    def test_public_pages_have_the_public_navbar(self):
        for name in ("home", "auditions", "public-actors", "radio-archive"):
            response = self.client.get(reverse(name))
            for link in (reverse("home"), reverse("auditions"), reverse("public-actors")):
                self.assertContains(response, f'href="{link}"', msg_prefix=name)
            # None of the backstage links.
            self.assertNotContains(response, reverse("production-list"), msg_prefix=name)
            self.assertNotContains(response, reverse("page-list"), msg_prefix=name)

    def test_current_page_is_highlighted(self):
        response = self.client.get(reverse("auditions"))
        self.assertContains(response, f'<a href="{reverse("auditions")}" class="menu-active">', count=2)

    def test_backstage_pages_keep_the_backstage_navbar(self):
        from accounts.models import CustomUser

        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        response = self.client.get(reverse("production-list"))
        self.assertContains(response, f'href="{reverse("page-list")}"')

    def test_backstage_link_only_when_logged_in(self):
        from accounts.models import CustomUser

        self.assertNotContains(self.client.get(reverse("home")), ">Backstage<")
        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        response = self.client.get(reverse("home"))
        # At the right of the bar on wide screens, and in the phone menu.
        self.assertContains(response, f'<a href="{reverse("production-list")}" class="btn btn-ghost hidden sm:inline-flex">Backstage</a>', count=1)
        self.assertContains(response, f'<a href="{reverse("production-list")}">Backstage</a>', count=1)

    def test_radio_plays_link_is_highlighted_on_the_archive(self):
        response = self.client.get(reverse("radio-archive"))
        self.assertContains(response, f'<a href="{reverse("radio-archive")}" class="menu-active">Radio plays</a>', count=2)
        self.assertContains(self.client.get(reverse("home")), f'<a href="{reverse("radio-archive")}">Radio plays</a>', count=2)


class ColourSwatchTests(TestCase):
    def test_colour_fields_get_swatches(self):
        from accounts.models import CustomUser
        from home.models import WebPage

        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        page = WebPage.objects.create(title="About", slug="about")
        for url, fields in (
            (reverse("page-create"), 1),
            (reverse("page-edit", args=[page.pk]), 1),
            (reverse("block-create", args=[page.pk]), 6),  # background, gradient, text, title, title background and card background colours
        ):
            response = self.client.get(url)
            # One attribute per colour field, plus the script's own selector.
            self.assertContains(response, "data-swatches", count=fields + 1, msg_prefix=url)
            self.assertContains(response, "Sky Aqua", msg_prefix=url)


class StylesheetVersionTests(TestCase):
    def test_the_stylesheet_address_changes_when_the_file_does(self):
        import re

        from home.models import WebPage

        WebPage.objects.create(title="Home", slug="home")
        match = re.search(r'output\.css\?v=(\d+)"', self.client.get(reverse("home")).content.decode())
        self.assertIsNotNone(match)
        self.assertGreater(int(match.group(1)), 0)  # the file's modification time


class ColumnsBlockTests(TestCase):
    PASSWORD = "a-Long-pa55word!"

    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from home.models import WebPage

        cls.user = backstage_user("member", "member@example.com", cls.PASSWORD)
        cls.page = WebPage.objects.create(title="About", slug="about")
        # Only the file names are stored: nothing is written to the media folder.
        cls.images = [Image.objects.create(description=f"Pic {n}", image=f"images/test-col-{n}.jpg") for n in range(1, 5)]

    def setUp(self):
        self.client.force_login(self.user)

    def post(self, block_type, columns, name="Cols", **extra):
        """Post the new block form: `columns` is a list of (image, text, url), up to four."""
        data = {
            "name": name, "block_type": block_type, "title": "Our team", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "background_colour": "", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "0", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        for index in range(4):
            image, text, url = columns[index] if index < len(columns) else (None, "", "")
            data[f"col-{index}-image"] = image.pk if image else ""
            data[f"col-{index}-text"] = text
            data[f"col-{index}-url"] = url
        data.update(extra)
        return self.client.post(reverse("block-create", args=[self.page.pk]), data)

    def test_the_form_has_room_for_four_columns(self):
        response = self.client.get(reverse("block-create", args=[self.page.pk]))
        self.assertEqual(len(response.context["formset"].forms), 4)
        for number in (1, 2, 3, 4):
            self.assertContains(response, f"<span data-column-number>{number}</span>")

    def test_create_a_two_column_block(self):
        from home.models import Block

        response = self.post("columns_2", [(self.images[0], "<p>One</p>", ""), (self.images[1], "<p>Two</p>", "/page/two/")])
        self.assertEqual(response.status_code, 302)
        block = Block.objects.get(name="Cols")
        self.assertEqual(block.column_count, 2)
        self.assertEqual([(c.position, c.text) for c in block.columns.all()], [(0, "<p>One</p>"), (1, "<p>Two</p>")])
        self.assertEqual(block.columns.all()[1].url, "/page/two/")
        self.assertEqual(self.page.pageblock_set.count(), 1)

    def test_each_column_the_type_needs_must_have_something_in_it(self):
        from home.models import Block

        # A three column block with only two columns filled in.
        response = self.post("columns_3", [(self.images[0], "<p>One</p>", ""), (None, "<p>Two</p>", "")])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This column needs an image, a title or some text.")
        self.assertFalse(Block.objects.filter(name="Cols").exists())

    def test_extra_columns_beyond_the_type_are_not_required(self):
        from home.models import Block

        response = self.post("columns_2", [(self.images[0], "", ""), (None, "<p>Two</p>", "")])
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Block.objects.get(name="Cols").columns.count(), 2)

    def test_blocks_of_other_types_ignore_the_columns(self):
        from home.models import Block

        response = self.post("text", [(self.images[0], "<p>Stray</p>", "")], text="<p>Hello</p>")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Block.objects.get(name="Cols").columns.count(), 0)

    def test_a_bad_link_is_rejected(self):
        response = self.post("columns_2", [(self.images[0], "x", "javascript:alert(1)"), (self.images[1], "y", "")])
        self.assertEqual(response.status_code, 200)

    def test_show_two_three_and_four_columns(self):
        from home.models import Block, BlockColumn

        classes = {"columns_2": "md:grid-cols-2", "columns_3": "md:grid-cols-3", "columns_4": "lg:grid-cols-4"}
        for block_type, count in (("columns_2", 2), ("columns_3", 3), ("columns_4", 4)):
            block = Block.objects.create(name=block_type, block_type=block_type, title="Heading")
            for index in range(4):  # one more than any type shows, or the maximum
                BlockColumn.objects.create(block=block, position=index, image=self.images[index], text=f"<p>Text {index + 1}</p>")
            html = render_to_string(block.template, {"block": block})
            self.assertIn(classes[block_type], html)
            self.assertEqual(html.count("<img"), count)
            for index in range(4):
                self.assertEqual(f"Text {index + 1}" in html, index < count, (block_type, index))
            self.assertIn("Heading", html)

    def test_columns_stack_on_phones(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Stack", block_type="columns_3")
        for index in range(3):
            BlockColumn.objects.create(block=block, position=index, text=f"<p>{index}</p>")
        html = render_to_string(block.template, {"block": block})
        # The columns are side by side only from the md breakpoint up: there is no unprefixed grid-cols class.
        self.assertIn("md:grid-cols-3", html)
        self.assertNotRegex(html, r"(?<![:\w-])grid-cols-\d")

    def test_the_image_link_is_used(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Linked", block_type="columns_2")
        BlockColumn.objects.create(block=block, position=0, image=self.images[0], url="https://example.com/a")
        BlockColumn.objects.create(block=block, position=1, image=self.images[1])
        html = render_to_string(block.template, {"block": block})
        self.assertEqual(html.count('href="https://example.com/a"'), 1)

    def test_edit_keeps_columns_in_order_and_removes_emptied_ones(self):
        from home.models import Block

        self.post("columns_3", [(self.images[0], "<p>A</p>", ""), (self.images[1], "<p>B</p>", ""), (self.images[2], "<p>C</p>", "")])
        block = Block.objects.get(name="Cols")
        columns = list(block.columns.all())
        data = {
            "name": "Cols", "block_type": "columns_2", "title": "Our team", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "background_colour": "", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "3", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        for index, column in enumerate(columns):
            data[f"col-{index}-id"] = column.pk
            data[f"col-{index}-block"] = block.pk
            data[f"col-{index}-image"] = column.image_id
            data[f"col-{index}-text"] = f"<p>{'ABC'[index]}2</p>" if index < 2 else ""  # the third is emptied...
            data[f"col-{index}-url"] = ""
        data["col-2-image"] = ""  # ...completely
        data["col-3-image"], data["col-3-text"], data["col-3-url"] = "", "", ""
        response = self.client.post(reverse("block-edit", args=[self.page.pk, block.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([c.text for c in block.columns.all()], ["<p>A2</p>", "<p>B2</p>"])
        self.assertEqual(block.columns.count(), 2)

    def test_columns_are_saved_in_the_order_they_were_moved_to(self):
        from home.models import Block

        # The second column is moved to the left: its order is 0 and the first one's is 1.
        self.post("columns_3", [(self.images[0], "<p>A</p>", ""), (self.images[1], "<p>B</p>", ""), (self.images[2], "<p>C</p>", "")],
                  **{"col-0-order": "1", "col-1-order": "0", "col-2-order": "2"})
        block = Block.objects.get(name="Cols")
        self.assertEqual([c.text for c in block.columns.all()], ["<p>B</p>", "<p>A</p>", "<p>C</p>"])
        self.assertEqual([c.position for c in block.columns.all()], [0, 1, 2])

    def test_moving_a_column_right_when_editing(self):
        from home.models import Block

        self.post("columns_3", [(self.images[0], "<p>A</p>", ""), (self.images[1], "<p>B</p>", ""), (self.images[2], "<p>C</p>", "")])
        block = Block.objects.get(name="Cols")
        columns = list(block.columns.all())
        data = {
            "name": "Cols", "block_type": "columns_3", "title": "Our team", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "background_colour": "", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "3", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
            "col-3-image": "", "col-3-text": "", "col-3-url": "", "col-3-order": "3",
        }
        for index, column in enumerate(columns):
            data[f"col-{index}-id"] = column.pk
            data[f"col-{index}-block"] = block.pk
            data[f"col-{index}-image"] = column.image_id
            data[f"col-{index}-text"] = column.text
            data[f"col-{index}-url"] = ""
        data.update({"col-0-order": "1", "col-1-order": "2", "col-2-order": "0"})  # C, A, B
        response = self.client.post(reverse("block-edit", args=[self.page.pk, block.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([c.text for c in block.columns.all()], ["<p>C</p>", "<p>A</p>", "<p>B</p>"])
        # The same columns, so the images moved with their text.
        self.assertEqual([c.image_id for c in block.columns.all()], [self.images[2].pk, self.images[0].pk, self.images[1].pk])

    def test_the_order_decides_which_columns_must_be_filled_in(self):
        # A three column block where the empty column is moved to the fourth place: only the first three count.
        response = self.post("columns_3", [(None, "", ""), (self.images[1], "<p>B</p>", ""), (self.images[2], "<p>C</p>", ""), (self.images[3], "<p>D</p>", "")],
                             **{"col-0-order": "3", "col-1-order": "0", "col-2-order": "1", "col-3-order": "2"})
        self.assertEqual(response.status_code, 302)

    def test_without_an_order_the_columns_keep_the_order_they_came_in(self):
        from home.models import Block

        self.post("columns_2", [(self.images[0], "<p>A</p>", ""), (self.images[1], "<p>B</p>", "")])
        self.assertEqual([c.text for c in Block.objects.get(name="Cols").columns.all()], ["<p>A</p>", "<p>B</p>"])

    def test_the_form_has_move_buttons_and_an_order_for_each_column(self):
        html = self.client.get(reverse("block-create", args=[self.page.pk])).content.decode()
        self.assertEqual(html.count("data-column-card>"), 4)
        self.assertEqual(html.count('data-move="-1" aria-label'), 4)
        self.assertEqual(html.count('data-move="1" aria-label'), 4)
        for index in range(4):
            self.assertRegex(html, rf'name="col-{index}-order" value="{index}"')

    def test_the_edit_form_shows_the_saved_columns(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Saved", block_type="columns_2")
        BlockColumn.objects.create(block=block, position=0, text="<p>First column</p>")
        response = self.client.get(reverse("block-edit", args=[self.page.pk, block.pk]))
        self.assertContains(response, "First column")
        self.assertEqual(len(response.context["formset"].forms), 4)

    def test_page_shows_a_columns_block(self):
        from home.models import Block, BlockColumn, WebPage

        home = WebPage.objects.create(title="Home", slug="home")
        block = Block.objects.create(name="C", block_type="columns_2", title="Meet us")
        BlockColumn.objects.create(block=block, position=0, text="<p>Left</p>")
        BlockColumn.objects.create(block=block, position=1, text="<p>Right</p>")
        self.page.add_block(block)
        response = self.client.get(reverse("webpage", args=["about"]))
        self.assertContains(response, "Left")
        self.assertContains(response, "Right")

    def test_equal_height_draws_each_column_in_a_box(self):
        from home.models import Block, BlockColumn

        for equal in (False, True):
            block = Block.objects.create(name=f"Equal {equal}", block_type="columns_3", equal_height=equal)
            for index, text in enumerate(("<p>Short</p>", "<p>" + "Much longer text. " * 30 + "</p>", "<p>Medium text here</p>")):
                BlockColumn.objects.create(block=block, position=index, text=text)
            html = render_to_string(block.template, {"block": block})
            # One box per column when on, none when off.
            self.assertEqual(html.count("border-current/25"), 3 if equal else 0, equal)
            self.assertEqual(html.count(" h-full "), 3 if equal else 0, equal)

    def test_the_equal_height_option_is_saved_and_only_offered_for_columns(self):
        from home.models import Block

        response = self.post("columns_2", [(self.images[0], "<p>One</p>", ""), (self.images[1], "<p>Two</p>", "")], equal_height="on")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Block.objects.get(name="Cols").equal_height)
        form = self.client.get(reverse("block-create", args=[self.page.pk]))
        self.assertContains(form, "Equal height columns")
        self.assertContains(form, 'data-for="columns_2 columns_3 columns_4"')

    def columns_html(self, **options):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name=f"Sep {options}", block_type="columns_3", title="Heading", **options)
        for index in range(3):
            BlockColumn.objects.create(block=block, position=index, image=self.images[index], text=f"<p>Column {index + 1}</p>")
        return render_to_string(block.template, {"block": block})

    def test_shared_card_is_the_default(self):
        html = self.columns_html()
        self.assertIn("rounded-box p-6 md:p-6", html)  # the one card round all the columns
        self.assertEqual(html.count("bg-base-200"), 0)
        self.assertIn("gap-8", html)

    def test_separate_columns_are_each_their_own_card_with_a_gap(self):
        html = self.columns_html(separate_columns=True)
        self.assertNotIn("md:p-6", html)  # no card round them all
        self.assertEqual(html.count("gap-4 p-6"), 3)  # one padded card each
        self.assertEqual(html.count("bg-base-200"), 3)  # with the theme's card colour...
        self.assertIn("gap-4 md:gap-6", html)  # ...and a gap between
        self.assertIn("items-start", html)  # each as tall as its own content
        self.assertNotIn(" h-full", html)
        for index in (1, 2, 3):
            self.assertIn(f"Column {index}", html)

    def test_separate_columns_use_the_block_colours(self):
        html = self.columns_html(separate_columns=True, background_colour="#112233", text_colour="#ffffff")
        self.assertEqual(html.count("background-color: #112233"), 3)
        self.assertEqual(html.count("color: #ffffff"), 3)
        self.assertEqual(html.count("bg-base-200"), 0)

    def test_separate_columns_can_also_be_equal_height(self):
        html = self.columns_html(separate_columns=True, equal_height=True)
        self.assertEqual(html.count(" h-full"), 3)
        self.assertNotIn("items-start", html)
        self.assertNotIn("border-current/25", html)  # the cards are already visible, so no outline

    def test_the_separate_option_is_saved_and_offered(self):
        from home.models import Block

        response = self.post("columns_2", [(self.images[0], "<p>One</p>", ""), (self.images[1], "<p>Two</p>", "")], separate_columns="on")
        self.assertEqual(response.status_code, 302)
        block = Block.objects.get(name="Cols")
        self.assertTrue(block.separate_columns)
        self.assertFalse(block.equal_height)
        self.assertContains(self.client.get(reverse("block-create", args=[self.page.pk])), "Separate columns")

    def test_no_template_comment_is_printed_on_the_page(self):
        for options in ({}, {"separate_columns": True}, {"equal_height": True}):
            html = self.columns_html(**options)
            self.assertNotIn("{#", html, options)
            self.assertNotIn("#}", html, options)
            self.assertNotIn("A columns block", html, options)

    @staticmethod
    def rounded_images(html):
        """How many of the <img> tags have rounded corners."""
        import re

        return len(re.findall(r"<img[^>]*rounded-box", html))

    def test_flush_images_run_to_the_edge_of_a_separate_card(self):
        html = self.columns_html(separate_columns=True, flush_images=True)
        # The card clips its contents and has no padding of its own...
        self.assertEqual(html.count("gap-0 overflow-hidden"), 3)
        self.assertNotIn("gap-4 p-6", html)
        # ...the text carries the padding instead, and the images are square-cornered.
        self.assertEqual(html.count("prose prose-themed prose-links-violet max-w-none p-6"), 3)
        self.assertEqual(html.count("<img"), 3)
        self.assertEqual(self.rounded_images(html), 0)

    def test_images_keep_their_margin_unless_flush(self):
        html = self.columns_html(separate_columns=True)
        self.assertEqual(self.rounded_images(html), 3)
        self.assertNotIn("overflow-hidden", html)
        self.assertNotIn("max-w-none p-", html)

    def test_flush_images_in_equal_height_boxes(self):
        html = self.columns_html(equal_height=True, flush_images=True)
        self.assertEqual(html.count("border-current/25"), 3)
        self.assertEqual(html.count("gap-0 overflow-hidden"), 3)
        self.assertNotIn("gap-4 p-4", html)  # the box has no padding of its own...
        self.assertEqual(html.count("prose prose-themed prose-links-violet max-w-none p-4"), 3)  # ...the boxes' smaller padding is on the text
        self.assertEqual(self.rounded_images(html), 0)

    def test_flush_has_no_effect_when_the_columns_share_the_block_card(self):
        html = self.columns_html(flush_images=True)
        self.assertNotIn("overflow-hidden", html)
        self.assertEqual(self.rounded_images(html), 3)

    def test_the_flush_option_is_saved_and_offered(self):
        from home.models import Block

        response = self.post("columns_2", [(self.images[0], "<p>One</p>", ""), (self.images[1], "<p>Two</p>", "")], flush_images="on")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Block.objects.get(name="Cols").flush_images)
        self.assertContains(self.client.get(reverse("block-create", args=[self.page.pk])), "Images with no margin")

    def test_each_column_can_have_a_title(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Titled", block_type="columns_2", title="Block heading")
        BlockColumn.objects.create(block=block, position=0, title="First title", image=self.images[0], text="<p>One</p>")
        BlockColumn.objects.create(block=block, position=1, text="<p>Two, with no title</p>")
        html = render_to_string(block.template, {"block": block})
        self.assertEqual(html.count("<h3"), 1)
        self.assertIn("First title", html)
        # The title is at the top, above the image, with the text under the image.
        self.assertLess(html.index("First title"), html.index("<img"))
        self.assertLess(html.index("<img"), html.index("<p>One</p>"))

    def test_a_title_is_escaped(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Esc", block_type="columns_2")
        BlockColumn.objects.create(block=block, position=0, title="<script>alert(1)</script>", text="x")
        self.assertNotIn("<script>alert", render_to_string(block.template, {"block": block}))

    def test_a_column_with_only_a_title_counts_as_filled_in(self):
        from home.models import Block

        response = self.post("columns_2", [(None, "", ""), (None, "", "")], title="x")
        self.assertEqual(response.status_code, 200)  # two empty columns are refused...
        data = {"col-0-title": "Only a title", "col-1-title": "Another"}
        response = self.post("columns_2", [(None, "", ""), (None, "", "")], **data)
        self.assertEqual(response.status_code, 302)  # ...but titles alone are enough
        self.assertEqual([c.title for c in Block.objects.get(name="Cols").columns.all()], ["Only a title", "Another"])

    def test_the_form_offers_a_title_for_each_column(self):
        response = self.client.get(reverse("block-create", args=[self.page.pk]))
        for index in range(4):
            self.assertContains(response, f'name="col-{index}-title"')

    def test_flush_title_and_text_are_padded_together(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Flush titled", block_type="columns_2", separate_columns=True, flush_images=True)
        BlockColumn.objects.create(block=block, position=0, title="T", image=self.images[0], text="<p>x</p>")
        html = render_to_string(block.template, {"block": block})
        self.assertEqual(html.count(" p-6"), 1)  # the card has none: the text is padded round the flush image...
        self.assertEqual(html.count(" p-4"), 1)  # ...and the title, with less padding
        self.assertLess(html.index("<h3"), html.index("<img"))  # the title is above the image, which still touches the card's edges


class MatchImageHeightsTests(TestCase):
    """Images in columns can all be made the height of the shortest one."""

    SIZES = [(400, 300), (300, 300), (200, 400)]  # width x height: the first is the shortest for its width

    def setUp(self):
        import tempfile

        from django.test import override_settings

        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        override = override_settings(MEDIA_ROOT=self.media.name)
        override.enable()
        self.addCleanup(override.disable)

    def make_image(self, width, height):
        """An image in the library with a real (tiny, temporary) file of this size."""
        from io import BytesIO

        from django.core.files.base import ContentFile
        from PIL import Image as PILImage

        buffer = BytesIO()
        PILImage.new("RGB", (width, height), "white").save(buffer, "PNG")
        image = Image(description=f"{width}x{height}")
        image.image.save(f"test-{width}x{height}.png", ContentFile(buffer.getvalue()), save=True)
        return image

    def block(self, sizes=None, **options):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name=f"Match {options} {sizes}", block_type="columns_3", **options)
        for index, (width, height) in enumerate(sizes or self.SIZES):
            BlockColumn.objects.create(block=block, position=index, image=self.make_image(width, height), text=f"<p>{index}</p>")
        return block

    def test_the_shortest_image_sets_the_ratio(self):
        self.assertEqual(self.block(match_image_heights=True).image_ratio, "400 / 300")

    def test_it_is_the_shortest_for_the_width_not_the_smallest_file(self):
        # A big photo that is wide and short is shorter, at the same width, than a small square.
        self.assertEqual(self.block([(1000, 500), (100, 100)], match_image_heights=True).image_ratio, "1000 / 500")

    def test_off_by_default(self):
        block = self.block()
        self.assertEqual(block.image_ratio, "")
        html = render_to_string(block.template, {"block": block})
        self.assertNotIn("aspect-ratio", html)
        self.assertNotIn("object-cover", html)
        self.assertEqual(html.count("h-auto"), 3)

    def test_every_image_gets_the_same_ratio(self):
        block = self.block(match_image_heights=True)
        html = render_to_string(block.template, {"block": block})
        self.assertEqual(html.count("aspect-ratio: 400 / 300"), 3)
        self.assertEqual(html.count("object-cover"), 3)  # the taller images are cropped, not squashed
        self.assertNotIn("h-auto", html)

    def test_only_the_columns_shown_count(self):
        from home.models import Block, BlockColumn

        # A two column block with a very short image in a hidden third column.
        block = Block.objects.create(name="Hidden", block_type="columns_2", match_image_heights=True)
        for index, (width, height) in enumerate([(300, 300), (300, 300), (1000, 100)]):
            BlockColumn.objects.create(block=block, position=index, image=self.make_image(width, height))
        self.assertEqual(block.image_ratio, "300 / 300")

    def test_a_missing_or_unreadable_image_file_is_skipped(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Broken", block_type="columns_2", match_image_heights=True)
        BlockColumn.objects.create(block=block, position=0, image=Image.objects.create(description="gone", image="images/not-there.png"))
        BlockColumn.objects.create(block=block, position=1, image=self.make_image(200, 100))
        self.assertEqual(block.image_ratio, "200 / 100")
        BlockColumn.objects.filter(block=block, position=1).delete()
        self.assertEqual(block.image_ratio, "")  # nothing readable: no ratio, so the page still shows

    def test_it_works_with_separate_flush_and_equal_height_cards(self):
        block = self.block(match_image_heights=True, separate_columns=True, flush_images=True, equal_height=True)
        html = render_to_string(block.template, {"block": block})
        self.assertEqual(html.count("aspect-ratio: 400 / 300"), 3)
        self.assertEqual(html.count("<img"), 3)


class AuditionsBlockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from backstage.models import Event, EventDateTime, Venue
        from home.models import Block, WebPage

        now = timezone.now()
        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        venue = Venue.objects.create(name="Esher Theatre")

        def audition(title, *days, event_type=Event.EventType.AUDITION, image=True):
            production = Production.objects.create(title=title)
            event = Event.objects.create(event_type=event_type, venue=venue)
            event.productions.add(production)
            for day in days:
                EventDateTime.objects.create(event=event, datetime=now + timedelta(days=day))
            if image:
                ProductionImage.objects.create(
                    production=production, is_default=True,
                    image=Image.objects.create(description=title, image=f"images/test-{title.replace(' ', '-')}.jpg"),
                )
            return production

        cls.later = audition("Later Play", 40)
        cls.soon = audition("Soon Play", 10, 12)
        cls.two_events = audition("Past And Future", -5, 20)
        cls.past = audition("Past Play", -3)
        cls.performance = audition("Performance Only", 15, event_type=Event.EventType.PERFORMANCE)
        cls.no_image = audition("No Image Play", 30, image=False)
        cls.block = Block.objects.create(
            name="Auditions", block_type="auditions", title="Join us", subtitle="Come along", text="<p>All welcome.</p>",
        )
        cls.page = WebPage.objects.create(title="Take part", slug="take-part")
        cls.page.add_block(cls.block)

    def test_only_productions_with_an_audition_still_to_come_in_date_order(self):
        from home.auditions import upcoming_auditions

        titles = [production.title for production in upcoming_auditions()]
        self.assertEqual(titles, ["Soon Play", "Past And Future", "No Image Play", "Later Play"])

    def test_each_production_has_its_upcoming_dates_only(self):
        from home.auditions import upcoming_auditions

        dates = {p.title: p.audition_dates for p in upcoming_auditions()}
        self.assertEqual(len(dates["Soon Play"]), 2)
        self.assertEqual(len(dates["Past And Future"]), 1)  # the past one is left out
        self.assertEqual(dates["Soon Play"][0].event.venue.name, "Esher Theatre")
        self.assertTrue(dates["Soon Play"][0].datetime < dates["Soon Play"][1].datetime)

    def test_the_block_shows_title_subtitle_text_and_the_productions(self):
        html = render_to_string(self.block.template, {"block": self.block})
        for text in ("Join us", "Come along", "All welcome.", "Soon Play", "Later Play", "No Image Play"):
            self.assertIn(text, html)
        for text in ("Past Play", "Performance Only"):
            self.assertNotIn(text, html)

    def test_each_has_a_small_image_then_the_title_then_the_dates_which_link_to_its_page(self):
        html = render_to_string(self.block.template, {"block": self.block})
        item = html[html.index("Soon Play</a></h3>") - 600:html.index("Past And Future")]
        self.assertLess(item.index("<img"), item.index("Soon Play</a></h3>"))
        self.assertLess(item.index('href="'), item.index("<img"))  # the image sits inside its own link
        self.assertLess(item.index("Soon Play</a></h3>"), item.rindex('href="'))  # the date links come after the title
        self.assertEqual(html.count(f'href="/auditions/{self.soon.pk}/"'), 4)  # its image, its title, and one for each of its two dates
        self.assertEqual(html.count(f'href="/auditions/{self.later.pk}/"'), 3)  # its image, its title and its date
        self.assertIn("max-h-40", html)  # a reduced size image

    def test_the_card_background_colours_each_audition_else_the_usual_navy(self):
        from django.template.loader import render_to_string

        self.assertIn("bg-[#050b2a]", render_to_string(self.block.template, {"block": self.block}))
        self.block.card_background = "#123456"
        html = render_to_string(self.block.template, {"block": self.block})
        self.assertIn('style="background-color: #123456;"', html)
        self.assertNotIn("bg-[#050b2a]", html)

    def test_each_audition_is_a_card_of_three_columns(self):
        import re

        html = render_to_string(self.block.template, {"block": self.block})
        cards = re.findall(r'<li class="relative grid[^"]*">', html)
        self.assertEqual(len(cards), 4)  # one card for each production
        for card in cards:
            self.assertIn("md:grid-cols-[2fr_3fr_3fr]", card)  # three columns side by side (the dates narrower)
            self.assertIn("bg-[#050b2a]", card)  # ...in a card...
            self.assertNotRegex(card, r"(?<![:\w-])grid-cols-\d")  # ...which stack on a phone
        # Column 1 is the dates, column 2 the image, column 3 the title.
        card = html[html.index("<li class=\"relative grid"):html.index("Past And Future")]
        self.assertLess(card.index("<ul"), card.index("<img"))
        self.assertLess(card.index("<img"), card.index("Soon Play</a></h3>"))
        self.assertEqual(card.count("<h3"), 1)

    def test_a_card_with_no_image_keeps_its_first_column(self):
        html = render_to_string(self.block.template, {"block": self.block})
        card = html[html.index("No Image Play</a></h3>") - 400:html.index("No Image Play</a></h3>")]
        self.assertNotIn("<img", card)
        self.assertIn("<div>", card)  # an empty first column, so the title stays in the middle

    def test_a_production_with_no_image_still_shows(self):
        html = render_to_string(self.block.template, {"block": self.block})
        self.assertEqual(html.count("<img"), 3)  # three of the four have an image
        self.assertIn("No Image Play", html)

    def test_with_no_live_auditions_the_block_shows_nothing(self):
        from backstage.models import EventDateTime

        EventDateTime.objects.all().delete()
        html = render_to_string(self.block.template, {"block": self.block})
        self.assertEqual(html.strip(), "")  # not even its title, subtitle or text

    def test_with_only_past_auditions_the_block_shows_nothing(self):
        from backstage.models import EventDateTime

        EventDateTime.objects.update(datetime=timezone.now() - timedelta(days=1))
        self.assertEqual(render_to_string(self.block.template, {"block": self.block}).strip(), "")

    def test_a_page_whose_only_block_has_no_auditions_shows_none_of_it(self):
        from backstage.models import EventDateTime

        EventDateTime.objects.all().delete()
        response = self.client.get(reverse("webpage", args=["take-part"]))
        self.assertEqual(response.status_code, 200)
        for text in ("Join us", "Come along", "All welcome.", "no auditions"):
            self.assertNotContains(response, text)

    def test_the_block_is_on_the_page_and_the_page_is_public(self):
        response = self.client.get(reverse("webpage", args=["take-part"]))
        self.assertContains(response, "Soon Play")

    def test_audition_detail_page(self):
        response = self.client.get(reverse("audition-detail", args=[self.soon.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Soon Play")
        self.assertContains(response, "Esher Theatre")
        self.assertNotContains(response, "Later Play")  # just this production
        self.assertContains(response, "All auditions")

    def test_stage_shows_come_before_radio_plays_each_soonest_first(self):
        from home.auditions import upcoming_auditions

        Production.objects.filter(pk=self.later.pk).update(type=Production.ProductionType.STAGE)  # 40 days away
        Production.objects.filter(pk=self.no_image.pk).update(type=Production.ProductionType.STAGE)  # 30 days away
        titles = [production.title for production in upcoming_auditions()]
        self.assertEqual(titles[:2], ["No Image Play", "Later Play"])  # stage shows, soonest first
        self.assertEqual(titles[2:], ["Soon Play", "Past And Future"])  # then radio plays, soonest first

    def test_both_auditions_pages_list_stage_shows_first(self):
        Production.objects.filter(pk=self.later.pk).update(type=Production.ProductionType.STAGE)
        self.client.force_login(self.user)
        for name in ("auditions", "backstage-auditions"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertLess(html.index("Later Play"), html.index("Soon Play"), name)

    def test_the_audition_events_description_comes_before_the_blocks_text(self):
        from backstage.models import Event
        from home.models import Block

        Block.objects.create(name="Audition", block_type="text", text="<p>We are looking for four actors.</p>")
        Event.objects.filter(productions=self.soon).update(description="Bring a short\nreading.")
        html = self.client.get(reverse("audition-detail", args=[self.soon.pk])).content.decode()
        self.assertEqual(html.count("Bring a short"), 1)  # two dates, one event: said once
        self.assertIn("Bring a short<br>reading.", html)
        self.assertLess(html.index("Bring a short"), html.index("We are looking for four actors."))

    def test_an_event_with_no_description_adds_nothing(self):
        from home.auditions import audition_view, upcoming_auditions

        self.assertEqual(audition_view(upcoming_auditions(self.soon.pk)[0])["descriptions"], [])

    def test_a_venue_with_an_address_is_a_link_to_a_popup_with_it(self):
        from backstage.models import Venue

        Venue.objects.filter(name="Esher Theatre").update(address="High Street\nEsher")
        html = self.client.get(reverse("audition-detail", args=[self.soon.pk])).content.decode()
        self.assertEqual(html.count('<dialog id="venue-'), 2)  # one for each of its two dates
        self.assertIn("High Street<br>Esher", html)
        self.assertIn(f"getElementById('venue-{self.soon.pk}-1').showModal()", html)

    def test_a_venue_with_no_address_is_just_its_name(self):
        html = self.client.get(reverse("audition-detail", args=[self.soon.pk])).content.decode()
        self.assertNotIn('<dialog id="venue-', html)
        self.assertIn("Esher Theatre", html)

    def test_audition_detail_is_404_when_there_is_no_audition_to_come(self):
        for production in (self.past, self.performance, Production.objects.create(title="Nothing")):
            self.assertEqual(self.client.get(reverse("audition-detail", args=[production.pk])).status_code, 404)

    def test_the_auditions_page_still_lists_every_audition(self):
        response = self.client.get(reverse("auditions"))
        self.assertEqual([view["production"].title for view in response.context["audition_views"]],
                         ["Soon Play", "Past And Future", "No Image Play", "Later Play"])
        self.assertContains(response, "Esher Theatre")

    def test_the_form_offers_the_block_and_keeps_its_text_optional(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("block-create", args=[self.page.pk]))
        self.assertContains(response, 'value="auditions"')
        data = {
            "name": "No text", "block_type": "auditions", "title": "Auditions", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "background_colour": "", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "0", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        self.assertEqual(self.client.post(reverse("block-create", args=[self.page.pk]), data).status_code, 302)

    def test_clicking_the_image_goes_to_the_audition_page_too(self):
        import re

        html = render_to_string(self.block.template, {"block": self.block})
        for production in (self.soon, self.later):
            link = re.search(rf'<a href="/auditions/{production.pk}/"[^>]*>\s*<img[^>]*alt="{production.title}"', html)
            self.assertIsNotNone(link, production.title)  # the image is inside a link to its own audition page
        # A production with no image has no image link, only date links.
        self.assertEqual(html.count(f'href="/auditions/{self.no_image.pk}/"'), 2)

    def test_the_title_is_big_and_the_strap_line_is_under_it(self):
        self.soon.strap_line = "A tale of two halves"
        self.soon.save()
        html = render_to_string(self.block.template, {"block": self.block})
        self.assertIn("text-2xl font-bold md:text-3xl", html)  # bigger than before (it was text-xl)
        self.assertLess(html.index("Soon Play</a></h3>"), html.index("A tale of two halves"))
        self.assertLess(html.index("A tale of two halves"), html.index("Past And Future</a></h3>"))
        self.assertEqual(html.count("<p class=\"mt-1 text-lg italic"), 1)  # only productions that have one

    def test_only_the_date_is_shown_not_the_time(self):
        import re

        from home.auditions import upcoming_auditions

        html = render_to_string(self.block.template, {"block": self.block})
        links = re.findall(r'<a href="/auditions/\d+/" class="relative z-10 link link-hover">([^<]+)</a>', html)
        # One link for each day: Soon Play has two, and Past And Future, No Image and Later have one each.
        self.assertEqual(len(links), 5)
        for text in links:
            self.assertRegex(text, r"^[A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2} \d{4}$")  # "Mon 12 Oct 2026"
            self.assertNotRegex(text, r"\d:\d\d|[ap]\.m\.")
        # The first link is the soonest audition's day.
        first_day = upcoming_auditions()[0].audition_days[0]
        self.assertEqual(links[0], first_day.strftime("%a ") + str(first_day.day) + first_day.strftime(" %b %Y"))

    def test_two_audition_times_on_one_day_are_one_date(self):
        from backstage.models import Event, EventDateTime
        from home.auditions import upcoming_auditions

        day = timezone.now() + timedelta(days=60)
        production = Production.objects.create(title="Two Sessions")
        event = Event.objects.create(event_type=Event.EventType.AUDITION)
        event.productions.add(production)
        for hour in (0, 4):  # two sessions on the same day
            EventDateTime.objects.create(event=event, datetime=day.replace(hour=10, minute=0) + timedelta(hours=hour))
        found = next(p for p in upcoming_auditions() if p.title == "Two Sessions")
        self.assertEqual(len(found.audition_dates), 2)
        self.assertEqual(len(found.audition_days), 1)
        html = render_to_string(self.block.template, {"block": self.block})
        self.assertEqual(html.count(f'href="/auditions/{production.pk}/"'), 2)  # its title and one date link (it has no image)


class EmptyTextTests(TestCase):
    """Text that shows nothing (an empty paragraph left by the editor) is treated as no text, and its container is not drawn."""

    EMPTY = ("", "   ", "<p></p>", "<p><br></p>", "<p>&nbsp;</p>", "<p> \xa0 </p><div></div>", "<p><strong></strong></p>")

    def test_what_counts_as_text(self):
        from home.models import html_has_content

        for html in self.EMPTY:
            self.assertFalse(html_has_content(html), repr(html))
        for html in ("<p>Hello</p>", "<p>&amp;</p>", '<p><img src="/x.png"></p>', '<iframe src="https://example.com"></iframe>'):
            self.assertTrue(html_has_content(html), repr(html))

    def test_the_auditions_block_draws_no_text_container_without_text(self):
        from backstage.models import Event, EventDateTime
        from home.models import Block

        production = Production.objects.create(title="Live One")
        event = Event.objects.create(event_type=Event.EventType.AUDITION)
        event.productions.add(production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        for text in self.EMPTY:
            block = Block.objects.create(name=f"Aud {text!r}", block_type="auditions", title="Join us", text=text)
            html = render_to_string(block.template, {"block": block})
            self.assertIn("Live One", html)
            self.assertNotIn("mb-8", html, repr(text))  # the div that holds the text
            self.assertNotIn("prose", html, repr(text))
        block = Block.objects.create(name="Aud with text", block_type="auditions", title="Join us", text="<p>All welcome.</p>")
        html = render_to_string(block.template, {"block": block})
        self.assertIn("mb-8", html)
        self.assertIn("All welcome.", html)

    def test_a_column_draws_no_text_container_without_text(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Cols", block_type="columns_2")
        for index, text in enumerate(("<p></p>", "<p>&nbsp;</p>")):
            BlockColumn.objects.create(block=block, position=index, title=f"Title {index}", text=text)
        html = render_to_string(block.template, {"block": block})
        self.assertIn("Title 0", html)
        self.assertNotIn("prose", html)

    def test_a_column_with_only_empty_text_draws_nothing_under_its_image(self):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Cols", block_type="columns_2")
        BlockColumn.objects.create(block=block, position=0, image=Image.objects.create(description="x", image="images/x.jpg"), text="<p></p>")
        html = render_to_string(block.template, {"block": block})
        self.assertIn("<img", html)
        self.assertNotIn("prose", html)  # no text container under the image

    def test_the_hero_draws_no_text_without_text(self):
        from home.models import Block

        block = Block.objects.create(
            name="Hero", block_type="hero_image", title="Welcome", text="<p></p>",
            image=Image.objects.create(description="x", image="images/x.jpg"),
        )
        html = render_to_string(block.template, {"block": block})
        self.assertIn("Welcome", html)
        self.assertNotIn("prose", html)

    def test_a_text_block_with_only_an_empty_paragraph_is_rejected(self):
        from django.core.exceptions import ValidationError

        from home.models import Block

        block = Block(name="Empty", block_type="text", text="<p></p>")
        with self.assertRaises(ValidationError):
            block.clean()


class ColumnButtonTests(TestCase):
    """A three columns block's column can have a button at the bottom, linking to an anchor, a page or a web address."""

    def render(self, block_type="columns_3", **column):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name="Buttons", block_type=block_type)
        BlockColumn.objects.create(block=block, position=0, title="First", text="<p>Words</p>", **column)
        return render_to_string(block.template, {"block": block})

    def test_the_button_is_a_link_at_the_bottom_of_the_column(self):
        html = self.render(button_text="Book now", button_url="#tickets")
        self.assertIn('<a href="#tickets" class="btn border-violet-950 bg-violet-950 text-white hover:bg-violet-900">Book now</a>', html)
        self.assertLess(html.index("Words"), html.index("Book now"))

    def test_blank_lines_at_the_end_of_the_text_do_not_hold_the_button_away(self):
        from home.models import BlockColumn

        blanks = "\r\n<!--StartFragment--><br><!--EndFragment--><p></p><p><!--EndFragment-->&nbsp;</p>"
        column = BlockColumn(text="<p>One<br>two</p><p></p><p>Three</p>" + blanks)
        self.assertEqual(column.text_before_button, "<p>One<br>two</p><p></p><p>Three</p>")

    def test_there_is_no_button_without_text(self):
        self.assertNotIn("btn", self.render(button_url="#tickets"))
        self.assertNotIn("btn", self.render(button_text="   ", button_url="#tickets"))

    def test_other_columns_blocks_have_no_buttons(self):
        self.assertNotIn("btn", self.render("columns_2", button_text="Book now", button_url="#tickets"))

    def post(self, **column):
        from home.models import WebPage

        self.client.force_login(backstage_user("buttons", "buttons@example.com", "a-Long-pa55word!"))
        page = WebPage.objects.create(title="Buttons", slug="buttons")
        data = {
            "name": "Cols", "block_type": "columns_3", "title": "", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "background_colour": "", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "0", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        for index in range(3):
            data[f"col-{index}-title"] = f"Column {index}"
        data.update({f"col-0-{name}": value for name, value in column.items()})
        return self.client.post(reverse("block-create", args=[page.pk]), data)

    def test_the_button_is_saved_with_an_anchor_path_or_web_address(self):
        from home.models import BlockColumn

        self.assertEqual(self.post(button_text="Go", button_url="#tickets").status_code, 302)
        self.assertEqual(BlockColumn.objects.filter(button_text="Go", button_url="#tickets").count(), 1)

    def test_paths_and_web_addresses_are_accepted(self):
        from home.models import button_link

        for link in ("#tickets", "/page/about/", "https://example.com/"):
            button_link(link)  # raises if refused

    def test_button_text_needs_a_link(self):
        response = self.post(button_text="Go", button_url="")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Say where the button goes.")

    def test_a_bad_link_is_refused(self):
        response = self.post(button_text="Go", button_url="javascript:alert(1)")
        self.assertEqual(response.status_code, 200)
        self.assertIn("button_url", response.context["formset"].forms[0].errors)


class ColumnTitleTests(TestCase):
    """A column's title is centred at the top of its card, above the image."""

    def render(self, **options):
        from home.models import Block, BlockColumn

        block = Block.objects.create(name=f"Titles {options}", block_type="columns_2", **options)
        BlockColumn.objects.create(block=block, position=0, title="Top title", image=Image.objects.create(description="a", image="images/a.jpg"), text="<p>Words</p>")
        BlockColumn.objects.create(block=block, position=1, title="   ", image=Image.objects.create(description="b", image="images/b.jpg"), text="<p>More</p>")
        return render_to_string(block.template, {"block": block})

    def test_the_title_is_centred_above_the_image(self):
        html = self.render()
        self.assertIn('<h3 data-column-title class="text-center text-2xl font-bold leading-tight md:text-3xl -mb-2">Top title</h3>', html)
        self.assertLess(html.index("Top title"), html.index("<img"))
        self.assertLess(html.index("<img"), html.index("Words"))

    def test_a_title_of_only_spaces_shows_no_heading(self):
        html = self.render()
        self.assertEqual(html.count("<h3"), 1)  # only the first column's
        self.assertEqual(html.count("<img"), 2)

    def test_it_is_the_first_thing_in_a_separate_card_too(self):
        html = self.render(separate_columns=True)
        card = html[html.index('<div class="flex min-w-0 flex-col'):html.index("Words")]
        self.assertLess(card.index("<h3"), card.index("<img"))

    def test_a_flush_image_still_touches_the_cards_top_when_there_is_no_title(self):
        html = self.render(separate_columns=True, flush_images=True)
        second = html.split('<div class="flex min-w-0 flex-col')[2]  # the second column's card
        self.assertNotIn("<h3", second)  # no heading, so the image is the card's first thing
        self.assertLess(second.index("<img"), second.index("More"))
        # With a title, the heading is padded above the image; the image itself still has no margin.
        self.assertIn('class="text-center text-2xl font-bold leading-tight md:text-3xl p-4"', html)

    def test_has_title(self):
        from home.models import BlockColumn

        self.assertTrue(BlockColumn(title="x").has_title)
        self.assertFalse(BlockColumn(title="  ").has_title)
        self.assertFalse(BlockColumn(title="").has_title)

    def test_the_title_is_larger_with_less_space_round_it(self):
        html = self.render()
        self.assertNotIn("text-xl font-bold", html)  # it was text-xl
        self.assertIn("text-2xl", html)
        self.assertIn("md:text-3xl", html)
        self.assertIn("-mb-2", html)  # the gap under it is pulled in
        flush = self.render(separate_columns=True, flush_images=True)
        self.assertNotIn("font-bold p-6", flush)  # tighter than the text's padding
        self.assertIn("md:text-3xl p-4", flush)
        box = self.render(equal_height=True, flush_images=True)
        self.assertIn("md:text-3xl p-3", box)  # tighter still in the smaller boxes


class HeroFadeInTimeTests(TestCase):
    """A hero image block's fade-in time is its own setting (5 seconds unless changed; 0 for none)."""

    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from home.models import WebPage

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        cls.page = WebPage.objects.create(title="Home", slug="home")
        cls.image = Image.objects.create(description="x", image="images/x.jpg")

    def hero(self, **options):
        from home.models import Block

        return Block.objects.create(name="Hero", block_type="hero_image", title="Welcome", image=self.image, **options)

    def render(self, block):
        return render_to_string(block.template, {"block": block})

    def test_it_is_five_seconds_unless_changed(self):
        block = self.hero()
        self.assertEqual(block.fade_in_seconds, 5)
        self.assertRegex(self.render(block), r"--hero-fade: 5(\.0)?s;")

    def test_the_blocks_own_time_is_used(self):
        self.assertIn("--hero-fade: 2.5s", self.render(self.hero(fade_in_seconds=2.5)))

    def test_zero_means_no_fade(self):
        self.assertRegex(self.render(self.hero(fade_in_seconds=0)), r"--hero-fade: 0(\.0)?s;")

    def test_the_stylesheet_uses_the_blocks_time(self):
        from pathlib import Path

        css = (Path(__file__).resolve().parent.parent / "backstage" / "static" / "css" / "input.css").read_text(encoding="utf-8")
        self.assertIn("animation: hero-fade-in var(--hero-fade, 5s) ease-in both", css)
        self.assertIn("animation: hero-text-fade var(--hero-fade, 5s) ease-in both", css)

    def test_the_time_must_be_from_0_to_30_seconds(self):
        from home.forms import BlockForm

        base = {"name": "Hero", "block_type": "hero_image", "title": "Welcome", "layout": "text_left", "image_size": "medium", "image": self.image.pk}
        for good in ("0", "5", "12.5", "30"):
            self.assertTrue(BlockForm({**base, "fade_in_seconds": good}).is_valid(), good)
        for bad in ("-1", "30.5", "abc"):
            self.assertFalse(BlockForm({**base, "fade_in_seconds": bad}).is_valid(), bad)
        blank = BlockForm({**base, "fade_in_seconds": ""})  # left blank, it is the usual 5 seconds
        self.assertTrue(blank.is_valid())
        self.assertEqual(blank.cleaned_data["fade_in_seconds"], 5)

    def test_the_block_form_asks_for_it_for_hero_blocks_only(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("block-create", args=[self.page.pk])).content.decode()
        self.assertRegex(html, r'(?s)<div data-for="hero_image" class="max-w-xs">.*?name="fade_in_seconds"')
        self.assertIn("Fade-in time (seconds)", html)

    def test_saving_a_hero_block_keeps_the_time(self):
        from home.models import Block

        self.client.force_login(self.user)
        data = {
            "name": "Hero", "block_type": "hero_image", "title": "Welcome", "subtitle": "", "text": "", "layout": "text_left",
            "image_size": "medium", "image": self.image.pk, "background_colour": "", "text_colour": "", "url": "", "fade_in_seconds": "8",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "0", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        self.assertEqual(self.client.post(reverse("block-create", args=[self.page.pk]), data).status_code, 302)
        self.assertEqual(Block.objects.get(name="Hero").fade_in_seconds, 8)


class PromotionBlockTests(TestCase):
    """A promotion block shows the promotion image of the next promoted production."""

    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from home.models import Block, WebPage

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        cls.page = WebPage.objects.create(title="Home", slug="home")
        cls.block = Block.objects.create(name="Promo", block_type="promotion")

    def production(self, title, days=None, event_type="performance", images=(), hours=0, publish="promoted"):
        """A production with an event of that type (promoted, unless told otherwise) `days` from now, and images [(description, type, default)]."""
        from backstage.models import Event, EventDateTime, ProductionImage

        production = Production.objects.create(
            title=title, published=publish in ("promoted", "published"), promoted=publish == "promoted"
        )
        if days is not None:
            event = Event.objects.create(event_type=event_type)
            event.productions.add(production)
            EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=days, hours=hours))
        for description, image_type, default in images:
            image = Image.objects.create(description=description, image=f"images/{description}.jpg", image_type=image_type)
            ProductionImage.objects.create(production=production, image=image, is_default=default)
        return production

    def shown(self, block=None):
        block = block or self.block
        return render_to_string(block.template, {"block": block})

    def test_the_block_type_is_offered_and_has_its_template(self):
        from home.models import Block

        self.assertIn(("promotion", "Promotion"), Block.BlockType.choices)
        self.assertEqual(self.block.template, "home/blocks/promotion.html")

    def test_it_shows_the_promotion_image_of_the_next_promoted_production(self):
        self.production("Later", days=30, images=[("later-poster", "promotion", True)])
        self.production("Sooner", days=5, images=[("sooner-poster", "promotion", True)])
        html = self.shown()
        self.assertIn("sooner-poster.jpg", html)
        self.assertNotIn("later-poster", html)

    def test_a_promoted_production_whose_performances_are_all_past_does_not_count(self):
        self.production("Over", days=-3, images=[("over-poster", "promotion", True)])
        self.production("Coming", days=9, images=[("coming-poster", "promotion", True)])
        html = self.shown()
        self.assertIn("coming-poster.jpg", html)
        self.assertNotIn("over-poster", html)

    def test_only_promoted_productions_count(self):
        self.production("Quiet", days=2, publish="not_published", images=[("quiet-poster", "promotion", True)])
        self.production("Listed", days=3, publish="published", images=[("listed-poster", "promotion", True)])
        self.production("Starring", days=20, images=[("star-poster", "promotion", True)])
        html = self.shown()
        self.assertIn("star-poster.jpg", html)
        self.assertNotIn("quiet-poster", html)
        self.assertNotIn("listed-poster", html)

    def test_a_promoted_production_counts_whatever_its_event_type(self):
        from home.models import Block

        for kind in ("audition", "rehearsal", "performance", "broadcast", "other"):
            Production.objects.all().delete()
            self.production(f"The {kind}", days=4, event_type=kind, images=[(f"{kind}-poster", "promotion", True)])
            fresh = Block.objects.get(pk=self.block.pk)  # a block remembers what it found, so each page load has its own
            self.assertIn(f"{kind}-poster.jpg", self.shown(fresh), kind)

    def test_nothing_is_shown_when_no_production_is_promoted(self):
        self.production("Quiet", days=2, publish="not_published", images=[("quiet-poster", "promotion", True)])
        self.production("Listed", days=3, publish="published", images=[("listed-poster", "promotion", True)])
        self.assertEqual(self.shown().strip(), "")

    def test_a_promoted_production_with_no_events_is_shown_after_those_with_a_date_to_come(self):
        self.production("Undated", images=[("undated-poster", "promotion", True)])
        self.assertIn("undated-poster.jpg", self.shown())
        self.production("Dated", days=40, images=[("dated-poster", "promotion", True)])
        from home.models import Block

        html = self.shown(Block.objects.get(pk=self.block.pk))
        self.assertIn("dated-poster.jpg", html)
        self.assertNotIn("undated-poster", html)

    def test_a_production_that_is_promoted_but_not_published_is_ignored(self):
        hidden = self.production("Hidden", days=1, images=[("hidden-poster", "promotion", True)])
        Production.objects.filter(pk=hidden.pk).update(published=False, promoted=True)
        self.production("Later", days=9, images=[("later-poster", "promotion", True)])
        html = self.shown()
        self.assertIn("later-poster.jpg", html)
        self.assertNotIn("hidden-poster", html)

    def test_one_future_performance_is_enough(self):
        from backstage.models import Event, EventDateTime

        show = self.production("Run", days=-5, images=[("run-poster", "promotion", True)])
        later = Event.objects.create(event_type="performance")
        later.productions.add(show)
        EventDateTime.objects.create(event=later, datetime=timezone.now() + timedelta(days=6))
        self.assertIn("run-poster.jpg", self.shown())

    def test_an_audition_does_not_stop_a_production_with_no_performance_being_shown(self):
        self.production("Casting", days=3, event_type="audition", images=[("casting-poster", "promotion", True)])
        self.assertIn("casting-poster.jpg", self.shown())

    def test_the_soonest_of_a_productions_dates_counts(self):
        from backstage.models import Event, EventDateTime

        late_first = self.production("Two dates", days=40, images=[("two-poster", "promotion", True)])
        event = late_first.events.first()
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=4))  # sooner than the other
        self.production("One date", days=10, images=[("one-poster", "promotion", True)])
        self.assertIn("two-poster.jpg", self.shown())

    def test_no_upcoming_performance_shows_nothing_not_even_the_title(self):
        from home.models import Block

        titled = Block.objects.create(name="Titled", block_type="promotion", title="Next show", subtitle="Book now")
        self.production("Over", days=-3, images=[("over-poster", "promotion", True)])
        self.assertEqual(self.shown(titled).strip(), "")

    def test_the_default_image_is_the_one_shown(self):
        self.production("Show", days=5, images=[("promo-a", "promotion", False), ("promo-b", "promotion", True)])
        html = self.shown()
        self.assertIn("promo-b.jpg", html)
        self.assertNotIn("promo-a.jpg", html)

    def test_the_block_title_and_subtitle_are_shown_above_the_production(self):
        from home.models import Block

        block = Block.objects.create(name="Big promo", block_type="promotion", title="Coming soon", subtitle="Book now")
        self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        html = self.shown(block)
        self.assertIn("Coming soon", html)
        self.assertIn("Book now", html)
        self.assertLess(html.index("Coming soon"), html.index("Show</h2>"))

    def test_it_shows_what_the_public_page_shows(self):
        from backstage.models import Cast, Person

        show = self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        show.strap_line = "A strap"
        show.description = "All about the show."
        show.type = "stage"  # a radio play's cast waits for a broadcast date
        show.save()
        Cast.objects.create(production=show, character_name="Hamlet", actor=Person.objects.create(first_name="Ann", last_name="Actor"))
        html = self.shown()
        for text in ("Show</h2>", "A strap", "All about the show.", "Hamlet", "Ann Actor"):
            self.assertIn(text, html)

    def test_it_obeys_the_parts_switched_off_on_the_public_view_tab(self):
        from backstage.models import Cast, Person
        from home.models import Block

        show = self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        show.strap_line = "A strap"
        show.description = "All about the show."
        show.public_hidden_parts = ["strap_line", "description", "cast", "title"]
        show.type = "stage"
        show.save()
        Cast.objects.create(production=show, character_name="Hamlet", actor=Person.objects.create(first_name="Ann", last_name="Actor"))
        html = self.shown()
        for text in ("Show</h2>", "A strap", "All about the show.", "Hamlet"):
            self.assertNotIn(text, html)
        self.assertIn("show-promo.jpg", html)  # the image is not a part that can be switched off

    def test_it_is_shown_even_if_the_production_has_no_image(self):
        self.production("Bare", days=5)
        self.assertIn("Bare</h2>", self.shown())

    def test_the_page_shows_it(self):
        from home.models import Block

        self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        self.page.add_block(self.block)
        response = self.client.get(reverse("webpage", args=["home"]))
        self.assertContains(response, "show-promo.jpg")

    def test_a_promotion_block_needs_no_image_of_its_own(self):
        from home.forms import BlockForm

        form = BlockForm({"name": "Promo", "block_type": "promotion", "layout": "text_left", "image_size": "medium"})
        self.assertTrue(form.is_valid(), form.errors)

    def test_the_form_has_no_image_size_link_or_image_to_choose(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("block-create", args=[self.page.pk])).content.decode()
        self.assertIn('<option value="promotion">Promotion</option>', html)
        self.assertNotRegex(html, r'data-for="[^"]*promotion[^"]*">\s*<div class="card-body">\s*<h2 class="card-title">Image')
        self.assertRegex(html, r'(?s)<div data-for="image text_image cast hero_image split">.*?name="image"')
        self.assertIn("Shows the public page of the next production marked Promoted", html)

    def test_it_takes_few_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        with CaptureQueriesContext(connection) as queries:
            self.shown()
        self.assertLessEqual(len(queries), 20)  # the public view's own queries, not one per part

    # ---- the Buy Tickets button

    def ticketed(self, title, days, url="https://tickets.example.com/show", **kwargs):
        """A production with a performance whose event sells tickets at `url` (a ticket site with no address if empty)."""
        from backstage.models import TicketSite

        production = self.production(title, days=days, images=[(f"{title.lower()}-promo", "promotion", True)], **kwargs)
        event = production.events.get()
        event.ticket_site = TicketSite.objects.create(name=f"{title} tickets", url=url)
        event.save()
        return production

    def test_a_ticketed_event_has_a_buy_tickets_button_linking_to_the_ticket_site(self):
        self.ticketed("Show", 5)
        html = self.shown()
        self.assertRegex(html, r'<a href="https://tickets.example.com/show" class="btn btn-primary btn-md[^"]*"[^>]*>Buy Tickets</a>')
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener noreferrer"', html)

    def test_no_button_when_the_event_has_no_ticket_site(self):
        self.production("Show", days=5, images=[("show-promo", "promotion", True)])
        html = self.shown()
        self.assertIn("show-promo.jpg", html)
        self.assertNotIn("Buy Tickets", html)
        self.assertNotIn("mb-8", html)  # and no extra space

    def test_no_button_when_the_ticket_site_has_no_address(self):
        self.ticketed("Show", 5, url="")
        self.assertNotIn("Buy Tickets", self.shown())

    def test_the_button_uses_the_event_of_the_next_promoted_date(self):
        from backstage.models import Event, EventDateTime, TicketSite

        show = self.ticketed("Show", 20, url="https://tickets.example.com/later")
        sooner = Event.objects.create(
            event_type="performance", ticket_site=TicketSite.objects.create(name="Preview", url="https://tickets.example.com/preview")
        )
        sooner.productions.add(show)
        EventDateTime.objects.create(event=sooner, datetime=timezone.now() + timedelta(days=3))
        html = self.shown()
        self.assertIn("https://tickets.example.com/preview", html)
        self.assertNotIn("/later", html)


class DiaryBlockTests(TestCase):
    """A diary block lists productions with published events of one kind: recent or upcoming radio plays, or upcoming stage plays."""

    @classmethod
    def setUpTestData(cls):
        from backstage.models import Event, EventDateTime, ProductionImage, TicketSite, Venue
        from home.models import Block

        cls.venue = Venue.objects.create(name="Esher Theatre")
        cls.site = TicketSite.objects.create(name="Tickets", url="https://tickets.example.com/x")

        def make(title, event_type, days, publish="published", ticket=False):
            production = Production.objects.create(title=title, published=publish == "published")
            event = Event.objects.create(
                event_type=event_type, venue=cls.venue, ticket_site=cls.site if ticket else None
            )
            event.productions.add(production)
            EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=days))
            ProductionImage.objects.create(
                production=production, is_default=True,
                image=Image.objects.create(description=title, image=f"images/{title}.jpg"),
            )
            return production

        make("Audition Play", "audition", 5)
        make("Later Stage", "performance", 20, ticket=True)
        make("Sooner Stage", "performance", 10)
        make("Hidden Stage", "performance", 3, publish="not_published")
        make("Past Stage", "performance", -3)
        make("Recent Radio", "broadcast", -30)
        make("Older Radio", "broadcast", -150)
        make("Old Radio", "broadcast", -200)
        make("Radio Two", "broadcast", -40)
        make("Radio Three", "broadcast", -50)
        make("Radio Four", "broadcast", -60)
        make("Coming Radio", "broadcast", 4, ticket=True)
        cls.Block = Block

    def shown(self, *shows):
        block = self.Block.objects.create(name=f"Diary {shows}", block_type="diary", title="What's on", diary_shows=list(shows))
        return render_to_string(block.template, {"block": block})

    def titles(self, *shows):
        block = self.Block(block_type="diary", diary_shows=list(shows))
        return [production.title for production in block.diary_productions()]

    def test_the_type_is_offered_with_four_options_as_radio_buttons(self):
        from home.forms import BlockForm

        self.assertIn(("diary", "Diary"), self.Block.BlockType.choices)
        self.assertEqual(
            [c[1] for c in self.Block.DiaryShow.choices],
            ["Recent radio plays", "Upcoming radio plays", "Upcoming stage plays"],
        )
        self.assertIn('type="checkbox" name="diary_shows"', str(BlockForm()["diary_shows"]))
        self.assertIn("What&#x27;s on", self.shown("recent_radio"))

    def test_recent_radio_plays_are_the_newest_4_of_the_last_6_months_newest_first(self):
        # Older Radio (150 days ago) is in the 6 months but would be a fifth; Old Radio (200 days) is too old.
        self.assertEqual(self.titles("recent_radio"), ["Recent Radio", "Radio Two", "Radio Three", "Radio Four"])

    def test_upcoming_radio_plays(self):
        self.assertEqual(self.titles("upcoming_radio"), ["Coming Radio"])

    def test_upcoming_stage_plays_are_earliest_first(self):
        self.assertEqual(self.titles("upcoming_stage"), ["Sooner Stage", "Later Stage"])

    def test_several_kinds_can_be_ticked_and_are_merged_earliest_first(self):
        past = ["Recent Radio", "Radio Two", "Radio Three", "Radio Four"]
        self.assertEqual(self.titles("recent_radio", "upcoming_stage"), past + ["Sooner Stage", "Later Stage"])
        self.assertEqual(self.titles("recent_radio", "upcoming_radio"), past + ["Coming Radio"])
        self.assertEqual(self.titles(), [])

    def test_a_border_is_one_step_lighter_than_the_background_colour(self):
        block = self.Block(block_type="diary", border=True, background_colour="#000000")
        self.assertEqual(block.border_css, "border-color: #1a1a1a;")  # one step: a tenth of the way up the lightness scale
        self.assertEqual(self.Block(border=True, background_colour="#ffffff").border_css, "border-color: #ffffff;")  # already as light as it goes
        # A gradient's border follows its first colour.
        gradient = self.Block(border=True, background_colour="#000000", background_colour_2="#ff0000")
        self.assertEqual(gradient.border_css, "border-color: #1a1a1a;")
        self.assertEqual(self.Block(border=True).border_css, "border-color: color-mix(in srgb, currentColor 25%, transparent);")
        self.assertEqual(self.Block(border=False, background_colour="#000000").border_css, "")

    def test_the_border_is_round_each_entry_not_the_whole_block(self):
        plain = self.shown("upcoming_stage")
        self.assertNotIn("border-2", plain)
        block = self.Block.objects.create(
            name="Bordered", block_type="diary", title="What's on", diary_shows=["upcoming_stage"],
            border=True, background_colour="#000000",
        )
        html = render_to_string(block.template, {"block": block})
        entries = html.count("<li class=\"grid items-center")
        self.assertEqual(entries, 2)  # the two stage plays coming up
        self.assertEqual(html.count("border-2 border-solid"), entries)  # one border each
        self.assertEqual(html.count('style="border-color: #1a1a1a;"'), entries)
        section = html[html.index("<section"):html.index(">", html.index("<section"))]
        self.assertNotIn("border", section)  # and none round the block

    def test_the_card_background_colours_each_entry_else_the_usual_dark_purple(self):
        usual = self.shown("upcoming_stage")
        self.assertIn("bg-[#14061f]", usual)
        block = self.Block.objects.create(
            name="Cards", block_type="diary", title="What's on", diary_shows=["upcoming_stage"], card_background="#123456",
        )
        html = render_to_string(block.template, {"block": block})
        entries = html.count("<li class=\"grid items-center")
        self.assertEqual(entries, 2)
        self.assertEqual(html.count('style="background-color: #123456;"'), entries)
        self.assertNotIn("bg-[#14061f]", html)

    def test_the_card_background_and_the_border_share_the_entry_style(self):
        block = self.Block.objects.create(
            name="Both", block_type="diary", title="What's on", diary_shows=["upcoming_stage"],
            card_background="#123456", border=True, background_colour="#000000",
        )
        html = render_to_string(block.template, {"block": block})
        self.assertIn('style="background-color: #123456;border-color: #1a1a1a;"', html)

    def test_the_border_box_is_in_the_form_for_diary_blocks_only(self):
        from home.forms import BlockForm

        self.assertIn('name="border"', str(BlockForm()["border"]))
        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        from home.models import WebPage

        page = WebPage.objects.create(title="About", slug="about")
        html = self.client.get(reverse("block-create", args=[page.pk])).content.decode()
        self.assertIn('data-for="diary" class="-mt-2"', html)
        self.assertIn('name="border"', html)

    def test_the_form_keeps_the_ticked_boxes_and_defaults_to_upcoming_stage_plays(self):
        from home.forms import BlockForm

        data = {"name": "D", "block_type": "diary", "image_size": "medium", "layout": "text_left", "diary_shows": ["upcoming_stage", "recent_radio"]}
        form = BlockForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().diary_shows, ["upcoming_stage", "recent_radio"])
        blank = BlockForm({"name": "E", "block_type": "diary", "image_size": "medium", "layout": "text_left"})
        self.assertTrue(blank.is_valid(), blank.errors)
        self.assertEqual(blank.save().diary_shows, ["upcoming_stage"])

    def test_the_event_details_are_shown_with_the_image(self):
        html = self.shown("upcoming_stage")
        self.assertIn("Performance at Esher Theatre", html)
        self.assertIn("images/Later%20Stage.jpg", html)
        self.assertIn("https://tickets.example.com/x", html)

    def test_the_venues_logo_is_under_the_dates_in_a_third_column(self):
        self.venue.logo = Image.objects.create(description="Logo", image="images/esher-logo.png", image_type="logo")
        self.venue.save()
        html = self.shown("upcoming_stage")
        self.assertIn("md:grid-cols-3", html)
        self.assertIn("images/esher-logo.png", html)
        self.assertLess(html.index("<li>"), html.index("images/esher-logo.png"))  # after the dates

    def test_the_image_and_title_link_to_the_productions_page(self):
        from django.urls import reverse

        production = Production.objects.get(title="Later Stage")
        html = self.shown("upcoming_stage")
        url = reverse("public-production", args=[production.pk])
        self.assertEqual(html.count(f'href="{url}"'), 2)  # the image and the title
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Later Stage")
        self.assertContains(page, "https://tickets.example.com/x")  # Buy Tickets

    def test_an_unpublished_event_has_no_page(self):
        from backstage.models import Event
        from django.urls import reverse

        event = Production.objects.get(title="Hidden Stage").events.get()
        self.assertEqual(self.client.get(reverse("public-event", args=[event.pk])).status_code, 404)

    def test_recent_plays_have_no_ticket_button(self):
        from backstage.models import Event

        Event.objects.filter(event_type="broadcast").update(ticket_site=self.site)
        self.assertNotIn("Buy Tickets", self.shown("recent_radio"))
        self.assertIn("Buy Tickets", self.shown("upcoming_radio"))

    def test_with_nothing_to_show_the_block_is_empty(self):
        from backstage.models import Event

        Production.objects.update(published=False)
        self.assertEqual(self.shown("upcoming_stage").strip(), "")


class ContactBlockTests(TestCase):
    """A contact block shows a form; sending it saves a Person."""

    @classmethod
    def setUpTestData(cls):
        from home.models import Block, WebPage

        cls.page = WebPage.objects.create(title="Contact us", slug="contact")
        cls.block = Block.objects.create(name="Contact", block_type="contact", title="Get in touch")
        cls.page.add_block(cls.block)
        cls.url = cls.page.get_absolute_url()
        cls.data = {
            "contact_block": cls.block.pk, "first_name": "Ann", "last_name": "Actor", "email": "ann@example.com",
            "acting_interest": "on", "email_consent": "on", "mobile": "07700 900123",
        }

    def test_the_page_shows_the_form(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn("Get in touch", html)
        self.assertIn("Sign me up for the newsletter", html)
        self.assertIn("I am also interested in", html)
        self.assertIn("Mobile number (optional)", html)
        for name in ("first_name", "last_name", "email", "email_consent", "acting_interest", "backstage_interest", "writing_interest", "mobile"):
            self.assertIn(f'name="{name}"', html)
        self.assertIn("<span>Backstage roles</span>", html)
        self.assertIn("<span>Writing</span>", html)
        self.assertNotIn("<span>Backstage</span>", html)

    def confirmation_link(self, data=None):
        """Post the form and return the link in the email sent to the person."""
        from django.core import mail

        mail.outbox.clear()
        self.client.post(self.url, data or self.data)
        message = mail.outbox[0]
        link = next(line for line in message.body.splitlines() if "/contact/confirm/" in line)
        return message, link[link.index("/contact/confirm/"):]

    def test_sending_it_emails_a_link_and_saves_nothing_yet(self):
        from django.core import mail

        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, f"{self.url}?sent={self.block.pk}#contact-{self.block.pk}", fetch_redirect_response=False)
        self.assertEqual(Person.objects.count(), 0)
        message, link = self.confirmation_link()
        self.assertEqual(message.to, ["ann@example.com"])
        self.assertIn("confirm your email", message.subject)
        self.assertEqual(len(mail.outbox), 1)  # nobody else is told yet
        self.assertIn("emailed you a link", self.client.get(f"{self.url}?sent={self.block.pk}").content.decode())

    def test_a_writing_interest_alone_is_enough_and_is_saved_and_reported(self):
        from django.core import mail

        data = {k: v for k, v in self.data.items() if k not in ("email_consent", "acting_interest")}
        data["writing_interest"] = "on"
        _, link = self.confirmation_link(data)
        self.client.get(link)
        person = Person.objects.get(email="ann@example.com")
        self.assertEqual((person.writing_interest, person.acting_interest, person.email_consent), (True, False, False))
        self.assertIn("Interested in: writing", mail.outbox[-1].body)

    def test_opening_the_link_adds_the_person_and_emails_the_company(self):
        import datetime
        from django.core import mail

        _, link = self.confirmation_link()
        response = self.client.get(link)
        self.assertContains(response, "your email address is confirmed")
        person = Person.objects.get(email="ann@example.com")
        self.assertEqual((person.first_name, person.last_name, person.mobile), ("Ann", "Actor", "07700 900123"))
        self.assertEqual((person.email_consent, person.acting_interest, person.backstage_interest), (True, True, False))
        self.assertEqual(person.consent_date, datetime.date.today())
        notice = mail.outbox[-1]
        self.assertEqual(notice.to, ["info@upstagesurrey.co.uk"])
        self.assertEqual(notice.reply_to, ["ann@example.com"])
        self.assertIn("Ann Actor", notice.subject)
        self.assertIn("the newsletter, acting", notice.body)

    def test_opening_the_link_again_adds_nobody_and_sends_nothing(self):
        from django.core import mail

        _, link = self.confirmation_link()
        self.client.get(link)
        sent = len(mail.outbox)
        self.assertEqual(self.client.get(link).status_code, 200)
        self.assertEqual(Person.objects.count(), 1)
        self.assertEqual(len(mail.outbox), sent)

    def test_a_known_person_skips_the_confirmation_email(self):
        from django.core import mail

        Person.objects.create(first_name="Ann", last_name="Actor", email="ANN@example.com", backstage_interest=True)
        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, f"{self.url}?sent={self.block.pk}&known=1#contact-{self.block.pk}", fetch_redirect_response=False)
        person = Person.objects.get()
        self.assertEqual((person.acting_interest, person.backstage_interest, person.email_consent), (True, True, True))
        self.assertEqual([m.to for m in mail.outbox], [["info@upstagesurrey.co.uk"]])  # only the company is told
        self.assertIn("updated your details", self.client.get(f"{self.url}?sent={self.block.pk}&known=1").content.decode())

    def test_a_known_person_sending_nothing_new_changes_and_sends_nothing(self):
        from django.core import mail

        Person.objects.create(first_name="Ann", last_name="Actor", email="ann@example.com", email_consent=True,
                              acting_interest=True, mobile="07700 900123")
        self.client.post(self.url, self.data)
        self.assertEqual(len(mail.outbox), 0)

    def test_a_different_name_with_a_known_email_still_gets_the_confirmation(self):
        from django.core import mail

        Person.objects.create(first_name="Bea", last_name="Other", email="ann@example.com")
        self.client.post(self.url, self.data)
        self.assertEqual([m.to for m in mail.outbox], [["ann@example.com"]])
        self.assertEqual(Person.objects.count(), 1)

    def test_a_bad_or_expired_link_adds_nobody(self):
        from django.core import mail
        import time
        from django.core.signing import dumps

        response = self.client.get(reverse("contact-confirm", args=["not-a-real-token"]))
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "not valid or has expired", status_code=400)
        stale = dumps({"first_name": "A", "last_name": "B", "email": "a@example.com", "mobile": "", "email_consent": True,
                       "acting_interest": False, "backstage_interest": False, "writing_interest": False}, salt="contact-form")
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 4 * 24 * 3600):
            self.assertEqual(self.client.get(reverse("contact-confirm", args=[stale])).status_code, 400)
        self.assertEqual(Person.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_a_mail_failure_asks_them_to_try_again(self):
        with mock.patch("home.views.EmailMessage.send", side_effect=OSError("no route")):
            with self.assertLogs("home.views", level="ERROR"):
                response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "could not send the confirmation email")
        self.assertContains(response, 'value="Ann"')
        self.assertEqual(Person.objects.count(), 0)

    def test_nothing_is_sent_for_the_bot_trap_or_a_bad_form(self):
        with mock.patch("home.views.EmailMessage.send") as send:
            self.client.post(self.url, {**self.data, "website": "http://spam.example"})
            self.client.post(self.url, {**self.data, "email": "nonsense"})
        send.assert_not_called()

    def test_a_bad_form_is_shown_again_with_what_was_typed(self):
        response = self.client.post(self.url, {**self.data, "email": "nonsense"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Person.objects.count(), 0)
        self.assertContains(response, 'value="Ann"')

    def test_name_and_email_are_needed_and_so_is_one_tick(self):
        for missing in ("first_name", "last_name", "email"):
            response = self.client.post(self.url, {**self.data, missing: ""})
            self.assertEqual(response.status_code, 200, missing)
        ticks = {k: v for k, v in self.data.items() if k not in ("email_consent", "acting_interest", "backstage_interest", "writing_interest")}
        response = self.client.post(self.url, ticks)
        self.assertContains(response, "Please tick at least one box")
        self.assertEqual(Person.objects.count(), 0)

    def test_the_bot_trap_saves_nothing(self):
        response = self.client.post(self.url, {**self.data, "website": "http://spam"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Person.objects.count(), 0)

    def test_a_post_for_a_block_not_on_the_page_is_refused(self):
        self.assertEqual(self.client.post(self.url, {**self.data, "contact_block": 9999}).status_code, 404)


class ContactListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        import datetime

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        Person.objects.create(first_name="Ann", last_name="Actor", email="ann@example.com", acting_interest=True,
                              consent_date=datetime.date(2026, 1, 5))
        Person.objects.create(first_name="Bob", last_name="Builder", email="bob@example.com", email_consent=True,
                              backstage_interest=True, consent_date=datetime.date(2026, 3, 1))
        Person.objects.create(first_name="Cy", last_name="Uninterested", email="cy@example.com")
        Person.objects.create(first_name="Di", last_name="Noemail", acting_interest=True)
        Person.objects.create(first_name="Ed", last_name="Writer", email="ed@example.com", writing_interest=True)

    def setUp(self):
        self.client.force_login(self.user)

    def test_it_lists_people_who_ticked_something_by_first_name(self):
        response = self.client.get(reverse("contact-list"))
        self.assertEqual([str(c) for c in response.context["contacts"]], ["Ann Actor", "Bob Builder", "Di Noemail", "Ed Writer"])
        self.assertContains(response, "bob@example.com")

    def test_it_can_be_filtered_and_searched(self):
        names = lambda query: [str(c) for c in self.client.get(reverse("contact-list") + query).context["contacts"]]
        self.assertEqual(names("?interest=acting"), ["Ann Actor", "Di Noemail"])
        self.assertEqual(names("?email=with"), ["Ann Actor", "Bob Builder", "Ed Writer"])
        self.assertEqual(names("?interest=writing"), ["Ed Writer"])
        self.assertEqual(names("?email=without"), ["Di Noemail"])
        self.assertEqual(names("?email=without&interest=backstage"), [])
        self.assertEqual(names("?email=nonsense"), ["Ann Actor", "Bob Builder", "Di Noemail", "Ed Writer"])
        self.assertEqual(names("?interest=newsletter"), ["Bob Builder"])
        self.assertEqual(names("?interest=backstage"), ["Bob Builder"])
        self.assertEqual(names("?q=builder"), ["Bob Builder"])
        self.assertEqual(names("?q=example.com&interest=backstage"), ["Bob Builder"])

    def test_it_can_be_sorted_by_date_newest_first_or_by_name(self):
        names = lambda query: [str(c) for c in self.client.get(reverse("contact-list") + query).context["contacts"]]
        self.assertEqual(names("?sort=date"), ["Bob Builder", "Ann Actor", "Di Noemail", "Ed Writer"])  # no date last
        self.assertEqual(names("?sort=name"), ["Ann Actor", "Bob Builder", "Di Noemail", "Ed Writer"])
        self.assertEqual(names("?sort=nonsense"), ["Ann Actor", "Bob Builder", "Di Noemail", "Ed Writer"])
        self.assertEqual(names("?sort=date&interest=acting"), ["Ann Actor", "Di Noemail"])

    def test_each_person_has_view_edit_and_delete_links(self):
        ann = Person.objects.get(first_name="Ann")
        response = self.client.get(reverse("contact-list"))
        self.assertContains(response, f'href="{reverse("person-detail", args=[ann.pk])}?from=contacts"')
        self.assertContains(response, f'href="{reverse("person-update", args=[ann.pk])}"')
        self.assertContains(response, f'href="{reverse("person-delete", args=[ann.pk])}"')
        page = self.client.get(f"{reverse('person-detail', args=[ann.pk])}?from=contacts")
        self.assertEqual((page.context["back_url"], page.context["back_label"]), (reverse("contact-list"), "Contacts"))

    def test_it_needs_a_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("contact-list")).status_code, 302)


class PageCopyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from home.models import Block, BlockColumn, WebPage

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        cls.page = WebPage.objects.create(title="About", slug="about", background_colour="#112233")
        cls.first = Block.objects.create(name="Intro", block_type="columns_2")
        BlockColumn.objects.create(block=cls.first, position=0, title="One", text="<p>a</p>")
        BlockColumn.objects.create(block=cls.first, position=1, title="Two", text="<p>b</p>")
        cls.second = Block.objects.create(name="Outro", block_type="text", text="<p>bye</p>")
        cls.page.add_block(cls.first)
        cls.page.add_block(cls.second)

    def setUp(self):
        self.client.force_login(self.user)

    def test_the_copy_has_the_name_with_copy_added_and_its_own_blocks(self):
        from home.models import Block, WebPage

        response = self.client.post(reverse("page-copy", args=[self.page.pk]))
        copy = WebPage.objects.get(title="About (copy)")
        self.assertRedirects(response, reverse("page-edit", args=[copy.pk]))
        self.assertEqual((copy.slug, copy.background_colour), ("about-copy", "#112233"))
        self.assertEqual(copy.copied_from_id, self.page.pk)
        self.assertIsNone(self.page.copied_from_id)
        blocks = [pb.block for pb in copy.page_blocks()]
        self.assertEqual([b.name for b in blocks], ["Intro (copy)", "Outro (copy)"])
        self.assertEqual([c.title for c in blocks[0].columns.all()], ["One", "Two"])
        self.assertEqual(blocks[1].text, "<p>bye</p>")
        # The original is untouched, and the copy's blocks are not shared with it.
        self.assertEqual([pb.block for pb in self.page.page_blocks()], [self.first, self.second])
        self.assertEqual(self.first.columns.count(), 2)
        self.assertEqual(Block.objects.count(), 4)

    def test_copying_again_finds_a_free_slug(self):
        from home.models import WebPage

        self.client.post(reverse("page-copy", args=[self.page.pk]))
        self.client.post(reverse("page-copy", args=[self.page.pk]))
        self.assertEqual(sorted(WebPage.objects.values_list("slug", flat=True)), ["about", "about-copy", "about-copy-2"])

    def test_the_list_has_a_copy_button_and_only_posts_copy(self):
        self.assertContains(self.client.get(reverse("page-list")), reverse("page-copy", args=[self.page.pk]))
        self.assertEqual(self.client.get(reverse("page-copy", args=[self.page.pk])).status_code, 405)

    def test_the_list_has_a_delete_button_with_confirmation_and_only_posts_delete(self):
        from home.models import Block, WebPage

        html = self.client.get(reverse("page-list")).content.decode()
        url = reverse("page-delete", args=[self.page.pk])
        self.assertIn(f'data-delete-url="{url}"', html)
        self.assertIn('id="delete-page"', html)  # the confirmation dialog, with its "delete blocks too" tick box
        self.assertIn('name="delete_blocks"', html)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("page-list"))
        self.assertFalse(WebPage.objects.filter(pk=self.page.pk).exists())
        self.assertEqual(Block.objects.count(), 2)  # the blocks are kept

    def test_delete_can_take_the_blocks_too_except_those_on_other_pages(self):
        from home.models import Block, WebPage

        other = WebPage.objects.create(title="Other", slug="other")
        other.add_block(self.second)  # also on another page
        self.client.post(reverse("page-delete", args=[self.page.pk]), {"delete_blocks": "on"})
        self.assertFalse(WebPage.objects.filter(pk=self.page.pk).exists())
        self.assertEqual(list(Block.objects.all()), [self.second])


class ReplaceOriginalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")

    def setUp(self):
        from home.models import Block, WebPage

        self.client.force_login(self.user)
        self.original = WebPage.objects.create(title="About", slug="about")
        self.mine = Block.objects.create(name="Intro", block_type="text", text="<p>x</p>")
        self.shared = Block.objects.create(name="Shared", block_type="text", text="<p>y</p>")
        self.original.add_block(self.mine)
        self.original.add_block(self.shared)
        WebPage.objects.create(title="Other", slug="other").add_block(self.shared)
        self.copy = self.original.copy()
        self.url = reverse("page-replace-original", args=[self.copy.pk])

    def names(self, page):
        return [pb.block.name for pb in page.page_blocks()]

    def test_the_button_is_only_on_a_copy(self):
        self.assertContains(self.client.get(reverse("page-edit", args=[self.copy.pk])), "Replace original")
        self.assertNotContains(self.client.get(reverse("page-edit", args=[self.original.pk])), "Replace original")

    def test_keeping_the_original_renames_it_and_its_blocks_with_old(self):
        self.assertRedirects(self.client.post(self.url), reverse("page-edit", args=[self.copy.pk]))
        self.original.refresh_from_db()
        self.copy.refresh_from_db()
        self.assertEqual((self.original.title, self.original.slug), ("About (old)", "about-old"))
        self.assertEqual(self.names(self.original), ["Intro (old)", "Shared (old)"])
        self.assertEqual((self.copy.title, self.copy.slug, self.copy.copied_from_id), ("About", "about", None))
        self.assertEqual(self.names(self.copy), ["Intro", "Shared"])

    def test_deleting_the_original_can_leave_its_blocks(self):
        from home.models import Block, WebPage

        self.client.post(self.url, {"delete_page": "on"})
        self.assertFalse(WebPage.objects.filter(pk=self.original.pk).exists())
        self.assertTrue(Block.objects.filter(pk=self.mine.pk).exists())
        self.copy.refresh_from_db()
        self.assertEqual((self.copy.title, self.copy.slug), ("About", "about"))

    def test_deleting_the_original_and_its_blocks_keeps_blocks_on_other_pages(self):
        from home.models import Block, WebPage

        self.client.post(self.url, {"delete_page": "on", "delete_blocks": "on"})
        self.assertFalse(WebPage.objects.filter(pk=self.original.pk).exists())
        self.assertFalse(Block.objects.filter(pk=self.mine.pk).exists())
        self.assertTrue(Block.objects.filter(pk=self.shared.pk).exists())  # still on the Other page
        self.assertEqual(self.names(self.copy), ["Intro", "Shared"])

    def test_blocks_are_only_deleted_when_the_page_is(self):
        from home.models import Block

        self.client.post(self.url, {"delete_blocks": "on"})
        self.assertEqual(self.names(self.original), ["Intro (old)", "Shared (old)"])
        self.assertTrue(Block.objects.filter(pk=self.mine.pk).exists())

    def test_it_needs_post_and_a_copy(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.post(reverse("page-replace-original", args=[self.original.pk]))  # not a copy: nothing happens
        self.original.refresh_from_db()
        self.assertEqual(self.original.title, "About")


class PublicProductionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from backstage.models import (
            Cast, Event, EventDateTime, Person, ProductionImage, ProductionTeam, Role, TicketSite,
        )

        cls.site = TicketSite.objects.create(name="Tickets", url="https://tickets.example.com/p")
        cls.production = Production.objects.create(title="The Play", strap_line="A strap", published=True)
        cls.production.set_broadcast(timezone.now() - timedelta(days=30))  # a radio play's cast waits for a date
        event = Event.objects.create(event_type="performance", ticket_site=cls.site)
        event.productions.add(cls.production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        director = Role.objects.create(name="Director")
        ProductionTeam.objects.create(production=cls.production, person=Person.objects.create(first_name="Dee", last_name="Rector", publish_consent=True), role=director)
        Cast.objects.create(production=cls.production, character_name="Hamlet", actor=Person.objects.create(first_name="Ann", last_name="Actor", publish_consent=True))
        cls.cover = Image.objects.create(description="Cover", image="images/cover.jpg", image_type="production")
        ProductionImage.objects.create(production=cls.production, image=cls.cover, is_default=True)
        cls.url = reverse("public-production", args=[cls.production.pk])

    def test_it_shows_the_default_image_with_the_button_centred_under_it_then_cast_and_team(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn("images/cover.jpg", html)  # no image chosen: the default one
        self.assertNotIn("absolute bottom-[30px]", html)  # the button is under the image, not on it
        self.assertIn("mt-4 flex flex-wrap items-center justify-center", html)
        self.assertIn("https://tickets.example.com/p", html)
        self.assertIn("Dee Rector", html)
        self.assertIn("Hamlet", html)
        self.assertIn("md:grid-cols-2", html)
        self.assertLess(html.index("Hamlet"), html.index("Dee Rector"))  # cast left, team right

    def test_it_shows_the_image_chosen_on_the_public_view_tab(self):
        from backstage.models import ProductionImage

        chosen = Image.objects.create(description="Chosen", image="images/chosen.jpg", image_type="gallery")
        ProductionImage.objects.create(production=self.production, image=chosen)
        self.production.public_image = chosen
        self.production.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn("images/chosen.jpg", html)
        self.assertNotIn("images/cover.jpg", html)

    def test_everything_is_in_a_box_transparent_unless_a_colour_is_set(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('style="background-color: transparent;"', html)  # no text colour: the page's own shows
        self.production.public_colour = "#2e1065"
        self.production.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn("background-color: #2e1065; color: #ffffff;", html)
        self.production.public_colour = "#fdfaf4"
        self.production.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn("background-color: #fdfaf4; color: #1f1720;", html)  # dark text on a light box

    def test_a_chosen_image_no_longer_on_the_production_falls_back_to_the_default(self):
        gone = Image.objects.create(description="Gone", image="images/gone.jpg", image_type="gallery")
        self.production.public_image = gone  # never (or no longer) one of its images
        self.production.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn("images/cover.jpg", html)
        self.assertNotIn("images/gone.jpg", html)

    def test_it_has_a_listen_button_when_there_are_no_tickets(self):
        from backstage.models import Event, EventDateTime

        broadcast = Event.objects.create(event_type="broadcast", listen_url="https://listen.example.com/p")
        broadcast.productions.add(self.production)
        EventDateTime.objects.all().delete()
        html = self.client.get(self.url).content.decode()
        self.assertIn("Listen now", html)
        self.assertNotIn("Buy Tickets", html)

    def test_the_venue_logo_can_be_switched_off_on_the_public_view_tab(self):
        from backstage.models import Event, EventDateTime, Venue

        logo = Image.objects.create(description="Logo", image="images/venuelogo.png", image_type="logo")
        venue = Venue.objects.create(name="Brooklands", logo=logo)
        broadcast = Event.objects.create(event_type="broadcast", listen_url="https://listen.example.com/p", venue=venue)
        broadcast.productions.add(self.production)
        EventDateTime.objects.create(event=broadcast, datetime=timezone.now() - timedelta(days=1))
        EventDateTime.objects.filter(event__ticket_site__isnull=False).delete()
        self.assertIn("images/venuelogo.png", self.client.get(self.url).content.decode())
        # The preview (?custom) shows only the ticked parts: the logo is not ticked.
        self.assertNotIn("images/venuelogo.png", self.client.get(self.url, {"custom": 1, "show": ["title"]}).content.decode())
        self.assertIn("images/venuelogo.png", self.client.get(self.url, {"custom": 1, "show": ["venue_logo"]}).content.decode())
        # Saved as off for the production.
        self.production.public_hidden_parts = ["venue_logo"]
        self.production.save()
        self.assertNotIn("images/venuelogo.png", self.client.get(self.url).content.decode())

    def test_the_venue_logo_is_beside_the_listen_button(self):
        from backstage.models import Event, EventDateTime, Venue

        logo = Image.objects.create(description="Logo", image="images/logo.png", image_type="logo")
        venue = Venue.objects.create(name="Brooklands", logo=logo)
        broadcast = Event.objects.create(
            event_type="broadcast", listen_url="https://listen.example.com/p", venue=venue
        )
        broadcast.productions.add(self.production)
        EventDateTime.objects.create(event=broadcast, datetime=timezone.now() - timedelta(days=1))
        EventDateTime.objects.filter(event__ticket_site__isnull=False).delete()
        html = self.client.get(self.url).content.decode()
        self.assertIn("Listen now", html)
        self.assertEqual(html.count("images/logo.png"), 1)
        self.assertLess(html.index("Listen now"), html.index("images/logo.png"))
        self.assertLess(html.index("images/logo.png"), html.index("</div>", html.index("Listen now")))  # same row
        self.assertLess(html.index("Broadcast on"), html.index("images/logo.png"))  # the date comes before the logo

    def test_custom_view_shows_only_the_chosen_parts(self):
        html = self.client.get(self.url, {"custom": 1, "show": ["title", "team"]}).content.decode()
        self.assertIn("images/cover.jpg", html)  # the image is always shown
        self.assertIn("The Play", html)
        self.assertIn("Dee Rector", html)
        self.assertNotIn("A strap", html)
        self.assertNotIn("Hamlet", html)
        self.assertNotIn("md:grid-cols-2", html)  # one column only

    def test_custom_view_has_no_menu_or_footer_and_fits_the_image(self):
        html = self.client.get(self.url, {"custom": 1, "show": ["title"]}).content.decode()
        self.assertNotIn("navbar", html)
        self.assertNotIn("Log in", html)  # the footer
        self.assertIn("max-h-[75vh]", html)
        normal = self.client.get(self.url).content.decode()
        self.assertIn("navbar", normal)
        self.assertNotIn("max-h-[75vh]", normal)

    def test_custom_view_with_nothing_ticked_shows_no_parts(self):
        html = self.client.get(self.url, {"custom": 1}).content.decode()
        for text in ("A strap", "Hamlet", "Dee Rector"):
            self.assertNotIn(text, html)

    def test_the_page_may_be_framed_by_the_site_itself(self):
        self.assertEqual(self.client.get(self.url)["X-Frame-Options"], "SAMEORIGIN")

    def test_it_is_public_and_a_missing_production_is_not_found(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(reverse("public-production", args=[9999])).status_code, 404)

    def test_people_with_a_public_page_are_linked_to_it(self):
        from backstage.models import Cast, Person, Role

        actor_role = Role.objects.create(name="Actor")
        photo = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        ann = Person.objects.get(first_name="Ann")
        ann.roles.add(actor_role)
        ann.image = photo
        ann.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn(f'href="{reverse("public-actor", args=[ann.pk])}?production={self.production.pk}"', html)
        dee = Person.objects.get(first_name="Dee")  # not an actor: no public page, so no link
        self.assertIn("Dee Rector", html)
        # (The footer's credit links to /actors/1/, so look for the link a cast list makes.)
        self.assertNotIn(f'{reverse("public-actor", args=[dee.pk])}?production=', html)

    def test_team_members_who_are_not_actors_have_a_public_page(self):
        from backstage.models import Person

        dee = Person.objects.get(first_name="Dee")
        url = reverse("public-team-member", args=[dee.pk])
        self.assertEqual(self.client.get(url).status_code, 404)  # nothing to show yet: no photo or biography
        self.assertNotIn(url, self.client.get(self.url).content.decode())
        dee.biography = "<p>Directs things.</p>"
        dee.save()
        page = self.client.get(url)
        self.assertContains(page, "Dee Rector")
        self.assertContains(page, "Directs things.")
        self.assertContains(page, "The Play")  # their credit
        self.assertNotContains(page, "← Actors")
        self.assertIn(f'href="{url}?production={self.production.pk}"', self.client.get(self.url).content.decode())

    def test_a_public_actor_keeps_the_actor_page(self):
        from backstage.models import Person, ProductionTeam, Role

        ann = Person.objects.get(first_name="Ann")
        ann.roles.add(Role.objects.create(name="Actor"))
        ann.image = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        ann.save()
        ProductionTeam.objects.create(production=self.production, person=ann, role=Role.objects.get(name="Director"))
        self.assertEqual(self.client.get(reverse("public-team-member", args=[ann.pk])).status_code, 404)
        self.assertIn(reverse("public-actor", args=[ann.pk]), self.client.get(self.url).content.decode())

    def test_a_persons_page_goes_back_to_the_production_it_was_opened_from(self):
        from backstage.models import Person, Role

        ann = Person.objects.get(first_name="Ann")
        ann.roles.add(Role.objects.create(name="Actor"))
        ann.image = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        ann.save()
        dee = Person.objects.get(first_name="Dee")
        dee.biography = "<p>Directs.</p>"
        dee.save()
        html = self.client.get(self.url).content.decode()
        back = f'href="{self.url}"'
        for url in (reverse("public-actor", args=[ann.pk]), reverse("public-team-member", args=[dee.pk])):
            self.assertIn(f'href="{url}?production={self.production.pk}"', html)
            page = self.client.get(f"{url}?production={self.production.pk}")
            self.assertContains(page, back)
            self.assertContains(page, "← The Play")
        self.assertContains(self.client.get(reverse("public-actor", args=[ann.pk])), "← Actors")  # no production: as before

    def test_nobody_is_listed_or_given_a_page_without_publish_consent(self):
        from backstage.models import Person, ProductionTeam, Role

        photo = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        actor_role, writer_role = Role.objects.create(name="Actor"), Role.objects.create(name="Writer")
        ann = Person.objects.get(first_name="Ann")
        ann.roles.add(actor_role)
        ann.image = photo
        ann.save()
        dee = Person.objects.get(first_name="Dee")
        dee.roles.add(writer_role, Role.objects.get(name="Director"))
        dee.biography = "<p>Directs things.</p>"
        dee.save()
        pages = [
            (reverse("public-actor", args=[ann.pk]), reverse("public-actors")),
            (reverse("public-team-member", args=[dee.pk]), reverse("public-writers")),
        ]
        for person in (ann, dee):
            Person.objects.filter(pk=person.pk).update(publish_consent=True)
        for page, listing in pages:
            self.assertEqual(self.client.get(page).status_code, 200)
            self.assertIn(page, self.client.get(listing).content.decode())
        self.assertIn("Dee Rector", self.client.get(reverse("public-crew")).content.decode())
        Person.objects.update(publish_consent=False)
        for page, listing in pages:
            self.assertEqual(self.client.get(page).status_code, 404)
            self.assertNotIn(page, self.client.get(listing).content.decode())
        self.assertNotIn("Dee Rector", self.client.get(reverse("public-crew")).content.decode())
        self.assertNotIn(reverse("public-actor", args=[ann.pk]) + "?production=", self.client.get(self.url).content.decode())

    def test_it_shows_the_venue_logo_of_the_next_event(self):
        from backstage.models import Event, EventDateTime, Venue

        def venue(name):
            return Venue.objects.create(name=name, logo=Image.objects.create(description=name, image=f"images/{name}.png", image_type="logo"))

        past = Event.objects.create(event_type="performance", venue=venue("Pastplace"))
        past.productions.add(self.production)
        EventDateTime.objects.create(event=past, datetime=timezone.now() - timedelta(days=30))
        html = self.client.get(self.url).content.decode()
        self.assertIn("images/Pastplace.png", html)  # no event to come with a logo: the latest past one
        coming = self.production.events.get(event_type="performance", venue__isnull=True)
        coming.venue = venue("Nextplace")
        coming.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn("images/Nextplace.png", html)
        self.assertNotIn("images/Pastplace.png", html)
        Production.objects.update(published=False)  # an unpublished production has no public page
        self.assertEqual(self.client.get(self.url).status_code, 404)


class CrewPageTests(TestCase):
    def test_people_with_neither_a_photo_nor_a_biography_are_left_out(self):
        director = Role.objects.get_or_create(name="Director")[0]
        photo = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        for name, extra in (("Photo", {"image": photo}), ("Words", {"biography": "<p>Directs.</p>"}), ("Neither", {})):
            Person.objects.create(first_name=name, last_name="Crew", publish_consent=True, **extra).roles.add(director)
        response = self.client.get(reverse("public-crew"))
        self.assertEqual([p.first_name for p in response.context["people"]], ["Photo", "Words"])


class AuditionTypeBadgeTests(TestCase):
    def test_the_type_of_production_is_in_a_badge_above_the_word_auditions(self):
        from backstage.models import Event, EventDateTime
        from home.models import Block

        production = Production.objects.create(title="Try Out", type="stage")
        event = Event.objects.create(event_type="audition")
        event.productions.add(production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        block = Block.objects.create(name="Auditions", block_type="auditions")
        html = render_to_string(block.template, {"block": block})
        badge = '<span class="badge badge-secondary">Stage show</span>'
        self.assertIn(badge, html)
        self.assertLess(html.index(badge), html.index(">Auditions</div>"))
        production.is_musical = True
        production.save()
        html = render_to_string(block.template, {"block": Block.objects.get(pk=block.pk)})
        self.assertIn('<span class="badge border-yellow-200 bg-yellow-100 text-yellow-900">Musical</span>', html)  # pale yellow
        self.assertNotIn("Stage show", html)
        self.assertNotIn("badge-secondary", html)


class SeoTests(TestCase):
    """Search tags on the public pages, the sitemap and robots.txt."""

    @classmethod
    def setUpTestData(cls):
        from accounts.models import CustomUser
        from backstage.models import Event, EventDateTime, Venue

        from .models import Block, PageBlock, WebPage

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        cls.photo = Image.objects.create(description="Ann", image="images/ann.jpg", image_type="headshot")
        cls.poster = Image.objects.create(description="Poster", image="images/poster.jpg", image_type="promotion")
        cls.actor = Person.objects.create(first_name="Ann", last_name="Actor", publish_consent=True, image=cls.photo, biography="<p>Ann loves <b>panto</b>.</p><p>And tea.</p>")
        cls.actor.roles.add(Role.objects.get_or_create(name="Actor")[0])
        cls.nobody = Person.objects.create(first_name="No", last_name="Photo")  # an actor with no photo: no public page
        cls.nobody.roles.add(Role.objects.get(name="Actor"))
        cls.stage = Production.objects.create(title="A Stage Play", type="stage", published=True, description="<p>A funny play, with \"quotes\" & more.</p>")
        ProductionImage.objects.create(production=cls.stage, image=cls.poster, is_default=True)
        cls.radio = Production.objects.create(title="A Radio Play", type="radio", published=True, description="Listen to this.")
        cls.published = Event.objects.create(event_type="performance")
        EventDateTime.objects.create(event=cls.published, datetime=timezone.now() + timedelta(days=10))
        cls.published.productions.add(cls.stage)
        cls.hidden = Event.objects.create(event_type="performance")  # of no production: not public
        cls.home = WebPage.objects.create(title="Home", slug="home")
        cls.about = WebPage.objects.create(title="About us", slug="about")
        cls.draft = WebPage.objects.create(title="About us (copy)", slug="about-copy", copied_from=cls.about)
        text = Block.objects.create(name="About text", block_type="text", text="<p>We make <i>theatre</i> in Surrey.</p>")
        PageBlock.objects.create(page=cls.about, block=text, position=1)

    def tags(self, url):
        import re

        html = self.client.get(url).content.decode()
        return html, {
            "canonical": (re.search(r'<link rel="canonical" href="([^"]*)"', html) or [None, None])[1],
            "description": (re.search(r'<meta name="description" content="([^"]*)"', html) or [None, None])[1],
            "og_title": (re.search(r'<meta property="og:title" content="([^"]*)"', html) or [None, None])[1],
            "og_image": (re.search(r'<meta property="og:image" content="([^"]*)"', html) or [None, None])[1],
            "og_type": (re.search(r'<meta property="og:type" content="([^"]*)"', html) or [None, None])[1],
            "robots": (re.search(r'<meta name="robots" content="([^"]*)"', html) or [None, None])[1],
        }

    # ---- plain text descriptions
    def test_plain_text_removes_tags_keeps_the_words_apart_and_cuts_at_a_word(self):
        from .seo import plain_text

        self.assertEqual(plain_text("<p>One</p><p>Two &amp; three</p>"), "One Two & three")
        self.assertEqual(plain_text(""), "")
        cut = plain_text("word " * 100, 20)
        self.assertLessEqual(len(cut), 20)
        self.assertTrue(cut.endswith("word\u2026"))

    # ---- tags on the public pages
    def test_a_production_page_has_its_description_poster_and_canonical_address(self):
        _, tags = self.tags(reverse("public-production", args=[self.stage.pk]) + "?utm_source=x")
        self.assertEqual(tags["canonical"], f"http://testserver/productions/{self.stage.pk}/")  # no query
        self.assertEqual(tags["description"], "A funny play, with &quot;quotes&quot; &amp; more.")
        self.assertEqual(tags["og_title"], "A Stage Play")
        self.assertEqual(tags["og_image"], "http://testserver/media/images/poster.jpg")
        self.assertIsNone(tags["robots"])  # public pages are for the search engines

    def test_a_radio_play_has_its_production_page_as_its_address(self):
        url = reverse("public-production", args=[self.radio.pk])
        self.assertEqual(self.tags(url)[1]["canonical"], f"http://testserver{url}")

    def test_a_person_page_uses_the_biography_and_photo(self):
        _, tags = self.tags(reverse("public-actor", args=[self.actor.pk]) + f"?production={self.stage.pk}")
        self.assertEqual(tags["canonical"], f"http://testserver/actors/{self.actor.pk}/")
        self.assertEqual(tags["description"], "Ann loves panto. And tea.")
        self.assertEqual(tags["og_type"], "profile")
        self.assertEqual(tags["og_image"], "http://testserver/media/images/ann.jpg")

    def test_a_page_from_the_editor_describes_itself_from_its_text(self):
        _, tags = self.tags(reverse("webpage", args=["about"]))
        self.assertEqual(tags["og_title"], "About us")
        self.assertEqual(tags["description"], "We make theatre in Surrey.")
        self.assertIsNone(tags["robots"])

    def test_a_copy_being_worked_on_is_not_for_the_search_engines(self):
        self.assertEqual(self.tags(reverse("webpage", args=["about-copy"]))[1]["robots"], "noindex, nofollow")

    def test_the_home_page_is_the_root_whichever_address_it_was_reached_by(self):
        self.assertEqual(self.tags("/")[1]["canonical"], "http://testserver/")
        self.assertEqual(self.tags(reverse("webpage", args=["home"]))[1]["canonical"], "http://testserver/")
        self.assertEqual(self.tags("/")[1]["og_title"], "Upstage Surrey")

    def test_pages_without_a_description_get_the_sites(self):
        from django.conf import settings

        _, tags = self.tags(reverse("webpage", args=["home"]))
        self.assertEqual(tags["description"], settings.SITE_DESCRIPTION)

    def test_the_other_public_pages_have_tags(self):
        for name in ("public-actors", "radio-archive", "auditions"):
            html, tags = self.tags(reverse(name))
            self.assertTrue(tags["canonical"].endswith(reverse(name)), name)
            self.assertTrue(tags["description"], name)
            self.assertIsNone(tags["robots"], name)
        self.assertIn(self.stage.title, self.tags(reverse("public-event", args=[self.published.pk]))[1]["og_title"])

    # ---- keeping the rest out
    def test_backstage_and_account_pages_are_not_for_the_search_engines(self):
        self.client.force_login(self.user)
        for url in (reverse("actor-list"), reverse("production-list"), reverse("page-list"), reverse("password_change")):
            html, tags = self.tags(url)
            self.assertEqual(tags["robots"], "noindex, nofollow", url)
            self.assertIsNone(tags["canonical"], url)
        self.client.logout()
        self.assertEqual(self.tags(reverse("login"))[1]["robots"], "noindex, nofollow")

    # ---- robots.txt and the sitemap
    def test_robots_txt_is_public_keeps_the_crawlers_out_of_backstage_and_names_the_sitemap(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain")
        text = response.content.decode()
        for path in ("/backstage/", "/admin/", "/accounts/", "/pages/"):
            self.assertIn(f"Disallow: {path}", text)
        self.assertNotIn("Disallow: /\n", text)
        self.assertIn("Sitemap: http://testserver/sitemap.xml", text)

    def test_the_sitemap_lists_the_public_pages_and_only_those(self):
        import re

        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        urls = set(re.findall(r"<loc>([^<]*)</loc>", response.content.decode()))
        base = "http://testserver"
        for expected in (
            f"{base}/", f"{base}/actors/", f"{base}/radio-archive/", f"{base}/auditions/",
            f"{base}/page/about/",
            f"{base}/productions/{self.stage.pk}/",
            f"{base}/productions/{self.radio.pk}/",
            f"{base}/events/{self.published.pk}/",
            f"{base}/actors/{self.actor.pk}/",
        ):
            self.assertIn(expected, urls)
        self.assertNotIn(f"{base}/radio-archive/{self.radio.pk}/", urls)  # that address only redirects
        self.assertNotIn(f"{base}/page/home/", urls)  # the home page is the root
        self.assertNotIn(f"{base}/page/about-copy/", urls)  # a copy still being worked on
        self.assertNotIn(f"{base}/events/{self.hidden.pk}/", urls)  # not published
        self.assertNotIn(f"{base}/actors/{self.nobody.pk}/", urls)  # no photo, so no page
        self.assertFalse([u for u in urls if "/backstage/" in u or "/admin/" in u])
        self.assertEqual(len(urls), len(re.findall(r"<loc>", response.content.decode())))  # none twice


    # ---- structured data and the sitemap's extra pages
    def json_ld(self, url):
        import json
        import re

        html = self.client.get(url).content.decode()
        found = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        return [json.loads(text) for text in found], html

    def test_script_json_cannot_end_the_script_element(self):
        import json

        from .seo import script_json

        text = script_json({"name": "</script><b>x & y"})
        self.assertNotIn("<", text)
        self.assertNotIn(">", text)
        self.assertEqual(json.loads(text), {"name": "</script><b>x & y"})

    def test_the_home_page_says_who_the_site_is(self):
        (data,), _ = self.json_ld("/")
        self.assertEqual(data["@type"], "PerformingGroup")
        self.assertEqual(data["name"], "Upstage Surrey")
        self.assertEqual(data["url"], "http://testserver/")

    def test_a_production_page_has_structured_data(self):
        (data,), html = self.json_ld(reverse("public-production", args=[self.stage.pk]))
        self.assertEqual(data["@type"], "CreativeWork")
        self.assertEqual(data["name"], "A Stage Play")
        self.assertEqual(data["description"], 'A funny play, with "quotes" & more.')
        self.assertEqual(data["image"], "http://testserver/media/images/poster.jpg")
        self.assertEqual(data["url"], f"http://testserver/productions/{self.stage.pk}/")

    def test_an_event_page_has_one_structured_event_for_each_date_with_its_venue(self):
        from backstage.models import EventDateTime, Venue

        self.published.venue = Venue.objects.create(name="The Barn", address="1 High Street\nEsher")
        self.published.save()
        EventDateTime.objects.create(event=self.published, datetime=timezone.now() + timedelta(days=11))
        (events,), _ = self.json_ld(reverse("public-event", args=[self.published.pk]))  # one script holding a list
        self.assertEqual(len(events), 2)
        self.assertEqual({e["@type"] for e in events}, {"TheaterEvent"})
        self.assertEqual({e["name"] for e in events}, {"A Stage Play"})
        self.assertEqual(len({e["startDate"] for e in events}), 2)
        self.assertEqual(events[0]["location"], {"@type": "Place", "name": "The Barn", "address": "1 High Street Esher"})

    def test_pages_with_nothing_to_describe_have_no_structured_data(self):
        self.assertEqual(self.json_ld(reverse("auditions"))[0], [])
        self.assertEqual(self.json_ld(reverse("public-actor", args=[self.actor.pk]))[0], [])

    def test_the_sitemap_has_the_category_pages_and_dates_for_events_and_productions(self):
        import re

        body = self.client.get("/sitemap.xml").content.decode()
        urls = set(re.findall(r"<loc>([^<]*)</loc>", body))
        for path in ("stage-shows", "films", "writers", "crew"):
            self.assertIn(f"http://testserver/{path}/", urls)
        event_entry = re.search(rf"<url><loc>http://testserver/events/{self.published.pk}/</loc>(.*?)</url>", body)
        self.assertIn("<lastmod>", event_entry.group(1))
        production_entry = re.search(rf"<url><loc>http://testserver/productions/{self.stage.pk}/</loc>(.*?)</url>", body)
        self.assertIn("<lastmod>", production_entry.group(1))
        radio_entry = re.search(rf"<url><loc>http://testserver/productions/{self.radio.pk}/</loc>(.*?)</url>", body)
        self.assertNotIn("<lastmod>", radio_entry.group(1))  # no dates, nothing to say

    def test_the_site_is_called_upstage_surrey_in_titles_and_previews(self):
        html = self.client.get(reverse("auditions")).content.decode()
        self.assertIn("<title>Auditions · Upstage Surrey</title>", html)
        self.assertIn('<meta property="og:site_name" content="Upstage Surrey">', html)
        self.assertNotIn("Upstage Theatre", html)

    def test_a_category_page_names_what_is_on_it_in_its_description(self):
        _, tags = self.tags(reverse("stage-shows"))
        self.assertEqual(tags["description"], "Stage shows from Upstage Surrey: A Stage Play.")
        _, tags = self.tags(reverse("films"))
        self.assertEqual(tags["description"], "Films from Upstage Surrey.")  # none yet

    def test_the_fonts_come_from_this_site(self):
        html = self.client.get(reverse("auditions")).content.decode()
        self.assertIn("css/fonts.css", html)
        self.assertIn("fonts/source-sans-3-normal-400.woff2", html)
        self.assertNotIn("googleapis", html)
        self.assertNotIn("gstatic", html)

    def test_a_performance_offers_tickets_for_dates_still_to_come(self):
        from backstage.models import EventDateTime, TicketSite

        self.published.ticket_site = TicketSite.objects.create(name="Tickets", url="https://tickets.example.com/show")
        self.published.save()
        EventDateTime.objects.create(event=self.published, datetime=timezone.now() - timedelta(days=5))
        (events,), _ = self.json_ld(reverse("public-event", args=[self.published.pk]))
        by_date = sorted(events, key=lambda e: e["startDate"])
        self.assertNotIn("offers", by_date[0])  # the past one
        self.assertEqual(by_date[1]["offers"]["url"], "https://tickets.example.com/show")
        self.assertEqual(by_date[1]["offers"]["@type"], "Offer")

    def test_the_sitemap_ranks_what_is_still_to_come_above_what_is_over(self):
        import re

        from backstage.models import Event, EventDateTime

        over = Event.objects.create(event_type="performance")
        over.productions.add(self.stage)
        EventDateTime.objects.create(event=over, datetime=timezone.now() - timedelta(days=30))
        body = self.client.get("/sitemap.xml").content.decode()

        def entry(path):
            return re.search(rf"<url><loc>http://testserver{path}</loc>(.*?)</url>", body).group(1)

        upcoming = entry(f"/events/{self.published.pk}/")
        self.assertIn("<priority>0.6</priority>", upcoming)
        self.assertIn("<changefreq>weekly</changefreq>", upcoming)
        past = entry(f"/events/{over.pk}/")
        self.assertIn("<priority>0.3</priority>", past)
        self.assertIn("<changefreq>yearly</changefreq>", past)
        self.assertIn("<priority>0.7</priority>", entry(f"/productions/{self.stage.pk}/"))
        self.assertIn("<priority>0.5</priority>", entry(f"/productions/{self.radio.pk}/"))

class MediaCacheTests(TestCase):
    """Uploaded files tell browsers how long they may be kept."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from django.test import override_settings

        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        (Path(self.media.name) / "images").mkdir()
        (Path(self.media.name) / "images" / "poster.txt").write_text("poster")
        override = override_settings(MEDIA_ROOT=self.media.name, MEDIA_CACHE_SECONDS=604800)
        override.enable()
        self.addCleanup(override.disable)

    def get(self, path, **extra):
        """The file's response, closed at the end of the test (Windows cannot delete a file that is still open)."""
        response = self.client.get(path, **extra)
        self.addCleanup(response.close)
        return response

    def test_the_live_site_lets_browsers_and_shared_caches_keep_a_file_for_a_week(self):
        response = self.get("/media/images/poster.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"public", "max-age=604800"})
        self.assertIn("Last-Modified", response.headers)

    def test_a_browser_asking_whether_it_changed_is_told_it_has_not(self):
        first = self.get("/media/images/poster.txt")
        again = self.get("/media/images/poster.txt", headers={"If-Modified-Since": first["Last-Modified"]})
        self.assertEqual(again.status_code, 304)
        self.assertIn("max-age=604800", again["Cache-Control"])

    def test_a_missing_file_is_not_cached(self):
        response = self.get("/media/images/nothing.txt")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("max-age", response.headers.get("Cache-Control", ""))

    def test_the_sandbox_keeps_files_private_and_for_an_hour_at_most(self):
        from django.test import RequestFactory, override_settings

        from config.urls import media_file

        with override_settings(SITE_MODE="sandbox"):
            response = media_file(RequestFactory().get("/media/images/poster.txt"), "images/poster.txt")
        self.addCleanup(response.close)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "max-age=3600"})


class GalleryTests(TestCase):
    """A production's gallery: resized copies of its Gallery images, laid out by shape."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from django.test import override_settings

        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.root = Path(self.media.name)
        (self.root / "images").mkdir()
        override = override_settings(MEDIA_ROOT=self.media.name)
        override.enable()
        self.addCleanup(override.disable)
        self.production = Production.objects.create(title="The Play", type="stage", published=True)

    def make(self, name, size, kind="gallery", mode="RGB", description="", exif=None):
        """An image in the library with a real file of that size."""
        from PIL import Image as PILImage

        picture = PILImage.new(mode, size, (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30))
        path = self.root / "images" / name
        if exif is not None:
            picture.save(path, exif=exif)
        else:
            picture.save(path)
        return Image.objects.create(image=f"images/{name}", description=description, image_type=kind)

    def link(self, image, default=False):
        return ProductionImage.objects.create(production=self.production, image=image, is_default=default)

    def size_of(self, name):
        from PIL import Image as PILImage

        with PILImage.open(self.root / name) as picture:
            return picture.size

    def test_a_picture_on_its_own_is_centred(self):
        url = reverse("public-production", args=[self.production.pk])
        self.link(self.make("cover.jpg", (400, 300), kind="production"), default=True)
        self.link(self.make("one.jpg", (900, 1200)))
        self.assertContains(self.client.get(url), "md:col-start-2 lg:col-start-3")
        self.link(self.make("two.jpg", (900, 1200)))
        self.assertNotContains(self.client.get(url), "md:col-start")
        self.production.images.exclude(is_default=True).delete()
        self.link(self.make("wide.jpg", (1500, 1000)))
        response = self.client.get(url)
        self.assertContains(response, "lg:col-start-2")
        self.assertNotContains(response, "md:col-start")

    def test_two_portraits_are_centred(self):
        url = reverse("public-production", args=[self.production.pk])
        self.link(self.make("cover.jpg", (400, 300), kind="production"), default=True)
        self.link(self.make("one.jpg", (900, 1200)))
        two = self.link(self.make("two.jpg", (900, 1200)))
        self.assertContains(self.client.get(url), "lg:col-start-2", count=1)  # the first one: the other follows it
        self.link(self.make("three.jpg", (900, 1200)))
        self.assertNotContains(self.client.get(url), "col-start")
        self.production.images.exclude(is_default=True).exclude(pk=two.pk).delete()
        self.link(self.make("wide.jpg", (1500, 1000)))
        self.assertNotContains(self.client.get(url), "col-start")  # a portrait and a landscape fill the row

    # ---- the resized copies
    def test_a_portrait_is_shrunk_to_fit_600_by_800_and_a_landscape_to_1200_by_800(self):
        from backstage.renditions import make_rendition

        name, kind = make_rendition(self.make("tall.jpg", (900, 1200)))
        self.assertEqual((kind, self.size_of(name)), ("portrait", (600, 800)))
        self.assertTrue(name.startswith("renditions/gallery/") and name.endswith("-p.jpg"))
        name, kind = make_rendition(self.make("wide.jpg", (3000, 2000)))
        self.assertEqual((kind, self.size_of(name)), ("landscape", (1200, 800)))
        self.assertTrue(name.endswith("-l.jpg"))

    def test_a_small_photo_is_not_enlarged_and_the_original_is_left_alone(self):
        from backstage.renditions import make_rendition

        image = self.make("small.jpg", (200, 300))
        name, _ = make_rendition(image)
        self.assertEqual(self.size_of(name), (200, 300))
        self.assertEqual(self.size_of("images/small.jpg"), (200, 300))

    def test_squarish_photos_are_portraits_and_clearly_wide_ones_landscapes(self):
        from backstage.renditions import make_rendition

        self.assertEqual(make_rendition(self.make("square.jpg", (500, 500)))[1], "portrait")
        self.assertEqual(make_rendition(self.make("almost.jpg", (1140, 1000)))[1], "portrait")
        self.assertEqual(make_rendition(self.make("wideish.jpg", (1150, 1000)))[1], "landscape")

    def test_a_phone_photo_turned_by_its_rotation_flag_is_judged_by_the_shape_people_see(self):
        from PIL import Image as PILImage

        from backstage.renditions import make_rendition

        exif = PILImage.Exif()
        exif[0x0112] = 6  # rotate 90 degrees: a 1200 x 900 file is an upright 900 x 1200 photo
        name, kind = make_rendition(self.make("phone.jpg", (1200, 900), exif=exif))
        self.assertEqual((kind, self.size_of(name)), ("portrait", (600, 800)))

    def test_a_transparent_png_becomes_a_jpeg_with_a_white_background(self):
        from PIL import Image as PILImage

        from backstage.renditions import make_rendition

        name, _ = make_rendition(self.make("logo.png", (400, 600), mode="RGBA"))
        with PILImage.open(self.root / name) as copy:
            self.assertEqual(copy.format, "JPEG")
            self.assertTrue(all(value > 240 for value in copy.getpixel((10, 10))))

    def test_the_copy_is_made_when_a_gallery_image_is_saved_and_only_once(self):
        from backstage.renditions import existing_rendition, make_rendition

        image = self.make("tall.jpg", (900, 1200))
        found = existing_rendition(image)
        self.assertIsNotNone(found)  # made by saving it
        self.assertEqual(make_rendition(image), found)  # not made again
        self.assertEqual(len(list((self.root / "renditions" / "gallery").iterdir())), 1)
        other = self.make("other.jpg", (900, 1200), kind="production")
        self.assertIsNone(existing_rendition(other))  # only gallery images get one when saved

    def test_a_new_file_for_an_image_gets_a_new_copy(self):
        from backstage.renditions import make_rendition

        image = self.make("tall.jpg", (900, 1200))
        first = make_rendition(image)[0]
        self.make("tall2.jpg", (900, 1200))
        image.image.name = "images/tall2.jpg"
        self.assertNotEqual(make_rendition(image)[0], first)

    def test_the_copy_goes_with_its_image(self):
        from backstage.renditions import existing_rendition

        image = self.make("tall.jpg", (900, 1200))
        name = existing_rendition(image)[0]
        self.assertTrue((self.root / name).exists())
        image.delete()
        self.assertFalse((self.root / name).exists())

    def test_an_image_whose_file_is_missing_or_broken_is_left_out_without_an_error(self):
        from backstage.renditions import gallery_items

        missing = Image.objects.create(image="images/gone.jpg", image_type="gallery")
        (self.root / "images" / "broken.jpg").write_text("not a picture")
        broken = Image.objects.create(image="images/broken.jpg", image_type="gallery")
        good = self.make("tall.jpg", (900, 1200))
        self.assertEqual([item["image"] for item in gallery_items([missing, broken, good])], [good])

    # ---- the public page
    def page(self, url=None):
        return self.client.get(url or reverse("public-production", args=[self.production.pk])).content.decode()

    def test_the_page_lays_out_the_gallery_images_by_shape_in_the_order_they_were_added(self):
        import re

        cover = self.make("cover.jpg", (800, 600), kind="production", description="Cover")
        self.link(cover, default=True)
        self.link(self.make("a.jpg", (900, 1200), description="First"))
        self.link(self.make("b.jpg", (3000, 2000), description="Second"))
        self.link(self.make("c.jpg", (900, 1200), description="Third"))
        self.link(self.make("d.jpg", (900, 1200), kind="other", description="Not gallery"))
        html = self.page()
        items = re.findall(r'<li class="([^"]*)">\s*<a href="([^"]*)"[^>]*>\s*<img src="([^"]*)" alt="([^"]*)"', html)
        self.assertEqual([alt for _, _, _, alt in items], ["First", "Second", "Third"])
        classes = [c for c, _, _, _ in items]
        self.assertIn("lg:col-span-2", classes[0])
        self.assertIn("md:col-span-2", classes[0])
        self.assertIn("lg:col-span-4", classes[1])
        self.assertIn("md:col-span-4", classes[1])
        self.assertIn("lg:col-span-2", classes[2])
        for _, full, small, _ in items:
            self.assertTrue(full.startswith("/media/images/"))  # the picture itself is a click away
            self.assertTrue(small.startswith("/media/renditions/gallery/"))  # the page shows the resized copy
        self.assertNotIn("Not gallery", html)
        self.assertIn("grid-cols-1", html)  # one across on a mobile

    def test_the_image_shown_at_the_top_of_the_page_is_not_repeated_in_the_gallery(self):
        top = self.make("top.jpg", (900, 1200), description="Top")
        self.link(top, default=True)
        self.link(self.make("a.jpg", (900, 1200), description="Other"))
        html = self.page()
        self.assertEqual(html.count('alt="Top"'), 1)  # only the top of the page
        self.assertIn('alt="Other"', html)

    def test_no_gallery_images_no_gallery(self):
        self.link(self.make("cover.jpg", (800, 600), kind="production"), default=True)
        self.assertNotIn('aria-label="Gallery"', self.page())

    def test_the_gallery_can_be_switched_off_and_is_in_the_preview_when_ticked(self):
        self.link(self.make("cover.jpg", (800, 600), kind="production"), default=True)
        self.link(self.make("a.jpg", (900, 1200), description="First"))
        self.assertIn('aria-label="Gallery"', self.page())
        self.production.public_hidden_parts = ["gallery"]
        self.production.save()
        self.assertNotIn('aria-label="Gallery"', self.page())
        url = reverse("public-production", args=[self.production.pk])
        self.assertIn('aria-label="Gallery"', self.page(url + "?custom=1&show=gallery"))
        self.assertNotIn('aria-label="Gallery"', self.page(url + "?custom=1&show=title"))

    def test_the_gallery_copy_is_made_when_the_page_is_first_viewed_if_it_is_not_there_yet(self):
        import shutil

        self.link(self.make("cover.jpg", (800, 600), kind="production"), default=True)
        image = self.make("a.jpg", (900, 1200), description="First")
        self.link(image)
        shutil.rmtree(self.root / "renditions")  # an image uploaded before copies were made
        self.assertIn("/media/renditions/gallery/", self.page())
        self.assertEqual(len(list((self.root / "renditions" / "gallery").iterdir())), 1)


class FooterTests(TestCase):
    def test_the_footer_credits_ian_stewart_with_a_link_to_his_page(self):
        ian = Person.objects.create(pk=1, first_name="Ian", last_name="Stewart")
        response = self.client.get(reverse("auditions"))
        self.assertContains(response, f'Website design</span> <a href="{reverse("public-actor", args=[ian.pk])}"')
        self.assertNotContains(response, "Created by Ian")

    def test_the_footer_links_to_the_privacy_policy_page(self):
        response = self.client.get(reverse("auditions"))
        self.assertContains(response, '<a href="/page/privacy/" class="link link-hover text-violet-400">Privacy policy</a>')


class FaviconTests(TestCase):
    def test_pages_link_the_favicons_and_the_root_address_redirects_to_the_icon(self):
        html = self.client.get(reverse("auditions")).content.decode()
        for name in ("favicon.ico", "favicon-32.png", "favicon-16.png", "apple-touch-icon.png"):
            self.assertIn(f"favicon/{name}", html)
        response = self.client.get("/favicon.ico")
        self.assertIn("favicon/favicon.ico", response["Location"])
        self.assertIn(response.status_code, (301, 302))


class BlockGradientTests(TestCase):
    def block(self, **fields):
        from home.models import Block

        return Block(name="B", block_type="text", **fields)

    def test_background_css(self):
        self.assertEqual(self.block().background_css, "")
        self.assertEqual(self.block(background_colour="#112233").background_css, "background-color: #112233;")
        # A gradient colour on its own does nothing: there is nothing to fade from.
        self.assertEqual(self.block(background_colour_2="#445566").background_css, "")
        gradient = self.block(background_colour="#112233", background_colour_2="#445566", gradient_direction="to right")
        self.assertEqual(
            gradient.background_css,
            "background-color: #112233; background-image: linear-gradient(to right, #112233, #445566);",
        )

    def test_the_default_direction_is_top_to_bottom(self):
        self.assertIn("linear-gradient(to bottom,", self.block(background_colour="#112233", background_colour_2="#445566").background_css)

    def test_the_block_is_drawn_with_its_gradient(self):
        from django.template.loader import render_to_string

        block = self.block(title="T", text="<p>Hi</p>", background_colour="#112233", background_colour_2="#445566")
        self.assertIn("linear-gradient(to bottom, #112233, #445566)", render_to_string("home/blocks/text.html", {"block": block}))

    def test_the_form_saves_the_gradient_and_the_direction_is_optional(self):
        from accounts.models import CustomUser
        from home.models import Block, WebPage

        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        page = WebPage.objects.create(title="About", slug="about")
        data = {
            "name": "Fade", "block_type": "text", "title": "", "subtitle": "", "text": "<p>Hi</p>", "layout": "text_left",
            "image_size": "medium", "background_colour": "#112233", "background_colour_2": "#445566", "text_colour": "", "url": "",
            "col-TOTAL_FORMS": "4", "col-INITIAL_FORMS": "0", "col-MIN_NUM_FORMS": "0", "col-MAX_NUM_FORMS": "4",
        }
        self.assertEqual(self.client.post(reverse("block-create", args=[page.pk]), data).status_code, 302)
        block = Block.objects.get(name="Fade")
        self.assertEqual((block.background_colour_2, block.gradient_direction), ("#445566", "to bottom"))
        data.update(name="Diagonal", gradient_direction="to bottom right")
        self.client.post(reverse("block-create", args=[page.pk]), data)
        self.assertEqual(Block.objects.get(name="Diagonal").gradient_direction, "to bottom right")

    def test_a_copy_keeps_the_gradient(self):
        from home.models import Block

        block = Block.objects.create(
            name="B", block_type="text", text="<p>x</p>", background_colour="#112233", background_colour_2="#445566",
            gradient_direction="to right",
        )
        copy = block.copy()
        self.assertEqual((copy.background_colour_2, copy.gradient_direction), ("#445566", "to right"))


class CentreHeadingTests(TestCase):
    """A text block can centre its title and subtitle."""

    def render(self, centre):
        from home.models import Block

        block = Block.objects.create(name="T", block_type="text", title="Hello", subtitle="There", centre_heading=centre)
        return render_to_string("home/blocks/_heading.html", {"block": block})

    def test_centred_only_when_ticked(self):
        self.assertIn("text-center", self.render(True))
        self.assertNotIn("text-center", self.render(False))


class WidescreenBannerTests(TestCase):
    """A block's title can be a band across the whole screen, in the block's gradient and text colours."""

    def render(self, public_page=True, **fields):
        from home.models import Block

        fields.setdefault("title", "Hello")
        block = Block.objects.create(name="T", block_type="text", subtitle="There", **fields)
        return render_to_string("home/blocks/_heading.html", {"block": block, "public_page": public_page})

    def test_a_banner_runs_the_full_width_in_the_blocks_colours(self):
        html = self.render(
            widescreen_banner=True, background_colour="#112233", background_colour_2="#445566", text_colour="#ffeedd"
        )
        self.assertIn("data-widescreen-banner", html)
        self.assertIn("full-bleed", html)
        self.assertIn("linear-gradient(to bottom, #112233, #445566)", html)
        self.assertIn("color: #ffeedd", html)
        self.assertIn("Hello", html)
        self.assertIn("There", html)

    def test_title_gradient_fades_the_banner_to_black_only_beyond_the_content_width(self):
        html = self.render(
            widescreen_banner=True, title_gradient=True, background_colour="#112233", background_colour_2="#445566"
        )
        self.assertIn(
            "linear-gradient(to right, #000000, #112233 calc(50% - 36rem), #112233 calc(50% + 36rem), #000000)", html
        )
        self.assertNotIn("#445566", html)  # the block's own second colour is not used

    def test_title_gradient_uses_the_title_background_or_else_the_theme_colour(self):
        html = self.render(widescreen_banner=True, title_gradient=True, title_background="#123456", background_colour="#112233")
        self.assertIn("#123456 calc(50% - 36rem)", html)
        self.assertNotIn("#112233", html)
        html = self.render(widescreen_banner=True, title_gradient=True)
        self.assertIn("var(--color-base-200) calc(50% - 36rem)", html)

    def test_title_gradient_does_nothing_without_a_widescreen_banner(self):
        html = self.render(title_gradient=True, background_colour="#112233")
        self.assertNotIn("calc(50% - 36rem)", html)

    def test_the_title_gradient_box_is_in_the_form_after_the_banner_box(self):
        from home.models import WebPage

        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        page = WebPage.objects.create(title="About", slug="about")
        html = self.client.get(reverse("block-create", args=[page.pk])).content.decode()
        self.assertIn('name="title_gradient"', html)
        self.assertLess(html.index('name="widescreen_banner"'), html.index('name="title_gradient"'))

    def test_the_subtitle_is_not_in_the_banner_but_the_first_line_of_the_content(self):
        html = self.render(widescreen_banner=True, background_colour="#112233")
        band = html[html.index("<header"):html.index("</header>")]
        self.assertIn("Hello", band)
        self.assertNotIn("There", band)
        self.assertIn("There", html[html.index("</header>"):])  # under the band, in the content

    def test_a_banner_without_a_title_has_no_band_but_still_shows_the_subtitle(self):
        html = self.render(widescreen_banner=True, title="")
        self.assertNotIn("data-widescreen-banner", html)
        self.assertIn("There", html)

    def test_the_title_colour_and_background_win_in_a_banner(self):
        html = self.render(
            widescreen_banner=True, background_colour="#112233", text_colour="#ffeedd",
            title_colour="#abcdef", title_background="#123456",
        )
        self.assertIn("background-color: #123456", html)
        self.assertNotIn("#112233", html)
        self.assertIn("color: #abcdef", html)
        self.assertNotIn("#ffeedd", html)

    def test_a_plain_title_can_have_its_own_colour_and_background(self):
        html = self.render(title_colour="#abcdef", title_background="#123456")
        self.assertIn("background-color: #123456; color: #abcdef;", html)
        self.assertIn("rounded-box", html)
        plain = self.render()
        self.assertNotIn("style=", plain)

    def test_the_form_shows_each_colour_with_a_change_button(self):
        from accounts.models import CustomUser
        from home.models import WebPage

        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        page = WebPage.objects.create(title="About", slug="about")
        response = self.client.get(reverse("block-create", args=[page.pk]))
        for name in ("background_colour", "background_colour_2", "text_colour", "title_colour", "title_background", "card_background"):
            self.assertContains(response, f'name="{name}"')
        self.assertContains(response, "data-modal", count=7)  # the six fields, plus the script's own test

    def test_without_a_colour_the_banner_uses_the_theme_colour(self):
        html = self.render(widescreen_banner=True)
        self.assertIn("bg-base-200", html)
        self.assertNotIn("#000000", html)

    def test_it_is_off_unless_ticked_and_only_on_a_public_page(self):
        self.assertNotIn("data-widescreen-banner", self.render(widescreen_banner=False))
        self.assertNotIn("data-widescreen-banner", self.render(public_page=False, widescreen_banner=True))
        self.assertIn("Hello", self.render(public_page=False, widescreen_banner=True))  # still shows the title

    def test_the_banner_can_be_centred(self):
        self.assertIn("text-center", self.render(widescreen_banner=True, centre_heading=True))
        self.assertNotIn("text-center", self.render(widescreen_banner=True, centre_heading=False))

    def test_the_form_has_the_box_after_centre_the_title(self):
        from django.urls import reverse
        from home.models import WebPage

        page = WebPage.objects.create(title="P", slug="p")
        self.client.force_login(backstage_user("m", "m@example.com", "a-Long-pa55word!"))
        html = self.client.get(reverse("block-create", args=[page.pk])).content.decode()
        self.assertIn("Widescreen banner", html)
        self.assertLess(html.index('name="centre_heading"'), html.index('name="widescreen_banner"'))

    def test_a_public_page_draws_the_banner(self):
        from home.models import Block, PageBlock, WebPage

        page = WebPage.objects.create(title="Banner", slug="banner")
        block = Block.objects.create(name="B", block_type="text", title="Big title", widescreen_banner=True)
        PageBlock.objects.create(page=page, block=block, position=1)
        response = self.client.get(reverse("webpage", args=["banner"]))
        self.assertContains(response, "data-widescreen-banner")


class CentreHeadingFormTests(TestCase):
    """The block form offers the centre-heading tick box."""

    def test_form_has_the_checkbox(self):
        from django.urls import reverse
        from accounts.models import CustomUser
        from home.models import WebPage

        page = WebPage.objects.create(title="P", slug="p")
        self.client.force_login(backstage_user("m", "m@example.com", "a-Long-pa55word!"))
        response = self.client.get(reverse("block-create", args=[page.pk]))
        self.assertContains(response, 'name="centre_heading"')


class TextBlockOptionalTextTests(TestCase):
    """A text block's text is optional, and it can run the full width of a public page."""

    def make(self, **kwargs):
        from home.models import Block

        return Block(name="T", block_type="text", **kwargs)

    def test_a_text_block_needs_a_title_subtitle_or_text(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self.make().full_clean()
        self.make(title="Just a title").full_clean()
        self.make(subtitle="Just a subtitle").full_clean()
        self.make(text="<p>Just text</p>").full_clean()

    def test_other_blocks_still_need_text(self):
        from django.core.exceptions import ValidationError
        from home.models import Block

        with self.assertRaises(ValidationError):
            Block(name="S", block_type="split", title="x").full_clean()

    def test_full_width_only_on_a_public_page(self):
        block = self.make(title="Wide", full_width=True)
        block.save()
        self.assertIn("full-bleed", render_to_string(block.template, {"block": block, "public_page": True}))
        self.assertNotIn("full-bleed", render_to_string(block.template, {"block": block}))
        self.assertNotIn("prose", render_to_string(block.template, {"block": block, "public_page": True}))


class AwaitingArchiveTests(TestCase):
    MESSAGE = "Not yet in the Brooklands Radio archive. Please try later."

    def setUp(self):
        from unittest import mock
        patch = mock.patch("scraper.scrape.find_brooklands_play", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def play(self, days, url=""):
        play = Production.objects.create(title="Some Play")
        play.set_broadcast(timezone.now() + timedelta(days=days))
        if url:
            event = play.broadcast_event()
            event.listen_url = url
            event.save()
        return play

    def test_a_broadcast_play_without_a_url_shows_the_message_on_both_pages(self):
        play = self.play(-1)
        for name in ("public-production",):
            with self.subTest(name):
                response = self.client.get(reverse(name, args=[play.pk]))
                self.assertContains(response, self.MESSAGE)
                self.assertNotContains(response, "Listen now")

    def test_a_play_with_a_url_shows_the_player_not_the_message(self):
        play = self.play(-1, url="https://x.example/a.mp3")
        response = self.client.get(reverse("public-production", args=[play.pk]))
        self.assertContains(response, 'src="https://x.example/a.mp3"')
        self.assertNotContains(response, self.MESSAGE)

    def test_a_play_not_yet_broadcast_shows_neither(self):
        response = self.client.get(reverse("public-production", args=[self.play(5).pk]))
        self.assertNotContains(response, self.MESSAGE)
        self.assertNotContains(response, "Listen now")


class ProductionPageBlocksTests(TestCase):
    """Blocks added to a production's public page."""

    def setUp(self):
        from accounts.models import CustomUser

        self.client.force_login(backstage_user(username="u", password="p", is_staff=True))
        self.production = Production.objects.create(title="The Play")
        self.public = reverse("public-production", args=[self.production.pk])

    def add(self, name, block_type="text", text="", **fields):
        from home.models import Block, WebPage

        block = Block.objects.create(name=name, block_type=block_type, text=text, **fields)
        WebPage.for_production(self.production).add_block(block)
        return block

    def test_the_editor_opens_the_productions_own_page_of_blocks_and_makes_it_once(self):
        from home.models import WebPage

        url = reverse("production-blocks", args=[self.production.pk])
        first = self.client.get(url)
        page = WebPage.objects.get(production=self.production)
        self.assertRedirects(first, reverse("page-edit", args=[page.pk]))
        self.client.get(url)
        self.assertEqual(WebPage.objects.filter(production=self.production).count(), 1)

    def test_the_editor_goes_back_to_the_public_view_tab_and_has_no_page_details(self):
        from home.models import WebPage

        page = WebPage.for_production(self.production)
        html = self.client.get(reverse("page-edit", args=[page.pk])).content.decode()
        self.assertIn(reverse("production-public", args=[self.production.pk]), html)
        self.assertNotIn("Page details", html)  # no title and address to change
        self.assertIn(reverse("block-create", args=[page.pk]), html)

    def test_the_public_tab_links_to_the_editor(self):
        html = self.client.get(reverse("production-public", args=[self.production.pk])).content.decode()
        self.assertIn(reverse("production-blocks", args=[self.production.pk]), html)

    def test_the_blocks_show_on_the_public_page_in_order_after_the_cast_and_team(self):
        from backstage.models import Cast, Person

        Cast.objects.create(production=self.production, character_name="Hamlet", actor=Person.objects.create(first_name="Ann", last_name="Actor"))
        self.production.set_broadcast(timezone.now() - timedelta(days=30))
        self.add("One", text="<p>First block text</p>")
        self.add("Two", text="<p>Second block text</p>")
        html = self.client.get(self.public).content.decode()
        self.assertLess(html.index("Hamlet"), html.index("First block text"))
        self.assertLess(html.index("First block text"), html.index("Second block text"))

    def test_a_production_without_blocks_is_unchanged_and_a_contact_block_is_not_offered(self):
        self.assertEqual(self.client.get(self.public).status_code, 200)
        self.add("Contact", block_type="contact")
        self.assertNotIn("contact-", self.client.get(self.public).content.decode())

    def test_the_productions_page_is_not_one_of_the_sites_pages(self):
        from home.models import WebPage

        page = WebPage.for_production(self.production)
        self.assertNotIn(page, self.client.get(reverse("page-list")).context["pages"])
        self.assertEqual(self.client.get(reverse("webpage", args=[page.slug])).status_code, 404)
        from home.sitemaps import WebPageSitemap

        self.assertNotIn(page, list(WebPageSitemap().items()))

    def test_deleting_the_production_deletes_its_page(self):
        from home.models import WebPage

        WebPage.for_production(self.production)
        self.production.delete()
        self.assertFalse(WebPage.objects.filter(slug__startswith="production-").exists())


class UnpublishedProductionTests(TestCase):
    """An unpublished production has no public page or listing, except that an upcoming audition is always listed."""

    def setUp(self):
        from backstage.models import Event, EventDateTime

        self.draft = Production.objects.create(title="Draft Play", type="stage")
        event = Event.objects.create(event_type="audition")
        event.productions.add(self.draft)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        self.event = event

    def test_the_public_page_is_not_found_for_the_public_but_open_to_a_logged_in_user(self):
        url = reverse("public-production", args=[self.draft.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse("public-event", args=[self.event.pk])).status_code, 404)

    def test_it_is_in_no_listing_or_the_sitemap_but_is_under_auditions(self):
        self.assertNotIn(self.draft, self.client.get(reverse("stage-shows")).context["productions"])
        self.assertNotIn(f"/productions/{self.draft.pk}/", self.client.get("/sitemap.xml").content.decode())
        self.assertContains(self.client.get(reverse("auditions")), "Draft Play")
        self.assertEqual(self.client.get(reverse("audition-detail", args=[self.draft.pk])).status_code, 200)

    def test_publishing_it_puts_it_in_the_listing(self):
        self.draft.published = True
        self.draft.save()
        self.assertIn(self.draft, self.client.get(reverse("stage-shows")).context["productions"])


class MovedPageTests(TestCase):
    def test_it_is_public_shows_the_logo_and_message_and_goes_home_after_10_seconds(self):
        from backstage.context_processors import NAVBAR_LOGO_DESCRIPTION

        Image.objects.create(description=NAVBAR_LOGO_DESCRIPTION, image="images/logo.png", image_type="logo")
        response = self.client.get("/redirect/")
        for text in ("images/logo.png", "We have a new website and have moved to", 'href="https://upstagesurrey.co.uk/"', "Please update your bookmarks.",
                     "You will be taken to our new site in 10 seconds.", 'content="10; url=/"'):
            self.assertContains(response, text)


class BackstageLinkTests(TestCase):
    """The public navbar's Backstage link goes to the backstage version of the page being shown."""

    def setUp(self):
        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))

    def assert_link(self, public, expected):
        response = self.client.get(public)
        self.assertEqual(response.context["backstage_url"], expected, public)
        self.assertContains(response, f'href="{expected.replace("&", "&amp;")}"')

    def test_each_page_has_its_backstage_version(self):
        play = Production.objects.create(title="Play", type="stage", published=True)
        productions = reverse("production-list")
        self.assert_link(reverse("stage-shows"), f"{productions}?type=stage&published=published")
        self.assert_link(reverse("films"), f"{productions}?type=film&published=published")
        self.assert_link(reverse("radio-archive"), f"{productions}?type=radio&published=published")
        self.assert_link(reverse("radio-archive") + "?q=drive", f"{productions}?type=radio&published=published&q=drive")
        self.assert_link(reverse("public-production", args=[play.pk]), reverse("production-detail", args=[play.pk]))
        self.assert_link(reverse("auditions"), reverse("backstage-auditions"))
        self.assert_link(reverse("public-writers"), productions)

    def test_an_actors_public_page_goes_to_their_backstage_page(self):
        from backstage.models import Person

        image = Image.objects.create(description="Face", image="images/face.jpg", image_type="headshot")
        actor = Person.objects.create(
            first_name="Ann", last_name="Actor", image=image, publish_consent=True,
            biography="An actor.",
        )
        actor.roles.add(Role.objects.get_or_create(name="Actor")[0])
        Cast.objects.create(production=Production.objects.create(title="Play", published=True), actor=actor, character_name="Hamlet")
        self.assert_link(reverse("public-actor", args=[actor.pk]), reverse("person-detail", args=[actor.pk]))


class PublicLinkTests(TestCase):
    """The logo of the backstage navbar goes to the public version of the page being shown."""

    def setUp(self):
        self.client.force_login(backstage_user("member", "member@example.com", "a-Long-pa55word!"))

    def assert_link(self, backstage, expected):
        response = self.client.get(backstage)
        self.assertEqual((response.status_code, response.context and response.context["public_url"]), (200, expected), backstage)
        self.assertContains(response, f'href="{expected}" aria-label="Home"')

    def test_each_page_has_its_public_version(self):
        play = Production.objects.create(title="Play", type="stage")
        productions = reverse("production-list")
        self.assert_link(f"{productions}?type=stage", reverse("stage-shows"))
        self.assert_link(f"{productions}?type=film&published=published", reverse("films"))
        self.assert_link(f"{productions}?type=radio&q=drive", reverse("radio-archive") + "?q=drive")
        for name in ("production-detail", "production-update", "production-images", "production-events", "production-cast",
                     "production-team", "production-public"):
            self.assert_link(reverse(name, args=[play.pk]), reverse("public-production", args=[play.pk]))
        blocks = self.client.get(reverse("production-blocks", args=[play.pk]))  # redirects to the page editor
        self.assert_link(blocks.url, reverse("public-production", args=[play.pk]))
        self.assert_link(reverse("backstage-auditions"), reverse("auditions"))
        self.assert_link(productions, reverse("home"))
        self.assert_link(reverse("actor-list"), reverse("home"))


class StageShowsListTests(TestCase):
    def production(self, title, when=None, publish="published", kind="performance", type="stage"):
        from backstage.models import Event, EventDateTime

        production = Production.objects.create(title=title, type=type, published=publish == "published")
        if when:
            event = Event.objects.create(event_type=kind)
            event.productions.add(production)
            EventDateTime.objects.create(event=event, datetime=when)
        return production

    def titles(self):
        return [p.title for p in self.client.get(reverse("stage-shows")).context["productions"]]

    def coming_soon(self):
        return [v["production"].title for v in self.client.get(reverse("stage-shows")).context["coming_soon"]]

    def test_shows_to_come_are_shown_in_full_before_the_archive_and_not_repeated(self):
        now = timezone.now()
        self.production("Later", now + timedelta(days=60))
        soon = self.production("Soon", now + timedelta(days=6))
        soon.description = "All about it."
        soon.save()
        self.production("Past", now - timedelta(days=30))
        self.production("Hidden", now + timedelta(days=5), publish="not_published")
        self.production("Audition only", now + timedelta(days=5), kind="audition")
        self.production("Film", now + timedelta(days=5), type="film")
        self.assertEqual(self.coming_soon(), ["Soon", "Later"])
        self.assertEqual(self.titles(), ["Past", "Audition only"])  # Hidden is not published
        html = self.client.get(reverse("stage-shows")).content.decode()
        self.assertLess(html.index("Coming soon"), html.index("All about it."))
        self.assertLess(html.index("All about it."), html.index("Stage show archive"))
        self.assertLess(html.index("Stage show archive"), html.index("Past</p>"))
        self.assertNotIn("Soon</p>", html)  # no card for it in the archive
        # Coming soon is the page's heading, in place of Stage shows.
        headings = re.findall(r"<h1[^>]*>([^<]*)</h1>", html)
        self.assertEqual(headings, ["Coming soon"])
        # Both headings are centred, in the same size.
        self.assertIn('<h1 class="mb-6 text-center text-3xl font-bold">', html)
        self.assertIn('<h2 class="mb-6 text-center text-3xl font-bold">Stage show archive</h2>', html)
        self.assertEqual(html.count("Coming soon"), 1)

    def test_with_nothing_to_come_there_are_no_sub_headings(self):
        self.production("Past", timezone.now() - timedelta(days=30))
        response = self.client.get(reverse("stage-shows"))
        self.assertNotContains(response, "Coming soon")
        self.assertNotContains(response, "Stage show archive")
        self.assertContains(response, ">Stage shows</h1>")

    def test_with_only_shows_to_come_there_is_no_archive_or_empty_message(self):
        self.production("Soon", timezone.now() + timedelta(days=6))
        response = self.client.get(reverse("stage-shows"))
        self.assertContains(response, "Coming soon")
        self.assertNotContains(response, "Stage show archive")
        self.assertNotContains(response, "No stage shows to show yet.")

    def test_newest_first_by_the_date_of_the_first_published_performance(self):
        now = timezone.now()
        self.production("Old", now - timedelta(days=400))
        self.production("Recent", now - timedelta(days=30))
        self.production("Soon", now + timedelta(days=60))
        self.production("Undated A")
        self.production("Hidden date", now + timedelta(days=500), publish="not_published")  # not published: not listed at all
        self.assertEqual(self.coming_soon(), ["Soon"])
        self.assertEqual(self.titles(), ["Recent", "Old", "Undated A"])  # Hidden date is not published

    def test_a_run_counts_from_its_first_date(self):
        from backstage.models import EventDateTime

        now = timezone.now()
        run = self.production("Run", now - timedelta(days=100))
        self.production("Single", now - timedelta(days=50))
        EventDateTime.objects.create(event=run.events.first(), datetime=now - timedelta(days=20))  # a later night
        self.assertEqual(self.titles(), ["Single", "Run"])
        EventDateTime.objects.create(event=run.events.first(), datetime=now + timedelta(days=20))  # still running
        self.assertEqual(self.coming_soon(), ["Run"])
        self.assertEqual(self.titles(), ["Single"])

    def test_the_month_and_year_are_shown_under_the_image(self):
        import datetime

        self.production("Dated", timezone.make_aware(datetime.datetime(2026, 10, 17, 19, 30)))
        self.production("Undated")
        html = self.client.get(reverse("stage-shows")).content.decode()
        self.assertIn("October 2026", html)
        self.assertNotIn("17 October", html)  # just the month and year
        self.assertLess(html.index("</figure>"), html.index("October 2026"))
        self.assertLess(html.index("October 2026"), html.index("Dated</p>"))

    def test_a_parent_production_is_left_out_but_its_plays_are_listed(self):
        from backstage.models import ParentProduction

        now = timezone.now()
        evening = ParentProduction.objects.create(title="Evening of plays", type="stage")
        for title in ("Play A", "Play B"):
            Production.objects.create(title=title, type="stage", parent=evening, published=True)
        self.production("Alone", now)
        titles = self.titles()
        self.assertNotIn("Evening of plays", titles)
        self.assertEqual(sorted(titles), ["Alone", "Play A", "Play B"])
        film_parent = ParentProduction.objects.create(title="Film night", type="film")
        self.assertNotIn(film_parent, self.client.get(reverse("films")).context["productions"])

    def test_a_musical_is_a_stage_play_with_the_musical_box_ticked(self):
        play = self.production("Cats", timezone.now(), type="stage")
        play.is_musical = True
        play.save()
        self.assertIn(play, self.client.get(reverse("stage-shows")).context["productions"])
        play.type = "film"
        play.save()
        play.refresh_from_db()
        self.assertFalse(play.is_musical)  # only a stage play can be a musical

    def test_films_are_listed_latest_first(self):
        self.production("Old", timezone.now() - timedelta(days=9), type="film")
        self.production("New", timezone.now(), type="film")
        response = self.client.get(reverse("films"))
        self.assertEqual([p.title for p in response.context["productions"]], ["New", "Old"])

    def test_undated_films_come_after_dated_ones_newest_added_first(self):
        self.production("Dated", timezone.now(), type="film")
        Production.objects.create(title="Undated first", type="film", published=True)
        Production.objects.create(title="Undated second", type="film", published=True)
        response = self.client.get(reverse("films"))
        self.assertEqual([p.title for p in response.context["productions"]], ["Dated", "Undated second", "Undated first"])
        self.assertNotContains(response, "show_date")


class UnfilledCastTests(TestCase):
    def test_the_public_page_leaves_out_a_cast_with_a_part_still_to_be_filled(self):
        from backstage.models import Cast, Person

        production = Production.objects.create(title="Casting", type="stage", published=True)
        actor = Person.objects.create(first_name="Ann", last_name="Able")
        Cast.objects.create(production=production, character_name="Hero", actor=actor)
        url = reverse("public-production", args=[production.pk])
        self.assertContains(self.client.get(url), "Hero")
        Cast.objects.create(production=production, character_name="Villain")
        response = self.client.get(url)
        self.assertNotContains(response, "Hero")
        self.assertNotContains(response, "Villain")
        self.assertNotContains(response, ">Cast</h2>")


class RegisterInterestFormTests(TestCase):
    def test_the_audition_pages_have_a_form_with_a_box_for_each_character(self):
        from backstage.models import Cast, Event, EventDateTime

        production = Production.objects.create(title="Try Out", type="stage")
        event = Event.objects.create(event_type="audition")
        event.productions.add(production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        hero = Cast.objects.create(production=production, character_name="Hero")
        for url in (reverse("auditions"), reverse("audition-detail", args=[production.pk])):
            response = self.client.get(url)
            self.assertContains(response, f'<dialog id="interest-{production.pk}"')
            for name in ("first_name", "last_name", "email"):
                self.assertContains(response, f'name="{name}"')
            self.assertContains(response, "Click all roles you are interested in")
            self.assertContains(response, f'name="role" value="{hero.pk}"')
            self.assertNotContains(response, "mailto:info@upstagesurrey.co.uk?subject=Audition")


class RegisterInterestSubmitTests(TestCase):
    def setUp(self):
        from backstage.models import Cast, Event, EventDateTime

        self.production = Production.objects.create(title="Try Out", type="stage")
        event = Event.objects.create(event_type="audition")
        event.productions.add(self.production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=5))
        self.hero = Cast.objects.create(production=self.production, character_name="Hero")
        self.villain = Cast.objects.create(production=self.production, character_name="Villain")
        self.url = reverse("audition-interest", args=[self.production.pk])
        self.details = {"first_name": "Ann", "last_name": "Able", "email": "ann@example.com", "mobile": "0123 456"}

    def link_from_email(self, roles=()):
        """Post the form as a new person and return the link in the email they are sent."""
        from django.core import mail

        mail.outbox.clear()
        self.client.post(self.url, {**self.details, "role": [r.pk for r in roles]})
        message = mail.outbox[0]
        link = next(line for line in message.body.splitlines() if "/interest/confirm/" in line)
        return message, link[link.index("/auditions/"):]

    def test_a_new_contact_is_emailed_a_link_and_saved_only_when_it_is_opened(self):
        from django.core import mail
        from backstage.models import Person, PotentialCast

        response = self.client.post(self.url, {**self.details, "role": [self.hero.pk]})
        self.assertContains(response, "We have emailed you a link")
        self.assertFalse(Person.objects.exists() or PotentialCast.objects.exists())
        message, link = self.link_from_email([self.hero])
        self.assertEqual(message.to, ["ann@example.com"])
        self.assertIn("Try Out", message.body)
        self.assertEqual(len(mail.outbox), 1)  # nobody else is told yet
        response = self.client.get(link)
        self.assertContains(response, "your email address is confirmed")
        person = Person.objects.get()
        self.assertTrue(person.acting_interest)
        self.assertFalse(person.email_consent or person.publish_consent)
        self.assertEqual(PotentialCast.objects.get().characters, "Hero")
        notice = mail.outbox[-1]
        self.assertEqual((notice.to, notice.reply_to), (["info@upstagesurrey.co.uk"], ["ann@example.com"]))
        self.assertIn("Try Out", notice.subject)
        self.assertIn("Hero", notice.body)
        self.assertContains(response, "Subscribe me to the newsletter")
        response = self.client.post(self.url, {"token": response.context["token"], "publish_consent": "on"})
        self.assertContains(response, "We have recorded your interest in Try Out")
        person.refresh_from_db()
        self.assertTrue(person.publish_consent)
        self.assertFalse(person.email_consent)

    def test_opening_the_link_again_records_and_sends_nothing_more(self):
        from django.core import mail
        from backstage.models import Person, PotentialCast

        _, link = self.link_from_email([self.hero])
        self.client.get(link)
        sent = len(mail.outbox)
        self.assertEqual(self.client.get(link).status_code, 200)
        self.assertEqual((Person.objects.count(), PotentialCast.objects.count(), len(mail.outbox)), (1, 1, sent))

    def test_someone_known_skips_the_email_and_the_company_is_told(self):
        from django.core import mail
        from backstage.models import Person, PotentialCast

        person = Person.objects.create(first_name="Ann", last_name="Able", email="Ann@Example.com", mobile="999")
        for role in (self.hero, self.villain):
            response = self.client.post(self.url, {**self.details, "role": [role.pk]})
            self.assertContains(response, "We have recorded your interest in Try Out")
        person.refresh_from_db()
        self.assertEqual((Person.objects.count(), person.mobile, person.acting_interest), (1, "999", True))
        self.assertEqual(PotentialCast.objects.get().characters, "Hero, Villain")
        self.assertEqual([m.to for m in mail.outbox], [["info@upstagesurrey.co.uk"]] * 2)  # no link is sent to them

    def test_a_mail_failure_asks_them_to_try_again(self):
        from backstage.models import Person

        with mock.patch("home.views.EmailMessage.send", side_effect=OSError("no route")):
            with self.assertLogs("home.views", level="ERROR"):
                response = self.client.post(self.url, self.details)
        self.assertContains(response, "could not send the confirmation email", status_code=400)
        self.assertFalse(Person.objects.exists())

    def test_a_bad_expired_or_late_link_records_nothing(self):
        import time
        from django.core import mail
        from django.core.signing import dumps
        from backstage.models import Person

        self.assertEqual(self.client.get(reverse("audition-interest-confirm", args=[self.production.pk, "nonsense"])).status_code, 400)
        token = dumps({**self.details, "roles": []}, salt="audition-interest-confirm")
        link = reverse("audition-interest-confirm", args=[self.production.pk, token])
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 4 * 24 * 3600):
            self.assertEqual(self.client.get(link).status_code, 400)
        self.production.events.all().delete()  # the audition is over or cancelled
        self.assertEqual(self.client.get(link).status_code, 404)
        self.assertFalse(Person.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_bad_details_bots_and_forged_tokens_save_nothing(self):
        from backstage.models import Person

        for bad in ({"email": "ann"}, {"mobile": "+44"}, {"first_name": ""}):
            self.assertEqual(self.client.post(self.url, {**self.details, **bad}).status_code, 400)
        self.client.post(self.url, {**self.details, "website": "spam"})
        self.assertEqual(self.client.post(self.url, {"token": "forged"}).status_code, 400)
        self.assertFalse(Person.objects.exists())


class ErrorPageTests(TestCase):
    def test_a_missing_page_shows_our_404_in_the_site_layout(self):
        response = self.client.get("/no/such/page/")
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "404.html")
        self.assertContains(response, "We can't find that page", status_code=404)
        self.assertContains(response, reverse("home"), status_code=404)  # a way back
        self.assertContains(response, 'content="noindex, nofollow"', status_code=404)
        self.assertContains(response, "Upstage", status_code=404)  # inside the public layout: navbar and footer

    def test_a_missing_uploaded_file_gets_a_bare_404_not_the_site_page(self):
        response = self.client.get("/media/images/nothing-here.jpg")
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "We can't find that page", status_code=404)
        self.assertEqual(response["Content-Type"], "text/plain")

    def test_a_missing_backstage_page_shows_it_too(self):
        response = self.client.get("/backstage/production/99999999/")  # logged out: the login redirect or a 404, never a crash
        self.assertIn(response.status_code, (302, 404))

    def test_the_500_page_is_complete_without_any_context(self):
        from django.template.loader import render_to_string

        html = render_to_string("500.html")  # drawn by Django with no request, no context processors, no database
        self.assertIn("Something went wrong", html)
        self.assertIn("info@upstagesurrey.co.uk", html)
        self.assertNotIn("{%", html)
        self.assertNotIn("{{", html)

    def test_a_server_error_shows_our_500(self):
        client = Client(raise_request_exception=False)
        with mock.patch("home.views.diary_productions", side_effect=RuntimeError("boom")):
            response = client.get(reverse("radio-archive"))
        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "Something went wrong", status_code=500)
        self.assertNotContains(response, "boom", status_code=500)  # no detail leaks to visitors


class TitleFontTests(TestCase):
    def test_titles_use_the_self_hosted_font_and_nothing_goes_to_google(self):
        html = self.client.get(reverse("auditions")).content.decode()
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertIn("fonts/marcellus-normal-400.ttf", html)
        css = (settings.BASE_DIR / "backstage/static/css/fonts.css").read_text(encoding="utf-8")
        self.assertIn("font-family: 'Marcellus'", css)
        self.assertIn("font-weight: 400 !important", css)
        self.assertIn("letter-spacing: 0.03em", css)
        self.assertTrue((settings.BASE_DIR / "backstage/static/fonts/marcellus-normal-400.ttf").is_file())

    def test_the_text_font_is_source_sans_3_served_from_this_site_and_block_titles_are_semibold(self):
        from home.models import Block, PageBlock, WebPage

        page = WebPage.objects.create(title="Fonts", slug="fonts")
        PageBlock.objects.create(page=page, block=Block.objects.create(name="T", block_type="text", title="A title", text="x"), position=1)
        html = self.client.get(reverse("webpage", args=["fonts"])).content.decode()
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertIn("data-block-title", html)
        self.assertIn("fonts/source-sans-3-normal-400.woff2", html)
        css = (settings.BASE_DIR / "backstage/static/css/fonts.css").read_text(encoding="utf-8")
        self.assertIn("font-family: 'Source Sans 3'", css)
        self.assertNotIn("Lato", css)
        self.assertIn("font-weight: 600 !important", css)
        self.assertIn("h1, h2 {\n  font-family: 'Source Sans 3'", css)  # main titles
        self.assertIn("[data-production-title] {\n  font-family: 'Marcellus'", css)  # except a production's own title
        self.assertIn("[data-column-title] {\n  font-family: 'Source Sans 3'", css)  # and a column's title, though it is an h3
        for name in ("normal-400", "normal-600", "normal-700", "italic-400", "italic-700"):
            self.assertTrue((settings.BASE_DIR / f"backstage/static/fonts/source-sans-3-{name}.woff2").is_file(), name)
        self.assertEqual(list((settings.BASE_DIR / "backstage/static/fonts").glob("lato-*")), [])


class ProductionTitleFontTests(TestCase):
    def test_the_title_of_a_production_is_marked_so_it_stays_marcellus(self):
        production = Production.objects.create(title="Marked Play", published=True)
        html = self.client.get(reverse("public-production", args=[production.pk])).content.decode()
        self.assertRegex(html, r"<h[12] data-production-title[^>]*>Marked Play</h[12]>")


class BlockEditorToolsTests(TestCase):
    def test_every_rich_text_box_in_a_block_has_the_same_icons_as_the_hero_image_text(self):
        from home.forms import BLOCK_TEXT_TOOLS, BlockColumnForm, BlockForm

        hero = BlockForm(initial={"block_type": "hero_image"}).fields["text"].widget.attrs["data-tools"]
        column = BlockColumnForm().fields["text"].widget.attrs["data-tools"]
        self.assertEqual(hero, BLOCK_TEXT_TOOLS)
        self.assertEqual(column, hero)


class AuditionsBackgroundTests(TestCase):
    """Backstage can set the background colour of the audition cards on the public Auditions page."""

    @classmethod
    def setUpTestData(cls):
        from backstage.models import Event, EventDateTime

        cls.user = backstage_user("member", "member@example.com", "a-Long-pa55word!")
        production = Production.objects.create(title="Colour Play", published=True)
        event = Event.objects.create(event_type=Event.EventType.AUDITION)
        event.productions.add(production)
        EventDateTime.objects.create(event=event, datetime=timezone.now() + timedelta(days=10))

    def test_the_cards_are_the_usual_navy_until_a_colour_is_set(self):
        html = self.client.get(reverse("auditions")).content.decode()
        self.assertIn("bg-[#050b2a]", html)

    def test_a_backstage_user_can_set_the_colour_and_the_public_page_uses_it(self):
        from backstage.models import SiteSettings

        self.client.force_login(self.user)
        response = self.client.post(reverse("auditions-background"), {"colour": "#123456"})
        self.assertRedirects(response, reverse("backstage-auditions"), fetch_redirect_response=False)
        self.assertEqual(SiteSettings.load().auditions_background, "#123456")
        self.client.logout()
        html = self.client.get(reverse("auditions")).content.decode()
        self.assertIn("background-color: #123456;", html)
        self.assertNotIn("bg-[#050b2a]", html)

    def test_an_empty_colour_goes_back_to_the_usual_one_and_a_bad_one_is_refused(self):
        from backstage.models import SiteSettings

        self.client.force_login(self.user)
        self.client.post(reverse("auditions-background"), {"colour": "#123456"})
        self.assertEqual(self.client.post(reverse("auditions-background"), {"colour": "red"}).status_code, 400)
        self.assertEqual(SiteSettings.load().auditions_background, "#123456")  # unchanged
        self.client.post(reverse("auditions-background"), {"colour": ""})
        self.assertEqual(SiteSettings.load().auditions_background, "")

    def test_only_a_logged_in_backstage_user_can_set_it_and_only_by_post(self):
        self.assertNotEqual(self.client.post(reverse("auditions-background"), {"colour": "#123456"}).status_code, 200)
        from backstage.models import SiteSettings

        self.assertEqual(SiteSettings.load().auditions_background, "")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("auditions-background")).status_code, 405)

    def test_the_backstage_auditions_page_has_the_colour_form(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("backstage-auditions")).content.decode()
        self.assertIn('name="colour"', html)
        self.assertIn(reverse("auditions-background"), html)
        self.assertIn("data-swatches", html)
        self.assertIn("data-submit-on-done", html)  # Done in the colour window saves it...
        form = html[html.index(reverse("auditions-background")):]
        self.assertNotIn('type="submit"', form[:form.index("</form>")])  # ...so there is no Save button


class OldSiteRedirectTests(TestCase):
    """A request for the old website's address goes to the new site's "we have moved" page."""

    OLD = "upstagetheatrecompany.co.uk"
    MOVED = "https://upstagesurrey.co.uk/redirect/"

    def get(self, path, host):
        from django.test import override_settings

        with override_settings(ALLOWED_HOSTS=["testserver", self.OLD, f"www.{self.OLD}"]):
            return self.client.get(path, HTTP_HOST=host)

    def test_the_old_address_goes_to_the_moved_page_of_the_new_site(self):
        for host in (self.OLD, f"www.{self.OLD}"):
            response = self.get("/", host)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], self.MOVED)

    def test_whatever_the_old_address_asked_for_it_goes_to_the_same_place(self):
        for path in ("/radio-plays", "/page/about/?x=1", "/backstage/", "/accounts/login/"):
            self.assertEqual(self.get(path, f"www.{self.OLD}")["Location"], self.MOVED)

    def test_a_port_or_capitals_make_no_difference(self):
        self.assertEqual(self.get("/", f"WWW.{self.OLD.upper()}:443")["Location"], self.MOVED)

    def test_the_new_address_is_not_redirected(self):
        response = self.client.get(reverse("moved"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "We have a new website")

    def test_the_old_and_new_addresses_have_defaults(self):
        from django.conf import settings

        self.assertEqual(settings.OLD_SITE_HOSTS, [self.OLD, f"www.{self.OLD}"])
        self.assertEqual(settings.NEW_SITE_URL, "https://upstagesurrey.co.uk")
