"""A website decant that fails leaves a finished sleeve or none (#4014).

The website's two ways of making a sleeve did not always leave an account
in one of those two states.

- **The first-character form** had no undo. The body is on the account
  from the moment it is created, and the page then sets its stats, its
  sex, height and build, its stack and dates, the manifest, and takes it
  off the grid. If one of those raised, the request ended in an error
  page and the body stayed: a living sleeve its player was never told
  about, half set up, standing in the staging room, where the next login
  would wake it.
- **A respawn card**: the two builders remove a body they could not
  finish. What the page does after a builder returns was outside that.
  If a step there raised, the player read "Sleeve decantation failed due
  to an internal error", which was false, and the rest was left undone.

Now the form removes a body that did not finish, as the telnet menu's
last step removes its own, and answers with the line it already had for a
creation that fails. A respawn card whose sleeve was made ends the way
the telnet menu's steps end then ("When the last step fails",
NEW_PLAYER_EXPERIENCE_SPEC.md): with the sleeve, not back at the choice.
The page does again what it does after a build, each step on its own,
and the player reads the line the page already has for an account that
has its sleeve.

The helper that removes an unfinished body never raises now: it is
called while another failure is being handled, and a flash clone puts its
policy back after it.

The pages are fetched through the game's real URL configuration. A step
is made to fail by standing in for it with something that raises; no
ordinary cause of any of these failures is known. The likeliest is a
write to the database that fails, and Evennia changes a body's place in
memory before it saves it: one stand-in does exactly that.
"""
import re
from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse
from evennia import create_object
from evennia.objects.models import ObjectDB
from evennia.typeclasses.attributes import AttributeHandler
from evennia.utils.test_resources import EvenniaTest

from typeclasses.characters import Character
from web.website.views.characters import CharacterCreateView
from world.insurance import policy_for, restore_policy, void_policy

FORM = {'first_name': "Petra", 'last_name': "Lindqvist", 'sex': "female",
        'height': "average", 'build': "average", 'desc': "",
        'grit': 100, 'resonance': 50, 'intellect': 90, 'motorics': 60}
MADE = "Petra Lindqvist I"
FORM_FAILED = "Character creation failed."
CARD_FAILED = ("Sleeve decantation failed due to an internal error. "
               "Please try again or contact staff.")


def has_its_sleeve(name):
    return f"A sleeve has already been decanted for you: {name}."


class _Boom(RuntimeError):
    pass


def _raises(*args, **kwargs):
    raise _Boom("a step that fails")


class _Site(EvenniaTest):

    def setUp(self):
        super().setUp()
        self.url = reverse('character-create')
        self.manage = reverse('character-manage')
        self.player = self.account2
        self.browser = Client()
        self.browser.force_login(self.player)

    def said(self, response):
        return [str(m) for m in response.wsgi_request._messages]

    def living(self):
        return [c.key for c in self.player.active_sleeves]

    def stored_place(self, body):
        """Where the stored row has the body, whatever memory says."""
        return ObjectDB.objects.filter(pk=body.pk).values_list(
            "db_location", flat=True)[0]

    def stored(self):
        """The keys on the account's own list, as stored."""
        return [c.key for c in (self.player.db._playable_characters or [])
                if c]

    def a_move_off_the_grid_that_fails(self, key, in_memory_first=False):
        """Stand in for the body's `location`, so that taking the body
        named *key* off the grid raises, the first time it is tried.
        (Removing a body takes it off the grid too.)

        *in_memory_first*: as Evennia's own setter fails when its save
        fails. The body's place is changed in memory, and the stored
        row is not."""
        real = ObjectDB.location
        failed = []

        def move(body, where):
            if where is None and body.key == key and not failed:
                failed.append(body)
                if in_memory_first:
                    body.db_location = None
                raise _Boom("the move off the grid")
            real.fset(body, where)

        return mock.patch.object(
            Character, "location", property(real.fget, move, real.fdel),
            create=True)


@override_settings(MAX_NR_CHARACTERS=1)
class TheFirstCharacterForm(_Site):

    def submit(self):
        return self.browser.post(self.url, dict(FORM))

    def made(self):
        return ObjectDB.objects.filter(db_key=MADE).count()

    def assert_nothing_is_left(self, response):
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('name="first_name"', html)     # the form again
        self.assertIn(FORM_FAILED, html)
        self.assertNotIn("decanted successfully", html)
        self.assertEqual(self.made(), 0)
        self.assertEqual(self.living(), [])
        self.assertEqual(self.stored(), [])

    def test_control_a_first_character_is_made(self):
        response = self.submit()
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), [MADE])
        body = self.player.active_sleeves[0]
        self.assertIsNone(body.location)
        self.assertIsNotNone(body.db.stack_id)
        self.assertEqual(len(self.said(response)), 1)
        self.assertIn("decanted successfully", self.said(response)[0])

    def test_the_manifest_fails(self):
        with mock.patch("world.manifest.ensure_manifest", _raises), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.submit()
        self.assert_nothing_is_left(response)
        self.assertEqual(len(logged.records), 1)
        self.assertIn("after the body was made", logged.output[0])

    def test_the_first_step_of_setting_it_up_fails(self):
        """Its stats, before anything else is set."""
        real = Character.__dict__["grit"]

        class Grit:
            def __get__(self, body, cls=None):
                return real.__get__(body, cls)

            def __set__(self, body, value):
                if body.key == MADE and value == FORM['grit']:
                    raise _Boom("the stats")
                real.__set__(body, value)

        with mock.patch.object(Character, "grit", Grit()), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.submit()
        self.assert_nothing_is_left(response)

    def test_marking_it_living_fails(self):
        """After its stats, its height and build and its stack are
        set."""
        with mock.patch.object(Character, "unarchive_character", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.submit()
        self.assert_nothing_is_left(response)

    def test_evennia_hands_back_a_body_together_with_errors(self):
        """Evennia's `create` puts the body on the account and then sets
        its locks and description. When one of those fails it reports
        the error and returns the body as well."""
        real = Character.create.__func__

        def create(cls, key, account=None, **kwargs):
            body, errors = real(cls, key, account=account, **kwargs)
            self.assertIsNotNone(body, errors)
            return body, ["It would not take its locks."]

        with mock.patch.object(Character, "create", classmethod(create)):
            response = self.submit()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('name="first_name"', html)
        self.assertIn("It would not take its locks.", html)
        self.assertEqual(self.made(), 0)
        self.assertEqual(self.living(), [])
        self.assertEqual(self.stored(), [])

    def test_taking_it_off_the_grid_fails(self):
        """The last step of making it: set up in full, and still in the
        staging room."""
        with self.a_move_off_the_grid_that_fails(MADE), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.submit()
        self.assert_nothing_is_left(response)

    def test_the_player_can_then_make_it(self):
        """The slot is not used up and the name is not taken."""
        with mock.patch("world.manifest.ensure_manifest", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            self.submit()
        response = self.submit()
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), [MADE])
        self.assertEqual(self.made(), 1)

    def test_a_debug_line_that_cannot_be_sent_does_not_unmake_it(self):
        with mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.submit()
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), [MADE])
        self.assertIsNone(self.player.active_sleeves[0].location)
        self.assertEqual(len(self.said(response)), 1)
        self.assertIn("decanted successfully", self.said(response)[0])
        self.assertIn("debug line", logged.output[0])

    def test_when_the_body_cannot_be_removed_either_the_answer_is_still_given(self):
        """The body then still exists, holding its name, and is off the
        account's list: the removal got that far. Both failures are in
        the log."""
        with mock.patch("world.manifest.ensure_manifest", _raises), \
                mock.patch.object(Character, "delete", _raises), \
                mock.patch("evennia.utils.logger.log_trace") as traced, \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertIn(FORM_FAILED, response.content.decode())
        self.assertEqual(self.made(), 1)
        self.assertEqual(self.stored(), [])
        self.assertEqual(self.living(), [])
        self.assertEqual(len(logged.records), 1)
        said = [call.args[0] for call in traced.call_args_list if call.args]
        self.assertEqual(len(said), 1, said)
        self.assertIn("could not be removed", said[0])


class TheHelperThatRemovesAnUnfinishedBody(_Site):
    """`discard_unfinished_sleeve`: the telnet menu's steps, the two
    builders and the form all use it, while they handle another
    failure."""

    def a_body(self):
        body = create_object(Character, key="An Unfinished Body",
                             location=self.room2)
        self.player.characters.add(body)
        return body

    def test_it_removes_the_body_and_says_so(self):
        from commands.charcreate import discard_unfinished_sleeve
        body = self.a_body()
        self.assertTrue(discard_unfinished_sleeve(self.player, body))
        self.assertEqual(
            ObjectDB.objects.filter(db_key="An Unfinished Body").count(), 0)
        self.assertEqual(self.stored(), [])

    def test_a_removal_that_raises_is_logged_and_nothing_is_raised(self):
        from commands.charcreate import discard_unfinished_sleeve
        body = self.a_body()
        with mock.patch.object(Character, "delete", _raises), \
                mock.patch("evennia.utils.logger.log_trace") as traced:
            gone = discard_unfinished_sleeve(self.player, body)
        self.assertFalse(gone)
        self.assertEqual(traced.call_count, 1)
        self.assertIn("could not be removed", traced.call_args.args[0])
        # As far as it got: off the account's list, and still there.
        self.assertEqual(self.stored(), [])
        self.assertEqual(
            ObjectDB.objects.filter(db_key="An Unfinished Body").count(), 1)

    def test_a_removal_that_is_refused_is_logged_too(self):
        """Evennia's `delete` returns False, and raises nothing, when
        the body's own hook refuses."""
        from commands.charcreate import discard_unfinished_sleeve
        body = self.a_body()
        with mock.patch.object(Character, "delete", return_value=False), \
                mock.patch("evennia.utils.logger.log_err") as said:
            gone = discard_unfinished_sleeve(self.player, body)
        self.assertFalse(gone)
        self.assertEqual(said.call_count, 1)
        self.assertIn("it refused", said.call_args.args[0])


def _card(first, last="Quill"):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


@override_settings(MAX_NR_CHARACTERS=1)
class ARespawnCard(_Site):
    """The player's sleeve has died (`self.old`), and the Decant Sleeve
    page is open."""

    NEW = "Ada Quill I"
    CLONE = "Jorge Jackson II"

    def setUp(self):
        super().setUp()
        self.old = create_object(Character, key="Jorge Jackson I",
                                 location=self.room1)
        self.player.characters.add(self.old)
        self.addCleanup(void_policy, self.old.sleeve_uid)
        self.old.archive_character(reason="death")
        self.assertTrue(self.player.respawn_owed())
        names = iter(("Ada", "Bryn", "Cleo", "Dara", "Enid", "Faye"))
        patcher = mock.patch("commands.charcreate.generate_random_template",
                             side_effect=lambda: _card(next(names)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def insure(self):
        restore_policy({"uid": self.old.sleeve_uid,
                        "buyer_dbref": self.old.id, "bought_at": 0,
                        "buyer_key": self.old.key, "blueprint_key": None,
                        "account_id": None})

    def pick(self, choice='template_0'):
        response = self.browser.get(self.url)
        self.assertEqual(response.status_code, 200)
        action = re.search(r'<form method="post" action="(\?[^"]*)">',
                           response.content.decode())
        with mock.patch("commands.charcreate.get_start_location",
                        return_value=self.room2):
            return self.browser.post(self.url + action.group(1),
                                     {'sleeve_choice': choice})

    def sleeve(self, name):
        return next(c for c in self.player.active_sleeves if c.key == name)

    def assert_it_ended_with_the_sleeve(self, response, name):
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [has_its_sleeve(name)])
        self.assertEqual(self.living(), [name])
        self.assertIsNone(self.player.db.last_character)
        self.assertFalse(self.player.respawn_owed())
        self.assertNotIn('respawn_rolls', self.browser.session)

    # -- controls -------------------------------------------------------

    def test_control_a_card_makes_the_sleeve(self):
        response = self.pick()
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.living(), [self.NEW])
        self.assertEqual(len(self.said(response)), 1)
        self.assertIn(f"Character '{self.NEW}' decanted successfully!",
                      self.said(response)[0])
        self.assertIsNone(self.sleeve(self.NEW).location)
        self.assertIsNotNone(self.sleeve(self.NEW).db.prelogout_location)
        self.assertIsNone(self.player.db.last_character)
        self.assertNotIn('respawn_rolls', self.browser.session)

    def test_control_the_clone_card_makes_the_clone(self):
        self.insure()
        response = self.pick('flash_clone')
        self.assertEqual(self.living(), [self.CLONE])
        self.assertEqual(len(self.said(response)), 1)
        self.assertIn(f"Flash clone '{self.CLONE}' decanted successfully!",
                      self.said(response)[0])

    def test_control_a_build_that_fails_leaves_nothing_and_says_so(self):
        """No sleeve was made: the line says what happened."""
        with mock.patch("commands.charcreate.create_character_from_template",
                        _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        self.assertEqual(self.said(response), [CARD_FAILED])
        self.assertEqual(self.living(), [])
        self.assertTrue(self.player.respawn_owed())

    # -- the sleeve was made, and a later step failed --------------------

    def test_the_debug_line_fails(self):
        with mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.pick()
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertIsNone(self.sleeve(self.NEW).location)
        self.assertEqual(len(logged.records), 1)

    def test_the_player_is_not_told_it_failed_nor_that_it_succeeded_twice(self):
        with mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        said = self.said(response)
        self.assertNotIn(CARD_FAILED, said)
        self.assertEqual([line for line in said
                          if "decanted successfully" in line], [])

    def test_taking_it_off_the_grid_fails_once(self):
        """The page tries that again when it finishes what it can: the
        body must not be left standing in the staging room."""
        real = CharacterCreateView.wait_off_the_grid
        asked = []

        def once(character):
            asked.append(character.key)
            if len(asked) == 1:
                raise _Boom("the move off the grid")
            return real(character)

        with mock.patch.object(CharacterCreateView, "wait_off_the_grid",
                               staticmethod(once)), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        self.assertEqual(asked, [self.NEW, self.NEW])
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertIsNone(self.sleeve(self.NEW).location)
        self.assertIsNotNone(self.sleeve(self.NEW).db.prelogout_location)

    def test_taking_it_off_the_grid_fails_both_times(self):
        """The body stays where it was built, and the rest is still
        done: one step failing does not stop the next."""
        with mock.patch.object(CharacterCreateView, "wait_off_the_grid",
                               staticmethod(_raises)), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.pick()
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertEqual(self.sleeve(self.NEW).location, self.room2)
        self.assertEqual(len(logged.records), 2)
        self.assertIn("off_the_grid failed too", logged.output[1])

    def test_control_the_stand_in_moves_it_in_memory_and_not_in_the_row(self):
        body = create_object(Character, key="A Body", location=self.room2)
        with self.a_move_off_the_grid_that_fails("A Body",
                                                 in_memory_first=True):
            with self.assertRaises(_Boom):
                body.location = None
            self.assertIsNone(body.location)
            self.assertEqual(self.stored_place(body), self.room2.id)

    def test_a_move_made_in_memory_and_not_saved_is_made_again(self):
        """The body reads as off the grid, and the stored row still has
        it where it was built: after a restart of the Server that is
        where its account would wake. The page takes it off the grid
        again without asking where it reads as being."""
        with self.a_move_off_the_grid_that_fails(self.NEW,
                                                 in_memory_first=True), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        body = self.sleeve(self.NEW)
        self.assertIsNone(body.location)
        self.assertIsNone(self.stored_place(body))
        self.assertIsNotNone(body.db.prelogout_location)

    @override_settings(START_LOCATION="#987654321")
    def test_the_second_try_does_not_lose_where_it_wakes(self):
        """With no start room to be found, the first try notes the room
        the body was built in. By the second the body is in no room."""
        real = CharacterCreateView.wait_off_the_grid
        asked = []

        def counted(character):
            asked.append(character.key)
            return real(character)

        with mock.patch.object(CharacterCreateView, "wait_off_the_grid",
                               staticmethod(counted)), \
                mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        self.assertEqual(asked, [self.NEW, self.NEW])
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertEqual(self.sleeve(self.NEW).db.prelogout_location,
                         self.room2)

    def test_giving_up_the_dead_bodys_policy_fails_once(self):
        """A fresh start after an insured death. It is done at the
        second try: giving up a record can be asked twice."""
        from world import insurance
        real = insurance.forfeit_policy
        asked = []

        def once(dead_body):
            asked.append(dead_body.key)
            if len(asked) == 1:
                raise _Boom("the policy")
            return real(dead_body)

        self.insure()
        with mock.patch("world.insurance.forfeit_policy", once), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick()
        self.assertEqual(asked, [self.old.key, self.old.key])
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertIsNone(self.sleeve(self.NEW).location)
        self.assertIsNone(policy_for(self.old.sleeve_uid))

    def test_giving_up_the_dead_bodys_policy_fails_both_times(self):
        """The sleeve stands, and the record stays on file for the dead
        body."""
        self.insure()
        with mock.patch("world.insurance.forfeit_policy", _raises), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.pick()
        self.assert_it_ended_with_the_sleeve(response, self.NEW)
        self.assertIsNone(self.sleeve(self.NEW).location)
        self.assertIsNotNone(policy_for(self.old.sleeve_uid))
        self.assertEqual(len(logged.records), 2)
        self.assertIn("give_up_the_policy failed too", logged.output[1])

    def test_a_clone_gives_up_nothing(self):
        """The clone card spends the policy in its builder; there is no
        record for the page to give up, and it asks for none."""
        self.insure()
        with mock.patch("world.insurance.forfeit_policy") as asked, \
                mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            self.pick('flash_clone')
        asked.assert_not_called()

    def test_clearing_the_pointer_fails_and_the_cards_are_still_dropped(self):
        real = AttributeHandler.add

        def add(handler, key, value=None, *args, **kwargs):
            if key == "last_character" and value is None:
                raise _Boom("the pointer")
            return real(handler, key, value, *args, **kwargs)

        with mock.patch.object(AttributeHandler, "add", add), \
                self.assertLogs('evennia', level='ERROR') as logged:
            response = self.pick()
        self.assertEqual(response["Location"], self.manage)
        self.assertEqual(self.said(response), [has_its_sleeve(self.NEW)])
        self.assertEqual(self.living(), [self.NEW])
        self.assertEqual(self.player.db.last_character, self.old)
        self.assertNotIn('respawn_rolls', self.browser.session)
        self.assertEqual(len(logged.records), 2)
        self.assertIn("no_longer_owed failed too", logged.output[1])

    def test_a_clone_that_can_be_neither_finished_nor_removed_keeps_its_policy(self):
        """The builder's own undo: the body is removed, then the policy
        is put back. A removal that raised used to take the place of
        the build's failure and skip the second."""
        self.insure()
        with mock.patch("world.manifest.ensure_manifest", _raises), \
                mock.patch.object(Character, "delete", _raises), \
                mock.patch("evennia.utils.logger.log_trace") as traced, \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick('flash_clone')
        self.assertEqual(self.said(response), [CARD_FAILED])
        self.assertIsNotNone(policy_for(self.old.sleeve_uid))
        self.assertTrue(self.player.respawn_owed())
        self.assertEqual(self.living(), [])
        said = [call.args[0] for call in traced.call_args_list if call.args]
        self.assertEqual(len([line for line in said
                              if "could not be removed" in line]), 1, said)

    def test_control_a_clone_that_cannot_be_finished_is_removed(self):
        self.insure()
        with mock.patch("world.manifest.ensure_manifest", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick('flash_clone')
        self.assertEqual(self.said(response), [CARD_FAILED])
        self.assertIsNotNone(policy_for(self.old.sleeve_uid))
        self.assertEqual(
            ObjectDB.objects.filter(db_key=self.CLONE).count(), 0)

    def test_control_a_fresh_start_gives_up_the_dead_bodys_policy(self):
        self.insure()
        self.assertIsNotNone(policy_for(self.old.sleeve_uid))
        self.pick()
        self.assertIsNone(policy_for(self.old.sleeve_uid))

    def test_after_a_clone_too(self):
        self.insure()
        with mock.patch("world.combat.debug.get_splattercast", _raises), \
                self.assertLogs('evennia', level='ERROR'):
            response = self.pick('flash_clone')
        self.assert_it_ended_with_the_sleeve(response, self.CLONE)
        self.assertIsNone(self.sleeve(self.CLONE).location)
