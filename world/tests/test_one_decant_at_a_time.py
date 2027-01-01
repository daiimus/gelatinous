"""One decant at a time for an account (#4002).

An account may hold one living sleeve. Every door that makes one asks
whether the account already has one and then builds the body, and the
body is on the account's list only once it is built. The website answers
each request on a thread of its own, so two decants at the same moment
(a double click on the respawn page; a page and the character menu) were
both told "no", and both built.

Each account has a lock (`Account.decant_lock`). It is held by each door
around its question and its build, and by `Character.create` beneath them
all. The second of two decants waits for the first and then reads what a
late one reads.

What is shown here:

- the lock itself: one for each account, and the holder may take it again;
- the call beneath every door runs Evennia's question and build under it,
  and two calls at once for one account make one body. The race is run
  on a stand-in for Evennia's `create` that asks, waits and then builds,
  as the real one does, and uses no database: a second thread cannot
  share a test's database. A control runs the same two calls on the
  stand-in with no lock, and gets two bodies;
- each door holds it: both paths of the website's page and the menu's
  three steps that decant.

Whether a lock is held is asked from another thread: the thread that
holds it would be given it again.
"""
import threading
import time
from unittest import mock

from django.http import HttpResponseRedirect
from django.test import Client, override_settings
from django.urls import reverse
from evennia.objects.objects import DefaultCharacter
from evennia.utils.test_resources import EvenniaTest
from evennia.web.website.views.characters import (
    CharacterCreateView as EvenniaCharacterCreateView)

from commands import charcreate
from typeclasses.characters import Character
from web.website.views.characters import CharacterCreateView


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
        self.assertFalse(held(self.account2.decant_lock))

    def test_control_a_lock_that_is_taken_reads_as_held(self):
        with self.account2.decant_lock:
            self.assertTrue(held(self.account2.decant_lock))
        self.assertFalse(held(self.account2.decant_lock))

    def test_an_account_is_given_the_same_lock_each_time(self):
        self.assertIs(self.account2.decant_lock, self.account2.decant_lock)

    def test_each_account_has_its_own(self):
        self.assertIsNot(self.account.decant_lock, self.account2.decant_lock)
        with self.account.decant_lock:
            self.assertTrue(held(self.account.decant_lock))
            self.assertFalse(held(self.account2.decant_lock))

    def test_the_thread_that_holds_it_may_take_it_again(self):
        """A door holds it across the call beneath, which takes it too."""
        with self.account2.decant_lock:
            self.assertTrue(
                self.account2.decant_lock.acquire(blocking=False))
            self.account2.decant_lock.release()
            self.assertTrue(held(self.account2.decant_lock))
        self.assertFalse(held(self.account2.decant_lock))


def evennias_create(stand_in):
    """Put *stand_in* where `Character.create` finds Evennia's `create`."""
    return mock.patch.object(DefaultCharacter, "create",
                             classmethod(stand_in))


class TheCallBeneathEveryDoor(EvenniaTest):

    def test_evennias_question_and_build_run_under_the_lock(self):
        seen = []

        def stand_in(cls, key, account=None, **kwargs):
            seen.append(held(account.decant_lock))
            return "made", []

        with evennias_create(stand_in):
            result = Character.create("Ottilie Brandt I",
                                      account=self.account2)
        self.assertEqual(result, ("made", []))
        self.assertEqual(seen, [True])
        self.assertFalse(held(self.account2.decant_lock))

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
        self.assertFalse(held(self.account2.decant_lock))

    def test_a_character_for_no_account_takes_no_lock(self):
        called = []

        def stand_in(cls, key, account=None, **kwargs):
            called.append(account)
            return "made", []

        with evennias_create(stand_in):
            self.assertEqual(Character.create("Nobody's"), ("made", []))
        self.assertEqual(called, [None])

    def test_the_real_call_still_makes_a_sleeve(self):
        """Control: with nothing standing in, a sleeve is made and is on
        the account's list."""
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
        self.assertFalse(held(self.account2.decant_lock))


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

    def both(self, call, *accounts):
        """Run *call* for two names at once; what each was answered."""
        answers = {}

        def run(key, account):
            answers[key] = call(key, account)

        accounts = accounts or (self.account2, self.account2)
        threads = [threading.Thread(target=run, args=(key, account))
                   for key, account in zip(("one", "two"), accounts)]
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


@override_settings(MAX_NR_CHARACTERS=1)
class TheWebsite(EvenniaTest):
    """Both paths of the Decant Sleeve page, through the game's real URL
    configuration."""

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.client = Client()
        self.client.force_login(self.account2)
        self.seen = []

    def probe(self, *args, **kwargs):
        self.seen.append(held(self.account2.decant_lock))
        return HttpResponseRedirect(reverse('character-manage'))

    def test_a_respawn_card_is_acted_on_under_the_lock(self):
        with mock.patch.object(CharacterCreateView,
                               "handle_respawn_submission",
                               side_effect=self.probe) as door:
            self.client.post(self.url, {'sleeve_choice': 'template_0'})
        self.assertEqual(door.call_count, 1)
        self.assertEqual(self.seen, [True])
        self.assertFalse(held(self.account2.decant_lock))

    def test_the_first_character_form_is_acted_on_under_the_lock(self):
        """The form's own checks and its build are Evennia's `post` and
        the `form_valid` it calls: all of it runs under the lock."""
        with mock.patch.object(EvenniaCharacterCreateView, "post",
                               side_effect=self.probe) as door:
            self.client.post(self.url, {'first_name': "Ottilie"})
        self.assertEqual(door.call_count, 1)
        self.assertEqual(self.seen, [True])
        self.assertFalse(held(self.account2.decant_lock))

    def test_the_stale_form_answer_is_given_under_the_lock_too(self):
        """Whether a respawn is owed is part of the question."""
        def owed():
            self.seen.append(held(self.account2.decant_lock))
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
        self.assertFalse(held(self.account2.decant_lock))

    def test_nobody_logged_in_is_sent_to_log_in(self):
        """They have no account, so no lock: the page asks them to log
        in before `post` is reached."""
        response = Client().post(self.url, {'sleeve_choice': 'template_0'})
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_control_a_real_first_character_is_still_made(self):
        """Nothing stands in: the form goes through the lock, Evennia's
        `post`, the game's `form_valid` and `Character.create`."""
        for body in list(self.account2.characters):
            self.account2.characters.remove(body)
        response = self.client.post(self.url, {
            'first_name': "Ottilie", 'last_name': "Brandt",
            'sex': 'female', 'height': 'average', 'build': 'average',
            'grit': 75, 'resonance': 75, 'intellect': 75, 'motorics': 75,
            'desc': "",
        })
        self.assertEqual(
            [str(m) for m in response.wsgi_request._messages][:1],
            ["Character 'Ottilie Brandt I' decanted successfully! GRIM: "
             "Grit 75, Resonance 75, Intellect 75, Motorics 75"])
        self.assertEqual([c.key for c in self.account2.active_sleeves],
                         ["Ottilie Brandt I"])
        self.assertFalse(held(self.account2.decant_lock))


class TheMenu(EvenniaTest):
    """The menu's three steps that decant. Each asks whether the account
    has its sleeve already and then builds: the question is asked under
    the lock, so a submit on the website cannot land between the two."""

    TEMPLATE = {'first_name': "Ottilie", 'last_name': "Brandt",
                'sex': 'female', 'grit': 75, 'resonance': 75,
                'intellect': 75, 'motorics': 75}

    def setUp(self):
        super().setUp()
        self.seen = []
        self.account2.ndb.charcreate_data = {
            'selected_template': dict(self.TEMPLATE),
            'first_name': "Ottilie", 'last_name': "Brandt"}
        self.account2.ndb.charcreate_old_character = self.char2
        self.addCleanup(charcreate._cleanup_charcreate_ndb, self.account2)

    def step_under_probe(self, step):
        """Run *step* for an account that is answered "it has its sleeve"
        and so builds nothing; what the lock read when it was asked."""
        def asked(caller):
            self.seen.append(held(caller.decant_lock))
            return True

        with mock.patch.object(charcreate, "_has_its_sleeve_already",
                               side_effect=asked), \
                mock.patch.object(charcreate, "already_decanted",
                                  return_value=None) as ended:
            self.assertIsNone(step(self.account2, ""))
        self.assertEqual(ended.call_count, 1)
        return self.seen

    def test_a_template_sleeve(self):
        self.assertEqual(
            self.step_under_probe(charcreate.respawn_finalize_template),
            [True])
        self.assertFalse(held(self.account2.decant_lock))

    def test_a_flash_clone(self):
        self.assertEqual(
            self.step_under_probe(charcreate.respawn_flash_clone), [True])
        self.assertFalse(held(self.account2.decant_lock))

    def test_a_first_character(self):
        self.assertEqual(
            self.step_under_probe(charcreate.first_char_finalize), [True])
        self.assertFalse(held(self.account2.decant_lock))

    def test_control_a_step_that_does_not_decant_takes_no_lock(self):
        """The probe can say "not held": asked from a step outside the
        lock, it does."""
        self.assertFalse(held(self.account2.decant_lock))
        self.assertEqual(
            charcreate._has_its_sleeve_already.__name__,
            "_has_its_sleeve_already")
        seen = []
        with mock.patch.object(
                charcreate, "_has_its_sleeve_already",
                side_effect=lambda caller: seen.append(
                    held(caller.decant_lock)) or True):
            charcreate._has_its_sleeve_already(self.account2)
        self.assertEqual(seen, [False])

    def test_the_menu_still_finds_each_step_by_its_name(self):
        """A step is looked up in the module by name, and EvMenu reads
        how many arguments it takes."""
        from inspect import getfullargspec, isfunction
        for name in ("respawn_finalize_template", "respawn_flash_clone",
                     "first_char_finalize"):
            step = getattr(charcreate, name)
            self.assertTrue(isfunction(step), name)
            self.assertEqual(step.__name__, name)
            spec = getfullargspec(step)
            self.assertEqual(spec.args, ["caller", "raw_string"], name)
            self.assertEqual(spec.varkw, "kwargs", name)

    def test_a_step_that_fails_lets_go_of_the_lock(self):
        with mock.patch.object(charcreate, "_has_its_sleeve_already",
                               side_effect=RuntimeError("it failed")):
            with self.assertRaises(RuntimeError):
                charcreate.respawn_finalize_template(self.account2, "")
        self.assertFalse(held(self.account2.decant_lock))
