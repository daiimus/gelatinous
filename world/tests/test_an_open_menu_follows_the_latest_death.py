"""An open character menu follows the account's latest death (#3982).

A menu is opened for one body and notes it (`ndb.charcreate_old_character`).
Nothing closes a menu when its connection drops, and the website is a second
door, so this could happen:

1. A sleeve dies with its player connected. The respawn menu opens for it.
   The player does not choose: the connection drops, or the window is left.
2. They pick a new sleeve on the website.
3. That sleeve is archived in turn before they type in the game.
4. They come back to the menu.

The menu was still the one for the first death. Its flash clone line named
the first body, whose policy record the website had already spent or
forfeited, so the clone of the body that had just died was never offered,
insured or not; and a sleeve picked from it forfeited the first body's
record and left the later body's on file.

Owner, 2026-12-26, shown steps 1 to 4 with a reconnect, and the
recommendation that the menu be opened afresh for the body that just died:
"You may."

What is pinned here:

* **Reconnecting alone** (`Account.at_post_login`): the menu is shown from
  the start, for the later death, and nothing is said about it.
* **A window that was left sitting**: the choice typed from the old screen
  is not taken. The player is told why and shown the choice for the later
  death. Checked at the pick, at the decant, and at the clone.
* **The menu is the same object.** A new menu over an open one closes it,
  and closing a menu on an account with no living sleeve disconnects the
  connection that was using it.
* **A first-character menu** left open across the life and death of a first
  character made elsewhere becomes the respawn menu. Not put to the owner.
* **What is not a later death**: a pointer that names nothing archived. The
  menu carries on as it was opened and the pointer is not touched.

Harness notes: a real account, the real menu stepped with `parse_input`
(synchronous; no reactor under `evennia test`, #3211), and plain `Mock`
connections (a `MagicMock` iterates as an empty list of sessions). The
website's respawn is stood in for by `picks_a_sleeve_on_the_website`, which
does the three things `CharacterCreateView.handle_respawn_submission` does
for a card. The cards are fixed, not rolled.
"""
import itertools
from unittest.mock import Mock, patch

from django.test import override_settings
from evennia import create_object
from evennia.objects.models import ObjectDB
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import (PolicyRefused, forfeit_policy, policy_for,
                             restore_policy, void_policy)

FIRST, FIRST_CLONE = "Jorge Jackson I", "Jorge Jackson II"
LATER, LATER_CLONE = "Mara Quill I", "Mara Quill II"

CHOICE = "AVAILABLE SLEEVES"                  # respawn_welcome
CONFIRM = "SLEEVE CONFIGURATION"              # respawn_confirm_template
CLONE_OFFERED = "Enter choice [1-4]"
CLONE_NOT_OFFERED = "Enter choice [1-3]"
FIRST_CHARACTER = "CHARACTER INITIALIZATION PROTOCOL"
UPDATED = "Your sleeve records changed while this menu was open"
NOTICE = "already decanting a sleeve in another"

_CARD_NAMES = [("Ilse", "Varga"), ("Odile", "Brandt"), ("Runa", "Strand"),
               ("Petra", "Holm"), ("Signe", "Dahl"), ("Tove", "Lind"),
               ("Agnes", "Berg"), ("Liv", "Moen"), ("Karin", "Vik"),
               ("Edda", "Nord"), ("Greta", "Falk"), ("Maren", "Hauge")]


def _card(first, last):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


def _is_node(ret):
    """EvMenu shows a `(text, options)` tuple with options; anything else
    (a bare string, None) closes the menu."""
    return isinstance(ret, tuple) and len(ret) == 2 and bool(ret[1])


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
        self.puppet = Mock()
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

    def log_in(self):
        session = Mock()
        session.protocol_flags = {}          # the menu reads the screen width
        self.connected.append(session)
        self.player.at_post_login(session=session)
        return session

    def has_typed(self, session):
        """The menu notes the session behind each line of input
        (`CmdEvMenuNode`); from then on its text goes to that one alone."""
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

    def sleeve(self, key):
        body = create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def insure(self, body):
        restore_policy({"uid": body.sleeve_uid, "buyer_dbref": body.id,
                        "bought_at": 0, "buyer_key": body.key,
                        "blueprint_key": None, "account_id": None})

    def dies(self, body):
        body.archive_character(reason="death")

    def picks_a_sleeve_on_the_website(self, key=LATER):
        """A card picked on the Decant Sleeve page: the dead body's record
        is forfeited, the sleeve is made, the pointer is cleared."""
        forfeit_policy(self.player.db.last_character)
        body = self.sleeve(key)
        self.player.db.last_character = None
        return body

    def a_later_death(self, insured=True):
        later = self.picks_a_sleeve_on_the_website()
        if insured:
            self.insure(later)
        self.dies(later)
        self.assertEqual(list(self.player.active_sleeves), [])
        return later

    def the_first_death(self):
        """A sleeve dies and the respawn menu opens for it, in a
        connection that has typed in it."""
        self.first = self.sleeve(FIRST)
        self.insure(self.first)
        self.dies(self.first)
        session = self.log_in()
        self.has_typed(session)
        self.menu = self.player.ndb._evmenu
        return session

    def menu_is_for(self):
        return self.player.ndb.charcreate_old_character


class ReconnectingAlone(_Stage):

    def test_control_the_menu_opens_for_the_body_that_died(self):
        gone = self.the_first_death()
        self.assertEqual(self.menu_is_for(), self.first)
        self.assertTrue(self.shown(gone, FIRST_CLONE), self.texts_sent_to(gone))
        self.assertTrue(self.shown(gone, CLONE_OFFERED))

    def test_control_with_no_later_death_they_are_back_where_they_left_off(self):
        gone = self.the_first_death()
        self.menu.parse_input("1")                      # on to the confirmation
        self.drop(gone)
        back = self.log_in()
        self.assertTrue(self.shown(back, CONFIRM), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, CHOICE))
        self.assertEqual(self.menu_is_for(), self.first)

    def test_after_a_later_death_the_menu_is_shown_for_that_death(self):
        gone = self.the_first_death()
        self.menu.parse_input("1")
        self.drop(gone)
        later = self.a_later_death()
        back = self.log_in()
        self.assertEqual(self.menu_is_for(), later)
        self.assertTrue(self.shown(back, CHOICE), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, CONFIRM), "the old screen was shown")
        self.assertTrue(self.shown(back, LATER_CLONE))
        self.assertTrue(self.shown(back, CLONE_OFFERED),
                        "the insured body's clone was not offered")
        self.assertFalse(self.shown(back, FIRST_CLONE))

    def test_nothing_is_said_about_it(self):
        # They typed nothing from the old screen, so there is nothing to
        # explain; and there is no other session to be told about.
        gone = self.the_first_death()
        self.drop(gone)
        self.a_later_death()
        back = self.log_in()
        self.assertFalse(self.shown(back, UPDATED), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, NOTICE))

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

    def test_control_a_new_menu_over_an_open_one_disconnects_its_user(self):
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

    def test_beside_a_live_connection_the_menu_waits_for_its_own_window(self):
        here = self.the_first_death()
        later = self.a_later_death()
        second = self.log_in()
        self.assertTrue(self.shown(second, NOTICE), self.texts_sent_to(second))
        self.assertEqual(self.menu_is_for(), self.first)
        self.assertIs(self.menu._session, here)
        self.menu.parse_input("1")                      # typed in the first window
        self.assertEqual(self.menu_is_for(), later)
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))


class AWindowLeftSitting(_Stage):
    """The connection never dropped: the old screen is still up."""

    def test_control_with_no_later_death_a_pick_is_taken(self):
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
        self.assertEqual(self.menu_is_for(), later)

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

    def test_a_later_death_under_the_confirmation_makes_no_sleeve(self):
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

    def test_control_the_clone_step_clones_the_body_the_menu_is_for(self):
        self.the_first_death()
        with patch("commands.charcreate.create_flash_clone",
                   side_effect=PolicyRefused("as far as this test goes")) as clone:
            charcreate.respawn_flash_clone(self.player, "")
        clone.assert_called_once_with(self.player, self.first)

    def test_the_clone_step_does_not_clone_an_earlier_body(self):
        # The pick checks first, in the same keystroke; this is the step's
        # own check, reached directly. The first body's record is put back
        # on file so that nothing else would refuse it.
        here = self.the_first_death()
        later = self.a_later_death()
        self.insure(self.first)
        with patch("commands.charcreate.create_flash_clone") as clone:
            ret = charcreate.respawn_flash_clone(self.player, "")
        clone.assert_not_called()
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn(CHOICE, ret[0])
        self.assertIn(LATER_CLONE, ret[0])
        self.assertTrue(self.shown(here, UPDATED))
        self.assertEqual(self.menu_is_for(), later)

    def test_a_menu_for_another_accounts_body_turns_to_the_accounts_own_death(self):
        # Staff in a body that belongs to another account are given that
        # body's menu when it dies (NEW_PLAYER_EXPERIENCE_SPEC, section 1).
        # The respawn they are owed themselves is the one on their account.
        own = self.sleeve(LATER)
        self.dies(own)
        borrowed = create_object("typeclasses.characters.Character",
                                 key="Somebody Else I", location=self.room1)
        here = Mock(); here.protocol_flags = {}
        self.connected.append(here)
        charcreate.start_character_creation(
            self.player, is_respawn=True, old_character=borrowed)
        menu = self.player.ndb._evmenu
        menu._session = here
        menu.parse_input("1")
        self.assertEqual(self.menu_is_for(), own)
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))


class WhatIsNotALaterDeath(_Stage):

    def test_a_pointer_cleared_since_leaves_the_menu_as_it_was_opened(self):
        here = self.the_first_death()
        self.player.db.last_character = None
        self.assertIsNone(charcreate._owed_since_the_menu_opened(self.player))
        self.menu.parse_input("1")
        self.assertTrue(self.shown(here, CONFIRM), self.texts_sent_to(here))
        self.assertEqual(self.menu_is_for(), self.first)

    def test_a_pointer_to_a_living_sleeve_is_not_one_and_is_not_touched(self):
        # `archive_character` names the sleeve on the account before it
        # marks it archived; a question asked between the two only reads.
        self.the_first_death()
        living = self.sleeve(LATER)
        self.player.db.last_character = living
        self.assertIsNone(charcreate._owed_since_the_menu_opened(self.player))
        self.assertFalse(charcreate._reopened_for_a_later_death(self.player))
        self.assertEqual(self.player.db.last_character, living)
        self.assertEqual(self.menu_is_for(), self.first)

    def test_control_the_same_question_sees_a_later_death(self):
        self.the_first_death()
        later = self.a_later_death()
        self.assertEqual(charcreate._owed_since_the_menu_opened(self.player), later)

    def test_a_menu_whose_body_is_gone_turns_to_the_death_on_record(self):
        here = self.the_first_death()
        later = self.a_later_death()
        self.first.delete()
        self.menu.parse_input("1")
        self.assertEqual(self.menu_is_for(), later)
        self.assertIn(LATER_CLONE, self.last_screen(here, CHOICE))


class AFirstCharacterMenuLeftOpen(_Stage):
    """Not put to the owner: the same rule, where the menu left open is
    the one for a first character."""

    TYPED = {'first_name': 'Nadia', 'last_name': 'Okoro', 'sex': 'female',
             'height': 'average', 'build': 'average', 'hair_color': None,
             'hair_style': None, 'grit': 75, 'resonance': 75, 'intellect': 75,
             'motorics': 75}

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
        self.assertEqual(self.menu_is_for(), made)
        self.assertTrue(self.player.ndb.charcreate_is_respawn)

    def test_control_the_last_step_makes_the_first_character(self):
        here = self.log_in()
        self.has_typed(here)
        self.player.ndb.charcreate_data.update(self.TYPED)
        charcreate.first_char_finalize(self.player, "")
        self.assertEqual([c.key for c in self.player.active_sleeves], ["Nadia Okoro I"])

    def test_the_last_step_after_a_death_makes_none_and_shows_the_respawn_menu(self):
        here = self.log_in()
        self.has_typed(here)
        self.player.ndb.charcreate_data.update(self.TYPED)
        made = self.a_first_character_made_elsewhere_dies()
        ret = charcreate.first_char_finalize(self.player, "")
        self.assertEqual(ObjectDB.objects.filter(db_key="Nadia Okoro I").count(), 0)
        self.assertEqual(list(self.player.active_sleeves), [])
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn(CHOICE, ret[0])
        self.assertIn(LATER_CLONE, ret[0])
        self.assertTrue(self.shown(here, UPDATED), self.texts_sent_to(here))
        self.assertEqual(self.menu_is_for(), made)
