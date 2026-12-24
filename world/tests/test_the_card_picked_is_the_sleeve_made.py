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

Now each load keeps what it showed under an id of its own, and the form's
address carries the id. The flash clone card is held to the same thing:
it names a dead sleeve, and after another death an old page's card no
longer says who the player would wake as.

The pages are opened through the game's real URL configuration, and a
card is picked by submitting the form to the address that page gave it.
So the two-tab tests can fail for the reason a player met, the wrong
sleeve, and did when they were run against the old view and page. (That
run needs the two names this module imports from the view added to the
old one; without them the module does not import there at all.)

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

from commands import charcreate
from web.website.views.characters import MSG_PAGE_STALE, RESPAWN_ROLLS_KEPT
from world.insurance import restore_policy, void_policy

# Three to a load, in the order the loads are made.
FIRST_NAMES = ("Ada", "Bryn", "Cleo",  "Dara", "Enid", "Faye",
               "Greta", "Hana", "Ines",  "Jodi", "Kira", "Lena",
               "Mina", "Nora", "Orla",  "Petra", "Runa", "Signe",
               "Tess", "Ulla", "Vera")


def _card(first, last="Quill"):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


@override_settings(MAX_NR_CHARACTERS=1)
class _Page(EvenniaTest):
    """A dead player (`self.account2`, an ordinary account) and one
    browser."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')
        self.old = self.dead_body("Jorge Jackson I")
        self.browser = Client()
        self.browser.force_login(self.account2)

        names = iter(FIRST_NAMES)
        patcher = mock.patch("commands.charcreate.generate_random_template",
                             side_effect=lambda: _card(next(names)))
        self.rolled = patcher.start()
        self.addCleanup(patcher.stop)

    def dead_body(self, key, insured=False):
        body = create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)
        self.account2.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        if insured:
            self.insure(body)
        body.archive_character(reason="death")
        return body

    def insure(self, body):
        restore_policy({"uid": body.sleeve_uid, "buyer_dbref": body.id,
                        "bought_at": 0, "buyer_key": body.key,
                        "blueprint_key": None, "account_id": None})

    def open_a_tab(self):
        """Load the page. Returns (the address its form submits to, html)."""
        response = self.browser.get(self.url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        # The page's own form: its address starts at "?". (The site menu
        # has a form too, for logging out.)
        action = re.search(r'<form method="post" action="(\?[^"]*)">', html)
        return self.url + action.group(1), html

    def load_named_by(self, address):
        return address.partition("?roll=")[2]

    def submit(self, address, choice):
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return self.browser.post(address, {'sleeve_choice': choice})

    def pick(self, address, position=0):
        return self.submit(address, f'template_{position}')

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

    def test_control_reloading_still_rolls_new_cards(self):
        # Left as it is on purpose: nothing has been decided about it.
        self.open_a_tab()
        self.assertEqual(self.rolled.call_count, 3)
        self.open_a_tab()
        self.assertEqual(self.rolled.call_count, 6)

    def test_each_page_shows_the_cards_its_form_names(self):
        first, first_html = self.open_a_tab()
        second, second_html = self.open_a_tab()
        first, second = self.load_named_by(first), self.load_named_by(second)
        self.assertTrue(first)
        self.assertNotEqual(first, second)
        stored = self.browser.session['respawn_rolls']
        self.assertEqual([c['name'] for c in stored[first]['cards']],
                         ["Ada Quill", "Bryn Quill", "Cleo Quill"])
        self.assertEqual([c['name'] for c in stored[second]['cards']],
                         ["Dara Quill", "Enid Quill", "Faye Quill"])
        for name in ("Ada Quill", "Bryn Quill", "Cleo Quill"):
            self.assertIn(name, first_html)
            self.assertNotIn(name, second_html)
        for name in ("Dara Quill", "Enid Quill", "Faye Quill"):
            self.assertIn(name, second_html)
            self.assertNotIn(name, first_html)

    def test_the_load_is_named_in_the_address_and_in_no_field(self):
        # A browser may restore a field's old value when a page is
        # reloaded; it does not rewrite where a form submits to.
        address, html = self.open_a_tab()
        load = self.load_named_by(address)
        self.assertRegex(load, r'^[0-9a-f]{16}$')
        self.assertEqual(html.count(load), 1)
        self.assertNotIn('name="roll"', html)


class CardsThatAreGone(_Page):

    def test_a_form_that_names_no_load_is_told_the_session_expired(self):
        # A page loaded before this was built submits to the bare address.
        self.open_a_tab()
        response = self.pick(self.url + "?")
        self.assertEqual(response["Location"], self.url)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.living(), [])

    def test_a_form_that_names_an_unknown_load(self):
        self.open_a_tab()
        response = self.pick(self.url + "?roll=" + "0" * 16)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.living(), [])

    def test_only_the_most_recent_loads_keep_their_cards(self):
        oldest, _ = self.open_a_tab()
        kept = [self.open_a_tab()[0] for _ in range(RESPAWN_ROLLS_KEPT)]
        self.assertEqual(list(self.browser.session['respawn_rolls']),
                         [self.load_named_by(address) for address in kept])
        response = self.pick(oldest)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.living(), [])

    def test_the_oldest_load_still_kept_can_be_picked(self):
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


class TheCloneCard(_Page):
    """The fourth card names a dead sleeve, and is held to it."""

    def setUp(self):
        super().setUp()
        self.insure(self.old)       # Jorge Jackson I: an insured death

    def die_again_elsewhere(self):
        """The other door: a new sleeve, insured, and dead too."""
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            new = charcreate.create_character_from_template(
                self.account2, _card("Ottilie", "Brandt"), 'female')
        self.insure(new)
        self.addCleanup(void_policy, new.sleeve_uid)
        new.archive_character(reason="death")
        self.assertEqual(self.account2.respawn_candidate(), new)
        return new

    def test_control_the_card_clones_the_sleeve_it_names(self):
        address, html = self.open_a_tab()
        self.assertIn("Jorge Jackson II", html)
        response = self.submit(address, 'flash_clone')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), ["Jorge Jackson II"])

    def test_after_another_death_an_old_pages_card_clones_nobody(self):
        address, html = self.open_a_tab()
        self.assertIn("Jorge Jackson II", html)
        self.die_again_elsewhere()
        response = self.submit(address, 'flash_clone')
        self.assertEqual(response["Location"], self.url)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.living(), [])

    def test_control_the_page_loaded_after_that_death_clones_its_sleeve(self):
        self.open_a_tab()
        self.die_again_elsewhere()
        address, html = self.open_a_tab()
        self.assertIn("Ottilie Brandt II", html)
        self.submit(address, 'flash_clone')
        self.assertEqual(self.living(), ["Ottilie Brandt II"])

    def test_a_clone_form_that_names_no_load(self):
        self.open_a_tab()
        response = self.submit(self.url + "?", 'flash_clone')
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.living(), [])
