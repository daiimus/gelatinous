"""A sleeve goes back to its own account (#4011).

Staff of Developer rank can step into any body, a player's sleeve
included. Stock Evennia then refuses that sleeve to its own account
("NAME is already puppeted by another Account."), so a player who logged
in while staff were in their sleeve was left connected and out of
character, with no menu.

Owner, 2026-12-31, asked whether to build a small menu that wakes a
player who is out of character: "I don't think a new menu makes sense.
The game design should be setup in such a fashion where ic/ooc isn't ever
required to be entered. Mind you, this would be subject to change." Then
shown four cases with a recommendation for each; the second was a player
who logs in while staff are in their sleeve, recommended to get their
body, with the staff member put out of it and told why. His answer to the
four: "Your recommmendation is fine but situation 3 should never occur,
no?"

`Account.puppet_object` now puts every connection of another account out
of a sleeve that is the waking account's own, tells each why, and wakes
its own account in it. The hooks of a body that stands in a room read a
mark the hand-over sets, so that to the room nothing happens: the body
stays on the grid where it stands, keeps its posture, and the room is
told neither that it went vacant nor that it stirs.

Connections are made the way the Portal makes them, the login is the
game's own, and `puppet_object` is the real one, except in the tests
that need a step to fail or a waking to be refused after the other
account has been put out: those stand in for the step that fails.
`EvenniaTest` stands a Mock in for the session handler's `data_out`,
which is where what each connection is sent can be read.

A connection that a Server which died has put back in a body is staged
as `ServerSession.at_sync` does it: onto the body's list and into the
body, with no hook and no check (`put_back_in`).
"""
from unittest import mock

import evennia
from evennia import create_object
from evennia.accounts.accounts import DefaultAccount
from evennia.server.serversession import ServerSession
from evennia.utils import create, evmore
from evennia.utils.eveditor import EvEditor, EvEditorCmdSet
from evennia.utils.evmenu import EvMenu, EvMenuCmdSet
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from typeclasses.characters import Character
from world.insurance import void_policy

SLEEVE = "Ottilie Brandt I"
TAKEN_BACK = ("Ottilie Brandt I has been taken back by the account it "
              "belongs to. You are out of character.")
STOCK_REFUSAL = "is already puppeted by another Account."


class _Staged(EvenniaTest):
    """`self.player` is an ordinary player with one living sleeve and
    nobody connected. `self.staff` is a Developer, connected on
    `self.session`."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player, self.staff = self.account2, self.account
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the player must start with nobody connected")
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.sleeve = self.a_sleeve(SLEEVE)
        self.sent = evennia.SESSION_HANDLER.data_out
        patcher = mock.patch("world.identity_utils.msg_room_identity")
        self.room_told = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._leave)

    def tearDown(self):
        # Before `EvenniaTest` deletes the accounts.
        self._leave()
        super().tearDown()

    def _leave(self):
        for account in (self.player, self.staff):
            for session in list(account.sessions.all()):
                if session.puppet is not None and session.puppet.pk:
                    account.unpuppet_object(session)
                if account is self.player or session is not self.session:
                    del evennia.SESSION_HANDLER[session.sessid]

    def a_sleeve(self, key, owner=None):
        """A living sleeve, off the grid as one nobody is in, with the
        lock `create_character` gives it."""
        owner = owner or self.player
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        body.locks.add(f"puppet:id({body.id}) or pid({owner.id}) "
                       "or perm(Developer) or pperm(Developer)")
        owner.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def connect(self, account, sessid):
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"),
                           evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        return evennia.SESSION_HANDLER.session_from_sessid(sessid)

    def log_in(self, sessid=80):
        """The player logs in. Returns their connection."""
        session = self.connect(self.player, sessid)
        evennia.SESSION_HANDLER.login(session, self.player, testmode=True)
        return session

    def staff_step_in(self, body=None, session=None):
        body = body or self.sleeve
        session = session or self.session
        self.staff.puppet_object(session, body)
        self.assertEqual(session.puppet, body,
                         "harness: staff did not get into the body")
        self.room_told.reset_mock()
        return body

    def put_back_in(self, session, body=None, named=None):
        """What `ServerSession.at_sync` does for a connection the Portal
        last knew in *body*: no hook, no check. The body's name becomes
        that connection's account, unless *named* says a later one
        overwrote it."""
        body = body or self.sleeve
        body.sessions.add(session)
        body.account = named or session.account
        session.puid = body.id
        session.puppet = body

    def a_menu_on(self, body, session):
        def step(caller, raw_string, **kwargs):
            return "A prompt.", [{"key": "_default", "goto": "step"}]

        EvMenu(body, {"step": step}, startnode="step", session=session,
               cmd_on_exit=None)
        self.assertTrue(body.cmdset.has(EvMenuCmdSet),
                        "harness: the menu is not on the body")

    def shown_the_room(self, session):
        return [text for text in self.texts_sent(session)
                if self.room1.key in text]

    def texts_sent(self, session):
        return [str(call.kwargs.get("text")) for call
                in self.sent.call_args_list
                if call.args and call.args[0] is session
                and call.kwargs.get("text") is not None]

    def read(self, session, fragment):
        return any(fragment in text for text in self.texts_sent(session))

    def room_lines(self):
        return [call.args[1] for call in self.room_told.call_args_list]


class ThePlayerLogsInWhileStaffAreInTheirSleeve(_Staged):

    def test_the_player_wakes_in_it(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(self.sleeve.account, self.player)
        self.assertEqual(list(self.sleeve.sessions.all()), [window])

    def test_staff_are_put_out_and_told_why(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertIsNone(self.session.puppet)
        self.assertTrue(self.read(self.session, TAKEN_BACK),
                        self.texts_sent(self.session))
        self.assertFalse(self.read(window, TAKEN_BACK))

    def test_the_player_does_not_read_evennias_refusal(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertFalse(self.read(window, STOCK_REFUSAL),
                         self.texts_sent(window))

    def test_the_player_is_shown_the_room_once(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertEqual(len(self.shown_the_room(window)), 1,
                         self.texts_sent(window))

    def test_the_player_is_not_told_the_sleeve_is_shared(self):
        """Evennia says that of a body its own account is already in."""
        self.staff_step_in()
        window = self.log_in()
        self.assertFalse(self.read(window, "Sharing"), self.texts_sent(window))
        self.assertFalse(self.read(self.session, "is now shared"))

    def test_staff_are_shown_the_out_of_character_screen(self):
        self.staff_step_in()
        self.log_in()
        texts = self.texts_sent(self.session)
        line = next(i for i, text in enumerate(texts) if TAKEN_BACK in text)
        self.assertTrue(any("more commands" in text for text in texts[line:]),
                        texts[line:])

    def test_the_room_is_told_nothing(self):
        self.staff_step_in()
        self.log_in()
        self.assertEqual(self.room_lines(), [])

    def test_the_body_is_not_taken_off_the_grid(self):
        """It is where the other account left it at every moment: when
        the waking begins (an ordinary leaving would have stowed it by
        then, and the waking would put it back) and afterwards."""
        self.staff_step_in()
        self.sleeve.move_to(self.room2, quiet=True)
        where = []
        real = Character.at_pre_puppet

        def waking_begins(body, account, session=None, **kwargs):
            where.append(body.location)
            return real(body, account, session=session, **kwargs)

        with mock.patch.object(Character, "at_pre_puppet", waking_begins):
            self.log_in()
        self.assertEqual(where, [self.room2])
        self.assertEqual(self.sleeve.location, self.room2)

    def test_it_keeps_its_posture(self):
        self.staff_step_in()
        self.sleeve.db.posture = "sitting"
        self.log_in()
        self.assertEqual(self.sleeve.db.posture, "sitting")

    def test_the_mark_is_gone_afterwards(self):
        self.staff_step_in()
        self.log_in()
        self.assertIsNone(self.sleeve.ndb.changing_hands)

    def test_when_the_waking_then_fails_the_body_leaves_as_an_empty_one_does(self):
        """Staff are out and the player did not get in: nobody is in the
        body. It is not left standing in the room."""
        self.staff_step_in()
        self.sleeve.db.posture = "sitting"
        with mock.patch.object(Character, "at_pre_puppet",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.log_in()
        self.assertIsNone(self.sleeve.ndb.changing_hands)
        self.assertIsNone(self.session.puppet)
        self.assertEqual(list(self.sleeve.sessions.all()), [])
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)
        self.assertEqual(self.sleeve.db.posture, "standing")
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("goes still", self.room_lines()[0])

    def test_when_the_waking_is_then_refused_the_body_leaves_the_same_way(self):
        """Evennia refuses some wakings by message, after the point
        where the other account has been put out (its limit of one body
        at a time, for an account below Developer)."""
        self.staff_step_in()
        with mock.patch.object(DefaultAccount, "puppet_object",
                               return_value=None):
            window = self.log_in()
        self.assertIsNone(window.puppet)
        self.assertIsNone(self.session.puppet)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("goes still", self.room_lines()[0])

    def test_a_first_waking_that_is_still_owed_is_given_whole(self):
        """The other account's first waking failed part-way, so the
        decant has not been played: the sleeve's own account gets it."""
        self.staff_step_in()
        self.sleeve.db.decant_announce_pending = True
        window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("decanting pod", self.room_lines()[0])
        self.assertIsNone(self.sleeve.db.decant_announce_pending)

    def test_a_menu_the_other_account_had_open_on_the_body_is_closed(self):
        """Evennia keeps a menu on the body it was opened on, with a
        command set that takes every line typed there."""
        self.staff_step_in()
        self.a_menu_on(self.sleeve, self.session)
        self.log_in()
        self.assertIsNone(self.sleeve.ndb._evmenu)
        self.assertFalse(self.sleeve.cmdset.has(EvMenuCmdSet))

    def test_an_editor_the_other_account_had_open_on_the_body_is_closed(self):
        self.staff_step_in()
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: True,
                 quitfunc=lambda caller: None, key="a note",
                 persistent=False)
        self.assertIsNotNone(self.sleeve.ndb._eveditor)
        self.assertTrue(self.sleeve.cmdset.has(EvEditorCmdSet))
        self.log_in()
        self.assertIsNone(self.sleeve.ndb._eveditor)
        self.assertFalse(self.sleeve.cmdset.has(EvEditorCmdSet))

    def test_a_pager_the_other_account_had_open_on_the_body_is_closed(self):
        """Its own commands include `n` and `e`."""
        self.staff_step_in()
        evmore.msg(self.sleeve, "a line\n" * 200, session=self.session,
                   always_page=True)
        self.assertIsNotNone(self.sleeve.ndb._more)
        self.assertTrue(self.sleeve.cmdset.has(evmore.CmdSetMore))
        self.log_in()
        self.assertIsNone(self.sleeve.ndb._more)
        self.assertFalse(self.sleeve.cmdset.has(evmore.CmdSetMore))

    def test_a_failure_in_showing_the_other_account_its_screen_undoes_nothing(self):
        self.staff_step_in()
        with mock.patch.object(self.staff, "at_look",
                               side_effect=RuntimeError("boom")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertIsNone(self.session.puppet)
        said = [call.args[0] for call in logged.call_args_list if call.args]
        self.assertEqual(len(said), 1, logged.call_args_list)
        self.assertIn("out-of-character screen", said[0])

    def test_a_failure_in_the_leaving_does_not_hide_what_failed_the_waking(self):
        """The waking fails, nobody is in the body, and the leaving that
        the mark held back fails too. What is raised is the waking's own
        failure, and the other account is still shown its screen."""
        self.staff_step_in()
        real = Character.at_post_unpuppet

        def leaving(body, account=None, session=None, **kwargs):
            if body.ndb.changing_hands:
                return real(body, account, session=session, **kwargs)
            raise ValueError("the leaving")

        with mock.patch.object(Character, "at_pre_puppet",
                               side_effect=RuntimeError("the waking")), \
                mock.patch.object(Character, "at_post_unpuppet", leaving), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            with self.assertRaises(RuntimeError):
                self.log_in()
        said = [call.args[0] for call in logged.call_args_list if call.args]
        self.assertEqual(len([line for line in said
                              if "taken off the grid" in line]), 1, said)
        self.assertTrue(self.read(self.session, "more commands"),
                        self.texts_sent(self.session))

    def test_a_connection_that_could_not_be_put_out_is_not_shown_the_screen(self):
        """It is still in the body, and the screen says it is out of
        character."""
        self.staff_step_in()
        with mock.patch.object(self.staff, "unpuppet_object",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.log_in()
        self.assertEqual(self.session.puppet, self.sleeve)
        self.assertIsNone(self.sleeve.ndb.changing_hands)
        self.assertFalse(self.read(self.session, "more commands"),
                         self.texts_sent(self.session))
        self.assertEqual(self.room_lines(), [])

    def test_the_players_next_logout_stows_the_body_as_usual(self):
        self.staff_step_in()
        window = self.log_in()
        self.room_told.reset_mock()
        self.player.unpuppet_object(window)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("goes still", self.room_lines()[0])

    def test_at_the_end_of_the_character_menu_too(self):
        """`_wake_in`, with the player's window at a menu."""
        self.staff_step_in()
        with mock.patch.object(self.player, "at_post_login"):
            window = self.log_in()
        self.assertIsNone(window.puppet)
        self.player.ndb._evmenu = mock.Mock(_session=window)
        self.addCleanup(setattr, self.player.ndb, "_evmenu", None)
        charcreate._wake_in(self.player, self.sleeve)
        self.assertEqual(window.puppet, self.sleeve)
        self.assertIsNone(self.session.puppet)
        self.assertTrue(self.read(self.session, TAKEN_BACK))
        self.assertEqual(self.room_lines(), [])

    def test_the_sleeve_is_noted_as_the_one_played_last(self):
        self.staff_step_in()
        self.log_in()
        self.assertEqual(self.player.db.sleeve_played_last, self.sleeve)

    def test_every_window_the_other_account_has_in_it_is_put_out(self):
        self.staff_step_in()
        second = self.connect(self.staff, 81)
        with mock.patch.object(self.staff, "at_post_login"):
            evennia.SESSION_HANDLER.login(second, self.staff, testmode=True)
        self.staff_step_in(session=second)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)

        window = self.log_in()

        self.assertEqual([self.session.puppet, second.puppet], [None, None])
        self.assertTrue(self.read(self.session, TAKEN_BACK))
        self.assertTrue(self.read(second, TAKEN_BACK))
        self.assertEqual(list(self.sleeve.sessions.all()), [window])

    def test_a_second_window_of_the_players_then_joins_as_usual(self):
        self.staff_step_in()
        self.log_in()
        second = self.log_in(sessid=82)
        self.assertEqual(second.puppet, self.sleeve)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)
        self.assertEqual(self.room_lines(), [])


class Controls(_Staged):
    """What an ordinary waking and an ordinary leaving do, so that the
    tests above are seen to differ from them."""

    def test_a_login_with_nobody_in_the_sleeve_tells_the_room_it_stirs(self):
        window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("stirs", self.room_lines()[0])
        self.assertFalse(self.read(self.session, TAKEN_BACK))

    def test_stepping_out_takes_the_body_off_the_grid_and_stands_it_up(self):
        self.staff_step_in()
        self.sleeve.db.posture = "sitting"
        self.staff.unpuppet_object(self.session)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.posture, "standing")
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("goes still", self.room_lines()[0])


class WhatIsRefusedAsBefore(_Staged):

    def test_a_body_that_is_not_the_accounts_own(self):
        """The player is given staff rank here so that access is not
        what refuses them: another account is in the body, and it is
        not theirs to take."""
        self.player.permissions.add("Developer")
        somebody = create_object(Character, key="A Bartender",
                                 location=self.room1)
        self.staff_step_in(somebody)
        window = self.log_in()
        self.player.puppet_object(window, somebody)
        self.assertEqual(self.session.puppet, somebody)
        self.assertNotEqual(window.puppet, somebody)
        self.assertTrue(self.read(window, STOCK_REFUSAL),
                        self.texts_sent(window))
        self.assertFalse(self.read(self.session, "taken back"))

    def test_a_sleeve_the_account_has_no_access_to(self):
        """Nobody is put out for a waking that would be refused."""
        self.staff_step_in()
        self.sleeve.locks.add("puppet:perm(Developer)")
        window = self.log_in()
        self.assertEqual(self.session.puppet, self.sleeve)
        self.assertIsNone(window.puppet)
        self.assertFalse(self.read(self.session, "taken back"))
        self.assertTrue(self.read(window, "You don't have permission"),
                        self.texts_sent(window))


    def test_staff_cannot_take_a_players_sleeve_while_the_player_is_in_it(self):
        window = self.log_in()
        self.staff.puppet_object(self.session, self.sleeve)
        self.assertEqual(window.puppet, self.sleeve)
        self.assertNotEqual(self.session.puppet, self.sleeve)
        self.assertTrue(self.read(self.session, STOCK_REFUSAL),
                        self.texts_sent(self.session))
        self.assertFalse(self.read(window, "taken back"))


class AnotherAccountsNameLeftOnTheSleeve(_Staged):
    """The body still carries the other account's name, and none of
    that account's connections is in it. Two ways there:

    - the other account's connection has gone (it dropped while the
      Server was down): Evennia takes a connection that no longer
      exists off the body's list, and leaves the name;
    - the Server died with the other account in the body, under a
      Portal that stayed up: the connection comes back, in no body, and
      the body's list still names it.

    Evennia's own note of whether that account is connected says nothing
    of this body: it is true in both, as it is for staff who have
    reconnected."""

    def their_connection_has_gone(self):
        self.staff_step_in()
        self.sleeve.sessions.clear()
        self.session.puppet = None
        self.session.puid = None
        self.assertEqual(list(self.sleeve.sessions.all()), [])
        self._as_left()

    def the_server_died_with_them_in_it(self):
        self.staff_step_in()
        self.session.puppet = None
        self.session.puid = None
        self.assertEqual(list(self.sleeve.sessions.all()), [self.session],
                         "harness: the body's list should still name it")
        self._as_left()

    def _as_left(self):
        self.assertEqual(self.sleeve.account, self.staff)
        self.assertTrue(self.staff.is_connected)
        self.sent.reset_mock()
        self.room_told.reset_mock()

    STATES = ("their_connection_has_gone", "the_server_died_with_them_in_it")

    def stage(self, number, state):
        """Stage *state*; after the first, on a fresh sleeve. Returns
        the id the player's connection is to have."""
        if number:
            for session in list(self.player.sessions.all()):
                self.player.unpuppet_object(session)
                del evennia.SESSION_HANDLER[session.sessid]
            self.player.characters.remove(self.sleeve)
            self.sleeve = self.a_sleeve("Ilse Varga I")
        getattr(self, state)()
        return 80 + number

    def test_the_player_wakes_in_it(self):
        for number, state in enumerate(self.STATES):
            with self.subTest(state=state):
                window = self.log_in(sessid=self.stage(number, state))
                self.assertEqual(window.puppet, self.sleeve)
                self.assertEqual(self.sleeve.account, self.player)
                self.assertEqual(list(self.sleeve.sessions.all()), [window])
                self.assertFalse(self.read(window, STOCK_REFUSAL),
                                 self.texts_sent(window))

    def test_nobody_is_told_they_were_put_out(self):
        """An empty list of connections means "every connection" to
        Evennia's `msg`, and a connection that is only named on the
        body's list is not in it: staff would read it either way."""
        for number, state in enumerate(self.STATES):
            with self.subTest(state=state):
                self.log_in(sessid=self.stage(number, state))
                self.assertEqual(self.texts_sent(self.session), [])

    def test_it_is_an_ordinary_waking(self):
        for number, state in enumerate(self.STATES):
            with self.subTest(state=state):
                self.log_in(sessid=self.stage(number, state))
                self.assertEqual(len(self.room_lines()), 1)
                self.assertIn("stirs", self.room_lines()[0])
                self.assertIsNone(self.sleeve.ndb.changing_hands)

    def test_a_menu_left_open_on_the_body_is_closed(self):
        """Staff opened it, and their connection is no longer in the
        body: the player's first line would go to it."""
        self.staff_step_in()
        self.a_menu_on(self.sleeve, self.session)
        self.session.puppet = None
        self.session.puid = None
        self._as_left()
        self.log_in()
        self.assertIsNone(self.sleeve.ndb._evmenu)
        self.assertFalse(self.sleeve.cmdset.has(EvMenuCmdSet))

    def test_staff_who_have_gone_on_into_another_body_are_left_in_it(self):
        """After the Server died, staff step into a body of their own.
        The player's sleeve still names their connection. Taking the
        sleeve back must not take them out of where they are now."""
        theirs = self.a_sleeve("Jorge Jackson I", owner=self.staff)
        self.the_server_died_with_them_in_it()
        self.staff.puppet_object(self.session, theirs)
        self.assertEqual(self.session.puppet, theirs)
        where = theirs.location
        self.sent.reset_mock()
        self.room_told.reset_mock()

        window = self.log_in()

        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(self.session.puppet, theirs)
        self.assertEqual(theirs.location, where)
        self.assertEqual(list(theirs.sessions.all()), [self.session])
        self.assertFalse(self.read(self.session, "taken back"))
        self.assertEqual([line for line in self.room_lines()
                          if "goes still" in line], [])

    def test_the_players_own_window_in_it_is_not_put_out(self):
        """The name on the body is another account's while a window of
        the sleeve's own account is in it (Evennia puts connections back
        in bodies after a restart with no check). A second window joins
        it."""
        first = self.log_in()
        self.assertEqual(first.puppet, self.sleeve)
        self.a_menu_on(self.sleeve, first)
        self.sleeve.account = self.staff
        self.sent.reset_mock()
        second = self.log_in(sessid=83)
        # What the player's own window has open is the player's.
        self.assertIsNotNone(self.sleeve.ndb._evmenu)
        self.sleeve.ndb._evmenu.close_menu()
        self.assertEqual([first.puppet, second.puppet],
                         [self.sleeve, self.sleeve])
        # Both are on the body's own list: it is what the body sends to.
        listed = list(self.sleeve.sessions.all())
        self.assertEqual(len(listed), 2)
        self.assertTrue(any(s is first for s in listed))
        self.assertTrue(any(s is second for s in listed))
        self.assertEqual(self.sleeve.account, self.player)
        self.assertFalse(self.read(first, "taken back"))
        self.assertEqual(self.texts_sent(self.session), [])

    def test_control_a_body_that_is_not_its_own_keeps_the_name(self):
        self.player.permissions.add("Developer")
        somebody = create_object(Character, key="A Bartender",
                                 location=self.room1)
        self.staff_step_in(somebody)
        somebody.sessions.clear()
        self.session.puppet = None
        self.session.puid = None
        window = self.log_in()
        self.player.puppet_object(window, somebody)
        self.assertEqual(somebody.account, self.staff)
        self.assertNotEqual(window.puppet, somebody)
        self.assertTrue(self.read(window, STOCK_REFUSAL),
                        self.texts_sent(window))


class SeveralAccountsPutBackInOneBody(_Staged):
    """After a Server that died, Evennia puts every connection back in
    the body the Portal last knew it in, and writes the name of each on
    the body in turn: several accounts can be in one body, under the
    name of whichever came back last."""

    def a_third_account(self):
        third = create.create_account(
            "ThirdStaff", email="third@example.test", password="x8!kPq2#vLm",
            typeclass=type(self.staff))
        third.permissions.add("Developer")
        self.addCleanup(third.delete)
        window = self.connect(third, 90)
        with mock.patch.object(third, "at_post_login"):
            evennia.SESSION_HANDLER.login(window, third, testmode=True)
        self.addCleanup(self._gone, window)
        return third, window

    def _gone(self, window):
        if window.puppet is not None and window.puppet.pk:
            window.account.unpuppet_object(window)
        if window.sessid in evennia.SESSION_HANDLER:
            del evennia.SESSION_HANDLER[window.sessid]

    def test_a_connection_of_an_account_whose_name_is_not_on_it_is_put_out_too(self):
        """Two staff accounts in the player's sleeve, under the name of
        one of them."""
        third, thirds_window = self.a_third_account()
        self.staff_step_in()
        self.put_back_in(thirds_window, named=self.staff)
        self.assertEqual(self.sleeve.account, self.staff)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)
        self.sent.reset_mock()
        self.room_told.reset_mock()

        window = self.log_in()

        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual([self.session.puppet, thirds_window.puppet],
                         [None, None])
        self.assertTrue(self.read(self.session, TAKEN_BACK))
        self.assertTrue(self.read(thirds_window, TAKEN_BACK),
                        self.texts_sent(thirds_window))
        self.assertEqual(list(self.sleeve.sessions.all()), [window])
        self.assertEqual(self.sleeve.account, self.player)
        self.assertEqual(self.room_lines(), [])
        # Each is shown its own account's screen: the screen names the
        # account it belongs to.
        self.assertNotEqual(third.key, self.staff.key)
        # (Not keyed by connection: Evennia's connections compare equal
        # when they come from one address, as these two do.)
        staffs, thirds = ([text for text in self.texts_sent(window)
                           if "more commands" in text]
                          for window in (self.session, thirds_window))
        self.assertEqual([len(staffs), len(thirds)], [1, 1],
                         [staffs, thirds])
        self.assertIn(third.key, thirds[0])
        self.assertNotIn(self.staff.key, thirds[0])
        self.assertIn(self.staff.key, staffs[0])
        self.assertNotIn(third.key, staffs[0])

    def test_staff_in_it_under_the_players_own_name_are_put_out(self):
        """The player's window came back last, so the name on the body
        is the player's own; staff are in it all the same."""
        first = self.log_in()
        self.put_back_in(self.session, named=self.player)
        self.assertEqual(self.sleeve.account, self.player)
        self.sent.reset_mock()
        self.room_told.reset_mock()

        second = self.log_in(sessid=84)

        self.assertIsNone(self.session.puppet)
        self.assertTrue(self.read(self.session, TAKEN_BACK),
                        self.texts_sent(self.session))
        self.assertEqual([first.puppet, second.puppet],
                         [self.sleeve, self.sleeve])
        listed = list(self.sleeve.sessions.all())
        self.assertEqual(len(listed), 2)
        self.assertTrue(any(s is first for s in listed))
        self.assertTrue(any(s is second for s in listed))
        self.assertEqual(self.room_lines(), [])

    def test_staff_in_it_with_the_player_under_staffs_name(self):
        """Staff came back last. The name has to become the player's
        again, or Evennia refuses the player's second window; and the
        window the player already has in the body is not shown the room
        again."""
        first = self.log_in()
        self.put_back_in(self.session)
        self.assertEqual(self.sleeve.account, self.staff)
        self.sent.reset_mock()
        self.room_told.reset_mock()

        second = self.log_in(sessid=85)

        self.assertEqual(second.puppet, self.sleeve, self.texts_sent(second))
        self.assertEqual(first.puppet, self.sleeve)
        self.assertIsNone(self.session.puppet)
        self.assertEqual(self.sleeve.account, self.player)
        self.assertFalse(self.read(second, STOCK_REFUSAL))
        self.assertEqual(len(self.shown_the_room(second)), 1,
                         self.texts_sent(second))
        self.assertEqual(self.shown_the_room(first), [],
                         self.texts_sent(first))
        self.assertFalse(self.read(first, "taken back"))
        self.assertEqual(self.room_lines(), [])

    def test_a_body_that_is_off_the_grid_arrives_as_any_sleeve_does(self):
        """A Server that stopped alone took the body off the grid; the
        Portal kept staff's connection and it is put back in the body,
        which is in no room. The hand-over is not a quiet one: the body
        arrives, and the room is told."""
        self.assertIsNone(self.sleeve.location)
        self.put_back_in(self.session)
        self.sent.reset_mock()
        self.room_told.reset_mock()

        window = self.log_in()

        self.assertEqual(window.puppet, self.sleeve)
        self.assertIsNone(self.session.puppet)
        self.assertTrue(self.read(self.session, TAKEN_BACK))
        self.assertEqual(self.sleeve.location, self.room1)
        self.assertEqual(len(self.room_lines()), 1, self.room_lines())
        self.assertIn("stirs", self.room_lines()[0])
        self.assertIsNone(self.sleeve.ndb.changing_hands)

    def test_a_connection_with_no_account_in_the_body_is_left_as_it_is(self):
        """No way for one to exist is known. If one did, there is no
        account to put it out through, and a login must not fail on
        it."""
        self.staff_step_in()
        self.sleeve.sessions.clear()
        self.session.puppet = None
        self.session.puid = None
        nobody = self.connect(None, 95)
        self.assertIsNone(nobody.account)
        self.sleeve.sessions.add(nobody)
        nobody.puid = self.sleeve.id
        nobody.puppet = self.sleeve

        def gone():
            nobody.puppet = None
            nobody.puid = None
            if nobody.sessid in evennia.SESSION_HANDLER:
                del evennia.SESSION_HANDLER[nobody.sessid]

        self.addCleanup(gone)
        self.assertEqual(self.sleeve.account, self.staff)

        window = self.log_in()

        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(nobody.puppet, self.sleeve)
        self.assertEqual(self.sleeve.account, self.player)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)

    def test_control_staff_put_back_in_it_alone_is_what_evennia_refuses(self):
        """With staff put back in the sleeve under their own name, and
        nobody else in it, stock Evennia's own waking refuses the
        player. (Several accounts in it are refused or not by whose
        name came last.)"""
        self.put_back_in(self.session)
        with mock.patch.object(self.player, "at_post_login"):
            window = self.log_in()
        DefaultAccount.puppet_object(self.player, window, self.sleeve)
        self.assertIsNone(window.puppet)
        self.assertTrue(self.read(window, STOCK_REFUSAL),
                        self.texts_sent(window))


class StaffTakeTheirOwnSleeveBackToo(_Staged):
    """Under `puppet_object`, so under every door: here as staff's `ic`
    calls it, for a sleeve of their own that another staff account is
    in."""

    def test_the_other_staff_account_is_put_out(self):
        self.player.permissions.add("Developer")
        theirs = self.a_sleeve("Jorge Jackson I", owner=self.staff)
        window = self.log_in()                       # in their own sleeve
        self.player.puppet_object(window, theirs)    # then into staff's
        self.assertEqual(window.puppet, theirs)
        self.room_told.reset_mock()

        self.staff.puppet_object(self.session, theirs)

        self.assertEqual(self.session.puppet, theirs)
        self.assertIsNone(window.puppet)
        self.assertTrue(self.read(
            window, "Jorge Jackson I has been taken back by the account it "
                    "belongs to. You are out of character."),
            self.texts_sent(window))
        self.assertEqual(self.room_lines(), [])
