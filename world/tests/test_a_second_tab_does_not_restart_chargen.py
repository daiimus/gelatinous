"""A second session does not tear down a decant in progress.

Regression pin for #2625. `at_post_login` runs for EVERY session
(MULTISESSION_MODE=1), and with zero active sleeves it started chargen
unconditionally.

`EvMenu.__init__` closes any existing menu on the same caller, so the
second session's menu tore down the first: `_charcreate_exit_callback`
then saw zero actives and DISCONNECTED the original session with
"Sleeve decantation incomplete", while `start_character_creation` reset
`ndb.charcreate_data` and discarded everything already typed.

Ten fields into chargen on the web client, open a second tab, lose the
lot.

The menu is not restarted. The session that arrives is shown the menu
that is open, at the step it is at, and only that session: the others
have the screen already (#3988; owner, 2026-12-31, shown a second window
logging in while the first is at the character menu, with the
recommendation that it shows the menu at the same step, as a mirror, and
that the "another session" line is no longer used: "You may.").

Before that the second session was told the decant was "in another
session" and shown nothing (#2625), and only the second session: the line
had gone to the account, so the session running the decant printed it too
(#3977; owner, 2026-12-24, shown that with the recommendation that only
the window that just connected gets it: "Sure."). The line has one use
left: a menu with nothing to show, one whose first step failed. It still
goes to the session that arrived and to no other.

And when there is no other session at all (the connection that ran the
menu dropped, and the player has logged in again), the menu is pointed at
the one that came back and shown again, where they left off (#3980;
owner, 2026-12-24, shown that with that recommendation: "Sure.").
"""

from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from evennia.utils.test_resources import EvenniaTest

from typeclasses.accounts import Account

NOTICE = "already decanting a sleeve in another"


def _account(active=(), menu=None):
    acc = MagicMock()
    acc.attributes.get.return_value = {}
    acc._sleeves_split.return_value = (list(active), [])
    acc.db.last_character = None
    acc.ndb._evmenu = menu
    acc.respawn_candidate = Account.respawn_candidate.__get__(acc, Account)
    # The real picker too (#4005): a bare MagicMock hands back a stand-in,
    # not the account's sleeve.
    acc.sleeve_to_wake = Account.sleeve_to_wake.__get__(acc, Account)
    acc.at_post_login = Account.at_post_login.__get__(acc, Account)
    # The part of a login that reads the sleeves is a method of its own
    # (#4006); bound for real, or the stand-in account does nothing.
    acc._wake_or_decant = Account._wake_or_decant.__get__(acc, Account)
    # And the opening of the menu (#4012).
    acc.open_character_menu = Account.open_character_menu.__get__(acc, Account)
    return acc


class TestASecondTabDoesNotRestartChargen(TestCase):

    def _open_menu(self, acc, screen="the step the menu is at"):
        menu = MagicMock()
        menu.caller = acc
        menu.nodetext = screen
        acc.ndb._evmenu = menu
        return menu

    def test_a_live_menu_blocks_a_second_chargen(self):
        acc = _account(active=())
        self._open_menu(acc)
        arrived = MagicMock()
        acc.sessions.all.return_value = [MagicMock(), arrived]   # a second tab
        with patch("commands.charcreate.start_character_creation") as start:
            acc.at_post_login(session=arrived)
        start.assert_not_called()
        acc.msg.assert_called()

    def test_the_session_that_just_arrived_is_shown_the_step_and_no_notice(self):
        acc = _account(active=())
        menu = self._open_menu(acc)
        arrived = MagicMock()
        acc.sessions.all.return_value = [MagicMock(), arrived]   # a second tab
        with patch("commands.charcreate.start_character_creation"):
            acc.at_post_login(session=arrived)
        acc.msg.assert_called_once_with(
            text=("the step the menu is at", {"type": "menu"}), session=arrived)
        self.assertIsNot(menu._session, arrived,
                         "the menu was pointed away from the one using it")

    def test_a_menu_with_nothing_to_show_still_gives_the_notice(self):
        # The one use the line has left: a menu whose first step failed.
        acc = _account(active=())
        self._open_menu(acc, screen=None)
        arrived = MagicMock()
        acc.sessions.all.return_value = [MagicMock(), arrived]
        with patch("commands.charcreate.start_character_creation") as start:
            acc.at_post_login(session=arrived)
        start.assert_not_called()
        said = " ".join(str(c.args[0]) for c in acc.msg.call_args_list if c.args)
        self.assertIn(NOTICE, said)
        self.assertIs(acc.msg.call_args.kwargs.get("session"), arrived)

    # -- controls ----------------------------------------------------

    def test_no_menu_still_starts_chargen(self):
        """The control — a guard that always blocked would pass above."""
        acc = _account(active=(), menu=None)
        with patch("commands.charcreate.start_character_creation") as start:
            acc.at_post_login(session=MagicMock())
        start.assert_called_once()

    def test_a_live_menu_does_not_block_an_ordinary_login(self):
        """Someone with a sleeve is auto-puppeted, menu or not."""
        acc = _account(active=("only-one",), menu=MagicMock())
        session = MagicMock()
        acc.at_post_login(session=session)
        acc.puppet_object.assert_called_once_with(session, "only-one")



class TestOnlyTheNewConnectionReadsIt(EvenniaTest):
    """A real account with two connections, so the routing is Evennia's
    own: the one running the decant, and the one that has just arrived.
    The menu is one with nothing to show, the case the notice is left
    for."""

    def setUp(self):
        super().setUp()
        self.player = self.account2                     # no sleeve of its own
        self.assertEqual(list(self.player.active_sleeves), [])
        # Plain Mocks: a MagicMock can be iterated, so Evennia's `make_iter`
        # takes one for a list of sessions, an empty one, and tells nobody.
        self.decanting, self.arrived = Mock(), Mock()
        patcher = patch.object(self.player.sessions, "all",
                               return_value=[self.decanting, self.arrived])
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(setattr, self.player.ndb, "_evmenu", None)

    def texts_sent_to(self, session):
        return [str(c.kwargs.get("text")) for c in session.data_out.call_args_list
                if c.kwargs.get("text") is not None]

    def test_with_a_decant_open_only_the_new_connection_is_told(self):
        self.player.ndb._evmenu = MagicMock(nodetext=None)
        with patch("commands.charcreate.start_character_creation") as start:
            self.player.at_post_login(session=self.arrived)
        start.assert_not_called()
        self.assertTrue(any(NOTICE in t for t in self.texts_sent_to(self.arrived)),
                        self.texts_sent_to(self.arrived))
        self.assertEqual(
            [t for t in self.texts_sent_to(self.decanting) if NOTICE in t], [])

    def test_control_a_line_sent_to_the_account_reaches_both(self):
        # What the notice used to be: a message with no session named.
        self.player.msg("to the account")
        self.assertIn("to the account", self.texts_sent_to(self.decanting))
        self.assertIn("to the account", self.texts_sent_to(self.arrived))


class TestReconnectingAloneShowsTheMenuAgain(EvenniaTest):
    """A real account and the real menu. `self.connected` is who is
    connected on the account at the moment; stand-in sessions are plain
    Mocks (see above)."""

    WELCOME = "CHARACTER INITIALIZATION PROTOCOL"
    NAME_PROMPT = "IDENTITY VERIFICATION"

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

    def tearDown(self):
        menu = self.player.ndb._evmenu
        if menu:
            menu.close_menu()       # while the stand-in sessions still stand
        super().tearDown()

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

    def test_control_a_first_login_starts_the_menu(self):
        first = self.log_in()
        self.assertIsNotNone(self.player.ndb._evmenu)
        self.assertTrue(self.shown(first, self.WELCOME), self.texts_sent_to(first))

    def test_the_returning_player_is_shown_the_menu_and_no_notice(self):
        first = self.log_in()
        self.has_typed(first)
        self.drop(first)
        back = self.log_in()
        self.assertTrue(self.shown(back, self.WELCOME), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, NOTICE), self.texts_sent_to(back))

    def test_it_is_the_same_menu_at_the_step_where_they_left_off(self):
        first = self.log_in()
        menu = self.player.ndb._evmenu
        self.has_typed(first)
        menu.parse_input("")                     # Enter: on to the name prompt
        self.assertTrue(self.shown(first, self.NAME_PROMPT))
        self.drop(first)
        back = self.log_in()
        self.assertIs(self.player.ndb._evmenu, menu, "a new menu was started")
        self.assertTrue(self.shown(back, self.NAME_PROMPT), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, self.WELCOME))

    def test_the_menu_then_answers_the_returning_connection(self):
        # The menu was talking to the connection that dropped. Left
        # pointed there, its next step would be sent to nobody.
        first = self.log_in()
        self.has_typed(first)
        self.drop(first)
        back = self.log_in()
        self.assertIs(self.player.ndb._evmenu._session, back)
        self.player.ndb._evmenu.parse_input("")
        self.assertTrue(self.shown(back, self.NAME_PROMPT), self.texts_sent_to(back))
        self.assertFalse(self.shown(first, self.NAME_PROMPT))

    def test_a_menu_with_nothing_to_show_falls_back_to_the_notice(self):
        first = self.log_in()
        self.player.ndb._evmenu.nodetext = None      # its first step failed
        self.drop(first)
        back = self.log_in()
        self.assertTrue(self.shown(back, NOTICE), self.texts_sent_to(back))

    def times_shown(self, session, fragment):
        return sum(fragment in t for t in self.texts_sent_to(session))

    def test_beside_a_live_connection_the_step_is_shown_to_the_one_that_arrived(self):
        first = self.log_in()
        menu = self.player.ndb._evmenu
        self.has_typed(first)
        menu.parse_input("")                     # Enter: on to the name prompt
        second = self.log_in()
        self.assertIs(self.player.ndb._evmenu, menu, "a new menu was started")
        self.assertEqual(self.times_shown(second, self.NAME_PROMPT), 1,
                         self.texts_sent_to(second))
        self.assertFalse(self.shown(second, self.WELCOME))
        for session in (first, second):
            self.assertFalse(self.shown(session, NOTICE), self.texts_sent_to(session))
        # The one already there has that screen: it is not sent it again.
        self.assertEqual(self.times_shown(first, self.NAME_PROMPT), 1)
        self.assertIs(menu._session, first, "the menu was pointed away from the one using it")

    def test_a_line_typed_in_either_is_answered_in_both(self):
        first = self.log_in()
        second = self.log_in()
        menu = self.player.ndb._evmenu
        self.has_typed(second)
        menu.parse_input("")                     # typed in the second window
        for session in (first, second):
            self.assertEqual(self.times_shown(session, self.NAME_PROMPT), 1,
                             self.texts_sent_to(session))
        self.has_typed(first)
        menu.parse_input("Vera")                 # typed in the first window
        for session in (first, second):
            self.assertTrue(self.shown(session, "What is your LAST name?"),
                            self.texts_sent_to(session))

    def test_control_stock_evmenu_answers_only_the_one_that_typed(self):
        # What `CharCreateEvMenu.msg` replaces. Without this the test
        # above could pass on a harness that sends everything everywhere.
        from evennia.utils.evmenu import EvMenu
        first = self.log_in()
        second = self.log_in()
        menu = self.player.ndb._evmenu
        self.has_typed(second)
        with patch.object(type(menu), "msg", EvMenu.msg):
            menu.parse_input("")
        self.assertTrue(self.shown(second, self.NAME_PROMPT))
        self.assertFalse(self.shown(first, self.NAME_PROMPT))
