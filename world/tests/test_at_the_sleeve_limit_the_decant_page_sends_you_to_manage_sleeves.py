"""At the sleeve limit, the Decant Sleeve page sends you to Manage Sleeves
(#3964).

An account that already has its living sleeve and opens the page is told it
is at its limit and sent to Manage Sleeves. For fourteen months it got a
server error instead: the redirect named a page that does not exist, and
the name is only looked up when that line runs. The site hides its links to
the page from such an account, so nothing ran it.

Opened through the game's real URL configuration, as a browser would, and
followed to the page the player lands on.
"""
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate

LIMIT_LINE = "You already have the maximum of 1 active character(s)."

# A fixed sleeve, not a rolled one: the page escapes an apostrophe, and the
# name bank has two last names with one.
SLEEVE = {'first_name': "Ottilie", 'last_name': "Brandt",
          'name': "Ottilie Brandt", 'sex': 'female', 'grit': 75,
          'resonance': 75, 'intellect': 75, 'motorics': 75,
          'height': 'average', 'build': 'average',
          'hair_color': None, 'hair_style': None}


@override_settings(MAX_NR_CHARACTERS=1)
class AtTheLimit(EvenniaTest):

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')

    def browser(self, account):
        client = Client()
        client.force_login(account)
        return client

    def give_a_living_sleeve(self, account):
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return charcreate.create_character_from_template(
                account, dict(SLEEVE), SLEEVE['sex'])

    # `self.account2` is an ordinary player. `self.account` carries the
    # Developer permission in every EvenniaTest.

    def test_a_player_is_sent_to_manage_sleeves(self):
        self.give_a_living_sleeve(self.account2)
        self.assertTrue(self.account2.at_character_limit)
        response = self.browser(self.account2).get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)

    def test_the_page_they_land_on_says_why(self):
        self.give_a_living_sleeve(self.account2)
        response = self.browser(self.account2).get(self.url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain, [(self.manage, 302)])
        html = response.content.decode()
        self.assertIn(LIMIT_LINE, html)
        self.assertIn("Ottilie Brandt I", html)   # Manage Sleeves, with theirs

    def test_staff_are_sent_there_too(self):
        # The page's own limit check has no staff bypass
        # (WEB_RESPAWN_CHARACTER_CREATION_SPEC, Character limit).
        self.assertTrue(self.account.check_permstring("Developer"))
        self.give_a_living_sleeve(self.account)
        response = self.browser(self.account).get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)

    def test_control_with_no_sleeve_the_page_opens(self):
        self.assertFalse(self.account2.at_character_limit)
        response = self.browser(self.account2).get(self.url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain, [])
        self.assertNotIn(LIMIT_LINE, response.content.decode())
