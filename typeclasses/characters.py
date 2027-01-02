"""
Characters

Characters are (by default) Objects setup to be puppeted by Accounts.
They are what you "see" in game. The Character class in this module
is setup to be the "default" character type created by the default
creation commands.

"""

from contextlib import nullcontext

from evennia.objects.objects import DefaultCharacter
from evennia.typeclasses.attributes import AttributeProperty
from world.combat.debug import get_splattercast

from world.combat.constants import NDB_AIMED_AT_BY, NDB_AIMING_AT, NDB_AIMING_DIRECTION, NDB_COMBAT_HANDLER
from world.identity_utils import msg_room_identity

from .accounts import decanting
from .objects import ObjectParent
from .armor_mixin import ArmorMixin
from .clothing_mixin import ClothingMixin
from .appearance_mixin import AppearanceMixin


# ---------------------------------------------------------------------
# Mr. Hands name aliases (#307, PR-H2)
# ---------------------------------------------------------------------
#: User-facing shorthand → canonical anatomical container name.
#: Lets ``wield baton in left`` continue to work while the underlying
#: storage uses the anatomical key (``left_hand``).  Aliases that
#: don't resolve fall through unchanged, so callers can pass a
#: canonical key directly without a round-trip.
HAND_NAME_ALIASES = {
    "left": "left_hand",
    "right": "right_hand",
    "l": "left_hand",
    "r": "right_hand",
}


def _canonical_hand(hand):
    """Resolve user-facing ``hand`` shorthand to canonical
    anatomical container name.

    Lower-cases the input, then maps via :data:`HAND_NAME_ALIASES`.
    Unmapped values pass through unchanged (so canonical inputs
    like ``"left_hand"`` are no-ops).
    """
    if not isinstance(hand, str):
        return hand
    lowered = hand.strip().lower()
    return HAND_NAME_ALIASES.get(lowered, lowered)


def _humanize_hand(canonical):
    """Render a canonical container name for player-facing prose.

    ``left_hand`` → ``"left hand"``.  Generic fallback: underscores
    to spaces.  Future species-aware rendering can consult
    ``get_species_location_display`` if needed.
    """
    if not isinstance(canonical, str):
        return str(canonical)
    return canonical.replace("_", " ")


def _is_staff(obj) -> bool:
    """Is ``obj`` a staff-permissioned character?

    GUARDED, and that matters (#2591). `check_permstring` also exists on
    Scripts (both inherit `TypedObject`), but its implementation reaches
    for `is_superuser`, which a Script does not have — and death
    progression passes its own Script as `from_obj` when it messages the
    dying. An unguarded call raises `AttributeError` out of
    `Character.msg`, which broke all 16 death-progression lifecycle
    tests the first time I made this change.

    The old `locks.check(obj, "perm(Builder)")` hid that: it was always
    False, so a Script sender fell through harmlessly. Turning a dead
    guard into a live one exposes every caller that was only ever safe
    because the guard did nothing.
    """
    try:
        return bool(obj.check_permstring("Builder"))
    except Exception:  # noqa: BLE001 — a sender that cannot answer is not staff
        return False


#: How the killing blow reads inside a death cause (#2778).  The words are
#: chosen so the death-prose matcher's keywords -- "stab", "slash", "burn",
#: and the location words "head" / "brain" -- appear in the composed
#: string, which is what makes the authored per-injury prose reachable.
#: `cut` and `laceration` are the edged wounds this game actually deals
#: (44 call sites), so they read as a slash.  Types that are not a blow
#: (`harvested`, `generic`) add nothing.
_DEATH_BLOW_PHRASES = {
    "stab": "a stab wound", "cut": "a slash", "laceration": "a slash",
    "slash": "a slash", "bullet": "a gunshot", "blunt": "blunt trauma",
    "blast": "a blast", "burn": "burns", "acid": "acid burns",
    "severed": "a severing blow",
}


def _with_death_blow(cause, blow):
    """``"blood loss"`` -> ``"blood loss from a stab wound to the chest"``.

    The capacity cause says WHY the body stopped; the blow says WHAT did
    it.  Both are true, and the curtain reads the whole phrase aloud
    ("Your body succumbs to ...").  The blow is appended, not prepended,
    so the physiology keywords keep their precedence in the prose
    matcher: a stab that bleeds out still gets the blood-loss line, which
    is specific prose, not the generic one.
    """
    try:
        blow = dict(blow or {})
    except (TypeError, ValueError):
        return cause
    phrase = _DEATH_BLOW_PHRASES.get(str(blow.get("injury_type") or "").lower())
    if not phrase:
        return cause
    location = str(blow.get("location") or "").replace("_", " ").strip()
    return f"{cause} from {phrase} to the {location}" if location else f"{cause} from {phrase}"


class Character(
    ArmorMixin, ClothingMixin, AppearanceMixin, ObjectParent, DefaultCharacter
):
    """
    The Character just re-implements some of the Object's methods and hooks
    to represent a Character entity in-game.

    See mygame/typeclasses/objects.py for a list of
    properties and methods available on all Object child classes like this.

    In this instance, we are also adding the G.R.I.M. attributes using AttributeProperty.

    Mixins (Phase 4 decomposition):
        ArmorMixin: Damage reduction, plate carrier expansion, armor degradation.
        ClothingMixin: Clothing wearing/removal, layer conflicts, coverage queries.
        AppearanceMixin: Longdesc system, appearance rendering, pronoun resolution.
    """
    
    @classmethod
    def create(cls, key, account=None, caller=None, method="create",
               **kwargs):
        """
        Make a character: for an account, one at a time (#4002).

        Evennia's `create` asks the account whether it has a slot free,
        builds the body, and only then puts it on the account's list.
        Under the account's decant lock a second call for that account
        does not ask until the first has put its body there. Every door
        that makes a sleeve ends here; see `decanting` in
        typeclasses/accounts.py.

        A character made for no account (an NPC) takes no lock.
        """
        lock = decanting(account) if account is not None else nullcontext()
        with lock:
            return super().create(key, account=account, caller=caller,
                                  method=method, **kwargs)

    # G.R.I.M. Attributes
    # Grit, Resonance, Intellect, Motorics
    grit = AttributeProperty(1, category='stat', autocreate=True)
    resonance = AttributeProperty(1, category='stat', autocreate=True)
    intellect = AttributeProperty(1, category='stat', autocreate=True)
    motorics = AttributeProperty(1, category='stat', autocreate=True)
    sex = AttributeProperty("ambiguous", category="biology", autocreate=True)

    # Identity & Recognition System (Phase 1b)
    # sleeve_uid is the physical body identity — flash clones inherit it.
    # Set in at_object_creation() via uuid.uuid4(); chargen may override.
    sleeve_uid = AttributeProperty(None, category="identity")
    height = AttributeProperty(None, category="identity")
    build = AttributeProperty(None, category="identity")
    hair_color = AttributeProperty(None, category="identity")
    hair_style = AttributeProperty(None, category="identity")
    sdesc_keyword = AttributeProperty(None, category="identity")
    recognition_memory = AttributeProperty({}, category="identity", autocreate=True)
    # Voice recognition — the auditory parallel to recognition_memory, keyed by
    # voice UID (CAPACITY_CONSUMERS_AND_PERCEPTION_SPEC §4.2). Populated when you
    # remember an audible speaker; read by the resolution chain to attribute a
    # known voice you can't see.
    voice_memory = AttributeProperty({}, category="identity", autocreate=True)

    # Shop System Attributes
    is_merchant = AttributeProperty(False, category="shop", autocreate=True)
    is_holographic = AttributeProperty(False, category="shop", autocreate=True)
    tokens = AttributeProperty(0, category="shop", autocreate=True)
    
    # Sleeve iteration counter (cosmetic; drives Roman-numeral suffix in
    # display name). Starts at 1 so first sleeve renders as "<name> I";
    # incremented in at_death so each subsequent clone advances the numeral.
    # Player-facing only — not consumed by any combat/identity mechanic.
    death_count = AttributeProperty(1, category='mortality', autocreate=True)
    
    # Appearance attributes - stored in db but no auto-creation for optional features
    # skintone is set via @skintone command and stored as db.skintone

    @property
    def species(self):
        """The body's species, backed by ``db.species``.

        This was an ``AttributeProperty`` under ``category="identity"``
        that nothing ever wrote — twenty spawners and every consumer
        use the uncategorised ``db.species`` instead. So it sat there
        returning its ``"human"`` default forever, which meant the LLM
        persona told every model that its synth Companion and its
        security robots were human (#2205).

        One source of truth now. Reads and writes both land on
        ``db.species``.
        """
        return self.db.species or "human"

    @species.setter
    def species(self, value):
        self.db.species = value

    @property
    def gender(self):
        """
        Maps the existing sex attribute to the grammar layer's gender
        values. Pronoun-rendering consumers reach it through
        `world.identity.get_apparent_gender`, which prefers an active
        disguise keyword and falls back to this; that value selects the
        `{their}`/`{they}` brace-token pronouns. `get_sdesc` reads this
        property directly for the default sdesc keyword.
        
        Maps:
        - "male", "man", "masculine" -> "male"
        - "female", "woman", "feminine" -> "female"  
        - "ambiguous", "neutral", "non-binary", "they" -> "neutral"
        - default -> "neutral"
        """
        sex_value = (self.sex or "ambiguous").lower().strip()
        
        # Male mappings
        if sex_value in ("male", "man", "masculine", "m"):
            return "male"
        # Female mappings
        elif sex_value in ("female", "woman", "feminine", "f"):
            return "female"
        # Neutral/ambiguous mappings (default)
        else:
            return "neutral"

# Possession Identifier
    def is_possessed(self):
        """
        Returns True if this character is currently puppeted by a player session.
        """
        return bool(self.sessions.all())

# Health Points - REMOVED in Phase 3: Pure Medical System
    # Legacy HP system eliminated - health now managed entirely by medical system
    # Death/unconsciousness determined by organ functionality and medical conditions

    # Character Placement Descriptions
    look_place = AttributeProperty("standing here.", category='description', autocreate=True)
    temp_place = AttributeProperty("", category='description', autocreate=True)
    override_place = AttributeProperty("", category='description', autocreate=True)
    
    def at_object_creation(self):
        """
        Called once, at creation, to set dynamic stats.
        """
        super().at_object_creation()

        # Initialize longdesc system with species-appropriate anatomy
        # (issue #356 Phase 3).  Default species at this point is None
        # → falls back to human; chargen / spawn flows that set species
        # before ``at_object_creation`` get rat-appropriate longdesc
        # surfaces directly.
        from world.anatomy import get_species_default_longdesc_locations
        if not self.longdesc:
            self.longdesc = get_species_default_longdesc_locations(
                getattr(self.db, "species", None)
            )

        # Initialize identity: assign a unique sleeve_uid for this body
        if self.sleeve_uid is None:
            import uuid
            self.sleeve_uid = str(uuid.uuid4())

        # Initialize medical system - replaces legacy HP system
        self._initialize_medical_state()

    def _initialize_medical_state(self):
        """Initialize the character's medical state."""
        from world.medical.utils import initialize_character_medical_state
        initialize_character_medical_state(self)

    @property
    def medical_state(self):
        """Get the character's medical state, loading from db if needed."""
        if not hasattr(self, '_medical_state') or self._medical_state is None:
            from world.medical.utils import load_medical_state
            load_medical_state(self)
        return self._medical_state
        
    @medical_state.setter
    def medical_state(self, value):
        """Set the character's medical state."""
        self._medical_state = value
        
    def save_medical_state(self):
        """Save medical state to database."""
        from world.medical.utils import save_medical_state
        save_medical_state(self)

    def msg(self, text=None, from_obj=None, session=None, **kwargs):
        """
        Override msg method to implement death curtain message filtering.
        
        Dead characters receive only essential messages for immersive death experience.
        This catches ALL messages to characters, including combat, explosives, admin commands.

        The curtain marks its own traffic with ``death_curtain=True``
        rather than being recognised by its punctuation (#2469).  The
        previous test was ``'▓' in text``, which is true of the opening
        frames and false of the trailing drip, the final blank frames
        and the cause-of-death line — so the animation cut out partway
        and the dying player was never told what killed them.  The flag
        is popped here and never reaches ``super()``: an unknown kwarg
        would be sent to the client as an out-of-band outputfunc.
        """
        is_curtain = bool(kwargs.pop("death_curtain", False))

        # If not dead, use normal messaging
        if not self.is_dead():
            return super().msg(text=text, from_obj=from_obj, session=session, **kwargs)
            
        # Death curtain filtering for dead characters
        if not text:
            return
            
        # The curtain speaks for the death itself, whatever a given
        # frame happens to contain.
        if is_curtain:
            return super().msg(text=text, from_obj=from_obj, session=session, **kwargs)

        # Block system messages (combat, explosives, medical, etc.)
        if not from_obj:
            return
            
        # Allow messages from staff (for admin commands, but not social)
        # `check_permstring`, not `locks.check(obj, "perm(...)")`
        # (#2591). `LockHandler.check`'s second argument is an ACCESS
        # TYPE looked up in `self.locks` -- "perm(Builder)" is a
        # LOCKSTRING, no object has a lock keyed that, so the lookup
        # missed and returned the `default=False`. Every staff guard
        # built this way was dead for everyone, superusers included on
        # the non-bypass paths.
        if _is_staff(from_obj):
            # Even staff social messages should be blocked for immersion
            # But allow admin command messages through
            if not self._is_social_message(text):
                return super().msg(text=text, from_obj=from_obj, session=session, **kwargs)
            else:
                return
            
        # Allow death progression script messages
        if hasattr(from_obj, 'key') and 'death_progression' in str(from_obj.key).lower():
            return super().msg(text=text, from_obj=from_obj, session=session, **kwargs)
            
        # Block all other messages (social commands, medical, etc.)
        return
        
    def _is_social_message(self, text):
        """
        Determine if this is a social message that should be blocked even for staff.
        
        Args:
            text: What ``msg`` was handed: a line, or a line with the facts
                sent beside it (``world.perception.line_and_facts``). A
                line sent with facts is judged by its ``type``. The text
                patterns are for a plain line, as they always were.
            
        Returns:
            bool: True if this is a social message, False otherwise
        """
        from world.perception import line_and_facts
        facts = line_and_facts(text)[1]
        # Check for social message indicators
        if isinstance(facts.get('type'), str):
            social_types = ['say', 'pose', 'emote', 'tell', 'whisper', 'ooc']
            if facts['type'] in social_types:
                return True
                
        # Check text patterns for social messages
        if isinstance(text, str):
            social_patterns = [' says, "', ' tells you', ' whispers', ' emotes']
            for pattern in social_patterns:
                if pattern in text:
                    return True
                    
        return False

    # ===================================================================
    # MORTALITY MANAGEMENT
    # ===================================================================
    # NOTE: take_damage() and armor methods are in ArmorMixin.
    # Legacy method take_anatomical_damage removed - functionality merged into take_damage()
    
    def is_dead(self):
        """
        Returns True if character should be considered dead.
        
        Uses pure medical system - death from vital organ failure or blood loss.
        """
        try:
            medical_state = self.medical_state
            if medical_state:
                return medical_state.is_dead()
        except AttributeError:
            pass  # Medical system not available - character is alive
        
        return False
        
    def is_unconscious(self):
        """
        Returns True if character is unconscious.
        
        Uses medical system to determine unconsciousness from injuries,
        blood loss, or pain.
        """
        try:
            medical_state = self.medical_state
            if medical_state:
                return medical_state.is_unconscious()
        except AttributeError:
            pass  # Medical system not available
        return False

    def _handle_unconsciousness(self):
        """
        Handle character becoming unconscious from medical injuries.
        
        Provides unconsciousness messaging to character and room.
        Triggers removal from combat if currently fighting.
        """
        from world.combat.constants import NDB_COMBAT_HANDLER
        from evennia.utils.utils import delay
        
        # Prevent double unconsciousness processing
        if hasattr(self, 'ndb') and getattr(self.ndb, 'unconsciousness_processed', False):
            splattercast = get_splattercast()
            splattercast.msg(f"UNCONSCIOUS_SKIP: {self.key} already processed unconsciousness, skipping")
            return
            
        # Mark unconsciousness as processed
        self.ndb.unconsciousness_processed = True
        
        # Set unconscious placement description
        self.override_place = "unconscious and motionless."

        # Unconsciousness breaks stealth (you can't keep concealment out
        # cold) — also keeps the KO placement from rendering as "lurking".
        from world.stealth import break_stealth
        break_stealth(self, quiet=True)
        
        # Check if character is in active combat - if so, defer unconsciousness message
        is_in_combat = hasattr(self.ndb, NDB_COMBAT_HANDLER) and getattr(self.ndb, NDB_COMBAT_HANDLER) is not None
        
        if is_in_combat:
            # Set flag for combat system to trigger unconsciousness message after attack message
            self.ndb.unconsciousness_pending = True
            splattercast = get_splattercast()
            splattercast.msg(f"UNCONSCIOUS_COMBAT: {self.key} unconsciousness message deferred - in active combat")
            
            # Safety fallback - trigger message after 5 seconds if combat doesn't handle it
            def fallback_unconsciousness_message():
                if hasattr(self.ndb, 'unconsciousness_pending') and self.ndb.unconsciousness_pending:
                    splattercast = get_splattercast()
                    splattercast.msg(f"UNCONSCIOUS_FALLBACK: {self.key} triggering fallback unconsciousness message")
                    self._show_unconsciousness_message()
                    self.ndb.unconsciousness_pending = False
            
            delay(5, fallback_unconsciousness_message)
        else:
            # Not in combat - show unconsciousness message immediately
            self._show_unconsciousness_message()

    def _show_unconsciousness_message(self):
        """
        Show the unconsciousness message to character and room.
        Separated from _handle_unconsciousness for deferred messaging coordination.
        
        NOTE: Messages commented out to avoid duplicates with consciousness suppression conditions.
        """
        # self.msg("|rYou collapse, unconscious from your injuries!|n")
        # if self.location:
        #     self.location.msg_contents(
        #         f"|r{self.key} collapses, unconscious!|n",
        #         exclude=self
        #     )
        
        # Check if character is in combat and remove them
        combat_handler = getattr(self.ndb, NDB_COMBAT_HANDLER, None)
        if combat_handler:
            try:
                combat_handler.remove_combatant(self)
                from world.combat.utils import debug_broadcast
                debug_broadcast(f"{self.key} removed from combat due to unconsciousness", "MEDICAL", "UNCONSCIOUS")
            except Exception as e:
                # Deliberate guard (#469): a combat-removal bug must not
                # abort the unconsciousness transition itself.  Logged.
                from world.combat.utils import debug_broadcast
                debug_broadcast(f"Error removing {self.key} from combat on unconsciousness: {e}", "MEDICAL", "ERROR")
        
        # Optional: Debug broadcast for tracking
        try:
            from world.combat.utils import debug_broadcast
            debug_broadcast(f"{self.key} became unconscious from medical injuries", "MEDICAL", "UNCONSCIOUS")
        except ImportError:
            pass  # debug_broadcast not available
        
        # Apply unconscious command restrictions
        self.apply_unconscious_state()

    def debug_death_analysis(self):
        """
        Debug method to show detailed cause of death analysis.
        Returns comprehensive information about why character died or current vital status.
        """
        try:
            medical_state = self.medical_state
            if not medical_state:
                return "No medical state available"
            
            from world.medical.constants import BLOOD_LOSS_DEATH_THRESHOLD
            
            # Check vital organ capacities
            blood_pumping = medical_state.calculate_body_capacity("blood_pumping")
            breathing = medical_state.calculate_body_capacity("breathing") 
            digestion = medical_state.calculate_body_capacity("digestion")
            consciousness = medical_state.calculate_body_capacity("consciousness")
            brain = medical_state.calculate_body_capacity("brain_integrity")
            neck = medical_state.calculate_body_capacity("neck_integrity")
            
            # Check blood level
            blood_level = medical_state.blood_level
            blood_loss_fatal = blood_level <= (100.0 - BLOOD_LOSS_DEATH_THRESHOLD)
            
            # Build analysis
            analysis = [
                f"=== DEATH ANALYSIS FOR {self.key} ===",
                f"Blood Pumping Capacity: {blood_pumping:.1%} {'FATAL' if blood_pumping <= 0 else 'OK'}",
                f"Breathing Capacity: {breathing:.1%} {'FATAL' if breathing <= 0 else 'OK'}",
                f"Digestion Capacity: {digestion:.1%} {'FATAL' if digestion <= 0 else 'OK'}",
                f"Brain Integrity: {brain:.1%} {'FATAL' if brain <= 0 else 'OK'}",
                f"Neck Integrity: {neck:.1%} {'FATAL' if neck <= 0 else 'OK'}",
                f"Consciousness: {consciousness:.1%} {'UNCONSCIOUS' if consciousness < 0.3 else 'CONSCIOUS'}",
                f"Blood Level: {blood_level:.1f}% {'FATAL BLOOD LOSS' if blood_loss_fatal else 'OK'}",
                f"Pain Level: {medical_state.pain_level:.1f}",
                f"Overall Status: {'DEAD' if self.is_dead() else 'ALIVE'}"
            ]
            
            # If dead, identify primary cause
            if self.is_dead():
                causes = []
                if blood_pumping <= 0:
                    causes.append("HEART FAILURE")
                if breathing <= 0:
                    causes.append("RESPIRATORY FAILURE") 
                if digestion <= 0:
                    causes.append("LIVER FAILURE")
                if brain <= 0:
                    causes.append("BRAIN DEATH")
                if neck <= 0:
                    causes.append("NECK INTEGRITY LOST")
                if blood_loss_fatal:
                    causes.append("BLOOD LOSS")
                
                analysis.append(f"Primary Cause(s): {', '.join(causes)}")
            
            return "\n".join(analysis)
            
        except Exception as e:
            return f"Error in death analysis: {e}"
    
    @property
    def is_archived(self):
        """Whether this sleeve is archived. Reads the tag index first (fast,
        tag-cached), falling back to the legacy ``db.archived`` attribute for
        sleeves archived before the tag existed."""
        return bool(self.tags.has("archived", category="sleeve")
                    or self.db.archived is True)

    def unarchive_character(self):
        """Clear archive state (attribute AND tag) — the single place both
        stores are kept in sync when a sleeve is marked active."""
        self.db.archived = False
        self.tags.remove("archived", category="sleeve")

    def archive_character(self, reason="manual", disconnect_msg=None, owner=None):
        """
        Archive this character and disconnect any active sessions.
        
        Args:
            reason (str): Why the character is being archived (e.g., "death", "manual")
            disconnect_msg (str): Optional custom disconnect message. If None, uses default.
            owner (Account): The account this sleeve belongs to, when the
                caller has already verified it (the web shelve). Otherwise
                resolved from the ownership record.
        """
        import time
        
        # Log warning if archiving a staff character (shouldn't happen normally)
        if self.account and self.account.is_superuser:
            splattercast = get_splattercast()
            splattercast.msg(f"WARNING: Archiving staff character {self.key} (Account: {self.account.key}, Reason: {reason})")
        
        # Set account's last_character for respawn flow. `self.account` is
        # the live puppet and is None by the time the death path archives
        # (unpuppet runs first) and always None from the web, so the owner
        # is resolved from the ownership record (the playable-characters
        # list first, then the live puppet, then a puppet lock) unless the
        # caller already verified it (#3667).
        from world.ownership import owning_account
        owner = owner or owning_account(self)
        if owner:
            owner.db.last_character = self
        
        # Increment death_count for proper Roman numeral naming on respawn
        # (This ensures "Jorge Jackson" -> "Jorge Jackson II" etc.)
        self.death_count += 1
        
        # Set archive flags. The db attributes are the display/audit record;
        # the TAG is the query index (spec §9 step 3) — account/website sleeve
        # listings filter on it in one query instead of reading db.archived
        # off every character.
        self.db.archived = True
        self.db.archived_reason = reason
        self.db.archived_date = time.time()
        self.tags.add("archived", category="sleeve")

        # Engrave the OOC tombstone on the owning account — who the sleeve
        # was, born, died (DEATH_AND_SLEEVE_LIFECYCLE_SPEC §9). Every archive
        # gets one (death or manual retirement); idempotent per sleeve.
        # Guarded: a memorial bug must never block the archive itself.
        try:
            from world.death_records import add_record
            add_record(self, account=owner, died=self.db.archived_date)
        except Exception as e:
            splattercast = get_splattercast()
            splattercast.msg(f"ARCHIVE_RECORD_ERROR: {self.key} - {e}")

        # Move character to Limbo to prevent appearing as NPC in game world
        from evennia import search_object
        limbo = search_object("#2")  # Limbo is always dbref #2
        if limbo:
            limbo = limbo[0]
            current_location = self.location
            self.move_to(limbo, quiet=True, move_hooks=False)
            
            # Log the move
            splattercast = get_splattercast()
            splattercast.msg(f"ARCHIVE: Moved {self.key} from {current_location.key if current_location else 'None'} to Limbo")
        
        # Disconnect any active sessions
        if self.sessions.all():
            if not disconnect_msg:
                disconnect_msg = "|ySleeve has been archived. Please reconnect to continue.|n"
            
            for session in self.sessions.all():
                session.sessionhandler.disconnect(session, reason=disconnect_msg)
    
    def get_death_cause(self):
        """
        Get simple death cause for user-facing messages.
        
        Returns:
            str: Simple death cause description or None if not dead
        """
        if not self.is_dead():
            return None
            
        try:
            medical_state = self.medical_state
            if not medical_state:
                return "unknown causes"
            
            from world.medical.constants import BLOOD_LOSS_DEATH_THRESHOLD
            
            # Check causes in priority order
            blood_pumping = medical_state.calculate_body_capacity("blood_pumping")
            breathing = medical_state.calculate_body_capacity("breathing") 
            digestion = medical_state.calculate_body_capacity("digestion")
            brain = medical_state.calculate_body_capacity("brain_integrity")
            neck = medical_state.calculate_body_capacity("neck_integrity")
            blood_level = medical_state.blood_level
            blood_loss_fatal = blood_level <= (100.0 - BLOOD_LOSS_DEATH_THRESHOLD)
            spine = medical_state.get_organ("cervical_spine")
            severed = spine is not None and (
                getattr(spine, "wound_stage", None) == "severed"
                or bool(self.db.decapitation_pending))
            spine_broken = spine is not None and spine.current_hp <= 0
            
            # Return first fatal condition found (in priority order). Every
            # structural death has its own name, and the name follows the
            # ORGAN, not just the capacity: a decapitation zeroes the brain
            # too (the head cluster goes with the head), and a severity-10
            # infection zeroes a spine's function without breaking it.
            if blood_loss_fatal:
                cause = "blood loss"
            elif blood_pumping <= 0:
                cause = "heart failure"
            elif neck <= 0 and severed:
                cause = "decapitation"
            elif neck <= 0 and spine_broken:
                cause = "a broken neck"
            elif brain <= 0:
                cause = "brain death"
            elif neck <= 0:
                cause = "organ failure"          # a septic spine, not a fracture
            elif breathing <= 0:
                cause = "respiratory failure"
            elif digestion <= 0:
                cause = "organ failure"
            else:
                cause = "critical injuries"
            return _with_death_blow(cause, self.db.death_blow)
                
        except Exception:
            return "unknown causes"
        
    def get_medical_status(self):
        """
        Get a detailed medical status report.
        
        Returns:
            str: Human-readable medical status
        """
        from world.medical.utils import get_medical_status_summary
        return get_medical_status_summary(self)
        
    def add_medical_condition(self, condition_type, location=None, severity="minor", **kwargs):
        """
        Add a medical condition to this character.
        
        Args:
            condition_type (str): Type of condition (bleeding, fracture, etc.)
            location (str, optional): Body location affected
            severity (str): Severity level
            **kwargs: Additional condition properties
            
        Returns:
            MedicalCondition: The added condition
        """
        condition = self.medical_state.add_condition(condition_type, location, severity, **kwargs)
        self.save_medical_state()
        return condition

    def get_search_candidates(self, searchdata, **kwargs):
        """
        The pool a search matches against: never anything this character
        cannot perceive.

        Aiming does not widen it (#3596). It used to: with
        `ndb.aiming_direction` set, every lookup that named no pool drew
        on this room AND the aimed room, so from a parapet `put`, `scan`,
        `diagnose`, `tune` and `remember` could reach things on the street
        below (#3589 made that street populated) and relied on each
        command's own distance check, which none of them had. The
        commands that mean to reach the aimed room name it themselves:
        `attack` and `throw` hand its people in as `candidates=`, and
        `look <target>` resolves against it in `commands.CmdLook`.

        THE PRESENCE GATE, applied to the pool BEFORE matching (#3637).
        Evennia calls this for every local search: the default reach, a
        ``location=``, and ``candidates=`` a command passed in (returned
        here as given, then filtered). A hidden person or a stashed item
        the searcher cannot perceive (`world.perception.can_perceive`)
        is not in the pool, so it cannot match, cannot take an ordinal
        ("2nd knife" counts only what you can see), and cannot shadow a
        visible partial match with its exact name (Evennia tries exact
        before partial). Filtering the results after matching got all
        three wrong. The answer is the ordinary "not found": a refusal
        would confirm the stash.

        One gate for people and things alike, as the stealth spec's
        awareness table applies to "each hidden thing". A global or #dbref
        search has no pool (Evennia returns None) and stays ungated: that
        is staff tooling. Deliberate bypasses (area effects, area sound,
        the active `search`) walk room contents themselves and never come
        through here: hidden is concealment, never invulnerability.

        THE IDENTITY GATE, applied to the same pool for the same reason
        (#3816). Evennia matches a pool by key and alias. A person whose
        real name is not what they are seen as
        (`world.search.name_is_hidden`) is therefore not in the pool of
        a searcher who is not staff: their key cannot match, cannot
        shadow a thing's partial match with its exact name, and cannot
        take an ordinal. People are reached by what the searcher knows
        them as, through the identity matcher (`Character.search` on an
        ordinary search, `resolve_character_target`), which never reads
        a key.

        This was first tried as a filter on the RESULTS of a handed-over
        pool, and review found the three things the paragraph above says
        such a filter gets wrong, in a new coat: an NPC's surname alias
        hid the wig beside them from `get brown`; `get man` found only
        the man whose real name began with "man"; and `remember gaunt
        man as <guess>` then `get <guess>` answered differently when the
        guess was his real name. A real name that reaches the matcher
        steers the answer, whatever is done with the answer afterwards.

        Before this gate a pool was simply Evennia's: ten commands hand
        one over while looking for a thing (`get`, `get ... from`,
        `inspect`, `sever`, `buy ... from`, `jump on`, the edge jumps,
        `throw ... to`), the pool was the room, and typing a real name
        got a refusal that named the figure it belonged to.

        Args:
            searchdata (str): The search criterion
            **kwargs: Same as passed to search method

        Returns:
            list or None: Objects that can be searched through
        """
        candidates = super().get_search_candidates(searchdata, **kwargs)
        if candidates is None:
            return None
        from world.perception import can_perceive
        pool = [obj for obj in candidates
                if obj is self or can_perceive(self, obj)]
        from world.search import may_use_real_names, name_is_hidden
        if may_use_real_names(self):
            return pool         # staff may reach anybody by real name
        return [obj for obj in pool
                if obj is self or not name_is_hidden(obj)]

    def at_death(self):
        """
        Handles what happens when this character dies.
        Shows death curtain which will then start the death progression system.
        """
        from .curtain_of_death import show_death_curtain
        from world.combat.constants import NDB_COMBAT_HANDLER
        from evennia.utils.utils import delay
        
        # Prevent double death processing using PERSISTENT db flag (survives server reload)
        if self.db.death_processed:
            splattercast = get_splattercast()
            splattercast.msg(f"AT_DEATH_SKIP: {self.key} already processed death (db flag), skipping")
            return
            
        # BREAKING (CHANNELED_ACTIONS_SPEC §2.3): dying ends any channel.
        try:
            from world.channeled import interrupt_channel
            interrupt_channel(self)
        except Exception:  # noqa: BLE001
            pass

        # ...and any operation being performed ON this body. The
        # surgeon's channel breaks when the SURGEON is hit or moved, but
        # it is on the surgeon -- a patient dying under the knife would
        # otherwise leave the procedure running to completion on a
        # corpse (#2926).
        try:
            from world.medical.procedures import interrupt_procedure
            interrupt_procedure(self, reason="the patient died")
        except Exception:  # noqa: BLE001 — death never blocks on this
            pass

        # Mark death as processed IMMEDIATELY using db (persistent) to prevent ANY race conditions
        self.db.death_processed = True
        
        # Also set NDB flag for backwards compatibility
        self.ndb.death_processed = True
        
        # Note: death_count is NOT incremented here - it will be incremented in the 
        # death_progression.py script at the definitive point of permanent death
        # (right before the character is moved to limbo). This ensures it only
        # increments exactly once, even if at_death() is called multiple times.
        
        # Clear any previous unconsciousness state since death supersedes it
        if getattr(self.ndb, 'unconsciousness_processed', False):
            self.ndb.unconsciousness_processed = False
        
        # Set death placement description for persistent visual indication
        self.override_place = "lying motionless and deceased."

        # Death breaks stealth — a corpse doesn't hide itself.
        from world.stealth import break_stealth
        break_stealth(self, quiet=True)

        # A dead responder still held its call. Nothing cleared an
        # assignment on death, so the call stayed open in the ledger
        # forever and -- because think() returns early for any assigned
        # soul -- the soul stayed permanently asleep, even after being
        # repaired (#2255).
        try:
            from world.director.assignment import release_on_death
            release_on_death(self)
        except Exception:  # noqa: BLE001 -- dying must never raise
            pass

        # The population's history. `soul_faults` and the WSIS bus both
        # forget; this is the only durable record that somebody died
        # (#2318).
        try:
            from world.souls import audit
            audit.life(self, "death", self.db.soul_role)
        except Exception:  # noqa: BLE001 -- dying must never raise
            pass
        
        # Always show death analysis when character dies.
        # debug_death_analysis is fail-soft internally and the audit
        # router cannot raise (#464), so no wrapper is needed.
        splattercast = get_splattercast()
        splattercast.msg(self.debug_death_analysis())
        
        # Check if character is in active combat - if so, defer death curtain
        is_in_combat = hasattr(self.ndb, NDB_COMBAT_HANDLER) and getattr(self.ndb, NDB_COMBAT_HANDLER) is not None
        
        if is_in_combat:
            # Set flag for combat system to trigger death curtain after kill message
            self.ndb.death_curtain_pending = True
            splattercast = get_splattercast()
            splattercast.msg(f"AT_DEATH_COMBAT: {self.key} death curtain deferred - in active combat")
            
            # Safety fallback - trigger curtain after 5 seconds if combat doesn't handle it
            def fallback_death_curtain():
                if hasattr(self.ndb, 'death_curtain_pending') and self.ndb.death_curtain_pending:
                    splattercast = get_splattercast()
                    splattercast.msg(f"AT_DEATH_FALLBACK: {self.key} triggering fallback death curtain")
                    show_death_curtain(self)
                    self.ndb.death_curtain_pending = False
            
            delay(5, fallback_death_curtain)
        else:
            # Not in combat - show death curtain immediately
            # Death curtain will start death progression when it completes
            show_death_curtain(self)
        
        # Apply death command restrictions immediately
        self.apply_death_state()

    # MEDICAL REVIVAL SYSTEM - Command Set Management
    
    def apply_unconscious_state(self, force_test=False):
        """
        Apply unconscious command restrictions by replacing the default cmdset.
        
        Args:
            force_test (bool): If True, apply restrictions even for staff (for testing)
        """
        if not force_test and not self.is_unconscious():
            return
        # BREAKING (CHANNELED_ACTIONS_SPEC §2.3): collapsing ends a channel.
        try:
            from world.channeled import interrupt_channel
            interrupt_channel(self)
        except Exception:  # noqa: BLE001
            pass
            
        # Check if character has builder/developer permissions
        if not force_test and self.check_permstring("Builder"):
            return  # Staff bypass cmdset restrictions
        
        # Remove current default cmdset and replace with unconscious cmdset
        try:
            self.cmdset.remove_default()
        except Exception:
            # Deliberate (#469): removing an absent default cmdset is a
            # legitimate no-op during state transitions.
            pass
            
        from commands.default_cmdsets import UnconsciousCmdSet
        self.cmdset.add_default(UnconsciousCmdSet)
        
        # Set placement description
        self.override_place = "unconscious and motionless."

        # Unconsciousness breaks stealth (see set_unconscious).
        from world.stealth import break_stealth
        break_stealth(self, quiet=True)
        
        # Notify area
        if self.location:
            msg_room_identity(
                acting=(),
                location=self.location,
                template="{actor} collapses on the ground in an unconscious heap.",
                char_refs={"actor": self},
                exclude=[self],
            )
        self.msg("You lose consciousness and slip into darkness...")

    def apply_death_state(self, force_test=False):
        """
        Apply death command restrictions by replacing the default cmdset.
        
        Args:
            force_test (bool): If True, apply restrictions even for staff (for testing)
        """
        if not force_test and not self.is_dead():
            return
            
        # Remove unconscious restrictions first if they exist
        self.remove_unconscious_state()
        
        # Check if character has builder/developer permissions
        if not force_test and self.check_permstring("Builder"):
            # Staff bypass cmdset restrictions unless force_test=True
            pass
        else:
            # Remove current default cmdset and replace with death cmdset
            try:
                self.cmdset.remove_default()
            except Exception:
                # Deliberate (#469): removing an absent default cmdset
                # is a legitimate no-op during state transitions.
                pass
                
            from commands.default_cmdsets import DeathCmdSet
            self.cmdset.add_default(DeathCmdSet)
        
        # Placement description already set in at_death()
        # TODO: Add death experience script for atmospheric immersion when implemented

    def remove_unconscious_state(self):
        """
        Remove unconscious command restrictions by restoring the normal default cmdset.

        Only narrates if the character was ACTUALLY unconscious (#2542).
        This is called unconditionally by `@heal`, under a comment
        calling it "an expected no-op" — it is not a no-op, it broadcasts
        *"X regains consciousness."* to the whole room. `@heal here` in a
        room of eight awake people emitted eight of them.

        The signal is whether the unconscious cmdset was the default,
        which is the same thing `apply_unconscious_state` installs. The
        cmdset removal and the `override_place` clear stay
        unconditional: those genuinely are idempotent.
        """
        was_unconscious = False
        try:
            was_unconscious = self.cmdset.has("unconscious_cmdset",
                                              must_be_default=True)
        except Exception:  # noqa: BLE001 — a missing handler is "not unconscious"
            was_unconscious = False

        try:
            # Remove current default cmdset (should be unconscious cmdset)
            self.cmdset.remove_default()
        except Exception:
            # Deliberate (#469): removing an absent default cmdset is a
            # legitimate no-op during state transitions.
            pass
            
        # Restore normal character cmdset
        from commands.default_cmdsets import CharacterCmdSet
        self.cmdset.add_default(CharacterCmdSet)
        
        # Clear placement description - but only if it's unconscious-specific
        if (hasattr(self, 'override_place') and 
            self.override_place == "unconscious and motionless."):
            self.override_place = None
        
        # Notify recovery — only if they were actually under (#2542),
        # and never if they are dead.
        if was_unconscious and not self.is_dead():
            if self.location:
                msg_room_identity(
                    acting=(),
                    location=self.location,
                    template="{actor} regains consciousness.",
                    char_refs={"actor": self},
                    exclude=[self],
                )
            self.msg("You slowly regain consciousness...")

    def remove_death_state(self):
        """
        Remove death command restrictions and restore normal cmdset.
        """
        try:
            # Remove current default cmdset (should be death cmdset)
            self.cmdset.remove_default()
        except Exception:
            # Deliberate (#469): removing an absent default cmdset is a
            # legitimate no-op during state transitions.
            pass
            
        # Restore normal character cmdset
        from commands.default_cmdsets import CharacterCmdSet
        self.cmdset.add_default(CharacterCmdSet)
        # A decapitation that was reversed inside the window (the spine
        # repaired) must not name the NEXT broken neck a decapitation.
        if self.db.decapitation_pending:
            self.db.decapitation_pending = False
        # And a body that has been given its head back is no longer one
        # whose head is off (#3835). An essential NPC is resleeved in
        # this same body, flesh reset first and then this door
        # (`world.souls.posts`), and `head_severed_at_decap` was never
        # cleared anywhere: it is the first thing
        # `world.identity.has_no_face` reads, and it makes
        # `spawn_severed_head_for_living` return early, so a second
        # beheading of the same body spawned no head at the blow. Only
        # when the anatomy agrees: a body revived by other means with
        # its head still off keeps the flag.
        if self.db.head_severed_at_decap:
            from world.medical.severance import compute_severed_containers
            if "head" not in compute_severed_containers(self):
                self.db.head_severed_at_decap = False
        # Clear placement description
        if hasattr(self, 'override_place'):
            self.override_place = None
        
        # Restart medical script if character has conditions and script is stopped
        if (hasattr(self, 'medical_state') and self.medical_state and 
            self.medical_state.conditions):
            try:
                splattercast = get_splattercast()
                
                # Two doors onto one decision, and only one of them
                # guarded (#2461). This branch looked for a STOPPED
                # medical script and created a fresh one when it found
                # none — but `stop()` DELETES a script, so a stopped one
                # can never be found and the create path was the only
                # one ever taken. A medic who revives a patient whose
                # treatment already restarted the ticker (treatments.py,
                # procedures.py and medical/utils.py all call
                # `start_medical_script`) left the body carrying TWO
                # persistent MedicalScripts: doubled bleed/pain prose to
                # the player and the room, a second blood pool every
                # minute, and — because the healing clock is per-script
                # ndb — wounds knitting at twice the designed rate.
                #
                # `start_medical_script` is the guarded door: it returns
                # the running script instead of making a second one.
                # CONDITION_CADENCE_SPEC §1.4 is "one MedicalScript per
                # wounded character".
                from world.medical.script import start_medical_script
                script = start_medical_script(self)
                if script is not None:
                    splattercast.msg(f"REVIVAL_SCRIPT: Medical script live for {self.key}")

                    # Force immediate processing to overcome start_delay
                    from evennia.utils import delay
                    delay(0.1, script.at_repeat)
                    splattercast.msg(f"REVIVAL_IMMEDIATE: Forced immediate medical processing for {self.key}")
            except Exception as e:
                splattercast.msg(f"REVIVAL_ERROR: Failed to restart medical script for {getattr(self, 'key', '?')}: {e}")
        
        # Clear death processing flags (both ndb and db)
        if hasattr(self.ndb, 'death_processed'):
            self.ndb.death_processed = False
        if self.db.death_processed is not None:
            del self.db.death_processed
        # And the killing blow that labelled that death (#2778).  It is
        # PERSISTENT so the corpse pipeline can read it ninety seconds
        # later, which means it also outlives a revival -- leaving a
        # revived character's NEXT death labelled with the blow that
        # killed them the first time.  Revival is the one place the old
        # blow stops being true.
        if self.db.death_blow is not None:
            del self.db.death_blow
        
        # Notify revival
        if self.location:
            msg_room_identity(
                acting=(),
                location=self.location,
                template="|g{actor} has been revived!|n",
                char_refs={"actor": self},
                exclude=[self],
            )
        self.msg("|gYou have been revived! You feel the spark of life return.|n")

    def apply_final_death_state(self):
        """
        Apply final death state after death progression completes.
        This is permanent death until manual revival by admin.
        """
        
        # Update placement description for permanent death
        self.override_place = "lying motionless and deceased."

        # Death breaks stealth — a corpse doesn't hide itself.
        from world.stealth import break_stealth
        break_stealth(self, quiet=True)
        
        # Ensure death cmdset is applied (should already be done)
        if not hasattr(self, '_death_cmdset_applied'):
            self.apply_death_state(force_test=True)
            self._death_cmdset_applied = True
        
        # Log final death
        splattercast = get_splattercast()
        splattercast.msg(f"FINAL_DEATH: {self.key} has entered permanent death state")

    def validate_attack_target(self):
        """
        Validate if this character can be attacked.
        
        Called by CmdAttack before combat initiation. Returns None for valid
        targets, or an error message string to prevent the attack.
        
        Returns:
            None if valid target, or str with error message if invalid
        """
        # Holographic merchants cannot be attacked.
        #
        # `is_holographic` is an `AttributeProperty(category="shop")`, so
        # `self.db.is_holographic` read a different row and was always
        # None -- this guard has never fired. Latent rather than live,
        # since nothing currently sets the flag either way, but it is the
        # same shadowing family as #2420/#2426 and found by the same
        # sweep.
        if self.is_holographic:
            return "A holographic merchant cannot be attacked - target validation failed"
        
        # Character is a valid attack target
        return None

    # ===================================================================
    # IDENTITY & RECOGNITION SYSTEM
    # ===================================================================

    def get_distinguishing_feature(self):
        """Return the distinguishing feature clause for this character's sdesc.

        Priority chain (first non-empty wins):
          1. Wielded weapon or explosive
          2. Outermost clothing item.  Non-disguise items are preferred
             over items flagged ``is_disguise_item = True``; the
             disguise pool is consulted only when nothing else is worn
             (the naked-but-masked carve-out — a lone balaclava still
             reads as ``"in a black balaclava"`` rather than vanishing).
             When chosen, the item's ``worn_sdesc_short`` is used in
             preference to its ``key``.  Items flagged
             ``disguise_silent_feature = True`` are sub-visible
             (e.g. contact lenses) and never selected here, regardless
             of pool — they remain in the disguise / Apparent UID
             system but contribute nothing to the feature clause.
          3. Hair (colour/style) — suppressed when any worn item covers
             the ``"hair"`` body location (via the clothing coverage
             system); under coverage we fall through to "nothing"
             rather than describing hair the observer cannot see.
             Scope is feature-fallback only; longdesc gating lives
             with the existing clothing-coverage code.
          4. ``None`` — no feature

        Returns:
            Feature clause string (e.g. ``"wielding a Kitchen Knife"``,
            ``"in a Black Trenchcoat"``, ``"with blonde braids"``),
            or ``None`` if nothing qualifies.
        """
        from world.identity import (
            format_clothing_feature,
            format_hair_feature,
            format_wielded_feature,
        )

        # 1. Wielded weapon / explosive.  A deployed cyber weapon
        # dominates the sdesc with normal weapon weight (#516 review):
        # integrated weapons already sit in ``hands`` (held-is-
        # wielded); active natural weapons (claws) live off-grid, so
        # check them explicitly first.
        try:
            from world.medical.augments import get_active_natural_weapons
            naturals = get_active_natural_weapons(self)
            if naturals:
                return format_wielded_feature(naturals[0][1].key)
        except Exception:
            pass
        # Only an actual weapon or explosive carries enough weight to
        # dominate the sdesc — a cigarette, lighter, or tool in hand
        # falls through to the predominant garment (#516 review).
        # "Weapon" is the ("weapon", "type") tag, not db.weapon_type
        # (which defaults to "melee" on every item — the #520/#522
        # lesson).
        hands = self.hands or {}
        for _hand, item in hands.items():
            if item is None:
                continue
            tags = getattr(item, "tags", None)
            is_weapon = tags is not None and tags.has("weapon", category="type")
            if not is_weapon:
                try:
                    from world.combat.throwing import is_explosive
                    is_weapon = bool(is_explosive(item))
                except Exception:
                    is_weapon = False
            if is_weapon:
                return format_wielded_feature(item.key)

        # 2. Outermost clothing item (pick the first location with coverage).
        # Partition disguise vs non-disguise so the clothing feature reads
        # the wearer's "real" outfit when there is one, and only falls
        # back to disguise items in the solo-disguise carve-out.  Items
        # flagged ``disguise_silent_feature`` (e.g. contacts) are
        # sub-visible — excluded from both pools so they never surface as
        # the feature clause, while remaining in the disguise / UID
        # system elsewhere.
        coverage_map = self._build_clothing_coverage_map()
        if coverage_map:
            non_disguise: dict = {}
            disguise: dict = {}
            for _location, item in coverage_map.items():
                if item is None:
                    continue
                if getattr(item, "disguise_silent_feature", False):
                    continue
                if getattr(item, "is_disguise_item", False):
                    disguise[_location] = item
                else:
                    non_disguise[_location] = item
            chosen_pool = non_disguise or disguise
            if chosen_pool:
                # Deterministic: pick the first location alphabetically.
                for _location in sorted(chosen_pool):
                    item = chosen_pool[_location]
                    label = (
                        getattr(item, "worn_sdesc_short", "") or item.key
                    )
                    return format_clothing_feature(label)

        # 3. Hair — suppressed when the "hair" body location is covered
        # by any worn item (see #176; replaces the legacy ``covers_hair``
        # boolean with the unified clothing-coverage vocabulary).
        if "hair" not in coverage_map:
            hair_color = self.hair_color
            hair_style = self.hair_style
            if hair_color or hair_style:
                return format_hair_feature(
                    color=hair_color, style=hair_style
                )

        # 4. Nothing
        return None

    def get_sdesc(self):
        """Return the composed short description for this character.

        Consumes the active presentation overrides
        (``db.height_override``, ``db.build_override``,
        ``db.keyword_override``) when set; otherwise falls back to the
        character's real ``height`` / ``build`` / ``sdesc_keyword``.
        This is the engine-PR consumption point that makes the
        ``appear`` command's overrides actually visible to observers.

        The sdesc has no leading article — callers prepend ``a``/``an``/
        ``the`` as needed via :func:`world.grammar.get_article`.

        If height/build are not yet set (pre-chargen character), falls
        back to ``self.key``.

        Returns:
            Sdesc string, e.g. ``"lanky man wielding a Kitchen Knife"``.
        """
        from world.identity import (
            compose_sdesc,
            get_disguise_adjective,
            get_physical_descriptor,
        )
        from world.grammar import DEFAULT_SDESC_KEYWORDS

        # Override axes take precedence over real values.
        height = self.db.height_override or self.height
        build = self.db.build_override or self.build
        if not height or not build:
            return self.key

        descriptor = get_physical_descriptor(height, build)
        keyword = self.db.keyword_override or self.sdesc_keyword
        if not keyword:
            keyword = DEFAULT_SDESC_KEYWORDS.get(self.gender, "person")

        feature = self.get_distinguishing_feature()
        adjective = get_disguise_adjective(self)
        return compose_sdesc(
            descriptor, keyword, feature, disguise_adjective=adjective
        )

    def get_display_name(self, looker=None, **kwargs):
        """Return the name of this character as seen by *looker*.

        Resolution order:
          1. ``looker is self`` → ``self.key`` (own real name)
          2. *looker* holds a name for this character's current look:
             one they gave it, or the name of the look they watched it
             come from (``world.identity.get_assigned_name``) → that
             name
          3. *looker* sees through the look to somebody they remember
             (one opposed roll, stored for good) → that name
          4. Otherwise → composed sdesc with indefinite article
             (e.g. ``"a lanky man in a Black Trenchcoat"``)

        The Apparent UID is derived from the target's full identity
        signature (real ``sleeve_uid`` + active overrides + essential
        items), so the same physical body produces different
        recognition entries under different disguises.

        If *looker* is ``None`` (system / log context), returns
        ``self.key``.

        Args:
            looker: The character observing this character, or ``None``.
            **kwargs: Passed through from Evennia's display-name pipeline.

        Returns:
            Display name string.
        """
        # No observer context — use real name
        if looker is None:
            return self.key

        # Self-perception — always own real name
        if looker is self:
            return self.key

        # Check if looker has a recognized name for this Apparent UID.
        from world.identity import get_apparent_uid, get_assigned_name

        assigned = get_assigned_name(looker, self)
        if assigned:
            return assigned

        apparent_uid = get_apparent_uid(self)
        # Disguise piercing: looker doesn't know this presentation, but
        # may have previously remembered the underlying sleeve under a
        # different presentation.  Opposed Intellect-vs-Resonance roll
        # (cached per presentation) decides whether they see through.
        #
        # ``decided_only=True`` reads a verdict already stored and makes
        # none (#3811). It is for callers that need the name in order to
        # MATCH what was typed, not to show it: the dot-pose resolver
        # builds a handle for everybody in the room before it has
        # matched anything, so it rolled for people the actor had not
        # looked at, and a pose could land on a name `look` had just
        # said was not there.
        from world.identity import attempt_display_pierce, seen_through

        if kwargs.get("decided_only"):
            pierced_name = seen_through(looker, self)[0]
        else:
            pierced_name = attempt_display_pierce(looker, self, apparent_uid)
        if pierced_name is not None:
            return pierced_name

        # Fall back to sdesc with indefinite article
        from world.grammar import with_article

        sdesc = self.get_sdesc()
        # If sdesc fell back to self.key, return it as-is (no article)
        if sdesc == self.key:
            return self.key
        return with_article(sdesc)

    def get_look_header(self, looker=None, **kwargs):
        """Return the appearance-header form of this character's name.

        Used by ``return_appearance`` to render the first line of a
        ``look <character>`` output.  Richer than
        :meth:`get_display_name` because it appends the composed sdesc
        in parentheses when there is a name to attach it to:

        - ``looker is None`` → ``self.key`` (no observer context).
        - ``looker is self`` → ``"{key} ({article} {sdesc})"`` so the
          player sees their own current sdesc when looking at
          themselves.
        - looker has an assigned name for our Apparent UID →
          ``"{assigned} ({article} {sdesc})"``.
        - Otherwise → identical to :meth:`get_display_name` (just the
          articled sdesc; strangers don't get a redundant parenthetical).

        The parenthetical is omitted whenever :meth:`get_sdesc` falls
        back to ``self.key`` (pre-chargen characters with no
        height/build) so we don't render ``Name (Name)``.

        Args:
            looker: The character observing this character, or ``None``.
            **kwargs: Reserved for future expansion / hook symmetry.

        Returns:
            Display header string for the appearance pipeline.
        """
        if looker is None:
            return self.key

        sdesc = self.get_sdesc()

        # Determine the leading name token.
        if looker is self:
            name = self.key
        else:
            from world.identity import get_apparent_uid, get_assigned_name

            # The same lookup as the room listing. This read the memory
            # entry by hand, so it had its own idea of who a look
            # belongs to (#3811).
            apparent_uid = get_apparent_uid(self)
            name = get_assigned_name(looker, self)
            # Disguise piercing — if not yet recognised, see through?
            if name is None:
                from world.identity import attempt_display_pierce

                name = attempt_display_pierce(looker, self, apparent_uid)
            # Stranger: defer to the standard display name (article + sdesc)
            # without a parenthetical to avoid noisy duplication.
            if name is None:
                return self.get_display_name(looker, **kwargs)

        # If sdesc collapsed to self.key (pre-chargen), don't duplicate.
        if sdesc == self.key:
            return name

        from world.grammar import with_article

        return f"{name} ({with_article(sdesc)})"

    def _unaware_of_me(self):
        """Observers here who cannot perceive me — the exclude list a
        broadcast about ME owes when I am hidden (#2452).

        Mirrors the movement announcements (`announce_move_from` /
        `announce_move_to`), which have carried this gate all along.
        The session-lifecycle hooks did not, which is a gap in the
        Phase-3 leak sweep rather than a declared bypass: the shipped
        banner enumerates "move announcements" and not the
        puppet/unpuppet pair.
        """
        if self.db.hidden is not True or not self.location:
            return []
        from world.stealth import is_hidden_from
        return [obs for obs in self.location.contents
                if obs is not self and is_hidden_from(self, obs)]

    def at_post_puppet(self, **kwargs):
        """Look at the room and announce our waking, without the meta lines.

        Overrides Evennia's default, which sends "You become <name>." to
        the player and "<name> has entered the game." to the room. The
        chargen/respawn flows narrate the decant themselves, and bystanders
        see a sleeve waking rather than an out-of-character login notice.

        A connection that joins a sleeve its account is already in (a
        second window: by logging in, by `ic` from out of character, or
        as the other windows wake at the end of the character menu) is
        shown the room, and that is all (#3996). The sleeve was awake.
        The connections already in it are not shown the room again, and
        the room is not told it stirs. Owner, 2026-12-31, shown a second
        window joining a character that is already awake, with the
        recommendation that only the joining window is shown the room
        and nobody else in the room is told anything: "You may."

        A sleeve whose decant has not been played yet is not joined
        quietly: if its first waking failed part-way, the connection is
        in the body and the scene and the card are still owed, so the
        next connection gets the whole waking.

        Evennia adds the arriving session to the body before it calls
        this hook, and documents that the last of the body's sessions is
        the one that has just arrived. That is taken on its word. After
        an unclean stop of the Server the body's list can carry old
        entries in another order, and the room may then be shown to
        another of the account's windows; `look` shows it. Evennia's own
        two lines about a sleeve being shared come from `puppet_object`
        and are not touched.
        """
        in_the_body = self.sessions.all()
        if ((len(in_the_body) > 1
             or (self.ndb.changing_hands and in_the_body))
                and not self.attributes.get("decant_announce_pending")):
            # The sleeve was awake and stays awake. Two ways here:
            #
            # - a connection joins a sleeve its account is already in
            #   (#3996);
            # - the sleeve's own account has taken it from another
            #   account that was in it (`Account._take_back`, #4011),
            #   which marks the body for the length of that.
            #
            # The one who arrives is shown the room, a connection of its
            # account that was already in the body is not shown it
            # again, and the room is told nothing. Not when the decant
            # is still owed (a first waking failed part-way): then this
            # is the whole waking, as below.
            self.msg((self.at_look(self.location), {"type": "look"}),
                     options=None, session=in_the_body[-1])
            return

        self.msg((self.at_look(self.location), {"type": "look"}), options=None)

        if self.location:
            from world.identity_utils import msg_room_identity

            decanting = bool(self.attributes.get("decant_announce_pending"))
            if decanting:
                # One-shot, set at character creation: the first puppet is
                # the decant itself, so bystanders get the whole scene.
                self.attributes.remove("decant_announce_pending")
                template = (
                    "A pair of Thawn-Harrison techs crack open a decanting "
                    "pod, unzip the sleeve envelope inside tooth by tooth, "
                    "and peel {actor} out of the nutrigel. One strips the "
                    "breather free and logs the decant at a console; they "
                    "move on without a word."
                )
            else:
                template = "{actor} stirs as consciousness returns."

            # A hidden character coming back is still hidden: db.hidden
            # is persistent and survives the session, and `at_pre_puppet`
            # restores location by direct assignment, so `at_pre_move`
            # (the one place a walk-off breaks stealth) never fires.
            # Un-gated, observers got a NAMED line from someone still
            # absent from the room listing.
            msg_room_identity(
                self.location,
                template,
                {"actor": self},
                exclude=[self] + self._unaware_of_me(),
                acting=(),
            )
            if decanting:
                # Where they stand, before it matters: every character
                # starts uninsured and an uninsured death is permanent
                # (#3667). The one line every creation door reaches, web
                # included; the telnet envelopes print the same line.
                from world.insurance import envelope_line
                self.msg(f"|yA card is taped inside the pod lid: "
                         f"{envelope_line(self)}|n")

    def at_post_unpuppet(self, account=None, session=None, **kwargs):
        """Stow the sleeve off-grid, announcing it in-fiction.

        Replicates Evennia's default (store prelogout_location, pull the
        body from the grid once no sessions remain) but replaces the
        "<name> has left the game." broadcast with an identity-aware,
        properly-cased line to match the decant/stir messaging.

        Not when the sleeve is changing hands (#4011): its own account
        is about to wake in it where it stands, so it stays on the grid,
        keeps its posture, and the room is told nothing.

        Whatever is open on the body is closed when its last connection
        leaves (#4020): a menu, an editor, a pager, a question that
        waits for one line (`close_what_is_open_on` in
        typeclasses/accounts.py). Evennia keeps each on the body, with a
        command set that takes the lines typed there, until the Server
        next restarts, so one left open took the first line of whoever
        woke in the body next. Owner, 2027-01-01,
        shown three cases, each with what happened then and a
        recommendation. Staff step into a player's character, open
        `describe`, and close their window without leaving the menu: the
        player's first line was taken by that menu; recommended, that
        the menu is closed when the connection leaves. A player's own
        connection drops in the middle of `describe`: still open at
        their next login, though nothing on screen said so;
        recommended, closed when they leave (each part is saved as it
        is typed). A player's connection drops while they are typing a
        `bug` report: still open at their next login with what they
        typed; recommended, closed when they leave, and the unfinished
        text is lost, as it is at a restart. Told that the third is the
        one with a real cost, and asked "Shall I make the game close
        whatever is open on a character when its last connection
        leaves?": "Makes sense." Another window of the account still in
        the body keeps what is open. A question that waits for one line
        was not among the cases: only stock commands that staff have
        ask one on a body.
        """
        if self.ndb.changing_hands:
            return
        if not self.sessions.count():
            from typeclasses.accounts import close_what_is_open_on
            close_what_is_open_on(self)
            if self.location:
                from world.identity_utils import msg_room_identity

                # Quitting must not retroactively blow concealment —
                # un-gated, hiding and then disconnecting handed every
                # observer the hider's sdesc, including the ones `look`
                # had been correctly omitting them from all along.
                msg_room_identity(
                    self.location,
                    "{actor} goes still, eyes emptying to static; the "
                    "vacant sleeve is quietly gone.",
                    {"actor": self},
                    exclude=[self] + self._unaware_of_me(),
                    acting=(),
                )
                # Stand up before leaving the grid (#2579).
                #
                # This is a DIRECT assignment to `location`, not a
                # `move_to`, so `at_post_move` never fires — and
                # `at_post_move` is where posture is cleared. The
                # furniture module's own docstring promises "moving
                # auto-stands you"; that was true of movement and false
                # of logout, so a seat stayed occupied by a body that
                # was no longer in the world. Two characters were
                # holding one when this was found, and the capacity
                # guard counts them, so a disconnect could hold a chair
                # against everyone else indefinitely.
                #
                # It also matters to consent: `is_restrained()` reads
                # `db.furniture`, and that is one of the free-action
                # paths in the trust gate.
                #
                # Only on UNPUPPET, so an NPC that must stay seated to
                # do its job — the Rook needs the broadcast chair to
                # transmit — is untouched.
                if self.db.furniture or (
                        self.db.posture and self.db.posture != "standing"):
                    self._clear_posture()

                self.db.prelogout_location = self.location
                self.location = None

    def announce_move_from(
        self, destination, msg=None, mapping=None, **kwargs
    ):
        """Broadcast our departure to the source room, per-observer.

        Overrides Evennia's default, which interpolates the mover's
        name in a way that effectively renders ``self.key`` for every
        observer regardless of their recognition memory.  Routes the
        broadcast through :func:`world.identity_utils.msg_room_identity`
        so each observer sees the mover rendered according to their
        own recognition memory (assigned name, sdesc, or distinguishing
        feature as appropriate).

        Honors caller-provided ``msg``/``mapping`` by delegating to
        ``super()`` — this preserves any future customization a caller
        might want to layer on top of the default announcement.

        See ``specs/IDENTITY_RECOGNITION_SPEC.md`` §"Phase 2 —
        Consistency" (Φ₅) for the broader sweep.

        Args:
            destination: Room the mover is heading to.
            msg: Optional caller-provided message template; when set,
                we delegate to ``super()`` to preserve customization.
            mapping: Optional caller-provided template mapping; when
                set, we delegate to ``super()`` for the same reason.
            **kwargs: Forwarded to ``super()`` on the delegation path
                (e.g. ``move_type``).
        """
        if msg is not None or mapping is not None:
            return super().announce_move_from(
                destination, msg=msg, mapping=mapping, **kwargs
            )
        if not self.location:
            return
        origin_name = (
            self.location.get_display_name(self)
            if self.location
            else "somewhere"
        )
        dest_name = (
            destination.get_display_name(self) if destination else "somewhere"
        )
        if dest_name == origin_name:
            # Adjacent rooms sharing a display name (street segments) read
            # absurd as "leaving X, heading for X" — name the DIRECTION.
            direction = None
            for ex in getattr(self.location, "exits", []) or []:
                if getattr(ex, "destination", None) == destination:
                    direction = ex.key
                    break
            template = (
                f"{{actor}} is leaving {origin_name}, heading {direction}."
                if direction else
                f"{{actor}} is moving on down {origin_name}."
            )
        else:
            template = (
                f"{{actor}} is leaving {origin_name}, heading for {dest_name}."
            )
        exclude = [self]
        if self.db.hidden is True:
            # A hidden mover's departure only reaches those tracking them —
            # you can't watch someone leave whom you never knew was there.
            from world.stealth import is_hidden_from
            exclude += [obs for obs in self.location.contents
                        if obs is not self and is_hidden_from(self, obs)]
        msg_room_identity(
            self.location,
            template,
            {"actor": self},
            exclude=exclude,
            acting=(),
        )

    def announce_move_to(
        self, source_location, msg=None, mapping=None, **kwargs
    ):
        """Broadcast our arrival to the destination room, per-observer.

        Overrides Evennia's default for the same reason as
        :meth:`announce_move_from` — to ensure observers see the
        mover rendered according to their own recognition memory.

        See ``specs/IDENTITY_RECOGNITION_SPEC.md`` §"Phase 2 —
        Consistency" (Φ₅) for the broader sweep.

        Args:
            source_location: Room the mover came from (may be ``None``
                for fresh spawns / teleports without a prior location).
            msg: Optional caller-provided message template; when set,
                we delegate to ``super()`` to preserve customization.
            mapping: Optional caller-provided template mapping; when
                set, we delegate to ``super()`` for the same reason.
            **kwargs: Forwarded to ``super()`` on the delegation path
                (e.g. ``move_type``).
        """
        if msg is not None or mapping is not None:
            return super().announce_move_to(
                source_location, msg=msg, mapping=mapping, **kwargs
            )
        if not self.location:
            return
        origin_name = (
            source_location.get_display_name(self)
            if source_location
            else "somewhere"
        )
        dest_name = self.location.get_display_name(self)
        if origin_name == dest_name:
            # Same-named street segments: name the direction they came
            # from (the exit here that leads back the way they came).
            direction = None
            for ex in getattr(self.location, "exits", []) or []:
                if getattr(ex, "destination", None) == source_location:
                    direction = ex.key
                    break
            template = (
                f"{{actor}} arrives from the {direction}."
                if direction else
                f"{{actor}} arrives, moving along {dest_name}."
            )
        else:
            template = (
                f"{{actor}} arrives to {dest_name} from {origin_name}."
            )
        exclude = [self]
        if self.db.hidden is True:
            # A sneaking arrival isn't announced — the fresh hide contest in
            # the new room (CmdSneak) decides who catches the slip-in.
            exclude += [obs for obs in self.location.contents
                        if obs is not self]
        msg_room_identity(
            self.location,
            template,
            {"actor": self},
            exclude=exclude,
            acting=(),
        )

    def at_post_move(self, source_location, **kwargs):
        """Hook called after this character lands in a new location.

        Extends the default Evennia behavior with a passive recognition
        recency pass so that walking into a room with someone whose
        Apparent UID is already in our memory refreshes their
        ``last_seen`` (and friends).  See
        :func:`world.identity.bump_recognition_recency` for the
        per-target contract.

        Args:
            source_location: Location we just left (may be ``None``).
            **kwargs: Forwarded to the parent hook (e.g. ``move_type``).
        """
        super().at_post_move(source_location, **kwargs)
        # BREAKING (CHANNELED_ACTIONS_SPEC §2.3): a move that happened while
        # channeling was FORCED (voluntary moves are blocked at at_pre_move) —
        # dragged, thrown, gravity. The act breaks with a partial.
        try:
            from world.channeled import interrupt_channel
            interrupt_channel(self)
        except Exception:  # noqa: BLE001
            pass
        # You can't carry a seat between rooms — moving puts you on your feet
        # (FURNITURE_AND_POSTURE; silent, the move messages already narrate it).
        if self.db.furniture or (self.db.posture and self.db.posture != "standing"):
            self._clear_posture()
        # Movement coupling: followers trail through the exit just taken
        # (a follower moves SECOND — we have already arrived). Terminates
        # naturally on chains: only followers still in the source room move.
        if source_location is not None:
            from world.movement_coupling import bring_followers
            bring_followers(self, source_location)
        # Stealth passive tier (spec §4): entering a room is a free glance
        # at anything hidden here — rate-limited, weaker than a search, but
        # a perceptive walker inherently spots a clumsy hider.
        if self.location:
            from world.stealth import passive_check
            for obj in self.location.contents:
                if obj is not self \
                        and getattr(obj.db, "hidden", False) is True \
                        and hasattr(obj, "get_sdesc"):
                    passive_check(self, obj)
        # After the glances (the arrival look above, the passive tier just
        # now): the recency pass only marks people you can perceive
        # (#3773), so it runs once this arrival has decided who those are.
        self._refresh_recognition_recency()

    def at_pre_move(self, destination, **kwargs):
        """Extends the default: an escort moves FIRST — the escortee is
        ushered through the exit ahead of us; if the way refuses them, our
        own move stops at the threshold too (movement_coupling). Walking
        off openly while hidden gives you away (stealth spec §6.4) —
        ``sneak`` sets the ndb flag that keeps concealment through a move."""
        if not super().at_pre_move(destination, **kwargs):
            return False
        # BLOCKED (CHANNELED_ACTIONS_SPEC §2.2): channels prevent movement —
        # leaving requires an explicit 'stop'. Never a silent cancel.
        from world.channeled import refuse_if_channeling
        if refuse_if_channeling(self):
            return False
        if self.db.hidden is True and not self.ndb.sneaking:
            from world.stealth import break_stealth
            break_stealth(self, quiet=True)
        if self.db.escorting and destination is not None:
            from world.movement_coupling import usher_escortee
            return usher_escortee(self, destination)
        return True

    def _clear_posture(self):
        """Return to standing — drop any furniture occupancy and the transient
        placement line. Safe to call when already standing."""
        self.db.posture = "standing"
        self.db.furniture = None
        if self.temp_place:
            self.temp_place = ""

    def _refresh_recognition_recency(self):
        """Bump recognition recency for every visible character we know.

        Iterates the current room's contents, computes each
        character's Apparent UID, and calls
        :func:`world.identity.bump_recognition_recency`.  The helper
        is a no-op for UIDs we have never explicitly remembered, so
        this method only mutates entries that already exist.

        Per-target failures are caught and logged — a single bad
        recognition entry must never break room entry.
        """
        if self.location is None:
            return
        memory = self.recognition_memory
        if not memory:
            return

        from evennia.utils import logger

        from world.identity import (
            bump_recognition_recency, get_recognisable_uid)
        from world.perception import can_perceive

        for obj in self.location.contents:
            if obj is self:
                continue
            if not isinstance(obj, Character):
                continue
            if not can_perceive(self, obj):
                # You did not see them, so you did not see them HERE,
                # NOW (#3773): a hidden person leaves no mark on the
                # memory of someone walking in.
                continue
            try:
                # The look they can be KNOWN by. A body with no face is
                # not a sighting of the face (#3835): this wrote the
                # headless body's description, this room and "just now"
                # onto the entry for the bare look, and `memory` read
                # the name back beside them.
                apparent_uid = get_recognisable_uid(obj)
                if apparent_uid is None:
                    continue
                bump_recognition_recency(self, obj, apparent_uid)
            except (AttributeError, TypeError, ValueError):
                logger.log_trace(
                    f"Recognition recency bump failed for "
                    f"observer={self!r} target={obj!r}; continuing."
                )

    def search(
        self,
        searchdata,
        global_search=False,
        use_nicks=True,
        typeclass=None,
        location=None,
        attribute_name=None,
        quiet=False,
        exact=False,
        candidates=None,
        use_locks=True,
        nofound_string=None,
        multimatch_string=None,
        use_dbref=None,
        tags=None,
        stacked=0,
    ):
        """Identity-aware search override.

        Intercepts character targeting so players resolve targets via
        assigned names and short descriptions rather than real character
        keys.  Items, exits, and non-identity objects go to the standard
        Evennia search, whose pool is presence-gated for people and
        things alike (`get_search_candidates`, #3637).

        **Bypass conditions** (skip the identity pipeline; the presence
        gate still applies to every one except global and dbref):
          - ``global_search`` is ``True``
          - ``searchdata`` is a dbref (``#123``)
          - ``candidates`` or ``location`` is explicitly provided
          - ``attribute_name`` is set

        A handed-over pool skips the pipeline and is still safe (#3816):
        `get_search_candidates` has already taken out of it every person
        whose real name is not on show, so Evennia's match by key and
        alias has only things to find. Such a search does not find
        people at all; a command that means a person makes an ordinary
        search or asks `resolve_character_target`.

        Builder+ is NOT a bypass: the identity pipeline still runs first,
        and the privilege is only that the fallback keeps matches by
        ``.key``. The presence gate applies to Builders too; a hidden
        target is reached by #dbref.

        **Magic keywords** (all permissions):
          - ``me`` / ``self`` → the caller
          - ``here`` → the caller's location
        They resolve when the search is global or its pool holds the
        caller or the room, which the ordinary local search always
        does. Scoped with ``candidates=`` or ``location=`` to a pool
        that holds neither, they name nothing.

        **Identity pipeline** (local room search):
          1. Try identity matching (assigned names → sdescs) against
             room occupants.
          2. If identity matches are found, return them.
          3. Otherwise, run the default Evennia search for items/exits.
          4. Filter out any Characters from default results that were
             NOT identity-matched (blocks ``.key`` targeting of
             unrecognized characters).

        See :mod:`world.search` for the matching utilities and
        ``specs/IDENTITY_RECOGNITION_SPEC.md`` §Target Resolution for
        the full specification.
        """
        from evennia.utils.utils import make_iter
        from world.search import identity_match_characters, is_identity_match

        # ----------------------------------------------------------
        # Bypass: let Evennia handle non-local or privileged searches
        # ----------------------------------------------------------
        bypass = (
            global_search
            or attribute_name is not None
            or candidates is not None
            or location is not None
            or not isinstance(searchdata, str)
        )

        # ----------------------------------------------------------
        # Magic keyword shortcut: ``me`` / ``self`` / ``here``
        # ----------------------------------------------------------
        # Evennia's DefaultObject.search resolves these tokens to the
        # caller / caller.location.  Our identity filter would then
        # strip the caller (because ``is_identity_match(self, self,
        # "me")`` is False) and return ``Could not find 'me'.`` for
        # any non-Builder.  Short-circuit before the identity pipeline
        # so these tokens resolve in an ordinary local search,
        # regardless of permissions.
        # See ``specs/IDENTITY_RECOGNITION_SPEC.md`` §Target Resolution.
        #
        # ONLY where the pool holds them (#3783). This used to answer
        # every search, including one a command had scoped to a pool:
        # `search("me", candidates=held)` returned the caller, and
        # `rig me to north` or `catch me` got a person where it asked
        # for something in the hand. The rule is Evennia's own
        # (`get_search_direct_match`): the tokens resolve when the search
        # is global or the pool holds the caller or the room. The
        # ordinary local search always does.
        #
        # Answered here and not left to Evennia, because on a miss
        # Evennia goes on to search the pool for the CALLER'S KEY as
        # text, and a partial match hands back somebody else: `get
        # jumpsuit from me` resolved Char2 for a caller keyed Char. A
        # token the pool does not hold names nothing.
        if isinstance(searchdata, str):
            token = searchdata.strip().lower()
            if token in ("me", "self", "here"):
                target = self.location if token == "here" else self
                if candidates is not None:
                    in_pool = target in candidates
                elif location is not None:
                    in_pool = any(
                        target in place.contents
                        for place in make_iter(location))
                else:
                    in_pool = True
                if target is not None and (global_search or in_pool):
                    return [target] if quiet else target
                if quiet:
                    return []
                self.msg(nofound_string
                         or f"Could not find '{searchdata.strip()}'.")
                return None

        # Builder+ can also target by .key — tracked as a flag so the
        # identity pipeline still runs first (sdesc/assigned-name
        # matching works for Builders too), but the fallback filter
        # allows .key results through instead of blocking them.
        from world.search import may_use_real_names
        is_builder = not bypass and may_use_real_names(self)

        # Dbref query — full bypass
        if (
            not bypass
            and isinstance(searchdata, str)
            and searchdata.strip().startswith("#")
        ):
            bypass = True

        if bypass:
            return super().search(
                searchdata,
                global_search=global_search,
                use_nicks=use_nicks,
                typeclass=typeclass,
                location=location,
                attribute_name=attribute_name,
                quiet=quiet,
                exact=exact,
                candidates=candidates,
                use_locks=use_locks,
                nofound_string=nofound_string,
                multimatch_string=multimatch_string,
                use_dbref=use_dbref,
                tags=tags,
                stacked=stacked,
            )

        # ----------------------------------------------------------
        # Identity-aware local search
        # ----------------------------------------------------------
        query = searchdata.strip()
        if not query:
            return super().search(
                searchdata, global_search=global_search,
                use_nicks=use_nicks, typeclass=typeclass,
                location=location, attribute_name=attribute_name,
                quiet=quiet, exact=exact, candidates=candidates,
                use_locks=use_locks, nofound_string=nofound_string,
                multimatch_string=multimatch_string, use_dbref=use_dbref,
                tags=tags, stacked=stacked,
            )

        # Gather room occupants (identity candidates)
        room = self.location
        room_contents = room.contents if room else []

        # Presence gate (stealth spec §7) — the LAST unswept enumeration
        # path (#2451). `resolve_character_target` has always filtered
        # here; this door never did, so a hidden character stayed
        # targetable by sdesc through every command that resolves a name
        # the ordinary way: `look gaunt man`, `give card to gaunt man`,
        # `remember gaunt man as X`. The multimatch disambiguation
        # listing below would enumerate them by display name too.
        #
        # The identity matcher reads the room itself, not the search
        # pool, so it applies the gate itself. Everything else, the
        # default search below and every `candidates=` / `location=`
        # search, is gated in `get_search_candidates` (#3637): a census
        # found no internal caller that needed to reach a hidden target
        # by name, and `get` / `put` were player paths through that door.
        # Global and #dbref searches stay ungated (staff tooling). Hidden
        # is concealment, never invulnerability: area effects and the
        # active `search` walk room contents and never come through here.
        from world.perception import filter_present
        room_contents = filter_present(self, room_contents)

        identity_matches = identity_match_characters(
            self, query, room_contents
        )

        if identity_matches:
            if quiet:
                return identity_matches
            if len(identity_matches) == 1:
                return identity_matches[0]
            # Multiple matches — prompt for disambiguation
            names = [
                obj.get_display_name(self) for obj in identity_matches
            ]
            header = (
                multimatch_string
                or f"Multiple matches for '{query}':"
            )
            listing = "\n".join(
                f"  {i}. {name}" for i, name in enumerate(names, 1)
            )
            self.msg(f"{header}\n{listing}")
            return None

        # ----------------------------------------------------------
        # Fallback: standard Evennia search (items, exits, etc.)
        # ----------------------------------------------------------
        # Use quiet=True so we can filter before messaging
        default_results = super().search(
            searchdata,
            global_search=global_search,
            use_nicks=use_nicks,
            typeclass=typeclass,
            location=location,
            attribute_name=attribute_name,
            quiet=True,
            exact=exact,
            candidates=candidates,
            use_locks=use_locks,
            nofound_string=nofound_string,
            multimatch_string=multimatch_string,
            use_dbref=use_dbref,
            tags=tags,
            stacked=stacked,
        )

        # Filter out unrecognized Characters from default results.
        # Items, exits, rooms — anything without identity — passes
        # through unmodified.  Builders skip the identity filter so
        # they can also target by .key (their privilege).
        if is_builder:
            filtered = list(default_results)
        else:
            filtered = [
                obj for obj in default_results
                if is_identity_match(self, obj, query)
            ]

        # Return using the caller's original quiet mode
        if quiet:
            return filtered
        if len(filtered) == 1:
            return filtered[0]
        if not filtered:
            self.msg(
                nofound_string
                or f"Could not find '{query}'."
            )
            return None
        # Multiple results — show disambiguation
        names = [
            (
                obj.get_display_name(self)
                if hasattr(obj, "get_display_name")
                else obj.key
            )
            for obj in filtered
        ]
        header = (
            multimatch_string
            or f"Multiple matches for '{query}':"
        )
        listing = "\n".join(
            f"  {i}. {name}" for i, name in enumerate(names, 1)
        )
        self.msg(f"{header}\n{listing}")
        return None

    # ===================================================================
    # MR. HANDS SYSTEM (#307, PR-H2)
    # ===================================================================
    # ``held_items`` is the persistent backing store, keyed by the
    # canonical anatomical container name (e.g. ``"left_hand"``,
    # ``"right_hand"`` on humans; future tentacle / claw / prehensile-
    # tail variants extend the keyspace naturally).
    #
    # ``hands`` is a derived ``@property`` view: it walks the species'
    # ``grasping_containers`` set against the current severance state,
    # so a character who has lost their left arm sees ``hands`` as
    # ``{"right_hand": <item or None>}`` — the severed slot is gone,
    # not just empty.  This drives correct UX: ``wield baton in left``
    # on someone missing a left arm responds "you don't have a left
    # hand — it's been severed."
    #
    # Writes accept the derived shape AND the legacy
    # ``{"left": ..., "right": ...}`` shorthand for backward compat
    # with consumers that haven't migrated yet.
    held_items = AttributeProperty(
        {},
        category="equipment",
        autocreate=True,
    )

    def grasping_containers(self):
        """Every container this body can hold something with.

        Species table plus the per-character augment overlay
        (ANATOMY_AUGMENTS_SPEC §3.4): an installed organ flagged
        ``grasping`` adds its container as a held-item slot — the
        prehensile cybernetic tail is a third hand.

        NOT filtered by severance. `hands` applies that filter on top,
        because the derived view must hide a hand you no longer have.
        Severance itself needs the UNFILTERED set: by the time it runs,
        `sever_character_body` has already zeroed the chain's organs, so
        asking `hands` would miss the very limb being removed (#2438).

        Extracted so severance and the view ask one question. The
        overlay was applied to `grasping_containers` and
        `severable_containers` and missed on `sever_hand_by_container`,
        which is how an augmented limb came to be severable but not
        droppable.
        """
        from world.anatomy import get_species_grasping_containers

        species = getattr(self.db, "species", None)
        grasping = set(get_species_grasping_containers(species))
        try:
            medical_state = self.medical_state
        except AttributeError:
            medical_state = None
        if medical_state is not None:
            for organ in getattr(medical_state, "organs", {}).values():
                organ_data = getattr(organ, "data", None)
                if organ_data and organ_data.get("grasping"):
                    container = getattr(organ, "container", None)
                    if container:
                        grasping.add(container)
        return grasping

    @property
    def hands(self):
        """Derived view of grasping appendage slots.

        Returns a dict keyed by canonical container name (e.g.
        ``"left_hand"``) mapping to the held item or ``None``.
        The set of slots is computed each read from:

        * The species' ``grasping_containers`` declaration
        * Minus any container currently severed
        * Backing values from ``self.held_items``

        Reads are cheap (two species lookups, one severance scan and a
        sort of two or three names)
        and intentionally not cached — severance state can change
        at any time, and over-caching here was the root cause of
        the pre-PR-H2 "wield in severed hand" bug.
        """
        # One-shot legacy migration: if old ``hands`` AttributeProperty
        # data exists, fold it into ``held_items`` with anatomical
        # keys.  Safe to call on every read — short-circuits after
        # the first run.
        self._migrate_legacy_hands_if_needed()

        grasping = set(self.grasping_containers())

        # The functional-anatomy gate below needs the same medical
        # state; `grasping_containers` reads it too but does not hand
        # it back, and re-reading is one attribute access.
        try:
            medical_state = self.medical_state
        except AttributeError:
            medical_state = None

        severed = (
            self._get_severed_locations()
            if hasattr(self, "_get_severed_locations") else set()
        )

        # Functional-anatomy gate (#526 review): a grasping slot
        # needs LIVING organs at its container.  The severed-set
        # subtraction alone misses chain severances — the cut-point
        # wound filter suppresses downstream wounds, so a hand
        # attached to a severed arm never appeared "severed" and
        # kept holding items.  Organ truth closes it: all organs at
        # the container tombstoned (severed, harvested, or pulped
        # in place) = no grip.  Characters without organ data at a
        # location keep the legacy severed-set behavior.
        if medical_state is not None:
            organs = getattr(medical_state, "organs", {}) or {}
            for location in list(grasping):
                at_location = [
                    o for o in organs.values()
                    if getattr(o, "container", None) == location
                ]
                if at_location and not any(
                        getattr(o, "current_hp", 1) > 0
                        for o in at_location):
                    severed = set(severed) | {location}

        # Defined order, not hashed (MULTI_WEAPON_COMBAT_SPEC §6, §11):
        # the species' anatomical display order first (left hand before
        # right), then unlisted slots such as a tail alphabetically. The
        # wheel, wield, get and disarm all read this order.
        held = self.held_items or {}
        return {
            location: held.get(location)
            for location in self.slot_order(grasping)
            if location not in severed
        }

    def wants_two_hands(self, item) -> bool:
        """The item's ``hands_required`` is two or more (GRIP_ENFORCEMENT_SPEC);
        integrated hardware is its own body and never wants a second hand."""
        if item is None or getattr(getattr(item, "db", None), "integrated", False):
            return False
        try:
            return int(getattr(item.db, "hands_required", 1) or 1) >= 2
        except (TypeError, ValueError, AttributeError):
            return False

    def grip_notes(self, just_taken=None, only_taken=False) -> str:
        """What taking ``just_taken`` into a hand cost the grip (GRIP_ENFORCEMENT_SPEC
        §2 item 3), spoken once at the moment: a two-handed weapon taken with no
        second hand free "wants both hands"; another two-handed weapon left with
        no free second hand "hangs one-handed". The taken weapon speaks first.
        ``only_taken`` keeps the second kind quiet (a get that swapped a held
        item out changed nothing for the weapon in the other hand). Empty when
        a hand is still free, or when the weapon fills as many slots as it
        wants."""
        hands = self.hands or {}
        if any(held is None for held in hands.values()):
            return ""
        slots_of = {}
        for held in hands.values():
            if held is not None:
                slots_of.setdefault(id(held), [held, 0])[1] += 1
        taken, others = "", []
        for held, count in slots_of.values():
            if not self.wants_two_hands(held):
                continue
            try:
                wanted = int(getattr(held.db, "hands_required", 1) or 1)
            except (TypeError, ValueError, AttributeError):
                wanted = 1
            if count >= wanted:
                continue
            if held is just_taken:
                taken = " It wants both hands."
            elif not only_taken:
                others.append(f" The {held.get_display_name(self)} hangs one-handed.")
        return taken + "".join(others)

    def slot_order(self, slots):
        """``slots`` sorted the way the body lists them: the species'
        ``anatomical_display_order`` first, then anything unlisted
        alphabetically (MULTI_WEAPON_COMBAT_SPEC §11)."""
        from world.anatomy import get_species_anatomical_display_order
        order = get_species_anatomical_display_order(getattr(self.db, "species", None))
        rank = {name: i for i, name in enumerate(order)}
        return sorted(slots, key=lambda slot: (rank.get(slot, len(rank)), str(slot)))

    @hands.setter
    def hands(self, value):
        """Compat setter: route writes through to ``held_items``.

        Existing consumers do ``character.hands = updated_dict``;
        this setter accepts that and writes through to the new
        backing store.  Keys may be either canonical
        (``"left_hand"``) or legacy shorthand (``"left"``); both
        resolve to the canonical anatomical container name.

        Keys that don't correspond to any species container pass
        through unchanged — defensive in case future systems use
        the dict for ad-hoc storage.
        """
        if not isinstance(value, dict):
            return
        held = dict(self.held_items or {})
        for key, item in value.items():
            held[_canonical_hand(key)] = item
        self.held_items = held

    def _migrate_legacy_hands_if_needed(self):
        """Move legacy ``{"left": ..., "right": ...}`` data from the
        old ``hands`` AttributeProperty into ``held_items`` with
        canonical anatomical keys.

        Pre-PR-H2 characters have a persisted ``hands`` attribute
        in the ``equipment`` category.  Once migrated, the legacy
        attribute is removed so subsequent reads short-circuit.

        No-op if the legacy attribute is absent or not mapping-shaped.
        Only carries forward slots that aren't already populated in
        ``held_items`` (avoids clobbering newer writes during the
        transition window).

        DUCK-TYPED, NOT ``isinstance``. Evennia returns a persisted dict
        as `_SaverDict`, whose MRO is `_SaverDict -> _SaverMutable ->
        MutableMapping -> Mapping` -- it never inherits `dict`. So
        `isinstance(legacy, dict)` was always False and this migration
        had never run for anyone: 55 legacy rows were still present, and
        7 characters were holding weapons the game could not see,
        including a katana and a chainsaw (#2582).

        The same shape has now appeared five times in this codebase
        (#2701 bleeding, #2465 placement, #2468 worn layers, #2438
        severance, here). The rule: a stored container is mapping- or
        sequence-LIKE, never the builtin.
        """
        legacy = self.attributes.get("hands", category="equipment")
        if legacy is None or not hasattr(legacy, "items"):
            return

        held = dict(self.held_items or {})
        for legacy_key, item in legacy.items():
            canonical = _canonical_hand(legacy_key)
            if canonical not in held:
                held[canonical] = item
        self.held_items = held
        self.attributes.remove("hands", category="equipment")

    # ===================================================================
    # EQUIPMENT LEDGER INVARIANT
    # ===================================================================

    def release_slots(self, obj):
        """Forget *obj* in every equipment ledger on this body.

        `held_items` and `worn_items` are backing stores maintained by
        explicit code at each call site, and `Character` had no hook
        reacting to an item leaving it -- so every path that removed one
        had to remember, and several did not: `resolve_disarm` and
        `rig_grenade` mutated a throwaway view (#2421), `LockerBank.stash`
        moved the item straight out of `caller.contents` and never
        touched hands at all (#2457), and anything that self-deleted
        while held simply left the slot pointing at a dead row (#2467).
        A packed-structure sweep found 68 of those live.

        Rooms, corpses and cigarette packs all hooked object departure.
        The one type with a hand-slot ledger to keep did not. This is
        that hook's other half: five call-site obligations become one
        invariant.

        Also prunes slots that already hold nothing, so a body repairs
        its own historical drift the next time anything leaves it --
        `deserialize` renders a dead reference as ``None``, which is why
        those 68 read as free hands and nothing ever broke loudly.

        Idempotent, and safe to call for an object this body was never
        holding.
        """
        def _is(item):
            if item is None:
                return False
            return item is obj or getattr(item, "id", None) == getattr(obj, "id", "")

        held = dict(self.held_items or {})
        kept = {slot: item for slot, item in held.items()
                if item is not None and not _is(item)}
        if kept != held:
            self.held_items = kept
            # A tool a running channel depends on just left the hands (#3376).
            try:
                from world.channeled import tool_left_hands
                tool_left_hands(self, obj)
            except Exception:  # noqa: BLE001 -- never let a channel hook break a release
                pass

        worn = dict(self.worn_items or {})
        changed = False
        for location, layers in list(worn.items()):
            # Duck-typed, NOT isinstance: a stored list comes back as
            # Evennia's `_SaverList`, which implements MutableSequence
            # WITHOUT subclassing `list`. An isinstance check here reads
            # as a safety guard and is really an unconditional skip --
            # the same shape that made #2701's bleed check compare a
            # stringified condition instead of a field.
            if isinstance(layers, str) or not hasattr(layers, "__iter__"):
                continue
            remaining = [item for item in layers
                         if item is not None and not _is(item)]
            if len(remaining) != len(layers):
                changed = True
                if remaining:
                    worn[location] = remaining
                else:
                    del worn[location]
        if changed:
            self.worn_items = worn

    def at_object_delete(self):
        """Leave every fight before the row goes (#3555).

        A character deleted mid-fight left its combat row behind with the
        character deserialised to nothing. The round tick prunes such a
        row, but for the rest of that round every removal that retargets
        (a flee, a jump, a kill) walked it and dereferenced the missing
        character. Riding the delete hook is the #3552 pattern: the
        detonator unlinks its explosives, armor severs its grenade bond,
        and a fighter leaves the fight, through the same door a flee uses,
        so the people targeting them are told and re-pointed at once and
        no stale row ever exists.

        Deletion mid-fight is a builder's or a system's act, never a
        combat outcome (the kill path removes the body first), so in play
        this is almost always a no-op. It never vetoes the delete.
        """
        try:
            from world.combat.constants import NDB_COMBAT_HANDLER
            from world.combat.utils import find_character_handlers
            handlers = find_character_handlers(self)
            mine = getattr(self.ndb, NDB_COMBAT_HANDLER, None)
            if mine is not None and getattr(mine, "pk", None) and mine not in handlers:
                handlers.append(mine)
            for handler in handlers:
                try:
                    handler.remove_combatant(self)
                except Exception:  # noqa: BLE001 -- one handler's fault must not skip the rest
                    from evennia.utils import logger
                    logger.log_trace(f"combat release failed for {self!r} in {handler!r} at delete")
        except Exception:  # noqa: BLE001 -- never what stops a delete; logged, not swallowed
            from evennia.utils import logger
            logger.log_trace(f"combat release failed for {self!r} at delete")
        return super().at_object_delete()

    def at_object_leave(self, moved_obj, target_location, **kwargs):
        """Anything leaving this body gives up its hand and clothing slots.

        NOTE for whoever moves an item off a character: several call
        sites pass ``move_hooks=False`` (to suppress messaging), and that
        suppresses THIS too. Those must call `release_slots` themselves
        -- `LockerBank.stash` is the one that already had to.
        """
        self.release_slots(moved_obj)
        # Any possession loss, held or not, breaks a channel that declared
        # the object as its tool (#3376) -- a kit in a bag counts too.
        try:
            from world.channeled import tool_left_hands
            tool_left_hands(self, moved_obj)
        except Exception:  # noqa: BLE001
            pass
        return super().at_object_leave(moved_obj, target_location, **kwargs)

    # ===================================================================
    # LONGDESC SYSTEM
    # ===================================================================
    # Detailed body part descriptions: anatomy source of truth
    longdesc = AttributeProperty(
        None,  # Will be set to copy of DEFAULT_LONGDESC_LOCATIONS in at_object_creation
        category="appearance",
        autocreate=True
    )
    
    # ===================================================================
    # CLOTHING SYSTEM
    # ===================================================================
    # Storage for worn clothing items organized by body location
    # NOTE: Clothing methods are in ClothingMixin.
    worn_items = AttributeProperty({}, category="clothing", autocreate=True)
    # Structure: {
    #     "chest": [jacket_obj, shirt_obj],  # Ordered by layer (outer first)
    #     "head": [hat_obj],
    #     "left_hand": [glove_obj],
    #     "right_hand": [glove_obj]
    # }

    def is_wielding(self, item, hand=None):
        """Is ``item`` actually in this character's hand right now?

        The ground truth, for callers that need to know whether a
        `wield_item` call SUCCEEDED. Its return value is a player-facing
        sentence, and two of its refusals contain the word "wield" —
        *"You can't wield something you're wearing"* and *"You're
        already wielding X in your left hand"* — so sniffing the message
        for that substring reports success on exactly the cases it
        exists to catch (#2516).

        ``hand`` may be a canonical key or a shorthand; omit it to ask
        about any hand.
        """
        current = self.hands or {}
        if hand is None:
            return any(held is item for held in current.values())
        return current.get(_canonical_hand(hand)) is item

    def wield_item(self, item, hand="right"):
        """Wield ``item`` in ``hand``.

        ``hand`` may be either the canonical anatomical key
        (``"left_hand"``) or a user-facing shorthand
        (``"left"`` / ``"l"``).  Severed slots return a specific
        rejection so the player knows the limb is missing rather
        than just empty.
        """
        canonical = _canonical_hand(hand)
        display = _humanize_hand(canonical)
        current = self.hands  # triggers migration + severance scan

        if canonical not in current:
            # Either the species doesn't have this slot, or it's
            # severed.  Distinguish the two for legibility.
            from world.anatomy import get_species_grasping_containers
            species = getattr(self.db, "species", None)
            grasping = get_species_grasping_containers(species)
            if canonical in grasping:
                # Slot exists on species but is missing in current
                # view → severed.
                return f"You don't have a {display} — it's been severed."
            return f"You don't have a {display}."

        if current[canonical] is not None:
            return f"You're already holding something in your {display}."

        # Check if item is already in another hand
        for other_canonical, held in current.items():
            if held == item:
                other_display = _humanize_hand(other_canonical)
                return (
                    f"You're already wielding "
                    f"{item.get_display_name(self)} in your "
                    f"{other_display}."
                )

        if item.location != self:
            return "You're not carrying that item."

        # Integrated cyberware (#516) never takes the wield path —
        # it deploys into its own slot via /<ability>.  Without this
        # gate a freed integrated weapon could be wielded into the
        # WRONG hand, desyncing the toggle state.
        if item.db.integrated:
            return (
                f"{item.get_display_name(self)} is part of your body — "
                f"it deploys and retracts, it doesn't wield."
            )

        # Check if item is currently worn
        if hasattr(self, 'is_item_worn') and self.is_item_worn(item):
            return "You can't wield something you're wearing. Remove it first."

        held = dict(self.held_items or {})
        held[canonical] = item
        # Keep item.location = self (wielded items stay in inventory
        # location-wise) — they're just tracked separately in held_items.
        self.held_items = held
        return f"You wield {item.get_display_name(self)} in your {display}." + self.grip_notes(item)

    def unwield_item(self, hand="right"):
        canonical = _canonical_hand(hand)
        display = _humanize_hand(canonical)
        current = self.hands

        if canonical not in current:
            from world.anatomy import get_species_grasping_containers
            species = getattr(self.db, "species", None)
            grasping = get_species_grasping_containers(species)
            if canonical in grasping:
                return f"You don't have a {display} — it's been severed."
            return f"You don't have a {display}."

        item = current[canonical]
        if not item:
            return f"You're not holding anything in your {display}."

        # Integrated cyberware (#516): the deployed arm-gun is not
        # held, it IS the hand.  unwield and freehands both route
        # through here — refusing here closes both paths.
        if item.db.integrated:
            return (
                f"{item.get_display_name(self)} is part of your "
                f"{display} — retract it instead."
            )

        item.move_to(self, quiet=True)
        held = dict(self.held_items or {})
        held[canonical] = None
        self.held_items = held
        return f"You unwield {item.get_display_name(self)} from your {display}."

    def list_held_items(self):
        current = self.hands
        lines = []
        for canonical, item in current.items():
            display = _humanize_hand(canonical).title()
            if item:
                lines.append(f"{display}: {item.get_display_name(self)}")
            else:
                lines.append(f"{display}: (empty)")
        return lines

    # ===================================================================
    # AIM STATE MANAGEMENT
    # ===================================================================

    def clear_aim_state(self, reason_for_clearing=""):
        """
        Clears any current aiming state (character or direction) for this character.
        Provides feedback to the character and any previously aimed-at target.

        Args:
            reason_for_clearing (str, optional): A short phrase describing why aim is cleared,
                                                 e.g., "as you move", "as you stop aiming".
        Returns:
            bool: True if an aim state was actually cleared, False otherwise.
        """
        splattercast = get_splattercast()
        stopped_aiming_message_parts = []
        log_message_parts = []
        action_taken = False

        # Clear character-specific aim
        old_aim_target_char = getattr(self.ndb, NDB_AIMING_AT, None)
        if old_aim_target_char:
            action_taken = True
            del self.ndb.aiming_at
            log_message_parts.append(f"stopped aiming at {old_aim_target_char.key}")
            
            if hasattr(old_aim_target_char, "ndb") and getattr(old_aim_target_char.ndb, NDB_AIMED_AT_BY, None) == self:
                del old_aim_target_char.ndb.aimed_at_by
                old_aim_target_char.msg(f"{self.get_display_name(old_aim_target_char)} is no longer aiming directly at you.")
            
            # Clear override_place and handle mutual showdown cleanup
            self._clear_aim_override_place_on_aim_clear(old_aim_target_char)
            
            stopped_aiming_message_parts.append(f"at {old_aim_target_char.get_display_name(self)}")

        # Clear directional aim
        old_aim_direction = getattr(self.ndb, NDB_AIMING_DIRECTION, None)
        if old_aim_direction:
            action_taken = True
            del self.ndb.aiming_direction
            log_message_parts.append(f"stopped aiming {old_aim_direction}")
            
            # Clear directional aim override_place
            self.override_place = ""
            
            stopped_aiming_message_parts.append(f"{old_aim_direction}")

        if action_taken:
            # Construct details of what was being aimed at for the player message
            aim_details_for_msg = ""
            if stopped_aiming_message_parts:
                # stopped_aiming_message_parts contains things like "at {target_name}" or "{direction}"
                # Example: " at YourTarget", " east", or " at YourTarget, east"
                aim_details_for_msg = f" {', '.join(stopped_aiming_message_parts)}"

            # Base player message
            player_msg_text = f"You stop aiming{aim_details_for_msg}"

            # Append the reason, but only if it's not the default "as you stop aiming"
            # (which is implicit when the player uses the 'stop aiming' command)
            if reason_for_clearing and reason_for_clearing != "as you stop aiming":
                player_msg_text += f" {reason_for_clearing.strip()}"
            
            player_msg_text += "." # Add a period at the end.
            self.msg(player_msg_text)

            # Construct log message (this part's logic for suffix remains the same)
            log_reason_suffix = ""
            if reason_for_clearing:
                log_reason_suffix = f" ({reason_for_clearing.strip()})" # Log always includes the reason clearly
            splattercast.msg(f"AIM_CLEAR: {self.key} {', '.join(log_message_parts)}{log_reason_suffix}.")
        
        return action_taken

    def _clear_aim_override_place_on_aim_clear(self, target):
        """
        Clear override_place for aiming when clearing aim state, handling mutual showdown cleanup.
        
        Args:
            target: The character that was being aimed at
        """
        # Check if they were in a mutual showdown
        if (hasattr(self, 'override_place') and hasattr(target, 'override_place') and
            self.override_place == "locked in a deadly showdown." and 
            target.override_place == "locked in a deadly showdown."):
            # They were in a showdown - clear aimer's place, check if target should revert to normal aiming
            self.override_place = ""
            
            # If target is still aiming at aimer, revert them to normal aiming
            target_still_aiming = getattr(target.ndb, NDB_AIMING_AT, None)
            if target_still_aiming == self:
                target.override_place = "aiming carefully at {aim_target}."
            else:
                # Target isn't aiming at anyone, clear their place too
                target.override_place = ""
