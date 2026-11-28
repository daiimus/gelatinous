"""
Characterization tests for the throw system (issue #471).

These tests pin the **user-confirmed-correct behavior** of the throw
system.  Written against the original monolithic ``CmdThrow`` (step
1), they now target the split layout (step 2): parsing / validation /
announcements in ``commands/CmdThrow.py``, physics in
``world/combat/throwing.py``.  The assertions are the contract — the
restructure moved the seams, not the behavior.

Notable behaviors documented here:

* **Dedicated throwing weapons never take the utility flight path.**
  Targeted throws redirect to the ``attack`` command; untargeted
  ones get a guidance message.  The old unreachable
  ``is_weapon=True`` flight plumbing was deleted in step 2;
  ``resolve_weapon_hit`` survives as the sticky grenade's
  stick/bounce/damage resolver.  (Ammo tracking for thrown weapons
  and guns is a future feature.)
* **The ndb semantics matter.**  Evennia's ndb handler returns
  ``None`` for unset attributes (never raises), so value checks —
  not ``hasattr`` — are what gate the flight lifecycle.  The ``Bag``
  stub below mimics this exactly.
* **Catch must cancel the flight timer.**  Step 1 fixed the
  ``room=`` → ``location=`` TypeError that aborted catch cleanup;
  the success-path test pins the full repaired flow.

Run via::

    evennia test --keepdb world.tests.test_throw_characterization
"""

from unittest import TestCase, mock
from unittest.mock import MagicMock, patch

from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from world.combat.constants import (
    DB_CHAR,
    DB_GRAPPLED_BY_DBREF,
    MSG_THROW_ARRIVAL,
    MSG_THROW_ARRIVAL_TARGETED_VICTIM,
    MSG_THROW_FLIGHT_SAMEROOM_TARGET_VICTIM,
    MSG_THROW_GRAPPLED,
    MSG_THROW_INVALID_DIRECTION,
    MSG_THROW_LANDING_ROOM,
    MSG_THROW_NO_AIM_CROSS_ROOM,
    MSG_THROW_NO_HANDS,
    MSG_THROW_OBJECT_NOT_FOUND,
    MSG_THROW_OBJECT_NOT_WIELDED,
    MSG_THROW_UTILITY_BOUNCE_VICTIM,
    MSG_PULL_ALREADY_PULLED,
    MSG_PULL_NO_PIN_REQUIRED,
    MSG_PULL_NOT_EXPLOSIVE,
    MSG_CATCH_NO_FREE_HANDS,
    MSG_CATCH_OBJECT_NOT_FOUND,
    NDB_COMBAT_HANDLER,
    NDB_COUNTDOWN_REMAINING,
    NDB_FLYING_OBJECTS,
    NDB_PROXIMITY,
    NDB_PROXIMITY_UNIVERSAL,
    THROW_FLIGHT_TIME,
)
from world.combat import throwing
from world.combat.proximity import (
    clear_proximity_on_room_change,
    establish_proximity,
)


# ===================================================================
# Evennia-faithful stubs
# ===================================================================


class Bag:
    """Attribute holder mimicking Evennia's db/ndb handlers.

    Unset attributes read as ``None`` (so ``hasattr`` is always
    True, exactly like production), and deleting an unset attribute
    is silent.
    """

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __getattr__(self, name):
        return None

    def __delattr__(self, name):
        self.__dict__.pop(name, None)


def make_room(key="room"):
    room = MagicMock()
    room.key = key
    room.ndb = Bag()
    room.contents = []
    return room


def make_obj(key="rock", **db_fields):
    obj = MagicMock()
    obj.key = key
    obj.db = Bag(**db_fields)
    obj.ndb = Bag()
    return obj


def make_caller(room=None, hands=None):
    caller = MagicMock()
    caller.key = "Thrower"
    caller.db = Bag()
    caller.ndb = Bag()
    caller.location = room if room is not None else make_room()
    caller.hands = hands if hands is not None else {"left": None, "right": None}
    caller.search = MagicMock(return_value=[])
    return caller


def make_throw_cmd(caller, args=""):
    from commands.CmdThrow import CmdThrow

    cmd = CmdThrow()
    cmd.caller = caller
    cmd.args = args
    cmd.parse()
    return cmd


def caller_messages(caller):
    return [str(c.args[0]) for c in caller.msg.call_args_list if c.args]


class RealHandsTest(EvenniaTest):
    """A real character holding real items.

    The commands find what is named with the core matcher
    (``Character.search``, #3783), which matches database objects, so
    the tests that need an item FOUND cannot use MagicMock items or a
    mocked ``search``. ``char2`` is the caller: ``char1`` is a Developer
    in EvenniaTest, which changes the #dbref and key-match branches.
    """

    def setUp(self):
        super().setUp()
        self.caller = self.char2
        self.caller.msg = MagicMock()

    def item(self, key, location=None, **db_fields):
        obj = create_object(
            "typeclasses.items.Item", key=key, location=location or self.caller
        )
        for name, value in db_fields.items():
            obj.attributes.add(name, value)
        return obj

    def hold(self, right=None, left=None):
        self.caller.hands = {"right_hand": right, "left_hand": left}


# ===================================================================
# Parsing — the four syntaxes
# ===================================================================


class TestThrowParsing(TestCase):
    """``parse()`` routes the four documented syntaxes."""

    def parse(self, args):
        cmd = make_throw_cmd(make_caller(), args)
        return cmd

    def test_at_target(self):
        cmd = self.parse("knife at bob")
        self.assertEqual(cmd.throw_type, "at_target")
        self.assertEqual(cmd.object_name, "knife")
        self.assertEqual(cmd.target_name, "bob")

    def test_to_direction(self):
        cmd = self.parse("grenade to north")
        self.assertEqual(cmd.throw_type, "to_direction")
        self.assertEqual(cmd.object_name, "grenade")
        self.assertEqual(cmd.direction, "north")

    def test_to_here(self):
        cmd = self.parse("keys to here")
        self.assertEqual(cmd.throw_type, "to_here")
        self.assertEqual(cmd.object_name, "keys")

    def test_at_here_converts_to_to_here(self):
        """'throw knife at here' is treated as 'to here'."""
        cmd = self.parse("knife at here")
        self.assertEqual(cmd.throw_type, "to_here")
        self.assertIsNone(cmd.target_name)

    def test_bare_object_is_fallback(self):
        cmd = self.parse("rock")
        self.assertEqual(cmd.throw_type, "fallback")
        self.assertEqual(cmd.object_name, "rock")

    def test_object_containing_at_substring_not_split(self):
        """'combat knife' does not trigger the ' at ' split."""
        cmd = self.parse("combat knife")
        self.assertEqual(cmd.throw_type, "fallback")
        self.assertEqual(cmd.object_name, "combat knife")

    def test_empty_args_short_circuits_func(self):
        caller = make_caller()
        cmd = make_throw_cmd(caller, "")
        cmd.func()
        self.assertIn("Throw what?", caller_messages(caller)[0])


# ===================================================================
# Object validation — get_object_to_throw
# ===================================================================


class TestGetObjectToThrow(TestCase):
    def test_no_hands_at_all(self):
        caller = make_caller(hands={})
        cmd = make_throw_cmd(caller, "rock")
        self.assertIsNone(cmd.get_object_to_throw())
        self.assertIn(MSG_THROW_NO_HANDS, caller_messages(caller))

    def test_object_nowhere(self):
        caller = make_caller(hands={"right": None})
        caller.search = MagicMock(return_value=[])
        cmd = make_throw_cmd(caller, "rock")
        self.assertIsNone(cmd.get_object_to_throw())
        self.assertIn(
            MSG_THROW_OBJECT_NOT_FOUND.format(object="rock"),
            caller_messages(caller),
        )


class TestGetObjectToThrowFromRealHands(RealHandsTest):
    def test_wielded_object_found_by_a_word_of_its_key(self):
        rock = self.item("heavy rock")
        self.hold(right=rock)
        cmd = make_throw_cmd(self.caller, "rock")
        self.assertIs(cmd.get_object_to_throw(), rock)

    def test_in_inventory_but_not_wielded(self):
        self.item("rock")
        self.hold()
        cmd = make_throw_cmd(self.caller, "rock")
        self.assertIsNone(cmd.get_object_to_throw())
        self.assertIn(
            MSG_THROW_OBJECT_NOT_WIELDED.format(object="rock"),
            caller_messages(self.caller),
        )

    def test_grappled_thrower_blocked(self):
        rock = self.item("rock")
        self.hold(right=rock)
        handler = MagicMock()
        handler.db.combatants = [
            {DB_CHAR: self.caller, DB_GRAPPLED_BY_DBREF: 99},
        ]
        setattr(self.caller.ndb, NDB_COMBAT_HANDLER, handler)
        try:
            cmd = make_throw_cmd(self.caller, "rock")
            self.assertIsNone(cmd.get_object_to_throw())
        finally:
            setattr(self.caller.ndb, NDB_COMBAT_HANDLER, None)
        self.assertIn(MSG_THROW_GRAPPLED, caller_messages(self.caller))

    def test_expired_grenade_explodes_in_hand(self):
        """A held grenade whose countdown hit zero detonates instead of
        being thrown.

        The CONFIRMED BEHAVIOUR is unchanged — it goes off in your hand
        rather than leaving it, and the blast catches you.

        What changed is the MECHANISM (#2555). This used to assert a
        hand-rolled explosion inside the validator: `take_damage` on the
        thrower and `grenade.delete()`, directly. That path skipped the
        dud roll, the room broadcast, bystander damage and the chain
        cascade, and deleted an object a live timer still referenced.

        It now routes through `explode_standalone_grenade`, which reads
        the grenade's location — `get_explosion_room` resolves
        `grenade.location = character` to that character's room — so the
        thrower is still caught, along with everyone else standing
        there. Asserting the ROUTE rather than the internals, because
        the internals were the defect.
        """
        grenade = self.item(
            "grenade", is_explosive=True, blast_damage=12, damage_type="blast"
        )
        setattr(grenade.ndb, NDB_COUNTDOWN_REMAINING, 0)
        self.hold(right=grenade)
        cmd = make_throw_cmd(self.caller, "grenade")
        with mock.patch(
            "commands.explosion_utils.explode_standalone_grenade"
        ) as detonate, patch.object(
            self.caller, "take_damage"
        ) as take_damage, patch.object(grenade, "delete") as delete:
            self.assertIsNone(cmd.get_object_to_throw())
        detonate.assert_called_once_with(grenade)
        # The validator no longer does the explosion itself.
        take_damage.assert_not_called()
        delete.assert_not_called()

# ===================================================================
# Dedicated throwing weapons — redirect, never flight
# ===================================================================


class TestThrowingWeaponRedirect(RealHandsTest):
    """``is_throwing_weapon`` objects redirect to ``attack`` and
    never enter the utility flight path."""

    def held_knife(self):
        knife = self.item("knife", is_throwing_weapon=True)
        self.hold(right=knife)
        return knife

    def test_targeted_weapon_throw_invokes_attack(self):
        self.held_knife()
        cmd = make_throw_cmd(self.caller, "knife at bob")
        with patch.object(self.caller, "execute_cmd") as execute_cmd:
            cmd.func()
        execute_cmd.assert_called_once_with("attack bob")

    def test_untargeted_weapon_throw_gets_guidance(self):
        self.held_knife()
        cmd = make_throw_cmd(self.caller, "knife")
        with patch.object(self.caller, "execute_cmd") as execute_cmd:
            cmd.func()
        execute_cmd.assert_not_called()
        self.assertTrue(
            any("attack" in m for m in caller_messages(self.caller))
        )

    def test_weapon_never_takes_utility_flight(self):
        """Even a targeted weapon throw never launches a utility
        flight — the redirect fires first. The redirect is asserted
        too, so this cannot pass on a knife that was never found."""
        self.held_knife()
        cmd = make_throw_cmd(self.caller, "knife at bob")
        with patch.object(cmd, "handle_utility_throw") as mock_fly, \
                patch.object(self.caller, "execute_cmd") as execute_cmd:
            cmd.func()
        mock_fly.assert_not_called()
        execute_cmd.assert_called_once_with("attack bob")


# ===================================================================
# Destination resolution
# ===================================================================


class TestDetermineDestination(TestCase):
    def test_to_here_lands_in_current_room_untargeted(self):
        caller = make_caller()
        cmd = make_throw_cmd(caller, "rock to here")
        cmd.obj_to_throw = make_obj("rock")
        destination, target = cmd.determine_destination()
        self.assertIs(destination, caller.location)
        self.assertIsNone(target)

    def test_at_target_uses_target_location(self):
        caller = make_caller()
        victim = MagicMock()
        cmd = make_throw_cmd(caller, "rock at bob")
        cmd.obj_to_throw = make_obj("rock")
        with patch.object(cmd, "find_target", return_value=victim):
            destination, target = cmd.determine_destination()
        self.assertIs(destination, victim.location)
        self.assertIs(target, victim)

    def test_to_direction_picks_random_room_occupant(self):
        caller = make_caller()
        adjacent = make_room("adjacent")
        bystander = MagicMock()
        cmd = make_throw_cmd(caller, "rock to north")
        cmd.obj_to_throw = make_obj("rock")
        with patch.object(cmd, "get_destination_room", return_value=adjacent), \
             patch("world.combat.throwing.select_random_target_in_room",
                   return_value=bystander) as mock_pick:
            destination, target = cmd.determine_destination()
        self.assertIs(destination, adjacent)
        self.assertIs(target, bystander)
        mock_pick.assert_called_once_with(adjacent, exclude=caller,
                                          seen_by=caller,   # #3763
                                          among=None)

    def test_sticky_grenade_prefers_magnetic_target(self):
        caller = make_caller()
        adjacent = make_room("adjacent")
        magnetic_victim = MagicMock()
        cmd = make_throw_cmd(caller, "spider to north")
        cmd.obj_to_throw = make_obj("spider grenade", is_sticky=True)
        with patch.object(cmd, "get_destination_room", return_value=adjacent), \
             patch("world.combat.throwing.select_most_magnetic_target_in_room",
                   return_value=magnetic_victim):
            destination, target = cmd.determine_destination()
        self.assertIs(target, magnetic_victim)

    def test_sticky_falls_back_to_random_when_no_magnetic_target(self):
        caller = make_caller()
        adjacent = make_room("adjacent")
        random_victim = MagicMock()
        cmd = make_throw_cmd(caller, "spider to north")
        cmd.obj_to_throw = make_obj("spider grenade", is_sticky=True)
        with patch.object(cmd, "get_destination_room", return_value=adjacent), \
             patch("world.combat.throwing.select_most_magnetic_target_in_room",
                   return_value=None), \
             patch("world.combat.throwing.select_random_target_in_room",
                   return_value=random_victim):
            destination, target = cmd.determine_destination()
        self.assertIs(target, random_victim)

    def test_fallback_uses_aim_direction(self):
        caller = make_caller()
        caller.ndb = Bag(aiming_direction="north")
        aimed_room = make_room("aimed")
        cmd = make_throw_cmd(caller, "rock")
        cmd.obj_to_throw = make_obj("rock")
        with patch.object(cmd, "get_destination_room",
                          return_value=aimed_room) as mock_dest, \
             patch("world.combat.throwing.select_random_target_in_room",
                   return_value=None):
            destination, target = cmd.determine_destination()
        mock_dest.assert_called_once_with("north")
        self.assertIs(destination, aimed_room)

    def test_fallback_without_aim_lands_in_current_room(self):
        caller = make_caller()
        cmd = make_throw_cmd(caller, "rock")
        cmd.obj_to_throw = make_obj("rock")
        with patch("world.combat.throwing.select_random_target_in_room",
                   return_value=None):
            destination, target = cmd.determine_destination()
        self.assertIs(destination, caller.location)


class TestGetDestinationRoom(TestCase):
    def _cmd(self, exit_obj):
        caller = make_caller()
        caller.search = MagicMock(return_value=[exit_obj] if exit_obj else [])
        cmd = make_throw_cmd(caller, "rock to north")
        return cmd, caller

    def test_valid_exit_returns_destination(self):
        adjacent = make_room("adjacent")
        exit_obj = MagicMock()
        exit_obj.destination = adjacent
        cmd, caller = self._cmd(exit_obj)
        self.assertIs(cmd.get_destination_room("north"), adjacent)

    def test_loopback_exit_rejected(self):
        cmd, caller = self._cmd(None)
        exit_obj = MagicMock()
        exit_obj.destination = caller.location
        caller.search = MagicMock(return_value=[exit_obj])
        self.assertIsNone(cmd.get_destination_room("north"))
        self.assertTrue(
            any("loop back" in m for m in caller_messages(caller))
        )

    def test_invalid_direction_messaged(self):
        cmd, caller = self._cmd(None)
        self.assertIsNone(cmd.get_destination_room("zenith"))
        self.assertIn(
            MSG_THROW_INVALID_DIRECTION.format(direction="zenith"),
            caller_messages(caller),
        )

    def test_character_name_as_direction_suggests_at_syntax(self):
        """'throw rock to bob' explains the 'at' syntax instead."""

        class FakeCharacterClass:
            pass

        fake_char = FakeCharacterClass()
        fake_char.destination = None
        cmd, caller = self._cmd(fake_char)
        with patch("typeclasses.characters.Character", FakeCharacterClass):
            result = cmd.get_destination_room("bob")
        self.assertIsNone(result)
        self.assertTrue(
            any("at" in m and "bob" in m for m in caller_messages(caller))
        )


class TestFindTarget(TestCase):
    """Cross-room targeting requires aim (call-site wiring for the
    identity helper itself lives in test_inventory_command_identity)."""

    def test_no_same_room_target_and_no_aim_requires_aim_message(self):
        caller = make_caller()
        cmd = make_throw_cmd(caller, "rock at bob")
        with patch("commands.CmdThrow.resolve_character_target",
                   return_value=None):
            self.assertIsNone(cmd.find_target())
        self.assertIn(MSG_THROW_NO_AIM_CROSS_ROOM, caller_messages(caller))


# ===================================================================
# Flight — start, complete, cleanup (world.combat.throwing)
# ===================================================================


class TestFlight(TestCase):
    def _start(self, caller, obj, destination, target=None):
        with patch("world.combat.throwing.utils.delay") as mock_delay:
            mock_delay.return_value = MagicMock()
            throwing.start_flight(caller, obj, destination, target)
        return mock_delay

    def test_start_flight_stages_state_and_timer(self):
        caller = make_caller()
        obj = make_obj("rock")
        destination = make_room("dest")
        mock_delay = self._start(caller, obj, destination)

        self.assertIs(obj.ndb.flight_destination, destination)
        self.assertIsNone(obj.ndb.flight_target)
        self.assertIs(obj.ndb.flight_origin, caller.location)
        self.assertIs(obj.ndb.flight_thrower, caller)
        self.assertIn(obj, getattr(caller.location.ndb, NDB_FLYING_OBJECTS))
        mock_delay.assert_called_once_with(
            THROW_FLIGHT_TIME, throwing.complete_flight, obj
        )

    def test_complete_flight_moves_object_and_cleans_up(self):
        caller = make_caller()
        origin = caller.location
        obj = make_obj("rock")
        destination = make_room("dest")
        self._start(caller, obj, destination)

        # #3579 retired `apply_gravity_to_items`: the landing move is
        # made with hooks ON and the destination room's own
        # `at_object_receive` is what takes a thrown thing down an air
        # column. There is no gravity helper left to patch here.
        with patch("world.combat.throwing.handle_landing") as mock_landing, \
             patch("world.combat.throwing.msg_room_identity"):
            throwing.complete_flight(obj)

        obj.move_to.assert_called_once_with(destination, quiet=True)
        mock_landing.assert_called_once()
        # Flight state fully cleaned (values gone, reads return None)
        self.assertIsNone(obj.ndb.flight_destination)
        self.assertIsNone(obj.ndb.flight_thrower)
        self.assertNotIn(obj, getattr(origin.ndb, NDB_FLYING_OBJECTS))

    def test_complete_flight_skips_object_with_cleared_state(self):
        """After catch cleanup, flight_destination reads None and the
        late-firing timer must not move the object."""
        obj = make_obj("rock")
        throwing.complete_flight(obj)
        obj.move_to.assert_not_called()

    def test_complete_flight_explosive_checks_deflection_first(self):
        caller = make_caller()
        grenade = make_obj("grenade", is_explosive=True)
        destination = make_room("dest")
        self._start(caller, grenade, destination)

        with patch("world.combat.throwing.check_grenade_deflection",
                   return_value=True) as mock_deflect, \
             patch("world.combat.throwing.handle_landing") as mock_landing, \
             patch("world.combat.throwing.msg_room_identity"):
            throwing.complete_flight(grenade)

        mock_deflect.assert_called_once()
        mock_landing.assert_not_called()

    def test_deflected_flight_state_survives_completion(self):
        """A successful deflection re-stages flight state for the new
        trajectory; complete_flight's cleanup must not wipe it."""
        caller = make_caller()
        grenade = make_obj("grenade", is_explosive=True)
        destination = make_room("dest")
        new_destination = make_room("ricochet")

        def fake_deflect(obj, dest, thrower):
            obj.ndb.flight_destination = new_destination
            obj.ndb.flight_timer = MagicMock()
            return True

        self._start(caller, grenade, destination)
        with patch("world.combat.throwing.check_grenade_deflection",
                   side_effect=fake_deflect), \
             patch("world.combat.throwing.msg_room_identity"):
            throwing.complete_flight(grenade)

        self.assertIs(grenade.ndb.flight_destination, new_destination)

    def test_landing_failure_still_cleans_flight_state(self):
        """A bug in landing resolution surfaces (raises) but can
        never strand the object in the flying state."""
        caller = make_caller()
        obj = make_obj("rock")
        destination = make_room("dest")
        self._start(caller, obj, destination)

        with patch("world.combat.throwing.handle_landing",
                   side_effect=RuntimeError("boom")), \
             patch("world.combat.throwing.msg_room_identity"):
            with self.assertRaises(RuntimeError):
                throwing.complete_flight(obj)

        self.assertIsNone(obj.ndb.flight_destination)
        self.assertIsNone(obj.ndb.flight_timer)


# ===================================================================
# Landing — proximity and interactions
# ===================================================================


class TestLanding(TestCase):
    def test_utility_bounce_messages_target(self):
        caller = make_caller()
        target = MagicMock()
        target.ndb = Bag()
        obj = make_obj("rock")
        with patch("world.combat.throwing.msg_room_identity") as mock_room:
            throwing.handle_landing(obj, make_room("dest"), target, caller)
        target.msg.assert_called()
        self.assertTrue(mock_room.called)

    def test_sticky_landing_routes_to_hit_resolution(self):
        """The stick/bounce/damage resolver is reached via the sticky
        landing route — the only route since the dead weapon-flight
        path was removed."""
        caller = make_caller()
        target = MagicMock()
        target.ndb = Bag()
        spider = make_obj("spider grenade", is_sticky=True, is_explosive=True)
        with patch("world.combat.throwing.resolve_weapon_hit") as mock_hit, \
             patch("world.combat.throwing.msg_room_identity"):
            throwing.handle_landing(spider, make_room("dest"), target, caller)
        mock_hit.assert_called_once_with(spider, target, caller)

    def test_landing_proximity_adds_target_to_object(self):
        caller = make_caller()
        target = MagicMock()
        target.ndb = Bag()
        obj = make_obj("rock")
        throwing.assign_landing_proximity(obj, target, caller)
        self.assertIn(target, getattr(obj.ndb, NDB_PROXIMITY_UNIVERSAL))

    def test_landing_proximity_inherits_targets_neighbors_not_thrower(self):
        """Object inherits the target's proximity web, but the
        thrower is filtered out of their own throw's blast circle."""
        caller = make_caller()
        bystander = MagicMock()
        target = MagicMock()
        target.ndb = Bag(in_proximity_with={bystander, caller})
        obj = make_obj("grenade", is_explosive=True)
        throwing.assign_landing_proximity(obj, target, caller)
        proximity = getattr(obj.ndb, NDB_PROXIMITY_UNIVERSAL)
        self.assertIn(bystander, proximity)
        self.assertNotIn(caller, proximity)

    def test_grenade_landing_inherits_target_object_proximity(self):
        caller = make_caller()
        bystander = MagicMock()
        target = MagicMock()
        target.ndb = Bag(**{NDB_PROXIMITY_UNIVERSAL: [bystander, caller]})
        grenade = make_obj("grenade", is_explosive=True)
        throwing.handle_grenade_landing(grenade, target, caller)
        proximity = getattr(grenade.ndb, NDB_PROXIMITY_UNIVERSAL)
        self.assertIn(bystander, proximity)
        self.assertNotIn(caller, proximity)


# ===================================================================
# Hit resolution (reachable via the sticky landing route)
# ===================================================================


class TestResolveWeaponHit(TestCase):
    def _target(self):
        target = MagicMock()
        target.key = "Victim"
        target.ndb = Bag()
        return target

    @patch("world.combat.throwing.capitalize_first", side_effect=lambda s: s)
    @patch("world.combat.throwing.get_display_name_safe",
           side_effect=lambda t, o: getattr(t, "key", "x"))
    @patch("world.combat.throwing.msg_room_identity")
    def test_hit_applies_damage_and_proximity(self, mock_room, *_):
        caller = make_caller()
        target = self._target()
        weapon = make_obj("brick", damage=3, damage_type="blunt")
        with patch("world.combat.throwing.random") as mock_random:
            mock_random.random.return_value = 0.1   # under 0.7 → hit
            mock_random.randint.return_value = 4
            throwing.resolve_weapon_hit(weapon, target, caller)
        target.take_damage.assert_called_once_with(
            7, location="chest", injury_type="blunt"
        )
        self.assertIn(caller, getattr(target.ndb, NDB_PROXIMITY_UNIVERSAL))

    @patch("world.combat.throwing.capitalize_first", side_effect=lambda s: s)
    @patch("world.combat.throwing.get_display_name_safe",
           side_effect=lambda t, o: getattr(t, "key", "x"))
    @patch("world.combat.throwing.msg_room_identity")
    def test_miss_deals_no_damage(self, mock_room, *_):
        caller = make_caller()
        target = self._target()
        weapon = make_obj("brick", damage=3)
        with patch("world.combat.throwing.random") as mock_random:
            mock_random.random.return_value = 0.9   # over 0.7 → miss
            throwing.resolve_weapon_hit(weapon, target, caller)
        target.take_damage.assert_not_called()
        target.msg.assert_called()


# ===================================================================
# Grenade deflection
# ===================================================================


class TestGrenadeDeflection(TestCase):
    def _setup(self, *, impact=False, target_present=True,
               wielding=None, grappled=False):
        caller = make_caller()
        destination = make_room("dest")
        grenade = make_obj("grenade", is_explosive=True,
                           impact_detonation=impact)
        target = MagicMock()
        target.key = "Defender"
        target.location = destination if target_present else make_room("else")
        target.hands = wielding if wielding is not None else {}
        if grappled:
            handler = MagicMock()
            handler.db.combatants = [
                {"char": target, "grappled_by_dbref": 7},
            ]
            target.ndb = Bag(combat_handler=handler)
        else:
            target.ndb = Bag()
        grenade.ndb = Bag(flight_target=target)
        return grenade, destination, caller, target

    def test_impact_grenades_cannot_be_deflected(self):
        grenade, dest, caller, _ = self._setup(impact=True)
        self.assertFalse(
            throwing.check_grenade_deflection(grenade, dest, caller)
        )

    def test_untargeted_grenade_not_deflectable(self):
        grenade, dest, caller, _ = self._setup()
        grenade.ndb = Bag()  # no flight_target
        self.assertFalse(
            throwing.check_grenade_deflection(grenade, dest, caller)
        )

    def test_target_elsewhere_cannot_deflect(self):
        grenade, dest, caller, _ = self._setup(target_present=False)
        self.assertFalse(
            throwing.check_grenade_deflection(grenade, dest, caller)
        )

    def test_grappled_target_cannot_deflect(self):
        melee = make_obj("pipe")
        grenade, dest, caller, _ = self._setup(
            wielding={"right": melee}, grappled=True
        )
        self.assertFalse(
            throwing.check_grenade_deflection(grenade, dest, caller)
        )

    def test_ranged_weapon_cannot_deflect(self):
        gun = make_obj("pistol", is_ranged=True)
        grenade, dest, caller, _ = self._setup(wielding={"right": gun})
        self.assertFalse(
            throwing.check_grenade_deflection(grenade, dest, caller)
        )

    @patch("world.combat.utils.roll_stat", return_value=12)
    def test_motorics_roll_beats_base_threshold(self, mock_roll):
        """Roll 12 vs base threshold 10 → deflection attempt fires."""
        melee = make_obj("pipe")
        grenade, dest, caller, target = self._setup(
            wielding={"right": melee}
        )
        with patch("world.combat.throwing.perform_grenade_deflection",
                   return_value=True) as mock_perform:
            result = throwing.check_grenade_deflection(grenade, dest, caller)
        self.assertTrue(result)
        mock_perform.assert_called_once()

    @patch("world.combat.utils.roll_stat", return_value=12)
    @patch("world.combat.throwing.msg_room_identity")
    def test_deflection_bonus_lowers_threshold(self, mock_room, mock_roll):
        """deflection_bonus 0.30 → threshold 4; roll 12 succeeds.

        This test used to assert the opposite — *"threshold 16; roll 12
        now fails"* — and passed, because it characterised the
        inversion rather than the intent (#2493). The prototype comments
        were the giveaway all along: `0.30` is annotated as a bonus, and
        a bonus that makes you fail a roll you would otherwise pass is
        not a bonus.
        """
        melee = make_obj("pipe", deflection_bonus=0.30)
        grenade, dest, caller, target = self._setup(
            wielding={"right": melee}
        )
        with patch("world.combat.throwing.perform_grenade_deflection",
                   return_value=True) as mock_perform:
            result = throwing.check_grenade_deflection(grenade, dest, caller)
        self.assertTrue(result)
        mock_perform.assert_called_once()

    @patch("world.combat.utils.roll_stat", return_value=12)
    @patch("world.combat.throwing.msg_room_identity")
    def test_a_bad_weapon_raises_the_threshold(self, mock_room, mock_roll):
        """The other half of the same ruling: a NEGATIVE bonus makes it
        harder. -0.50 → threshold 20, and a roll of 12 fails."""
        chainsaw = make_obj("chainsaw", deflection_bonus=-0.50)
        grenade, dest, caller, target = self._setup(
            wielding={"right": chainsaw}
        )
        with patch("world.combat.throwing.perform_grenade_deflection") as mock_perform:
            result = throwing.check_grenade_deflection(grenade, dest, caller)
        self.assertFalse(result)
        mock_perform.assert_not_called()

    def test_deflected_grenade_rethrown_back_at_thrower(self):
        """60%-branch deflection re-targets origin; deflector becomes
        the new thrower and the timer restarts shortened."""
        grenade, dest, caller, target = self._setup()
        origin = make_room("origin")
        caller.location = origin
        grenade.ndb = Bag(flight_target=target, flight_origin=origin)
        deflector = MagicMock()
        deflector.ndb = Bag()
        with patch("world.combat.throwing.random") as mock_random, \
             patch("world.combat.throwing.utils.delay") as mock_delay:
            mock_random.random.return_value = 0.1  # under 0.6 → back
            result = throwing.determine_deflection_target(
                grenade, deflector, caller, dest
            )
        self.assertTrue(result)
        self.assertIs(grenade.ndb.flight_destination, origin)
        self.assertIs(grenade.ndb.flight_thrower, deflector)
        mock_delay.assert_called_once()
        self.assertEqual(
            mock_delay.call_args.args[0], max(1, THROW_FLIGHT_TIME - 1)
        )

    def test_deflection_with_no_exits_fails(self):
        grenade, dest, caller, target = self._setup()
        dest.contents = []
        deflector = MagicMock()
        with patch("world.combat.throwing.random") as mock_random:
            mock_random.random.return_value = 0.9  # over 0.6 → random exit
            result = throwing.determine_deflection_target(
                grenade, deflector, caller, dest
            )
        self.assertFalse(result)


# ===================================================================
# CmdPull — pin pulling
# ===================================================================


class TestCmdPull(TestCase):
    def _cmd(self, caller, args):
        from commands.CmdThrow import CmdPull

        cmd = CmdPull()
        cmd.caller = caller
        cmd.args = args
        cmd.parse()
        return cmd

    def test_bad_syntax_messaged(self):
        caller = make_caller()
        cmd = self._cmd(caller, "the lever")
        cmd.func()
        self.assertTrue(caller_messages(caller))


class TestCmdPullFromRealHands(RealHandsTest):
    def _cmd(self, args):
        from commands.CmdThrow import CmdPull

        cmd = CmdPull()
        cmd.caller = self.caller
        cmd.args = args
        cmd.parse()
        return cmd

    def test_not_explosive_rejected(self):
        self.hold(right=self.item("rock"))
        self._cmd("pin on rock").func()
        self.assertIn(
            MSG_PULL_NOT_EXPLOSIVE.format(object="rock"),
            caller_messages(self.caller),
        )

    def test_pinless_grenade_rejected(self):
        self.hold(right=self.item("grenade", is_explosive=True, requires_pin=False))
        self._cmd("pin on grenade").func()
        self.assertIn(
            MSG_PULL_NO_PIN_REQUIRED.format(object="grenade"),
            caller_messages(self.caller),
        )

    def test_already_pulled_rejected(self):
        self.hold(right=self.item("grenade", is_explosive=True, pin_pulled=True))
        self._cmd("pin on grenade").func()
        self.assertIn(
            MSG_PULL_ALREADY_PULLED.format(object="grenade"),
            caller_messages(self.caller),
        )

    @patch("commands.explosion_utils.start_grenade_ticker")
    @patch("commands.CmdThrow.msg_room_identity")
    def test_pull_sets_flag_countdown_and_ticker(self, mock_room, mock_ticker):
        grenade = self.item("grenade", is_explosive=True, fuse_time=8)
        self.hold(right=grenade)
        self._cmd("pin on grenade").func()
        self.assertTrue(grenade.db.pin_pulled)
        self.assertEqual(
            getattr(grenade.ndb, NDB_COUNTDOWN_REMAINING), 8
        )
        mock_ticker.assert_called_once_with(grenade)

# ===================================================================
# CmdCatch — hot potato
# ===================================================================


class TestCmdCatch(TestCase):
    def _cmd(self, caller, args="grenade"):
        from commands.CmdThrow import CmdCatch

        cmd = CmdCatch()
        cmd.caller = caller
        cmd.args = args
        return cmd

    def test_no_free_hands(self):
        full = make_obj("brick")
        caller = make_caller(hands={"left": full, "right": full})
        cmd = self._cmd(caller)
        cmd.func()
        self.assertIn(MSG_CATCH_NO_FREE_HANDS, caller_messages(caller))

    def test_object_not_flying(self):
        caller = make_caller()
        cmd = self._cmd(caller)
        cmd.func()
        self.assertIn(
            MSG_CATCH_OBJECT_NOT_FOUND.format(object="grenade"),
            caller_messages(caller),
        )


class TestCmdCatchRealFlight(RealHandsTest):
    """A thrown object stays in the thrower's contents until it lands,
    so the flying list holds real objects the core matcher can find."""

    def _cmd(self, args="grenade"):
        from commands.CmdThrow import CmdCatch

        cmd = CmdCatch()
        cmd.caller = self.caller
        cmd.args = args
        return cmd

    def flying(self, *objs):
        setattr(self.room1.ndb, NDB_FLYING_OBJECTS, list(objs))
        return getattr(self.room1.ndb, NDB_FLYING_OBJECTS)

    @patch("commands.CmdThrow.msg_room_identity")
    def test_failed_catch_object_flies_on(self, mock_room):
        grenade = self.item("grenade", location=self.char1)
        self.flying(grenade)
        cmd = self._cmd()
        with patch("commands.CmdThrow.random") as mock_random, \
                patch.object(grenade, "move_to") as move_to:
            mock_random.random.return_value = 0.9  # over 0.6 → fail
            cmd.func()
        move_to.assert_not_called()
        self.assertIn(
            grenade, getattr(self.room1.ndb, NDB_FLYING_OBJECTS)
        )

    @patch("commands.CmdThrow.msg_room_identity")
    def test_successful_catch_wields_cleans_and_cancels(self, mock_room):
        """Successful catch: object lands in the free hand, leaves the
        flying list, flight state is cleared, and the pending flight
        timer is cancelled (no ghost arrival).  This is the path the
        ``room=`` → ``location=`` fix repaired."""
        grenade = self.item("grenade", location=self.char1)
        timer = MagicMock()
        grenade.ndb.flight_destination = self.room2
        grenade.ndb.flight_timer = timer
        self.hold(left=self.item("brick"))  # the right hand is the free one
        self.flying(grenade)
        cmd = self._cmd()
        with patch("commands.CmdThrow.random") as mock_random:
            mock_random.random.return_value = 0.1  # under 0.6 → catch
            cmd.func()

        self.assertEqual(grenade.location, self.caller)
        self.assertIs(self.caller.hands["right_hand"], grenade)
        self.assertNotIn(
            grenade, getattr(self.room1.ndb, NDB_FLYING_OBJECTS)
        )
        timer.cancel.assert_called_once()
        self.assertIsNone(grenade.ndb.flight_destination)
        # Room announce went through the identity broadcast.
        mock_room.assert_called_once()
        self.assertIn(
            "location", mock_room.call_args.kwargs,
            "catch announce must pass location= (the room= regression)",
        )


# ===================================================================
# The person it was thrown at is gone when it lands (#3877)
# ===================================================================


class TestFlightNotesTheTargetsGroup(TestCase):
    """A person who walks out of a room loses their links at once, so a
    flight notes who is linked to its target when it starts."""

    def _start(self, caller, obj, target):
        with patch("world.combat.throwing.utils.delay",
                   return_value=MagicMock()):
            throwing.start_flight(caller, obj, make_room("dest"), target)

    def test_a_flight_notes_who_is_linked_to_its_target(self):
        caller = make_caller()
        friend, grappler = MagicMock(), MagicMock()
        target = MagicMock()
        target.ndb = Bag(**{
            NDB_PROXIMITY: {friend, caller},          # the thrower is left out
            NDB_PROXIMITY_UNIVERSAL: [grappler, friend],
        })
        obj = make_obj("rock")
        self._start(caller, obj, target)
        self.assertCountEqual(obj.ndb.flight_target_group, [friend, grappler])

    def test_a_flight_at_nobody_notes_nobody(self):
        caller = make_caller()
        obj = make_obj("rock")
        self._start(caller, obj, None)
        self.assertEqual(obj.ndb.flight_target_group, [])

    def test_a_catch_forgets_the_note(self):
        caller = make_caller()
        target = MagicMock()
        target.ndb = Bag(**{NDB_PROXIMITY: {MagicMock()}})
        obj = make_obj("rock")
        self._start(caller, obj, target)
        self.assertTrue(obj.ndb.flight_target_group)   # control: it was there
        throwing.cancel_flight(obj)
        self.assertIsNone(obj.ndb.flight_target_group)

    def test_a_deflected_grenade_notes_its_new_targets_group(self):
        """A deflection is a new flight at a new person. The note from
        the first flight must not ride along with it."""
        origin, dest = make_room("origin"), make_room("dest")
        thrower = make_caller(room=origin)
        friend, stale, deflector = MagicMock(), MagicMock(), MagicMock()
        deflector.ndb = Bag()
        thrower.ndb = Bag(**{NDB_PROXIMITY: {friend, deflector}})
        grenade = make_obj("grenade", is_explosive=True)
        grenade.ndb = Bag(flight_target=deflector, flight_origin=origin,
                          flight_target_group=[stale])
        with patch("world.combat.throwing.random") as mock_random, \
             patch("world.combat.throwing.utils.delay"):
            mock_random.random.return_value = 0.1   # back at the thrower
            throwing.determine_deflection_target(
                grenade, deflector, thrower, dest
            )
        self.assertIs(grenade.ndb.flight_target, thrower)
        self.assertEqual(grenade.ndb.flight_target_group, [friend])


class TestTargetGoneWhenItLands(RealHandsTest):
    """THROW_COMMAND_SPEC, Landing and proximity: a thrown object whose
    target is not in the room when it lands goes to someone else there,
    the absent target's own group first.

    Real rooms and people, because who is "in the room" is read from the
    room's contents and a mock room has none. Every case is staged the
    same way: the throw starts, people move, the landing runs. The
    thrower is ``char2``; the cast is Bruce (the target), Alice and
    Carol, all in ``room1``, and nobody else is in either room.

    People leave in three ways here, because the three leave different
    things behind: ``leave`` (on foot: the game wipes both sides of
    every link), ``dragged_out`` and ``log_out`` (nothing is wiped, so
    the people left in the room still carry a link to the one who went).
    """

    def setUp(self):
        super().setUp()
        self.thrower = self.caller
        self.char1.location = None          # the rooms hold only the cast
        self.bruce = self.person("Bruce")
        self.alice = self.person("Alice")
        self.carol = self.person("Carol")

    # -- staging -------------------------------------------------------

    def person(self, key, room=None):
        who = create_object("typeclasses.characters.Character", key=key,
                            location=room or self.room1)
        who.msg = MagicMock()
        return who

    def link(self, one, other):
        """Put two people in a fight with each other: the link that
        advance, charge and grapple write."""
        establish_proximity(one, other)

    def leave(self, who, room=None):
        """Walk out. The game's own cleanup wipes both sides of every
        link, as an exit does."""
        who.location = room or self.room2
        clear_proximity_on_room_change(who)

    def dragged_out(self, who, room=None):
        """Moved by somebody else: nobody's links are wiped."""
        who.location = room or self.room2

    def log_out(self, who):
        """A logout takes the body out of the room and wipes nothing."""
        who.location = None

    def throw(self, obj, target, destination=None):
        with patch("world.combat.throwing.utils.delay",
                   return_value=MagicMock()):
            throwing.start_flight(
                self.thrower, obj, destination or target.location, target
            )

    def land(self, obj):
        """Run the landing. Returns the room broadcasts it made."""
        with patch("world.combat.throwing.msg_room_identity") as room_lines:
            throwing.complete_flight(obj)
        return room_lines

    def heard(self, who):
        return [str(c.args[0]) for c in who.msg.call_args_list if c.args]

    def near(self, obj):
        return list(getattr(obj.ndb, NDB_PROXIMITY_UNIVERSAL, None) or [])

    def struck(self, who, obj):
        return MSG_THROW_UTILITY_BOUNCE_VICTIM.format(object=obj.key) in self.heard(who)

    # -- the control: nothing changes for a target who stayed ----------

    def test_a_target_who_stayed_is_struck_as_before(self):
        rock = self.item("rock")
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.land(rock)
        self.assertTrue(self.struck(self.bruce, rock))
        self.assertEqual(self.heard(self.alice), [])
        self.assertEqual(self.heard(self.carol), [])
        self.assertCountEqual(self.near(rock), [self.bruce, self.alice])

    def test_a_target_who_came_back_in_time_is_struck(self):
        rock = self.item("rock")
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        self.bruce.location = self.room1
        self.land(rock)
        self.assertTrue(self.struck(self.bruce, rock))
        self.assertEqual(self.heard(self.alice), [])

    # -- the one who left hears nothing and is not near it -------------

    def test_the_one_who_walked_out_hears_nothing_of_it(self):
        rock = self.item("rock")
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        self.land(rock)
        self.assertEqual(self.heard(self.bruce), [])
        self.assertNotIn(self.bruce, self.near(rock))
        self.assertEqual(rock.location, self.room1)

    def test_a_target_who_logged_out_is_not_near_it(self):
        """A logout wipes nothing: Alice still carries her link to
        Bruce, and the landing copies the links of whoever it goes to."""
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(grenade, self.bruce)
        self.log_out(self.bruce)
        self.assertIn(self.bruce, getattr(self.alice.ndb, NDB_PROXIMITY))
        self.land(grenade)
        self.assertEqual(self.heard(self.bruce), [])
        self.assertTrue(self.struck(self.alice, grenade))
        self.assertEqual(self.near(grenade), [self.alice])

    def test_a_target_who_was_dragged_out_is_not_near_it(self):
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(grenade, self.bruce)
        self.dragged_out(self.bruce)
        self.assertIn(self.bruce, getattr(self.alice.ndb, NDB_PROXIMITY))
        self.land(grenade)
        self.assertEqual(self.heard(self.bruce), [])
        self.assertEqual(self.near(grenade), [self.alice])

    def test_a_link_written_on_one_side_only_does_not_bring_them_back(self):
        """Bruce once hit Alice with a throw, which put him on her list
        and nothing on his. Walking out wipes his own list, not hers."""
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        setattr(self.alice.ndb, NDB_PROXIMITY_UNIVERSAL, [self.bruce])
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        self.assertIn(self.bruce, getattr(self.alice.ndb, NDB_PROXIMITY_UNIVERSAL))
        self.land(grenade)
        self.assertEqual(self.near(grenade), [self.alice])

    # -- who it goes to ------------------------------------------------

    def test_it_goes_to_the_group_the_target_left_behind(self):
        """Bruce flees a fight with Alice. Carol is in the room and was
        never in it. With a group of one there is nothing random about
        it: Alice, and never Carol. Every line the room is sent is sent
        to the room it landed in, and names Alice."""
        rock = self.item("rock")
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        room_lines = self.land(rock)
        self.assertTrue(self.struck(self.alice, rock))
        self.assertIn(
            MSG_THROW_FLIGHT_SAMEROOM_TARGET_VICTIM.format(object="rock"),
            self.heard(self.alice),
        )
        self.assertEqual(self.heard(self.carol), [])
        self.assertEqual(len(room_lines.call_args_list), 2)   # flight, bounce
        for call in room_lines.call_args_list:
            self.assertIs(call.kwargs["location"], self.room1)
            self.assertIs(call.kwargs["char_refs"]["target_char"], self.alice)

    def test_the_whole_group_left_behind_is_near_a_grenade(self):
        """Alice and Carol were both fighting Bruce and not each other.
        One of them is struck; both are near it. A fourth person who was
        in the room and not in the fight is not."""
        dave = self.person("Dave")
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.link(self.bruce, self.carol)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        self.land(grenade)
        self.assertCountEqual(self.near(grenade), [self.alice, self.carol])
        struck = [who for who in (self.alice, self.carol, dave)
                  if self.struck(who, grenade)]
        self.assertEqual(len(struck), 1)
        self.assertIn(struck[0], (self.alice, self.carol))

    def test_someone_who_chased_the_target_out_is_not_counted(self):
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.link(self.bruce, self.carol)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        self.leave(self.alice)
        self.land(grenade)
        self.assertEqual(self.near(grenade), [self.carol])
        self.assertTrue(self.struck(self.carol, grenade))
        self.assertEqual(self.heard(self.alice), [])

    def test_someone_dragged_out_after_the_target_is_not_near_it(self):
        """Alice was dragged out, so Carol still carries a link to her.
        The landing copies Carol's links; Alice is not in the room."""
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.link(self.bruce, self.carol)
        self.link(self.alice, self.carol)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        self.dragged_out(self.alice)
        self.assertIn(self.alice, getattr(self.carol.ndb, NDB_PROXIMITY))
        self.land(grenade)
        self.assertEqual(self.near(grenade), [self.carol])
        self.assertEqual(self.heard(self.alice), [])

    def test_someone_who_chased_out_and_came_back_is_counted(self):
        """Alice's own links were wiped when she walked out. She is back
        in the room when it lands, and she was in Bruce's group when it
        was thrown: it is hers, not Carol's, who was never in the fight."""
        rock = self.item("rock")
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        self.leave(self.alice)
        self.alice.location = self.room1
        self.land(rock)
        self.assertTrue(self.struck(self.alice, rock))
        self.assertEqual(self.heard(self.carol), [])

    def test_with_no_group_left_it_goes_to_anyone_the_thrower_can_see(self):
        rock = self.item("rock")
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        self.leave(self.alice)
        self.land(rock)
        self.assertTrue(self.struck(self.carol, rock))

    def test_a_bystander_hidden_from_the_thrower_is_never_picked(self):
        rock = self.item("rock")
        self.leave(self.alice)
        self.throw(rock, self.bruce)
        self.leave(self.bruce)
        with patch("world.perception.can_perceive",
                   side_effect=lambda looker, who: who is not self.carol):
            self.land(rock)
        self.assertEqual(self.heard(self.carol), [])
        self.assertEqual(self.near(rock), [])
        self.assertEqual(rock.location, self.room1)

    def test_a_hidden_member_of_the_group_is_not_struck_but_is_near_it(self):
        """Nobody can be picked, so nothing strikes anyone. Carol was in
        the fight and is standing where it lands: she is near it, as she
        would have been had Bruce stayed."""
        grenade = self.item("grenade", is_explosive=True)
        self.leave(self.alice)
        self.link(self.bruce, self.carol)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        with patch("world.perception.can_perceive",
                   side_effect=lambda looker, who: who is not self.carol):
            self.land(grenade)
        self.assertFalse(self.struck(self.carol, grenade))
        self.assertEqual(self.near(grenade), [self.carol])

    # -- the thrower ---------------------------------------------------

    def test_the_thrower_is_never_the_one_it_goes_to(self):
        """The thrower was the only one fighting Bruce, and nobody else
        is in the room."""
        grenade = self.item("grenade", is_explosive=True)
        self.leave(self.alice)
        self.leave(self.carol)
        self.link(self.bruce, self.thrower)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        self.land(grenade)
        self.assertFalse(self.struck(self.thrower, grenade))
        self.assertEqual(self.near(grenade), [])

    def test_a_thrower_who_walked_into_the_room_it_lands_in_is_not_picked(self):
        rock = self.item("rock")
        self.bruce.location = self.room2
        self.throw(rock, self.bruce)            # flies to room2
        self.leave(self.bruce, self.room1)
        self.thrower.location = self.room2      # alone there with the rock
        self.land(rock)
        self.assertEqual(rock.location, self.room2)
        self.assertFalse(self.struck(self.thrower, rock))
        self.assertEqual(self.near(rock), [])

    # -- through a doorway ---------------------------------------------

    def test_through_a_doorway_it_goes_to_the_group_in_the_far_room(self):
        """Thrown from one room at Bruce in the next. Bruce walks into
        the thrower's room; Alice, who was fighting him, is still in the
        room it lands in."""
        rock = self.item("rock")
        self.bruce.location = self.room2
        self.alice.location = self.room2
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)            # flies to room2
        self.leave(self.bruce, self.room1)
        room_lines = self.land(rock)
        self.assertEqual(rock.location, self.room2)
        self.assertEqual(self.heard(self.bruce), [])
        self.assertIn(
            MSG_THROW_ARRIVAL_TARGETED_VICTIM.format(
                object="rock", direction="somewhere"),
            self.heard(self.alice),
        )
        self.assertTrue(self.struck(self.alice, rock))
        for call in room_lines.call_args_list:
            self.assertIs(call.kwargs["location"], self.room2)

    def test_through_a_doorway_with_nobody_there_it_just_lands(self):
        rock = self.item("rock")
        self.bruce.location = self.room2
        self.throw(rock, self.bruce)
        self.leave(self.bruce, self.room1)
        with patch.object(self.room2, "msg_contents") as told:
            room_lines = self.land(rock)
        self.assertEqual(
            [c.args[0] for c in told.call_args_list],
            [MSG_THROW_ARRIVAL.format(object="rock", direction="somewhere"),
             MSG_THROW_LANDING_ROOM.format(object="rock")],
        )
        room_lines.assert_not_called()
        self.assertEqual(self.heard(self.bruce), [])
        self.assertEqual(self.near(rock), [])

    # -- more than one thing in the air --------------------------------

    def test_two_objects_in_the_air_are_settled_separately(self):
        rock = self.item("rock")
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(rock, self.bruce)
        self.throw(grenade, self.carol)
        self.leave(self.bruce)
        self.land(rock)
        self.land(grenade)
        self.assertTrue(self.struck(self.alice, rock))
        self.assertEqual(self.near(rock), [self.alice])
        self.assertTrue(self.struck(self.carol, grenade))
        self.assertEqual(self.near(grenade), [self.carol])

    # -- grenades ------------------------------------------------------

    def test_a_sticky_grenade_seeks_metal_among_the_group(self):
        spider = self.item("spider grenade", is_sticky=True, is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(spider, self.bruce)
        self.leave(self.bruce)
        with patch("world.combat.throwing.select_most_magnetic_target_in_room",
                   return_value=None) as magnetic, \
             patch("world.combat.throwing.resolve_weapon_hit") as hit:
            self.land(spider)
        self.assertEqual(magnetic.call_args_list[0].kwargs["among"],
                         [self.alice])
        hit.assert_called_once_with(spider, self.alice, self.thrower)

    def test_a_sticky_grenade_makes_its_roll_against_the_one_it_goes_to(self):
        """The real roll, forced to a miss: the miss is Alice's, and
        Bruce, in the next room, is told nothing."""
        spider = self.item("spider grenade", is_sticky=True, is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(spider, self.bruce)
        self.leave(self.bruce)
        with patch.object(throwing.random, "random", return_value=0.99):
            self.land(spider)
        self.assertEqual(self.heard(self.bruce), [])
        self.assertTrue(
            any("spider grenade" in line and "misses you" in line
                for line in self.heard(self.alice)),
            self.heard(self.alice),
        )

    def test_a_sticky_grenade_can_clamp_onto_the_one_it_goes_to(self):
        """The real roll, forced to a hit and a stick: the grenade is on
        Alice's armour, Alice is the only one near it, and Bruce is told
        nothing."""
        spider = self.item("spider grenade", is_sticky=True, is_explosive=True)
        vest = self.item("vest", location=self.alice)
        self.link(self.bruce, self.alice)
        self.throw(spider, self.bruce)
        self.leave(self.bruce)
        with patch.object(throwing.random, "random", return_value=0.1), \
             patch("world.combat.utils.get_outermost_armor_at_location",
                   return_value=vest), \
             patch("world.combat.utils.calculate_stick_chance",
                   return_value=100), \
             patch("world.combat.utils.establish_stick",
                   return_value=True) as stick:
            self.land(spider)
        stick.assert_called_once_with(spider, vest, "chest")
        self.assertTrue(
            any("CLAMPING" in line for line in self.heard(self.alice)),
            self.heard(self.alice),
        )
        self.assertEqual(self.heard(self.bruce), [])
        self.assertEqual(self.near(spider), [self.alice])

    def test_the_one_it_goes_to_is_the_flights_target_for_deflection(self):
        """The deflection check reads the flight's target, so that has
        to be the person the grenade now goes to."""
        grenade = self.item("grenade", is_explosive=True)
        self.link(self.bruce, self.alice)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        seen = []

        def deflection(obj, destination, thrower):
            seen.append(obj.ndb.flight_target)
            return False

        with patch("world.combat.throwing.check_grenade_deflection",
                   side_effect=deflection):
            self.land(grenade)
        self.assertEqual(seen, [self.alice])

    def test_the_one_it_goes_to_can_bat_it_away(self):
        """The real check, with a melee weapon in Alice's hand and a
        roll that beats it: she is the one who deflects."""
        grenade = self.item("grenade", is_explosive=True)
        bat = self.item("bat", location=self.alice)
        bat.tags.add("weapon", category="type")
        self.alice.hands = {"right_hand": bat, "left_hand": None}
        self.link(self.bruce, self.alice)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        with patch("world.combat.utils.roll_stat", return_value=20), \
             patch("world.combat.throwing.perform_grenade_deflection",
                   return_value=True) as perform:
            self.land(grenade)
        perform.assert_called_once()
        self.assertIs(perform.call_args.args[1], self.alice)
        self.assertEqual(self.heard(self.bruce), [])

    def test_batted_away_with_no_way_out_it_lands_near_nobody(self):
        """A deflection by the one it goes to is a deflection like any
        other. With no exit the grenade stays in the room and lands near
        nobody, the group included, exactly as when a target who never
        left deflects it.

        The group is two people and the pick between them is random, so
        the pick is fixed on Alice, who holds the bat: this test is
        about what her deflection does, not about who is picked."""
        grenade = self.item("grenade", is_explosive=True)
        bat = self.item("bat", location=self.alice)
        bat.tags.add("weapon", category="type")
        self.alice.hands = {"right_hand": bat, "left_hand": None}
        self.link(self.bruce, self.alice)
        self.link(self.bruce, self.carol)
        self.throw(grenade, self.bruce)
        self.leave(self.bruce)
        with patch("world.combat.utils.roll_stat", return_value=20), \
             patch("world.combat.throwing.pick_room_target",
                   return_value=self.alice), \
             patch("world.combat.throwing.determine_deflection_target",
                   return_value=False) as nowhere_to_go:
            self.land(grenade)
        nowhere_to_go.assert_called_once()
        self.assertIs(nowhere_to_go.call_args.args[1], self.alice)
        self.assertEqual(grenade.location, self.room1)
        self.assertEqual(self.near(grenade), [])
        self.assertFalse(self.struck(self.alice, grenade))
        self.assertEqual(self.heard(self.bruce), [])

    def test_a_deflected_grenade_whose_new_target_walked_away(self):
        """The cascade. Thrown from the next room, batted back at the
        thrower, who has walked off by the time it lands: it goes to
        whoever was fighting the thrower there."""
        grenade = self.item("grenade", is_explosive=True, location=self.room1)
        self.thrower.location = self.room2
        self.carol.location = self.room2
        self.link(self.thrower, self.carol)
        grenade.ndb.flight_origin = self.room2
        grenade.ndb.flight_target = self.alice
        with patch.object(throwing.random, "random", return_value=0.1), \
             patch("world.combat.throwing.utils.delay",
                   return_value=MagicMock()):
            deflected = throwing.determine_deflection_target(
                grenade, self.alice, self.thrower, self.room1
            )
        self.assertTrue(deflected)
        self.assertIs(grenade.ndb.flight_target, self.thrower)   # control
        self.leave(self.thrower, self.room1)
        self.land(grenade)
        self.assertEqual(grenade.location, self.room2)
        self.assertTrue(self.struck(self.carol, grenade))
        self.assertFalse(self.struck(self.thrower, grenade))
        self.assertEqual(self.near(grenade), [self.carol])
