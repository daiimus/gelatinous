"""Stock `charcreate` and `chardelete` are off the account (#3992).

Evennia puts both on every account, locked `cmd:pperm(Player)`.

* `chardelete <name>` deletes a body for good after a yes/no. A sleeve is
  made by `Account.create_character`, which gives it the lock
  `delete:id(<account id>)`, so a player could delete their own sleeve,
  living or archived. The game archives sleeves and never deletes one;
  and a player with no sleeve and nothing owed is given the
  first-character menu at the next login.
* `charcreate <name>` makes a body directly, for an account under its
  limit of living sleeves, with none of what the character menu gives it.

What is pinned here:

* **Neither command is on the account command set**, as the game builds
  it and as a real account carries it. The controls: stock Evennia's set
  does have them, and the game's set still has the stock commands it
  keeps, so the check is not reading an empty set.
* **A sleeve's own account still passes its `delete` lock.** The lock is
  Evennia's and is not changed; the command that deleted on it is what
  went. The website's shelve asks the same lock, and archives. If a
  later change puts another door in front of that lock, this is the fact
  it will meet.
* **The out-of-character screen does not name them**: Evennia's template
  with those two lines out and nothing else changed, and, for an account
  with no character at all, without the sentence stock Evennia has there
  ("You don't have a character yet. Use charcreate.").
"""
from unittest.mock import Mock, patch

from evennia import default_cmds
from evennia.accounts.accounts import DefaultAccount
from evennia.utils.test_resources import EvenniaTest

from commands.default_cmdsets import AccountCmdSet
from typeclasses.accounts import Account

GONE = ("charcreate", "chardelete")
KEPT = ("ic", "ooc", "quit", "who")


def _keys(cmdset):
    keys = set()
    for command in cmdset.commands:
        keys.add(command.key)
        keys.update(command.aliases)
    return keys


def _built(cmdset_class):
    cmdset = cmdset_class()
    cmdset.at_cmdset_creation()
    return _keys(cmdset)


class TheAccountCommandSet(EvenniaTest):

    def test_control_stock_evennia_has_both(self):
        stock = _built(default_cmds.AccountCmdSet)
        for key in GONE:
            self.assertIn(key, stock)

    def test_the_games_set_has_neither(self):
        ours = _built(AccountCmdSet)
        for key in GONE:
            self.assertNotIn(key, ours)

    def test_control_the_games_set_keeps_the_other_stock_commands(self):
        ours = _built(AccountCmdSet)
        for key in KEPT:
            self.assertIn(key, ours)

    def test_only_those_two_came_off(self):
        stock, ours = _built(default_cmds.AccountCmdSet), _built(AccountCmdSet)
        self.assertEqual(stock - ours, set(GONE))

    def test_a_real_account_carries_neither(self):
        self.assertIsInstance(self.account2, Account)
        carried = _keys(self.account2.cmdset.current)
        self.assertIn("ic", carried, "harness: not the account's command set")
        for key in GONE:
            self.assertNotIn(key, carried)


class TheLockTheCommandAsked(EvenniaTest):

    def test_a_sleeves_own_account_passes_its_delete_lock(self):
        sleeve, errors = self.account2.create_character(
            key="Vera Halloway I", typeclass="typeclasses.characters.Character",
            location=self.room1, home=self.room1)
        self.assertFalse(errors, errors)
        self.assertTrue(sleeve.access(self.account2, "delete"))
        sleeve.archive_character(reason="manual")
        self.assertTrue(sleeve.access(self.account2, "delete"),
                        "archiving changed the lock")


class TheOutOfCharacterScreen(EvenniaTest):

    def test_it_does_not_name_them(self):
        for key in GONE:
            self.assertNotIn(key, Account.ooc_appearance_template)

    def test_it_is_evennias_template_with_those_two_lines_out(self):
        stock = DefaultAccount.ooc_appearance_template.split("\n")
        named = [line for line in stock if any(key in line for key in GONE)]
        self.assertEqual(len(named), 2, "harness: Evennia's template has changed")
        kept = [line for line in stock if line not in named]
        self.assertEqual(Account.ooc_appearance_template.split("\n"), kept)

    # -- the screen as it is rendered --------------------------------

    def _connected(self):
        """The screen is built only for an account with a connection."""
        window = Mock(sessid=7, address=("localhost", "testmode"),
                      protocol_key="telnet")
        return patch.object(self.account2.sessions, "all", return_value=[window])

    def test_control_stock_evennia_tells_an_account_with_no_character_to_use_it(self):
        self.assertEqual(list(self.account2.characters.all()), [])
        with self._connected():
            text = DefaultAccount.at_look(self.account2, target=[], session=None)
        self.assertIn("Use |wcharcreate|n", text)

    def test_with_no_character_at_all_the_screen_does_not_point_at_it(self):
        with self._connected():
            text = self.account2.at_look(target=[], session=None)
        self.assertIn("Out-of-Character", text, "harness: not the screen")
        for key in GONE:
            self.assertNotIn(key, text)
        self.assertNotIn("You don't have a character yet", text)

    def test_with_a_sleeve_the_rendered_screen_names_neither(self):
        sleeve, errors = self.account2.create_character(
            key="Vera Halloway I", typeclass="typeclasses.characters.Character",
            location=self.room1, home=self.room1)
        self.assertFalse(errors, errors)
        with self._connected():
            text = self.account2.at_look(
                target=self.account2.characters.all(), session=None)
        self.assertIn("Vera Halloway I", text)
        for key in GONE:
            self.assertNotIn(key, text)
