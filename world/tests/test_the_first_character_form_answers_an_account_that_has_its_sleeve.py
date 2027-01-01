"""The first-character form answers an account that has its sleeve (#4008).

The website's first-character form checked the form before it asked
whether the account may make a sleeve at all. Django checks a form
(`CharacterForm.clean`, which asks whether the name is taken) and only
then calls `form_valid`, where the limit was asked. So a new player who
double-clicked Create ended on the form again, reading "That name is
already taken.": the name was held by the sleeve the first click had
made, and nothing said that sleeve existed.

Owner, 2027-01-01, shown three cases, each with what it read then and a
recommendation:

1. A new player double-clicks Create. One character is made. They ended
   on the form again, reading "That name is already taken." Recommended:
   they land on Manage Sleeves, where the character is listed, reading
   "A sleeve has already been decanted for you: NAME."
2. A form left open in another tab is sent later with a different name.
   The form again, reading "You may only have a maximum of 1 active
   character(s). Archive an existing sleeve to create a new one."
   Recommended: the same as case 1.
3. Their character is dying when the form is sent. The form again,
   reading "NAME is dying. Come back in a minute or two to choose your
   next sleeve." Recommended: the same line, on Manage Sleeves.

Asked "Shall I make the first-character form answer these three cases
that way?": "Sure."

Now the submit asks whether the account's living sleeves fill its slots
before the form is checked, and answers with the view's
`already_decanted`, which a respawn card sent late already got.

Every page is opened through the game's real URL configuration. Each
answer has a control beside it: the same form from an account the answer
is not for.
"""
import threading
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object, create_script
from evennia.objects.models import ObjectDB
from evennia.utils.test_resources import EvenniaTest

from typeclasses.accounts import decant_lock
from web.website.views import characters as page
from web.website.views.characters import (
    MSG_PAGE_STALE, living_sleeves_at_the_limit)
from world.insurance import void_policy

# What a browser sends from the form. The points add up to 300.
FORM = {'first_name': "Ottilie", 'last_name': "Brandt", 'sex': 'female',
        'height': 'average', 'build': 'average', 'desc': "",
        'grit': 75, 'resonance': 75, 'intellect': 75, 'motorics': 75}
MADE = "Ottilie Brandt I"
ALREADY = "A sleeve has already been decanted for you: Ottilie Brandt I."
SEVERAL = "You already have living sleeves."
DYING = ("Ottilie Brandt I is dying. Come back in a minute or two to "
         "choose your next sleeve.")
TAKEN = "That name is already taken."
THE_FORM = 'name="first_name"'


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


@override_settings(MAX_NR_CHARACTERS=1)
class _Form(EvenniaTest):
    """`self.account2`, an ordinary player with no sleeve, and a browser
    logged in as it."""

    def setUp(self):
        super().setUp()
        self.create = reverse('character-create')
        self.manage = reverse('character-manage')
        for body in list(self.account2.characters):
            self.account2.characters.remove(body)
        self.browser = Client()
        self.browser.force_login(self.account2)

    def send(self, follow=False, **changed):
        return self.browser.post(self.create, dict(FORM, **changed),
                                 follow=follow)

    def a_sleeve(self, key=MADE):
        """A living sleeve the account got at another door."""
        body = create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)
        self.account2.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def said_since(self, earlier, response):
        """What *response* added. A message stays queued until a page
        shows it, and a redirect shows none, so a second answer still
        carries the first's."""
        before = self.said(earlier)
        after = self.said(response)
        self.assertEqual(after[:len(before)], before)
        return after[len(before):]

    def living(self):
        return [c.key for c in self.account2.active_sleeves]

    def bodies_named(self, start):
        return ObjectDB.objects.filter(db_key__startswith=start).count()


class ADoubleClick(_Form):
    """Case 1. Run one after the other: under the account's decant lock
    the second click has waited for the first to finish (#4002)."""

    def test_control_the_first_click_makes_the_sleeve(self):
        response = self.send()
        self.assertEqual(response["Location"], self.manage)
        self.assertIn("decanted successfully", self.said(response)[0])
        self.assertEqual(self.living(), [MADE])

    def test_the_second_click_is_told_the_sleeve_was_made(self):
        first = self.send()
        second = self.send()
        self.assertEqual(second.status_code, 302)
        self.assertEqual(second["Location"], self.manage)
        self.assertEqual(self.said_since(first, second), [ALREADY])

    def test_the_second_click_makes_no_second_body(self):
        self.send()
        self.send()
        self.assertEqual(self.living(), [MADE])
        self.assertEqual(self.bodies_named("Ottilie Brandt"), 1)

    def test_the_page_they_land_on_says_so_and_is_not_the_form(self):
        self.send()
        response = self.send(follow=True)
        self.assertEqual(response.redirect_chain, [(self.manage, 302)])
        html = response.content.decode()
        self.assertIn(ALREADY, html)
        self.assertNotIn(TAKEN, html)
        self.assertNotIn(THE_FORM, html)


class AnotherName(_Form):
    """Case 2: a form left open, sent once the account has its sleeve."""

    def test_it_gets_the_same_answer(self):
        self.a_sleeve()
        response = self.send(first_name="Ilse")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])

    def test_no_body_of_that_name_is_made(self):
        self.a_sleeve()
        self.send(first_name="Ilse")
        self.assertEqual(self.living(), [MADE])
        self.assertEqual(self.bodies_named("Ilse"), 0)

    def test_control_with_no_sleeve_that_form_makes_one(self):
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), ["Ilse Brandt I"])


class ADyingSleeve(_Form):
    """Case 3."""

    def test_it_is_called_dying_on_manage_sleeves(self):
        body = self.a_sleeve()
        create_script("evennia.scripts.scripts.DefaultScript",
                      key="death_progression", obj=body, autostart=False)
        response = self.send(first_name="Ilse")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [DYING])
        self.assertEqual(self.bodies_named("Ilse"), 0)

    def test_a_death_recorded_but_not_yet_archived_counts_as_dying(self):
        self.a_sleeve().db.death_processed = True
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [DYING])

    def test_control_a_healthy_sleeve_gets_the_usual_line(self):
        self.a_sleeve()
        self.assertEqual(self.said(self.send(first_name="Ilse")), [ALREADY])


class AFormWithAMistakeInIt(_Form):
    """Asked before the form is checked: nobody is walked through fixing
    a form that will not be taken."""

    def test_with_its_sleeve_the_account_is_answered_the_same_way(self):
        self.a_sleeve()
        response = self.send(grit=1)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])

    def test_control_with_no_sleeve_the_form_is_shown_again(self):
        response = self.send(grit=1)
        self.assertEqual(response.status_code, 200)
        self.assertIn(THE_FORM, response.content.decode())
        self.assertEqual(self.living(), [])


class TheNameCheckStillAnswersThoseItIsFor(_Form):

    def test_control_a_name_somebody_else_holds_is_refused_on_the_form(self):
        create_object("typeclasses.characters.Character", key=MADE,
                      location=self.room1)
        response = self.send()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(TAKEN, html)
        self.assertIn(THE_FORM, html)
        self.assertEqual(self.living(), [])
        self.assertEqual(self.bodies_named("Ottilie Brandt"), 1)


class Staff(_Form):
    """The website's form holds staff to the limit as it does players."""

    def setUp(self):
        super().setUp()
        self.account2.permissions.add("Developer")

    def test_with_one_sleeve_staff_get_the_same_answer(self):
        self.a_sleeve()
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(self.bodies_named("Ilse"), 0)

    def test_with_several_there_is_no_one_sleeve_to_name(self):
        self.a_sleeve()
        self.a_sleeve("Wilhelmina Brandt I")
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [SEVERAL])
        self.assertEqual(self.bodies_named("Ilse"), 0)

    def test_with_several_the_one_that_is_dying_is_named(self):
        # The healthy one is listed first; the line names the dying one.
        self.a_sleeve("Wilhelmina Brandt I")
        self.a_sleeve().db.death_processed = True
        self.assertEqual(self.living(), ["Wilhelmina Brandt I", MADE])
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [DYING])


class OnlyAtTheLimit(_Form):
    """Controls: with a slot free the form is checked and acted on."""

    @override_settings(MAX_NR_CHARACTERS=None)
    def test_with_no_limit_the_same_name_is_refused_by_the_name_check(self):
        self.send()
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.assertIn(TAKEN, response.content.decode())
        self.assertEqual(self.living(), [MADE])

    @override_settings(MAX_NR_CHARACTERS=2)
    def test_with_a_slot_free_a_second_sleeve_is_made(self):
        self.send()
        response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), [MADE, "Ilse Brandt I"])

    @override_settings(MAX_NR_CHARACTERS=2)
    def test_with_both_slots_filled_the_answer_is_given(self):
        self.a_sleeve()
        self.a_sleeve("Wilhelmina Brandt I")
        response = self.send(first_name="Ilse")
        self.assertEqual(self.said(response), [SEVERAL])
        self.assertEqual(self.bodies_named("Ilse"), 0)


class ARespawnOwedIsAskedFirst(_Form):
    """An account that is owed a respawn is sent to the respawn choice
    (#3973), also when it has a living sleeve. (Without one:
    test_an_old_manual_form_is_not_taken_when_a_respawn_is_owed.py.)"""

    def test_the_stale_page_line_is_what_it_reads(self):
        self.a_sleeve()
        with mock.patch.object(type(self.account2), "respawn_owed",
                               return_value=True), \
                mock.patch.object(page, "living_sleeves_at_the_limit") as asked:
            response = self.send(first_name="Ilse")
        self.assertEqual(response["Location"], self.create)
        self.assertEqual(self.said(response), [MSG_PAGE_STALE])
        self.assertEqual(asked.call_count, 0)


class TheAsking(_Form):

    def test_it_is_made_under_the_accounts_decant_lock(self):
        seen = []
        real = page.living_sleeves_at_the_limit

        def probe(account):
            seen.append(held(decant_lock(account)))
            return real(account)

        with mock.patch.object(page, "living_sleeves_at_the_limit",
                               side_effect=probe):
            self.send()
        # Before the form is checked, and again once it has been.
        self.assertEqual(seen, [True, True])
        self.assertFalse(held(decant_lock(self.account2)))

    def test_with_its_sleeve_the_form_is_never_checked(self):
        self.a_sleeve()
        with mock.patch.object(page.forms.CharacterForm, "clean") as checked:
            response = self.send(first_name="Ilse")
        self.assertEqual(self.said(response), [ALREADY])
        self.assertEqual(checked.call_count, 0)

    def test_a_sleeve_made_between_the_two_askings_is_answered_too(self):
        """A submit that waited too long for the lock goes on without
        it, and another door can then make the account's sleeve after
        the first asking. The second asking gives the same answer."""
        real = page.living_sleeves_at_the_limit
        asked = []

        def and_then_another_door_makes_one(account):
            asked.append(real(account))
            if len(asked) == 1:
                self.a_sleeve("Jorge Jackson I")
            return asked[-1]

        with mock.patch.object(page, "living_sleeves_at_the_limit",
                               side_effect=and_then_another_door_makes_one):
            response = self.send()
        self.assertEqual([len(answer) for answer in asked], [0, 1])
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(
            self.said(response),
            ["A sleeve has already been decanted for you: Jorge Jackson I."])
        self.assertEqual(self.living(), ["Jorge Jackson I"])
        self.assertEqual(self.bodies_named("Ottilie Brandt"), 0)


class WhichSleevesFillTheLimit(_Form):
    """`living_sleeves_at_the_limit`."""

    def test_no_sleeve_is_not_at_the_limit(self):
        self.assertEqual(living_sleeves_at_the_limit(self.account2), [])

    def test_one_living_sleeve_fills_a_limit_of_one(self):
        body = self.a_sleeve()
        self.assertEqual(living_sleeves_at_the_limit(self.account2), [body])

    def test_an_archived_sleeve_fills_no_slot(self):
        self.a_sleeve().tags.add("archived", category="sleeve")
        self.assertEqual(living_sleeves_at_the_limit(self.account2), [])

    @override_settings(MAX_NR_CHARACTERS=2)
    def test_one_of_two_slots_filled_is_not_at_the_limit(self):
        self.a_sleeve()
        self.assertEqual(living_sleeves_at_the_limit(self.account2), [])

    @override_settings(MAX_NR_CHARACTERS=2)
    def test_both_of_two_slots_filled_gives_both(self):
        one = self.a_sleeve()
        two = self.a_sleeve("Wilhelmina Brandt I")
        self.assertEqual(living_sleeves_at_the_limit(self.account2),
                         [one, two])

    @override_settings(MAX_NR_CHARACTERS=None)
    def test_with_no_limit_nothing_fills_it(self):
        self.a_sleeve()
        self.assertEqual(living_sleeves_at_the_limit(self.account2), [])
