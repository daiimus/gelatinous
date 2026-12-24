"""A dying body is called dying (#3975).

A player's character is killed. For about a minute and a half the death is
still being recorded: the body counts as a living sleeve and is not
archived yet. In that time the website told the player to archive a sleeve
(which its own archive page refuses for a dying body), and two other lines
said the sleeve was "on the table".

Owner, 2026-12-23, of "Sleeve 'NAME' is on the table": "What does that even
mean?" Shown three cases, each with its new line: "You may."

1. the Decant Sleeve page: "NAME is dying. Come back in a minute or two to
   choose your next sleeve."
2. the archive page: "NAME is dying and can't be archived. The death will
   be recorded on its own in a minute or two."
3. the flash clone: "That sleeve is still dying. Try again in a minute or
   two."

Line 1 also answers a form on that page submitted in the same state: the
manual form, and an old respawn card.

Every page is opened through the game's real URL configuration. Each has a
control beside it: the same request with a body that is not dying.
"""
import re
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from django.utils.text import slugify
from evennia import create_object, create_script
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import STILL_DYING, PolicyRefused, restore_policy, void_policy

DYING = "Jorge Jackson I is dying. Come back in a minute or two to choose your next sleeve."
NOT_ARCHIVED = ("Jorge Jackson I is dying and can't be archived. The death "
                "will be recorded on its own in a minute or two.")
LIMIT_ON_OPENING = ("You already have the maximum of 1 active character(s). "
                    "Archive an existing sleeve before creating a new one.")
LIMIT_ON_SUBMIT = ("You may only have a maximum of 1 active character(s). "
                   "Archive an existing sleeve to create a new one.")
ALREADY = "A sleeve has already been decanted for you: Jorge Jackson I."
FORM = {'first_name': "Petra", 'last_name': "Lindqvist", 'sex': "female",
        'height': "average", 'build': "average", 'desc': "",
        'grit': 100, 'resonance': 50, 'intellect': 90, 'motorics': 60}


@override_settings(MAX_NR_CHARACTERS=1)
class _Player(EvenniaTest):
    """`self.account2`, an ordinary player, with one living sleeve."""

    def setUp(self):
        super().setUp()
        self.create = reverse('character-create')
        self.manage = reverse('character-manage')
        self.body = create_object("typeclasses.characters.Character",
                                  key="Jorge Jackson I", location=self.room1)
        self.account2.characters.add(self.body)
        self.addCleanup(void_policy, self.body.sleeve_uid)
        self.browser = Client()
        self.browser.force_login(self.account2)

    def start_dying(self):
        """Killed, and the death is still being recorded."""
        create_script("evennia.scripts.scripts.DefaultScript",
                      key="death_progression", obj=self.body, autostart=False)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]


class OpeningTheDecantPage(_Player):

    def test_a_dying_body_is_called_dying(self):
        self.start_dying()
        response = self.browser.get(self.create)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [DYING])

    def test_the_page_they_land_on_carries_the_line_and_not_the_advice(self):
        self.start_dying()
        html = self.browser.get(self.create, follow=True).content.decode()
        self.assertIn(DYING, html)
        self.assertNotIn("Archive an existing sleeve", html)

    def test_a_death_recorded_but_not_yet_archived_counts_as_dying(self):
        self.body.db.death_processed = True
        self.assertEqual(self.said(self.browser.get(self.create)), [DYING])

    def test_control_a_healthy_body_gets_the_limit_and_its_advice(self):
        response = self.browser.get(self.create)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [LIMIT_ON_OPENING])


class SubmittingAFormOnIt(_Player):

    def test_the_manual_form_with_a_dying_body(self):
        self.start_dying()
        response = self.browser.post(self.create, dict(FORM))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.said(response), [DYING])
        self.assertEqual([c.key for c in self.account2.active_sleeves],
                         ["Jorge Jackson I"])

    def test_control_the_manual_form_with_a_healthy_body(self):
        response = self.browser.post(self.create, dict(FORM))
        self.assertEqual(self.said(response), [LIMIT_ON_SUBMIT])

    def an_old_respawn_page(self):
        """A respawn page loaded for an earlier death; its address."""
        earlier = create_object("typeclasses.characters.Character",
                                key="Ottilie Brandt I", location=self.room1)
        self.account2.characters.add(earlier)
        self.account2.characters.remove(self.body)       # not alive yet
        earlier.archive_character(reason="death")
        html = self.browser.get(self.create).content.decode()
        address = self.create + re.search(
            r'<form method="post" action="(\?[^"]*)">', html).group(1)
        # ...then the respawn was finished at the other door, as this body.
        self.account2.characters.add(self.body)
        self.account2.db.last_character = None
        return address

    def test_an_old_respawn_card_with_a_dying_body(self):
        address = self.an_old_respawn_page()
        self.start_dying()
        response = self.browser.post(address, {'sleeve_choice': 'template_0'})
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [DYING])

    def test_control_an_old_respawn_card_with_a_healthy_body(self):
        address = self.an_old_respawn_page()
        response = self.browser.post(address, {'sleeve_choice': 'template_0'})
        self.assertEqual(self.said(response), [ALREADY])

    def test_with_several_sleeves_the_dying_one_is_named(self):
        # Staff may hold several. The healthy one is listed first; the
        # line names the one that is dying.
        address = self.an_old_respawn_page()
        self.account2.permissions.add("Developer")
        other = create_object("typeclasses.characters.Character",
                              key="Wilhelmina Brandt I", location=self.room1)
        self.account2.characters.remove(self.body)
        self.account2.characters.add(other)
        self.account2.characters.add(self.body)
        self.assertEqual([c.key for c in self.account2.active_sleeves],
                         ["Wilhelmina Brandt I", "Jorge Jackson I"])
        self.start_dying()
        response = self.browser.post(address, {'sleeve_choice': 'template_0'})
        self.assertEqual(self.said(response), [DYING])


class TheArchivePage(_Player):

    def archive(self):
        return self.browser.post(reverse(
            'character-delete',
            kwargs={'pk': self.body.id, 'slug': slugify(self.body.name)}))

    def test_a_dying_body_is_not_archived_and_the_line_says_why(self):
        self.start_dying()
        response = self.archive()
        self.assertEqual(self.said(response), [NOT_ARCHIVED])
        self.assertFalse(self.body.is_archived)

    def test_a_death_recorded_but_not_yet_archived_is_refused_too(self):
        self.body.db.death_processed = True
        response = self.archive()
        self.assertEqual(self.said(response), [NOT_ARCHIVED])
        self.assertFalse(self.body.is_archived)

    def test_control_a_healthy_body_is_archived(self):
        response = self.archive()
        self.assertTrue(self.body.is_archived)
        self.assertIn("has been shelved", self.said(response)[0])


class TheFlashClone(_Player):

    def clone(self):
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return charcreate.create_flash_clone(self.account2, self.body)

    def insured_death(self):
        restore_policy({"uid": self.body.sleeve_uid, "buyer_dbref": self.body.id,
                        "bought_at": 0, "buyer_key": self.body.key,
                        "blueprint_key": None, "account_id": None})
        self.body.archive_character(reason="death")

    def test_picked_before_the_death_has_finished_recording(self):
        self.insured_death()
        self.start_dying()
        with self.assertRaises(PolicyRefused) as refused:
            self.clone()
        self.assertEqual(str(refused.exception),
                         "That sleeve is still dying. Try again in a minute or two.")
        self.assertEqual(str(refused.exception), STILL_DYING)

    def test_control_once_it_has_finished_the_clone_is_made(self):
        self.insured_death()
        self.assertEqual(self.clone().key, "Jorge Jackson II")

