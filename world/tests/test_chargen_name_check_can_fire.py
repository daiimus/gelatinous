"""The name check compares what the game stores (#2550), and an implant
is not a consumable (#2568).

## #2550 — a check against a string nothing is stored under

`validate_name` asked for `db_key__iexact="First Last"`. Nothing is ever
stored under that: `build_name_from_death_count` appends a Roman
numeral, so the first sleeve is keyed `"First Last I"`. The two differ
**by construction**, so the friendly in-menu check could never fire
against a telnet-created character — and the collision surfaced 1300
lines later as a raw exception string at the confirmation node, which
routed back to confirmation rather than to the name prompt. Nothing the
player could do from there changed the name.

The check now compares on the **base** name, using the same regex
`build_name_from_death_count` strips with, so "First Last" reads as
taken whether the existing sleeve is I, II or XIV.

The late failure keeps its dead end for genuine errors, but a name
collision — the one failure a player can act on — now says so and
returns to the name prompt.

## #2568 — an implant is not a consumable

13 of the 101 live medical items carry no `uses_left` (verified against
the DB while fixing: the same 13 carry no `medical_type` either — they
are cyberware, `is_medical_item` without being something you spend).

The second half of this file, the #2568 implant readout regression, left
with `medlist` and `refillmed` under #3728 (2026-10-09).

## #3952: an NPC's name is taken too

The check asked `Character.objects.filter`, which looks at the one
typeclass, and the colony's NPCs are `LLMNpc`, a subclass. So a new
player could take an NPC's first and last name. Owner, 2026-11-29, to
refusing it with the message a player's name gets: "I concur".

The check now asks every object by key and decides by class. The last
test in `TestAnNpcsNameIsTaken` is why it does not use `filter_family`:
that knows only the subclasses the process has imported so far.
"""
from unittest import mock

from evennia import create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from commands import charcreate
from commands.charcreate import (
    build_name_from_death_count, name_is_taken, validate_name,
)


class TestTheNameCheckCanFire(EvenniaCommandTest):
    def existing(self, key):
        return create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)

    def test_a_first_sleeve_blocks_the_base_name(self):
        self.existing("Jon Smith I")
        ok, msg = validate_name("Jon Smith")
        self.assertFalse(ok, "the check never fired")
        self.assertIn("taken", msg)

    def test_a_later_sleeve_blocks_it_too(self):
        self.existing("Jon Smith XIV")
        self.assertFalse(validate_name("Jon Smith")[0])

    def test_it_is_case_insensitive(self):
        self.existing("Jon Smith I")
        self.assertFalse(validate_name("jon smith")[0])

    def test_an_unused_name_is_still_free(self):
        self.existing("Jon Smith I")
        self.assertTrue(validate_name("Vera Halloway")[0])

    def test_a_longer_name_is_not_a_collision(self):
        """"Jon Smith" must not be blocked by "Jon Smithers II"."""
        self.existing("Jon Smithers II")
        self.assertTrue(validate_name("Jon Smith")[0])

    def test_the_stored_form_really_does_carry_a_numeral(self):
        """The premise: what chargen validates and what it stores."""
        self.assertEqual(build_name_from_death_count("Jon Smith", 1),
                         "Jon Smith I")

    def test_a_bare_stored_name_still_blocks(self):
        """Legacy keys with no numeral are still matched exactly."""
        self.existing("Jon Smith")
        self.assertFalse(validate_name("Jon Smith")[0])


TAKEN = "That name is already taken."


class _Caller:
    """Stand-in for the account in the name nodes, which touch only
    `.ndb.charcreate_data` and `.msg`."""
    class _NDB:
        def __init__(self):
            self.charcreate_data = {}

    def __init__(self):
        self.ndb = _Caller._NDB()
        self.seen = []

    def msg(self, text=None, **kw):
        if text is not None:
            self.seen.append(text)


class TestAnNpcsNameIsTaken(EvenniaTest):
    """#3952. The names here belong to nobody in the game."""

    def npc(self, key):
        return create_object("typeclasses.llm_npc.LLMNpc", key=key,
                             location=self.room1)

    def test_control_the_name_is_free_while_no_npc_has_it(self):
        self.assertEqual(validate_name("Odile Varga"), (True, None))

    def test_an_npcs_name_is_refused_with_the_standing_message(self):
        self.npc("Odile Varga")
        self.assertEqual(validate_name("Odile Varga"), (False, TAKEN))

    def test_it_is_case_insensitive(self):
        self.npc("Odile Varga")
        self.assertFalse(validate_name("odile varga")[0])

    def test_an_npc_keyed_with_a_numeral_holds_the_base_name(self):
        self.npc("Odile Varga II")
        self.assertFalse(validate_name("Odile Varga")[0])

    def test_a_longer_npc_name_is_not_a_collision(self):
        self.npc("Odile Vargas")
        self.npc("Odile Varga Reyes")
        self.assertTrue(validate_name("Odile Varga")[0])

    def test_a_thing_with_that_name_is_not_somebody(self):
        """Decided by class: an item keyed like a person holds no name."""
        create_object("typeclasses.items.Item", key="Odile Varga",
                      location=self.room1)
        create_object("typeclasses.items.Item", key="Odile Varga II",
                      location=self.room1)
        self.assertTrue(validate_name("Odile Varga")[0])

    def test_a_players_name_is_still_taken(self):
        create_object("typeclasses.characters.Character", key="Odile Varga I",
                      location=self.room1)
        self.assertEqual(validate_name("Odile Varga"), (False, TAKEN))

    def test_the_telnet_prompt_refuses_it_and_asks_again(self):
        self.npc("Odile Varga")
        caller = _Caller()
        caller.ndb.charcreate_data["first_name"] = "Odile"
        ret = charcreate.first_char_name_last(caller, "Varga")
        self.assertIsInstance(ret, tuple, "the menu closed on a refused name")
        self.assertEqual(caller.seen, [f"|r{TAKEN}|n"])
        self.assertNotIn("last_name", caller.ndb.charcreate_data)

    def test_control_the_telnet_prompt_takes_a_free_name(self):
        caller = _Caller()
        caller.ndb.charcreate_data["first_name"] = "Odile"
        charcreate.first_char_name_last(caller, "Varga")
        self.assertEqual(caller.seen, [])
        self.assertEqual(caller.ndb.charcreate_data["last_name"], "Varga")

    def _form(self, first, last):
        from web.website.forms import CharacterForm
        from world.identity import BUILDS, HEIGHTS
        return CharacterForm(data={
            "first_name": first, "last_name": last, "sex": "male",
            "desc": "", "grit": 75, "resonance": 75, "intellect": 75,
            "motorics": 75, "height": HEIGHTS[0], "build": BUILDS[0],
        })

    def test_the_websites_form_refuses_it(self):
        self.npc("Odile Varga")
        form = self._form("Odile", "Varga")
        self.assertFalse(form.is_valid())
        self.assertEqual(list(form.non_field_errors()), [TAKEN])

    def test_control_the_websites_form_takes_a_free_name(self):
        form = self._form("Odile", "Varga")
        self.assertTrue(form.is_valid(), form.errors)

    def test_it_does_not_depend_on_which_classes_are_imported(self):
        """A process that has not imported the NPC class yet (a shell, a
        server just started) has a `Character` with no subclasses to
        list. The name is taken there too."""
        from typeclasses.characters import Character
        self.npc("Odile Varga")
        with mock.patch.object(Character, "__subclasses__", return_value=[]):
            self.assertEqual(
                Character.objects.filter_family(db_key="Odile Varga").count(), 0,
                "the stand-in for an unimported NPC class is not working")
            self.assertTrue(name_is_taken("Odile Varga"))
