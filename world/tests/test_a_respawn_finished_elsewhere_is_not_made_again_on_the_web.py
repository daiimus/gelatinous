"""A respawn finished somewhere else is not made again on the web (#3931).

A dead player opens the Decant Sleeve page, respawns at another door (the
telnet menu, another browser), and then submits a card on the page left
open. Owner, 2026-12-23: no body is made; they land on Manage Sleeves and
read the line the telnet menu uses, "A sleeve has already been decanted
for you: NAME." Staff get the same answer instead of a second body.

Before, an ordinary player was stopped only by the slot limit under
`create_character` and read "internal error", with a traceback in the
log; a staff account got a second living sleeve.

Only an account that has its living sleeve is answered this way, and the
pointer to its dead sleeve is neither cleared nor repaired when it is: a
page runs on a web thread beside the game. A second submit can arrive
while the first is still building its sleeve, and a death can be half
archived (pointer set, flag not yet) when the question is asked. So the
question is `Account.respawn_owed()`, which only reads.

Every page is opened through the game's real URL configuration. Each
refusal has a control beside it that shows a real respawn still works.
"""
import re
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import policy_for, restore_policy, void_policy

# A fixed sleeve for "the other door": a rolled name can carry an
# apostrophe, which a page escapes.
ELSEWHERE = {'first_name': "Ottilie", 'last_name': "Brandt",
             'name': "Ottilie Brandt", 'sex': 'female', 'grit': 75,
             'resonance': 75, 'intellect': 75, 'motorics': 75,
             'height': 'average', 'build': 'average',
             'hair_color': None, 'hair_style': None}
ALREADY = "A sleeve has already been decanted for you: Ottilie Brandt I."
SEVERAL = "You already have living sleeves."
NO_SOURCE = "Flash clone source not found."


@override_settings(MAX_NR_CHARACTERS=1)
class _Page(EvenniaTest):
    """`self.account2` is an ordinary player; `self.account` carries the
    Developer permission in every EvenniaTest."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')

    def dead_body_for(self, account, insured=False):
        old = create_object("typeclasses.characters.Character",
                            key="Jorge Jackson I", location=self.room1)
        account.characters.add(old)
        self.addCleanup(void_policy, old.sleeve_uid)
        if insured:
            restore_policy({"uid": old.sleeve_uid, "buyer_dbref": old.id,
                            "bought_at": 0, "buyer_key": old.key,
                            "blueprint_key": None, "account_id": None})
        old.archive_character(reason="death")
        return old

    def page_left_open(self, account):
        """A browser that has loaded the page: the cards are stored, and
        the form's address names the load they belong to (#3965)."""
        client = Client()
        client.force_login(account)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        client.address = self.url + re.search(
            r'<form method="post" action="(\?[^"]*)">',
            response.content.decode()).group(1)
        return client

    def respawn_elsewhere(self, account, first_name="Ottilie"):
        """What a decant at the other door leaves: the sleeve, and the
        pointer to the dead one cleared."""
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            char = charcreate.create_character_from_template(
                account, dict(ELSEWHERE, first_name=first_name),
                ELSEWHERE['sex'])
        account.db.last_character = None
        return char

    def submit(self, client, choice, follow=False):
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return client.post(client.address, {'sleeve_choice': choice},
                               follow=follow)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def living(self, account):
        return sorted(c.key for c in account.active_sleeves)

    def bodies(self, account):
        return len([c for c in account.characters if c])


class TheLateSubmit(_Page):

    def test_a_template_card_makes_no_body_and_says_so(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        before = self.bodies(self.account2)
        with self.assertNoLogs('evennia', level='ERROR'):
            response = self.submit(client, 'template_0')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.living(self.account2), ["Ottilie Brandt I"])
        self.assertEqual(self.bodies(self.account2), before)

    def test_the_page_they_land_on_carries_the_line(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        response = self.submit(client, 'template_0', follow=True)
        self.assertEqual(response.redirect_chain, [(self.manage, 302)])
        html = response.content.decode()
        self.assertIn(ALREADY, html)
        self.assertNotIn("internal error", html)

    def test_the_flash_clone_card_gets_the_same_answer(self):
        self.dead_body_for(self.account2, insured=True)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        before = self.bodies(self.account2)
        response = self.submit(client, 'flash_clone')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.bodies(self.account2), before)

    def test_staff_get_the_same_answer_and_no_second_body(self):
        self.assertIsNone(self.account.check_available_slots(),
                          "the slot check is meant to let this account past")
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        self.respawn_elsewhere(self.account)
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.living(self.account), ["Ottilie Brandt I"])

    def test_the_cards_are_dropped(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.assertTrue(client.session.get('respawn_rolls'))
        self.respawn_elsewhere(self.account2)
        self.submit(client, 'template_0')
        self.assertIsNone(client.session.get('respawn_rolls'))

    def test_a_sleeve_made_while_the_pointer_stayed_is_answered_too(self):
        # The sleeve exists and the pointer to the dead one was never
        # cleared (a decant whose last step failed). The slot check is
        # what notices. The account is not written to.
        old = self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        self.account2.db.last_character = old
        response = self.submit(client, 'template_0')
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.living(self.account2), ["Ottilie Brandt I"])
        self.assertEqual(self.account2.db.last_character, old)

    def test_a_death_being_archived_keeps_its_pointer(self):
        # `archive_character` sets the pointer before the archived flag.
        # A submit landing between the two finds the pointer naming a
        # sleeve that still reads as living. It is answered, and the
        # pointer is left for the death that is about to be owed.
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        dying = self.respawn_elsewhere(self.account2)
        self.account2.db.last_character = dying
        response = self.submit(client, 'template_0')
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.account2.db.last_character, dying)

    def test_staff_with_several_living_sleeves_are_told_so(self):
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        self.respawn_elsewhere(self.account)
        self.respawn_elsewhere(self.account, first_name="Wilhelmina")
        before = self.bodies(self.account)
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [SEVERAL])
        self.assertEqual(self.bodies(self.account), before)


class ARespawnStillOwedIsStillMade(_Page):
    """Controls: the same page, the same cards, nothing finished elsewhere."""

    def test_control_a_template_card(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(len(self.living(self.account2)), 1)
        self.assertIn("decanted successfully", self.said(response)[0])
        self.assertIsNone(self.account2.db.last_character)

    def test_control_the_flash_clone_card(self):
        old = self.dead_body_for(self.account2, insured=True)
        client = self.page_left_open(self.account2)
        response = self.submit(client, 'flash_clone')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(self.account2), ["Jorge Jackson II"])
        self.assertIsNone(policy_for(old.sleeve_uid), "the record was not spent")

    def test_control_a_template_card_forfeits_the_dead_bodys_record(self):
        old = self.dead_body_for(self.account2, insured=True)
        client = self.page_left_open(self.account2)
        self.submit(client, 'template_0')
        self.assertIsNone(policy_for(old.sleeve_uid))

    def test_a_pointer_cleared_while_the_page_makes_the_sleeve_still_forfeits(self):
        # Once the sleeve is on the account, a line typed into a telnet
        # menu left open, or a login, ends that menu and clears the
        # pointer (#3986), on the game's thread, before this page has
        # finished. Stood in for here by the clear itself.
        old = self.dead_body_for(self.account2, insured=True)
        client = self.page_left_open(self.account2)
        make = charcreate.create_character_from_template

        def made_and_then_the_menu_ends(account, template, sex="ambiguous"):
            char = make(account, template, sex)
            account.db.last_character = None
            return char

        with mock.patch("commands.charcreate.create_character_from_template",
                        side_effect=made_and_then_the_menu_ends) as made:
            response = self.submit(client, 'template_0')
        self.assertEqual(made.call_count, 1, "harness: the sleeve was not made")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(len(self.living(self.account2)), 1)
        self.assertIsNone(policy_for(old.sleeve_uid),
                          "the dead body's record was left on file")

    def test_control_with_no_dead_sleeve_and_no_body_a_card_is_still_made(self):
        # The dead sleeve went away while the page sat open (staff deleted
        # it). The player has no body, so the card is taken, as before and
        # as the telnet menu takes it.
        old = self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.account2.characters.remove(old)
        old.delete()
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(len(self.living(self.account2)), 1)
        self.assertIn("decanted successfully", self.said(response)[0])

    def test_control_the_flash_clone_card_with_no_dead_sleeve_says_so(self):
        old = self.dead_body_for(self.account2, insured=True)
        client = self.page_left_open(self.account2)
        self.account2.characters.remove(old)
        old.delete()
        response = self.submit(client, 'flash_clone')
        self.assertEqual(self.said(response), [NO_SOURCE])
        self.assertEqual(self.living(self.account2), [])

    def test_control_staff_owed_a_respawn_with_another_living_sleeve(self):
        # Staff may hold several sleeves. One of them dying still earns
        # its respawn: the slot check lets staff past, as before.
        self.respawn_elsewhere(self.account)
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(len(self.living(self.account)), 2)
        self.assertIn("decanted successfully", self.said(response)[0])

    def test_control_the_new_sleeve_died_too_and_the_old_cards_are_taken(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2).archive_character(reason="death")
        response = self.submit(client, 'template_0')
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(len(self.living(self.account2)), 1)
        self.assertIn("decanted successfully", self.said(response)[0])


class TheTwoDoorsAgree(_Page):
    """The telnet menus ask `charcreate._has_its_sleeve_already`; the page
    asks its own lines in `handle_respawn_submission`. One state of an
    account must get one answer at both (#3971). Each test stages a state,
    asks the menu's question, then submits a card on the page left open."""

    def both_say(self, account, client):
        """(the menu's answer, the page's answer). The page says yes with
        one of its two refusals and no by making the sleeve; anything
        else (a session that expired, an error) is neither, and fails."""
        menu = charcreate._has_its_sleeve_already(account)
        said = self.said(self.submit(client, 'template_0'))
        if said in ([ALREADY], [SEVERAL]):
            return menu, True
        self.assertEqual(len(said), 1, said)
        self.assertIn("decanted successfully", said[0])
        return menu, False

    # Four of the six states got one answer at both doors before #3971
    # too; they are the controls. The two that did not are the staff
    # states in which nothing is owed.

    def test_control_a_player_still_owed_a_respawn(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.assertEqual(self.both_say(self.account2, client), (False, False))

    def test_control_a_player_who_respawned_elsewhere(self):
        self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        self.assertEqual(self.both_say(self.account2, client), (True, True))

    def test_control_a_player_whose_sleeve_was_made_while_the_pointer_stayed(self):
        old = self.dead_body_for(self.account2)
        client = self.page_left_open(self.account2)
        self.respawn_elsewhere(self.account2)
        self.account2.db.last_character = old
        self.assertEqual(self.both_say(self.account2, client), (True, True))

    def test_staff_who_respawned_elsewhere(self):
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        self.respawn_elsewhere(self.account)
        self.assertEqual(self.both_say(self.account, client), (True, True))

    def test_staff_with_several_living_sleeves_and_nothing_owed(self):
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        self.respawn_elsewhere(self.account)
        self.respawn_elsewhere(self.account, first_name="Wilhelmina")
        self.assertEqual(self.both_say(self.account, client), (True, True))

    def test_control_staff_owed_a_respawn_while_holding_another_sleeve(self):
        self.respawn_elsewhere(self.account)
        self.dead_body_for(self.account)
        client = self.page_left_open(self.account)
        self.assertEqual(self.both_say(self.account, client), (False, False))


class TheQuestionThatOnlyReads(_Page):
    """`respawn_owed()` answers what `respawn_candidate()` answers and
    repairs nothing."""

    def test_nothing_recorded(self):
        self.assertIsNone(self.account2.db.last_character)
        self.assertFalse(self.account2.respawn_owed())
        self.assertIsNone(self.account2.respawn_candidate())

    def test_an_archived_sleeve(self):
        old = self.dead_body_for(self.account2)
        self.assertTrue(self.account2.respawn_owed())
        self.assertEqual(self.account2.respawn_candidate(), old)

    def test_a_living_sleeve_is_not_owed_and_the_pointer_stays(self):
        living = self.respawn_elsewhere(self.account2)
        self.account2.db.last_character = living
        self.assertFalse(self.account2.respawn_owed())
        self.assertEqual(self.account2.db.last_character, living)

    def test_control_the_repairing_question_clears_that_pointer(self):
        living = self.respawn_elsewhere(self.account2)
        self.account2.db.last_character = living
        self.assertIsNone(self.account2.respawn_candidate())
        self.assertIsNone(self.account2.db.last_character)

    def test_a_deleted_sleeve_is_not_owed(self):
        old = self.dead_body_for(self.account2)
        self.account2.characters.remove(old)
        old.delete()
        self.assertFalse(self.account2.respawn_owed())
