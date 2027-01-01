"""What is open on a sleeve closes when its last connection leaves (#4020).

Evennia keeps a menu, a line editor, a pager and a question that waits for
one line on the object that opened it, each with a command set that takes
the lines typed there, and closes none of them when the connection that
opened it goes. The game opens them on the character: `describe`,
`operate`, the mixing at a bar, `bug`, a long `help`. One left open stayed
on the body until the Server next restarted, and took the first line of
whoever woke in the body next.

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

Nothing here touches the network: what files a `bug` report is a Mock in
every test that opens one, because the real one files issues on this
repository.
"""
from unittest import mock

import evennia
from django.test import override_settings
from evennia import create_object
from evennia.utils import evmore
from evennia.utils.eveditor import (
    EvEditor, EvEditorCmdSet, SaveYesNoCmdSet)
from evennia.utils.evmenu import (
    EvMenu, EvMenuCmdSet, InputCmdSet, YesNoQuestionCmdSet, ask_yes_no,
    get_input)
from evennia.utils.test_resources import EvenniaTest

from commands.CmdCharacter import _show_describe_menu
from typeclasses.accounts import close_what_is_open_on
from typeclasses.characters import Character
from world.insurance import void_policy

SLEEVE = "Ottilie Brandt I"
# The last row of the first screen of `describe`.
DESCRIBE_MENU = "|WExit|n"
# What `inventory` answers a sleeve that has nothing (CmdInventory).
NOTHING_CARRIED = "You aren't carrying, holding, or wearing anything."
# Every command set of Evennia's that takes the lines typed on an object,
# and every value it keeps such a thing under.
TAKING_LINES = (EvMenuCmdSet, EvEditorCmdSet, SaveYesNoCmdSet,
                evmore.CmdSetMore, InputCmdSet, YesNoQuestionCmdSet)
KEPT_UNDER = ("_evmenu", "_eveditor", "_more", "_getinput",
              "_yes_no_question")
EDITOR_STORED = ("_eveditor_buffer_temp", "_eveditor_saved",
                 "_eveditor_unsaved", "_eveditor_indent")


def _stored_editor_load(caller):
    return ""


def _stored_editor_save(caller, buffer):
    caller.db.saved_by_the_test_editor = buffer
    return True


def _stored_editor_quit(caller):
    return None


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

    def what_is_open(self, body=None):
        """The names of what is open on *body*: the values Evennia keeps
        such things under, and its command sets that take lines."""
        body = body or self.sleeve
        return ([name for name in KEPT_UNDER
                 if body.nattributes.get(name) is not None]
                + [kind.__name__ for kind in TAKING_LINES
                   if body.cmdset.has(kind)])

    def assertNothingOpen(self, body=None):
        self.assertEqual(self.what_is_open(body), [])

    def a_first_line_answered_as_a_command(self, session):
        """The player's first line after a login is `inventory`, and the
        answer is that command's own. Returns it."""
        answer = self.types(session, "inventory")
        self.assertEqual(answer, [NOTHING_CARRIED])
        return answer


class APlayersOwnDescribe(_Windows):
    """Case 2."""

    def with_describe_open(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        self.assertEqual(self.what_is_open(), ["_evmenu", "EvMenuCmdSet"])
        return session

    def test_control_while_they_are_connected_it_takes_their_lines(self):
        session = self.with_describe_open()
        answer = self.types(session, "inventory")
        self.assertTrue(any(DESCRIBE_MENU in text for text in answer), answer)
        self.assertNotIn(NOTHING_CARRIED, answer)

    def test_control_with_nothing_open_a_line_is_a_command(self):
        self.a_first_line_answered_as_a_command(self.player_in_the_sleeve())

    def test_it_is_closed_when_their_window_closes(self):
        session = self.with_describe_open()
        self.assertIsNotNone(self.sleeve.ndb._longdesc_slots)
        self.window_closes(session)
        self.assertNothingOpen()
        # The menu's own way out ran: it tidies what it kept.
        self.assertIsNone(self.sleeve.ndb._longdesc_slots)

    def test_at_their_next_login_their_first_line_is_a_command(self):
        self.window_closes(self.with_describe_open())
        session = self.player_in_the_sleeve(sessid=81)
        self.assertNothingOpen()
        answer = self.a_first_line_answered_as_a_command(session)
        self.assertFalse(any(DESCRIBE_MENU in text for text in answer))

    def test_the_body_still_leaves_the_grid(self):
        session = self.with_describe_open()
        self.room_told.reset_mock()              # it was told of the waking
        self.window_closes(session)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)
        self.assertEqual(self.room_told.call_count, 1)
        self.assertIn("goes still", self.room_told.call_args.args[1])


class StaffInAPlayersSleeve(_Windows):
    """Case 1."""

    def staff_step_in(self):
        window = self.log_in(self.staff, sessid=90)
        self.staff.puppet_object(window, self.sleeve)
        self.assertEqual(window.puppet, self.sleeve,
                         "harness: staff did not get into the body")
        return window

    def staff_step_in_and_open_describe(self):
        window = self.staff_step_in()
        _show_describe_menu(self.sleeve)
        self.assertEqual(self.what_is_open(), ["_evmenu", "EvMenuCmdSet"])
        return window

    def test_the_menu_is_closed_when_staffs_window_closes(self):
        self.window_closes(self.staff_step_in_and_open_describe())
        self.assertNothingOpen()
        self.assertIsNone(self.sleeve.account)

    def test_the_player_then_wakes_with_nothing_open(self):
        self.window_closes(self.staff_step_in_and_open_describe())
        session = self.player_in_the_sleeve()
        self.assertNothingOpen()
        self.a_first_line_answered_as_a_command(session)

    def test_stepping_out_with_a_command_closes_it_too(self):
        """`ooc` is one more way for the last connection to leave. A
        menu takes the line, so this is a pager: its commands give way
        to any other."""
        window = self.staff_step_in()
        evmore.msg(self.sleeve, "a line\n" * 200, session=window,
                   justify_kwargs=False)
        self.assertEqual(self.what_is_open(), ["_more", "CmdSetMore"])
        self.staff.unpuppet_object(window)
        self.assertNothingOpen()

    def test_stepping_into_another_body_closes_it_too(self):
        window = self.staff_step_in()
        evmore.msg(self.sleeve, "a line\n" * 200, session=window,
                   justify_kwargs=False)
        other = create_object(Character, key="Wilhelmina Brandt I",
                              location=self.room1)
        self.staff.puppet_object(window, other)
        self.assertEqual(window.puppet, other)
        self.assertNothingOpen()


class AnotherWindowStillInTheBody(_Windows):

    def test_what_is_open_stays_until_the_last_one_leaves(self):
        first = self.player_in_the_sleeve(sessid=80)
        second = self.player_in_the_sleeve(sessid=81)
        _show_describe_menu(self.sleeve)
        self.window_closes(first)
        self.assertEqual(self.what_is_open(), ["_evmenu", "EvMenuCmdSet"])
        self.assertEqual(self.sleeve.location, self.room1)
        self.window_closes(second)
        self.assertNothingOpen()


@override_settings(GITHUB_TOKEN="not-a-token", GITHUB_REPO="nobody/nothing")
class ABugReportHalfTyped(_Windows):
    """Case 3, through the game's own `bug`: its title, its category,
    then its editor."""

    TEXT = "The door to the pump room will not open from the east side."

    def setUp(self):
        super().setUp()
        filing = mock.patch("commands.CmdBug.CmdBug.create_github_issue")
        calling = mock.patch("commands.CmdBug._run_github_call")
        filing.start()
        self.called = calling.start()
        self.addCleanup(filing.stop)
        self.addCleanup(calling.stop)

    def typing_a_report(self):
        session = self.player_in_the_sleeve()
        self.types(session, "bug")
        self.assertEqual(self.what_is_open(), ["_evmenu", "EvMenuCmdSet"],
                         "harness: `bug` did not open its menu")
        self.types(session, "The pump room door is stuck")
        self.types(session, "7")
        self.assertEqual(self.what_is_open(),
                         ["_eveditor", "EvEditorCmdSet"],
                         "harness: `bug` did not reach its editor")
        self.types(session, self.TEXT)
        self.assertIn("pump room", self.sleeve.ndb._eveditor.get_buffer())
        return session

    def assertNotFiled(self):
        """The call that files a report was not started. (What it would
        run is a Mock too, only so that nothing here can reach the
        network.)"""
        self.assertEqual(self.called.call_count, 0)

    def test_control_saving_is_what_files_it(self):
        session = self.typing_a_report()
        self.types(session, ":w")
        self.assertEqual(self.called.call_count, 1)

    def test_the_editor_is_closed_when_their_window_closes(self):
        self.window_closes(self.typing_a_report())
        self.assertNothingOpen()
        self.assertNotFiled()

    def test_at_their_next_login_their_first_line_is_a_command(self):
        self.window_closes(self.typing_a_report())
        session = self.player_in_the_sleeve(sessid=81)
        self.a_first_line_answered_as_a_command(session)
        self.assertNotFiled()

    def left_at_the_question_whether_to_save(self):
        session = self.typing_a_report()
        self.types(session, ":q")
        self.assertEqual(
            self.what_is_open(),
            ["_eveditor", "EvEditorCmdSet", "SaveYesNoCmdSet"],
            "harness: the editor did not ask whether to save")
        return session

    def test_control_at_that_question_any_line_but_no_files_it(self):
        session = self.left_at_the_question_whether_to_save()
        self.types(session, "inventory")
        self.assertEqual(self.called.call_count, 1)

    def test_left_at_that_question_it_is_closed_and_not_filed(self):
        self.window_closes(self.left_at_the_question_whether_to_save())
        self.assertNothingOpen()
        self.assertNotFiled()

    def test_left_at_that_question_the_next_first_line_files_nothing(self):
        self.window_closes(self.left_at_the_question_whether_to_save())
        session = self.player_in_the_sleeve(sessid=81)
        self.a_first_line_answered_as_a_command(session)
        self.assertNotFiled()

    def test_left_at_the_title_it_is_closed_too(self):
        session = self.player_in_the_sleeve()
        self.types(session, "bug")
        self.window_closes(session)
        self.assertNothingOpen()
        self.assertNotFiled()


class APager(_Windows):

    def test_a_long_page_is_closed_when_their_window_closes(self):
        session = self.player_in_the_sleeve()
        evmore.msg(self.sleeve, "a line\n" * 200, session=session,
                   justify_kwargs=False)
        self.assertEqual(self.what_is_open(), ["_more", "CmdSetMore"])
        self.window_closes(session)
        self.assertNothingOpen()


class AQuestionThatWaitsForOneLine(_Windows):
    """Not among the owner's cases: on a body only stock commands that
    staff have ask one. It is open on the body all the same."""

    def setUp(self):
        super().setUp()
        self.answers = []

    def test_what_a_command_asks_is_dropped_unanswered(self):
        session = self.player_in_the_sleeve()
        get_input(self.sleeve, "Are you sure?",
                  lambda caller, prompt, answer: self.answers.append(answer),
                  session=session)
        self.assertEqual(self.what_is_open(), ["_getinput", "InputCmdSet"])
        self.window_closes(session)
        self.assertNothingOpen()
        self.a_first_line_answered_as_a_command(
            self.player_in_the_sleeve(sessid=81))
        self.assertEqual(self.answers, [])

    def test_control_while_they_are_connected_it_takes_their_line(self):
        session = self.player_in_the_sleeve()
        get_input(self.sleeve, "Are you sure?",
                  lambda caller, prompt, answer: self.answers.append(answer),
                  session=session)
        self.types(session, "inventory")
        self.assertEqual(self.answers, ["inventory"])

    def test_a_question_asked_inside_another_goes_with_it(self):
        """Evennia puts a command set on the body for each, and takes
        every one of a kind off in one removal."""
        session = self.player_in_the_sleeve()
        for prompt in ("Are you sure?", "Quite sure?"):
            get_input(self.sleeve, prompt,
                      lambda caller, prompt, answer: self.answers.append(answer),
                      session=session)
        self.assertEqual(
            len([kind for kind in self.sleeve.cmdset.cmdset_stack
                 if isinstance(kind, InputCmdSet)]), 2,
            "harness: one command set for the two questions")
        self.window_closes(session)
        self.assertNothingOpen()

    def test_a_yes_or_no_is_dropped_unanswered(self):
        session = self.player_in_the_sleeve()
        ask_yes_no(self.sleeve, "Destroy it?",
                   yes_action=lambda caller, *a, **k: self.answers.append("yes"),
                   no_action=lambda caller, *a, **k: self.answers.append("no"),
                   default="Y", session=session)
        self.assertEqual(self.what_is_open(),
                         ["_yes_no_question", "YesNoQuestionCmdSet"])
        self.window_closes(session)
        self.assertNothingOpen()
        self.a_first_line_answered_as_a_command(
            self.player_in_the_sleeve(sessid=81))
        self.assertEqual(self.answers, [])


class AnEditorKeptAcrossARestart(_Windows):
    """Stock `desc/edit`, `py/edit` and `sethelp/edit`, which staff have,
    open their editor as persistent: Evennia stores it on the object and
    rebuilds it at the next line typed after a reload."""

    def a_stored_editor(self, session):
        EvEditor(self.sleeve, loadfunc=_stored_editor_load,
                 savefunc=_stored_editor_save, quitfunc=_stored_editor_quit,
                 key="a stored editor", persistent=True)
        self.types(session, "Half a description")
        self.assertTrue(self.sleeve.attributes.has("_eveditor_saved"),
                        "harness: the editor was not stored")

    def as_after_a_reload(self):
        """A reload clears what is kept in memory and keeps what is
        stored: the values, and the command set, which the body's
        command sets are then built from again."""
        self.sleeve.nattributes.remove("_eveditor")
        self.sleeve.cmdset.update(init_mode=True)
        self.assertEqual(self.what_is_open(), ["EvEditorCmdSet"])

    def assertNothingStored(self):
        """Nothing of the editor would come back at the next reload."""
        self.assertEqual(self.stored(), [])
        self.sleeve.cmdset.update(init_mode=True)
        self.assertNothingOpen()

    def stored(self):
        return [name for name in EDITOR_STORED
                if self.sleeve.attributes.has(name)]

    def test_control_after_a_reload_the_next_line_goes_into_it(self):
        session = self.player_in_the_sleeve()
        self.a_stored_editor(session)
        self.as_after_a_reload()
        self.types(session, "and the other half")
        self.assertIn("and the other half",
                      self.sleeve.ndb._eveditor.get_buffer())

    def test_one_that_is_open_is_closed_with_what_was_stored(self):
        session = self.player_in_the_sleeve()
        self.a_stored_editor(session)
        self.window_closes(session)
        self.assertNothingOpen()
        self.assertNothingStored()

    def test_after_a_reload_it_is_closed_with_what_was_stored(self):
        session = self.player_in_the_sleeve()
        self.a_stored_editor(session)
        self.as_after_a_reload()
        self.window_closes(session)
        self.assertNothingOpen()
        self.assertNothingStored()
        self.a_first_line_answered_as_a_command(
            self.player_in_the_sleeve(sessid=81))
        self.assertIsNone(self.sleeve.db.saved_by_the_test_editor)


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
        self.assertEqual(self.what_is_open(), ["_evmenu", "EvMenuCmdSet"])

    def test_a_menu_runs_what_it_runs_on_its_way_out(self):
        """`operate` and the mixing at a bar tidy up there as `describe`
        does."""
        ran = []
        session = self.player_in_the_sleeve()
        self.a_menu(session, on_exit=lambda caller, menu: ran.append(caller))
        self.window_closes(session)
        self.assertEqual(ran, [self.sleeve])

    def test_an_editor_runs_its_way_out_and_does_not_save(self):
        saved, left = [], []
        session = self.player_in_the_sleeve()
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: saved.append(buffer),
                 quitfunc=lambda caller: left.append(caller),
                 persistent=False)
        self.types(session, "Half a line")
        self.window_closes(session)
        self.assertEqual((saved, left), ([], [self.sleeve]))

    def test_one_that_fails_to_close_is_logged_and_still_taken_off(self):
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
        # The menu that would not close takes no more lines, and the
        # editor was closed.
        self.assertNothingOpen()
        # The leaving went on: the body is off the grid.
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)

    def test_a_failure_in_taking_them_off_does_not_stop_the_leaving(self):
        session = self.player_in_the_sleeve()
        self.a_menu(session)
        with mock.patch.object(type(self.sleeve.cmdset), "has",
                               side_effect=RuntimeError("it failed")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            self.window_closes(session)
        self.assertTrue(any(
            call.args and "could not all be taken off" in call.args[0]
            for call in logged.call_args_list), logged.call_args_list)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.prelogout_location, self.room1)

    def test_a_body_that_stands_nowhere_has_it_closed_too(self):
        session = self.player_in_the_sleeve()
        self.a_menu(session)
        self.sleeve.location = None
        self.window_closes(session)
        self.assertNothingOpen()

    def test_with_nothing_open_nothing_is_done(self):
        session = self.player_in_the_sleeve()
        before = list(self.sleeve.cmdset.cmdset_stack)
        with mock.patch("evennia.utils.logger.log_trace") as logged:
            self.window_closes(session)
        self.assertEqual(self.not_closed(logged), [])
        self.assertEqual(list(self.sleeve.cmdset.cmdset_stack), before)
        self.assertIsNone(self.sleeve.location)


class TheFunctionItself(_Windows):
    """`close_what_is_open_on`, which a sleeve's own account taking it
    back calls too (#4011)."""

    def test_it_closes_every_kind_at_once(self):
        session = self.player_in_the_sleeve()
        _show_describe_menu(self.sleeve)
        EvEditor(self.sleeve, loadfunc=lambda caller: "",
                 savefunc=lambda caller, buffer: True,
                 quitfunc=lambda caller: None, persistent=False)
        evmore.msg(self.sleeve, "a line\n" * 200, session=session,
                   justify_kwargs=False)
        get_input(self.sleeve, "Are you sure?",
                  lambda caller, prompt, answer: None, session=session)
        ask_yes_no(self.sleeve, "Destroy it?", yes_action="look",
                   no_action="look", session=session)
        self.sleeve.cmdset.add(SaveYesNoCmdSet)
        self.assertEqual(
            self.what_is_open(),
            list(KEPT_UNDER) + [kind.__name__ for kind in TAKING_LINES])
        close_what_is_open_on(self.sleeve)
        self.assertNothingOpen()
        # The connection is untouched: closing is not leaving.
        self.assertEqual(session.puppet, self.sleeve)
        self.assertEqual(self.sleeve.location, self.room1)

    def test_the_commands_a_body_has_of_its_own_are_left(self):
        session = self.player_in_the_sleeve()
        before = list(self.sleeve.cmdset.cmdset_stack)
        self.assertTrue(before, "harness: the body has no command set")
        _show_describe_menu(self.sleeve)
        close_what_is_open_on(self.sleeve)
        self.assertEqual(list(self.sleeve.cmdset.cmdset_stack), before)
        self.a_first_line_answered_as_a_command(session)
