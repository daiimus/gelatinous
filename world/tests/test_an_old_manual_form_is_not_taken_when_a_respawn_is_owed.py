"""An old manual create form is not taken when a respawn is owed (#3973).

The website shows the manual form (name, sex, build, GRIM points) to an
account that has no sleeve and is owed no respawn. An account that is owed
one is shown the respawn page: three rolled cards and the flash clone.

The form's submit did not ask again. A form loaded earlier and submitted
after a death still built a sleeve by hand, and left the respawn recorded
as owed beside it. For a staff account with a telnet respawn menu open as
well, that menu then made a second living sleeve: it still saw a respawn
owed, and staff are not held to the one-sleeve limit. Owner, 2026-12-23,
shown the staff case: "Fix it."

Now the submit asks `Account.respawn_owed()`. If a respawn is owed no
sleeve is built; the player is told the page is out of date and is sent to
the create page, which shows the respawn choice.

Every page is opened through the game's real URL configuration.
"""
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object
from evennia.objects.models import ObjectDB
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from web.website.views.characters import MSG_PAGE_STALE
from world.insurance import policy_for, restore_policy, void_policy

# What a browser sends from the manual form. The points add up to 300.
FORM = {'first_name': "Petra", 'last_name': "Lindqvist", 'sex': "female",
        'height': "average", 'build': "average", 'desc': "",
        'grit': 100, 'resonance': 50, 'intellect': 90, 'motorics': 60}
MADE = "Petra Lindqvist I"
LIMIT = "You may only have a maximum of 1 active character(s)."


@override_settings(MAX_NR_CHARACTERS=1)
class _Form(EvenniaTest):
    """`self.account2` is an ordinary player; `self.account` is staff."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')

    def browser_with_the_form_open(self, account):
        """The manual form, loaded while the account had no sleeve and
        was owed nothing."""
        client = Client()
        client.force_login(account)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="first_name"', response.content.decode())
        return client

    def a_sleeve_that_then_dies(self, account, insured=False):
        """What happens between loading the form and submitting it: the
        account gets a sleeve at another door, and that sleeve dies."""
        body = create_object("typeclasses.characters.Character",
                             key="Jorge Jackson I", location=self.room1)
        account.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        if insured:
            restore_policy({"uid": body.sleeve_uid, "buyer_dbref": body.id,
                            "bought_at": 0, "buyer_key": body.key,
                            "blueprint_key": None, "account_id": None})
        body.archive_character(reason="death")
        self.assertTrue(account.respawn_owed())
        return body

    def submit(self, client, follow=False):
        return client.post(self.url, dict(FORM), follow=follow)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def made(self):
        return ObjectDB.objects.filter(db_key=MADE).count()

    def living(self, account):
        return [c.key for c in account.active_sleeves]


class WithARespawnOwed(_Form):

    def test_a_player_gets_no_hand_built_sleeve(self):
        client = self.browser_with_the_form_open(self.account2)
        dead = self.a_sleeve_that_then_dies(self.account2)
        response = self.submit(client)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.url)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.made(), 0)
        self.assertEqual(self.living(self.account2), [])
        self.assertEqual(self.account2.db.last_character, dead)

    def test_the_page_they_are_sent_to_is_the_respawn_choice(self):
        client = self.browser_with_the_form_open(self.account2)
        self.a_sleeve_that_then_dies(self.account2)
        response = self.submit(client, follow=True)
        self.assertEqual(response.redirect_chain, [(self.url, 302)])
        html = response.content.decode()
        self.assertIn(MSG_PAGE_STALE, html)
        self.assertIn('name="sleeve_choice"', html)
        self.assertNotIn('name="first_name"', html)

    def test_control_the_dead_bodys_policy_is_left_for_the_respawn_to_settle(self):
        # True before this change as well: the manual form never touched
        # a policy. Now that it builds nothing, the respawn that follows
        # is what spends or forfeits it.
        client = self.browser_with_the_form_open(self.account2)
        dead = self.a_sleeve_that_then_dies(self.account2, insured=True)
        self.submit(client)
        self.assertIsNotNone(policy_for(dead.sleeve_uid))

    def test_staff_get_none_either_and_the_menu_then_makes_only_one(self):
        # The case put to the owner: the old form, then the telnet
        # respawn menu that is open as well.
        client = self.browser_with_the_form_open(self.account)
        dead = self.a_sleeve_that_then_dies(self.account)
        response = self.submit(client)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(self.made(), 0)
        self.assertEqual(self.living(self.account), [])

        # Now the menu's decant, as the telnet door runs it.
        self.account.ndb.charcreate_old_character = dead
        self.account.ndb.charcreate_data = {'selected_template': {
            'first_name': "Ottilie", 'last_name': "Brandt",
            'name': "Ottilie Brandt", 'sex': 'female', 'grit': 75,
            'resonance': 75, 'intellect': 75, 'motorics': 75,
            'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}}
        self.addCleanup(charcreate._cleanup_charcreate_ndb, self.account)
        with mock.patch.object(self.account, "puppet_object"), \
                mock.patch("commands.charcreate.get_start_location",
                           return_value=self.room2), \
                mock.patch("commands.charcreate.get_spawn_location",
                           return_value=self.room2):
            self.assertIsNone(
                charcreate.respawn_finalize_template(self.account, ""))
        self.assertEqual(self.living(self.account), ["Ottilie Brandt I"])
        # Nothing but the form's new question stood between this account
        # and a second sleeve: the slot check lets it past even now.
        self.assertIsNone(self.account.check_available_slots())

    def test_a_form_with_a_mistake_in_it_is_answered_the_same_way(self):
        # Asked before the form is checked: nobody is walked through
        # fixing a form that will not be taken.
        client = self.browser_with_the_form_open(self.account2)
        self.a_sleeve_that_then_dies(self.account2)
        response = client.post(self.url, dict(FORM, grit=1))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])


class WithNothingOwed(_Form):
    """Controls: the form does what it did."""

    def test_control_a_first_character_is_made(self):
        client = self.browser_with_the_form_open(self.account2)
        response = self.submit(client)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(self.account2), [MADE])
        self.assertIn("decanted successfully", self.said(response)[0])

    def test_control_a_form_with_a_mistake_in_it_is_shown_again(self):
        client = self.browser_with_the_form_open(self.account2)
        response = client.post(self.url, dict(FORM, grit=1))
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="first_name"', response.content.decode())
        self.assertEqual(self.made(), 0)

    def test_control_a_pointer_at_a_living_sleeve_is_not_a_respawn_owed(self):
        # The sleeve limit answers this one, as before.
        client = self.browser_with_the_form_open(self.account2)
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            living = charcreate.create_character_from_template(
                self.account2,
                {'first_name': "Ottilie", 'last_name': "Brandt",
                 'name': "Ottilie Brandt", 'sex': 'female', 'grit': 75,
                 'resonance': 75, 'intellect': 75, 'motorics': 75,
                 'height': 'average', 'build': 'average',
                 'hair_color': None, 'hair_style': None}, 'female')
        self.account2.db.last_character = living
        self.assertFalse(self.account2.respawn_owed())
        response = self.submit(client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.said(response), [LIMIT + " Archive an existing "
                                               "sleeve to create a new one."])
        self.assertEqual(self.made(), 0)
        self.assertEqual(self.account2.db.last_character, living)
