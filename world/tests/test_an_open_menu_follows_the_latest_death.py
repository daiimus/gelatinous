"""An open character menu follows the account's sleeve records (#3982).

A menu is opened for one body and notes it (`ndb.charcreate_old_character`).
Nothing closes the character menu when its connection drops, and the
website is a second door, so this could happen:

1. A sleeve dies with its player connected. The respawn menu opens for it.
   The player does not choose: the connection drops, or the window is left.
2. They pick a new sleeve on the website.
3. That sleeve is archived in turn before they type in the game: shelved on
   the website, or (rarely) killed.
4. They come back to the menu.

The menu was still the one for the first body: its flash clone line named
it, and a sleeve picked from it forfeited the first body's policy record
(which the website had already spent) and left the later body's on file.

Owner, 2026-12-26, shown steps 1 to 4 with a reconnect, and the
recommendation that the menu be opened afresh for the body that just died:
"You may."

What is pinned here:

* **The rule** (`_archived_since_the_menu_opened`): the account's pointer
  names an archived sleeve, not the one the menu was opened for, archived
  after the menu opened. It never changes the pointer.
* **Reconnecting alone** (`Account.at_post_login` -> `show_menu_again`):
  the menu is shown from the start for that sleeve, and nothing is said.
* **A window that was left sitting** (`CharCreateEvMenu.parse_input`, which
  everything typed passes through): the line typed from the old screen is
  not taken, whatever it was. Every connection on the account is told why
  and shown the choice for that sleeve, so that none of them is left
  looking at a choice it can no longer make.
* **A choice that is not built** (its node fails) leaves the menu's notes
  as they were, so it still reads as behind, and nobody is told of a
  change.
* **An account that already has its living sleeve** is not turned: the
  menu's own steps answer that, as before.
* **The menu is the same object.** A new menu over an open one closes it,
  and closing a menu on an account with no living sleeve disconnects the
  connection still using it.
* **A first-character menu** left open while a first character made
  elsewhere lived and was archived becomes the respawn menu. Not put to the
  owner.
* **What does not turn a menu**: an empty pointer, a pointer to a sleeve
  that is not archived, a sleeve archived before the menu opened, and one
  whose archive has not written its date yet.

Harness notes: a real account, the real menu stepped with `parse_input`
(synchronous; no reactor under `evennia test`, #3211), and plain `Mock`
connections (a `MagicMock` iterates as an empty list of sessions). The
website's template card is stood in for by `picks_a_sleeve_on_the_website`,
which does what `CharacterCreateView.handle_respawn_submission` does for
one, in its order; its flash clone card by the real `create_flash_clone`.
The cards are fixed, not rolled.
"""
import itertools
import re
from unittest.mock import Mock, patch

from django.test import override_settings
from evennia import create_object
from evennia.utils.evmenu import CmdEvMenuNode
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import (NOT_A_DEATH, PolicyRefused, forfeit_policy,
                             policy_for, restore_policy, void_policy)

FIRST, FIRST_CLONE = "Jorge Jackson I", "Jorge Jackson II"
LATER, LATER_CLONE = "Mara Quill I", "Mara Quill II"

CHOICE = "AVAILABLE SLEEVES"                  # respawn_welcome
CONFIRM = "SLEEVE CONFIGURATION"              # respawn_confirm_template
CLONE_OFFERED = "Enter choice [1-4]"
CLONE_NOT_OFFERED = "Enter choice [1-3]"
FIRST_CHARACTER = "CHARACTER INITIALIZATION PROTOCOL"
NAME_PROMPT = "IDENTITY VERIFICATION"
UPDATED = "Your sleeve records changed while this menu was open"
NOTICE = "already decanting a sleeve in another"

_CARD_NAMES = [("Ilse", "Varga"), ("Odile", "Brandt"), ("Runa", "Strand"),
               ("Petra", "Holm"), ("Signe", "Dahl"), ("Tove", "Lind"),
               ("Agnes", "Berg"), ("Liv", "Moen"), ("Karin", "Vik"),
               ("Edda", "Nord"), ("Greta", "Falk"), ("Maren", "Hauge")]


class _Tab:
    """A connection that compares the way Evennia's sessions do: equal
    to any other from the same address. Two tabs open in one place."""
    address = "one place"
    puppet = puid = None        # what the test's own teardown reads

    def __init__(self):
        self.protocol_flags = {}
        self.data_out = Mock()
        self.sessionhandler = Mock()

    def __eq__(self, other):
        return getattr(other, "address", None) == self.address

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(self.address)


def _card(first, last):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


@override_settings(MAX_NR_CHARACTERS=1)
class _Stage(EvenniaTest):
    """An ordinary player's account. `self.connected` is who is connected
    on it at the moment."""

    def setUp(self):
        super().setUp()
        self.player = self.account2                     # no sleeve of its own
        self.assertEqual(list(self.player.active_sleeves), [])
        self.connected = []
        patcher = patch.object(self.player.sessions, "all",
                               side_effect=lambda: list(self.connected))
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        # What `puppet_object` leaves on a connection: the body it is in.
        self.puppet = Mock(
            side_effect=lambda session, body: setattr(session, "puppet", body))
        patcher = patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)
        for name in ("get_start_location", "get_spawn_location"):
            patcher = patch(f"commands.charcreate.{name}", return_value=self.room2)
            patcher.start(); self.addCleanup(patcher.stop)
        cards = itertools.cycle(_CARD_NAMES)
        patcher = patch("commands.charcreate.generate_random_template",
                        side_effect=lambda: _card(*next(cards)))
        patcher.start(); self.addCleanup(patcher.stop)

    def tearDown(self):
        menu = self.player.ndb._evmenu
        if menu:
            menu.close_menu()       # while the stand-in sessions still stand
        charcreate._cleanup_charcreate_ndb(self.player)
        super().tearDown()

    # -- who is connected --------------------------------------------

    def connect(self):
        session = Mock()
        session.protocol_flags = {}          # the menu reads the screen width
        session.puppet = None                # in no body, as at a menu
        self.connected.append(session)
        return session

    def log_in(self):
        session = self.connect()
        self.player.at_post_login(session=session)
        return session

    def has_typed(self, session):
        """The menu notes the session behind each line of input
        (`CmdEvMenuNode`); its text then goes to that one, and a turn is
        shown to the others as well."""
        self.player.ndb._evmenu._session = session

    def drop(self, session):
        self.connected.remove(session)

    def texts_sent_to(self, session):
        return [str(c.kwargs.get("text")) for c in session.data_out.call_args_list
                if c.kwargs.get("text") is not None]

    def shown(self, session, fragment):
        return any(fragment in t for t in self.texts_sent_to(session))

    def times_shown(self, session, fragment):
        return sum(fragment in t for t in self.texts_sent_to(session))

    def last_screen(self, session, fragment):
        """The last text sent that carries *fragment*."""
        return [t for t in self.texts_sent_to(session) if fragment in t][-1]

    # -- sleeves -----------------------------------------------------

    def sleeve(self, key, location=None):
        body = create_object("typeclasses.characters.Character", key=key,
                             location=location)
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def insure(self, body, standing=False):
        record = {"uid": body.sleeve_uid, "buyer_dbref": body.id,
                  "bought_at": 0, "buyer_key": body.key,
                  "blueprint_key": None, "account_id": None}
        if standing:
            record["perpetual"] = True
        restore_policy(record)

    def dies(self, body):
        body.archive_character(reason="death")

    def is_shelved(self, body):
        """The website's archive (`CharacterArchiveView.post`)."""
        body.archive_character(reason="manual", owner=self.player)

    def picks_a_sleeve_on_the_website(self, key=LATER):
        """A template card on the Decant Sleeve page: the sleeve is made,
        the dead body's record is forfeited, the sleeve is taken off the
        grid, the pointer is cleared."""
        body = self.sleeve(key, location=self.room1)
        forfeit_policy(self.player.db.last_character)
        body.location = None
        self.player.db.last_character = None
        return body

    def a_later_death(self, insured=True):
        later = self.picks_a_sleeve_on_the_website()
        if insured:
            self.insure(later)
        self.dies(later)
        self.assertEqual(list(self.player.active_sleeves), [])
        return later

    def the_first_death(self, standing=False):
        """A sleeve dies and the respawn menu opens for it, in a
        connection that has typed in it."""
        self.first = self.sleeve(FIRST, location=self.room1)
        self.insure(self.first, standing=standing)
        self.dies(self.first)
        session = self.log_in()
        self.has_typed(session)
        self.menu = self.player.ndb._evmenu
        return session

    def menu_body(self):
        return self.player.ndb.charcreate_old_character


class ReconnectingAlone(_Stage):

    def test_control_the_menu_opens_for_the_body_that_died(self):
        gone = self.the_first_death()
        self.assertEqual(self.menu_body(), self.first)
        self.assertTrue(self.shown(gone, FIRST_CLONE), self.texts_sent_to(gone))
        self.assertTrue(self.shown(gone, CLONE_OFFERED))

    def test_control_with_nothing_archived_since_they_are_back_where_they_left_off(self):
        gone = self.the_first_death()
        self.menu.parse_input("1")                      # on to the confirmation
        self.drop(gone)
        back = self.log_in()
        self.assertTrue(self.shown(back, CONFIRM), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, CHOICE))
        self.assertEqual(self.menu_body(), self.first)

    def test_after_a_later_death_the_menu_is_shown_for_that_death(self):
        gone = self.the_first_death()
        self.menu.parse_input("1")
        self.drop(gone)
        later = self.a_later_death()
        back = self.log_in()
        self.assertEqual(self.menu_body(), later)
        self.assertTrue(self.shown(back, CHOICE), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, CONFIRM), "the old screen was shown")
        self.assertTrue(self.shown(back, LATER_CLONE))
        self.assertTrue(self.shown(back, CLONE_OFFERED),
                        "the insured body's clone was not offered")
        self.assertFalse(self.shown(back, FIRST_CLONE))

    def test_they_are_shown_it_and_nothing_is_said_about_it(self):
        # They typed nothing from the old screen, so there is nothing to
        # explain; and there is no other session to be told about.
        gone = self.the_first_death()
        self.drop(gone)
        self.a_later_death()
        back = self.log_in()
        self.assertIn(LATER_CLONE, self.last_screen(back, CHOICE))
        self.assertFalse(self.shown(back, UPDATED), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, NOTICE))

    def test_a_sleeve_shelved_on_the_website_turns_it_too(self):
        # The ordinary way there: picked on the website, shelved on the
        # website. A shelved body is never cloned, and the line says so in
        # that body's name.
        gone = self.the_first_death()
        self.drop(gone)
        later = self.picks_a_sleeve_on_the_website()
        self.is_shelved(later)
        back = self.log_in()
        self.assertEqual(self.menu_body(), later)
        screen = self.last_screen(back, CHOICE)
        self.assertIn(LATER_CLONE, screen)
        self.assertIn(NOT_A_DEATH, screen)
        self.assertIn(CLONE_NOT_OFFERED, screen)
        self.assertNotIn(FIRST_CLONE, screen)

    def test_an_uninsured_later_body_is_refused_in_its_own_name(self):
        gone = self.the_first_death()
        self.drop(gone)
        self.a_later_death(insured=False)
        back = self.log_in()
        screen = self.last_screen(back, CHOICE)
        self.assertIn(LATER_CLONE, screen)
        self.assertIn("No sleeve policy on file.", screen)
        self.assertIn(CLONE_NOT_OFFERED, screen)

    def test_it_is_the_same_menu_and_nobody_is_disconnected(self):
        gone = self.the_first_death()
        self.drop(gone)
        self.a_later_death()
        back = self.log_in()
        self.assertIs(self.player.ndb._evmenu, self.menu, "a new menu was started")
        self.assertIs(self.menu._session, back)
        back.sessionhandler.disconnect.assert_not_called()

    def test_control_a_new_menu_over_one_in_use_disconnects_its_user(self):
        # Why the open menu is kept and not replaced.
        here = self.the_first_death()
        charcreate.start_character_creation(
            self.player, is_respawn=True, old_character=self.first)
        self.assertIsNot(self.player.ndb._evmenu, self.menu)
        here.sessionhandler.disconnect.assert_called_once()

    def test_a_sleeve_picked_then_spends_the_later_bodys_policy(self):
        gone = self.the_first_death()
        self.drop(gone)
        later = self.a_later_death()
        self.assertIsNotNone(policy_for(later.sleeve_uid))
        back = self.log_in()
        self.has_typed(back)
        self.menu.parse_input("1")
        self.menu.parse_input("y")
        self.assertEqual(len(self.player.active_sleeves), 1)
        self.puppet.assert_called_once()
        self.assertIsNone(policy_for(later.sleeve_uid),
                          "the later body's policy was left on file")

    def test_the_clone_then_asked_for_is_of_the_later_body(self):
        gone = self.the_first_death()
        self.drop(gone)
        later = self.a_later_death()
        back = self.log_in()
        self.has_typed(back)
        with patch("commands.charcreate.create_flash_clone",
                   side_effect=PolicyRefused("as far as this test goes")) as clone:
            self.menu.parse_input("4")
        clone.assert_called_once_with(self.player, later)

    def test_a_standing_policy_follows_a_clone_made_on_the_website(self):
        # The website's flash clone card re-issues a standing record in
        # the clone's name. When the clone dies in turn, the policy pays
        # for the clone of the clone, and a fresh start forfeits it.
        gone = self.the_first_death(standing=True)
        self.drop(gone)
        clone = charcreate.create_flash_clone(self.player, self.first)
        clone.location = None
        self.player.db.last_character = None
        self.assertEqual(clone.key, FIRST_CLONE)
        self.dies(clone)
        back = self.log_in()
        self.assertEqual(self.menu_body(), clone)
        screen = self.last_screen(back, CHOICE)
        self.assertIn("Jorge Jackson III", screen)
        self.assertIn(CLONE_OFFERED, screen, "the standing policy's clone was not offered")
        self.has_typed(back)
        self.menu.parse_input("1")
        self.menu.parse_input("y")
        self.assertIsNone(policy_for(clone.sleeve_uid),
                          "the standing record was left on file after a fresh start")


class AWindowLeftSitting(_Stage):
    """The connection never dropped: the old screen is still up."""

    def test_control_with_nothing_archived_since_a_pick_is_taken(self):
        here = self.the_first_death()
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM), self.texts_sent_to(here))
        self.assertFalse(self.shown(here, UPDATED))
        self.assertEqual(self.times_shown(here, CHOICE), 1)

    def test_a_pick_from_the_old_screen_is_not_taken(self):
        here = self.the_first_death()
        later = self.a_later_death()
        self.menu.parse_input("1")
        self.assertFalse(self.shown(here, CONFIRM), "the pick was taken")
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertEqual(self.times_shown(here, CHOICE), 2)
        screen = self.last_screen(here, CHOICE)
        self.assertIn(LATER_CLONE, screen)
        self.assertIn(CLONE_OFFERED, screen)
        self.assertNotIn(FIRST_CLONE, screen)
        self.assertEqual(self.menu_body(), later)

    def test_the_pick_after_that_is_taken(self):
        # Told once. The menu is current again and behaves as any other.
        here = self.the_first_death()
        self.a_later_death()
        self.menu.parse_input("1")
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM), self.texts_sent_to(here))
        self.assertEqual(self.times_shown(here, UPDATED), 1)

    def test_control_the_confirmation_makes_the_sleeve(self):
        self.the_first_death()
        self.menu.parse_input("1")
        self.menu.parse_input("y")
        self.assertEqual(len(self.player.active_sleeves), 1)
        self.puppet.assert_called_once()
        self.assertIsNone(policy_for(self.first.sleeve_uid))

    def test_a_sleeve_archived_under_the_confirmation_makes_no_sleeve(self):
        here = self.the_first_death()
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM))
        later = self.a_later_death()
        self.menu.parse_input("y")
        self.assertEqual(list(self.player.active_sleeves), [], "a sleeve was made")
        self.puppet.assert_not_called()
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))
        self.assertIsNotNone(policy_for(later.sleeve_uid))   # theirs to choose with
        self.assertIsNotNone(self.player.ndb._evmenu, "the menu closed")

    def test_control_back_from_the_confirmation_shows_the_same_choice(self):
        here = self.the_first_death()
        self.menu.parse_input("1")
        self.menu.parse_input("b")
        self.assertEqual(self.times_shown(here, CHOICE), 2)
        self.assertIn(FIRST_CLONE, self.last_screen(here, CHOICE))
        self.assertFalse(self.shown(here, UPDATED))

    def test_back_from_the_confirmation_does_not_show_the_old_body_again(self):
        here = self.the_first_death()
        self.menu.parse_input("1")
        self.a_later_death()
        self.menu.parse_input("b")
        screen = self.last_screen(here, CHOICE)
        self.assertIn(LATER_CLONE, screen)
        self.assertNotIn(FIRST_CLONE, screen)
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))

    def test_any_other_key_at_the_confirmation_does_not_show_the_old_card_again(self):
        here = self.the_first_death()
        self.menu.parse_input("1")
        self.assertEqual(self.times_shown(here, CONFIRM), 1)
        self.a_later_death()
        self.menu.parse_input("what")
        self.assertEqual(self.times_shown(here, CONFIRM), 1, "the old card was shown again")
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))

    def test_control_choice_four_asks_for_the_clone_of_the_menus_body(self):
        self.the_first_death()
        with patch("commands.charcreate.create_flash_clone",
                   side_effect=PolicyRefused("as far as this test goes")) as clone:
            self.menu.parse_input("4")
        clone.assert_called_once_with(self.player, self.first)

    def test_choice_four_from_the_old_screen_clones_nobody(self):
        # The first body's record is put back on file, so that nothing
        # but the new check stands between the keystroke and its clone.
        here = self.the_first_death()
        later = self.a_later_death()
        self.insure(self.first)
        with patch("commands.charcreate.create_flash_clone",
                   side_effect=PolicyRefused("as far as this test goes")) as clone:
            self.menu.parse_input("4")
            clone.assert_not_called()
            self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
            self.menu.parse_input("4")              # chosen from the new screen
        clone.assert_called_once_with(self.player, later)

    def test_every_connection_on_the_account_is_shown_the_new_choice(self):
        here = self.the_first_death()
        self.a_later_death()
        second = self.log_in()                      # shown the step (#3988)
        self.assertFalse(self.shown(second, NOTICE), self.texts_sent_to(second))
        self.assertEqual(self.times_shown(second, CHOICE), 1)
        self.assertEqual(self.menu_body(), self.first, "the menu turned before a line was typed")
        self.menu.parse_input("1")                  # typed in the first window
        for window in (here, second):
            # Once each: every screen of the menu goes to every connection.
            self.assertEqual(self.times_shown(window, UPDATED), 1,
                             self.texts_sent_to(window))
            self.assertIn(LATER_CLONE, self.last_screen(window, CHOICE))
        self.assertIs(self.menu._session, here, "the menu forgot who typed")

    def test_a_window_that_did_not_type_is_not_left_on_the_old_screen(self):
        # The other window types first and the menu turns. The window
        # that was left sitting then picks: from a screen it was shown.
        here = self.the_first_death()
        self.a_later_death()
        second = self.log_in()
        self.has_typed(second)
        self.menu.parse_input("look")               # typed in the second window
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.has_typed(here)
        self.menu.parse_input("1")
        picked = re.search(r"Selected: \|c([^|]+)\|n", self.last_screen(here, CONFIRM))
        self.assertIsNotNone(picked, self.last_screen(here, CONFIRM))
        self.assertIn(picked.group(1), self.last_screen(here, CHOICE),
                      "the card taken was not on the screen this window was shown")

    def test_a_line_typed_through_the_menus_own_command_is_asked_too(self):
        # Stock EvMenu's command on the account is the one way input
        # reaches a menu; it notes who typed and calls `parse_input`.
        here = self.the_first_death()
        later = self.a_later_death()
        elsewhere = self.connect()
        self.menu._session = elsewhere              # where it was last typed in
        cmd = CmdEvMenuNode()
        cmd.caller, cmd.session, cmd.raw_string = self.player, here, "1"
        cmd.func()
        self.assertIs(self.menu._session, here, "the command did not note who typed")
        self.assertEqual(self.menu_body(), later)
        self.assertFalse(self.shown(here, CONFIRM), "the pick was taken")
        for window in (here, elsewhere):
            self.assertIn(UPDATED, self.last_screen(window, CHOICE))
            self.assertIn(LATER_CLONE, self.last_screen(window, CHOICE))

    def _with_a_choice_that_fails(self, error):
        """The choice node as the menu holds it, failing with *error*."""
        def broken(caller, raw_string, **kwargs):
            raise error
        return patch.dict(self.menu._menutree, {"respawn_welcome": broken})

    def test_if_the_new_choice_fails_the_menu_is_left_as_it_was(self):
        here = self.the_first_death()
        later = self.a_later_death()
        second = self.log_in()
        ndb = self.player.ndb
        cards, opened_at = ndb.charcreate_data, ndb.charcreate_opened_at
        with self._with_a_choice_that_fails(RuntimeError("no cards today")):
            with self.assertRaises(RuntimeError):
                self.menu.parse_input("1")
        self.assertEqual(self.menu_body(), self.first)
        self.assertIs(ndb.charcreate_data, cards)
        self.assertEqual(ndb.charcreate_opened_at, opened_at)
        self.assertEqual(self.times_shown(here, CHOICE), 1)
        self.assertFalse(self.shown(here, CONFIRM), "the pick was taken")
        # Nobody is told their choices have changed when none came up.
        for window in (here, second):
            self.assertFalse(self.shown(window, UPDATED), self.texts_sent_to(window))
        # The second window has the screen it was shown on arriving (the
        # step the menu is at, #3988) and no other.
        self.assertEqual(self.times_shown(second, CHOICE), 1)
        # It still reads as behind, so the next line turns it.
        self.menu.parse_input("1")
        self.assertEqual(self.menu_body(), later)
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))
        self.assertIn(UPDATED, self.last_screen(second, CHOICE))

    def test_a_fault_evmenu_reports_and_carries_on_from_is_treated_the_same(self):
        # EvMenu turns a KeyError inside a node into a message to the
        # player and returns as if nothing had happened.
        here = self.the_first_death()
        later = self.a_later_death()
        with self._with_a_choice_that_fails(KeyError("first_name")):
            self.menu.parse_input("1")
        self.assertEqual(self.menu_body(), self.first)
        self.assertFalse(self.shown(here, CONFIRM), "the pick was taken")
        self.assertEqual(self.times_shown(here, CHOICE), 1)
        self.assertFalse(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.menu.parse_input("1")
        self.assertEqual(self.menu_body(), later)

    def test_on_a_reconnect_a_choice_that_fails_does_not_show_the_old_one(self):
        gone = self.the_first_death()
        self.drop(gone)
        self.a_later_death()
        with self._with_a_choice_that_fails(KeyError("first_name")):
            back = self.log_in()
        self.assertEqual(self.menu_body(), self.first)
        self.assertFalse(self.shown(back, CHOICE), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, UPDATED))

    def test_two_tabs_from_one_place_are_two_connections(self):
        # Evennia's sessions compare equal by address. Told apart by
        # equality, the second tab would be taken for the one that typed
        # and shown nothing.
        self.the_first_death()
        self.a_later_death()
        typed_in, other_tab = _Tab(), _Tab()
        self.assertEqual(typed_in, other_tab)
        self.connected[:] = [typed_in, other_tab]
        self.menu._session = typed_in
        self.menu.parse_input("1")
        for tab in (typed_in, other_tab):
            self.assertIn(LATER_CLONE, self.last_screen(tab, CHOICE))
        self.assertEqual(self.times_shown(typed_in, CHOICE), 1)
        self.assertEqual(self.times_shown(other_tab, CHOICE), 1)

    def test_an_account_that_has_its_living_sleeve_is_answered_as_before(self):
        # A later sleeve was shelved, and the website has since made a
        # third that is alive, with the pointer still on the shelved one
        # (the website clears it last). Nothing is left to decant.
        here = self.the_first_death()
        self.a_later_death()
        living = self.sleeve("Web Made I")
        self.assertIsNone(charcreate._archived_since_the_menu_opened(self.player))
        self.menu.parse_input("1")
        self.assertFalse(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertIsNone(self.player.ndb._evmenu, "the menu stayed open")
        self.puppet.assert_called_once_with(here, living)

    def test_staff_owed_a_respawn_beside_a_living_sleeve_are_still_turned(self):
        # The slot limit does not apply to staff, so with a living sleeve
        # they still have a decant to make (`_has_its_sleeve_already`).
        self.player.permissions.add("Developer")
        here = self.the_first_death()
        later = self.a_later_death()
        self.sleeve("Web Made I")
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertEqual(self.menu_body(), later)

    def test_control_a_line_sent_to_the_account_reaches_both(self):
        here = self.the_first_death()
        second = self.log_in()
        self.player.msg("to the account")
        self.assertTrue(self.shown(here, "to the account"))
        self.assertTrue(self.shown(second, "to the account"))


class WhatDoesNotTurnAMenu(_Stage):

    def test_a_pointer_cleared_since_leaves_the_menu_as_it_was_opened(self):
        here = self.the_first_death()
        self.player.db.last_character = None
        self.assertIsNone(charcreate._archived_since_the_menu_opened(self.player))
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM), self.texts_sent_to(here))
        self.assertEqual(self.menu_body(), self.first)

    def test_a_pointer_to_a_living_sleeve_does_not_and_is_not_touched(self):
        # `archive_character` names the sleeve on the account before it
        # marks it archived; a question asked between the two only reads.
        self.the_first_death()
        living = self.sleeve(LATER)
        living.db.archived_date = self.player.ndb.charcreate_opened_at + 60
        self.player.db.last_character = living
        self.assertIsNone(charcreate._archived_since_the_menu_opened(self.player))
        self.assertFalse(charcreate._turned_to_the_latest_archive(self.menu, tell=True))
        self.assertEqual(self.player.db.last_character, living)
        self.assertEqual(self.menu_body(), self.first)

    def test_control_the_same_question_sees_a_sleeve_archived_since(self):
        self.the_first_death()
        later = self.a_later_death()
        self.assertEqual(charcreate._archived_since_the_menu_opened(self.player), later)

    def test_a_sleeve_archived_in_the_instant_the_menu_opened_counts_as_since(self):
        self.the_first_death()
        later = self.a_later_death()
        later.db.archived_date = self.player.ndb.charcreate_opened_at
        self.assertEqual(charcreate._archived_since_the_menu_opened(self.player), later)

    def test_a_sleeve_whose_archive_has_not_written_its_date_does_not(self):
        # `archive_character` writes the date after the flag that marks
        # the sleeve archived, and the website's shelve runs on another
        # thread.
        self.the_first_death()
        later = self.a_later_death()
        later.db.archived_date = None
        self.assertIsNone(charcreate._archived_since_the_menu_opened(self.player))

    def _a_menu_for_a_body_of_another_account(self):
        """Staff in a body that belongs to another account are given that
        body's menu when it dies (NEW_PLAYER_EXPERIENCE_SPEC, section 1)."""
        borrowed = create_object("typeclasses.characters.Character",
                                 key="Somebody Else I", location=self.room1)
        here = self.connect()
        charcreate.start_character_creation(
            self.player, is_respawn=True, old_character=borrowed)
        self.player.ndb._evmenu._session = here
        return here, borrowed

    def test_a_sleeve_archived_before_the_menu_opened_does_not(self):
        # The account's own sleeve died earlier. Nothing changed while
        # this menu was open, so it carries on as it was opened.
        own = self.sleeve(LATER, location=self.room1)
        self.dies(own)
        own.db.archived_date = own.db.archived_date - 60
        here, borrowed = self._a_menu_for_a_body_of_another_account()
        self.player.ndb._evmenu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM), self.texts_sent_to(here))
        self.assertFalse(self.shown(here, UPDATED))
        self.assertEqual(self.menu_body(), borrowed)

    def test_control_the_same_sleeve_archived_after_it_opened_does(self):
        own = self.sleeve(LATER, location=self.room1)
        here, _ = self._a_menu_for_a_body_of_another_account()
        self.dies(own)
        self.player.ndb._evmenu.parse_input("1")
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertEqual(self.menu_body(), own)

    def test_a_menu_whose_own_body_is_gone_still_turns(self):
        here = self.the_first_death()
        later = self.a_later_death()
        self.first.delete()
        self.menu.parse_input("1")
        self.assertEqual(self.menu_body(), later)
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))

    def test_a_menu_that_is_not_the_character_menu_is_only_shown_again(self):
        self.the_first_death()
        self.a_later_death()
        other = Mock()
        charcreate.show_menu_again(other)
        other.display_nodetext.assert_called_once()
        other.goto.assert_not_called()
        self.assertEqual(self.menu_body(), self.first)


class AFirstCharacterMenuLeftOpen(_Stage):
    """Not put to the owner: the same rule, where the menu left open is
    the one for a first character."""

    def a_first_character_made_elsewhere_dies(self):
        made = self.sleeve(LATER)               # the website's form: no pointer
        self.insure(made)
        self.dies(made)
        return made

    def test_control_reconnecting_shows_the_first_character_menu_again(self):
        gone = self.log_in()
        self.assertTrue(self.shown(gone, FIRST_CHARACTER))
        self.drop(gone)
        back = self.log_in()
        self.assertTrue(self.shown(back, FIRST_CHARACTER), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, CHOICE))

    def test_reconnecting_after_a_death_shows_the_respawn_menu(self):
        gone = self.log_in()
        menu = self.player.ndb._evmenu
        self.has_typed(gone)
        self.drop(gone)
        made = self.a_first_character_made_elsewhere_dies()
        back = self.log_in()
        self.assertIs(self.player.ndb._evmenu, menu)
        self.assertFalse(self.shown(back, FIRST_CHARACTER), self.texts_sent_to(back))
        self.assertIn(LATER_CLONE, self.last_screen(back, CHOICE))
        self.assertEqual(self.menu_body(), made)
        self.assertTrue(self.player.ndb.charcreate_is_respawn)

    def test_control_enter_goes_on_to_the_name(self):
        here = self.log_in()
        self.has_typed(here)
        self.player.ndb._evmenu.parse_input("")
        self.assertTrue(self.shown(here, NAME_PROMPT), self.texts_sent_to(here))
        self.assertFalse(self.shown(here, UPDATED))

    def test_the_next_thing_typed_after_a_death_shows_the_respawn_menu(self):
        here = self.log_in()
        self.has_typed(here)
        made = self.a_first_character_made_elsewhere_dies()
        self.player.ndb._evmenu.parse_input("")
        self.assertFalse(self.shown(here, NAME_PROMPT), "the first-character menu went on")
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))
        self.assertEqual(self.menu_body(), made)
