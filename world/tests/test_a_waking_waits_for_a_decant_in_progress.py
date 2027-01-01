"""A waking waits for a decant that is in progress (#4006).

The website builds a sleeve on a thread of its own, beside the game. The
new body is on the account's list from the moment it is made, while the
page is still setting it up and has yet to take it off the grid. Four
things on the game's thread read that list, or act on a body found on
it, at once:

- a line typed into a character menu that is still open
  (`ended_because_the_sleeve_exists`), which ends the menu through
  `already_decanted` and wakes the player in the sleeve;
- the respawn pick (`_respawn_process_choice`), which leads to the same
  closing step;
- a login (`Account.at_post_login`), which wakes the player in the
  account's sleeve;
- any waking at all (`Account.puppet_object`), which stock `ic` reaches
  without passing the others.

Each could put the player in a body the page was still building. The
page then took it off the grid under them, or removed it if its build
failed.

All of them now run under the account's decant lock (`decanting`,
#4002), which the page holds for the whole of a submit: they wait for the
page, and act on what it left.

What is shown here, for each of them:

- it asks, and acts, with the lock held;
- it waits: with the lock held on another thread, as the page holds it,
  nothing is asked until that thread lets go. A control with nobody
  holding the lock shows the order is not an accident of the harness;
- it acts on what is there after the wait: the wait is stood in for by
  something that removes the sleeve, as a page does whose build fails,
  and the door finds no sleeve;
- a failure lets go of the lock.

Whether a lock is held is asked from another thread: the thread that
holds it would be given it again. The thread that stands in for the page
touches no database.
"""
import contextlib
import threading
from inspect import getfullargspec, isfunction
from unittest import mock

from evennia import create_object
from evennia.accounts.accounts import DefaultAccount
from evennia.utils.evmenu import EvMenu
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from typeclasses import accounts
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

    #: How long the stand-in for the page goes on holding the lock once
    #: the test has said it is about to knock on a door.
    BUILD = 0.3

    def setUp(self):
        super().setUp()
        self.player = self.account2
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.sleeve = create_object(Character, key="Ottilie Brandt I",
                                    location=None)
        self.sleeve.db.prelogout_location = self.room1
        self.sleeve.locks.add(
            f"puppet:id({self.sleeve.id}) or pid({self.player.id})")
        self.player.characters.add(self.sleeve)
        self.assertEqual(list(self.player.active_sleeves), [self.sleeve])
        self.order = []
        self.knocking = threading.Event()
        self.addCleanup(accounts._DECANT_STUCK_UNTIL.clear)
        patcher = mock.patch.object(self.player, "msg")
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.player, "_send_to_connect_channel")
        self.announced = patcher.start(); self.addCleanup(patcher.stop)

    def a_page_is_building(self, until=None):
        """A thread takes the account's decant lock, as the website's
        page does for the whole of a submit. It holds it until the test
        says it is knocking on a door (`self.knock()`) and for `BUILD`
        seconds more, or until *until* is set; then it notes that it is
        done and lets go. Returns once the lock is held."""
        taken = threading.Event()

        def build():
            with decanting(self.player):
                taken.set()
                if until is not None:
                    until.wait(10)
                else:
                    self.knocking.wait(10)
                    threading.Event().wait(self.BUILD)
                self.order.append("the page is done")

        page = threading.Thread(target=build)
        page.start()
        self.addCleanup(page.join)
        self.addCleanup(self.knocking.set)
        self.assertTrue(taken.wait(5), "harness: the page never held the lock")

    def knock(self):
        """Say that a door is about to be knocked on."""
        self.knocking.set()

    def the_sleeve_goes_while_waiting(self, module):
        """Stand in for the wait in *module*: by the time the lock is
        given, the page's build has failed and it has removed the body.
        (The real page does that on a thread of its own; a test's
        database cannot be shared with one.)"""
        @contextlib.contextmanager
        def waited(account):
            if self.sleeve.pk:
                self.order.append("the page removed the body")
                account.characters.remove(self.sleeve)
                self.sleeve.delete()
            yield True

        patcher = mock.patch.object(module, "decanting", waited)
        patcher.start(); self.addCleanup(patcher.stop)

    def a_menu(self):
        """An open character menu on the account, as far as
        `ended_because_the_sleeve_exists` looks at one."""
        menu = mock.Mock(spec=charcreate.CharCreateEvMenu)
        menu.caller = self.player
        self.player.ndb._evmenu = menu
        self.addCleanup(setattr, self.player.ndb, "_evmenu", None)
        return menu


class _WokenByAStandIn(_Player):
    """`puppet_object` is stood in for, so "woken" is the call it was
    given."""

    def setUp(self):
        super().setUp()
        self.puppet = mock.Mock(
            side_effect=lambda *a, **k: self.order.append("woken"))
        patcher = mock.patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)


class ALogin(_WokenByAStandIn):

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
        self.knock()
        self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order, ["the page is done", "woken"])

    def test_control_with_no_page_building_it_wakes_at_once(self):
        self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order, ["woken"])

    def test_it_acts_on_what_is_there_after_the_wait(self):
        """The page's build failed: there is no sleeve, so the login
        opens the character menu and wakes nobody."""
        self.the_sleeve_goes_while_waiting(accounts)
        with mock.patch(
                "commands.charcreate.start_character_creation") as menu:
            self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order, ["the page removed the body"])
        self.assertEqual(menu.call_count, 1)
        self.puppet.assert_not_called()

    def test_a_login_that_fails_lets_go_of_the_lock(self):
        self.puppet.side_effect = RuntimeError("the waking failed")
        with self.assertRaises(RuntimeError):
            self.player.at_post_login(session=mock.MagicMock())
        self.assertFalse(held(decant_lock(self.player)))

    def test_what_is_said_before_the_wait_is_still_said(self):
        """The connect line and the client's "logged in" note do not
        read the sleeves, and do not wait: the page here goes on
        building until the line has been announced."""
        said = threading.Event()
        self.a_page_is_building(until=said)

        def announce(*args, **kwargs):
            self.order.append("announced")
            said.set()

        self.announced.side_effect = announce
        self.player.at_post_login(session=mock.MagicMock())
        self.assertEqual(self.order,
                         ["announced", "the page is done", "woken"])


class _AtAMenu(_WokenByAStandIn):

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


class ALineTypedIntoAnOpenMenu(_AtAMenu):
    """`CharCreateEvMenu.parse_input` asks this of every line."""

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
        self.knock()
        charcreate.ended_because_the_sleeve_exists(self.menu)
        self.assertEqual(self.order, ["the page is done", "asked"])

    def test_control_with_no_page_building_it_asks_at_once(self):
        self.asked(False)
        charcreate.ended_because_the_sleeve_exists(self.menu)
        self.assertEqual(self.order, ["asked"])

    def test_it_asks_about_what_is_there_after_the_wait(self):
        """The real question, of an account whose sleeve the page
        removed: the menu is not ended."""
        self.the_sleeve_goes_while_waiting(charcreate)
        self.assertFalse(charcreate.ended_because_the_sleeve_exists(self.menu))
        self.assertEqual(self.order, ["the page removed the body"])
        self.menu.goto.assert_not_called()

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


class TheRespawnPick(_AtAMenu):
    """`_respawn_process_choice`: a number typed at the respawn choice."""

    def test_the_question_is_asked_with_the_lock_held(self):
        seen = self.asked(True)
        self.assertEqual(charcreate._respawn_process_choice(self.player, "1"),
                         "already_decanted")
        self.assertEqual(seen, [True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_it_waits_for_a_page_that_is_building(self):
        self.asked(True)
        self.a_page_is_building()
        self.knock()
        charcreate._respawn_process_choice(self.player, "1")
        self.assertEqual(self.order, ["the page is done", "asked"])

    def test_control_with_no_page_building_it_asks_at_once(self):
        self.asked(True)
        charcreate._respawn_process_choice(self.player, "1")
        self.assertEqual(self.order, ["asked"])

    def test_it_asks_about_what_is_there_after_the_wait(self):
        """The page's build failed: the pick is taken as a pick, and is
        not sent to the closing step, which would have found no sleeve
        and closed the menu on a player still owed a respawn."""
        self.the_sleeve_goes_while_waiting(charcreate)
        self.assertEqual(
            charcreate._respawn_process_choice(self.player, "1"),
            ("respawn_confirm_template", {"template_idx": 0}))
        self.assertEqual(self.order, ["the page removed the body"])

    def test_a_question_that_fails_lets_go_of_the_lock(self):
        with mock.patch.object(charcreate, "_has_its_sleeve_already",
                               side_effect=RuntimeError("it failed")):
            with self.assertRaises(RuntimeError):
                charcreate._respawn_process_choice(self.player, "1")
        self.assertFalse(held(decant_lock(self.player)))


class TheClosingStep(_AtAMenu):
    """`already_decanted`: reached from the two questions above, and from
    a decant whose last step failed."""

    def closes(self):
        with mock.patch.object(charcreate, "_menu_session",
                               return_value=mock.Mock(puppet=None)):
            return charcreate.already_decanted(self.player, "")

    def test_the_sleeve_is_picked_and_woken_with_the_lock_held(self):
        seen = []
        real = type(self.player).newest_sleeve

        def pick(account, living):
            seen.append(held(decant_lock(account)))
            return real(account, living)

        self.puppet.side_effect = lambda *a, **k: seen.append(
            held(decant_lock(self.player)))
        with mock.patch.object(type(self.player), "newest_sleeve", pick):
            self.assertIsNone(self.closes())
        self.assertEqual(seen, [True, True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_it_waits_for_a_page_that_is_building(self):
        self.a_page_is_building()
        self.knock()
        self.closes()
        self.assertEqual(self.order, ["the page is done", "woken"])

    def test_control_with_no_page_building_it_wakes_at_once(self):
        self.closes()
        self.assertEqual(self.order, ["woken"])

    def test_it_reads_the_sleeves_after_the_wait(self):
        """The page removed the body: there is nothing to wake, and
        nobody is woken. (The menu then closes; see the step's own
        docstring for what that does.)"""
        self.the_sleeve_goes_while_waiting(charcreate)
        self.assertIsNone(self.closes())
        self.assertEqual(self.order, ["the page removed the body"])
        self.puppet.assert_not_called()

    def test_the_menu_still_finds_it_and_can_call_it(self):
        steps = EvMenu._parse_menudata(None, "commands.charcreate")
        step = steps["already_decanted"]
        self.assertIs(step, charcreate.already_decanted)
        self.assertTrue(isfunction(step))
        self.assertEqual(step.__name__, "already_decanted")
        spec = getfullargspec(step)
        self.assertEqual(spec.args, ["caller", "raw_string"])
        self.assertEqual(spec.varkw, "kwargs")


class AnyWaking(_Player):
    """`Account.puppet_object` itself: what stock `ic` calls, passing
    none of the doors above. Evennia's own `puppet_object` is stood in
    for, so "woken" is the call it was given."""

    def setUp(self):
        super().setUp()
        # Not `self.window`: that is `EvenniaTest`'s own, and its
        # tearDown removes it by that name.
        self.window = mock.Mock(puppet=None)
        self.seen = []

        def evennias(account, session, obj):
            self.order.append("woken")
            self.seen.append(held(decant_lock(account)))

        patcher = mock.patch.object(DefaultAccount, "puppet_object", evennias)
        patcher.start(); self.addCleanup(patcher.stop)

    def test_evennias_waking_runs_with_the_lock_held(self):
        self.player.puppet_object(self.window, self.sleeve)
        self.assertEqual(self.seen, [True])
        self.assertFalse(held(decant_lock(self.player)))

    def test_it_waits_for_a_page_that_is_building(self):
        self.a_page_is_building()
        self.knock()
        self.player.puppet_object(self.window, self.sleeve)
        self.assertEqual(self.order, ["the page is done", "woken"])

    def test_control_with_no_page_building_it_wakes_at_once(self):
        self.player.puppet_object(self.window, self.sleeve)
        self.assertEqual(self.order, ["woken"])

    def test_a_body_that_is_not_a_sleeve_of_its_own_waits_on_its_own_lock_only(self):
        """Staff stepping into an NPC take their own lock, which nobody
        holds: another account's page does not hold them up."""
        self.a_page_is_building()               # the player's page
        staff = self.account
        staff.puppet_object(self.window, self.sleeve)
        self.assertEqual(self.order, ["woken"])
        self.knock()

    def test_a_waking_that_fails_lets_go_of_the_lock(self):
        with mock.patch.object(DefaultAccount, "puppet_object",
                               side_effect=RuntimeError("it failed")):
            with self.assertRaises(RuntimeError):
                self.player.puppet_object(self.window, self.sleeve)
        self.assertFalse(held(decant_lock(self.player)))
