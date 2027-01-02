"""Stealth engine (world/stealth.py) — contest, awareness store, tiers.

MagicMock stand-ins; randint/time patched for determinism. The identity key
is patched (uid derivation has its own suite).
"""

import time

from unittest import TestCase
from unittest.mock import MagicMock, patch

import world.stealth as stealth
from world.stealth import (
    AWARENESS_DECAY, SEARCHING, seed_awareness,
    ALERT, SUSPICIOUS, UNAWARE,
    active_search, attempt_hide, break_stealth, get_awareness,
    is_hidden_from, passive_check, set_awareness,
)
from world.tests._sent import facts_of, line_of


def _char(motorics=1, resonance=1, hidden=False, room=None):
    c = MagicMock()
    c.motorics = motorics
    c.resonance = resonance
    c.db.hidden = hidden
    c.db.awareness = None
    c.location = room
    # `hide` refuses under a combat handler or a live aim (#3763); on a
    # bare MagicMock both read as present.
    c.ndb.combat_handler = None
    c.ndb.aimed_at_by = None
    return c


def _room(*contents):
    room = MagicMock()
    room.contents = list(contents)
    return room


def _uid_for(chars):
    """Patch uid derivation to a stable per-object key."""
    return patch("world.identity.get_apparent_uid",
                 side_effect=lambda t: f"uid-{id(t)}")


class TestAwarenessStore(TestCase):
    def test_default_unaware(self):
        with _uid_for(None):
            self.assertEqual(get_awareness(_char(), _char()), UNAWARE)

    def test_set_and_get(self):
        obs, target = _char(), _char()
        with _uid_for(None):
            set_awareness(obs, target, ALERT)
            self.assertEqual(get_awareness(obs, target), ALERT)

    def test_decay_over_time(self):
        obs, target = _char(), _char()
        with _uid_for(None):
            set_awareness(obs, target, ALERT)
            with patch("world.stealth.time") as t:
                t.time.return_value = __import__("time").time() \
                    + stealth.AWARENESS_DECAY * 2 + 1
                self.assertEqual(get_awareness(obs, target), ALERT - 2)

    def test_unaware_records_pruned(self):
        obs, target = _char(), _char()
        with _uid_for(None):
            set_awareness(obs, target, ALERT)
            set_awareness(obs, target, UNAWARE)
        self.assertEqual(obs.db.awareness, {})


class TestHideContest(TestCase):
    def test_sharp_watcher_keeps_track_dull_loses(self):
        room = _room()
        hider = _char(motorics=5, room=room)
        sharp = _char(resonance=20)
        dull = _char(resonance=0)
        room.contents = [hider, sharp, dull]
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10), \
                patch("world.perception.can_see", return_value=True):
            kept = attempt_hide(hider)
        self.assertTrue(hider.db.hidden)
        self.assertIn(sharp, kept)
        self.assertNotIn(dull, kept)
        with _uid_for(None):
            self.assertEqual(get_awareness(sharp, hider), ALERT)
            self.assertEqual(get_awareness(dull, hider), UNAWARE)

    def test_blind_watcher_never_contests(self):
        room = _room()
        hider = _char(motorics=0, room=room)
        blind = _char(resonance=20)
        room.contents = [hider, blind]
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10), \
                patch("world.perception.can_see", return_value=False):
            kept = attempt_hide(hider)
        self.assertEqual(kept, [])


class TestPassiveTier(TestCase):
    def test_clear_win_spots_outright(self):
        hider, obs = _char(motorics=0, hidden=True), _char(resonance=10)
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10):
            self.assertEqual(passive_check(obs, hider), ALERT)

    def test_near_miss_reads_suspicious(self):
        # equal totals: margin 0 -> hider holds, but it's within the
        # suspicion band
        hider, obs = _char(motorics=1, hidden=True), _char(resonance=1)
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10):
            self.assertEqual(passive_check(obs, hider), SUSPICIOUS)

    def test_clear_hold_stays_unaware(self):
        hider, obs = _char(motorics=10, hidden=True), _char(resonance=0)
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10):
            self.assertEqual(passive_check(obs, hider), UNAWARE)

    def test_rate_limited_no_reroll_spam(self):
        # first look: clear hold. Second look (better luck) inside the
        # cooldown must NOT re-roll — look-spam is not a search.
        hider, obs = _char(motorics=10, hidden=True), _char(resonance=0)
        with _uid_for(None):
            with patch("world.stealth.randint", return_value=10):
                self.assertEqual(passive_check(obs, hider), UNAWARE)
            with patch("world.stealth.randint",
                       side_effect=[1, 20]) as rand:
                self.assertEqual(passive_check(obs, hider), UNAWARE)
                rand.assert_not_called()

    def test_weaker_than_active_search(self):
        # a margin the passive glance loses, the active search wins:
        # totals equal (margin 0) passively, but the search bonus flips it
        hider = _char(motorics=1, hidden=True)
        room = _room(hider)
        searcher = _char(resonance=1, room=room)
        room.contents.append(searcher)
        hider.get_sdesc = lambda: "a shape"
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10):
            self.assertEqual(passive_check(searcher, hider), SUSPICIOUS)
            found, _objs = active_search(searcher)
        self.assertIn(hider, found)


class TestSearchAndBreak(TestCase):
    def test_search_reveals_stashed_object_for_everyone(self):
        obj = MagicMock(spec=["db", "get_display_name"])
        obj.db.hidden = True
        obj.db.stash_roll = 5
        room = _room(obj)
        searcher = _char(resonance=1, room=room)
        room.contents.append(searcher)
        with patch("world.stealth.randint", return_value=10):
            _chars, objs = active_search(searcher)
        self.assertIn(obj, objs)
        self.assertFalse(obj.db.hidden)

    def test_break_stealth_alerts_everyone_present(self):
        room = _room()
        hider = _char(hidden=True, room=room)
        a, b = _char(), _char()
        a.get_sdesc = b.get_sdesc = lambda: "x"
        room.contents = [hider, a, b]
        with _uid_for(None):
            self.assertTrue(break_stealth(hider, quiet=True))
            self.assertFalse(hider.db.hidden)
            self.assertEqual(get_awareness(a, hider), ALERT)
            self.assertEqual(get_awareness(b, hider), ALERT)

    def test_display_gate(self):
        hider, looker = _char(hidden=True), _char()
        with _uid_for(None):
            self.assertTrue(is_hidden_from(hider, looker))
            set_awareness(looker, hider, ALERT)
            self.assertFalse(is_hidden_from(hider, looker))
        hider.db.hidden = False
        self.assertFalse(is_hidden_from(hider, looker))


class TestHideCommand(TestCase):
    def test_hide_self_sets_state_and_notifies_keepers(self):
        from commands.CmdStealth import CmdHide
        room = _room()
        caller = _char(motorics=0, room=room)
        watcher = _char(resonance=20)
        watcher.get_display_name = lambda looker=None, **k: "you-know-who"
        caller.get_display_name = lambda looker=None, **k: "a lean man"
        room.contents = [caller, watcher]
        cmd = CmdHide()
        cmd.caller = caller
        cmd.args = ""
        with _uid_for(None), \
                patch("world.stealth.randint", return_value=10), \
                patch("world.perception.can_see", return_value=True):
            cmd.func()
        self.assertTrue(caller.db.hidden)
        self.assertIn("keep track", line_of(watcher.msg.call_args))

    def test_stash_object(self):
        from commands.CmdStealth import CmdHide
        room = _room()
        caller = _char(motorics=3, room=room)
        item = MagicMock()
        item.get_display_name = lambda looker=None, **k: "a shiv"
        # `hide <object>` now runs the same guards as `drop` (#2561),
        # and on a bare MagicMock every guard reads TRUE -- `db.
        # integrated` alone refuses the stash. A stand-in for a loose
        # shiv has to actually say it is loose.
        item.db.integrated = False
        caller.is_item_worn.return_value = False
        caller.hands = {}
        caller.search.return_value = item
        cmd = CmdHide()
        cmd.caller = caller
        cmd.args = "shiv"
        cmd.func()
        item.move_to.assert_called_once_with(room, quiet=True)
        self.assertTrue(item.db.hidden)
        self.assertTrue(item.db.stash_roll)


class TestStateTransitionsBreakStealth(TestCase):
    """KO/death own override_place — a hidden character who drops must stop
    being hidden (no "lurking" corpse, no body fading to invisible as
    trackers' awareness decays). Pins the source-level calls."""

    def test_unconscious_and_death_paths_break_stealth(self):
        import inspect
        import typeclasses.characters as chars
        source = inspect.getsource(chars)
        anchors = [
            'self.override_place = "unconscious and motionless."',
            'self.override_place = "lying motionless and deceased."',
        ]
        for anchor in anchors:
            idx = 0
            while True:
                idx = source.find(anchor, idx)
                if idx == -1:
                    break
                window = source[idx:idx + 400]
                self.assertIn("break_stealth", window,
                              f"override_place write without break_stealth "
                              f"nearby: {anchor}")
                idx += len(anchor)


class TestEmergenceBeat(TestCase):
    """A voice must never materialize mid-sentence: a non-quiet break gives
    formerly-unaware observers the emergence line; trackers get nothing."""

    def test_unaware_observers_get_emergence_line(self):
        room = _room()
        hider = _char(hidden=True, room=room)
        hider.get_display_name = lambda looker=None, **k: "a lean man"
        unaware, tracker = _char(), _char()
        unaware.get_sdesc = tracker.get_sdesc = lambda: "x"
        room.contents = [hider, unaware, tracker]
        with _uid_for(None):
            set_awareness(tracker, hider, ALERT)
            break_stealth(hider)
        self.assertIn("emerges from concealment",
                      line_of(unaware.msg.call_args))
        tracker.msg.assert_not_called()

    def test_quiet_break_has_no_emergence(self):
        room = _room()
        hider = _char(hidden=True, room=room)
        unaware = _char()
        unaware.get_sdesc = lambda: "x"
        room.contents = [hider, unaware]
        with _uid_for(None):
            break_stealth(hider, quiet=True)
        unaware.msg.assert_not_called()


class TestWhisperStealth(TestCase):
    """Whisper is the creepy channel ON THE SAY PARENT: never breaks
    stealth, rides the shared speech rails (attribution via the
    sight/voice/stealth chain, payload for NPC brains), leaves an
    unseen-whispered target Suspicious."""

    def _cmd(self, caller, args):
        from commands.CmdCommunication import CmdWhisper
        cmd = CmdWhisper()
        cmd.caller = caller
        cmd.args = args
        cmd.parse()
        return cmd

    def _pair(self, hidden=False):
        room = _room()
        caller = _char(hidden=hidden, room=room)
        target = _char(room=room)
        target.get_display_name = lambda looker=None, **k: "a lean man"
        caller.get_display_name = lambda looker=None, **k: "a shadow"
        caller.search.return_value = target
        room.contents = [caller, target]
        return caller, target

    def _run(self, caller, rendered='Someone whispers to you, "Wakka."'):
        cmd = self._cmd(caller, '"Wakka." to lean man')
        with _uid_for(None), \
                patch("world.speech.render_speech_line",
                      return_value=rendered) as render, \
                patch("world.speech.speech_payload",
                      return_value={"speech": "Wakka.",
                                    "addressed": True}), \
                patch("world.speech.visible_voice_flavor",
                      return_value=None), \
                patch("world.perception.can_see", return_value=True):
            cmd.func()
        return render

    def test_new_syntax_parses(self):
        caller, target = self._pair()
        cmd = self._cmd(caller, '"Wakka." to lean man')
        self.assertEqual(cmd.speech, "Wakka.")
        self.assertEqual(cmd.target_str, "lean man")

    def test_legacy_syntax_still_parses(self):
        caller, target = self._pair()
        cmd = self._cmd(caller, "lean man = Wakka.")
        self.assertEqual(cmd.speech, "Wakka.")
        self.assertEqual(cmd.target_str, "lean man")

    def test_hidden_whisper_never_breaks_stealth(self):
        caller, target = self._pair(hidden=True)
        self._run(caller)
        self.assertTrue(caller.db.hidden)
        with _uid_for(None):
            self.assertEqual(get_awareness(target, caller), SUSPICIOUS)

    def test_rides_the_say_parent(self):
        caller, target = self._pair()
        render = self._run(caller)
        render.assert_called_once()
        self.assertEqual(render.call_args.kwargs.get("verb"), "whispers")
        # the structured payload reaches the target's msg (NPC brains hear)
        self.assertEqual(facts_of(target.msg.call_args).get("speech"), "Wakka.")
        self.assertTrue(facts_of(target.msg.call_args).get("addressed"))

    def test_visible_whisper_leaves_no_awareness_mark(self):
        caller, target = self._pair(hidden=False)
        self._run(caller, rendered='A shadow whispers to you, "Wakka."')
        with _uid_for(None):
            self.assertEqual(get_awareness(target, caller), UNAWARE)

    def test_bystander_who_cannot_see_whisperer_sees_nothing(self):
        caller, target = self._pair(hidden=True)
        bystander = _char()
        bystander.get_sdesc = lambda: "x"
        caller.location.contents.append(bystander)
        self._run(caller)
        bystander.msg.assert_not_called()


class TestStealthAttribution(TestCase):
    """Concealment gates the VISUAL attribution channel: a hidden speaker
    attributes by voice — a known voice names them, a stranger's reads as
    'someone'."""

    def test_hidden_speaker_attributes_by_voice(self):
        from world.voice import resolve_speaker_attribution
        speaker, observer = _char(hidden=True), _char()
        with patch("world.voice.can_see", return_value=True), \
                patch("world.voice.can_hear", return_value=True), \
                patch("world.voice.attempt_voice_discern",
                      return_value="Roony"), \
                patch("world.stealth.is_hidden_from", return_value=True):
            self.assertEqual(
                resolve_speaker_attribution(speaker, observer), "Roony")

    def test_hidden_speaker_unknown_voice_is_someone(self):
        from world.voice import resolve_speaker_attribution
        speaker, observer = _char(hidden=True), _char()
        with patch("world.voice.can_see", return_value=True), \
                patch("world.voice.can_hear", return_value=True), \
                patch("world.voice.attempt_voice_discern",
                      return_value=None), \
                patch("world.stealth.is_hidden_from", return_value=True):
            self.assertEqual(
                resolve_speaker_attribution(speaker, observer), "someone")

    def test_visible_speaker_attributes_by_sight(self):
        from world.voice import resolve_speaker_attribution
        speaker, observer = _char(), _char()
        speaker.get_display_name = lambda looker=None, **k: "a shadow"
        with patch("world.voice.can_see", return_value=True), \
                patch("world.stealth.is_hidden_from", return_value=False):
            self.assertEqual(
                resolve_speaker_attribution(speaker, observer), "a shadow")


class TestLeakSweep(TestCase):
    """Leak-completeness (spec §7): no enumeration path shows a hidden
    target to an unaware observer. Each test drives one real path."""

    def _hidden_char(self):
        c = _char(hidden=True)
        c.get_sdesc = lambda: "a shape"
        return c

    def test_choke_basics(self):
        from world.perception import can_perceive, filter_present
        looker = _char()
        hidden, plain = self._hidden_char(), _char()
        with _uid_for(None):
            self.assertFalse(can_perceive(looker, hidden))
            self.assertTrue(can_perceive(looker, plain))
            self.assertEqual(filter_present(looker, [hidden, plain]),
                             [plain])
            set_awareness(looker, hidden, ALERT)
            self.assertTrue(can_perceive(looker, hidden))

    def test_adjacent_sightings_do_not_count_hidden(self):
        from typeclasses.rooms import Room
        looker = _char()
        hidden = self._hidden_char()
        adjacent = _room(hidden)
        exit_obj = MagicMock()
        exit_obj.destination = adjacent
        # The walker is a sightline since #3753: it looks only into open
        # ground and asks the far room's crowd. A MagicMock `type` is not
        # a word in the open-air set, and a MagicMock base level is not 0.
        adjacent.type = "street"
        adjacent.crowd_base_level = 0
        exit_obj.key = "north"
        room = MagicMock()
        # A sky cell is never glanced from (review of #3753), and a bare
        # MagicMock `is_sky_room` is truthy.
        room.is_sky_room = False
        room.exits = [exit_obj]
        # Production walks `_visible_exits(looker)`, not `.exits`, since
        # the secret-door gate landed (#2588). A bare MagicMock ITERATES
        # EMPTY, so this fixture had been returning "" for every case —
        # the "hidden is filtered" assertion passed vacuously and the
        # ALERT assertion failed. The test stopped exercising the gate
        # the moment production started reading a different attribute.
        room._visible_exits = lambda looker: [exit_obj]
        # The direction is phrased through the footer's helpers since
        # #3755 (`format_exit_phrases` and the two it calls); on a bare
        # MagicMock they return mocks and the one-phrase unpack raises
        # (#3764). Bind the real ones, as `_visible_exits` is bound.
        for name in ("format_exit_phrases", "format_direction_with_alias",
                     "format_direction_list"):
            setattr(room, name, getattr(Room, name).__get__(room))
        # The walker also asks each exit `blocks_sight()` since #3750. A
        # bare MagicMock answers with a truthy MagicMock, which would skip
        # the only exit and make the hidden assertion vacuous again.
        exit_obj.blocks_sight.return_value = False
        sightings = Room.get_adjacent_character_sightings.__get__(room)
        with _uid_for(None):
            self.assertEqual(sightings(looker), "")
            set_awareness(looker, hidden, ALERT)
            self.assertIn("lone figure", sightings(looker))

    def test_adjacent_sightings_stop_at_an_exit_that_blocks_sight(self):
        """#3750: a shut door is in plain sight and the room beyond it
        is not, hidden or no. Same fixture, exit told to block."""
        from typeclasses.rooms import Room
        looker = _char()
        seen = _char()
        adjacent = _room(seen)
        exit_obj = MagicMock()
        exit_obj.destination = adjacent
        # The walker is a sightline since #3753: it looks only into open
        # ground and asks the far room's crowd. A MagicMock `type` is not
        # a word in the open-air set, and a MagicMock base level is not 0.
        adjacent.type = "street"
        adjacent.crowd_base_level = 0
        exit_obj.key = "north"
        exit_obj.blocks_sight.return_value = False
        room = MagicMock()
        room.is_sky_room = False          # a sky cell is never glanced from
        room._visible_exits = lambda looker: [exit_obj]
        for name in ("format_exit_phrases", "format_direction_with_alias",
                     "format_direction_list"):           # #3764, see above
            setattr(room, name, getattr(Room, name).__get__(room))
        sightings = Room.get_adjacent_character_sightings.__get__(room)
        with _uid_for(None):
            self.assertIn("lone figure", sightings(looker))   # control
            exit_obj.blocks_sight.return_value = True
            self.assertEqual(sightings(looker), "")

    def test_identity_targeting_refuses_hidden(self):
        from commands._identity_targeting import resolve_character_target
        caller = _char()
        caller.locks.check_lockstring.return_value = False
        hidden = self._hidden_char()
        with _uid_for(None), \
                patch("commands._identity_targeting."
                      "identity_match_characters",
                      side_effect=lambda c, q, cands: list(cands)):
            self.assertIsNone(
                resolve_character_target(caller, "shape",
                                         candidates=[hidden]))
            set_awareness(caller, hidden, ALERT)
            self.assertIs(
                resolve_character_target(caller, "shape",
                                         candidates=[hidden]),
                hidden)

    def test_emote_charref_candidates_exclude_hidden(self):
        from world.emote import build_char_candidates
        actor = _char()
        hidden = self._hidden_char()
        with _uid_for(None):
            names = [c for _n, c, _rc in
                     build_char_candidates(actor, [actor, hidden])]
        self.assertNotIn(hidden, names)

    def test_llm_present_roster_excludes_hidden(self):
        from typeclasses.llm_npc import LLMNpcMixin
        npc = _char()
        hidden = self._hidden_char()
        room = _room(npc, hidden)
        npc.location = room
        npc._address_handle = lambda t: "a shape"
        present = LLMNpcMixin._present_others.__get__(npc)
        with _uid_for(None):
            self.assertEqual(present(), [])
            set_awareness(npc, hidden, ALERT)
            self.assertEqual(present(), ["a shape"])

    def test_llm_presence_change_ignores_hidden_arrival(self):
        """#2589: a hidden mover's arrival must not enter an unaware NPC's
        buffer or schedule an arrival reaction. The deterministic
        broadcast already says nothing (announce_move_to); this is the
        second enumeration of 'who just arrived' and passes the same
        choke (spec §7). Control: once the NPC is ALERT to them, the
        same call buffers "a shape arrives." and schedules the reaction.
        A departure follows the same gate and never schedules one."""
        import typeclasses.llm_npc as llmnpc
        from typeclasses.llm_npc import LLMNpcMixin
        npc = _char()
        npc.db.llm_driven = True
        hidden = self._hidden_char()
        hidden.ndb.sneaking = None
        hidden.get_display_name = lambda looker=None: "a shape"
        room = _room(npc, hidden)
        npc.location = hidden.location = room
        seen = []
        npc._observe_action = lambda who, line: seen.append(line)
        npc._is_npc_speaker = lambda who: False
        notice = LLMNpcMixin.notice_presence_change.__get__(npc)
        with _uid_for(None), \
                patch.object(llmnpc, "llm_enabled", return_value=True), \
                patch.object(llmnpc, "delay") as d:
            notice(hidden, entered=True)
            notice(hidden, entered=False)
            self.assertEqual(seen, [])
            d.assert_not_called()
            set_awareness(npc, hidden, ALERT)
            notice(hidden, entered=True)
            self.assertEqual(seen, ["a shape arrives."])
            d.assert_called_once()
            self.assertEqual(d.call_args.args[4], "arrival")
            notice(hidden, entered=False)
        self.assertEqual(seen, ["a shape arrives.", "a shape leaves."])
        d.assert_called_once()

    def test_llm_presence_change_waits_for_the_sneak_contest(self):
        """#2589 review: CmdSneak moves the body BEFORE the fresh contest
        in the new room, and that contest resets every loser to Unaware.
        So the room's arrival notice arrives mid-sneak with STALE
        awareness: a leftover ALERT must not buffer the arrival or
        schedule a greeting. Once the sneak is over (the command
        re-issues the notice to whoever kept track), the same ALERT
        record counts. A DEPARTURE mid-sneak is the one production
        delivers (the source-room contest ran before the move, so that
        awareness is fresh): an ALERT watcher still buffers it, and a
        departure never schedules a reaction."""
        import typeclasses.llm_npc as llmnpc
        from typeclasses.llm_npc import LLMNpcMixin
        npc = _char()
        npc.db.llm_driven = True
        hidden = self._hidden_char()
        hidden.get_display_name = lambda looker=None: "a shape"
        room = _room(npc, hidden)
        npc.location = hidden.location = room
        seen = []
        npc._observe_action = lambda who, line: seen.append(line)
        npc._is_npc_speaker = lambda who: False
        notice = LLMNpcMixin.notice_presence_change.__get__(npc)
        with _uid_for(None), \
                patch.object(llmnpc, "llm_enabled", return_value=True), \
                patch.object(llmnpc, "delay") as d:
            set_awareness(npc, hidden, ALERT)      # stale: from before
            hidden.ndb.sneaking = True             # the move is mid-sneak
            notice(hidden, entered=True)
            self.assertEqual(seen, [])
            d.assert_not_called()
            notice(hidden, entered=False)          # leaving, mid-sneak
            self.assertEqual(seen, ["a shape leaves."])
            d.assert_not_called()
            hidden.ndb.sneaking = None             # contest has run
            notice(hidden, entered=True)
        self.assertEqual(seen, ["a shape leaves.", "a shape arrives."])
        d.assert_called_once()


class TestCrowdBonus(TestCase):
    """Blending in is real: crowd density is a hider bonus at every tier."""

    def test_dense_crowd_tips_the_contest(self):
        from world.stealth import contest
        hider, seeker = _char(motorics=1), _char(resonance=2)
        room = MagicMock()
        hider.location = room
        with patch("world.stealth.randint", return_value=10), \
                patch("world.crowd.CrowdSystem.calculate_crowd_level",
                      return_value=3):
            # 10+1+3 vs 10+2: hider holds in the throng
            self.assertLessEqual(contest(hider, seeker), 0)
        with patch("world.stealth.randint", return_value=10), \
                patch("world.crowd.CrowdSystem.calculate_crowd_level",
                      return_value=0):
            # empty street: the same match-up loses
            self.assertGreater(contest(hider, seeker), 0)

    def test_bonus_clamped(self):
        from world.stealth import crowd_hider_bonus
        with patch("world.crowd.CrowdSystem.calculate_crowd_level",
                   return_value=9):
            self.assertEqual(crowd_hider_bonus(MagicMock()), 3)
        with patch("world.crowd.CrowdSystem.calculate_crowd_level",
                   side_effect=Exception("no crowd")):
            self.assertEqual(crowd_hider_bonus(MagicMock()), 0)


class TestLurkPlacement(TestCase):
    def test_crowd_aware_read(self):
        from world.stealth import lurk_placement
        with patch("world.crowd.CrowdSystem.calculate_crowd_level",
                   return_value=3):
            self.assertIn("nervous", lurk_placement(MagicMock()))
        with patch("world.crowd.CrowdSystem.calculate_crowd_level",
                   return_value=0):
            self.assertIn("lurking in the shadows",
                          lurk_placement(MagicMock()))


class TestSeedAwarenessDecaysBeforeComparing(TestCase):
    """Alert propagation must not revive a dead record (#2784).

    `get_awareness` and `hunt_records` both apply lazy decay -- one level
    per AWARENESS_DECAY seconds since contact. `seed_awareness` took
    max() against the RAW stored level and then stamped `t` to now, so a
    long-dead ALERT beat an incoming faint contact and came back at full
    strength with a fresh clock, immune to decay forever after.
    """

    def _seeded(self, stored_level, age, incoming):
        obs = _char()
        obs.db.awareness = {"tgt": {"level": stored_level,
                                    "t": time.time() - age}}
        seed_awareness(obs, "tgt", incoming)
        return obs.db.awareness["tgt"]["level"]

    def test_a_decayed_record_does_not_outrank_a_fresh_contact(self):
        self.assertEqual(
            self._seeded(ALERT, AWARENESS_DECAY * 10, SUSPICIOUS),
            SUSPICIOUS, "a fully decayed ALERT was revived")

    def test_a_live_record_still_wins_over_a_weaker_contact(self):
        self.assertEqual(self._seeded(ALERT, 0, SUSPICIOUS), ALERT)

    def test_a_stronger_contact_still_raises_a_live_record(self):
        self.assertEqual(self._seeded(SUSPICIOUS, 0, ALERT), ALERT)

    def test_partial_decay_is_partial(self):
        # one decay interval elapsed: ALERT(3) -> SEARCHING(2), which
        # still outranks an incoming SUSPICIOUS(1).
        self.assertEqual(
            self._seeded(ALERT, AWARENESS_DECAY * 1.5, SUSPICIOUS),
            SEARCHING)
