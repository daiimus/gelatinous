"""A waking waits for a decant that is in progress (#4006).

The website builds a sleeve on a thread of its own, beside the game. The
new body is on the account's list from the moment it is made, while the
page is still setting it up and has yet to take it off the grid. Two
things on the game's thread read that list and act on it at once:

- a line typed into a character menu that is still open
  (`ended_because_the_sleeve_exists`), which ends the menu through
  `already_decanted` and wakes the player in the sleeve;
- a login (`Account.at_post_login`), which wakes the player in the
  account's sleeve.

Each could wake the player in a body the page was still building. The
page then took it off the grid under them, or removed it if its build
failed.

Both now run under the account's decant lock (`decanting`, #4002), which
the page holds for the whole of a submit: they wait for the page, and act
on what it left.

What is shown here:

- each of the three asks, and acts, with the lock held;
- each waits: with the lock held on another thread, as the page holds
  it, nothing is asked until that thread lets go. A control with nobody
  holding the lock shows the order is not an accident of the harness;
- a failure lets go of the lock.

Whether a lock is held is asked from another thread: the thread that
holds it would be given it again. The thread that stands in for the page
touches no database.
"""
import threading
from unittest import mock

from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from typeclasses.accounts import decant_lock, decanting
from typeclasses.characters import Character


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


class _Player(EvenniaTest):
    """`self.account2` is an ordinary player with one living sleeve,
    which is the state a page leaves the account in while it is still
    building that sleeve."""

    character_typeclass = Character

    #: How long the stand-in for the page holds the lock.
    BUILD = 0.3

    def setUp(self):
        super().setUp()
        self.player = self.account2
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.sleeve = create_object(Character, key="Ottilie Brandt I",
                                    location=None)
        self.player.characters.add(self.sleeve)
        self.assertEqual(list(self.player.active_sleeves), [self.sleeve])
        self.order = []
        self.puppet = mock.Mock(
            side_effect=lambda *a, **k: self.order.append("woken"))
        patcher = mock.patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.player, "msg")
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)

    def a_page_is_building(self):
        """A thread takes the account's decant lock, as the website's
        page does for the whole of a submit, holds it for `BUILD`
        seconds, notes that it is done, and lets go. Returns once the
        lock is held."""
        taken = threading.Event()

        def build():
            with decanting(self.player):
                taken.set()
                threading.Event().wait(self.BUILD)
                self.order.append("the page is done")

        page = threading.Thread(target=build)
        page.start()
        self.addCleanup(page.join)
        self.assertTrue(taken.wait(5), "harness: the page never held the lock")

    def a_menu(self):
        """An open character menu on the account, as far as
        `ended_because_the_sleeve_exists` looks at one."""
        menu = mock.Mock(spec=charcreate.CharCreateEvMenu)
        menu.caller = self.player
        self.player.ndb._evmenu = menu
        self.addCleanup(setattr, self.player.ndb, "_evmenu", None)
        return menu


class ALogin(_Player):

    def test_the_sleeves_are_read_with_the_lock_held(self):
        seen = []
        real = type(self.player)._sleeves_split

        def read(account):
            seen.append(held(decant_lock(account)))
            return real(account)

        with mock.patch.object(type(self.player), "_sleeves_split", read):
            self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(seen, [True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_the_player_is_woken_with_the_lock_held(self):
        seen = []
        self.puppet.side_effect = lambda *a, **k: seen.append(
            held(decant_lock(self.player)))
        session = mock.MagicMock()
        self.player.at_post_login(session=session)
        self.puppet.assert_called_once_with(session, self.sleeve)
        self.assertEqual(seen, [True])

    def test_it_waits_for_a_page_that_is_building(self):
        self.a_page_is_building()
        self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order, ["the page is done", "woken"])

    def test_control_with_no_page_building_it_wakes_at_once(self):
        self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order, ["woken"])

    def test_a_login_that_fails_lets_go_of_the_lock(self):
        self.puppet.side_effect = RuntimeError("the waking failed")
        with self.assertRaises(RuntimeError):
            self.player.at_post_login(session=mock.MagicMock())
        self.assertFalse(held(decant_lock(self.player)))

    def test_what_is_said_before_the_wait_is_still_said(self):
        """The connect line and the client's "logged in" note do not
        read the sleeves, and do not wait."""
        self.a_page_is_building()
        session = mock.MagicMock()
        announced = self.player._send_to_connect_channel
        announced.side_effect = lambda *a, **k: self.order.append("announced")
        self.player.at_post_login(session=session)
        self.assertEqual(self.order,
                         ["announced", "the page is done", "woken"])


class ALineTypedIntoAnOpenMenu(_Player):
    """`CharCreateEvMenu.parse_input` asks this of every line."""

    def setUp(self):
        super().setUp()
        self.menu = self.a_menu()

    def asked(self, answer):
        """Stand in for the question; note when it was asked and what
        the lock read."""
        seen = []

        def ask(caller):
            self.order.append("asked")
            seen.append(held(decant_lock(caller)))
            return answer

        patcher = mock.patch.object(charcreate, "_has_its_sleeve_already",
                                    side_effect=ask)
        patcher.start(); self.addCleanup(patcher.stop)
        return seen

    def test_the_question_is_asked_with_the_lock_held(self):
        seen = self.asked(False)
        self.assertFalse(charcreate.ended_because_the_sleeve_exists(self.menu))
        self.assertEqual(seen, [True])
        self.menu.goto.assert_not_called()
        self.assertFalse(held(decant_lock(self.player)))

    def test_the_menu_is_ended_with_the_lock_held(self):
        self.asked(True)
        seen = []
        self.menu.goto.side_effect = lambda *a, **k: seen.append(
            held(decant_lock(self.player)))
        charcreate.ended_because_the_sleeve_exists(self.menu)
        self.menu.goto.assert_called_once_with("already_decanted", "")
        self.assertEqual(seen, [True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_it_waits_for_a_page_that_is_building(self):
        self.asked(False)
        self.a_page_is_building()
        charcreate.ended_because_the_sleeve_exists(self.menu)
        self.assertEqual(self.order, ["the page is done", "asked"])

    def test_control_with_no_page_building_it_asks_at_once(self):
        self.asked(False)
        charcreate.ended_because_the_sleeve_exists(self.menu)
        self.assertEqual(self.order, ["asked"])

    def test_a_question_that_fails_lets_go_of_the_lock(self):
        with mock.patch.object(charcreate, "_has_its_sleeve_already",
                               side_effect=RuntimeError("it failed")):
            with self.assertRaises(RuntimeError):
                charcreate.ended_because_the_sleeve_exists(self.menu)
        self.assertFalse(held(decant_lock(self.player)))

    def test_control_a_menu_that_is_not_the_character_menu_takes_no_lock(self):
        seen = self.asked(True)
        self.assertFalse(
            charcreate.ended_because_the_sleeve_exists(mock.Mock()))
        self.assertEqual(seen, [])


class TheClosingStep(_Player):
    """`already_decanted`: reached from the question above, from the
    respawn pick, and from a decant whose last step failed."""

    def setUp(self):
        super().setUp()
        self.a_menu()

    def test_the_sleeve_is_picked_and_woken_with_the_lock_held(self):
        seen = []
        real = type(self.player).newest_sleeve

        def pick(account, living):
            seen.append(held(decant_lock(account)))
            return real(account, living)

        self.puppet.side_effect = lambda *a, **k: seen.append(
            held(decant_lock(self.player)))
        with mock.patch.object(type(self.player), "newest_sleeve", pick), \
                mock.patch.object(charcreate, "_menu_session",
                                  return_value=mock.Mock(puppet=None)):
            self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.assertEqual(seen, [True, True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_it_waits_for_a_page_that_is_building(self):
        self.a_page_is_building()
        with mock.patch.object(charcreate, "_menu_session",
                               return_value=mock.Mock(puppet=None)):
            charcreate.already_decanted(self.player, "")
        self.assertEqual(self.order, ["the page is done", "woken"])

    def test_control_with_no_page_building_it_wakes_at_once(self):
        with mock.patch.object(charcreate, "_menu_session",
                               return_value=mock.Mock(puppet=None)):
            charcreate.already_decanted(self.player, "")
        self.assertEqual(self.order, ["woken"])

    def test_it_reads_the_sleeves_after_the_wait(self):
        """What the page left is what is acted on: here the page's build
        failed and it removed the body, so there is nothing to wake."""
        taken = threading.Event()

        def build_and_fail():
            with decanting(self.player):
                taken.set()
                threading.Event().wait(self.BUILD)
                self.order.append("the page removed the body")

        page = threading.Thread(target=build_and_fail)
        real = type(self.player).newest_sleeve

        def pick(account, living):
            self.order.append("picked")
            return None if "the page removed the body" in self.order \
                else real(account, living)

        page.start()
        self.addCleanup(page.join)
        self.assertTrue(taken.wait(5))
        with mock.patch.object(type(self.player), "newest_sleeve", pick):
            self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.assertEqual(self.order, ["the page removed the body", "picked"])
        self.puppet.assert_not_called()

    def test_the_menu_still_finds_it_and_can_call_it(self):
        from inspect import getfullargspec, isfunction

        from evennia.utils.evmenu import EvMenu
        steps = EvMenu._parse_menudata(None, "commands.charcreate")
        step = steps["already_decanted"]
        self.assertIs(step, charcreate.already_decanted)
        self.assertTrue(isfunction(step))
        self.assertEqual(step.__name__, "already_decanted")
        spec = getfullargspec(step)
        self.assertEqual(spec.args, ["caller", "raw_string"])
        self.assertEqual(spec.varkw, "kwargs")
