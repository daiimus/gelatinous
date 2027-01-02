"""Generic LLM-driven NPC — the engagement loop + agentic tool loop, factored
out of the bartender so any archetype (Companion, …) can think.

The NPC's *job* is its persona archetype (``world/llm/prompt.ARCHETYPES``); this
class is just the **brain**. Subclasses add job mechanics through small hooks:

* ``_handle_directed_speech`` — intercept addressed/special speech before the LLM
  layer (e.g. a bartender's orders / gratitude). Return True if fully handled.
* ``_run_context_tool`` — extend the read-only tools (``look`` is built in here).
* ``_handle_action_tool`` — route an archetype's *action* tool to a real command.
* ``_name_aliases`` — extra words that count as naming this NPC.

Reactor-safety mirrors ``CmdBug``: persona is built on the reactor, the blocking
POST runs off-reactor (``world/llm/client``), and the callbacks orchestrate the
agentic loop back on the reactor. See ``LLM_GAMEMASTER_SPEC`` Phase 1.
"""

import json
import random
import re
from functools import partial
from time import monotonic

from evennia.utils.utils import delay

from typeclasses.characters import Character
from evennia.utils.dbserialize import deserialize

from typeclasses.llm_persona import build_persona
from world.llm import memory as mem
from world.llm.client import llm_enabled, request_embedding, request_turn
from world.llm.prompt import (
    CONTEXT_TOOLS, build_messages, is_echo, parse_turn, schema_for, tool_names,
)

LLM_DIRECTED_COOLDOWN = 4.0    # min seconds between replies to direct address/name
LLM_ENGAGE_HOLD = 600.0        # conversation hold: an engaged NPC defers its
                               # routine (patrol/drift) until the model calls
                               # the `release` tool or this inactivity window
                               # lapses (failsafe for walked-away-from NPCs).
                               # Generous: a long RP pose takes minutes to type.
LLM_AMBIENT_COOLDOWN = 45.0    # rarely volunteers into overheard chatter
LLM_AMBIENT_CHANCE = 0.35      # ...and not every eligible time
LLM_HISTORY_TURNS = 6          # recent turns kept per interlocutor (anti-repetition)
LLM_MAX_TOOL_ROUNDS = 3        # cap the agentic loop so it can't spin forever
LLM_MEMORY_TOPK = 3            # long-term memories recalled into a turn (Phase 2)
LLM_ACTION_BUFFER = 6          # room actions observed (no LLM) → next reply (§8.4)


#: Ways the model refers to the person it is already talking to. The `look`
#: tool hands the patron back for these instead of searching the room (#3370).
_PATRON_WORDS = frozenset({
    "patron", "the patron", "them", "they", "you", "him", "her",
    "speaker", "the speaker", "interlocutor", "customer", "the customer",
    "this person", "the person", "the person i'm speaking to",
})


def _name_gone(npc, named_by):
    """True when the entry a turn's name was read from (*named_by*, see
    `LLMNpcMixin._name_source`) has left *npc*'s memory since.

    A reply takes time, and the record of it is written when it
    arrives. An NPC made to forget somebody while its reply to them is
    still being made must not then write that reply down under the name
    it has just lost: `at_looks_erased` has been and gone, and could
    not drop a record that did not exist yet. Both writers ask this at
    the moment they write (`_remember_turn`, `_store_memory`).

    That is a record written under a forgotten NAME. A record filed
    under a forgotten LOOK is the other half: `_forgotten_since`.

    A mark that is not a key (None, or anything that is not a string)
    names nothing, so nothing has been forgotten. It is a function and
    not a method for the same reason: many tests stand a `MagicMock` in
    for the NPC, and a mock asked this as a method says yes to it, so
    every write was skipped without a word.
    """
    if not named_by or not isinstance(named_by, str):
        return False
    if named_by.startswith("voice:"):
        return named_by[len("voice:"):] not in (npc.voice_memory or {})
    return named_by not in (npc.recognition_memory or {})


def _forgets_so_far(npc):
    """How many forgettings *npc* has been through since it was loaded
    (`LLMNpcMixin.at_looks_erased` counts them)."""
    count = npc.ndb.llm_forgets
    if isinstance(count, bool) or not isinstance(count, int):
        return 0
    return count


def _forgotten_since(npc, subject, forgets_before):
    """True when *npc* has forgotten the look or voice *subject* since
    a turn that began when it had been through *forgets_before*
    forgettings.

    The other half of `_name_gone`. A record goes when it was written
    under a forgotten name, and also when it is filed under a forgotten
    look (`LLMNpcMixin.at_looks_erased`). The second needs no name. An
    NPC that saw through a mask calls the masked figure by a
    description, and what it files about them is filed under a look it
    forgets together with the person it saw through to (#3859). A reply
    to that figure which is still being made when the NPC forgets must
    not be written down afterwards under the look it has just
    forgotten.

    `at_looks_erased` numbers each forgetting and marks every look and
    voice it was told about with that number (`ndb.llm_forgotten`). A
    turn notes the count it began at (`_forgets_so_far`), and both
    writers ask this as they write. A turn that begins after the
    forgetting is written down as a stranger's is.

    It asks what WAS forgotten and guesses nothing, so it cannot
    disagree with `world.identity.erase_look` about which looks went.

    Like `_name_gone` it is a function and takes nothing on trust: a
    count that is not a number, a subject that is not a key or a note
    that is not a dict says nothing was forgotten, so a test that
    stands a `MagicMock` in for the NPC does not lose its writes.
    """
    if isinstance(forgets_before, bool) or not isinstance(forgets_before, int):
        return False
    if not subject or not isinstance(subject, str):
        return False
    marks = npc.ndb.llm_forgotten
    if not isinstance(marks, dict):
        return False
    at = marks.get(subject)
    return isinstance(at, int) and at > forgets_before


class LLMNpcMixin:
    """The reusable LLM brain. Mix into a Character (before it in the MRO)."""

    #: Non-verbal acknowledgements, used when someone thanks this NPC.
    #: Deliberately free of BOTH pronouns and furniture: this fires for every
    #: LLM NPC in the colony, so it cannot know their gender and cannot assume
    #: there is a bar slab to knock on. It used to be imported straight from
    #: ``world.bar`` -- a male, bar-specific set fired raw for all of them
    #: (#2584). A class attribute rather than a module constant so an
    #: archetype can override it in the ordinary Python way; ``db.ack_emotes``
    #: overrides it per NPC for content that wants one voice only.
    ACK_EMOTES = (
        "gives a single slow nod, the kind that's already moved on to the next thing.",
        "raises two fingers in a flat, unhurried salute.",
        "grunts once, low, and lets that be the answer.",
        "nods once, barely, and looks away again.",
        "makes a small gesture with one hand and leaves it at that.",
    )

    # --- engagement entrypoint -------------------------------------------
    def at_msg_receive(self, text=None, from_obj=None, **kwargs):
        """React to heard speech. Job-specific handlers get first crack; the
        LLM layer only runs when both gates (per-NPC + deployment) are on, so a
        scripted NPC is byte-identical with the LLM off."""
        # A refusal of our own command ("You have no radio worn or in
        # hand"): the line a player reads on their screen. No speaker, so
        # it is caught before the speaker guard (#2585).
        # What the line tells us beyond its words rides in the second
        # half of the text pair, never as keywords of its own (#4028).
        from world.perception import REFUSAL, line_and_facts
        text, facts = line_and_facts(text)
        if facts.get("type") == REFUSAL:
            self._hear_refusal(text, verb=facts.get("verb"))
            return True
        speaker = from_obj
        if speaker is None or speaker is self:
            return True
        # §8.4 ambient action-awareness: a pure pose/emote (an *action*, not
        # words) is OBSERVED cheaply into a buffer — NO LLM call — and consumed
        # on the next reply. This is what keeps the single-threaded model from
        # saturating: poses cost nothing until they ride a turn we're making.
        speech = facts.get("speech")
        # Radio traffic (RADIO_COMMS_SPEC §7): delivery already enforced the
        # physical gate (powered tuned device / intact comms organ) and the
        # hearing gate (a deaf listener gets no ``speech``). Distinct from
        # room speech — the source is the AIR, not someone beside us.
        if facts.get("type") == "radio":
            self._hear_radio(speech, speaker, facts)
            return True
        if facts.get("type") == "pose" and not speech:
            if self.db.llm_driven:
                self._observe_action(speaker, text)
                # A wordless pose aimed AT this NPC warrants a reaction (like
                # directed speech). Ambient poses (not aimed at us) stay
                # observe-only, so the model never saturates on room chatter.
                if (facts.get("addressed") and llm_enabled()
                        and not self._is_npc_speaker(speaker)):
                    delay(1.5, self._try_llm_reply, text, speaker, "action")
            return True
        if not speech:
            return True
        if self._handle_directed_speech(speech, speaker, facts):
            return True
        if self.db.llm_driven and llm_enabled():
            kind = self._classify_speech(speech, speaker)
            if kind == "directed":
                delay(1.5, self._try_llm_reply, speech, speaker, "directed")
            elif kind == "ambient":
                delay(1.0, self._try_llm_reply, speech, speaker, "ambient")
        return True

    def at_object_receive(self, moved_obj, source_location, **kwargs):
        """Something was handed to this NPC — offer it to their JOB.

        Receiving is the one venue act that happens to a PERSON rather
        than at a counter: you put the thing in their hands. It was the
        last behaviour welded to a role typeclass, and welded is exactly
        why a corpse handed to the night-shift butcher did nothing
        (#2378)."""
        super().at_object_receive(moved_obj, source_location, **kwargs)
        from world import service
        service.receive(self, moved_obj, source_location)

    def _handle_directed_speech(self, speech, speaker, facts):
        """Service before conversation — the generic intercept (#2350).

        Whoever stands a post can be asked to do the job, and what
        typeclass they are does not enter into it. This used to be a bare
        hook that four venue classes each overrode with their own copy of
        one shape, so an NPC holding the bartender post while being a
        plain `LLMNpc` could not serve at all: the Hub and Howl's swing
        and night keepers stood behind the bar for two thirds of every
        day unable to pour a drink.

        Gratitude is checked FIRST, so "thanks for the rotgut" reads as a
        thank-you rather than a fresh order. Then the post's own handler
        decides, and a refusal falls through to the voice — which is how
        "what's good tonight?" stays conversation.
        """
        # Someone giving their name is CLERICAL, not conversational: write it
        # down and carry on. Deliberately does NOT return — an introduction
        # still deserves a reply, so this records and falls through (#2390).
        self._note_introduction(speech, speaker)
        # Thanks is courtesy, and courtesy ACCOMPANIES a request -- it does
        # not replace one.  "a rotgut, thanks" and "cheers, pour me a
        # rotgut" are orders; this used to return here, so the polite
        # phrasing got a chin-tip and no drink while the rude one worked
        # (#2815).  Record it, acknowledge it, and fall through -- exactly
        # the shape `_note_introduction` takes for the same reason.
        if self._is_gratitude(speech):
            self._note_courtesy(speaker)
            self._acknowledge()
        from world import service
        addressed = bool(facts.get("addressed"))
        # An overheard line must be plausibly aimed HERE before the post
        # gets a look at it; the handler applies its own stricter test on
        # top, so table talk about whiskey doesn't get somebody poured one.
        if not addressed and self._classify_speech(speech, speaker) != "directed":
            return False
        if service.serve(self, speech, speaker, addressed=addressed):
            return True
        # Addressed, standing a post, and it wasn't a service request. With a
        # voice this is simply conversation. WITHOUT one it used to be
        # silence — the keeper stared back — because the curt scripted line
        # lived inside the old order path we just left. A counter that can't
        # talk still has to answer (#2350).
        if (addressed and not llm_enabled()
                and service.post_for(self) is not None
                and hasattr(self, "_llm_fallback")):
            self._llm_fallback()
            return True
        return False

    @staticmethod
    def _is_gratitude(content):
        """Thanks, in any of the ways the colony says it."""
        from world.bar import GRATITUDE_TRIGGERS
        low = (content or "").lower()
        return any(trigger in low for trigger in GRATITUDE_TRIGGERS)

    def _note_introduction(self, speech, speaker):
        """They told us their name — write it down, with no model involved.

        The last mechanic that only existed behind a model turn (#2390). It
        routes through `_remember_person`, so it runs the same REAL `remember`
        command a player would, and inherits its guards: pronouns rejected, a
        no-op re-name skipped. The LLM keeps `remember` for the thing it is
        actually good at — coining a nickname nobody offered.
        """
        if speaker is None or speaker is self:
            return
        try:
            from world.identity import parse_introduction
            name = parse_introduction(speech)
            if name:
                self._remember_person(speaker, name)
        except Exception:  # noqa: BLE001 — never let bookkeeping eat a reply
            pass

    def _note_courtesy(self, speaker):
        """Being thanked nudges this NPC's read on the person UPWARD (#2388).

        Small on purpose: courtesy is cheap, and the point of a decayed sum is
        that a hundred thank-yous still don't outweigh being knifed once. This
        is a PRODUCER of opinion, not a consumer — nothing gates on the score
        yet, deliberately (NPC_TRAITS_SPEC §12, balance pass pending).
        """
        if speaker is None or speaker is self:
            return
        try:
            from world.souls import thoughts
            thoughts.add_opinion(self, self._memory_subject(speaker),
                                 "was_civil", 0.08,
                                 note="they were decent to me")
        except Exception:  # noqa: BLE001 — a feeling must not eat a reply
            pass

    def _acknowledge(self):
        """A throttled, non-verbal nod to thanks, in this NPC's own register."""
        import random
        from time import monotonic
        from world.bar import ACK_COOLDOWN
        now = monotonic()
        if now - (self.ndb.last_ack or 0) < ACK_COOLDOWN:
            return
        self.ndb.last_ack = now
        delay(1.0, self.execute_cmd, f"emote {random.choice(self._ack_emotes())}")

    def _ack_emotes(self):
        """Which acknowledgement register this NPC answers in.

        Per-NPC content wins; otherwise anyone actually tending a counter
        right now gets the bar's set, and everyone else gets the generic
        one. The bar question is asked of the POST (``tender_at`` naming
        this NPC), never of a role flag on the body -- that flag is what
        #2378 exists to remove, and a ripper in a cold room has no taps.
        """
        override = self.db.ack_emotes
        if override:
            return tuple(override)
        try:
            from typeclasses.bar import BarCounter
            from world.bar import BAR_ACK_EMOTES, tender_at
            room = self.location
            for obj in (room.contents if room is not None else ()):
                # Ask only of an actual counter. `tender_at` takes a
                # fixture on faith, and an UNPOSTED one answers "whoever
                # is here serves" -- so handed a chair, a corpse or the
                # NPC itself it cheerfully names the first NPC in the
                # room, which put the taps back in every cold room.
                if not isinstance(obj, BarCounter):
                    continue
                if tender_at(obj) is self:
                    return BAR_ACK_EMOTES
        except Exception:  # noqa: BLE001 — the register is flavour, not truth
            pass
        return self.ACK_EMOTES

    # --- classification --------------------------------------------------
    def _is_npc_speaker(self, speaker):
        """Loop guard: another NPC, so we never react (speech or pose) and two
        LLM-driven NPCs can't ping-pong."""
        return bool(getattr(speaker.db, "is_npc", False)
                    or getattr(speaker.db, "is_bartender_npc", False)
                    or getattr(speaker.db, "llm_driven", False))

    def _classify_speech(self, speech, speaker):
        """Cheap reactor-side gate: ``directed`` | ``ambient`` | ``ignore``."""
        if self._is_npc_speaker(speaker):
            return "ignore"
        # Mid-conversation, the engaged partner doesn't have to keep naming
        # this NPC — their lines stay directed (else a busy room demotes them
        # to ambient and the NPC goes near-mute mid-scene).
        if self._is_engaged_with(speaker):
            return "directed"
        if (self._mentions_self(speech, speaker)
                or self._is_alone_with(speaker)):
            return "directed"
        return "ambient"

    # --- radio comprehension (RADIO_COMMS_SPEC §7) ------------------------

    #: Band-wide address forms — "answer whoever's out there". Only the
    #: ELECTED unit answers these (§7.2 de-confliction).
    _RADIO_BROADCAST_PHRASES = ("all units", "any unit", "all stations",
                                "anyone on this band", "anyone copy",
                                "does anyone copy")

    def _hear_radio(self, speech, speaker, facts):
        """A transmission reached this NPC's device. Gate exactly like room
        speech so a busy band can't saturate the model (§7.2):

        * named directly → answer (directed cooldown);
        * band-wide broadcast → only the elected receiver answers;
        * NPC-sourced (witness reports, bot chatter) → observe-only, ever —
          the loop guard that keeps two NPCs from ping-ponging on the air;
        * everything else → observe into the buffer + the rare gated
          volunteer, mirroring ambient room chatter."""
        if not self.db.llm_driven or not speech:
            return   # no brain to reach, or deaf (delivery sent no words)
        voice = self._radio_voice_handle(speaker)
        freq = facts.get("radio_frequency") or "the air"
        # No parenthetical gloss — small RP models copy the "(...)" shape
        # straight into their dialogue (the Rook greeted a caller as
        # "caller (Rook)" after learning it here).
        band = f" on {freq}" if freq != "the air" else ""
        overheard = f'Over the radio{band}, {voice} said: "{speech}"'
        if not llm_enabled() or self._is_npc_speaker(speaker):
            self._observe_action(speaker, overheard)
            return
        # The dispatcher answers her own band. The JOB — judging the
        # call, rolling the units — is not here and never should have
        # been: it belongs to whoever holds the post, not to whoever
        # happens to be this typeclass (`world/souls/salience.py`,
        # #2228). This is only the voice.
        if self._dispatch_board() is not None and self._on_emergency_band(freq):
            # Heard, but NOT answered from here. The souls layer judges
            # the call first and calls `answer_traffic` once it knows
            # what it did, so she never speaks before she has decided
            # (#2238). Answering on a timer beside the judging was a
            # race she lost whenever the words needed the model.
            self._observe_action(speaker, overheard)
            return
        low = speech.lower()
        broadcast = any(p in low for p in self._RADIO_BROADCAST_PHRASES)
        if self._mentions_self(speech, speaker):
            mode = "radio"                    # named: answer, cooldown-gated
        elif broadcast and facts.get("radio_elected"):
            mode = "radio"                    # "all units": we're the answerer
        elif broadcast:
            self._observe_action(speaker, overheard)
            return                            # someone else's call to take
        else:
            # General chatter: buffer it (colours the next turn), and pass
            # through the ambient gates for the rare volunteer.
            self._observe_action(speaker, overheard)
            mode = "radio_ambient"
        delay(1.5, self._try_llm_reply, speech, speaker, mode)

    def _on_emergency_band(self, freq):
        """Whether traffic arrived on 911. A dispatcher carrying a second
        radio off-shift is just a person on a band, not the desk."""
        try:
            from world.radio import EMERGENCY_BAND, same_band
            return bool(same_band(freq, EMERGENCY_BAND))
        except Exception:  # noqa: BLE001 — a band check never breaks hearing
            return False

    def answer_traffic(self, speech, speaker):
        """Take a radio turn about traffic the desk has just judged.

        Called by the souls layer from the verdict callback, so the
        board is already stamped and `_dispatch_board_line` has
        something true to tell the model. A short beat so the reply
        doesn't tread on the transmission it answers."""
        delay(1.0, self._try_llm_reply, speech, speaker, "radio")

    def _dispatch_board(self):
        """The emergency board this NPC is SITTING at, or None.

        `seated_base_station` is the law — whoever holds the chair holds
        the voice — so the chair is what makes someone the dispatcher.
        No flag on anybody: a relief operator who takes the seat is the
        dispatcher, and an empty chair isn't a condition anything tests
        for, it just means nobody is here to do the job."""
        try:
            from world.radio import (
                EMERGENCY_BAND, frequency_of, same_band, seated_base_station,
            )
            board = seated_base_station(self)
            if board is None:
                return None
            return (board if same_band(frequency_of(board), EMERGENCY_BAND)
                    else None)
        except Exception:  # noqa: BLE001 — no board is a real answer
            return None

    def _radio_voice_handle(self, speaker):
        """How this NPC knows the voice on the air — voice-only attribution
        (shared with the player echo render; a modulator defeats it)."""
        try:
            from world.radio import radio_voice_handle
            return radio_voice_handle(speaker, self)
        except Exception:  # noqa: BLE001 — attribution is never load-bearing
            return "an unfamiliar voice"

    def _radio_subject(self, patron):
        """Memory scoping for a voice on the air: the VOICE identity, never
        the visual one — over radio this NPC has never SEEN the speaker, so
        dossier/memory must not leak cross-sensory identity."""
        try:
            from world.voice import get_apparent_voice_uid
            uid = get_apparent_voice_uid(patron)
            return f"voice:{uid}" if uid else self._hist_key(patron)
        except Exception:  # noqa: BLE001
            return self._hist_key(patron)

    def _is_engaged_with(self, speaker):
        """Whether the conversation hold is active AND held for this speaker."""
        until = self.ndb.llm_engaged_until
        return bool(until and monotonic() < until
                    and self.ndb.llm_engaged_with in self._thread_keys(
                        self._memory_subject(speaker)))

    def _is_alone_with(self, speaker):
        """True when no other character THIS NPC PERCEIVES shares the room — so
        the speaker can only be talking to this NPC. A hidden bystander the
        NPC has lost does not count (#3767; owner, 2026-10-24: "If they're
        hidden, an NPC shouldn't see them."): the same presence gate as the
        PRESENT roster and the arrival notice."""
        if not self.location:
            return False
        from world.perception import can_perceive
        return not any(
            o is not self and o is not speaker and isinstance(o, Character)
            and can_perceive(self, o)
            for o in self.location.contents
        )

    #: Openers people put in front of a name. Stripped so "hey st.
    #: rivera" reaches the resolver as "st. rivera".
    _VOCATIVE_OPENERS = ("hey", "hi", "hello", "yo", "oi", "excuse me",
                         "pardon me", "scuse me", "'scuse me", "ey")

    @staticmethod
    def _address_candidates(low):
        """The parts of a line that could be a form of address.

        People put the name at one end: "Jordan, what's good here?" or
        "what's good here, Jordan?". Scanning every WORD instead would
        make any sentence containing "woman" address every woman in the
        room, because sdesc words are legitimate ways to refer to
        someone.
        """
        chunks = []
        if "," in low:
            chunks.append(low.partition(",")[0])
            chunks.append(low.rpartition(",")[2])
        else:
            chunks.append(low)
        out = []
        for chunk in chunks:
            chunk = chunk.strip(" .!?~-")
            if not chunk or len(chunk.split()) > 4:
                continue
            out.append(chunk)
            for opener in LLMNpcMixin._VOCATIVE_OPENERS:
                if chunk.startswith(opener + " "):
                    out.append(chunk[len(opener):].strip())
        return [c for c in out if c]

    def _mentions_self(self, speech, speaker=None):
        """Whether a line names this NPC.

        The old test was `self.key` as a bare substring, so only the
        COMPLETE key counted: "Jordan, what's worth drinking here?" was
        ignored while "Jordan St. Rivera, ..." got an immediate answer.
        53 of 78 LLM NPCs were in that state. Mononyms worked because the
        whole key IS the first name -- Sable, Sully, Petra, Vesper -- and
        those are the ones that get demoed, which is why it went
        unnoticed (#2429).

        This adds, and removes nothing: the key, the keyword and the
        job's words all still count. On top of them, a speaker can use
        any handle the game already lets them TARGET with --
        `world.search.is_identity_match`, the same resolver behind `look`
        and `attack`, which resolves a name they have assigned or a
        descriptor they can see. So "Jordan" reaches Jordan for someone
        who knows Jordan.

        OWNER RULING (#2928): a stranger must NOT be able to address an
        NPC by a true name they have no in-character way to know --
        "that makes no sense for RP". Live, only 6 of 78 of these NPCs
        present their name at all; the rest read as "a lean woman in a
        thermal shirt", so the bare-key match was letting anyone
        first-name someone they had never met.

        That also settles a conflict:
        `IDENTITY_RECOGNITION_SPEC` §Target Resolution blocks real keys
        for non-Builders, while
        `test_bar.test_off_shift_the_role_word_is_not_theirs` asserted
        the opposite for address. The spec wins; that test now covers
        the staff carve-out instead.

        What still reaches an NPC:

        * the JOB's words -- whoever stands the bar answers to
          "bartender" whether or not you know their name. Public by
          construction, and ungated;
        * anything the speaker could TARGET them with, via
          `world.search.is_identity_match`: a name they have assigned,
          or a descriptor they can see;
        * the real key, for Builders only, which is the carve-out the
          spec reserves so staff can drive NPCs while testing.
        """
        low = (speech or "").lower()

        # Public: the post's vocabulary, not the person's name.
        for alias in self._name_aliases():
            if alias and alias.lower() in low:
                return True

        if speaker is None:
            return False

        # The spec's Builder carve-out for real keys.
        from world.search import may_use_real_names
        if may_use_real_names(speaker):
            if self.key and self.key.lower() in low:
                return True

        from world.search import is_identity_match
        return any(is_identity_match(speaker, self, cand)
                   for cand in self._address_candidates(low))

    def _name_aliases(self):
        """Extra words that count as naming this NPC — its JOB's words.

        Whoever is standing the bar answers to "bartender", and whoever
        is standing it tomorrow answers to it too. This used to live on
        the role typeclass, so a successor inherited the post and not the
        name for it (#2352). A subclass may still override."""
        from world import service
        return service.aliases_for(self)

    def _llm_fallback(self):
        """What this NPC says when addressed with no voice to improvise.

        The job's line, because the job is what was addressed. Silence is
        correct for a post with no line and for anyone off duty."""
        from world import service
        line = service.fallback_for(self)
        if line and self.location:
            self.execute_cmd(f"say {line}")

    # --- request orchestration -------------------------------------------
    def _try_llm_reply(self, line, patron, mode, on_fail=None):
        """Route a conversational line to the LLM sidecar, off the reactor.

        Returns True if the LLM path was taken (caller suppresses any scripted
        fallback), False if gated/throttled off so the caller can fall back.
        """
        if not self.db.llm_driven or not llm_enabled():
            return False
        radio = mode in ("radio", "radio_ambient")
        # Radio is the one channel that legitimately crosses rooms — the
        # device is the gate (§7.5), already enforced at delivery. Everything
        # else requires sharing the room.
        if not radio and (
                not self.location
                or getattr(patron, "location", None) is not self.location):
            return False

        now = monotonic()
        last = self.ndb.last_llm or 0
        if mode in ("ambient", "arrival", "radio_ambient"):
            # Volunteering into the room (overheard chatter or someone walking
            # in) is rate-limited and probabilistic so the NPC doesn't pounce.
            if now - last < LLM_AMBIENT_COOLDOWN:
                return True  # throttled: stay silent rather than spam
            if random.random() > LLM_AMBIENT_CHANCE:
                return True  # eligible, but didn't bite this time
        elif now - last < LLM_DIRECTED_COOLDOWN:
            return True
        self.ndb.last_llm = now
        if mode in ("directed", "action"):
            # Conversation hold: don't wander off mid-exchange. Rolling —
            # refreshed every directed turn AND every pose aimed at us (an RP
            # scene is mostly poses); the model releases it early via the
            # `release` tool. Keyed to the partner so their lines stay
            # directed without re-naming us each turn.
            self.ndb.llm_engaged_until = now + LLM_ENGAGE_HOLD
            self.ndb.llm_engaged_with = (
                self._radio_subject(patron) if radio
                else self._memory_subject(patron))

        # Capture everything reactor-side BEFORE threading (SQLite/Evennia-thread
        # contract). The agentic loop re-calls from the reactor-side callback.
        # Radio turns attribute by VOICE and carry no visual perception — the
        # speaker isn't in front of us (§7.1); memory scopes to the voice
        # identity so nothing cross-sensory leaks.
        persona = build_persona(self)
        speaker_name = (self._radio_voice_handle(patron) if radio
                        else self._address_handle(patron))
        # Whose name that handle is, when it is a name. Worked out here,
        # with the handle, and not when the turn is filed: the reply can
        # take a minute, and the model may name them anew in it.
        named_by = self._name_source(patron, speaker_name, radio)
        # How many forgettings this NPC had been through when the turn
        # began: what the turn files must not be written under a look
        # it forgets while the reply is being made (`_forgotten_since`).
        forgets_before = _forgets_so_far(self)
        perception = None if radio else self._perceive(patron)
        subject = (self._radio_subject(patron) if radio
                   else self._memory_subject(patron))
        history = self._recent_history(patron, subject=subject)
        relationship = self._relationship_line(subject, patron)
        events = self._drain_actions()  # what we've witnessed since last reply
        present = self._present_others(patron)  # who else is in the room now
        on_fail = on_fail or self._llm_silent

        state = self._soul_state_line()
        board = self._dispatch_board_line() if radio else None
        if board:
            state = f"{state} {board}".strip() if state else board

        def _go(memories):
            messages = build_messages(persona, speaker_name, line or "", mode,
                                      perception, history, memories=memories,
                                      relationship=relationship, events=events,
                                      present=present, state=state)
            self._agentic_round(messages, persona, patron, line or "",
                                speaker_name, on_fail, rounds=0,
                                subject=subject, mode=mode,
                                named_by=named_by,
                                forgets_before=forgets_before)

        def _with_query_vec(vec):
            # reactor-side: score this NPC's memories against the line, inject.
            try:
                # PERSIST THE BUMP. `_load_memories` returns a
                # DESERIALIZED copy, and `retrieve` mutates the records
                # it returns — setting `last_seen` and bumping `uses` —
                # on that copy, which is turned into prompt text and
                # then discarded. Nothing ever assigned back, so recall
                # has never strengthened a memory: 2,172 of 2,193 live
                # records had `uses == 0` (#2728).
                #
                # `prune` ranks by `salience`, which reads `uses` and
                # `last_seen`. Frozen at zero, that signal never varies,
                # so which memories an NPC keeps was decided by
                # everything EXCEPT how often they were actually
                # recalled — the opposite of the documented design.
                records = self._load_memories()
                hits = mem.retrieve(vec, records,
                                    k=LLM_MEMORY_TOPK,
                                    subject=self._memory_scope(subject))
                if hits:
                    self.db.llm_memories = records
                _go(mem.memory_texts(hits))
            except Exception:  # noqa: BLE001 — memory is best-effort
                _go(None)

        # Phase 2: recall before generating. Skip the embed round-trip entirely
        # when there's nothing to recall (first-ever interactions add no latency);
        # any embed failure degrades to a memoryless reply.
        if line and self._load_memories():
            request_embedding(line, on_done=_with_query_vec,
                              on_fail=lambda: _go(None))
        else:
            _go(None)
        return True

    # --- long-term memory (Phase 2) --------------------------------------

    def _memory_subject(self, patron):
        """The recognition identity to scope memory by — the *perceived*
        identity (apparent_uid), so memory rides the same spine as recognition
        and a disguise reads as a stranger (NPC_MEMORY_AND_IDENTITY_SPEC §1).
        Falls back to object id for pre-chargen shells with no apparent_uid."""
        try:
            from world.identity import get_apparent_uid
            return get_apparent_uid(patron) or self._hist_key(patron)
        except Exception:  # noqa: BLE001 — never break a reply over keying
            return self._hist_key(patron)

    def _memory_scope(self, subject):
        """Every face this NPC believes is the same person as *subject*.

        Memory is keyed on the PERCEIVED identity, which is right — a
        disguise should read as a stranger. But once the NPC has connected
        two presentations, whether by piercing the disguise or by being shown
        papers, what it was told under one face has to be recallable under the
        other. The `linked_to` chain already recorded that belief and nothing
        consulted it, so the connection existed and the memories still did not
        follow it (#2410).

        Uses `linked_family` rather than a forward walk, because identity is
        symmetric: which face you are looking at right now must not decide
        whether you can remember them.

        Returns the family, or the bare subject when nothing is linked — so
        the ordinary case stays exactly as it was.
        """
        try:
            from world.identity import linked_family
            chain = linked_family(self.recognition_memory or {}, subject)
            return chain if len(chain) > 1 else subject
        except Exception:  # noqa: BLE001 — recall must not break on bad links
            return subject

    def _load_memories(self):
        """This NPC's stored memory records as plain dicts (deserialized)."""
        return deserialize(self.db.llm_memories) or []

    # --- room presence: who's here, who comes and goes -------------------

    def _address_handle(self, target):
        """The handle the model should use to REFER to ``target``: a name this NPC
        has assigned it, else the clothing-free CORE sdesc ("a stocky droog") —
        NOT the full sdesc, whose garment clause ("...in an armored leather
        jacket") makes the model point at, and paraphrase, clothing. The char-ref
        matcher resolves the short form; the render restores the full per-observer
        identity for onlookers."""
        from world.identity import get_assigned_name, get_short_sdesc
        try:
            return get_assigned_name(self, target) or get_short_sdesc(target)
        except Exception:  # noqa: BLE001 — fall back to the standard display name
            return target.get_display_name(self)

    def _present_others(self, patron=None):
        """The characters sharing this NPC's room right now, each by the handle
        THIS NPC would address them by (so the model can reference them and the
        world renders per-observer). The current speaker is excluded — they're
        already in PERCEPTION — and other NPCs are kept (they're really here).
        Capped to keep the prompt bounded in a crowded room."""
        loc = self.location
        if not loc:
            return []
        from world.perception import can_perceive
        names = []
        for obj in loc.contents:
            if obj is self or obj is patron:
                continue
            if not hasattr(obj, "get_sdesc"):
                continue
            # Presence gate (stealth spec §7): the model's PRESENT roster
            # only lists people this NPC actually perceives — a hidden
            # character doesn't leak into an NPC brain's context.
            if not can_perceive(self, obj):
                continue
            name = self._address_handle(obj)
            if name:
                names.append(name)
        return names[:8]

    def notice_presence_change(self, mover, entered):
        """The room tells us a character entered (``entered=True``) or left.

        We BUFFER it cheaply as a witnessed event (no LLM) — it rides the next
        reply via ``[RECENTLY]`` — so the NPC's sense of the room stays current.
        A non-NPC ARRIVAL may additionally provoke a gated, probabilistic
        reaction (a greeting/acknowledgement), throttled like ambient chatter so
        the NPC notices newcomers without pouncing on everyone who walks by.
        Departures and other NPCs' comings/goings are observe-only."""
        if not self.db.llm_driven or mover is self:
            return
        # The presence gate (STEALTH_AND_DETECTION_SPEC §7), the same one
        # `_present_others` passes. The room's own broadcast tells the
        # unaware nothing about a hidden mover (announce_move_from /
        # announce_move_to); this is a second enumeration of "who just
        # arrived", and without the gate the NPC buffered an arrival it
        # never perceived and could greet the sneaker aloud, in front of
        # everyone (#2589).
        from world.perception import can_perceive
        if not can_perceive(self, mover):
            return
        # Mid-sneak, the arrival is not decided yet: CmdSneak moves the
        # body first and runs the fresh contest in the new room after,
        # resetting every loser to Unaware. An awareness record read HERE
        # is the stale one, so a leftover ALERT would buffer an arrival
        # the contest is about to take away and schedule a greeting at a
        # sneaker nobody caught. The command re-issues this notice to the
        # observers who kept track once the contest has run (#2589).
        if entered and getattr(getattr(mover, "ndb", None), "sneaking", None) is True:
            return
        try:
            name = mover.get_display_name(self)
        except Exception:  # noqa: BLE001
            return
        self._observe_action(mover, f"{name} {'arrives' if entered else 'leaves'}.")
        if (entered and llm_enabled() and not self._is_npc_speaker(mover)):
            delay(1.5, self._try_llm_reply, None, mover, "arrival")

    # --- ambient action-awareness (§8.4) ---------------------------------

    def perceive_forced_command(self, raw):
        """An outside will (the admin ``force`` command) just drove this body.

        Let the brain perceive what it did as its OWN act — the GM speaks
        *through* the NPC, so the model carries on owning the line/gesture
        instead of having no memory of it next turn. Buffered like any
        witnessed event; it rides the next reply's [RECENTLY] block."""
        if not self.db.llm_driven or not raw:
            return
        raw = " ".join(str(raw).split())
        parts = raw.split(None, 1)
        verb = parts[0].lower() if parts else ""
        rest = parts[1] if len(parts) > 1 else ""
        if verb in ("say", "'") and rest:
            text = f'You yourself just said: "{rest}"'
        elif verb in ("pose", "emote", ";", ":") and rest:
            text = f"You yourself just did: {rest}"
        else:
            text = f"You yourself just did this: {raw}"
        self._observe_action(self, text)

    def _hear_refusal(self, text, verb=None):
        """A command of ours was refused — `xmit` with no radio in hand, a
        set switched off or sweeping (#2585). The same line a player reads
        on their screen, read three ways: flagged for the turn in flight, so
        `_transmit_words` learns its words never went out and the turn does
        not remember them as said; for an LLM-driven body, buffered as a
        witnessed event so the next turn knows what it could not do; and,
        when the refused verb is ``transmit``, raised to the soul as the
        comms goal (#3777), so the body readies its radio through the
        think tree whether or not a model is behind it."""
        clean = text[0] if isinstance(text, tuple) else text
        clean = " ".join(str(clean or "").split())
        self.ndb.llm_refused = clean or "refused"
        if verb == "transmit":
            from world.souls.comms import wants_comms
            if wants_comms(self):
                self.db.soul_comms_pending = True
        if self.db.llm_driven and clean:
            self._observe_action(None, f"You could not: {clean}")

    def _observe_action(self, actor, text):
        """Buffer a witnessed room action — reactor-side, NO LLM. Already
        rendered from this NPC's POV (names resolved), so just keep the text."""
        if not text:
            return
        from evennia.utils.ansi import strip_ansi
        clean = " ".join(strip_ansi(text).split())[:200]
        if not clean:
            return
        buf = list(self.ndb.action_buffer or [])
        buf.append(clean)
        self.ndb.action_buffer = buf[-LLM_ACTION_BUFFER:]

    def _drain_actions(self):
        """Recent witnessed actions, consumed (cleared) for this turn."""
        buf = list(self.ndb.action_buffer or [])
        self.ndb.action_buffer = []
        return buf

    # --- per-identity dossier: aliases + affective read (§8.3) ------------

    def _dossiers(self):
        """Per-identity dossiers (apparent_uid -> {aliases, valence}). Plain,
        deserialized, GM-readable (NPC_MEMORY_AND_IDENTITY_SPEC §2/§3)."""
        return deserialize(self.db.llm_dossiers) or {}

    def _relationship_line(self, subject, patron):
        """A one-line WHO summary for the prompt — the names this NPC knows the
        person by + its read on them. ``None`` for a clean stranger.

        THE READ IS THE ENGINE'S, NOT THE MODEL'S. It used to be a free-text
        valence that the `feel` tool wrote and this line read back — the
        two-brain law running backwards, with the model authoring a state the
        game stored. Opinion is now the decayed sum of what the person
        actually DID (`souls.thoughts`), derived on read. Souls decide; the
        voice is handed the answer.
        """
        from world.souls import thoughts
        # Every face this NPC believes is the same person (#3371). Memory
        # retrieval already follows the identity chain (#2410); the WHO
        # line did not, so a grudge earned as face A read neutral on face
        # B and the aliases of the other face never showed. Owner ruling
        # 2026-09-13, option A: connecting faces is a FULL merge -- aliases
        # union, opinion SUMS across the family.
        scope = self._memory_scope(subject)
        family = list(scope) if isinstance(scope, (list, tuple)) else [subject]
        dossiers = self._dossiers()
        aliases = []
        for uid in family:
            for a in ((dossiers.get(uid) or {}).get("aliases") or []):
                if a and a not in aliases:
                    aliases.append(a)
        # Papers something VOUCHED for, across the family -- the NPC-side
        # twin of `recall`'s "Papers:" rows (#2408); previously produced
        # nowhere on this path, so a verified ID changed nothing.
        papers = []
        try:
            from world.identity import attestations
            for uid in family:
                for row in attestations(self, uid):
                    name = row.get("name")
                    if not name:
                        continue
                    tag = f"'{name}' ({row.get('issuer') or 'papers'}"
                    tag += ")" if row.get("verified") else ", unverified)"
                    if tag not in papers:
                        papers.append(tag)
        except Exception:  # noqa: BLE001 -- papers are a bonus, never a crash
            pass
        band = thoughts.opinion_band(thoughts.opinion_over(self, family))
        if not aliases and not papers and band == "neutral":
            return None
        parts = []
        if len(aliases) == 1:
            parts.append(f"you know them as '{aliases[0]}'")
        elif aliases:
            parts.append("you've known them as "
                         + ", ".join(f"'{a}'" for a in aliases))
        if len(family) > 1:
            parts.append("you know these are the same person under different faces")
        if papers:
            parts.append("papers vouch for them as " + ", ".join(papers))
        if band != "neutral":
            read = f"your read on them: {band}"
            because = thoughts.opinion_note_over(self, family)
            if because:
                # cite the REASON, so the voice narrates the engine's
                # grievance instead of inventing its own
                read += f" (because {because})"
            parts.append(read)
        return ("; ".join(parts) + ".") if parts else None

    def _note_alias(self, subject, name):
        """Record a name in this person's alias history (capped, deduped)."""
        d = self._dossiers()
        entry = dict(d.get(subject) or {"aliases": [], "valence": "neutral"})
        aliases = [a for a in (entry.get("aliases") or []) if a]
        if name not in aliases:
            aliases.append(name)
        entry["aliases"] = aliases[-8:]
        d[subject] = entry
        self.db.llm_dossiers = d

    def _name_source(self, patron, handle, radio=False):
        """The key of the entry *handle* was read from, when *handle*
        is a NAME this NPC holds for *patron*; None when it is a
        description.

        *handle* is what `_address_handle` or `_radio_voice_handle` has
        just returned for them. Face to face a name is stored on a
        look, which is not always the look in front of the NPC: a look
        it watched arrive answers to the name of the one it came from
        (`world.identity.resolve_assigned_name`). On the air a name is
        read from a voice entry, given here as ``voice:<uid>``: the
        heard voice's own, or another voice of the same body that this
        NPC had named, when it places a disguised voice by it
        (`world.voice.named_voice_entry`).

        The handle is compared with the name on that entry. So nothing
        is asked twice and no roll is made here, and a voice the NPC
        failed to place, or a handle that came from anywhere else, gets
        None. What a turn files is marked with the answer
        (`_remember_turn`, `_store_memory`), so that forgetting the
        name takes what was written under it (`at_looks_erased`).
        """
        if patron is None or not handle:
            return None
        try:
            if radio:
                from world.voice import named_voice_entry
                source, entry = named_voice_entry(self, patron)
                held = (entry or {}).get("assigned_name")
                return f"voice:{source}" if held and held == handle else None
            from world.identity import (
                get_recognisable_uid, resolve_assigned_name)
            held, source = resolve_assigned_name(
                self.recognition_memory or {}, get_recognisable_uid(patron))
            return source if held and held == handle else None
        except Exception:  # noqa: BLE001 — never break a reply over bookkeeping
            return None

    def at_looks_erased(self, looks, voices=()):
        """Drop what this NPC wrote down for itself about looks and
        voices it has just forgotten (#3841).

        Called by `world.identity.erase_look`, the one door forgetting
        goes through, with the looks and the voices that have just left
        this NPC's recognition and voice memory. A look it held no
        entry for, and knew only because it saw through it to the
        forgotten person, is one of them (#3859). So is a voice it
        held no entry for and could tell only as theirs (#3861): what
        it filed under that voice goes, also from before it worked
        out whose it was. Owner, 2026-11-15:
        "This should be identical to what a player loses. Their
        behavior is ideally identical to avoid cheating/hacking." A
        player who forgets a look is left with no memory of it. An NPC
        also keeps records of its own, and each of them is put back in
        front of the model, so each goes:

        * the names it knew them by (`db.llm_dossiers`), which
          `_relationship_line` hands back as "you know them as ...";
        * what was said between them (`db.llm_memories`);
        * the turns of the conversation (`ndb.llm_history`, see
          `_drop_turns_said_under`);
        * its read on them (`db.soul_opinions`), which
          `_relationship_line` hands back with the reason: "your read
          on them: wary (because they put hands on me)". The owner
          ruled on this one by itself (#3851, 2026-11-16, see
          `world.souls.thoughts.forget_opinions`).

        A record goes when it is FILED UNDER a forgotten look or voice
        (its ``subject``; a voice on the air is ``voice:<uid>``), and
        also when it was WRITTEN UNDER A FORGOTTEN NAME (its
        ``named_by``, see `_name_source`). The second matters when a
        look that stays once answered to the name that goes. This NPC
        watched a mask go on, served the masked figure as "Moth", and
        later gave that figure a name of its own: what it wrote down
        while it called them Moth reads "Moth said ...", and is filed
        under the look it keeps.

        What stays:

        * everything filed under, and written under the name of, a
          look or a voice that was not erased, whoever it belongs to.
          A second name it holds for the same person keeps its own
          read on them, whenever that read was earned (#3859; owner,
          2026-11-16: "Yeah, your assessment is solid.");
        * what is filed under nobody: a mood, and a general memory a
          mood wrote ("I remember: they put hands on me."). So an NPC
          made to forget whoever attacked it is still shaken;
        * the lines waiting in the buffer of what it has just seen
          happen. They are already written out, as a player's screen
          is, and can show the name once more, in its next reply;
        * what the model itself said. A reply that spoke the name to
          somebody else is kept as it was said;
        * a record written before records carried ``named_by``, unless
          it is filed under a forgotten look.

        The conversation hold is attention, not memory: an NPC made to
        forget the person it is talking to goes on listening to them
        until the hold runs out.

        A reply that is still being made cannot be dropped here: its
        record does not exist yet. So each forgetting is numbered, and
        the looks and voices it took are marked with the number, for
        the two writers to ask about when the reply arrives
        (`_forgotten_since`).
        """
        keys = {str(look) for look in (looks or ()) if look}
        keys |= {f"voice:{voice}" for voice in (voices or ()) if voice}
        if not keys:
            return
        count = _forgets_so_far(self) + 1
        marks = self.ndb.llm_forgotten
        marks = dict(marks) if isinstance(marks, dict) else {}
        marks.update(dict.fromkeys(keys, count))
        self.ndb.llm_forgets, self.ndb.llm_forgotten = count, marks
        dossiers = self._dossiers()
        if keys.intersection(dossiers):
            self.db.llm_dossiers = {
                uid: row for uid, row in dossiers.items() if uid not in keys}
        memories = self._load_memories()
        kept = [rec for rec in memories
                if rec.get("subject") not in keys
                and rec.get("named_by") not in keys]
        if len(kept) != len(memories):
            self.db.llm_memories = kept
        self._drop_turns_said_under(keys)
        from world.souls import thoughts
        thoughts.forget_opinions(self, keys)

    def _drop_turns_said_under(self, keys):
        """Take the turns spoken under *keys*, or written under their
        names, out of the short-term threads.

        A thread is filed under whichever look of a person spoke last,
        and holds the turns of every look this NPC had connected to it
        (`_remember_turn`). So the turns of a forgotten look can sit in
        a thread filed under a look that stays, and the turns of a look
        that stays can sit in a thread filed under the forgotten one.
        Each turn records the look it was said under, and whose name
        the speaker was called by. A thread that holds a turn to be
        forgotten, or is filed under a forgotten look, is taken apart,
        and what is left of it is filed under the look each turn was
        said under. `_recent_history` joins those again for as long as
        the NPC still connects the looks. A thread that holds nothing
        to forget, and has nothing put back into it, is left exactly as
        it is.

        A turn with no record of its own counts as said under the key
        its thread is filed under: the developer console can put back a
        thread saved before turns carried one.
        """
        history = self.ndb.llm_history or {}
        rebuilt, refiled = {}, set()
        taken_apart = False
        for key, turns in history.items():
            said_under = [turn.get("subject") or key for turn in turns]
            lost = [subject in keys or turn.get("named_by") in keys
                    for turn, subject in zip(turns, said_under)]
            if key not in keys and not any(lost):
                rebuilt.setdefault(key, []).extend(turns)
                continue
            taken_apart = True
            for turn, subject, gone in zip(turns, said_under, lost):
                if not gone:
                    rebuilt.setdefault(subject, []).append(turn)
                    refiled.add(subject)
        if not taken_apart:
            return
        for key in refiled:
            rebuilt[key] = sorted(
                rebuilt[key], key=lambda turn: turn.get("n", 0))[
                    -LLM_HISTORY_TURNS:]
        self.ndb.llm_history = rebuilt

    # `_set_valence` is GONE (#2388). The NPC's read on a person is derived
    # from `souls.thoughts.opinion_of` now — see `_relationship_line`. The old
    # method let the model write a free-text state that the game then stored
    # and read back, which is the two-brain law inverted; the docstring even
    # promised trust/consent would consult it, which would have made a
    # MECHANIC depend on a model turn (platform law 4).
    #
    # Existing `llm_dossiers[uid]["valence"]` strings are simply ignored.
    # They are left in place rather than migrated away: they are inert, they
    # cost nothing, and they are a readable record of what each NPC used to
    # think for anyone reviewing the transition.

    def _store_memory(self, patron, speaker_name, line, speech, subject=None,
                      named_by=None, forgets_before=None):
        """Remember this exchange: embed it off-reactor, then write a record
        (scoped to the interlocutor) and prune. Fire-and-forget — runs after the
        reply has already rendered, so it never delays the NPC. ``subject``
        overrides the scoping identity (voice-scoped on radio turns) so
        storage always matches what retrieval will look under. ``named_by``
        is whose name ``speaker_name`` is, when it is a name
        (`_name_source`); the record keeps it. ``forgets_before`` is the
        count of forgettings the turn began at (`_forgotten_since`); it
        is asked about as the record is written, and is not kept."""
        if not line:
            return
        text = f'{speaker_name} said: "{line}"'
        if speech:
            text += f' — I answered: "{speech}"'
        subject = subject or self._memory_subject(patron)

        def _save(vec):
            if (_name_gone(self, named_by)
                    or _forgotten_since(self, subject, forgets_before)):
                return      # forgotten while this was on its way (#3841)
            # `remember`, not append-and-prune: a repeat strengthens the
            # memory it already has instead of cloning it (#2242).
            self.db.llm_memories = mem.remember(
                self._load_memories(), text, vec, subject=subject,
                named_by=named_by)

        def _save_unvectored():
            # The embedder is unreachable, but this still HAPPENED. Write
            # the text with no vector: it cannot be recalled by similarity
            # until backfilled, and `prune` drops it before anything that
            # can — but the NPC lived through it, and an imprint taken
            # during a sidecar outage used to carry an empty mind forward
            # permanently, with nothing to backfill from (#2360).
            _save(None)

        request_embedding(text, on_done=_save, on_fail=_save_unvectored)

    def _soul_state_line(self):
        """Self-state for ensouled NPCs: WHERE the body is and what it's
        doing, plus the mood the souls engine produced — for the voice
        to NARRATE, never to decide with (the two-brain law, §11). The
        voice follows the body: a vendor met off-shift at the bathhouse
        must not speak as if she were behind her cart. None for
        unsouled NPCs."""
        try:
            if not self.tags.get("soul", category="npc_role"):
                return None
            from world.souls import thoughts
            band = thoughts.mood_band(thoughts.mood(self))
            mood_line = {
                "bright": "You are in good spirits today.",
                "level": "You are steady today.",
                "low": "You are worn down and short on patience today.",
                "grim": "You are at the end of a very bad stretch, and it "
                        "shows.",
            }.get(band, "")
            post = self.db.soul_post
            home = self.db.soul_home
            goal = (self.db.soul_job or {}).get("goal")
            here = self.location
            if post is not None and here == post:
                where = "You are at your post, on the job."
            elif home is not None and here == home:
                where = "You are at home, off duty."
            elif goal in ("hunger", "social"):
                where = (f"You are off duty and away from your post, out "
                         f"at {here.key}." if here else
                         "You are off duty, out and about.")
            elif goal is not None:
                where = "You are out on an errand, mid-task."
            else:
                where = (f"You are off duty, away from your post, at "
                         f"{here.key}." if here else "You are off duty.")
            return f"{where} {mood_line}".strip()
        except Exception:  # noqa: BLE001 — a feeling must not break a reply
            return None

    @staticmethod
    def _suspect_line(board):
        """What the caller said about the person — or that they didn't.

        Never a description she wasn't given. The units carry the same
        silhouette she does, so if the caller was vague, everyone is
        vague together and the unit is hoping to catch them at it."""
        suspect = (board or {}).get("suspect") or {}
        text = str(suspect.get("text") or "").strip()
        if suspect.get("anonymous"):
            return (" The caller described NOBODY — just that a person "
                    "was involved. You have no description to give and "
                    "must not invent one; the units are going in blind "
                    "and hoping to catch it happening.")
        if text:
            return (f" The caller's words about the person, verbatim: "
                    f"\"{text}\" — that is ALL you have. Do not add to "
                    f"it.")
        return (" The caller gave no description of anyone. Say so if "
                "asked; do not supply one.")

    def _dispatch_board_line(self):
        """What she just did with the call she is about to answer.

        `_work_the_desk` judges and dispatches the moment the traffic
        lands; her reply reaches the model a beat later, so this is
        always the CURRENT call. Narration, never a decision — the units
        are already moving or already declined by the time she reads it
        (the two-brain law)."""
        board = self.ndb.dispatch_verdict
        if not isinstance(board, dict):
            return None
        # NOT cleared on read: the reply comes back after the prompt is
        # built, and `filter_for_duty` needs to know whether the units
        # claim she just wrote was TRUE. Every call overwrites it, so it
        # can never go stale — one call, one verdict.
        units = board.get("units")
        sent = board.get("dispatched") or 0
        verdict = board.get("verdict")
        line = f"Your board shows {units} unit(s) available."
        if not isinstance(verdict, dict) or (
                verdict.get("is_incident_report") is not True
                or verdict.get("incident_type") in (None, "none")):
            return (f"{line} That last transmission was not a report of "
                    f"anything — no units, no promises, nothing granted "
                    f"or fetched. You can still spare a regular one dry "
                    f"sentence before you move them off the channel.")
        where = str(verdict.get("location_text") or "").strip()
        place = f" at {where}" if where else ""
        # `a assault` went out on the air in a game that ships a grammar
        # engine (#2240). Articles are decided, not guessed.
        from world.grammar import with_article
        kind = with_article(str(verdict.get("incident_type") or "incident"))
        # WHAT YOU WERE TOLD ABOUT THE PERSON, said plainly — including
        # when the answer is nothing. A model fills silence, and this
        # silence is what it filled with "white male inside welfare
        # gate. Browsing casual clothing." (#2240). State the gap and
        # there is no gap to fill.
        line += self._suspect_line(board)
        if sent:
            return (f"{line} You logged {kind} report{place} and "
                    f"{sent} unit(s) are already rolling on it — they "
                    f"announce themselves on this band, so acknowledge "
                    f"the caller and do NOT announce them yourself.")
        return (f"{line} You logged {kind} report{place}, but no new "
                f"units went out — the scene is covered or there is "
                f"nobody free. Do not claim anyone is responding.")

    def _look_at(self, arg, patron):
        """The ``look`` context tool (#3370). Resolve ``arg`` the way a real
        `look` would -- a person in the room by PERCEIVED identity, or an
        object in the room, in the patron's hands, or in our own -- and
        return that thing's appearance. The handler used to ignore ``arg``
        and always return the patron, so an NPC could never perceive an
        object (the "show them a photo" scenario, NPC_MEMORY_AND_IDENTITY
        §2b) and every look burned a round to re-read the PERCEPTION line.

        No argument (or the patron themself) still yields the patron;
        nothing matching yields a plain "nothing like that" rather than a
        silent fallback to the interlocutor."""
        query = " ".join(str(arg or "").split())
        # No argument, or the model naming its interlocutor generically
        # ("patron", "them", "you"): that is the person already in the
        # PERCEPTION line -- hand them back rather than hunting the room.
        if not query or query.lower() in _PATRON_WORDS:
            return self._perceive(patron) or "nothing remarkable"
        try:
            from world.search import strip_leading_article
            query = strip_leading_article(query) or query
        except Exception:  # noqa: BLE001 -- article stripping is a nicety
            pass
        room = getattr(self, "location", None)
        room_contents = list(getattr(room, "contents", None) or [])
        # `me` and `here` are this body and this room, as for a player's
        # `look`. Said here: the pools below hold neither, and the matcher
        # resolves the words only where the pool holds them (#3783).
        if query.lower() in ("me", "self"):
            return self._perceive(self) or "nothing remarkable"
        if query.lower() == "here" and room is not None:
            return self._perceive(room) or "nothing remarkable"
        # People first, by how THIS NPC perceives them (masks, sdescs).
        try:
            from commands._identity_targeting import resolve_character_target
            people = [o for o in room_contents
                      if o is not self and hasattr(o, "medical_state")]
            person = resolve_character_target(self, query, candidates=people)
        except Exception:  # noqa: BLE001 -- fall through to objects
            person = None
        if person is not None:
            return self._perceive(person) or "nothing remarkable"
        # Then things: in the room, in the patron's hands, in our own.
        candidates = [o for o in room_contents if o is not self and not hasattr(o, "medical_state")]
        for holder in (patron, self):
            candidates.extend(o for o in (getattr(holder, "contents", None) or []) if o not in candidates)
        try:
            found = self.search(query, candidates=candidates, quiet=True)
        except Exception:  # noqa: BLE001
            found = None
        if isinstance(found, (list, tuple)):
            found = found[0] if found else None
        if found is None:
            return f"You see nothing like '{query}' here."
        return self._perceive(found) or "nothing remarkable"

    def _perceive(self, patron):
        """What this NPC sees when it looks at the patron — grounds the model's
        description so it can't invent the speaker's appearance. ANSI-stripped,
        identity-gated, trimmed to a sentence-bounded summary (the full
        return_appearance bloats context and truncates mid-word)."""
        try:
            from evennia.utils.ansi import strip_ansi
            raw = patron.return_appearance(self)
            if not raw:
                return None
            text = " ".join(strip_ansi(raw).split())
            if len(text) > 300:
                cut = text[:300]
                for end in (". ", "! ", "? "):
                    i = cut.rfind(end)
                    if i > 120:
                        cut = cut[: i + 1]
                        break
                text = cut.rstrip()
            return text
        except Exception:
            return None

    # --- short-term conversation memory (per interlocutor, ndb/ephemeral) ----

    @staticmethod
    def _hist_key(patron):
        # patron is None on ambient/cue turns (the Rook's station-clock
        # lines have no interlocutor) — those turns key to a shared
        # "ambient" history rather than crashing memory storage, which
        # was the mystery NoneType that ticked in the log for weeks
        return f"#{patron.id}" if patron is not None else "#ambient"

    def _thread_keys(self, subject):
        """Where a short-term thread may be filed: under *subject*, then
        under any other look this NPC has CONNECTED to it.

        The thread used to be filed under the object (`_hist_key`), while
        long-term memory is filed under the look (`_memory_subject`), "so a
        disguise reads as a stranger". The two disagreed exactly when a
        disguise went on out of sight (#3820): somebody talked bare-faced,
        masked up in another room and came back, and the prompt held the
        earlier turns under the old name beside the new ones under the
        masked description, with the masked speaker's lines still treated
        as addressed to the NPC. The object knew who it was; the NPC did
        not.

        A change the NPC WATCHED, or a disguise it saw through, is in its
        recognition memory as a link, and `_memory_scope` follows that:
        the conversation carries on across it, as it should.
        """
        scope = self._memory_scope(subject)
        if isinstance(scope, (list, tuple)):
            return [subject] + [key for key in scope if key != subject]
        return [subject]

    def _recent_history(self, patron, subject=None):
        """The recent turns with this interlocutor — fed back into the prompt so
        the model sees what it just said and stops repeating itself.

        Filed by *subject* (the look, or the voice on the air), not by the
        object: see `_thread_keys`."""
        if subject is None:
            subject = (self._hist_key(None) if patron is None
                       else self._memory_subject(patron))
        history = self.ndb.llm_history or {}
        threads = [history[key] for key in self._thread_keys(subject)
                   if history.get(key)]
        if len(threads) < 2:
            return threads[0] if threads else []
        # Two looks that each had a thread, and the NPC has since
        # connected them (talked to the face, talked to the mask as a
        # stranger, then watched the mask come off). One conversation
        # now, in the order it was said: every turn carries the number
        # `_remember_turn` gave it. Taking the thread of whichever look
        # is speaking kept the OLDER half and dropped the one that had
        # just ended.
        merged = sorted((turn for thread in threads for turn in thread),
                        key=lambda turn: turn.get("n", 0))
        return merged[-LLM_HISTORY_TURNS:]

    # --- the agentic tool loop (constrained turn → context tools → reply) ----

    def _agentic_round(self, messages, persona, patron, line, speaker_name,
                       on_fail, rounds, subject=None, mode="directed",
                       named_by=None, forgets_before=None):
        """One constrained generation; the reactor-side callback either runs a
        context tool and loops, or renders the final reply + any action tool.
        ``subject`` is the memory-scoping identity for this turn (voice-scoped
        on radio turns) — threaded through so storage matches retrieval.
        ``named_by`` is whose name ``speaker_name`` is (`_name_source`),
        threaded through the same way to what the turn files, and so is
        ``forgets_before`` (`_forgotten_since`)."""
        request_turn(
            messages,
            on_turn=partial(self._on_turn, messages, persona, patron, line,
                            speaker_name, on_fail, rounds, subject, mode,
                            named_by=named_by,
                            forgets_before=forgets_before),
            on_fail=on_fail,
            schema=schema_for(persona),  # tool enum scoped to the archetype
        )

    def _on_turn(self, messages, persona, patron, line, speaker_name, on_fail,
                 rounds, subject, mode, raw, named_by=None,
                 forgets_before=None):
        turn = parse_turn(raw, persona, tool_names(persona))
        # Echo guard: a pose aimed at the NPC sometimes comes straight back
        # as its "own" action (or speech). Parroting reads broken — drop it.
        for field in ("action", "speech"):
            if turn[field] and is_echo(turn[field], line):
                turn[field] = None
        # Anti-photocopy: a reply that near-copies one of our OWN recent
        # remembered answers is dropped — retrieval hands small models
        # their old quotes and they replay them verbatim (Ezra's 'six
        # blocks that way' era). Silence beats a rerun.
        if turn["speech"] and self._repeats_self(turn["speech"]):
            turn["speech"] = None
        tool, arg = turn["tool"], turn["tool_argument"]
        # Context tool: run the real read, feed the result back, loop.
        if tool in CONTEXT_TOOLS and rounds < LLM_MAX_TOOL_ROUNDS:
            result = self._run_context_tool(tool, arg, patron)
            extended = messages + [
                {"role": "assistant",
                 "content": raw if isinstance(raw, str) else json.dumps(raw)},
                {"role": "user", "content": f"TOOL RESULT ({tool}) — {result}"},
            ]
            self._agentic_round(extended, persona, patron, line, speaker_name,
                                on_fail, rounds + 1, subject=subject,
                                mode=mode, named_by=named_by,
                                forgets_before=forgets_before)
            return
        # Terminal: render speech/action/thought, route any action tool, remember.
        # A radio turn answers ON THE AIR (§7.3): the reply speech goes to
        # the NPC's real transmit command, `xmit`, which mutters or says it
        # in the room when it transmits and REFUSES when it cannot — no
        # device, switched off, sweeping, untuned — exactly as it refuses a
        # player. Words composed for the air never reach the room from
        # here (#2585; the Rook's sealed studio taught us the first half,
        # #1314 said "mute, player-equal" and then rendered the refusal as
        # a say). When the model ALSO called the radio tool, that call
        # carries the transmission and speech stays room-side flavour.
        radio_turn = bool(mode in ("radio", "radio_ambient", "broadcast")
                          and turn["speech"] and tool != "radio")
        aired = self._transmit_words(turn["speech"]) if radio_turn else False
        rendered = self._render_llm_reply(
            None if radio_turn else turn["speech"], turn["action"],
            turn["thought"], patron)
        # What was actually said: room speech, or air speech that went out.
        # A refused transmit was never said, and is not remembered as said.
        said = turn["speech"] if (aired or not radio_turn) else None
        # Opt-in tuning log: raw model decision beside the final rendered text,
        # so the game-side transform (conjugation/selfify/second-person) is
        # auditable — the sidecar log sees the prompt but not this step.
        from world.llm.decision_log import decision_log_enabled, log_decision
        if decision_log_enabled():
            log_decision(self, speaker_name, line, turn, rendered,
                         messages=messages)
        self._handle_action_tool(tool, arg, patron)
        if patron is not None:            # broadcasts have no caller
            self._remember_turn(patron, line, speaker_name, said,
                                turn["action"], turn["thought"],
                                subject=subject, named_by=named_by,
                                forgets_before=forgets_before)
        # Long-term memory: persist what was learned (async, post-render).
        self._store_memory(patron, speaker_name, line, said,
                           subject=subject, named_by=named_by,
                           forgets_before=forgets_before)

    def _run_context_tool(self, tool, arg, patron):
        """Run a read-only context tool and return its result for the model.

        ``look`` is built in; the JOB being stood supplies the rest. The
        archetype GRANTS a tool and the job RUNS it, and both now come
        off the post — grant it from one place and run it from another
        and a successor gets handed `check_stock` only to receive an
        empty string, which the model then improvises around (#2352).
        Subclasses may still extend, then call super."""
        if tool == "look":
            return LLMNpcMixin._look_at(self, arg, patron)  # explicit: a mocked subclass still routes here
        from world import service
        handled, result = service.run_tool(self, tool, arg, patron)
        if handled:
            return result if result is not None else ""
        return ""

    def _handle_action_tool(self, tool, arg, patron):
        """Route an action tool to a real command. ``remember`` and
        ``release`` are universal; subclasses extend then call super.

        An unknown tool falls through silently, which is deliberate: a model
        trained on an older schema can still emit a retired tool (``feel``,
        #2388) and the router must shrug rather than act on it."""
        from world import service
        handled, _result = service.run_tool(self, tool, arg, patron)
        if handled:
            return
        if tool == "remember" and arg and patron and self.location:
            self._remember_person(patron, arg)
        elif tool == "style" and arg:
            # Adjust own clothing through the REAL zip/rollup/remove/wear
            # commands — the fiction and the worn state stay in agreement.
            # The model writes the argument in natural register ("take off
            # her mesh top (unzipped)"), so normalise onto the command
            # grammar rather than silently dropping the call.
            arg = " ".join(str(arg).split())
            low = arg.lower()
            if low.startswith("take off "):
                arg = "remove " + arg[9:]
            elif low.startswith("put on "):
                arg = "wear " + arg[7:]
            parts = arg.split(None, 1)
            verb = parts[0].lower() if parts else ""
            verb = {"strip": "remove", "doff": "remove",
                    "shed": "remove", "don": "wear"}.get(verb, verb)
            garment = parts[1] if len(parts) > 1 else ""
            # bare item key only: no possessive/article lead, no copied
            # style-state parenthetical from the wardrobe card
            garment = re.sub(r"^(?:her|his|their|its|my|the|a|an)\s+",
                             "", garment, flags=re.I)
            garment = re.sub(r"\s*\([^)]*\)\s*$", "", garment).strip()
            if verb in ("zip", "unzip", "button", "unbutton",
                        "rollup", "unroll", "remove", "wear") and garment:
                # Resolve the model's phrasing against the REAL wardrobe
                # (worn + carried) — fuzzy facade (world.fuzzy), so "mesh
                # top" finds "a mesh top" and a typo still lands. No match
                # above the floor = fall through with the cleaned phrase
                # (the command's own search gets its chance).
                try:
                    from world.fuzzy import best_match
                    candidates = list(self.get_worn_items() or [])
                    candidates += [o for o in (self.contents or [])
                                   if o not in candidates]
                    hit = best_match(garment, candidates,
                                     key=lambda o: getattr(o, "key", ""))
                    if hit:
                        garment = hit[0].key
                except Exception:  # noqa: BLE001 — resolution is best-effort
                    pass
                self.execute_cmd(f"{verb} {garment}")
        elif tool == "wield" and arg:
            # Draw/holster/swap through the REAL Mr. Hands commands (wield /
            # unwield), so the hand state and the fiction stay in agreement.
            # The model writes natural register ("draw the shotgun", "put the
            # pistol away"); normalise onto the two commands. wield searches
            # the stash, unwield searches what's in hand — each does its own
            # search, so a refusal (no free hand, not carried) reads exactly
            # as it would for a player.
            phrase = " ".join(str(arg).split())
            low = phrase.lower()
            cmd, item = "wield", phrase
            # holster/stow family -> unwield; draw/ready family -> wield
            unwield_leads = ("unwield ", "holster ", "stow ", "sheathe ",
                             "sheath ", "put away ", "put down ", "lower ",
                             "rack ", "set down ", "set aside ")
            wield_leads = ("wield ", "draw ", "hold ", "raise ", "ready ",
                           "pull ", "level ", "produce ", "grab ", "take up ",
                           "bring up ", "bring out ", "pull out ")
            for lead in unwield_leads:
                if low.startswith(lead):
                    cmd, item = "unwield", phrase[len(lead):]
                    break
            else:
                for lead in wield_leads:
                    if low.startswith(lead):
                        cmd, item = "wield", phrase[len(lead):]
                        break
                else:
                    # trailing "... away/down" (e.g. "put the shotgun away",
                    # "set the knife down") = stow. Strip the trailing particle
                    # AND the leading stow-verb the lead-list didn't catch, so
                    # the middle (the item) is what reaches unwield.
                    if re.search(r"\s(away|down)$", low):
                        cmd = "unwield"
                        item = re.sub(r"\s+(away|down)$", "", phrase, flags=re.I)
                        item = re.sub(
                            r"^(?:put|set|lay|tuck|stash|stick|slip|slide)\s+",
                            "", item.strip(), flags=re.I)
            # bare item: strip article/possessive lead + any style parenthetical
            item = re.sub(r"^(?:my|his|her|their|its|the|a|an)\s+", "",
                          item.strip(), flags=re.I)
            item = re.sub(r"\s*\([^)]*\)\s*$", "", item).strip()
            if item:
                self.execute_cmd(f"{cmd} {item}")
        elif tool == "radio" and arg:
            # Key up for REAL through the transmit command (§7.3) — worn/held
            # walkie first; the command's own fallback covers a built-in comms
            # organ. No device = the command refuses = the NPC stays mute and
            # hears the refusal, exactly as a player would (§7.5, #2585).
            self._transmit_words(arg)
        elif tool == "release":
            # The character has decided the exchange is over: drop the
            # conversation hold so the routine (patrol/drift) resumes on
            # the next heartbeat. The goodbye itself rides the normal
            # speech/action channels of this same turn.
            self.ndb.llm_engaged_until = None
            self.ndb.llm_engaged_with = None

    def llm_broadcast(self, cue):
        """An unprompted on-air segment (ambient broadcaster, DJ P2): the
        director heartbeat hands us a station-clock *cue*; the reply airs
        through the real transmit device like any radio turn. No caller —
        no history, no dossier, no memory writes."""
        if not self.db.llm_driven or not llm_enabled():
            return False
        from world.radio import active_transmit_radio
        if active_transmit_radio(self) is None:
            return False              # off the air is off the air
        persona = build_persona(self)
        events = self._drain_actions()     # whatever the band gave us
        messages = build_messages(persona, "the station clock", cue,
                                  "broadcast", None, None, memories=None,
                                  relationship=None, events=events,
                                  present=None)
        self._agentic_round(messages, persona, None, cue,
                            "the station clock", self._llm_silent,
                            rounds=0, subject=None, mode="broadcast")
        return True

    def _repeats_self(self, speech):
        """True when *speech* near-copies one of this NPC's own recent
        remembered answers. Short lines are exempt — re-quoting a price
        isn't a loop; re-running the whole sales pitch is."""
        if not speech or len(str(speech)) < 40:
            return False
        try:
            marker = ' — I answered: "'
            for m in list(self.db.llm_memories or [])[-12:]:
                text = str((m or {}).get("text", ""))
                i = text.find(marker)
                if i < 0:
                    continue
                own = text[i + len(marker):].strip().strip('"')
                if own and is_echo(speech, own):
                    return True
        except Exception:  # noqa: BLE001 — the guard never blocks a reply
            return False
        return False

    def _transmit_words(self, words):
        """Key the NPC's real transmit device with *words* through the
        `xmit` command, exactly as a player would. Returns True when the
        words went out, False when the command refused (no radio worn or
        in hand and no working comms organ, a set switched off, sweeping
        or untuned) or there was nothing left to say. The refusal reaches
        this body as the tagged line a player reads (#2585,
        `_hear_refusal`); there is no second copy of the command's device
        ladder here to drift from it."""
        words = " ".join(str(words).split()).strip().strip('"').strip()
        if not words:
            return False
        # Whatever this NPC's post forbids saying — a dispatcher can't
        # announce units that aren't rolling, however the words arrived.
        # A module call, not a method: the job's discipline belongs to
        # the souls layer, and the brain shouldn't grow a branch per job.
        from world.souls.salience import filter_for_duty
        words = filter_for_duty(self, words)
        if not words:
            return False
        self.ndb.llm_refused = None
        self.execute_cmd(f"xmit {words}")
        refused = self.ndb.llm_refused
        self.ndb.llm_refused = None
        return refused is None

    def _remember_person(self, patron, name):
        """Privately name/nickname the interlocutor via the REAL ``remember``
        command (NPC_MEMORY_AND_IDENTITY_SPEC §4) — keyed on their apparent_uid
        in this NPC's recognition memory. Skips a no-op re-name so the LLM can't
        churn the same nickname every turn."""
        if patron is None:
            return
        name = " ".join(str(name).split())[:40].strip(" .,!?;:'\"")
        if not name or " as " in name.lower():
            return
        # A name needs at least one CONTENT word. Pronouns, demonstratives,
        # and generic person-words aren't names — "you", "that guy", "the
        # one" would become the address handle and poison every subsequent
        # pose reference (and their common tokens would spuriously match
        # ordinary prose in the emote matcher).
        from world.emote import _ASSIGNED_NAME_STOPWORDS
        junk = _ASSIGNED_NAME_STOPWORDS | {
            "me", "my", "mine", "us", "we", "who", "someone", "anybody",
        }
        if all(w.lower() in junk for w in name.split()):
            return
        try:
            from world.identity import get_assigned_name
            if get_assigned_name(self, patron) == name:
                return  # already known by this name
            target = patron.get_display_name(self)
            self.execute_cmd(f"remember {target} as {name}")
            self._note_alias(self._memory_subject(patron), name)
        except Exception:  # noqa: BLE001 — naming is best-effort
            pass

    def _remember_turn(self, patron, line, speaker_name, speech, action,
                       thought=None, subject=None, named_by=None,
                       forgets_before=None):
        """Append the rendered turn to short-term memory (anti-repetition).

        Filed under *subject*, as `_recent_history` reads it. A thread
        that began under a look this NPC has since connected to this one
        is MOVED here, not copied: one thread for the looks the NPC holds
        to be one person, under whichever of them spoke last. A copy left
        behind was read first the moment they went back to that look, and
        the NPC lost its latest turns each time a mask came off in front
        of it.

        Each turn keeps the subject it was said under, and whose name
        the speaker was called by when that was a name (*named_by*,
        see `_name_source`), so that the turns of a look this NPC later
        forgets can be taken out of a thread that has moved on to
        another look (`_drop_turns_said_under`). *forgets_before* is
        the count of forgettings the turn began at (`_forgotten_since`);
        it is asked about here and is not kept on the turn."""
        reply = self._reconstruct_reply(speech, action, thought)
        if not reply:
            return
        if _name_gone(self, named_by):
            return          # forgotten while the reply was being made (#3841)
        if subject is None:
            subject = (self._hist_key(None) if patron is None
                       else self._memory_subject(patron))
        if _forgotten_since(self, subject, forgets_before):
            return          # its look was forgotten meanwhile (#3859)
        hist = self.ndb.llm_history or {}
        key = subject
        turns = list(self._recent_history(patron, subject=subject))
        # Numbered, so threads that are joined later can be put in the
        # order they were said (see `_recent_history`).
        said = (self.ndb.llm_turn_count or 0) + 1
        self.ndb.llm_turn_count = said
        turn = {
            "user": f'{speaker_name} says to you: "{line}"',
            "assistant": reply,
            "n": said,
            "subject": subject,
        }
        if named_by:
            turn["named_by"] = named_by
        turns.append(turn)
        for other in self._thread_keys(subject):
            hist.pop(other, None)
        hist[key] = turns[-LLM_HISTORY_TURNS:]
        self.ndb.llm_history = hist

    @staticmethod
    def _reconstruct_reply(speech, action, thought=None):
        """Re-form the model's own reply for the history (so it sees its prior
        gestures, phrasing, AND interiority, in the format it produces)."""
        parts = []
        if action:
            parts.append(f"*{action}*")
        if speech:
            parts.append(f'"{speech}"')
        if thought:
            parts.append(f"( {thought} )")
        return " ".join(parts)

    def _render_llm_reply(self, speech, action, thought=None, patron=None):
        """Render the sidecar reply through the REAL roleplay commands players
        use — one channel per field, no bespoke rendering.

        The model writes ``action`` as a third-person predicate ("wipes down the
        bar, eyeing the lean man") — exactly the register an RP model is fluent
        in. We hand it to ``execute_cmd('emote <action>')``: ``CmdEmote`` prepends
        the NPC's per-observer name, resolves each referenced character as the
        watcher knows them, and rides the hearing-gated speech rails — and does NO
        verb conjugation, so the model's natural prose renders as-is. The spoken
        line rides along as an embedded quote (one beat); speech with no action
        falls back to a bare ``say``. ``thought`` (private interiority) goes to
        ``execute_cmd('think <thought>')`` — perceived only by the actor and a
        mind-reader, so it never leaks onto the visible stage."""
        if not self.location:
            return {}
        speech = speech.strip().strip('"').strip() if speech else None
        action = action.strip() if action else None
        thought = thought.strip() if thought else None
        if action:
            # Deterministic pose backstops: the ACTION renders as "<name>
            # <action>" with NO conjugation, so the model must write a
            # third-person predicate. Code — not the model — GUARANTEES two
            # things the charter can only ask for: (1) verb agreement — a
            # base-form verb ("fill an empty pint") renders "Sable fill an
            # empty pint"; conjugate the leading verb of each clause →
            # "fills"; (2) first-person self-refs ("lowering my voice") →
            # the NPC's pronoun. Small RP models (Rocinante) slip on both.
            action = self._conjugate_action(action)
            action = self._selfify_action(action)
            action = self._selfify_reflexive_gesture(action)
        if action and patron:
            action = self._resolve_second_person(action, patron)
        rendered = {"action": None, "speech": None, "thought": thought}
        if action:
            body = action
            if speech and '"' not in body:
                # Weave the line in as a quote so it reads as one beat and still
                # rides the say/hearing rails (render_emote extracts it). If the
                # action already carries a quote, that one rides — don't double.
                sep = "" if body[-1] in ",.!?…" else ","
                body = f'{body}{sep} "{speech}"'
            rendered["action"] = body
            self.execute_cmd(f"emote {body}")
        elif speech:
            rendered["speech"] = speech
            self.execute_cmd(f"say {speech}")
        if thought:
            self.execute_cmd(f"think {thought}")
        return rendered

    #: Words that never START a pose clause as a verb (determiners,
    #: pronouns, prepositions, conjunctions, common adverbs) — skip them
    #: so "the glass", "her eyes", "slowly turns" aren't mis-conjugated.
    #: Words that are never the verb at the head of a pose.
    #:
    #: Built with `" ".join(...)`, not `tuple.__str__()` (#2583). The
    #: comma-separated literal is a TUPLE, and `__str__()` renders its
    #: REPR — quotes, commas and parentheses included — so splitting
    #: that produced tokens like `('the`, `our',`, `'one` and
    #: `barely')`. Ten real stopwords fell out and ten pieces of junk
    #: took their place.
    #:
    #: The set still had 57 entries either way, which is exactly why it
    #: looked right. What it cost was every NPC pose beginning with one
    #: of the ten — "thes rag", "stills watching him", "ands turns" —
    #: because the conjugator saw an unrecognised leading word and
    #: welded an -s onto it.
    _NOT_A_LEADING_VERB = frozenset(" ".join((
        "the a an this that these those her his their its my your our",
        "one both all some no every each either neither",
        "and then but so or nor as like with without into onto over under",
        "at on in to for from before after through across around",
        "still slowly slow quietly quiet just already almost barely",
    )).split())

    def _conjugate_action(self, action):
        """Guarantee verb agreement in a pose. The action renders as
        "<name> <action>" with no conjugation, so a base-form verb
        ("fill an empty pint") renders wrong ("Sable fill ..."). Conjugate
        the FIRST word of each clause (split on and/then/comma) to third-
        person singular when it looks like a base verb — skipping words
        already conjugated (-s), participles (-ing), past tense (-ed), and
        non-verb clause-openers. Quoted speech is left alone. Small RP
        models (Rocinante) write base-form pose verbs where a 24B wrote
        '-s' forms; code fixes it either way."""
        from world.grammar import conjugate_third_person

        def _fix_clause(clause):
            m = re.match(r"(\s*)([A-Za-z]+)(.*)$", clause, re.S)
            if not m:
                return clause
            lead, word, rest = m.group(1), m.group(2), m.group(3)
            lw = word.lower()
            if (lw in self._NOT_A_LEADING_VERB
                    or lw.endswith(("s", "ing", "ed"))):
                return clause
            return lead + conjugate_third_person(word) + rest

        def _fix(seg):
            # split on clause boundaries, KEEPING the delimiters
            parts = re.split(r"(\s+and\s+|\s+then\s+|,\s+)", seg)
            parts[0::2] = [_fix_clause(c) for c in parts[0::2]]
            return "".join(parts)

        chunks = action.split('"')
        chunks[0::2] = [_fix(c) for c in chunks[0::2]]
        return '"'.join(chunks)

    def _selfify_action(self, action):
        """Convert first-person SELF references in an action to the NPC's
        third-person pronoun so the pose renders under the name-prepend
        ("lowering my voice" -> "lowering her voice"). Only the possessive/
        object/reflexive forms (my/mine/me/myself) are rewritten — always
        unambiguously the NPC in its own action; a subject 'I' is left alone
        (a well-formed predicate omits it, and 'I'->'she' risks a double
        subject). Quoted speech woven in is skipped."""
        from world.grammar import GENDER_MAP, transform_pronoun
        gender = GENDER_MAP.get(getattr(self, "gender", "neutral"), "neutral")

        def _rewrite(seg):
            return re.sub(
                r"\b(my|mine|me|myself)\b",
                lambda m: transform_pronoun(m.group(0), "third", gender),
                seg, flags=re.I)

        chunks = action.split('"')
        chunks[0::2] = [_rewrite(c) for c in chunks[0::2]]
        return '"'.join(chunks)

    #: Self-gesture verbs + body parts where "<verb> your <part>" is the NPC
    #: moving its OWN body, never handling the patron's. The model reaches for
    #: "your" here because the prompt addresses IT as "you" (observed live:
    #: "cock your head" → the second-person resolver mis-mapped it onto the
    #: patron, so a bystander would read "cocks the patron's head"). DELIBERATELY
    #: CONSERVATIVE: only verbs with no plausible directed reading. Ambiguous
    #: ones (tilt/lower/raise/lift/cup/stroke/take/press) have real patron-
    #: directed uses — a bartender tilting a patron's chin up — and are LEFT to
    #: fall through to _resolve_second_person on purpose.
    _REFLEXIVE_GESTURE_VERBS = ("cock", "crane", "crack", "cant", "bob", "nod",
        "shake", "roll", "scratch", "jerk", "wag", "duck", "incline", "arch")
    _REFLEXIVE_GESTURE_PARTS = ("head", "neck", "chin", "jaw", "brow", "brows",
        "eyebrow", "eyebrows", "shoulder", "shoulders", "temple", "temples",
        "eye", "eyes", "knuckle", "knuckles")

    def _selfify_reflexive_gesture(self, action):
        """Rewrite a reflexive self-gesture the model wrote in the second person
        ("cock your head") to the NPC's own possessive ("cocks his head"), BEFORE
        _resolve_second_person claims that "your" for the patron. Gated on a tight
        verb+part matrix so genuinely patron-directed possessives (which the
        resolver SHOULD map) are untouched. Quoted speech is skipped."""
        from world.grammar import GENDER_MAP
        gender = GENDER_MAP.get(getattr(self, "gender", "neutral"), "neutral")
        poss = {"male": "his", "female": "her"}.get(gender, "their")
        verbs = "|".join(self._REFLEXIVE_GESTURE_VERBS)
        parts = "|".join(self._REFLEXIVE_GESTURE_PARTS)
        # <verb>(s) [one optional adjective] your [one optional adjective] <part>
        pat = re.compile(
            rf"\b((?:{verbs})(?:es|s)?\s+(?:\w+\s+)?)your(\s+(?:\w+\s+)?(?:{parts})\b)",
            re.I)

        def _rewrite(seg):
            return pat.sub(lambda m: m.group(1) + poss + m.group(2), seg)

        chunks = action.split('"')
        chunks[0::2] = [_rewrite(c) for c in chunks[0::2]]
        return '"'.join(chunks)

    def _resolve_second_person(self, action, patron):
        """Resolve the model's second-person slips onto the patron's handle.

        Everything the model reads renders "you" as the NPC itself, so it
        drifts into calling its interlocutor "you"/"your" in its own ACTION.
        A literal "you" in a broadcast pose is wrong for every observer but
        the target (a bystander reads it as themselves). Rewriting it to the
        patron's handle (the PERCEPTION wording) lets the emote engine's
        char-ref matcher resolve it per-observer — the target still reads
        "you"/"your", a bystander reads the name THEY know. Quoted speech is
        dialogue and stays verbatim; contractions (you've) are left alone."""
        try:
            handle = self._address_handle(patron)
        except Exception:  # noqa: BLE001
            return action
        if not handle:
            return action

        def _rewrite(seg):
            seg = re.sub(r"\byours?\b", f"{handle}'s", seg, flags=re.I)
            return re.sub(r"\byou(?:rself)?\b(?!['’])", handle, seg,
                          flags=re.I)

        chunks = action.split('"')
        chunks[0::2] = [_rewrite(c) for c in chunks[0::2]]
        return '"'.join(chunks)

    def _llm_silent(self):
        """Sidecar failed or declined on conversation: stay quiet."""
        return None


class LLMNpc(LLMNpcMixin, Character):
    """THE NPC. The only one (#2378).

    A body with a voice. What it can DO comes from the post it stands
    (`world/service.py`) and the soul it carries (`world/souls`) — never
    from its class, which says what it IS and nothing more
    (NPC_PLATFORM_SPEC §3, law 5). `Bartender`, `Shopkeeper`, `Doctor`
    and `Butcher` were folded into this one.

    The voice is opt-in per NPC (`db.llm_driven`) and deployment-wide
    (`LLM_GM_ENABLED`); with both off this is a mute body that still
    serves, sells, treats and walks its beat.
    """

    def at_object_creation(self):
        super().at_object_creation()
        # The canonical NPC marker — its ABSENCE means PC, so everything
        # that distinguishes a person from a player reads this.
        self.db.is_npc = True
        # Identity safety-net: a Character with no height/build composes no sdesc
        # and falls back to its *key* — leaking the NPC's real name. Seed a
        # baseline so it always renders through the identity system.
        if not self.height:
            self.height = "average"
        if not self.build:
            self.build = "average"
        self.db.llm_driven = False
