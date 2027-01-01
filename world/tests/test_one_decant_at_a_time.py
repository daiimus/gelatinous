"""One decant at a time for an account (#4002).

An account may hold one living sleeve. Every door that makes one asks
whether the account already has one and then builds the body, and the
body is on the account's list only once it is built. The website answers
each request on a thread of its own, so two decants at the same moment
(a double click on the respawn page; a page and the character menu) were
both told "no", and both built.

Each account has a lock, taken with `decanting(account)`
(typeclasses/accounts.py). It is held by the website's page for the whole
of a submit, by the menu's three steps that decant, and by
`Character.create` beneath them all. The second of two decants waits for
the first and then asks.

What is shown here:

- the lock: one for each account, the holder may take it again, and a
  wait for it has an end;
- the call beneath every door runs Evennia's question and build under it,
  and two calls at once for one account make one body. The race is run
  on a stand-in for Evennia's `create` that asks, waits and then builds,
  as the real one does, and uses no database: a second thread cannot
  share a test's database. A control runs the same two calls on the
  stand-in with no lock, and gets two bodies;
- each door holds it: both paths of the website's page and the menu's
  three steps that decant;
- what the second of two submits reads, run one after the other (the
  second has waited for the first). The menu's own answer to a sleeve
  made elsewhere is in test_a_failed_decant_keeps_the_menu.

Whether a lock is held is asked from another thread: the thread that
holds it would be given it again.
"""
import re
import threading
import time
from inspect import getfullargspec, isfunction
from unittest import mock

from django.http import HttpResponseRedirect
from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object
from evennia.objects.objects import DefaultCharacter
from evennia.utils import create
from evennia.utils.evmenu import EvMenu
from evennia.utils.test_resources import EvenniaTest
from evennia.web.website.views.characters import (
    CharacterCreateView as EvenniaCharacterCreateView)

from commands import charcreate
from typeclasses import accounts
from typeclasses.accounts import decant_lock, decanting
from typeclasses.characters import Character
from web.website.views.characters import CharacterCreateView

STEPS = ("respawn_finalize_template", "respawn_flash_clone",
         "first_char_finalize")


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


class TheLock(EvenniaTest):

    def test_control_a_lock_nobody_took_is_not_held(self):
        self.assertFalse(held(decant_lock(self.account2)))

    def test_control_a_lock_that_is_taken_reads_as_held(self):
        with decanting(self.account2) as got:
            self.assertTrue(got)
            self.assertTrue(held(decant_lock(self.account2)))
        self.assertFalse(held(decant_lock(self.account2)))

    def test_an_account_is_given_the_same_lock_each_time(self):
        self.assertIs(decant_lock(self.account2), decant_lock(self.account2))

    def test_each_account_has_its_own(self):
        self.assertIsNot(decant_lock(self.account), decant_lock(self.account2))
        with decanting(self.account):
            self.assertTrue(held(decant_lock(self.account)))
            self.assertFalse(held(decant_lock(self.account2)))

    def test_the_thread_that_holds_it_may_take_it_again(self):
        """A door holds it across the call beneath, which takes it too."""
        with decanting(self.account2) as first:
            with decanting(self.account2) as second:
                self.assertEqual((first, second), (True, True))
                self.assertTrue(held(decant_lock(self.account2)))
            # Letting go once does not let go of the door's hold.
            self.assertTrue(held(decant_lock(self.account2)))
        self.assertFalse(held(decant_lock(self.account2)))

    def test_a_failure_inside_lets_go(self):
        with self.assertRaises(RuntimeError):
            with decanting(self.account2):
                raise RuntimeError("the build failed")
        self.assertFalse(held(decant_lock(self.account2)))

    def test_a_guest_account_has_one_too(self):
        """`Guest` is not built on the game's `Account`: the lock is
        found by the account's id, whatever its class."""
        guest = create.create_account(
            "a_guest", email=None, password="a-long-enough-password-1",
            typeclass="typeclasses.accounts.Guest")
        self.addCleanup(guest.delete)
        with decanting(guest) as got:
            self.assertTrue(got)
            self.assertTrue(held(decant_lock(guest)))
            self.assertFalse(held(decant_lock(self.account2)))


class TheWaitHasAnEnd(EvenniaTest):
    """The game's own thread is one of the threads that wait, and the
    game is stopped while it does. A holder that never lets go must not
    stop it for good."""

    def setUp(self):
        super().setUp()
        self.taken = threading.Event()
        self.let_go = threading.Event()
        self.holder = threading.Thread(target=self._hold)
        # A wait that ran out is remembered for the account's id, and
        # test accounts share ids from one test to the next.
        accounts._DECANT_STUCK_UNTIL.clear()
        self.addCleanup(accounts._DECANT_STUCK_UNTIL.clear)

    def _hold(self):
        with decanting(self.account2):
            self.taken.set()
            self.let_go.wait(30)

    def stuck_holder(self):
        self.holder.start()
        self.assertTrue(self.taken.wait(5), "harness: the holder never held")
        self.addCleanup(self.holder.join)
        self.addCleanup(self.let_go.set)

    def test_a_waiter_goes_on_without_the_lock_and_says_so(self):
        self.stuck_holder()
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.2), \
                mock.patch.object(accounts.logger, "log_err") as logged:
            started = time.monotonic()
            with decanting(self.account2) as got:
                waited = time.monotonic() - started
                self.assertFalse(got)
        self.assertGreaterEqual(waited, 0.2)
        self.assertLess(waited, 3)
        self.assertEqual(logged.call_count, 1)
        self.assertIn(f"#{self.account2.id}", logged.call_args.args[0])
        # The waiter never held it, and did not let go of the holder's.
        self.assertTrue(held(decant_lock(self.account2)))
        self.let_go.set()
        self.holder.join()
        self.assertFalse(held(decant_lock(self.account2)))

    def test_control_a_lock_that_is_free_is_given_at_once_and_nothing_is_logged(self):
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.2), \
                mock.patch.object(accounts.logger, "log_err") as logged:
            started = time.monotonic()
            with decanting(self.account2) as got:
                waited = time.monotonic() - started
                self.assertTrue(got)
        self.assertLess(waited, 0.2)
        self.assertEqual(logged.call_count, 0)

    def test_a_holder_that_lets_go_in_time_is_waited_for(self):
        self.stuck_holder()
        threading.Timer(0.2, self.let_go.set).start()
        with mock.patch.object(accounts.logger, "log_err") as logged:
            with decanting(self.account2) as got:
                self.assertTrue(got)
        self.assertEqual(logged.call_count, 0)

    def test_once_a_wait_has_run_out_the_lock_is_not_waited_for_again(self):
        """One login, or one line typed, asks for the lock several
        times: inside one another, and one after another. A stuck holder
        costs one wait, not one for each asking (#4006)."""
        self.stuck_holder()
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.3), \
                mock.patch.object(accounts.logger, "log_err") as logged:
            with decanting(self.account2) as first:
                started = time.monotonic()
                with decanting(self.account2) as inside:
                    pass
                inside_took = time.monotonic() - started
            started = time.monotonic()
            with decanting(self.account2) as after:
                pass
            after_took = time.monotonic() - started
        self.assertEqual((first, inside, after), (False, False, False))
        self.assertLess(inside_took, 0.15)
        self.assertLess(after_took, 0.15)
        self.assertEqual(logged.call_count, 1)
        # Nobody but the holder has the lock, and it still has it.
        self.assertTrue(held(decant_lock(self.account2)))

    def test_control_without_that_rule_each_asking_would_wait(self):
        """With no time to wait out, the second asking waits its own
        full wait: what the rule saves."""
        self.stuck_holder()
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.3), \
                mock.patch.object(accounts, "DECANT_LOCK_RETRY", 0), \
                mock.patch.object(accounts.logger, "log_err") as logged:
            with decanting(self.account2):
                pass
            started = time.monotonic()
            with decanting(self.account2) as second:
                pass
            took = time.monotonic() - started
        self.assertFalse(second)
        self.assertGreaterEqual(took, 0.3)
        self.assertEqual(logged.call_count, 2)

    def test_the_lock_is_taken_again_as_soon_as_it_is_free(self):
        """Not waited for is not the same as not used."""
        self.stuck_holder()
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.2), \
                mock.patch.object(accounts.logger, "log_err"):
            with decanting(self.account2) as first:
                pass
            self.assertIn(self.account2.id, accounts._DECANT_STUCK_UNTIL)
            self.let_go.set()
            self.holder.join()
            with decanting(self.account2) as second:
                self.assertTrue(held(decant_lock(self.account2)))
        self.assertEqual((first, second), (False, True))
        # And the next holder is waited for again.
        self.assertNotIn(self.account2.id, accounts._DECANT_STUCK_UNTIL)

    def test_another_accounts_lock_is_still_waited_for(self):
        self.stuck_holder()
        with mock.patch.object(accounts, "DECANT_LOCK_WAIT", 0.2), \
                mock.patch.object(accounts.logger, "log_err"):
            with decanting(self.account2):
                pass
        self.assertNotIn(self.account.id, accounts._DECANT_STUCK_UNTIL)
        with decanting(self.account) as got:
            self.assertTrue(got)

    def test_the_longest_wait_is_seconds(self):
        """Long enough for any decant, short enough that a stuck holder
        is a pause and not an outage."""
        self.assertGreaterEqual(accounts.DECANT_LOCK_WAIT, 1)
        self.assertLessEqual(accounts.DECANT_LOCK_WAIT, 5)
        # Not waited for again for a good deal longer than one wait.
        self.assertGreaterEqual(accounts.DECANT_LOCK_RETRY,
                                5 * accounts.DECANT_LOCK_WAIT)


def evennias_create(stand_in):
    """Put *stand_in* where `Character.create` finds Evennia's `create`."""
    return mock.patch.object(DefaultCharacter, "create",
                             classmethod(stand_in))


class TheCallBeneathEveryDoor(EvenniaTest):

    def test_evennias_question_and_build_run_under_the_lock(self):
        seen = []

        def stand_in(cls, key, account=None, **kwargs):
            seen.append(held(decant_lock(account)))
            return "made", []

        with evennias_create(stand_in):
            result = Character.create("Ottilie Brandt I",
                                      account=self.account2)
        self.assertEqual(result, ("made", []))
        self.assertEqual(seen, [True])
        self.assertFalse(held(decant_lock(self.account2)))

    def test_what_it_was_asked_is_handed_on(self):
        handed = []

        def stand_in(cls, key, account=None, caller=None, method="create",
                     **kwargs):
            handed.append((cls, key, account, caller, method, kwargs))
            return "made", []

        with evennias_create(stand_in):
            Character.create("Ottilie Brandt I", account=self.account2,
                             caller=self.char2, method="menu",
                             location=self.room1)
        self.assertEqual(handed, [(Character, "Ottilie Brandt I",
                                   self.account2, self.char2, "menu",
                                   {"location": self.room1})])

    def test_a_failure_lets_go_of_the_lock(self):
        def stand_in(cls, key, account=None, **kwargs):
            raise RuntimeError("the build failed")

        with evennias_create(stand_in):
            with self.assertRaises(RuntimeError):
                Character.create("Ottilie Brandt I", account=self.account2)
        self.assertFalse(held(decant_lock(self.account2)))

    def test_a_character_for_no_account_takes_no_lock(self):
        called = []

        def stand_in(cls, key, account=None, **kwargs):
            called.append(account)
            return "made", []

        with evennias_create(stand_in):
            self.assertEqual(Character.create("Nobody's"), ("made", []))
        self.assertEqual(called, [None])

    def test_a_guests_character_is_made_under_the_guests_lock(self):
        guest = create.create_account(
            "a_guest", email=None, password="a-long-enough-password-1",
            typeclass="typeclasses.accounts.Guest")
        self.addCleanup(guest.delete)
        seen = []

        def stand_in(cls, key, account=None, **kwargs):
            seen.append(held(decant_lock(account)))
            return "made", []

        with evennias_create(stand_in):
            self.assertEqual(Character.create("A Guest", account=guest),
                             ("made", []))
        self.assertEqual(seen, [True])

    def test_the_real_call_still_makes_a_sleeve(self):
        """Control: with nothing standing in, a sleeve is made and is on
        the account's list, and a second is refused."""
        for body in list(self.account2.characters):
            self.account2.characters.remove(body)
        with override_settings(MAX_NR_CHARACTERS=1):
            made, errors = Character.create(
                "Ottilie Brandt I", account=self.account2,
                location=self.room1, home=self.room1)
            self.assertEqual(errors, [])
            self.assertIn(made, self.account2.characters)
            again, errors = Character.create(
                "Ilse Brandt I", account=self.account2,
                location=self.room1, home=self.room1)
        self.assertIsNone(again)
        self.assertEqual(errors,
                         ["You may only have a maximum of 1 character."])
        self.assertFalse(held(decant_lock(self.account2)))


class TwoAtOnce(EvenniaTest):
    """Two calls at the same moment for one account.

    The stand-in does what Evennia's `create` does, in the same order:
    it asks whether a body is on the list, takes its time building, and
    only then puts the body on the list. It touches no database.
    """

    #: How long the stand-in takes to build. The second call starts well
    #: inside it.
    BUILD = 0.3

    def setUp(self):
        super().setUp()
        self.on_the_list = []

    def stand_in(self, cls, key, account=None, **kwargs):
        if self.on_the_list:
            return None, ["You may only have a maximum of 1 character."]
        time.sleep(self.BUILD)
        self.on_the_list.append(key)
        return key, []

    def both(self, call, *accounts_):
        """Run *call* for two names at once; what each was answered."""
        answers = {}

        def run(key, account):
            answers[key] = call(key, account)

        accounts_ = accounts_ or (self.account2, self.account2)
        threads = [threading.Thread(target=run, args=(key, account))
                   for key, account in zip(("one", "two"), accounts_)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return answers

    def test_control_with_no_lock_the_stand_in_makes_two(self):
        """The fault: both ask before either body is on the list."""
        answers = self.both(
            lambda key, account: self.stand_in(Character, key, account))
        self.assertEqual(sorted(self.on_the_list), ["one", "two"])
        self.assertEqual(answers, {"one": ("one", []), "two": ("two", [])})

    def test_under_the_lock_one_is_made_and_the_other_is_refused(self):
        me = self

        def stand_in(cls, key, account=None, **kwargs):
            return me.stand_in(cls, key, account, **kwargs)

        with evennias_create(stand_in):
            answers = self.both(
                lambda key, account: Character.create(key, account=account))
        self.assertEqual(len(self.on_the_list), 1)
        made = self.on_the_list[0]
        refused = "two" if made == "one" else "one"
        self.assertEqual(answers[made], (made, []))
        self.assertEqual(
            answers[refused],
            (None, ["You may only have a maximum of 1 character."]))

    def test_two_accounts_do_not_wait_on_each_other(self):
        """Each stand-in keeps its own list here, as each account has its
        own: both are made, and side by side, not one after the other."""
        lists = {self.account.id: [], self.account2.id: []}
        building = []
        side_by_side = []

        def stand_in(cls, key, account=None, **kwargs):
            if lists[account.id]:
                return None, ["refused"]
            building.append(key)
            time.sleep(self.BUILD)
            side_by_side.append(len(building))
            lists[account.id].append(key)
            return key, []

        with evennias_create(stand_in):
            answers = self.both(
                lambda key, account: Character.create(key, account=account),
                self.account, self.account2)
        self.assertEqual(answers, {"one": ("one", []), "two": ("two", [])})
        # Each saw the other already building when its own build ended.
        self.assertEqual(side_by_side, [2, 2])


FIRST_CHARACTER = {
    'first_name': "Ottilie", 'last_name': "Brandt", 'sex': 'female',
    'height': 'average', 'build': 'average', 'grit': 75, 'resonance': 75,
    'intellect': 75, 'motorics': 75, 'desc': "",
}


@override_settings(MAX_NR_CHARACTERS=1)
class _Page(EvenniaTest):
    """The Decant Sleeve page for an ordinary player with no sleeve,
    through the game's real URL configuration."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        for body in list(self.account2.characters):
            self.account2.characters.remove(body)
        self.client = Client()
        self.client.force_login(self.account2)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def said_since(self, earlier, response):
        """What *response* added. A message stays queued until a page
        shows it, and a redirect shows none, so the second answer still
        carries the first's."""
        before = self.said(earlier)
        after = self.said(response)
        self.assertEqual(after[:len(before)], before)
        return after[len(before):]

    def living(self):
        return [c.key for c in self.account2.active_sleeves]


class TheWebsite(_Page):

    def setUp(self):
        super().setUp()
        self.seen = []

    def probe(self, *args, **kwargs):
        self.seen.append(held(decant_lock(self.account2)))
        return HttpResponseRedirect(reverse('character-manage'))

    def test_a_respawn_card_is_acted_on_under_the_lock(self):
        with mock.patch.object(CharacterCreateView,
                               "handle_respawn_submission",
                               side_effect=self.probe) as door:
            self.client.post(self.url, {'sleeve_choice': 'template_0'})
        self.assertEqual(door.call_count, 1)
        self.assertEqual(self.seen, [True])
        self.assertFalse(held(decant_lock(self.account2)))

    def test_the_first_character_form_is_acted_on_under_the_lock(self):
        """The form's own checks and its build are Evennia's `post` and
        the `form_valid` it calls: all of it runs under the lock."""
        with mock.patch.object(EvenniaCharacterCreateView, "post",
                               side_effect=self.probe) as door:
            self.client.post(self.url, {'first_name': "Ottilie"})
        self.assertEqual(door.call_count, 1)
        self.assertEqual(self.seen, [True])
        self.assertFalse(held(decant_lock(self.account2)))

    def test_the_stale_form_answer_is_given_under_the_lock_too(self):
        """Whether a respawn is owed is part of the question."""
        def owed():
            self.seen.append(held(decant_lock(self.account2)))
            return True

        with mock.patch.object(type(self.account2), "respawn_owed",
                               side_effect=owed):
            response = self.client.post(self.url, {'first_name': "Ottilie"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.seen, [True])

    def test_a_submit_that_fails_lets_go_of_the_lock(self):
        with mock.patch.object(CharacterCreateView,
                               "handle_respawn_submission",
                               side_effect=RuntimeError("it failed")):
            # Django logs a request that raised; kept off the run's output.
            with self.assertLogs("django.request", level="ERROR"):
                with self.assertRaises(RuntimeError):
                    self.client.post(self.url,
                                     {'sleeve_choice': 'template_0'})
        self.assertFalse(held(decant_lock(self.account2)))

    def test_nobody_logged_in_is_sent_to_log_in(self):
        """They have no account, so no lock: the page asks them to log
        in before `post` is reached."""
        response = Client().post(self.url, {'sleeve_choice': 'template_0'})
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])


class WhatTheSecondOfTwoSubmitsReads(_Page):
    """Run one after the other: under the lock the second has waited for
    the first to finish, so this is the order the two are answered in."""

    MADE = ("Character 'Ottilie Brandt I' decanted successfully! GRIM: "
            "Grit 75, Resonance 75, Intellect 75, Motorics 75")

    def test_control_the_first_of_two_first_character_forms_makes_the_sleeve(self):
        response = self.client.post(self.url, FIRST_CHARACTER)
        self.assertEqual(self.said(response)[:1], [self.MADE])
        self.assertEqual(self.living(), ["Ottilie Brandt I"])
        self.assertFalse(held(decant_lock(self.account2)))

    def test_the_same_first_character_form_sent_twice(self):
        """Their own new sleeve has the name. Whether they have a sleeve
        is asked before the form checks the name (#4008)."""
        first = self.client.post(self.url, FIRST_CHARACTER)
        self.assertEqual(self.said(first), [self.MADE])
        response = self.client.post(self.url, FIRST_CHARACTER)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse('character-manage'))
        self.assertEqual(
            self.said_since(first, response),
            ["A sleeve has already been decanted for you: "
             "Ottilie Brandt I."])
        self.assertEqual(self.living(), ["Ottilie Brandt I"])

    def test_a_first_character_form_with_another_name_sent_second(self):
        first = self.client.post(self.url, FIRST_CHARACTER)
        response = self.client.post(
            self.url, dict(FIRST_CHARACTER, first_name="Ilse"))
        self.assertEqual(response["Location"], reverse('character-manage'))
        self.assertEqual(
            self.said_since(first, response),
            ["A sleeve has already been decanted for you: "
             "Ottilie Brandt I."])
        self.assertEqual(self.living(), ["Ottilie Brandt I"])

    def test_the_same_respawn_card_sent_twice(self):
        old = create_object("typeclasses.characters.Character",
                            key="Jorge Jackson I", location=self.room1)
        self.account2.characters.add(old)
        old.archive_character(reason="death")
        page = self.client.get(self.url)
        address = self.url + re.search(
            r'<form method="post" action="(\?[^"]*)">',
            page.content.decode()).group(1)
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            first = self.client.post(address, {'sleeve_choice': 'template_0'})
            second = self.client.post(address, {'sleeve_choice': 'template_0'})
        self.assertEqual(len(self.living()), 1)
        name = self.living()[0]
        self.assertTrue(self.said(first)[0].startswith(
            f"Character '{name}' decanted successfully!"), self.said(first))
        self.assertEqual(
            self.said_since(first, second),
            [f"A sleeve has already been decanted for you: {name}."])
        self.assertEqual(second["Location"], reverse('character-manage'))


class TheMenu(EvenniaTest):
    """The menu's three steps that decant. Each asks whether the account
    has its sleeve already and then builds: the question is asked under
    the lock, so a submit on the website cannot land between the two."""

    TEMPLATE = {'first_name': "Ottilie", 'last_name': "Brandt",
                'sex': 'female', 'grit': 75, 'resonance': 75,
                'intellect': 75, 'motorics': 75}

    def setUp(self):
        super().setUp()
        self.account2.ndb.charcreate_data = {
            'selected_template': dict(self.TEMPLATE),
            'first_name': "Ottilie", 'last_name': "Brandt"}
        self.account2.ndb.charcreate_old_character = self.char2
        self.addCleanup(charcreate._cleanup_charcreate_ndb, self.account2)

    def test_each_step_asks_under_the_lock(self):
        """Each is run for an account that is answered "it has its
        sleeve", and so builds nothing."""
        for name in STEPS:
            with self.subTest(step=name):
                seen = []

                def asked(caller):
                    seen.append(held(decant_lock(caller)))
                    return True

                with mock.patch.object(charcreate, "_has_its_sleeve_already",
                                       side_effect=asked), \
                        mock.patch.object(charcreate, "already_decanted",
                                          return_value=None) as ended:
                    self.assertIsNone(
                        getattr(charcreate, name)(self.account2, ""))
                self.assertEqual(ended.call_count, 1)
                self.assertEqual(seen, [True])
                self.assertFalse(held(decant_lock(self.account2)))

    def test_each_step_that_fails_lets_go_of_the_lock(self):
        for name in STEPS:
            with self.subTest(step=name):
                with mock.patch.object(
                        charcreate, "_has_its_sleeve_already",
                        side_effect=RuntimeError("it failed")):
                    with self.assertRaises(RuntimeError):
                        getattr(charcreate, name)(self.account2, "")
                self.assertFalse(held(decant_lock(self.account2)))

    def test_the_menu_finds_each_step_and_can_call_it(self):
        """EvMenu takes its steps from the module by name
        (`_parse_menudata`) and reads how many arguments each takes
        before it calls one (`_safe_call`)."""
        steps = EvMenu._parse_menudata(None, "commands.charcreate")
        for name in STEPS:
            with self.subTest(step=name):
                self.assertIs(steps[name], getattr(charcreate, name))
                self.assertTrue(isfunction(steps[name]))
                self.assertEqual(steps[name].__name__, name)
                spec = getfullargspec(steps[name])
                self.assertEqual(spec.args, ["caller", "raw_string"])
                self.assertEqual(spec.varkw, "kwargs")
