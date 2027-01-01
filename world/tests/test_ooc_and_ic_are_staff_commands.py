"""`ooc` and `ic` are staff commands (#4000).

Evennia puts both on every account: `ooc` locked `cmd:pperm(Player)`,
`ic` locked `cmd:all()`. A player could type `ooc`, which took their
sleeve off the grid at once, as `quit` does, and `ic` to come back.

Owner, 2026-12-31, shown a player typing `ooc` and `ic`, with the
recommendation that both are taken away from players and kept for staff
(a player has one sleeve, logging in wakes it and `quit` leaves it):
"You may." Where the game now puts a player in their sleeve itself,
in place of `ic`, is tested with each of those changes (#4004, #4005,
#4011, #4012).

What is pinned here:

* **The account command set holds the game's `ic` and `ooc`**, one of
  each, in place of Evennia's, with the stock aliases (`puppet`,
  `unpuppet`) on the same commands.
* **Only the lock is changed**: what each does, its help text and its
  aliases are Evennia's.
* **What Evennia's parser answers** for a typed line, given the command
  sets a caller has: it drops a command whose lock refuses the caller,
  so a player's `ooc` matches nothing.
* **Nothing on a character answers to those four names**, so the
  account's commands are the only ones a typed `ic` or `ooc` can reach.
* **Who passes their lock.** Evennia's command parser asks the character
  when the account is in one, and the account when it is in none.
  A player: no, in a sleeve or out of one. Staff: yes, both ways. Staff
  who have quelled, in a body, are answered by the lower of their own
  rank and the body's: in a body with no staff rank, no; in one that
  carries staff rank, yes. (A sleeve has it only if it was given it:
  the telnet menu, the website's cards and a respawn copy the account's
  rank when the sleeve is made; the website's first-character form and
  a later promotion do not.) Out of a body quelling does not apply.
* **The out-of-character screen does not name `ic` to an account that
  does not have it**, and still does to staff.

The controls: Evennia's own two commands let the same player through,
and Evennia's own screen prints the text that is taken out, so a change
upstream is noticed here.
"""
from unittest.mock import Mock, patch

from evennia import default_cmds
from evennia.accounts.accounts import DefaultAccount
from evennia.commands.default.account import CmdIC as StockIC
from evennia.commands.default.account import CmdOOC as StockOOC
from evennia.commands.cmdparser import cmdparser
from evennia.utils.test_resources import EvenniaTest

from commands import CmdAdmin
from commands.default_cmdsets import AccountCmdSet, CharacterCmdSet
from typeclasses import accounts
from typeclasses.accounts import Account


def _built(cmdset_class):
    cmdset = cmdset_class()
    cmdset.at_cmdset_creation()
    return cmdset


def _named(cmdset, key):
    return [command for command in cmdset.commands if command.key == key]


class TheAccountCommandSet(EvenniaTest):

    def setUp(self):
        super().setUp()
        self.ours = _built(AccountCmdSet)

    def test_it_holds_one_ic_and_one_ooc_and_they_are_the_games(self):
        for key, kind in (("ic", CmdAdmin.CmdIC), ("ooc", CmdAdmin.CmdOOC)):
            found = _named(self.ours, key)
            self.assertEqual(len(found), 1, key)
            self.assertIsInstance(found[0], kind)

    def test_control_stock_evennia_holds_its_own(self):
        stock = _built(default_cmds.AccountCmdSet)
        self.assertNotIsInstance(_named(stock, "ic")[0], CmdAdmin.CmdIC)
        self.assertNotIsInstance(_named(stock, "ooc")[0], CmdAdmin.CmdOOC)

    def test_the_stock_aliases_go_with_them(self):
        self.assertIn("puppet", _named(self.ours, "ic")[0].aliases)
        self.assertIn("unpuppet", _named(self.ours, "ooc")[0].aliases)

    def test_only_the_lock_is_changed(self):
        for ours, stock in ((CmdAdmin.CmdIC, StockIC),
                            (CmdAdmin.CmdOOC, StockOOC)):
            self.assertIs(ours.func, stock.func)
            self.assertTrue(stock.__doc__.strip(), "harness: no help text")
            self.assertEqual(ours.__doc__, stock.__doc__)
            self.assertEqual(ours.aliases, stock.aliases)
            self.assertEqual(ours.help_category, stock.help_category)
            self.assertNotEqual(ours.locks, stock.locks)

    def test_nothing_on_a_character_answers_to_those_names(self):
        names = {"ic", "ooc", "puppet", "unpuppet"}
        clashing = [command.key for command in _built(CharacterCmdSet).commands
                    if names & ({command.key} | set(command.aliases))]
        self.assertEqual(clashing, [])


class WhoPassesTheLock(EvenniaTest):
    """`self.account` is staff (a Developer) in `self.char1`;
    `self.account2` is a player in `self.char2`."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.account.check_permstring("Developer"),
                        "harness: the first account must be staff")
        self.assertFalse(self.account2.check_permstring("Builder"),
                         "harness: the second account must be a player")
        self.assertEqual(self.char2.account, self.account2)
        self.commands = (CmdAdmin.CmdIC(), CmdAdmin.CmdOOC())

    def passes(self, who):
        return [command.access(who, "cmd") for command in self.commands]

    def test_a_player_in_their_sleeve_does_not(self):
        self.assertEqual(self.passes(self.char2), [False, False])

    def test_a_player_out_of_character_does_not(self):
        self.assertEqual(self.passes(self.account2), [False, False])

    def test_control_evennias_own_two_let_the_player_through(self):
        for stock in (StockIC(), StockOOC()):
            self.assertTrue(stock.access(self.char2, "cmd"), stock.key)
            self.assertTrue(stock.access(self.account2, "cmd"), stock.key)

    def test_staff_do_in_a_body_and_out_of_one(self):
        self.assertEqual(self.passes(self.char1), [True, True])
        self.assertEqual(self.passes(self.account), [True, True])

    def test_a_builder_is_staff_enough(self):
        self.account2.permissions.add("Builder")
        self.assertEqual(self.passes(self.char2), [True, True])

    def own_ranks(self, character):
        """The staff ranks on the character itself. (`permissions.check`
        would answer for its account.)"""
        return [rank for rank in ("builder", "admin", "developer")
                if rank in [held.lower() for held in character.permissions.all()]]

    def quelled(self):
        self.account.attributes.add("_quell", True)
        self.addCleanup(self.account.attributes.remove, "_quell")

    def test_staff_who_have_quelled_are_a_player_in_an_ordinary_character(self):
        # The harness makes the first character staff too; an ordinary
        # one has no permission above a player's.
        self.char1.permissions.remove("Developer")
        self.assertEqual(self.own_ranks(self.char1), [])
        self.assertEqual(self.passes(self.char1), [True, True],
                         "control: not quelled, the account's rank counts")
        self.quelled()
        self.assertEqual(self.passes(self.char1), [False, False])

    def test_staff_who_have_quelled_in_a_staff_character_still_pass(self):
        self.assertEqual(self.own_ranks(self.char1), ["developer"])
        self.quelled()
        self.assertEqual(self.passes(self.char1), [True, True])


class WhatTheParserAnswers(EvenniaTest):
    """A typed line goes to Evennia's parser with the command sets the
    caller has; the parser drops a command whose lock refuses them."""

    TYPED = ("ooc", "unpuppet", "ic", "puppet", "ic somebody")

    def in_a_body(self):
        return _built(CharacterCmdSet) + _built(AccountCmdSet)

    def out_of_one(self):
        return _built(AccountCmdSet)

    def found(self, caller, cmdset):
        return [[match[2].key for match in cmdparser(line, cmdset, caller)]
                for line in self.TYPED]

    def test_a_player_in_their_sleeve_matches_nothing(self):
        self.assertEqual(self.found(self.char2, self.in_a_body()),
                         [[], [], [], [], []])

    def test_a_player_out_of_character_matches_nothing(self):
        self.assertEqual(self.found(self.account2, self.out_of_one()),
                         [[], [], [], [], []])

    def test_control_the_same_player_typing_look_is_matched(self):
        found = cmdparser("look", self.in_a_body(), self.char2)
        self.assertEqual([match[2].key for match in found], ["look"])

    def test_staff_are_matched_in_a_body_and_out_of_one(self):
        expected = [["ooc"], ["ooc"], ["ic"], ["ic"], ["ic"]]
        self.assertEqual(self.found(self.char1, self.in_a_body()), expected)
        self.assertEqual(self.found(self.account, self.out_of_one()), expected)

    def test_a_superuser_is_matched_and_quelled_in_a_plain_body_is_not(self):
        self.account.is_superuser = True
        self.account.save()
        self.account.permissions.remove("Developer")
        self.char1.permissions.remove("Developer")
        self.char1.locks.cache_lock_bypass(self.char1)
        self.assertEqual(self.found(self.char1, self.in_a_body()),
                         [["ooc"], ["ooc"], ["ic"], ["ic"], ["ic"]])
        self.account.attributes.add("_quell", True)
        self.addCleanup(self.account.attributes.remove, "_quell")
        self.char1.locks.cache_lock_bypass(self.char1)
        self.assertEqual(self.found(self.char1, self.in_a_body()),
                         [[], [], [], [], []])


class TheOutOfCharacterScreen(EvenniaTest):

    def connected(self, account):
        """The screen is built only for an account with a connection."""
        window = Mock(sessid=7, address=("localhost", "testmode"),
                      protocol_key="telnet")
        return patch.object(account.sessions, "all", return_value=[window])

    def screen(self, account, stock=False):
        """*stock*: Evennia's own `at_look` with Evennia's own template,
        for the same account. (`DefaultAccount.at_look` alone would
        format the game's template: it reads it off the account.)"""
        with self.connected(account):
            if not stock:
                return type(account).at_look(
                    account, target=[self.char2], session=None)
            with patch.object(type(account), "ooc_appearance_template",
                              DefaultAccount.ooc_appearance_template):
                return DefaultAccount.at_look(
                    account, target=[self.char2], session=None)

    def names_of_ic(self):
        return (accounts._IC_HELP_LINES, accounts._STOCK_IC_IN_THE_HEADING)

    def test_control_evennias_own_screen_names_ic_in_those_places(self):
        text = self.screen(self.account2, stock=True)
        for named in self.names_of_ic():
            self.assertIn(named, text)

    def test_a_player_is_not_shown_a_command_they_do_not_have(self):
        self.assertIsInstance(self.account2, Account)
        text = self.screen(self.account2)
        self.assertIn("Out-of-Character", text, "harness: not the screen")
        self.assertIn(self.char2.key, text)
        self.assertIn("Available character(s)", text)
        for named in self.names_of_ic():
            self.assertNotIn(named, text)
        self.assertNotIn("|wic", text)
        self.assertNotIn("|wooc|n", text)

    def test_the_rest_of_a_players_screen_is_as_it_was(self):
        """Evennia's own screen for the same account, less the two help
        lines and the end of the heading, and less the two lines #3992
        took out (`charcreate`, `chardelete`), is the player's screen."""
        stock = self.screen(self.account2, stock=True)
        self.assertIn("charcreate", stock, "harness: not Evennia's template")
        self.assertIn("chardelete", stock, "harness: not Evennia's template")
        expected = stock
        for named in self.names_of_ic():
            expected = expected.replace(named, "")
        ours = self.screen(self.account2).split("\n")
        stock_lines = [line for line in expected.split("\n")
                       if "charcreate" not in line and "chardelete" not in line]
        self.assertLess(len(stock_lines), len(expected.split("\n")))
        self.assertEqual(ours, stock_lines)

    def test_staff_are_still_shown_it(self):
        text = self.screen(self.account)
        for named in self.names_of_ic():
            self.assertIn(named, text)

    def test_staff_out_of_character_are_shown_it_quelled_or_not(self):
        # Quelling is about a character; this screen is an account's.
        self.account.attributes.add("_quell", True)
        self.addCleanup(self.account.attributes.remove, "_quell")
        text = self.screen(self.account)
        for named in self.names_of_ic():
            self.assertIn(named, text)
