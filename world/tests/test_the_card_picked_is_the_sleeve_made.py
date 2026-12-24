"""The card picked on the Decant Sleeve page is the sleeve that is made
(#3965).

Every load of the page rolls three new cards. They used to be stored
under one name, and the form sent back only the position of the card. So
with the page open twice in one browser, the first tab went on showing
cards the second load had replaced: picking its first card made the
sleeve at the first position of the newer roll.

Owner, 2026-12-23, shown that case with the recommendation "the body made
is the one on the card you picked, in whichever tab. Nothing else changes;
reloading still rolls new cards as it does now": "Reasonable but this is
a bit of an exploit. I can keep spawning cards until I find one I like,
but currently, this is meaningless."

Now each load keeps its cards under an id of its own and the form names
it. The pages are opened through the game's real URL configuration, and a
card is picked by sending back the form as that page gave it: its hidden
fields and the choice. So on the old page, whose form had no such field,
the two-tab tests fail for the reason a player met: the wrong sleeve.

The cards are not rolled here: each load is dealt the next three of a
fixed list, so no test turns on a draw, and no name carries a character a
page would escape.
"""
import re
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from web.website.views.characters import RESPAWN_ROLLS_KEPT

EXPIRED = "Session expired. Please try again."

# Three to a load, in the order the loads are made.
FIRST_NAMES = ("Ada", "Bryn", "Cleo",  "Dara", "Enid", "Faye",
               "Greta", "Hana", "Ines",  "Jodi", "Kira", "Lena",
               "Mina", "Nora", "Orla",  "Petra", "Runa", "Signe",
               "Tess", "Ulla", "Vera")


@override_settings(MAX_NR_CHARACTERS=1)
class _Page(EvenniaTest):
    """A dead player (`self.account2`, an ordinary account) and one
    browser."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')
        old = create_object("typeclasses.characters.Character",
                            key="Jorge Jackson I", location=self.room1)
        self.account2.characters.add(old)
        old.archive_character(reason="death")
        self.browser = Client()
        self.browser.force_login(self.account2)

        names = iter(FIRST_NAMES)

        def deal():
            first = next(names)
            return {'first_name': first, 'last_name': "Quill",
                    'name': f"{first} Quill", 'sex': 'female', 'grit': 75,
                    'resonance': 75, 'intellect': 75, 'motorics': 75,
                    'height': 'average', 'build': 'average',
                    'hair_color': None, 'hair_style': None}

        patcher = mock.patch("commands.charcreate.generate_random_template",
                             side_effect=deal)
        self.rolled = patcher.start()
        self.addCleanup(patcher.stop)

    def open_a_tab(self):
        """Load the page. Returns (the form's hidden fields, page html)."""
        response = self.browser.get(self.url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        fields = dict(re.findall(
            r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html))
        fields.pop("csrfmiddlewaretoken", None)
        return fields, html

    def pick(self, fields, position=0):
        """Submit a tab's form with one of its cards chosen."""
        data = dict(fields, sleeve_choice=f'template_{position}')
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return self.browser.post(self.url, data)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def living(self):
        return [c.key for c in self.account2.active_sleeves]


class TwoTabs(_Page):
    """The first tab is dealt Ada, Bryn, Cleo; the second Dara, Enid, Faye."""

    def test_the_first_tabs_first_card(self):
        first, _ = self.open_a_tab()
        self.open_a_tab()
        response = self.pick(first, 0)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), ["Ada Quill I"])

    def test_the_first_tabs_second_card(self):
        first, _ = self.open_a_tab()
        self.open_a_tab()
        self.pick(first, 1)
        self.assertEqual(self.living(), ["Bryn Quill I"])

    def test_the_first_tabs_third_card(self):
        first, _ = self.open_a_tab()
        self.open_a_tab()
        self.pick(first, 2)
        self.assertEqual(self.living(), ["Cleo Quill I"])

    def test_control_the_second_tabs_first_card(self):
        self.open_a_tab()
        second, _ = self.open_a_tab()
        self.pick(second, 0)
        self.assertEqual(self.living(), ["Dara Quill I"])

    def test_each_page_shows_the_cards_its_form_names(self):
        first, first_html = self.open_a_tab()
        second, second_html = self.open_a_tab()
        self.assertNotEqual(first['roll'], second['roll'])
        stored = self.browser.session['respawn_rolls']
        self.assertEqual([c['name'] for c in stored[first['roll']]],
                         ["Ada Quill", "Bryn Quill", "Cleo Quill"])
        self.assertEqual([c['name'] for c in stored[second['roll']]],
                         ["Dara Quill", "Enid Quill", "Faye Quill"])
        for name in ("Ada Quill", "Bryn Quill", "Cleo Quill"):
            self.assertIn(name, first_html)
            self.assertNotIn(name, second_html)
        for name in ("Dara Quill", "Enid Quill", "Faye Quill"):
            self.assertIn(name, second_html)
            self.assertNotIn(name, first_html)

    def test_reloading_still_rolls_new_cards(self):
        # Left as it is on purpose: nothing has been decided about it.
        self.open_a_tab()
        self.assertEqual(self.rolled.call_count, 3)
        self.open_a_tab()
        self.assertEqual(self.rolled.call_count, 6)


class CardsThatAreGone(_Page):

    def test_a_form_that_names_no_load_is_told_the_session_expired(self):
        # A page loaded before this change has no such field.
        fields, _ = self.open_a_tab()
        self.assertIn('roll', fields)
        del fields['roll']
        response = self.pick(fields)
        self.assertEqual(response["Location"], self.url)
        self.assertEqual(self.said(response), [EXPIRED])
        self.assertEqual(self.living(), [])

    def test_a_form_that_names_an_unknown_load(self):
        fields, _ = self.open_a_tab()
        response = self.pick(dict(fields, roll="0" * 16))
        self.assertEqual(self.said(response), [EXPIRED])
        self.assertEqual(self.living(), [])

    def test_only_the_most_recent_loads_keep_their_cards(self):
        oldest, _ = self.open_a_tab()
        kept = [self.open_a_tab()[0] for _ in range(RESPAWN_ROLLS_KEPT)]
        self.assertEqual(list(self.browser.session['respawn_rolls']),
                         [fields['roll'] for fields in kept])
        response = self.pick(oldest)
        self.assertEqual(self.said(response), [EXPIRED])
        self.assertEqual(self.living(), [])

    def test_control_the_oldest_load_still_kept_can_be_picked(self):
        self.open_a_tab()                                   # Ada, Bryn, Cleo
        kept = [self.open_a_tab()[0] for _ in range(RESPAWN_ROLLS_KEPT)]
        self.pick(kept[0], 0)                               # Dara's load
        self.assertEqual(self.living(), ["Dara Quill I"])

    def test_a_sleeve_made_drops_every_tabs_cards(self):
        first, _ = self.open_a_tab()
        self.open_a_tab()
        self.assertEqual(len(self.browser.session['respawn_rolls']), 2)
        self.pick(first)
        self.assertIsNone(self.browser.session.get('respawn_rolls'))
