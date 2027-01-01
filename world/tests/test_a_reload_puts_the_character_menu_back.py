"""A reload puts the character menu back (#4012).

The character menu lives in memory: EvMenu keeps itself in the account's
`ndb` and its commands in a command set that is not persistent, and what
the player has answered so far is in `ndb` too. A reload clears all of it
and keeps the connection, so a player who was at the menu was left
connected, out of character, with nothing on the screen but Evennia's
restart notice.

Owner, 2026-12-31, asked whether to build a small menu that wakes a
player who is out of character: "I don't think a new menu makes sense.
The game design should be setup in such a fashion where ic/ooc isn't ever
required to be entered. Mind you, this would be subject to change." Then
shown four cases with a recommendation for each; the first was the game
reloading while a player is at the character menu, recommended to be put
back for them after the reload. His answer to the four: "Your
recommmendation is fine but situation 3 should never occur, no?"

`reopen_menus_after_a_reload` (commands/charcreate.py) opens the menu
again for every account that is connected, in no body, with no menu and
no living sleeve. `at_server_reload_start` schedules it for the moment
the connections are attached again.

The stage is the one test_a_menu_ends_once_the_sleeve_exists uses: a real
account and real menus, with stand-ins for its connections. A reload is
stood in for by taking away what a reload takes away.
"""
import threading
from unittest import mock

import evennia
from evennia.utils.evmenu import EvMenuCmdSet

from commands import charcreate
from server.conf import at_server_startstop
from typeclasses.accounts import decant_lock
from world.tests.test_a_menu_ends_once_the_sleeve_exists import (
    CHOICE, FIRST_NAME, WELCOME, _Stage)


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


class _Reloaded(_Stage):

    def setUp(self):
        super().setUp()
        # Who the game finds connected after the reload: the stand-in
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

    def reload(self):
        """What a reload leaves of a menu: nothing. The connections
        stay."""
        self.assertIsNotNone(self.player.ndb._evmenu,
                             "harness: there was no menu to lose")
        self.player.cmdset.remove(EvMenuCmdSet)
        self.player.ndb._evmenu = None
        charcreate._cleanup_charcreate_ndb(self.player)
        self.assertFalse(self.player.cmdset.has(EvMenuCmdSet))

    def assert_at_the_menu(self):
        self.assertIsInstance(self.player.ndb._evmenu,
                              charcreate.CharCreateEvMenu)
        self.assertTrue(self.player.cmdset.has(EvMenuCmdSet),
                        "the menu's commands are not on the account")


class TheMenuComesBack(_Reloaded):

    def test_the_first_character_menu(self):
        window = self.opens_the_first_character_menu()
        self.reload()
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 1)
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)

    def test_the_respawn_choice(self):
        window = self.opens_the_respawn_menu()
        self.reload()
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 1)
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, CHOICE), 2)
        self.assertEqual(self.player.ndb.charcreate_old_character, self.dead)

    def test_it_starts_from_its_first_screen(self):
        """What was answered before the reload is gone, as it is when a
        player reconnects."""
        window = self.opens_the_first_character_menu()
        self.types(window, "")                  # on to the first name
        self.assertIn(FIRST_NAME, self.last_screen(window))
        self.reload()
        charcreate.reopen_menus_after_a_reload()
        self.assertIn(WELCOME, self.last_screen(window))

    def test_a_line_typed_afterwards_is_answered_by_the_menu(self):
        window = self.opens_the_first_character_menu()
        self.reload()
        charcreate.reopen_menus_after_a_reload()
        self.types(window, "")
        self.assertIn(FIRST_NAME, self.last_screen(window))

    def test_two_windows_get_one_menu_and_each_is_shown_it_once(self):
        first = self.opens_the_first_character_menu()
        second = self.log_in()
        self.assertEqual(self.times_shown(second, WELCOME), 1)
        self.reload()
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 1)
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(first, WELCOME), 2)
        self.assertEqual(self.times_shown(second, WELCOME), 2)

    def test_the_account_is_asked_under_its_decant_lock(self):
        """As a login is: the website may be building its sleeve."""
        self.opens_the_first_character_menu()
        self.reload()
        seen = []
        real = type(self.player)._sleeves_split

        def read(account):
            seen.append(held(decant_lock(account)))
            return real(account)

        with mock.patch.object(type(self.player), "_sleeves_split", read):
            charcreate.reopen_menus_after_a_reload()
        self.assertEqual(seen, [True])
        self.assertFalse(held(decant_lock(self.player)))


class WhoIsLeftAlone(_Reloaded):

    def sent(self, session):
        return len(self.texts_sent_to(session))

    def test_control_a_menu_that_is_still_open(self):
        """No reload: the menu is there, and is not started again."""
        window = self.opens_the_first_character_menu()
        menu = self.player.ndb._evmenu
        before = self.sent(window)
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        self.assertIs(self.player.ndb._evmenu, menu)
        self.assertEqual(self.sent(window), before)

    def test_an_account_with_a_living_sleeve_that_is_out_of_character(self):
        """Staff, out of character on purpose. They are not put at a
        menu, and not put back in their sleeve."""
        window = self.opens_the_first_character_menu()
        self.reload()
        self.made_on_the_website()
        before = self.sent(window)
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)
        self.puppet.assert_not_called()

    def test_an_account_with_a_connection_in_a_body(self):
        """Staff with no sleeve of their own, in an NPC's body."""
        window = self.opens_the_first_character_menu()
        self.reload()
        window.puppet = self.char1
        before = self.sent(window)
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.sent(window), before)

    def test_an_account_with_one_window_in_a_body_and_one_out(self):
        first = self.opens_the_first_character_menu()
        second = self.log_in()
        self.reload()
        second.puppet = self.char1
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        self.assertIsNone(self.player.ndb._evmenu)

    def test_nobody_connected(self):
        window = self.opens_the_first_character_menu()
        self.reload()
        self.drop(window)
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        self.assertIsNone(self.player.ndb._evmenu)

    def test_a_connection_that_has_not_logged_in(self):
        """`get_sessions` leaves those out; one with no account is
        passed over all the same."""
        nobody = mock.Mock(account=None)
        self.others.append(nobody)
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)

    def test_an_account_that_is_not_the_games_own_kind(self):
        guest = mock.Mock()                 # not an `Account`
        self.others.append(mock.Mock(account=guest))
        self.assertEqual(charcreate.reopen_menus_after_a_reload(), 0)
        guest.open_character_menu.assert_not_called()


class OneAccountFailingDoesNotStopTheRest(_Reloaded):

    def test_the_next_account_still_gets_its_menu(self):
        window = self.opens_the_first_character_menu()
        self.reload()
        # Another account, asked first, whose connections cannot be read.
        # (`EvenniaTest` logs its own account in, and with no sleeve on
        # its list that login left it at a character menu: taken away
        # here as the reload takes the player's.)
        other = self.account
        other.cmdset.remove(EvMenuCmdSet)
        other.ndb._evmenu = None
        self.others.append(mock.Mock(account=other, puppet=None))
        with mock.patch.object(other.sessions, "all",
                               side_effect=RuntimeError("boom")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            self.assertEqual(charcreate.reopen_menus_after_a_reload(), 1)
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)
        self.assertEqual(logged.call_count, 1)
        self.assertIn(f"#{other.id}", logged.call_args.args[0])


class TheHook(_Reloaded):
    """`at_server_reload_start` runs before the connections are attached
    again, so it only schedules the reopening."""

    def test_it_schedules_the_reopening_for_the_end_of_the_step(self):
        with mock.patch("twisted.internet.reactor.callLater") as later, \
                mock.patch.object(charcreate,
                                  "reopen_menus_after_a_reload") as sweep:
            at_server_startstop.at_server_reload_start()
        later.assert_called_once_with(
            0, at_server_startstop.reopen_character_menus)
        sweep.assert_not_called()

    def test_what_it_schedules_reopens_the_menus(self):
        window = self.opens_the_first_character_menu()
        self.reload()
        with mock.patch("evennia.utils.logger.log_info") as logged:
            at_server_startstop.reopen_character_menus()
        self.assert_at_the_menu()
        self.assertEqual(self.times_shown(window, WELCOME), 2)
        self.assertEqual(logged.call_count, 1)
        self.assertIn("1 menu(s)", logged.call_args.args[0])

    def test_with_nothing_to_reopen_it_logs_nothing(self):
        with mock.patch("evennia.utils.logger.log_info") as logged:
            at_server_startstop.reopen_character_menus()
        self.assertEqual(logged.call_count, 0)

    def test_a_sweep_that_fails_does_not_stop_the_start(self):
        with mock.patch.object(charcreate, "reopen_menus_after_a_reload",
                               side_effect=RuntimeError("boom")), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            at_server_startstop.reopen_character_menus()      # does not raise
        self.assertEqual(logged.call_count, 1)

    def test_the_other_start_hooks_do_not_reopen_menus(self):
        """Only a reload keeps connections; a cold start has nobody."""
        with mock.patch("twisted.internet.reactor.callLater") as later:
            at_server_startstop.at_server_cold_start()
        later.assert_not_called()
