"""What is open on a sleeve closes when its last connection leaves (#4020).

Evennia keeps a menu, a line editor and a pager on the object that opened
it (`ndb._evmenu`, `ndb._eveditor`, `ndb._more`), each with a command set
that takes the lines typed there, and closes none of them when the
connection that opened it goes. The game opens them on the character:
`describe`, `operate`, the mixing at a bar, `bug`, a long `help`. One left
open stayed on the body until the Server next restarted, and took the
first line of whoever woke in the body next.

Owner, 2027-01-01, shown three cases, each with what happened then and a
recommendation:

1. Staff step into a player's character, open `describe`, and close their
   window without leaving the menu. The player logs in later. The player
   woke as usual, and the first line they typed was taken by the menu
   staff left open. Recommended: the menu is closed when the connection
   leaves, so the player wakes with nothing open.
2. A player's own connection drops in the middle of `describe`. The menu
   was still open at their next login, though nothing on screen said so,
   and their first line was taken by it. Recommended: closed when they
   leave. They lose nothing they entered, because each part is saved as
   it is typed.
3. A player's connection drops while they are typing a `bug` report. The
   report was still open at their next login with what they typed.
   Recommended: closed when they leave, and the unfinished text is lost,
   as it is at a restart.

Told that the third is the one with a real cost, and asked "Shall I make
the game close whatever is open on a character when its last connection
leaves?": "Makes sense."

Connections are made the way the Portal makes them, the login is the
game's own, and a window closes the way the Portal reports it
(`portal_disconnect`, which is the session handler's `disconnect` without
the message back to the Portal). `EvenniaTest` stands a Mock in for that
`disconnect` and for the handler's `data_out`; the first is called here on
the class, the second is where what each connection is sent can be read.
A line is typed the way a client's line arrives (`data_in`).
"""
from unittest import mock

import evennia
from evennia import create_object
from evennia.utils import evmore
from evennia.utils.eveditor import EvEditor, EvEditorCmdSet
from evennia.utils.evmenu import EvMenu, EvMenuCmdSet
from evennia.utils.test_resources import EvenniaTest

from commands.CmdCharacter import _show_describe_menu
from typeclasses.accounts import close_what_is_open_on
from typeclasses.characters import Character
from world.insurance import void_policy

SLEEVE = "Ottilie Brandt I"
# The last row of the first screen of `describe`.
DESCRIBE_MENU = "|WExit|n"


class _Windows(EvenniaTest):
    """`self.player` is an ordinary player with one living sleeve and
    nobody connected. `self.staff` is a Developer."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player, self.staff = self.account2, self.account
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the player must start with nobody connected")
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.sleeve = create_object(Character, key=SLEEVE, location=None)
        self.sleeve.db.prelogout_location = self.room1
        self.sleeve.locks.add(
            f"puppet:id({self.sleeve.id}) or pid({self.player.id}) "
            "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(self.sleeve)
        self.addCleanup(void_policy, self.sleeve.sleeve_uid)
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
                if session is self.session:
                    continue
                if session.puppet is not None and session.puppet.pk:
                    account.unpuppet_object(session)
                del evennia.SESSION_HANDLER[session.sessid]

    def log_in(self, account=None, sessid=80):
        """A window of *account* (the player's, unless said) connects and
        logs in. Returns the connection."""
        account = account or self.player
        dummy = evennia.server.serversession.ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"),
                           evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        session = evennia.SESSION_HANDLER.session_from_sessid(sessid)
        evennia.SESSION_HANDLER.login(session, account, testmode=True)
        return session

    def player_in_the_sleeve(self, sessid=80):
        session = self.log_in(sessid=sessid)
        self.assertEqual(session.puppet, self.sleeve,
                         "harness: the login did not wake the player")
        return session

    def window_closes(self, session):
        """What the Portal's report of a closed window runs."""
        handler = evennia.SESSION_HANDLER
        type(handler).disconnect(handler, session, reason="",
                                 sync_portal=False)
        self.assertIsNone(handler.session_from_sessid(session.sessid),
                          "harness: the connection is still there")

    def types(self, session, line):
        """A line arrives from *session*'s client. Returns what the
        connection was sent in answer."""
        before = len(self.sent.call_args_list)
        evennia.SESSION_HANDLER.data_in(session, text=((line,), {}))
        return [str(call.kwargs.get("text")) for call
                in self.sent.call_args_list[before:]
                if call.args and call.args[0] is session
                and call.kwargs.get("text") is not None]

    def menu_is_open(self, body=None):
        body = body or self.sleeve
        return (body.ndb._evmenu is not None
                and body.cmdset.has(EvMenuCmdSet))

    def nothing_is_open(self, body=None):
        body = body or self.sleeve
        return (body.ndb._evmenu is None and body.ndb._eveditor is None
                and body.ndb._more is None
                and not body.cmdset.has(EvMenuCmdSet)
                and not body.cmdset.has(EvEditorCmdSet)
                and not body.cmdset.has(evmore.CmdSetMore))


class APlayersOwnDescribe(_Windows):
    """Case 2."""

    def test_control_while_they_are_connected_it_takes_their_lines(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        self.assertTrue(self.menu_is_open())
        answer = self.types(session, "inventory")
        self.assertTrue(any(DESCRIBE_MENU in text for text in answer), answer)

    def test_it_is_closed_when_their_window_closes(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        self.assertIsNotNone(self.sleeve.ndb._longdesc_slots)
        self.window_closes(session)
        self.assertTrue(self.nothing_is_open())
        # The menu's own way out ran: it tidies what it kept.
        self.assertIsNone(self.sleeve.ndb._longdesc_slots)

    def test_at_their_next_login_their_first_line_is_a_command(self):
        self.window_closes(self._with_describe_open())
        session = self.player_in_the_sleeve(sessid=81)
        self.assertTrue(self.nothing_is_open())
        answer = self.types(session, "inventory")
        self.assertTrue(answer, "harness: the line was answered by nothing")
        self.assertFalse(any(DESCRIBE_MENU in text for text in answer),
                         answer)

    def _with_describe_open(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        self.assertTrue(self.menu_is_open())
        return session

    def test_the_body_still_leaves_the_grid(self):
        session = self._with_describe_open()
        self.room_told.reset_mock()              # it was told of the waking
        self.window_closes(session)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)
        self.assertEqual(self.room_told.call_count, 1)
        self.assertIn("goes still", self.room_told.call_args.args[1])


class StaffInAPlayersSleeve(_Windows):
    """Case 1."""

    def staff_step_in_and_open_describe(self):
        window = self.log_in(self.staff, sessid=90)
        self.staff.puppet_object(window, self.sleeve)
        self.assertEqual(window.puppet, self.sleeve,
                         "harness: staff did not get into the body")
        _show_describe_menu(self.sleeve)
        self.assertTrue(self.menu_is_open())
        return window

    def test_the_menu_is_closed_when_staffs_window_closes(self):
        self.window_closes(self.staff_step_in_and_open_describe())
        self.assertTrue(self.nothing_is_open())
        self.assertIsNone(self.sleeve.account)

    def test_the_player_then_wakes_with_nothing_open(self):
        self.window_closes(self.staff_step_in_and_open_describe())
        session = self.player_in_the_sleeve()
        self.assertTrue(self.nothing_is_open())
        answer = self.types(session, "inventory")
        self.assertTrue(answer, "harness: the line was answered by nothing")
        self.assertFalse(any(DESCRIBE_MENU in text for text in answer),
                         answer)

    def test_stepping_out_with_a_command_closes_it_too(self):
        """`ooc` is one more way for the last connection to leave. A
        menu takes the line, so this is a pager: its commands give way
        to any other."""
        window = self.log_in(self.staff, sessid=90)
        self.staff.puppet_object(window, self.sleeve)
        evmore.msg(self.sleeve, "a line\n" * 200, session=window,
                   justify_kwargs=False)
        self.assertIsNotNone(self.sleeve.ndb._more)
        self.staff.unpuppet_object(window)
        self.assertTrue(self.nothing_is_open())


class AnotherWindowStillInTheBody(_Windows):

    def test_what_is_open_stays_until_the_last_one_leaves(self):
        first = self.player_in_the_sleeve(sessid=80)
        second = self.player_in_the_sleeve(sessid=81)
        _show_describe_menu(self.sleeve)
        self.window_closes(first)
        self.assertTrue(self.menu_is_open())
        self.assertEqual(self.sleeve.location, self.room1)
        self.window_closes(second)
        self.assertTrue(self.nothing_is_open())


class AReportHalfTyped(_Windows):
    """Case 3. `bug` ends its menu and opens an editor that is not
    persistent; this opens one the same way."""

    def setUp(self):
        super().setUp()
        self.saved, self.quit = [], []

    def an_editor_with_text_in_it(self):
        session = self.player_in_the_sleeve()
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: self.saved.append(buffer),
                 quitfunc=lambda caller: self.quit.append(caller),
                 key="bug_report_editor", persistent=False)
        self.types(session, "The door to the pump room will not open")
        editor = self.sleeve.ndb._eveditor
        self.assertIn("pump room", editor.get_buffer(),
                      "harness: the line did not go into the editor")
        self.assertTrue(self.sleeve.cmdset.has(EvEditorCmdSet))
        return session

    def test_the_editor_is_closed_when_their_window_closes(self):
        self.window_closes(self.an_editor_with_text_in_it())
        self.assertTrue(self.nothing_is_open())
        self.assertEqual(self.quit, [self.sleeve])

    def test_what_was_typed_is_not_saved(self):
        """Saving is what files a `bug` report."""
        self.window_closes(self.an_editor_with_text_in_it())
        self.assertEqual(self.saved, [])

    def test_at_their_next_login_their_first_line_is_not_added_to_it(self):
        self.window_closes(self.an_editor_with_text_in_it())
        session = self.player_in_the_sleeve(sessid=81)
        self.types(session, "inventory")
        self.assertTrue(self.nothing_is_open())
        self.assertEqual(self.saved, [])


class APager(_Windows):

    def test_a_long_page_is_closed_when_their_window_closes(self):
        session = self.player_in_the_sleeve()
        evmore.msg(self.sleeve, "a line\n" * 200, session=session,
                   justify_kwargs=False)
        self.assertIsNotNone(self.sleeve.ndb._more)
        self.assertTrue(self.sleeve.cmdset.has(evmore.CmdSetMore))
        self.window_closes(session)
        self.assertTrue(self.nothing_is_open())


class HowEachIsClosed(_Windows):

    @staticmethod
    def not_closed(logged):
        """What the log says could not be closed, by the name Evennia
        keeps it under. (A clean test database has no MudInfo channel,
        and Evennia logs a trace of its own about that at every
        disconnect: the count of all traces says nothing here.)"""
        return [call.args[0].split()[0] for call in logged.call_args_list
                if call.args and "could not be closed" in call.args[0]]

    def a_menu(self, session, on_exit=None):
        def step(caller, raw_string, **kwargs):
            return "A prompt.", [{"key": "_default", "goto": "step"}]

        EvMenu(self.sleeve, {"step": step}, startnode="step",
               session=session, cmd_on_exit=on_exit)
        self.assertTrue(self.menu_is_open())

    def test_a_menu_runs_what_it_runs_on_its_way_out(self):
        """`operate` and the mixing at a bar tidy up there as `describe`
        does."""
        ran = []
        session = self.player_in_the_sleeve()
        self.a_menu(session, on_exit=lambda caller, menu: ran.append(caller))
        self.window_closes(session)
        self.assertEqual(ran, [self.sleeve])

    def test_one_that_fails_to_close_is_logged_and_the_rest_still_close(self):
        session = self.player_in_the_sleeve()
        self.a_menu(session)
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: True,
                 quitfunc=lambda caller: None, persistent=False)
        with mock.patch.object(EvMenu, "close_menu",
                               side_effect=RuntimeError("it failed")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            self.window_closes(session)
        self.assertEqual(self.not_closed(logged), ["_evmenu"])
        self.assertIsNone(self.sleeve.ndb._eveditor)
        self.assertFalse(self.sleeve.cmdset.has(EvEditorCmdSet))
        # The leaving went on: the body is off the grid.
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)

    def test_a_body_that_stands_nowhere_has_it_closed_too(self):
        session = self.player_in_the_sleeve()
        self.a_menu(session)
        self.sleeve.location = None
        self.window_closes(session)
        self.assertTrue(self.nothing_is_open())

    def test_with_nothing_open_nothing_is_done(self):
        session = self.player_in_the_sleeve()
        with mock.patch("evennia.utils.logger.log_trace") as logged:
            self.window_closes(session)
        self.assertEqual(self.not_closed(logged), [])
        self.assertTrue(self.nothing_is_open())
        self.assertIsNone(self.sleeve.location)


class TheFunctionItself(_Windows):
    """`close_what_is_open_on`, which a sleeve's own account taking it
    back calls too (#4011)."""

    def test_it_closes_all_three(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: True,
                 quitfunc=lambda caller: None, persistent=False)
        evmore.msg(self.sleeve, "a line\n" * 200, session=session,
                   justify_kwargs=False)
        self.assertFalse(self.nothing_is_open())
        close_what_is_open_on(self.sleeve)
        self.assertTrue(self.nothing_is_open())
        # The connection is untouched: closing is not leaving.
        self.assertEqual(session.puppet, self.sleeve)
        self.assertEqual(self.sleeve.location, self.room1)

    def test_control_a_body_with_a_menu_open_is_not_one_with_nothing_open(self):
        self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        self.assertFalse(self.nothing_is_open())
