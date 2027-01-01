"""A decant that fails does not print a node's name and drop the player (#3932).

The last step of both character-creation menus returned a bare node name
on failure (`return "respawn_welcome"`, `return "first_char_confirm"`,
`return "first_char_name_first"`). EvMenu does not go to a node named by
a node's return value: it prints the string as the node's text, finds no
options and closes the menu, and `_charcreate_exit_callback` then
disconnects an account that has no living sleeve.

What is pinned here:

* **No body was made.** The error is shown and the choice (or the
  confirmation, or the name prompt) is shown again, as a `(text, options)`
  tuple. Nothing is left on the account: `create_character_from_template`
  and `first_char_finalize` remove a body that did not finish.
* **A name taken at the last step** goes back to the name prompt, and the
  new name returns to the confirmation with every other choice kept.
* **The account already has its living sleeve** (made on the website while
  the telnet menu sat open; owner ruling 2026-11-29): the menu says so,
  closes, and wakes them in it, the session that typed first. The same when
  the sleeve was made by this step and a later one failed. Staff are
  answered the same way (owner, 2026-12-23, #3971), except for a respawn
  still owed while the account holds another living sleeve.
* **A flash clone is all or nothing**, the re-issue of a standing record
  included: if that fails, no clone is left and the record is back on file.
* **`_respawn_process_choice` always names a node.** A None from a
  goto-callable re-runs the node EvMenu last ran, and after a failed
  decant that node is the decant, so a stray key would have run it again.
* **A random sleeve is not offered under a name in use.**
* **Two connections on one account**: the new sleeve wakes on the
  connection that answered the menu first, not on the account's first
  (#3958), and then on every other connection that is in no body (#3988;
  owner, 2026-12-31, shown two windows at the character menu with the
  recommendation that both wake in the new sleeve: "You may."). All
  three decants, and once through the command stock EvMenu puts on the
  account, which is where the note of who typed is made.

Harness notes: the nodes are called directly and, in `TheRealMenu`, a real
`CharCreateEvMenu` is stepped with `parse_input`, which is synchronous.
`execute_cmd` is not used: under `evennia test` there is no reactor
(#3211). `EvenniaTest` gives its account the Developer permission, which
the slot limit does not apply to, so it is taken off here.
"""
import contextlib
from unittest import mock

from django.test import override_settings
from evennia import create_object
from evennia.objects.models import ObjectDB
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import policy_for, restore_policy, void_policy


def _template(first="Ilse", last="Varga"):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


def _is_node(ret):
    """EvMenu shows a `(text, options)` tuple with options; anything else
    (a bare string, None) closes the menu."""
    return isinstance(ret, tuple) and len(ret) == 2 and bool(ret[1])


@contextlib.contextmanager
def _two_connections(case, typed_on=None):
    """For the length of the block the account has two connections: an
    earlier one, which the block is given, and the test's own. `typed_on`
    is the note EvMenu keeps of which connection answered the menu; None
    for no note. The stand-in connections must be gone before tearDown,
    which unpuppets every session the account has. The earlier one is in
    no body, as a connection at the menu is."""
    earlier = mock.Mock(puppet=None)
    if typed_on is not None:
        case.account.ndb._evmenu = mock.Mock(_session=typed_on)
    try:
        with mock.patch.object(case.account.sessions, "all",
                               return_value=[earlier, case.session]):
            yield earlier
    finally:
        if typed_on is not None:
            case.account.ndb._evmenu = None


def _put_in(session, body):
    session.puppet = body


@override_settings(MAX_NR_CHARACTERS=1)
class _Door(EvenniaTest):
    """An ordinary player's account with no living sleeve, at a menu."""

    def tearDown(self):
        self.session.puppet = None      # the stand-in put it in a body
        super().tearDown()

    def setUp(self):
        super().setUp()
        self.account.permissions.remove("Developer")
        self.assertEqual(list(self.account.active_sleeves), [],
                         "harness: the account must start with no living sleeve")
        self.seen = []
        patcher = mock.patch.object(self.account, "msg", side_effect=self._hear)
        patcher.start(); self.addCleanup(patcher.stop)
        # `puppet_object` is stood in for, so "woken" is the call it was
        # given. The stand-in leaves on the connection the body it was
        # put in, as Evennia does: that is what the menu asks afterwards.
        self.puppet = mock.Mock(side_effect=_put_in)
        patcher = mock.patch.object(self.account, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)
        for name in ("get_start_location", "get_spawn_location"):
            patcher = mock.patch(f"commands.charcreate.{name}", return_value=self.room2)
            patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(charcreate._cleanup_charcreate_ndb, self.account)

    def _hear(self, text=None, **kwargs):
        if isinstance(text, tuple):
            text = text[0]
        if text is not None:
            self.seen.append(str(text))

    def heard(self, fragment):
        return any(fragment in line for line in self.seen)

    def bodies_named(self, key):
        return ObjectDB.objects.filter(db_key=key).count()

    def living_sleeve(self, key="Web Made I"):
        """A sleeve the account got through another door (the website)."""
        body = create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)
        self.account.characters.add(body)
        return body


class _RespawnDoor(_Door):

    def setUp(self):
        super().setUp()
        self.old = create_object("typeclasses.characters.Character",
                                 key="Jorge Jackson I", location=self.room1)
        self.account.characters.add(self.old)
        self.addCleanup(void_policy, self.old.sleeve_uid)
        self.old.archive_character(reason="death")
        self.assertEqual(list(self.account.active_sleeves), [])
        self.account.ndb.charcreate_is_respawn = True
        self.account.ndb.charcreate_old_character = self.old
        self.account.ndb.charcreate_data = {
            'templates': [_template(), _template("Mara", "Quill"),
                          _template("Odile", "Brandt")]}

    def insure(self, perpetual=False):
        record = {"uid": self.old.sleeve_uid, "buyer_dbref": self.old.id,
                  "bought_at": 0, "buyer_key": self.old.key,
                  "blueprint_key": None, "account_id": None}
        if perpetual:
            record["perpetual"] = True
        restore_policy(record)

    def pick(self, index=0):
        data = self.account.ndb.charcreate_data
        data['selected_template'] = data['templates'][index]


class TheRespawnChoiceComesBack(_RespawnDoor):
    """No body was made: the error, then the choice again."""

    def test_a_failed_template_decant_shows_the_choice_again(self):
        self.pick()
        with mock.patch("commands.charcreate.create_character_from_template",
                        side_effect=Exception("boom")):
            ret = charcreate.respawn_finalize_template(self.account, "")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn("AVAILABLE SLEEVES", ret[0])
        self.assertTrue(self.heard("Error creating character: boom"), self.seen)
        self.puppet.assert_not_called()

    def test_a_failed_clone_shows_the_choice_again(self):
        self.insure()
        with mock.patch("commands.charcreate.create_flash_clone",
                        side_effect=Exception("boom")):
            ret = charcreate.respawn_flash_clone(self.account, "")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn("AVAILABLE SLEEVES", ret[0])
        self.assertTrue(self.heard("Error creating flash clone: boom"), self.seen)
        self.puppet.assert_not_called()

    def test_a_clone_whose_name_is_held_shows_the_choice_again(self):
        # The real refusal, not a mock: stock Evennia will not create a
        # second character under an exact key.
        self.insure()
        create_object("typeclasses.characters.Character", key="Jorge Jackson II",
                      location=self.room1)
        ret = charcreate.respawn_flash_clone(self.account, "")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertTrue(self.heard("Error creating flash clone"), self.seen)
        self.assertEqual(self.bodies_named("Jorge Jackson II"), 1, "a second body was made")
        self.assertEqual(list(self.account.active_sleeves), [])

    def test_a_clone_whose_record_cannot_be_reissued_is_not_left_behind(self):
        # The node tells the player no clone was made; that has to be true.
        self.insure(perpetual=True)
        with mock.patch("world.insurance.renew_perpetual",
                        side_effect=RuntimeError("boom")) as renew:
            ret = charcreate.respawn_flash_clone(self.account, "")
        self.assertEqual(renew.call_count, 1, "harness: the re-issue was never reached")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertEqual(self.bodies_named("Jorge Jackson II"), 0, "the clone was left behind")
        self.assertEqual(list(self.account.active_sleeves), [])
        record = policy_for(self.old.sleeve_uid)
        self.assertIsNotNone(record, "the record was not put back")
        self.assertEqual(record["buyer_dbref"], self.old.id,
                         "the record came back in another body's name")
        self.assertTrue(record.get("perpetual"),
                        "the standing record came back as an ordinary one")

    def test_control_a_clone_whose_name_is_free_is_made(self):
        self.insure()
        ret = charcreate.respawn_flash_clone(self.account, "")
        self.assertIsNone(ret)
        self.assertEqual(self.bodies_named("Jorge Jackson II"), 1)
        self.assertEqual(self.puppet.call_count, 1)

    def test_the_guards_show_the_choice_again(self):
        self.assertTrue(_is_node(
            charcreate.respawn_confirm_template(self.account, "", template_idx=7)),
            "a template index out of range closed the menu")
        self.assertTrue(_is_node(charcreate.respawn_finalize_template(self.account, "")),
                        "no selected template closed the menu")
        self.account.ndb.charcreate_old_character = None
        self.assertTrue(_is_node(charcreate.respawn_flash_clone(self.account, "")),
                        "no old character closed the menu")
        self.assertTrue(self.heard("No previous character found"), self.seen)

    def test_nobody_connected_makes_nothing(self):
        self.pick(); self.insure()
        with mock.patch.object(self.account.sessions, "all", return_value=[]), \
             mock.patch("commands.charcreate.create_character_from_template") as template, \
             mock.patch("commands.charcreate.create_flash_clone") as clone:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
            self.assertIsNone(charcreate.respawn_flash_clone(self.account, ""))
        template.assert_not_called()
        clone.assert_not_called()


class TheChoiceHandlerNamesItsNode(_RespawnDoor):

    def test_an_invalid_choice_names_the_choice_node(self):
        self.assertEqual(charcreate._respawn_process_choice(self.account, "9"),
                         "respawn_welcome")
        self.assertTrue(self.heard("Invalid choice"), self.seen)

    def test_a_refused_clone_names_the_choice_node(self):
        # Uninsured: the gate refuses choice 4.
        self.assertEqual(charcreate._respawn_process_choice(self.account, "4"),
                         "respawn_welcome")

    def test_control_a_template_choice_still_routes(self):
        self.assertEqual(charcreate._respawn_process_choice(self.account, "2"),
                         ("respawn_confirm_template", {"template_idx": 1}))


class APartMadeBodyIsRemoved(_RespawnDoor):

    def test_a_template_that_fails_part_way_leaves_no_body(self):
        before = len(self.account.characters.all())
        with mock.patch("world.manifest.ensure_manifest",
                        side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                charcreate.create_character_from_template(self.account, _template())
        self.assertEqual(self.bodies_named("Ilse Varga I"), 0, "the part-made body was left")
        self.assertEqual(len(self.account.characters.all()), before)
        self.assertEqual(list(self.account.active_sleeves), [])

    def test_control_a_template_that_finishes_is_kept(self):
        body = charcreate.create_character_from_template(self.account, _template())
        self.assertEqual(self.bodies_named("Ilse Varga I"), 1)
        self.assertEqual(list(self.account.active_sleeves), [body])

    def test_after_a_part_way_failure_the_next_pick_works(self):
        # The point of removing it: the account's one slot is still free.
        self.pick()
        with mock.patch("world.manifest.ensure_manifest",
                        side_effect=RuntimeError("boom")):
            ret = charcreate.respawn_finalize_template(self.account, "")
        self.assertTrue(_is_node(ret))
        self.pick(1)
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.assertEqual(self.bodies_named("Mara Quill I"), 1)
        self.assertEqual(self.puppet.call_count, 1)


class TheAccountAlreadyHasItsSleeve(_RespawnDoor):
    """Owner ruling, 2026-11-29: the menu says so, closes, and wakes them."""

    def test_a_pick_goes_to_the_closing_node(self):
        self.living_sleeve()
        self.assertEqual(charcreate._respawn_process_choice(self.account, "1"),
                         "already_decanted")

    def test_control_with_no_living_sleeve_a_pick_goes_to_the_confirmation(self):
        self.assertEqual(charcreate._respawn_process_choice(self.account, "1"),
                         ("respawn_confirm_template", {"template_idx": 0}))

    def test_the_closing_node_wakes_them_in_it(self):
        body = self.living_sleeve()
        ret = charcreate.already_decanted(self.account, "")
        self.assertIsNone(ret, "the node did not close the menu")
        self.assertTrue(self.heard("A sleeve has already been decanted for you"), self.seen)
        self.assertTrue(self.heard("Web Made I"), self.seen)
        self.puppet.assert_called_once_with(self.session, body)
        self.assertIsNone(self.account.ndb.charcreate_data)

    def test_the_session_that_typed_is_woken_first_and_the_other_after(self):
        body = self.living_sleeve()
        earlier = mock.Mock(puppet=None)       # another connection, older
        self.account.ndb._evmenu = mock.Mock(_session=self.session)
        with mock.patch.object(self.account.sessions, "all",
                               return_value=[earlier, self.session]):
            charcreate.already_decanted(self.account, "")
        self.account.ndb._evmenu = None
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(earlier, body)])

    def test_control_with_no_note_of_who_typed_the_first_session_is_woken_first(self):
        body = self.living_sleeve()
        earlier = mock.Mock(puppet=None)
        with mock.patch.object(self.account.sessions, "all",
                               return_value=[earlier, self.session]):
            charcreate.already_decanted(self.account, "")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(earlier, body), mock.call(self.session, body)])

    def test_a_connection_in_another_body_is_left_in_it(self):
        # Staff may hold a second living sleeve and be in it from another
        # connection. Evennia would take that connection out of it.
        body = self.living_sleeve()
        elsewhere = mock.Mock(puppet=self.char2)
        self.account.ndb._evmenu = mock.Mock(_session=self.session)
        with mock.patch.object(self.account.sessions, "all",
                               return_value=[elsewhere, self.session]):
            charcreate.already_decanted(self.account, "")
        self.account.ndb._evmenu = None
        self.puppet.assert_called_once_with(self.session, body)

    def test_the_session_that_typed_is_woken_even_from_another_body(self):
        # As before #3988: the one that answered the menu wakes in the
        # sleeve, and Evennia takes it out of the body it was in.
        body = self.living_sleeve()
        self.session.puppet = self.char2
        self.addCleanup(setattr, self.session, "puppet", None)
        charcreate.already_decanted(self.account, "")
        self.puppet.assert_called_once_with(self.session, body)

    def test_control_the_session_that_typed_is_not_woken_again_in_the_sleeve(self):
        body = self.living_sleeve()
        self.session.puppet = body
        self.addCleanup(setattr, self.session, "puppet", None)
        charcreate.already_decanted(self.account, "")
        self.puppet.assert_not_called()
        self.assertTrue(self.heard("A sleeve has already been decanted for you"))

    def test_the_respawn_is_closed_out(self):
        self.assertEqual(self.account.db.last_character, self.old,
                         "harness: the death did not note who to respawn from")
        self.living_sleeve()
        charcreate.already_decanted(self.account, "")
        self.assertIsNone(self.account.db.last_character)

    def test_the_decant_nodes_make_no_second_body(self):
        body = self.living_sleeve()
        self.pick(); self.insure()
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.session.puppet = None      # each step tried from out of character
        self.assertEqual(self.bodies_named("Ilse Varga I"), 0)
        self.account.ndb.charcreate_old_character = self.old
        self.assertIsNone(charcreate.respawn_flash_clone(self.account, ""))
        self.assertEqual(self.bodies_named("Jorge Jackson II"), 0)
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(self.session, body)])

    def test_a_failure_after_the_sleeve_exists_ends_the_menu_in_it(self):
        self.pick()
        self.puppet.side_effect = [RuntimeError("boom"), None]
        ret = charcreate.respawn_finalize_template(self.account, "")
        self.assertIsNone(ret, "the choice was offered again to an account with a sleeve")
        self.assertEqual(self.bodies_named("Ilse Varga I"), 1, "the finished sleeve was removed")
        self.assertTrue(self.heard("Error creating character: boom"), self.seen)
        self.assertTrue(self.heard("A sleeve has already been decanted for you"), self.seen)
        self.assertEqual(self.puppet.call_count, 2)

    def test_when_waking_fails_twice_they_are_told_to_reconnect(self):
        self.pick()
        self.puppet.side_effect = RuntimeError("boom")
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.assertTrue(self.heard("Reconnect to wake in it"), self.seen)
        self.assertEqual(self.bodies_named("Ilse Varga I"), 1)


class StaffAreAnsweredLikeAnyoneElse(_RespawnDoor):
    """Owner, 2026-12-23 (#3971): the menu treats staff the same as
    everyone. The slot limit does not apply to a staff account, so the
    question cannot be the slot check alone: it is whether a respawn is
    still owed."""

    def setUp(self):
        super().setUp()
        self.account.permissions.add("Developer")

    def finished_on_the_website(self, key="Web Made I"):
        """What the website leaves: the sleeve, and nothing owed."""
        body = self.living_sleeve(key)
        self.account.db.last_character = None
        self.assertIsNone(self.account.check_available_slots(),
                          "harness: the slot check is meant to let staff past")
        return body

    def test_a_pick_goes_to_the_closing_node(self):
        self.finished_on_the_website()
        self.assertTrue(charcreate._has_its_sleeve_already(self.account))
        self.assertEqual(charcreate._respawn_process_choice(self.account, "1"),
                         "already_decanted")

    def test_the_decant_nodes_make_no_second_body(self):
        body = self.finished_on_the_website()
        self.pick(); self.insure()
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.session.puppet = None      # each step tried from out of character
        self.assertEqual(self.bodies_named("Ilse Varga I"), 0)
        self.account.ndb.charcreate_old_character = self.old
        self.assertIsNone(charcreate.respawn_flash_clone(self.account, ""))
        self.assertEqual(self.bodies_named("Jorge Jackson II"), 0)
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(self.session, body)])
        self.assertTrue(self.heard("A sleeve has already been decanted for you"), self.seen)

    def test_with_several_living_sleeves_they_are_woken_in_the_one_that_was_decanted(self):
        # #4005. Until then they were shown the list and woken in none.
        # Their other sleeve was played last. It is not the one the line
        # names, and not the one they wake in: it was not decanted for
        # them.
        other = self.finished_on_the_website("Web Other I")
        decanted = self.finished_on_the_website("Web Made I")
        self.account.db.sleeve_played_last = other
        self.account.db._last_puppet = other
        self.pick()
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.assertEqual(self.bodies_named("Ilse Varga I"), 0)
        self.puppet.assert_called_once_with(self.session, decanted)
        self.assertTrue(self.heard(
            "A sleeve has already been decanted for you: |cWeb Made I"),
            self.seen)
        self.assertFalse(self.heard("Web Other I"), self.seen)
        self.assertFalse(self.heard("You already have living sleeves"),
                         self.seen)

    def test_a_decant_whose_last_step_fails_ends_in_the_sleeve_it_made(self):
        # Staff owed a respawn beside another living sleeve, which was
        # played last. The sleeve is made, the waking fails, and the
        # closing step tries again: in the sleeve that was made.
        other = self.living_sleeve("Web Other I")
        self.account.db.sleeve_played_last = other
        self.account.db._last_puppet = other
        self.assertFalse(charcreate._has_its_sleeve_already(self.account))
        self.pick()
        self.puppet.side_effect = [RuntimeError("boom"), None]
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        made = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, made),
                          mock.call(self.session, made)])
        self.assertTrue(self.heard(
            "A sleeve has already been decanted for you: |cIlse Varga I"),
            self.seen)
        self.assertFalse(self.heard("Web Other I"), self.seen)

    def test_with_no_living_sleeve_left_the_closing_step_says_nothing_and_keeps_the_pointer(self):
        # Reached only if the sleeve goes (it is archived on the website)
        # in the moment after the question was asked. The menu's own
        # notes are cleared; what the menu's closing then does (it
        # disconnects the connection that typed, as for any menu
        # abandoned with no sleeve) is EvMenu's exit callback, not this
        # step.
        self.assertEqual(self.account.db.last_character, self.old)
        self.assertIsNone(charcreate.already_decanted(self.account, ""))
        self.assertEqual(self.seen, [])
        self.puppet.assert_not_called()
        self.assertEqual(self.account.db.last_character, self.old)
        self.assertIsNone(self.account.ndb.charcreate_data)

    def test_control_a_respawn_still_owed_beside_another_living_sleeve_is_made(self):
        # Staff may hold several sleeves. One dying while another lives is
        # still owed its respawn: the pointer the death set is still there.
        self.living_sleeve()
        self.assertEqual(self.account.db.last_character, self.old)
        self.assertFalse(charcreate._has_its_sleeve_already(self.account))
        self.pick()
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.assertEqual(self.bodies_named("Ilse Varga I"), 1)

    def test_control_with_no_living_sleeve_staff_decant_as_before(self):
        self.assertFalse(charcreate._has_its_sleeve_already(self.account))
        self.pick()
        self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        self.assertEqual(self.bodies_named("Ilse Varga I"), 1)


class EveryConnectionAtTheMenuIsWoken(_RespawnDoor):
    """Two connections on the account: the new sleeve wakes on the one
    that answered the menu first, not on the account's first (#3958),
    and then on the other (#3988)."""

    def test_a_template_sleeve(self):
        self.pick()
        with _two_connections(self, typed_on=self.session) as earlier:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(earlier, body)])

    def test_a_flash_clone(self):
        self.insure()
        with _two_connections(self, typed_on=self.session) as earlier:
            self.assertIsNone(charcreate.respawn_flash_clone(self.account, ""))
        body = ObjectDB.objects.get(db_key="Jorge Jackson II")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(earlier, body)])

    def test_a_connection_in_another_body_is_left_in_it(self):
        self.pick()
        with _two_connections(self, typed_on=self.session) as earlier:
            earlier.puppet = self.char2
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.puppet.assert_called_once_with(self.session, body)

    def test_control_with_no_note_of_who_typed_the_first_connection_is_woken_first(self):
        self.pick()
        with _two_connections(self) as earlier:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(earlier, body), mock.call(self.session, body)])

    # -- a connection that does not wake -----------------------------

    def _three_connections(self, wake):
        """The test's own connection typed; an earlier and a later one
        are at the menu too. *wake* stands in for `puppet_object`."""
        earlier, later = mock.Mock(puppet=None), mock.Mock(puppet=None)
        self.puppet.side_effect = wake
        self.account.ndb._evmenu = mock.Mock(_session=self.session)
        self.addCleanup(setattr, self.account.ndb, "_evmenu", None)
        return earlier, later, mock.patch.object(
            self.account.sessions, "all",
            return_value=[earlier, self.session, later])

    def test_one_of_the_others_failing_to_wake_stops_nothing(self):
        for which in ("the earlier one", "the later one"):
            with self.subTest(fails=which):
                self.puppet.reset_mock()
                self.session.puppet = None
                self.seen.clear()
                failing = []

                def wake(session, body):
                    if session is failing[0]:
                        raise RuntimeError("boom")
                    _put_in(session, body)

                earlier, later, connected = self._three_connections(wake)
                failing.append(earlier if which == "the earlier one" else later)
                other = later if which == "the earlier one" else earlier
                self.living_sleeve(f"Web Made {which.split()[1].title()} I")
                with connected, mock.patch(
                        "world.combat.debug.get_splattercast") as staff_channel:
                    charcreate._wake_in(self.account, self.account.active_sleeves[-1])
                body = self.account.active_sleeves[-1]
                self.assertEqual(self.puppet.call_args_list,
                                 [mock.call(self.session, body),
                                  mock.call(earlier, body), mock.call(later, body)])
                self.assertEqual([self.session.puppet, other.puppet], [body, body])
                self.assertIsNone(failing[0].puppet)
                # Noted for staff, and the one left out is told to
                # reconnect (#4004): that one, once, and nobody else.
                noted = [str(c.args[0]) for c
                         in staff_channel.return_value.msg.call_args_list]
                self.assertEqual(len(noted), 1, noted)
                self.assertIn("CHARCREATE_PUPPET_ERROR", noted[0])
                self.assertEqual(self.seen, ["|yReconnect to wake in it.|n"])
                self.assertEqual(self._told_to_reconnect(), [failing[0]])
                self.account.msg.reset_mock()

    def test_two_of_the_others_failing_are_each_told_once(self):
        def wake(session, sleeve):
            if session is not self.session:
                raise RuntimeError("boom")
            _put_in(session, sleeve)

        earlier, later, connected = self._three_connections(wake)
        body = self.living_sleeve()
        with connected, mock.patch(
                "world.combat.debug.get_splattercast") as staff_channel:
            charcreate._wake_in(self.account, body)
        self.assertEqual(self.session.puppet, body)
        self.assertEqual([earlier.puppet, later.puppet], [None, None])
        self.assertEqual(self._told_to_reconnect(), [earlier, later])
        self.assertEqual(self.seen, ["|yReconnect to wake in it.|n"] * 2)
        self.assertEqual(len(staff_channel.return_value.msg.call_args_list), 2)

    def test_control_when_every_connection_wakes_nobody_is_told(self):
        earlier, later, connected = self._three_connections(_put_in)
        body = self.living_sleeve()
        with connected, mock.patch(
                "world.combat.debug.get_splattercast") as staff_channel:
            charcreate._wake_in(self.account, body)
        self.assertEqual([self.session.puppet, earlier.puppet, later.puppet],
                         [body, body, body])
        self.assertEqual(staff_channel.return_value.msg.call_args_list, [])
        self.assertEqual(self.seen, [])

    def test_one_of_the_others_that_fails_once_it_is_in_the_sleeve_is_told_nothing(self):
        # `puppet_object` puts the connection in the body and then calls
        # the hook that looks at the room. If that hook fails, the
        # connection is in the sleeve: "reconnect to wake in it" would
        # not be true of it.
        failing = []

        def wake(session, sleeve):
            _put_in(session, sleeve)
            if session is failing[0]:
                raise RuntimeError("boom")

        earlier, later, connected = self._three_connections(wake)
        failing.append(later)
        body = self.living_sleeve()
        with connected, mock.patch(
                "world.combat.debug.get_splattercast") as staff_channel:
            charcreate._wake_in(self.account, body)
        self.assertEqual([self.session.puppet, earlier.puppet, later.puppet],
                         [body, body, body])
        noted = [str(c.args[0]) for c
                 in staff_channel.return_value.msg.call_args_list]
        self.assertEqual(len(noted), 1, noted)
        self.assertIn("CHARCREATE_PUPPET_ERROR", noted[0])
        self.assertEqual(self.seen, [])

    def test_a_decant_is_not_reported_as_failed_for_one_of_the_others(self):
        self.pick()
        failing = []

        def wake(session, body):
            if session is failing[0]:
                raise RuntimeError("boom")
            _put_in(session, body)

        earlier, later, connected = self._three_connections(wake)
        failing.append(earlier)
        with connected:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
            told = self._told_to_reconnect()
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual([self.session.puppet, later.puppet], [body, body])
        for line in ("Error creating character", "already been decanted"):
            self.assertFalse(self.heard(line), self.seen)
        # The one that did not wake is told to reconnect (#4004), and
        # only that one.
        self.assertEqual(told, [earlier])

    def test_when_the_one_that_typed_does_not_wake_neither_do_the_others(self):
        # What is then said goes to the account, and is true of each of
        # them: nobody is in the sleeve.
        self.pick()

        def wake(session, body):
            if session is self.session:
                raise RuntimeError("boom")
            _put_in(session, body)

        earlier, later, connected = self._three_connections(wake)
        with connected:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
            told = [c for c in self.account.msg.call_args_list
                    if "Reconnect to wake" in str(c.args[0] if c.args else "")]
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        # Tried once by the decant and once more by the closing step.
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(self.session, body)])
        self.assertEqual([earlier.puppet, later.puppet], [None, None])
        self.assertTrue(self.heard("Error creating character: boom"), self.seen)
        self.assertTrue(self.heard("A sleeve has already been decanted for you"))
        # Said to each connection that is not in the sleeve: all three.
        self.assertEqual(len(told), 1, self.seen)
        self.assertEqual(told[0].kwargs.get("session"), [earlier, self.session, later])

    def _told_to_reconnect(self):
        return [c.kwargs.get("session") for c in self.account.msg.call_args_list
                if "Reconnect to wake" in str(c.args[0] if c.args else "")]

    def test_reconnect_is_not_said_to_a_connection_that_is_playing_the_sleeve(self):
        # The sleeve was made elsewhere and another connection is in it
        # already (#3986). The one at the menu types, and does not wake.
        body = self.living_sleeve()

        def wake(session, sleeve):
            raise RuntimeError("boom")

        playing, later, connected = self._three_connections(wake)
        playing.puppet = body
        with connected:
            self.assertIsNone(charcreate.already_decanted(self.account, ""))
            told = self._told_to_reconnect()
        self.assertEqual(told, [[self.session, later]])

    def test_a_wake_that_fails_once_the_connection_is_in_the_sleeve(self):
        # `puppet_object` puts the connection in the body and then calls
        # the hook that looks at the room. If that hook fails, the one
        # that typed is in the sleeve: it is not told to reconnect, and
        # the others, who were not tried, are.
        body = self.living_sleeve()

        def wake(session, sleeve):
            _put_in(session, sleeve)
            raise RuntimeError("boom")

        earlier, later, connected = self._three_connections(wake)
        with connected:
            self.assertIsNone(charcreate.already_decanted(self.account, ""))
            told = self._told_to_reconnect()
        self.assertEqual(self.session.puppet, body)
        self.puppet.assert_called_once_with(self.session, body)
        self.assertEqual(told, [[earlier, later]])

    def test_through_a_decant_the_closing_step_then_wakes_the_others(self):
        # The same failure met by a step that decants: the closing step
        # skips the one that is in the sleeve and wakes the rest.
        self.pick()
        tries = []

        def wake(session, sleeve):
            tries.append(session)
            _put_in(session, sleeve)
            if len(tries) == 1:
                raise RuntimeError("boom")

        earlier, later, connected = self._three_connections(wake)
        with connected:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
            told = self._told_to_reconnect()
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(earlier, body),
                          mock.call(later, body)])
        self.assertEqual(told, [])

    def test_when_the_closing_step_wakes_it_the_others_follow(self):
        self.pick()
        tries = []

        def wake(session, body):
            tries.append(session)
            if session is self.session and tries.count(session) == 1:
                raise RuntimeError("boom")
            _put_in(session, body)

        earlier, later, connected = self._three_connections(wake)
        with connected:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual([self.session.puppet, earlier.puppet, later.puppet],
                         [body, body, body])
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(self.session, body),
                          mock.call(earlier, body), mock.call(later, body)])
        self.assertFalse(self.heard("Reconnect to wake"), self.seen)

    def test_a_refusal_evennia_makes_by_message_is_not_repeated_for_the_others(self):
        # `puppet_object` can refuse without raising: it tells the
        # account why and returns. Tried for each connection, each of
        # them would read it once per connection.
        self.pick()
        earlier, later, connected = self._three_connections(
            lambda session, body: None)
        with connected:
            self.assertIsNone(charcreate.respawn_finalize_template(self.account, ""))
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.puppet.assert_called_once_with(self.session, body)
        self.assertEqual([earlier.puppet, later.puppet], [None, None])

    def test_control_a_note_that_is_not_among_the_connections_is_not_used(self):
        # `_menu_session` uses the note only when it is among the
        # account's connections, as sessions compare. Stock sessions
        # compare by client address, so this stands for a note from
        # another address; a dropped connection from the same address
        # would still pass that check. That does not arise at a decant:
        # the command that runs the node has just noted who typed.
        self.insure()
        with _two_connections(self, typed_on=object()) as earlier:
            self.assertIsNone(charcreate.respawn_flash_clone(self.account, ""))
        body = ObjectDB.objects.get(db_key="Jorge Jackson II")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(earlier, body), mock.call(self.session, body)])


class TheFirstCharacterDoor(_Door):

    def setUp(self):
        super().setUp()
        self.account.ndb.charcreate_is_respawn = False
        self.account.ndb.charcreate_old_character = None
        self.account.ndb.charcreate_data = {
            'first_name': 'Vera', 'last_name': 'Halloway', 'sex': 'female',
            'height': 'tall', 'build': 'lean', 'hair_color': None,
            'hair_style': None, 'grit': 100, 'resonance': 50,
            'intellect': 90, 'motorics': 60}

    def test_a_name_taken_at_the_last_step_goes_back_to_the_name(self):
        create_object("typeclasses.characters.Character", key="Vera Halloway I",
                      location=self.room1)
        ret = charcreate.first_char_finalize(self.account, "")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn("FIRST name", ret[0])
        self.assertTrue(self.heard("That name was taken while you were deciding"), self.seen)
        self.assertEqual(self.bodies_named("Vera Halloway I"), 1, "a second body was made")
        self.assertEqual(list(self.account.active_sleeves), [])

        # The new name returns to the confirmation with the rest kept.
        data = self.account.ndb.charcreate_data
        self.assertEqual((data['sex'], data['grit'], data['height']), ('female', 100, 'tall'))
        self.assertIn("LAST name", charcreate.first_char_name_first(self.account, "Vera")[0])
        text, options = charcreate.first_char_name_last(self.account, "Hallows")
        self.assertIn("FINAL CONFIRMATION", text)
        self.assertIn("Vera Hallows", text)
        self.assertIn("100", text)
        self.assertNotIn('renaming', self.account.ndb.charcreate_data)

    def test_control_a_first_pass_goes_on_to_the_next_question(self):
        text, _ = charcreate.first_char_name_last(self.account, "Hallows")
        self.assertIn("BIOLOGICAL CONFIGURATION", text)

    def test_any_other_failure_shows_the_confirmation_again_and_leaves_no_body(self):
        with mock.patch("world.manifest.ensure_manifest",
                        side_effect=RuntimeError("boom")):
            ret = charcreate.first_char_finalize(self.account, "")
        self.assertTrue(_is_node(ret), "the node returned %r, which closes the menu" % (ret,))
        self.assertIn("FINAL CONFIRMATION", ret[0])
        self.assertTrue(self.heard("Error creating character: boom"), self.seen)
        self.assertEqual(self.bodies_named("Vera Halloway I"), 0, "the part-made body was left")
        self.assertEqual(list(self.account.active_sleeves), [])
        # ...so the retry is not refused for want of a slot.
        self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        self.assertEqual(self.bodies_named("Vera Halloway I"), 1)

    def test_a_first_character_made_elsewhere_is_woken_not_made_twice(self):
        body = self.living_sleeve()
        self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        self.assertEqual(self.bodies_named("Vera Halloway I"), 0)
        self.puppet.assert_called_once_with(self.session, body)
        self.assertTrue(self.heard("A sleeve has already been decanted for you"), self.seen)

    def test_staff_whose_first_character_was_made_elsewhere_are_woken_too(self):
        # The slot limit does not apply to staff (#3971): the question is
        # whether there is a decant left to make.
        self.account.permissions.add("Developer")
        body = self.living_sleeve()
        self.assertIsNone(self.account.check_available_slots())
        self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        self.assertEqual(self.bodies_named("Vera Halloway I"), 0)
        self.puppet.assert_called_once_with(self.session, body)

    def test_a_failure_after_the_sleeve_exists_ends_the_menu_in_it(self):
        self.puppet.side_effect = [RuntimeError("boom"), None]
        self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        self.assertEqual(self.bodies_named("Vera Halloway I"), 1, "the finished sleeve was removed")
        self.assertEqual(self.puppet.call_count, 2)

    def test_with_two_connections_the_one_that_typed_is_woken_first(self):
        with _two_connections(self, typed_on=self.session) as earlier:
            self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        body = ObjectDB.objects.get(db_key="Vera Halloway I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(earlier, body)])

    def test_control_with_no_note_of_who_typed_the_first_connection_is_woken_first(self):
        with _two_connections(self) as earlier:
            self.assertIsNone(charcreate.first_char_finalize(self.account, ""))
        body = ObjectDB.objects.get(db_key="Vera Halloway I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(earlier, body), mock.call(self.session, body)])


class TheRealMenu(_RespawnDoor):
    """The same, through stock EvMenu: what the menu does with the return."""

    def setUp(self):
        super().setUp()
        templates = self.account.ndb.charcreate_data['templates']
        charcreate.start_character_creation(self.account, is_respawn=True,
                                            old_character=self.old)
        self.menu = self.account.ndb._evmenu
        self.assertIsNotNone(self.menu, "harness: the menu did not start")
        # start_character_creation resets the data; fix the three sleeves.
        self.account.ndb.charcreate_data['templates'] = templates
        # EvMenu notes the session behind each line of input; none has
        # been typed yet.
        self.menu._session = self.session
        self.kick = mock.Mock()
        patcher = mock.patch.object(self.session.sessionhandler, "disconnect", self.kick)
        patcher.start(); self.addCleanup(patcher.stop)

    def tearDown(self):
        # Before the account goes, and while `kick` still stands in for
        # the real disconnect.
        menu = self.account.ndb._evmenu
        if menu:
            menu.close_menu()
        super().tearDown()

    def test_control_a_menu_closed_with_no_sleeve_drops_the_session(self):
        # What the bare node name used to cause; proves `kick` would see it.
        self.menu.close_menu()
        self.assertEqual(self.kick.call_count, 1)

    def test_a_failed_decant_leaves_the_menu_open_at_the_choice(self):
        with mock.patch("commands.charcreate.create_character_from_template",
                        side_effect=Exception("boom")) as create:
            self.menu.parse_input("1")
            self.menu.parse_input("y")
            self.assertEqual(create.call_count, 1)
            self.assertIs(self.account.ndb._evmenu, self.menu, "the menu closed")
            self.kick.assert_not_called()
            self.assertFalse(self.heard("respawn_welcome"), "a node name was printed")
            self.assertTrue(self.heard("Error creating character: boom"), self.seen)

            # A stray key at the re-shown choice must not run the decant again.
            self.menu.parse_input("9")
            self.assertEqual(create.call_count, 1, "an invalid choice ran the decant again")
            self.assertEqual(self.menu.nodename, "respawn_welcome")
            self.assertIs(self.account.ndb._evmenu, self.menu)

        # ...and a real pick from there still works.
        self.menu.parse_input("2")
        self.menu.parse_input("y")
        self.assertEqual(self.bodies_named("Mara Quill I"), 1)
        self.assertIsNone(self.account.ndb._evmenu, "the menu did not close after the decant")
        self.kick.assert_not_called()

    def test_answered_from_a_second_connection_the_sleeve_wakes_there_first(self):
        # The menu was started for one connection and is answered from
        # another, through the command stock EvMenu puts on the account:
        # that command is what notes who typed.
        from evennia.utils.evmenu import CmdEvMenuNode
        started_on = mock.Mock(puppet=None)
        self.menu._session = started_on
        with mock.patch.object(self.account.sessions, "all",
                               return_value=[started_on, self.session]):
            for line in ("1", "y"):
                cmd = CmdEvMenuNode()
                cmd.caller, cmd.session, cmd.raw_string = (
                    self.account, self.session, line)
                cmd.func()
        self.assertIsNone(self.account.ndb._evmenu, "the menu did not close")
        body = ObjectDB.objects.get(db_key="Ilse Varga I")
        self.assertEqual(self.puppet.call_args_list,
                         [mock.call(self.session, body), mock.call(started_on, body)])
        self.kick.assert_not_called()

    def test_a_sleeve_made_elsewhere_closes_the_menu_and_wakes_them(self):
        body = self.living_sleeve()
        self.menu.parse_input("1")
        self.assertIsNone(self.account.ndb._evmenu, "the menu stayed open")
        self.puppet.assert_called_once_with(self.session, body)
        self.kick.assert_not_called()
        self.assertEqual(self.bodies_named("Ilse Varga I"), 0)


class RandomSleevesAvoidNamesInUse(EvenniaTest):

    def _draws(self, *names):
        """`random.choice` that hands out these values first, in order,
        whenever one of them is on offer, and is itself otherwise."""
        import random
        queue = list(names)
        real = random.choice

        def choice(seq):
            if queue and queue[0] in seq:
                return queue.pop(0)
            return real(seq)
        return mock.patch("commands.charcreate.random.choice", side_effect=choice)

    def test_a_name_in_use_is_drawn_again(self):
        from world.namebank import FIRST_NAMES_MALE, LAST_NAMES
        first, other_first = FIRST_NAMES_MALE[0], FIRST_NAMES_MALE[1]
        last, other_last = LAST_NAMES[0], LAST_NAMES[1]
        create_object("typeclasses.characters.Character", key=f"{first} {last} II",
                      location=self.room1)
        with self._draws('male', first, last, other_first, other_last):
            template = charcreate.generate_random_template()
        self.assertEqual(template['name'], f"{other_first} {other_last}")

    def test_an_npcs_name_is_drawn_again(self):
        """#3952: an NPC is keyed without a numeral."""
        from world.namebank import FIRST_NAMES_MALE, LAST_NAMES
        first, other_first = FIRST_NAMES_MALE[0], FIRST_NAMES_MALE[1]
        last, other_last = LAST_NAMES[0], LAST_NAMES[1]
        create_object("typeclasses.llm_npc.LLMNpc", key=f"{first} {last}",
                      location=self.room1)
        with self._draws('male', first, last, other_first, other_last):
            template = charcreate.generate_random_template()
        self.assertEqual(template['name'], f"{other_first} {other_last}")

    def test_control_a_free_name_stands_on_the_first_draw(self):
        from world.namebank import FIRST_NAMES_MALE, LAST_NAMES
        first, last = FIRST_NAMES_MALE[0], LAST_NAMES[0]
        with self._draws('male', first, last):
            template = charcreate.generate_random_template()
        self.assertEqual(template['name'], f"{first} {last}")

    def test_it_stops_drawing_when_every_name_is_taken(self):
        from world import namebank
        with mock.patch("commands.charcreate.name_is_taken", return_value=True) as taken:
            template = charcreate.generate_random_template()
        self.assertEqual(taken.call_count, namebank.NAME_DRAWS)
        self.assertTrue(template['first_name'] and template['last_name'])
