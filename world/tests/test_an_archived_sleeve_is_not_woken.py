"""An archived sleeve is not woken (#3990).

An archived sleeve (dead, or shelved from the website) stays on its
account's list of characters. Evennia's stock `ooc` and `ic` are on every
account, the out-of-character screen listed the archived sleeve as
"available", and its puppet lock names its account. So a player could
type `ooc`, then `ic <name>`, and stand in the archived sleeve in Limbo,
the room where every archived body is kept, and `look` at them.

What is pinned here:

* **`Account.puppet_object` refuses an archived sleeve**, with the line
  Evennia gives for a body an account may not enter, whichever door asks:
  called directly, and through stock `ic` by name. Staff are refused too.
* **The out-of-character screen does not offer it** (`Account.at_look`),
  from stock `ooc` and from `look` while out of character.
* **`ic` with no name goes to the sleeve the player lives in.** A body
  that is woken is noted as the account's last; before, only stock `ic`
  and character creation noted it, so after a respawn it still named the
  body that died.
* **A sleeve that is unarchived can be woken again.**

Harness notes: a real account with a real session logged in through the
session handler, so the login is `Account.at_post_login` and the waking
is the game's `puppet_object` over Evennia's. The stock commands are run
as the command handler runs them: `parse()` then `func()`. `EvenniaTest`
stands a Mock in for the session handler's `data_out`, which is where
what a connection was sent is read from.
"""
import evennia
from django.test import override_settings
from evennia import create_object
from evennia.commands.default.account import CmdIC, CmdOOC, CmdOOCLook
from evennia.server.serversession import ServerSession
from evennia.utils.test_resources import EvenniaTest

from typeclasses.characters import Character
from world.insurance import void_policy

LIVING = "Living One I"
SHELVED = "Shelved One I"
REFUSED = "You don't have permission to puppet 'Shelved One I'."


@override_settings(MAX_NR_CHARACTERS=1)
class _OutOfCharacter(EvenniaTest):
    """An ordinary player's account with a living sleeve and an archived
    one, logged in once."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the account must start with nobody connected")
        self.sent = evennia.SESSION_HANDLER.data_out          # a Mock, see above
        self.living = self.a_sleeve(LIVING)
        self.shelved = self.a_sleeve(SHELVED)
        self.shelved.archive_character(reason="manual")
        self.where_it_is_kept = self.shelved.location
        self.assertTrue(self.shelved.is_archived)
        # Not `self.session`: that is `EvenniaTest`'s own, on another
        # account, and its tearDown removes it by that name.
        self.window = self.log_in()
        self.addCleanup(self._leave)                # if setUp itself fails

    def tearDown(self):
        # Before `EvenniaTest` puts the real `disconnect` back and deletes
        # the account, which disconnects whoever is still on it.
        self._leave()
        super().tearDown()

    def _leave(self):
        for session in list(self.player.sessions.all()):
            self.player.unpuppet_object(session)
            del evennia.SESSION_HANDLER[session.sessid]

    def a_sleeve(self, key):
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        # The lock `create_character` gives a sleeve: its account may wake in it.
        body.locks.add(f"puppet:id({body.id}) or pid({self.player.id}) "
                       "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def log_in(self):
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"), evennia.SESSION_HANDLER)
        dummy.sessid = 60
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        session = evennia.SESSION_HANDLER.session_from_sessid(60)
        evennia.SESSION_HANDLER.login(session, self.player, testmode=True)
        return session

    def types(self, command, line):
        """What the command handler does with a line that matched."""
        cmdstring, _, args = line.partition(" ")
        cmd = command()
        cmd.caller = cmd.account = self.player
        cmd.session = self.window
        cmd.cmdstring, cmd.raw_string = cmdstring, line
        cmd.args = f" {args}" if args else ""
        cmd.parse()
        cmd.func()

    def texts_sent(self, since=0):
        texts = []
        for call in self.sent.call_args_list[since:]:
            text = call.kwargs.get("text")
            if call.args and call.args[0] is self.window and text is not None:
                texts.append(str(text))
        return texts

    def said(self, fragment, since=0):
        return any(fragment in text for text in self.texts_sent(since))

    def mark(self):
        return len(self.sent.call_args_list)


class TheLogin(_OutOfCharacter):

    def test_control_it_wakes_the_living_sleeve(self):
        self.assertEqual(self.window.puppet, self.living)

    def test_the_sleeve_woken_is_noted_as_the_accounts_last(self):
        self.assertEqual(self.player.db._last_puppet, self.living)


class StockIc(_OutOfCharacter):

    def setUp(self):
        super().setUp()
        self.types(CmdOOC, "ooc")
        self.assertIsNone(self.window.puppet, "harness: ooc must leave the sleeve")

    def test_by_name_it_does_not_wake_an_archived_sleeve(self):
        since = self.mark()
        self.types(CmdIC, f"ic {SHELVED}")
        self.assertIsNone(self.window.puppet)
        self.assertEqual(self.shelved.sessions.count(), 0)
        self.assertEqual(self.shelved.location, self.where_it_is_kept)
        self.assertTrue(self.said(REFUSED, since), self.texts_sent(since))

    def test_control_by_name_it_wakes_the_living_sleeve(self):
        self.types(CmdIC, f"ic {LIVING}")
        self.assertEqual(self.window.puppet, self.living)

    def test_staff_are_refused_too(self):
        self.player.permissions.add("Developer")
        since = self.mark()
        self.types(CmdIC, f"ic {SHELVED}")
        self.assertIsNone(self.window.puppet)
        self.assertTrue(self.said(REFUSED, since), self.texts_sent(since))

    def test_with_no_name_it_goes_back_to_the_living_sleeve(self):
        self.types(CmdIC, "ic")
        self.assertEqual(self.window.puppet, self.living)

    def test_a_sleeve_that_is_unarchived_can_be_woken(self):
        self.shelved.unarchive_character()
        self.types(CmdIC, f"ic {SHELVED}")
        self.assertEqual(self.window.puppet, self.shelved)


class IcWithNoNameAfterARespawn(_OutOfCharacter):
    """The pointer `ic` with no name follows named the body that died:
    nothing the game does at a respawn used to move it."""

    def setUp(self):
        super().setUp()
        self.types(CmdOOC, "ooc")
        self.player.db._last_puppet = self.shelved      # as it was left

    def test_control_a_stale_pointer_is_refused_not_woken(self):
        since = self.mark()
        self.types(CmdIC, "ic")
        self.assertIsNone(self.window.puppet)
        self.assertTrue(self.said(REFUSED, since), self.texts_sent(since))

    def test_waking_the_living_sleeve_moves_the_pointer(self):
        # As a login or the character menu wakes it: not through `ic`.
        self.player.puppet_object(self.window, self.living)
        self.assertEqual(self.player.db._last_puppet, self.living)
        self.types(CmdOOC, "ooc")
        self.types(CmdIC, "ic")
        self.assertEqual(self.window.puppet, self.living)


class TheOutOfCharacterScreen(_OutOfCharacter):

    def test_ooc_does_not_offer_the_archived_sleeve(self):
        since = self.mark()
        self.types(CmdOOC, "ooc")
        self.assertTrue(self.said(LIVING, since), self.texts_sent(since))
        self.assertFalse(self.said(SHELVED, since), self.texts_sent(since))

    def test_look_while_out_of_character_does_not_offer_it_either(self):
        self.types(CmdOOC, "ooc")
        since = self.mark()
        self.types(CmdOOCLook, "look")
        self.assertTrue(self.said(LIVING, since), self.texts_sent(since))
        self.assertFalse(self.said(SHELVED, since), self.texts_sent(since))

    def test_control_the_list_is_what_the_account_holds(self):
        # Without the filter the stock screen lists both: proves the
        # screen under test is the one that would have shown it.
        from evennia.accounts.accounts import DefaultAccount
        text = DefaultAccount.at_look(
            self.player, target=self.player.characters.all(), session=self.window)
        self.assertIn(SHELVED, text)
        self.assertIn(LIVING, text)


class TheMethodItself(_OutOfCharacter):

    def test_it_refuses_an_archived_sleeve_and_says_so_to_the_one_that_asked(self):
        self.player.unpuppet_object(self.window)
        since = self.mark()
        self.player.puppet_object(self.window, self.shelved)
        self.assertIsNone(self.window.puppet)
        self.assertEqual(self.shelved.sessions.count(), 0)
        self.assertTrue(self.said(REFUSED, since), self.texts_sent(since))

    def test_a_refusal_does_not_move_the_pointer(self):
        self.player.unpuppet_object(self.window)
        self.player.puppet_object(self.window, self.shelved)
        self.assertEqual(self.player.db._last_puppet, self.living)

    def test_control_a_body_that_is_not_a_sleeve_is_left_to_evennia(self):
        # No `is_archived` on it: the stock checks decide.
        self.player.unpuppet_object(self.window)
        since = self.mark()
        self.player.puppet_object(self.window, self.obj1)
        self.assertIsNone(self.window.puppet)
        self.assertTrue(self.said("You don't have permission to puppet 'Obj'", since),
                        self.texts_sent(since))
