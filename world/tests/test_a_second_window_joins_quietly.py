"""A second window joins a sleeve quietly (#3996).

An account may be in one sleeve from several connections at once. When a
second connection joined a sleeve that was already awake (a second login,
or the other windows waking at the end of the character menu, #3988),
`Character.at_post_puppet` ran as for a first waking: the connection
already in the sleeve was shown the room again, and the room was told
"NAME stirs as consciousness returns." for a sleeve that had never left.

Owner, 2026-12-31, shown a second window joining a character that is
already awake, with the recommendation that only the joining window is
shown the room and nobody else in the room is told anything: "You may."

What is pinned here:

* **The connection that joins is shown the room, once.**
* **A connection already in the sleeve is not shown it again.**
* **The room is told nothing at a join**, neither the stir line nor the
  decant scene.
* **Evennia's own two lines about sharing still arrive**: they come from
  `puppet_object` and are not the game's.
* **A first waking is as it was**: the look, and the stir line to the
  room. After everyone has left, the next waking is a first one again.

Harness notes: a real account and real sessions logged in through the
session handler, so the login is `Account.at_post_login` and the waking
is Evennia's `puppet_object` calling the hook under test. `EvenniaTest`
stands a Mock in for the session handler's `data_out`: what a connection
was sent is read from it. A bystander in a test hears no room broadcast
(`msg_room_identity` skips an observer with no connected session), so
what the room is told is read from the arguments handed to the
broadcast, with a control that a first waking does hand it the line.
"""
import itertools
from unittest.mock import patch

import evennia
from django.test import override_settings
from evennia import create_object
from evennia.server.serversession import ServerSession
from evennia.utils.test_resources import EvenniaTest

from typeclasses.characters import Character
from world import identity_utils
from world.insurance import void_policy

STIRS = "stirs as consciousness returns"
SHARING = "with another of your sessions"
SHARED = "is now shared from another of your sessions"


@override_settings(MAX_NR_CHARACTERS=1)
class _Windows(EvenniaTest):
    """An ordinary player's account with one living sleeve, connected as
    many times as the test asks."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the account must start with nobody connected")
        self._sessids = itertools.count(70)
        self.sent = evennia.SESSION_HANDLER.data_out          # a Mock, see above
        self.sleeve = create_object(Character, key="Vera Halloway I", location=None)
        self.sleeve.db.prelogout_location = self.room1
        # The lock `create_character` gives a sleeve: its account may wake in it.
        self.sleeve.locks.add(f"puppet:id({self.sleeve.id}) or pid({self.player.id}) "
                              "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(self.sleeve)
        self.addCleanup(void_policy, self.sleeve.sleeve_uid)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch("world.identity_utils.msg_room_identity",
                        wraps=identity_utils.msg_room_identity)
        self.told_the_room = patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(self._everyone_leaves)      # if setUp itself fails

    def tearDown(self):
        # Before `EvenniaTest` puts the real `disconnect` back and deletes
        # the account, which disconnects whoever is still on it.
        self._everyone_leaves()
        super().tearDown()

    def _everyone_leaves(self):
        for session in list(self.player.sessions.all()):
            self.player.unpuppet_object(session)
            del evennia.SESSION_HANDLER[session.sessid]

    def log_in(self):
        sessid = next(self._sessids)
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"), evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        window = evennia.SESSION_HANDLER.session_from_sessid(sessid)
        evennia.SESSION_HANDLER.login(window, self.player, testmode=True)
        self.assertEqual(window.puppet, self.sleeve,
                         "harness: the login must wake the sleeve")
        return window

    def mark(self):
        return len(self.sent.call_args_list)

    def sent_to(self, window, since=0):
        return [call.kwargs.get("text") for call in self.sent.call_args_list[since:]
                if call.args and call.args[0] is window
                and call.kwargs.get("text") is not None]

    def looks_at_the_room(self, window, since=0):
        """How many times the connection was shown the room: the look a
        waking sends is marked as one."""
        return sum(1 for text in self.sent_to(window, since)
                   if isinstance(text, tuple) and len(text) > 1
                   and isinstance(text[1], dict) and text[1].get("type") == "look")

    def read(self, window, fragment, since=0):
        return any(fragment in str(text) for text in self.sent_to(window, since))

    def lines_told_to_the_room(self):
        return [str(call.args[1]) for call in self.told_the_room.call_args_list]


class AFirstWaking(_Windows):
    """As it was. These are the controls for the join."""

    def test_control_it_is_shown_the_room_once(self):
        first = self.log_in()
        self.assertEqual(self.looks_at_the_room(first), 1, self.sent_to(first))

    def test_control_the_room_is_told_the_sleeve_stirs(self):
        self.log_in()
        told = self.lines_told_to_the_room()
        self.assertEqual(len(told), 1, told)
        self.assertIn(STIRS, told[0])


class ASecondWindowJoins(_Windows):

    def setUp(self):
        super().setUp()
        self.first = self.log_in()
        self.told_the_room.reset_mock()
        self.since = self.mark()
        self.second = self.log_in()
        self.assertEqual(self.sleeve.sessions.count(), 2,
                         "harness: both connections must be in the sleeve")

    def test_the_one_that_joins_is_shown_the_room_once(self):
        self.assertEqual(self.looks_at_the_room(self.second, self.since), 1,
                         self.sent_to(self.second, self.since))

    def test_the_one_already_in_it_is_not_shown_the_room_again(self):
        self.assertEqual(self.looks_at_the_room(self.first, self.since), 0,
                         self.sent_to(self.first, self.since))
        self.assertEqual(self.looks_at_the_room(self.first), 1)

    def test_the_room_is_told_nothing(self):
        self.assertEqual(self.lines_told_to_the_room(), [])

    def test_evennias_own_lines_about_sharing_still_arrive(self):
        self.assertTrue(self.read(self.second, SHARING, self.since),
                        self.sent_to(self.second, self.since))
        self.assertTrue(self.read(self.first, SHARED, self.since),
                        self.sent_to(self.first, self.since))

    def test_a_third_window_is_shown_the_room_and_the_other_two_are_not(self):
        since = self.mark()
        third = self.log_in()
        self.assertEqual(self.looks_at_the_room(third, since), 1)
        self.assertEqual(self.looks_at_the_room(self.first, since), 0)
        self.assertEqual(self.looks_at_the_room(self.second, since), 0)
        self.assertEqual(self.lines_told_to_the_room(), [])

    def test_after_everyone_has_left_the_next_waking_is_a_first_one_again(self):
        self._everyone_leaves()
        self.told_the_room.reset_mock()
        since = self.mark()
        back = self.log_in()
        self.assertEqual(self.looks_at_the_room(back, since), 1)
        told = self.lines_told_to_the_room()
        self.assertEqual(len(told), 1, told)
        self.assertIn(STIRS, told[0])

    def test_control_one_leaving_while_the_other_stays_tells_the_room_nothing(self):
        # As before this change: the sleeve is still in play.
        self.told_the_room.reset_mock()
        self.player.unpuppet_object(self.second)
        self.assertEqual(self.sleeve.sessions.count(), 1)
        self.assertEqual(self.lines_told_to_the_room(), [])
        self.assertEqual(self.sleeve.location, self.room1)


class AJoinDuringADecant(_Windows):
    """The first waking of a new sleeve plays the decant scene to the
    room and sends the policy card. A window that joins right after (the
    other windows at the end of the character menu) gets neither."""

    def test_the_scene_and_the_card_are_for_the_first_waking_only(self):
        self.sleeve.db.decant_announce_pending = True
        first = self.log_in()
        told = self.lines_told_to_the_room()
        self.assertEqual(len(told), 1, told)
        self.assertIn("decanting", told[0])
        self.assertTrue(self.read(first, "A card is taped inside the pod lid"))
        self.told_the_room.reset_mock()
        since = self.mark()

        second = self.log_in()

        self.assertEqual(self.lines_told_to_the_room(), [])
        self.assertEqual(self.looks_at_the_room(second, since), 1)
        self.assertFalse(self.read(second, "A card is taped", since))
        self.assertFalse(self.read(first, "A card is taped", since))
        self.assertIsNone(self.sleeve.attributes.get("decant_announce_pending"))

    def test_a_decant_that_was_not_played_is_played_for_the_next_connection(self):
        # The first waking failed part-way: the connection is in the body
        # and the scene and the card are still owed. A quiet join would
        # leave them owed until everyone had left, and then play a decant
        # for a sleeve long in use.
        self.sleeve.db.decant_announce_pending = True
        with patch.object(Character, "at_look", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.log_in()
        self.assertEqual(self.sleeve.sessions.count(), 1,
                         "harness: the first connection must be in the body")
        self.assertEqual(self.lines_told_to_the_room(), [])
        self.assertTrue(self.sleeve.attributes.get("decant_announce_pending"))
        since = self.mark()

        second = self.log_in()

        told = self.lines_told_to_the_room()
        self.assertEqual(len(told), 1, told)
        self.assertIn("decanting", told[0])
        self.assertTrue(self.read(second, "A card is taped inside the pod lid", since))
        self.assertIsNone(self.sleeve.attributes.get("decant_announce_pending"))
