"""Connections a restart left out of character, with no command to get
back in, are placed as a login would place them (#4012).

The character menu lives in memory: EvMenu keeps itself in the account's
`ndb` and its commands in a command set that is not persistent, and what
the player has answered so far is in `ndb` too. A restart of the Server
clears all of it, and the Portal keeps the connection. A player who was
at the menu was left connected, out of character, with nothing on the
screen but Evennia's restart notice.

Owner, 2026-12-31, asked whether to build a small menu that wakes a
player who is out of character: "I don't think a new menu makes sense.
The game design should be setup in such a fashion where ic/ooc isn't ever
required to be entered. Mind you, this would be subject to change." Then
shown four cases with a recommendation for each; the first was the game
reloading while a player is at the character menu, recommended to be put
back for them after the reload. His answer to the four: "Your
recommmendation is fine but situation 3 should never occur, no?"
(Situation 3 was an account with two living sleeves.)

`place_connections_after_a_restart` (commands/charcreate.py) does it, for
each connected account that has no menu, has a connection in no body and
has no `ooc` command it may use: with no living sleeve the character menu
is opened, and with one its connections are woken in it. An account that
may use `ooc` is left as it is. `at_server_start` schedules the placing
for the moment the connections are attached again.

Who has `ooc` is set by each test, and not left to whatever the account's
command set holds: stock Evennia gives it to everybody, and #4000 makes
it staff's. One class leaves it as the game has it, to tie the rule to
the command set a real account gets.

The stage is the one test_a_menu_ends_once_the_sleeve_exists uses: a real
account and real menus, with stand-ins for its connections and for
`puppet_object`. A restart is stood in for by taking away what a restart
takes away from the account; each connection keeps the body it was in,
which is what a reload or a reset leaves. How Evennia rebuilds a
connection, that the scheduled call runs after it has, and a start after
which the Portal's record is stale, are not shown here: they were read
from Evennia's source.
"""
import threading
from unittest import mock

import evennia
from evennia.commands.default.account import CmdOOC
from evennia.utils.evmenu import EvMenuCmdSet, EvMenuError

from commands import charcreate
from server.conf import at_server_startstop
from typeclasses.accounts import decant_lock
from world.tests.test_a_menu_ends_once_the_sleeve_exists import (
    CHOICE, FIRST_NAME, WELCOME, _Stage)

RECONNECT = "|yReconnect to wake in it.|n"


def held(lock) -> bool:
    """Whether *lock* is held, asked from a thread of its own."""
    answer = []

    def ask():
        got = lock.acquire(blocking=False)
        if got:
            lock.release()
        answer.append(not got)

    asker = threading.Thread(target=ask)
    asker.start()
    asker.join()
    return answer[0]


class StaffsOOC(CmdOOC):
    """`ooc` as #4000 leaves it: on every account, for staff to use."""
    locks = "cmd:perm(Builder)"


class _Restarted(_Stage):

    def setUp(self):
        super().setUp()
        # Who the game finds connected after the restart: the stand-in
        # connections of this stage, each on the player's account.
        patcher = mock.patch.object(evennia.SESSION_HANDLER, "get_sessions",
                                    side_effect=self._everybody)
        patcher.start(); self.addCleanup(patcher.stop)
        #: Connections on other accounts, found before the player's.
        self.others = []

    def _everybody(self, *args, **kwargs):
        return list(self.others) + list(self.connected)

    def connect(self, tab=False):
        session = super().connect(tab=tab)
        session.account = self.player
        return session

    def restart(self, ooc="staff's"):
        """What a restart leaves of a menu: nothing. The connections
        stay. Then who has `ooc` is set: "staff's" (#4000), "stock"
        (everybody), or None for no such command at all. It is set here
        because taking the menu's commands away rebuilds the account's
        command set."""
        self.assertIsNotNone(self.player.ndb._evmenu,
                             "harness: there was no menu to lose")
        self.player.cmdset.remove(EvMenuCmdSet)
        self.player.ndb._evmenu = None
        charcreate._cleanup_charcreate_ndb(self.player)
        self.assertFalse(self.player.cmdset.has(EvMenuCmdSet))
        self.ooc_is(ooc)

    def ooc_is(self, whose):
        if whose == "as the game has it":
            return
        commands = self.player.cmdset.current
        if whose is None:
            commands.remove("ooc")
        else:
            commands.add(StaffsOOC() if whose == "staff's" else CmdOOC())

    def place(self):
        return charcreate.place_connections_after_a_restart()

    def assert_at_the_menu(self):
        self.assertIsInstance(self.player.ndb._evmenu,
                              charcreate.CharCreateEvMenu)
        self.assertTrue(self.player.cmdset.has(EvMenuCmdSet),
                        "the menu's commands are not on the account")

    def sent(self, session):
        return len(self.texts_sent_to(session))


class WhoMayStepOutOfCharacter(_Restarted):
    """Asked of the account's own `ooc` command."""

    def may(self):
        return charcreate._may_step_out_of_character(self.player)

    def test_with_stock_ooc_everybody_may(self):
        self.ooc_is("stock")
        self.assertTrue(self.may())

    def test_with_ooc_locked_to_staff_a_player_may_not_and_staff_may(self):
        self.ooc_is("staff's")
        self.assertFalse(self.may())
        self.player.permissions.add("Builder")
        self.assertTrue(self.may())

    def test_an_account_with_no_such_command_may_not(self):
        self.ooc_is(None)
        self.assertFalse(self.may())


class WithTheCommandSetTheGameGivesAnAccount(_Restarted):
    """Nothing is set here: `ooc` is whatever the account's own command
    set holds, which since #4000 is the game's, for staff."""

    def test_a_player_may_not_step_out_and_staff_may(self):
        self.assertFalse(charcreate._may_step_out_of_character(self.player))
        for rank in ("Builder", "Admin", "Developer"):
            with self.subTest(rank=rank):
                self.player.permissions.add(rank)
                self.assertTrue(
                    charcreate._may_step_out_of_character(self.player))
                self.player.permissions.remove(rank)

    def test_a_helper_is_not_staff_for_this(self):
        self.player.permissions.add("Helper")
        self.assertFalse(charcreate._may_step_out_of_character(self.player))

    def test_staff_who_have_quelled_still_may(self):
        """Out of a body quelling is not read."""
        self.player.permissions.add("Builder")
        self.player.attributes.add("_quell", True)
        self.assertTrue(charcreate._may_step_out_of_character(self.player))

    def test_a_player_at_the_menu_gets_it_back(self):
        window = self.opens_the_first_character_menu()
        self.restart(ooc="as the game has it")
        self.assertEqual(self.place(), (1, 0))
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)

    def test_a_player_with_a_sleeve_is_woken(self):
        window = self.opens_the_first_character_menu()
        self.restart(ooc="as the game has it")
        body = self.made_on_the_website()
        self.assertEqual(self.place(), (0, 1))
        self.puppet.assert_called_once_with(window, body)

    def test_staff_are_left_as_they_are(self):
        window = self.opens_the_first_character_menu()
        self.restart(ooc="as the game has it")
        self.player.permissions.add("Builder")
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)


class APlayerWithNoLivingSleeveGetsTheMenuBack(_Restarted):

    def test_the_first_character_menu(self):
        window = self.opens_the_first_character_menu()
        self.restart()
        self.assertEqual(self.place(), (1, 0))
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)

    def test_the_respawn_choice(self):
        window = self.opens_the_respawn_menu()
        self.restart()
        self.assertEqual(self.place(), (1, 0))
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, CHOICE), 2)
        self.assertEqual(self.player.ndb.charcreate_old_character, self.dead)

    def test_it_starts_from_its_first_screen(self):
        """What was answered before the restart is gone: it was in
        memory too."""
        window = self.opens_the_first_character_menu()
        self.types(window, "")                  # on to the first name
        self.assertIn(FIRST_NAME, self.last_screen(window))
        self.restart()
        self.place()
        self.assertIn(WELCOME, self.last_screen(window))

    def test_a_line_typed_afterwards_is_answered_by_the_menu(self):
        window = self.opens_the_first_character_menu()
        self.restart()
        self.place()
        self.types(window, "")
        self.assertIn(FIRST_NAME, self.last_screen(window))

    def test_two_windows_get_one_menu_and_each_is_shown_it_once(self):
        first = self.opens_the_first_character_menu()
        second = self.log_in()
        self.assertEqual(self.times_shown(second, WELCOME), 1)
        self.restart()
        self.assertEqual(self.place(), (1, 0))
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(first, WELCOME), 2)
        self.assertEqual(self.times_shown(second, WELCOME), 2)

    def test_the_account_is_read_and_its_menu_opened_under_its_decant_lock(self):
        """As at a login: the website may be building its sleeve."""
        self.opens_the_first_character_menu()
        self.restart()
        seen = []
        kind = type(self.player)
        read, opened = kind._sleeves_split, kind.open_character_menu

        def reading(account):
            seen.append(("read", held(decant_lock(account))))
            return read(account)

        def opening(account, archived):
            seen.append(("opened", held(decant_lock(account))))
            return opened(account, archived)

        with mock.patch.object(kind, "_sleeves_split", reading), \
                mock.patch.object(kind, "open_character_menu", opening):
            self.place()
        self.assertEqual(seen, [("read", True), ("opened", True)])
        self.assertFalse(held(decant_lock(self.player)))

    def test_a_menu_whose_first_screen_failed_is_not_counted(self):
        """EvMenu swallows its own kind of error from a first step and
        stays attached with nothing to show."""
        self.opens_the_first_character_menu()
        self.restart()

        def fails(caller, raw_string, **kwargs):
            raise EvMenuError("boom")

        # A function, not a Mock: EvMenu takes only functions as steps.
        with mock.patch.object(charcreate, "first_char_welcome", fails):
            self.assertEqual(self.place(), (0, 0))
        menu = self.player.ndb._evmenu
        self.assertIsNotNone(menu, "harness: EvMenu did not stay attached")
        self.assertFalse(menu.nodetext)


class APlayerWithALivingSleeveIsWoken(_Restarted):
    """The player had the menu open and made their sleeve on the website
    (#3986); the restart took the menu that would have woken them at
    their next line."""

    def stranded(self, windows=1, ooc="staff's"):
        first = self.opens_the_first_character_menu()
        rest = [self.log_in() for _ in range(windows - 1)]
        self.restart(ooc=ooc)
        return self.made_on_the_website(), [first] + rest

    def told_to_reconnect(self):
        return [c.kwargs.get("session")
                for c in self.told.call_args_list
                if c.args and c.args[0] == RECONNECT]

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(self.player, "msg",
                                    wraps=self.player.msg)
        self.told = patcher.start(); self.addCleanup(patcher.stop)

    def test_in_the_sleeve(self):
        body, (window,) = self.stranded()
        self.assertEqual(self.place(), (0, 1))
        self.puppet.assert_called_once_with(window, body)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.told_to_reconnect(), [])

    def test_each_of_its_windows_that_is_in_no_body(self):
        body, (first, second) = self.stranded(windows=2)
        self.assertEqual(self.place(), (0, 2))
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(first, body), mock.call(second, body)])

    def test_a_window_already_in_the_sleeve_is_left_and_the_other_joins(self):
        body, (first, second) = self.stranded(windows=2)
        first.puppet = body
        self.assertEqual(self.place(), (0, 1))
        self.puppet.assert_called_once_with(second, body)

    def test_with_several_it_is_the_one_a_login_would_wake(self):
        body, (window,) = self.stranded()
        newer = self.made_on_the_website("Web Other I")
        self.player.db.sleeve_played_last = body
        self.assertEqual(self.place(), (0, 1))
        self.puppet.assert_called_once_with(window, body)
        self.assertNotEqual(body, newer)

    def test_a_waking_evennia_refuses_is_not_counted_and_is_not_answered(self):
        """Evennia refuses by message and returns: it has told every
        window of the account why. "Reconnect" would be false advice, a
        reconnect being refused the same way, and the account's other
        windows are not tried, as at the end of the menu (#4004)."""
        body, (first, second) = self.stranded(windows=2)
        self.puppet.side_effect = None          # it puts nobody anywhere
        self.assertEqual(self.place(), (0, 0))
        self.puppet.assert_called_once_with(first, body)
        self.assertEqual(self.told_to_reconnect(), [])

    def test_one_window_failing_to_wake_does_not_stop_the_other(self):
        """As at the end of the menu (#4004): the one left out is told
        to reconnect, and it is logged."""
        body, (first, second) = self.stranded(windows=2)

        def wake(session, sleeve):
            if session is first:
                raise RuntimeError("boom")
            session.puppet = sleeve

        self.puppet.side_effect = wake
        with mock.patch("evennia.utils.logger.log_trace") as logged:
            self.assertEqual(self.place(), (0, 1))
        self.assertEqual(second.puppet, body)
        self.assertIsNone(first.puppet)
        self.assertEqual(self.told_to_reconnect(), [first])
        self.assertEqual(logged.call_count, 1)

    def test_the_account_is_woken_under_its_decant_lock(self):
        body, (window,) = self.stranded()
        seen = []
        self.puppet.side_effect = lambda session, sleeve: seen.append(
            held(decant_lock(self.player)))
        self.place()
        self.assertEqual(seen, [True])

    def test_a_failure_in_the_telling_does_not_stop_the_other_window(self):
        body, (first, second) = self.stranded(windows=2)

        def wake(session, sleeve):
            if session is first:
                raise RuntimeError("boom")
            session.puppet = sleeve

        real = self.told.side_effect or self.told._mock_wraps

        def tell(*args, **kwargs):
            if args and args[0] == RECONNECT:
                raise RuntimeError("the line could not be sent")
            return real(*args, **kwargs)

        self.puppet.side_effect = wake
        self.told.side_effect = tell
        with mock.patch("evennia.utils.logger.log_trace") as logged:
            self.assertEqual(self.place(), (0, 1))
        self.assertEqual(second.puppet, body)
        self.assertEqual(logged.call_count, 2)

    def test_a_player_who_was_out_of_character_with_no_menu_at_all(self):
        """Not at a menu before the restart: they had typed `ooc` while
        players still had it. Once it is staff's they have no command to
        get back in, and the restart that makes it so finds them like
        this."""
        window = self.connect()
        body = self.made_on_the_website()
        self.assertIsNone(self.player.ndb._evmenu)
        self.ooc_is("staff's")
        self.assertEqual(self.place(), (0, 1))
        self.puppet.assert_called_once_with(window, body)


class AnAccountThatMayUseOocIsLeftAsItIs(_Restarted):
    """It may be out of character because it chose to be, and it has
    `ic`."""

    def test_while_ooc_is_open_to_everybody_nobody_with_a_sleeve_is_woken(self):
        window = self.opens_the_first_character_menu()
        self.restart(ooc="stock")
        self.made_on_the_website()
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.puppet.assert_not_called()
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)

    def test_while_ooc_is_open_to_everybody_nobody_gets_the_menu(self):
        window = self.opens_the_first_character_menu()
        self.restart(ooc="stock")
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)

    def test_staff_with_a_sleeve_are_left_out_of_character(self):
        self.opens_the_first_character_menu()
        self.restart()
        self.made_on_the_website()
        self.player.permissions.add("Builder")
        self.assertEqual(self.place(), (0, 0))
        self.puppet.assert_not_called()

    def test_staff_with_no_sleeve_are_not_put_at_the_menu(self):
        """A restart used to be how they left it."""
        window = self.opens_the_first_character_menu()
        self.restart()
        self.player.permissions.add("Builder")
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)


class WhoElseIsLeftAlone(_Restarted):

    def test_control_a_menu_that_is_still_open(self):
        """No restart: the menu is there, and is not started again."""
        window = self.opens_the_first_character_menu()
        self.ooc_is("staff's")
        menu = self.player.ndb._evmenu
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIs(self.player.ndb._evmenu, menu)
        self.assertEqual(self.sent(window), before)

    def test_an_account_with_no_sleeve_whose_only_connection_is_in_a_body(self):
        """It has no connection in no body, so there is nobody to place.
        (It has no sleeve to be in, so the body is one it should not be
        in. A living one is left, as Evennia left it: #4015.)"""
        window = self.opens_the_first_character_menu()
        self.restart()
        window.puppet = self.char1
        before = self.sent(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)

    def test_an_account_with_no_sleeve_one_window_in_a_body_and_one_out(self):
        """The rule for an account with no living sleeve: a menu is not
        opened while one of its connections is in a body. The menu sits
        on the account, and would take that connection's lines too. The
        window that is out is left as it is. (An archived body is another
        matter: the connection is taken out of it, #4015.)"""
        self.opens_the_first_character_menu()
        second = self.log_in()
        self.restart()
        second.puppet = self.char1
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)

    def test_nobody_connected(self):
        window = self.opens_the_first_character_menu()
        self.restart()
        self.drop(window)
        self.assertEqual(self.place(), (0, 0))
        self.assertIsNone(self.player.ndb._evmenu)

    def test_a_connection_that_has_not_logged_in(self):
        """`get_sessions` leaves those out; one with no account is
        passed over all the same."""
        self.others.append(mock.Mock(account=None))
        self.assertEqual(self.place(), (0, 0))

    def test_an_account_that_is_not_the_games_own_kind(self):
        """A guest. The stand-in is everything else the loop looks for
        (no menu, a connection in no body, no `ooc`, no living sleeve),
        so it is its class that it is passed over for."""
        guest = mock.Mock()
        guest.ndb._evmenu = None
        guest.sessions.all.return_value = [mock.Mock(puppet=None)]
        guest.cmdset.current.get.return_value = None
        guest._sleeves_split.return_value = ([], [])
        self.others.append(mock.Mock(account=guest, puppet=None))
        self.assertEqual(self.place(), (0, 0))
        guest.open_character_menu.assert_not_called()
        guest.sessions.all.assert_not_called()


class OneAccountFailingDoesNotStopTheRest(_Restarted):

    def test_the_next_account_still_gets_its_menu(self):
        window = self.opens_the_first_character_menu()
        self.restart()
        # Another account, asked first, whose connections cannot be read.
        # (`EvenniaTest` logs its own account in, and with no sleeve on
        # its list that login left it at a character menu: taken away
        # here as the restart takes the player's.)
        other = self.account
        other.cmdset.remove(EvMenuCmdSet)
        other.ndb._evmenu = None
        self.others.append(mock.Mock(account=other, puppet=None))
        with mock.patch.object(other.sessions, "all",
                               side_effect=RuntimeError("boom")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            self.assertEqual(self.place(), (1, 0))
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)
        self.assertEqual(logged.call_count, 1)
        self.assertIn(f"#{other.id}", logged.call_args.args[0])


class TheHook(_Restarted):
    """Evennia calls the start hooks before the connections are attached
    again, so the hook only schedules the placing."""

    def scheduled(self, hook):
        with mock.patch("twisted.internet.reactor.callLater") as later, \
                mock.patch.object(
                    charcreate, "place_connections_after_a_restart") as sweep:
            hook()
        sweep.assert_not_called()
        return [call for call in later.call_args_list
                if call == mock.call(0, at_server_startstop.place_connections)]

    def test_every_start_schedules_it_for_the_end_of_the_step(self):
        """`at_server_start` is run by every kind of start."""
        self.assertEqual(
            len(self.scheduled(at_server_startstop.at_server_start)), 1)

    def test_control_the_hooks_for_one_kind_of_start_schedule_nothing(self):
        for hook in (at_server_startstop.at_server_reload_start,
                     at_server_startstop.at_server_cold_start):
            with self.subTest(hook=hook.__name__):
                self.assertEqual(self.scheduled(hook), [])

    def test_what_it_schedules_places_the_connections(self):
        window = self.opens_the_first_character_menu()
        self.restart()
        with mock.patch("evennia.utils.logger.log_info") as logged:
            at_server_startstop.place_connections()
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)
        self.assertEqual(logged.call_count, 1)
        self.assertIn("1 character menu(s) opened", logged.call_args.args[0])
        self.assertIn("0 connection(s) woken", logged.call_args.args[0])

    def test_with_nobody_to_place_it_logs_nothing(self):
        with mock.patch("evennia.utils.logger.log_info") as logged:
            at_server_startstop.place_connections()
        self.assertEqual(logged.call_count, 0)

    def test_a_placing_that_fails_does_not_stop_the_start(self):
        with mock.patch.object(charcreate, "place_connections_after_a_restart",
                               side_effect=RuntimeError("boom")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            at_server_startstop.place_connections()      # does not raise
        self.assertEqual(logged.call_count, 1)
