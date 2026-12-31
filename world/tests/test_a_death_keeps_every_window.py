"""A death keeps every window, and each is shown the respawn menu (#3988).

An account may be connected several times over (two telnet clients, two
tabs of the web client): its connections share one character. The step
from a death to the respawn menu was written for one connection. It took
the account's first connection out of the body, and `archive_character`
then disconnected any connection still in the body it archived ("Sleeve
has been archived. Please reconnect to continue."). The first connection
alone got the death notice and the menu, and the menu then answered only
whichever connection typed.

Owner, 2026-12-31, shown two windows on one character that dies, with the
recommendation that both stay connected, both show the death notice and
the respawn menu, an answer typed in either shows in both, and both wake
in the new sleeve: "You may."

What is pinned here:

* **Two connections in the body that dies**: neither is disconnected,
  both are taken out of the body, and each is sent the death notice and
  the choice of sleeves, once.
* **The menu from there**: a line typed in one connection is answered in
  both, and the decant wakes both in the new sleeve.
* **A connection sitting at an older menu** while another plays the
  sleeve that dies is kept too. The open menu becomes the respawn menu
  for the body that died; a new menu would have closed it, and closing a
  menu on an account with no living sleeve disconnects the connection
  that was using it.
* **A connection that is in another body** is left in it. Only staff can
  hold a second living sleeve. The account's first connection used to be
  taken out of whatever body it was in.

Harness notes: a real account, real sessions logged in through the
session handler (so the login is `Account.at_post_login` and the waking
is Evennia's `puppet_object`), and the real death step
(`_handle_corpse_creation_and_transition`). `EvenniaTest` stands a Mock in
for the session handler's `data_out` and `disconnect`, so what a
connection was sent, and whether one was disconnected, is read from
those. Lines are typed through the command stock EvMenu puts on the
account (`CmdEvMenuNode`), which is where the note of who typed is made.
"""
import itertools
from unittest.mock import patch

import evennia
from django.test import override_settings
from evennia import create_object, create_script
from evennia.server.serversession import ServerSession
from evennia.utils.evmenu import CmdEvMenuNode
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from typeclasses.characters import Character
from typeclasses.death_progression import DeathProgressionScript
from world.insurance import void_policy

DYING = "Jorge Jackson I"

DIED = "Your character has died and cannot be revived"
CHOICE = "AVAILABLE SLEEVES"                  # respawn_welcome
CONFIRM = "SLEEVE CONFIGURATION"              # respawn_confirm_template
DECANTED = "CONSCIOUSNESS TRANSFER COMPLETE"
NAME_PROMPT = "What is your FIRST name?"
ARCHIVED = "Sleeve has been archived"
ANOTHER_SESSION = "already decanting a sleeve in another"

_CARD_NAMES = [("Ilse", "Varga"), ("Odile", "Brandt"), ("Runa", "Strand")]


def _card(first, last):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


@override_settings(MAX_NR_CHARACTERS=1)
class _Windows(EvenniaTest):
    """An ordinary player's account, connected as many times as the test
    asks. `self.account2` has no session of the harness's own."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the account must start with nobody connected")
        self.assertEqual(list(self.player.active_sleeves), [],
                         "harness: the account must start with no living sleeve")
        self._sessids = itertools.count(50)
        self.sent = evennia.SESSION_HANDLER.data_out          # a Mock, see above
        self.kick = evennia.SESSION_HANDLER.disconnect        # a Mock, see above
        for name in ("get_start_location", "get_spawn_location"):
            patcher = patch(f"commands.charcreate.{name}", return_value=self.room2)
            patcher.start(); self.addCleanup(patcher.stop)
        cards = itertools.cycle(_CARD_NAMES)
        patcher = patch("commands.charcreate.generate_random_template",
                        side_effect=lambda: _card(*next(cards)))
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(self._everyone_leaves)      # if setUp itself fails

    def tearDown(self):
        # Before `EvenniaTest` puts the real `disconnect` back and
        # deletes the account, which disconnects whoever is still on it.
        self._everyone_leaves()
        super().tearDown()

    def _everyone_leaves(self):
        menu = self.player.ndb._evmenu
        if menu:
            menu.close_menu()
        charcreate._cleanup_charcreate_ndb(self.player)
        for session in list(self.player.sessions.all()):
            self.player.unpuppet_object(session)
            del evennia.SESSION_HANDLER[session.sessid]

    # -- who is connected --------------------------------------------

    def log_in(self):
        """A real session, logged in the way a client is: the session
        handler calls `Account.at_post_login`."""
        sessid = next(self._sessids)
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"), evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        session = evennia.SESSION_HANDLER.session_from_sessid(sessid)
        evennia.SESSION_HANDLER.login(session, self.player, testmode=True)
        return session

    def types(self, session, *lines):
        for line in lines:
            cmd = CmdEvMenuNode()
            cmd.caller, cmd.session, cmd.raw_string = self.player, session, line
            cmd.func()

    def texts_sent_to(self, session):
        texts = []
        for call in self.sent.call_args_list:
            text = call.kwargs.get("text")
            if call.args and call.args[0] is session and text is not None:
                texts.append(str(text))
        return texts

    def times_shown(self, session, fragment):
        return sum(fragment in t for t in self.texts_sent_to(session))

    def kicked(self):
        """The connections that were disconnected, and what each was told.

        `disconnect` is a stand-in, so a connection it was called for is
        still on the account and is still sent what the account is sent.
        Whether one was cut off is therefore asked here and nowhere else:
        the "sent once" tests below read the same on the old code."""
        return [(c.args[0], c.kwargs.get("reason")) for c in self.kick.call_args_list]

    # -- the sleeve and its death ------------------------------------

    def a_living_sleeve(self, key=DYING):
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        # The lock `create_character` gives a sleeve: its account may wake in it.
        body.locks.add(f"puppet:id({body.id}) or pid({self.player.id}) "
                       "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def dies(self, body):
        """The step a completed death takes: corpse, the body out of
        play, the account to the respawn menu."""
        _ = body.medical_state
        body.medical_state.blood_level = 0.0
        script = create_script(DeathProgressionScript, obj=body)
        with patch("typeclasses.death_progression.logger.log_trace") as trace:
            script._handle_corpse_creation_and_transition(body)
        # The step contains its own failures (#469); a contained one
        # would leave every check below reading a half-done death.
        trace.assert_not_called()
        self.assertTrue(body.db.archived, "harness: the death did not archive the body")


class TwoWindowsInTheBodyThatDies(_Windows):

    def setUp(self):
        super().setUp()
        self.body = self.a_living_sleeve()
        self.first = self.log_in()
        self.second = self.log_in()
        self.assertEqual([s.puppet for s in (self.first, self.second)],
                         [self.body, self.body],
                         "harness: both connections must be in the body")
        self.assertEqual(self.body.sessions.count(), 2)

    def test_neither_is_disconnected(self):
        self.dies(self.body)
        self.assertEqual(self.kicked(), [])
        self.assertEqual(len(self.player.sessions.all()), 2)

    def test_both_are_taken_out_of_the_body(self):
        self.dies(self.body)
        self.assertEqual(self.body.sessions.count(), 0)
        for session in (self.first, self.second):
            self.assertIsNone(session.puppet)

    def test_each_is_sent_the_notice_and_the_choice_once(self):
        self.dies(self.body)
        for session in (self.first, self.second):
            self.assertEqual(self.times_shown(session, DIED), 1,
                             self.texts_sent_to(session))
            self.assertEqual(self.times_shown(session, CHOICE), 1,
                             self.texts_sent_to(session))
            self.assertEqual(self.times_shown(session, ARCHIVED), 0)
        self.assertIsInstance(self.player.ndb._evmenu, charcreate.CharCreateEvMenu)
        self.assertEqual(self.player.ndb.charcreate_old_character, self.body)

    def test_a_line_typed_in_one_is_answered_in_both(self):
        self.dies(self.body)
        self.types(self.second, "1")
        for session in (self.first, self.second):
            self.assertEqual(self.times_shown(session, CONFIRM), 1,
                             self.texts_sent_to(session))
        self.types(self.first, "b")
        for session in (self.first, self.second):
            self.assertEqual(self.times_shown(session, CHOICE), 2,
                             self.texts_sent_to(session))

    def test_the_decant_wakes_both_in_the_new_sleeve(self):
        self.dies(self.body)
        self.types(self.second, "1", "y")
        self.assertIsNone(self.player.ndb._evmenu, "the menu did not close")
        new = self.player.active_sleeves[0]
        self.addCleanup(void_policy, new.sleeve_uid)
        self.assertNotEqual(new, self.body)
        for session in (self.first, self.second):
            self.assertEqual(session.puppet, new)
            self.assertEqual(self.times_shown(session, DECANTED), 1,
                             self.texts_sent_to(session))
        self.assertEqual(new.sessions.count(), 2)
        self.assertEqual(self.kicked(), [])

    def test_a_third_window_that_logs_in_at_the_menu_is_shown_the_step(self):
        self.dies(self.body)
        self.types(self.first, "1")
        third = self.log_in()
        self.assertEqual(self.times_shown(third, CONFIRM), 1, self.texts_sent_to(third))
        self.assertEqual(self.times_shown(third, ANOTHER_SESSION), 0)
        # The two already there have that screen: it is not sent again.
        for session in (self.first, self.second):
            self.assertEqual(self.times_shown(session, CONFIRM), 1)
        self.types(third, "y")
        new = self.player.active_sleeves[0]
        self.addCleanup(void_policy, new.sleeve_uid)
        for session in (self.first, self.second, third):
            self.assertEqual(session.puppet, new)


class OneWindow(_Windows):
    """The ordinary death, which reads the same before and after."""

    def test_control_it_is_taken_out_and_given_the_menu(self):
        body = self.a_living_sleeve()
        only = self.log_in()
        self.assertEqual(only.puppet, body)
        self.dies(body)
        self.assertEqual(self.kicked(), [])
        self.assertIsNone(only.puppet)
        self.assertEqual(self.times_shown(only, DIED), 1, self.texts_sent_to(only))
        self.assertEqual(self.times_shown(only, CHOICE), 1)

    def test_control_nobody_connected_no_menu_is_started(self):
        body = self.a_living_sleeve()
        body.location = self.room1              # it dies where it was left
        self.dies(body)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.kicked(), [])


class AWindowSittingAtAnOlderMenu(_Windows):
    """One connection opened the first-character menu and stayed at it.
    The sleeve was then made through the other door (the website), and a
    second connection logged in and played it (#3986 leaves the menu to
    the first line typed when another connection is there)."""

    def setUp(self):
        super().setUp()
        self.at_the_menu = self.log_in()
        self.menu = self.player.ndb._evmenu
        self.assertIsInstance(self.menu, charcreate.CharCreateEvMenu)
        self.types(self.at_the_menu, "")        # the menu notes who typed
        self.assertEqual(self.times_shown(self.at_the_menu, NAME_PROMPT), 1)
        self.body = self.a_living_sleeve()
        self.playing = self.log_in()
        self.assertEqual(self.playing.puppet, self.body,
                         "harness: the second connection must be in the sleeve")
        self.assertIs(self.player.ndb._evmenu, self.menu,
                      "harness: the menu must still be open")

    def test_nobody_is_disconnected(self):
        self.dies(self.body)
        self.assertEqual(self.kicked(), [])

    def test_the_open_menu_becomes_the_respawn_menu_for_the_body_that_died(self):
        self.dies(self.body)
        self.assertIs(self.player.ndb._evmenu, self.menu, "a new menu was started")
        self.assertTrue(self.player.ndb.charcreate_is_respawn)
        self.assertEqual(self.player.ndb.charcreate_old_character, self.body)

    def test_both_are_sent_the_notice_and_the_choice_once(self):
        self.dies(self.body)
        for session in (self.at_the_menu, self.playing):
            self.assertEqual(self.times_shown(session, DIED), 1,
                             self.texts_sent_to(session))
            self.assertEqual(self.times_shown(session, CHOICE), 1,
                             self.texts_sent_to(session))
            # The death notice has just said what changed.
            self.assertEqual(
                self.times_shown(session, "Your sleeve records changed"), 0)

    def test_the_menu_then_decants_for_both(self):
        self.dies(self.body)
        self.types(self.at_the_menu, "2", "y")
        new = self.player.active_sleeves[0]
        self.addCleanup(void_policy, new.sleeve_uid)
        for session in (self.at_the_menu, self.playing):
            self.assertEqual(session.puppet, new)
        self.assertEqual(self.kicked(), [])


class AConnectionInAnotherBody(_Windows):
    """Staff may hold two living sleeves and be in each from a different
    connection."""

    def setUp(self):
        super().setUp()
        self.player.permissions.add("Developer")
        self.dying = self.a_living_sleeve()
        self.other = self.a_living_sleeve("Other Living I")
        self.elsewhere = self.log_in()          # the account's first connection
        self.in_it = self.log_in()
        self.player.puppet_object(self.elsewhere, self.other)
        self.player.puppet_object(self.in_it, self.dying)
        self.assertEqual([self.elsewhere.puppet, self.in_it.puppet],
                         [self.other, self.dying], "harness: one connection in each")
        self.assertIs(self.player.sessions.all()[0], self.elsewhere,
                      "harness: the one in the other body must be the account's first")

    def test_it_is_left_in_the_body_it_is_in(self):
        self.dies(self.dying)
        self.assertEqual(self.elsewhere.puppet, self.other)
        self.assertIsNone(self.in_it.puppet)
        self.assertEqual(self.kicked(), [])
