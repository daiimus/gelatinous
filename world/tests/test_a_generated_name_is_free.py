"""A name the game picks is one nobody has (#3955).

Names stay unique (#3950), and a new player cannot take an NPC's name
(#3952). The other direction was open: the game makes new residents and
civilians on its own, each with a random first and last name from the
name bank, and nothing looked at the names already in use.

Owner, 2026-11-29, asked about a new resident whose random name is one a
player already has, and one whose random name is another NPC's, with the
recommendation that the game pick another name in both cases:
"1. Recommendation is valid. 2. Also valid. Good suff."

`world.namebank.draw_free_name` is what the game's code draws a name
with. The random respawn sleeves (`generate_random_template`) use it
too; their tests are in `test_a_failed_decant_keeps_the_menu.py`.

Every draw in these tests is fixed, or the assertion is on what the
generator asked about, so no test depends on which name came up.
"""
import random
from unittest import mock

from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from world import namebank
from world.namebank import FIRST_NAMES_MALE, LAST_NAMES, draw_free_name

PLAYER = "typeclasses.characters.Character"
NPC = "typeclasses.llm_npc.LLMNpc"

FIRST, OTHER_FIRST = FIRST_NAMES_MALE[0], FIRST_NAMES_MALE[1]
LAST, OTHER_LAST = LAST_NAMES[0], LAST_NAMES[1]


def _draws(*names):
    """`random.choice` that hands out these values first, in order,
    whenever one of them is on offer, and is itself otherwise."""
    queue = list(names)
    real = random.choice

    def choice(seq):
        if queue and queue[0] in seq:
            return queue.pop(0)
        return real(seq)
    return mock.patch("world.namebank.random.choice", side_effect=choice)


class TheDraw(EvenniaTest):

    def test_control_a_free_name_stands_on_the_first_draw(self):
        with _draws(FIRST, LAST):
            self.assertEqual(draw_free_name(FIRST_NAMES_MALE), (FIRST, LAST))

    def test_a_players_name_is_drawn_again(self):
        create_object(PLAYER, key=f"{FIRST} {LAST} II", location=self.room1)
        with _draws(FIRST, LAST, OTHER_FIRST, OTHER_LAST):
            self.assertEqual(draw_free_name(FIRST_NAMES_MALE),
                             (OTHER_FIRST, OTHER_LAST))

    def test_an_npcs_name_is_drawn_again(self):
        create_object(NPC, key=f"{FIRST} {LAST}", location=self.room1)
        with _draws(FIRST, LAST, OTHER_FIRST, OTHER_LAST):
            self.assertEqual(draw_free_name(FIRST_NAMES_MALE),
                             (OTHER_FIRST, OTHER_LAST))

    def test_only_the_whole_name_has_to_be_free(self):
        """Sharing a first name, or a last name, with somebody is fine."""
        create_object(PLAYER, key=f"{FIRST} {OTHER_LAST} I", location=self.room1)
        create_object(NPC, key=f"{OTHER_FIRST} {LAST}", location=self.room1)
        with _draws(FIRST, LAST):
            self.assertEqual(draw_free_name(FIRST_NAMES_MALE), (FIRST, LAST))

    def test_it_stops_drawing_when_every_name_is_taken(self):
        with mock.patch("commands.charcreate.name_is_taken",
                        return_value=True) as taken:
            first, last = draw_free_name(FIRST_NAMES_MALE)
        self.assertEqual(taken.call_count, namebank.NAME_DRAWS)
        self.assertIn(first, FIRST_NAMES_MALE)
        self.assertIn(last, LAST_NAMES)

    def test_the_last_names_can_be_given(self):
        self.assertEqual(draw_free_name(["Odile"], ["Varga"]),
                         ("Odile", "Varga"))


class TheGeneratorsAskIt(EvenniaTest):
    """Each generator is run for real. The name check is stood in for,
    so the test knows which names were asked about without fixing the
    generator's other random picks."""

    def _asking(self, taken_first):
        """The names asked about, and a stand-in for the name check that
        calls the first one taken (or none)."""
        asked = []

        def taken(name):
            asked.append(name)
            return taken_first and len(asked) == 1
        return asked, mock.patch("commands.charcreate.name_is_taken",
                                 side_effect=taken)

    # --- a civilian (the director's pool, and @spawnmob) ------------------

    def _civilian(self):
        from world.director import civilians
        npc = civilians.spawn_civilian("addict", self.room1)
        self.assertIsNotNone(npc, "spawn_civilian made nobody")
        return npc

    def test_a_civilian_is_not_made_under_a_name_in_use(self):
        asked, stand_in = self._asking(taken_first=True)
        with stand_in:
            npc = self._civilian()
        self.assertEqual(len(asked), 2)
        self.assertEqual(npc.key, asked[1])

    def test_control_a_civilian_keeps_a_free_first_draw(self):
        asked, stand_in = self._asking(taken_first=False)
        with stand_in:
            npc = self._civilian()
        self.assertEqual(len(asked), 1)
        self.assertEqual(npc.key, asked[0])

    # --- a new resident (the population keeper) ---------------------------

    def _resident(self):
        from evennia.utils.search import search_object
        from world.souls import population
        self.room1.key = "The Brackett Arms - Lobby"
        kiosk = create_object("typeclasses.objects.Object", key="a kiosk",
                              location=self.room1)

        def search(query, *args, **kwargs):
            if query == "#5640":
                return [kiosk]
            return search_object(query, *args, **kwargs)

        with mock.patch.object(population, "search_object", side_effect=search), \
                mock.patch.object(population, "roll_person"), \
                mock.patch.object(population, "_dress_arrival"), \
                mock.patch("world.rental.assign_cube"), \
                mock.patch("world.rental.residence_of", return_value=None), \
                mock.patch("world.souls.engine.ensoul"):
            npc = population.generate_resident()
        self.assertIsNotNone(npc, "generate_resident made nobody")
        return npc

    def test_a_resident_is_not_made_under_a_name_in_use(self):
        asked, stand_in = self._asking(taken_first=True)
        with stand_in:
            npc = self._resident()
        self.assertEqual(len(asked), 2)
        self.assertEqual(npc.key, asked[1])
        self.assertEqual(dict(npc.db.llm_persona)["name"], asked[1])

    def test_control_a_resident_keeps_a_free_first_draw(self):
        asked, stand_in = self._asking(taken_first=False)
        with stand_in:
            npc = self._resident()
        self.assertEqual(len(asked), 1)
        self.assertEqual(npc.key, asked[0])

    # --- a successor (not wired into the game; kept in step) --------------

    def test_a_successor_is_not_made_under_a_name_in_use(self):
        from world.npcs.blueprints import build_successor
        asked, stand_in = self._asking(taken_first=True)
        with stand_in:
            npc = build_successor("butcher_ottilie", self.room1)
        self.assertEqual(len(asked), 2)
        self.assertEqual(npc.key, asked[1])

    # --- end to end, no stand-in ------------------------------------------

    def test_a_civilian_next_to_a_player_of_that_name(self):
        """The real check against a real player's sleeve. The civilian's
        sex, and so its first-name bank, is random: a first name from
        each bank is taken, under every last name the draw may reach
        first."""
        from world.namebank import FIRST_NAMES_FEMALE
        female = FIRST_NAMES_FEMALE[0]
        create_object(PLAYER, key=f"{FIRST} {LAST} I", location=self.room1)
        create_object(PLAYER, key=f"{female} {LAST} I", location=self.room1)
        real = random.choice
        handed = []

        def choice(seq):
            # The first first-name and the first last-name draw are the
            # taken ones; every later draw is the real thing.
            if seq is FIRST_NAMES_MALE and FIRST not in handed:
                handed.append(FIRST)
                return FIRST
            if seq is FIRST_NAMES_FEMALE and female not in handed:
                handed.append(female)
                return female
            if seq is LAST_NAMES and LAST not in handed:
                handed.append(LAST)
                return LAST
            return real(seq)

        with mock.patch("world.namebank.random.choice", side_effect=choice):
            npc = self._civilian()
        self.assertIn(LAST, handed, "the taken name was never drawn")
        self.assertNotIn(npc.key, (f"{FIRST} {LAST}", f"{female} {LAST}"))
