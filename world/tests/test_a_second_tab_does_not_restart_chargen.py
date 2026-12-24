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

The second session is told where the decant is, and only the second
session: the line went to the account, so the session running the decant
printed that it was decanting "in another session" (#3977; owner,
2026-12-24, shown that with the recommendation that only the window that
just connected gets it: "Sure.").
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
    acc.at_post_login = Account.at_post_login.__get__(acc, Account)
    return acc


class TestASecondTabDoesNotRestartChargen(TestCase):

    def test_a_live_menu_blocks_a_second_chargen(self):
        acc = _account(active=(), menu=MagicMock())
        with patch("commands.charcreate.start_character_creation") as start:
            acc.at_post_login(session=MagicMock())
        start.assert_not_called()
        acc.msg.assert_called()

    def test_the_session_that_just_arrived_is_told_where_the_decant_is(self):
        acc = _account(active=(), menu=MagicMock())
        arrived = MagicMock()
        with patch("commands.charcreate.start_character_creation"):
            acc.at_post_login(session=arrived)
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
    own: the one running the decant, and the one that has just arrived."""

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
        self.player.ndb._evmenu = MagicMock()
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
