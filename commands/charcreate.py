"""
Character Creation System for Gelatinous Monster

This module handles both first-time character creation and respawn/flash cloning
after death. It uses Evennia's EvMenu system for the interactive interface.

Flow:
1. First Character: Name input → Sex selection → GRIM distribution (300 points)
2. Respawn: Choose from 3 random templates OR flash clone previous character
"""

from evennia import create_object
from evennia.utils.evmenu import EvMenu
from django.conf import settings
import functools
import random
import time
import re
from typing import Any, Callable, Optional

from typeclasses.accounts import decanting
from world import gametime
from world.insurance import envelope_line

from world.identity import (
    HEIGHTS,
    BUILDS,
    HAIR_COLORS,
    HAIR_STYLES,
)


# =============================================================================
# CUSTOM EV MENU CLASS
# =============================================================================

#: EvMenu's built-in single-letter commands, all off.
#:
#: These are CONSTRUCTOR arguments. Every chargen node used to pass
#: `"auto_help": False, "auto_look": False` inside its OPTION dicts — 42
#: keys across 21 dicts — and the option homogeniser reads exactly four
#: keys from an option dict (`key`, `desc`/`text`, `goto`, `exec`) and
#: silently discards the rest. So the flags did nothing, and the
#: defaults (all True) stood (#2551).
#:
#: `auto_quit` was not even among the keys being uselessly passed, so
#: `q` was never addressed at all. It closed the menu at every node —
#: including the final confirmation screen, which advertises exactly
#: [Y] and [N] — and `_charcreate_exit_callback` DISCONNECTS a session
#: with no sleeve yet, while `start_character_creation` resets
#: `charcreate_data` on reconnect. One keystroke threw away the name,
#: sex, height, build, hair and the whole 300-point G.R.I.M.
#: distribution.
#:
#: `look` and `help` were swallowed the same way: the aliases are
#: installed as menu-level commands that match BEFORE falling through
#: to a node's `_default`, so they could not be used as chargen input
#: either.
#:
#: Nothing is lost by turning them off. A player who genuinely wants to
#: abandon chargen can close the connection; every node either lists
#: its own options or takes free text, and unmatched input reaches the
#: node instead of a builtin.
_NO_MENU_BUILTINS = {
    "auto_quit": False,
    "auto_look": False,
    "auto_help": False,
}


class CharCreateEvMenu(EvMenu):
    """
    Custom EvMenu that suppresses automatic option display.
    
    The character creation menu includes option keys in the node text itself,
    so we don't want EvMenu to auto-display them again.
    """
    
    def options_formatter(self, optionlist):
        """
        Override to suppress automatic option display.
        
        Returns:
            str: Empty string to prevent option display.
        """
        return ""

    def msg(self, txt: str) -> None:
        """
        Everything the menu says goes to every connection of the account
        (#3988).

        EvMenu's own `msg` answers one connection: the one that typed
        last. An account's connections share this menu as they share a
        character, and a line typed into any of them is an answer to it,
        so each of them is shown what it led to. A screen is laid out
        once, for the connection that typed (`node_formatter` reads that
        one's width), and sent as it is to the others.

        Owner, 2026-12-31, shown two windows on one character that
        dies, with the recommendation that both show the death notice
        and the respawn menu and that an answer typed in either shows in
        both: "You may."
        """
        self.caller.msg(text=(txt, {"type": "menu"}))

    def parse_input(self, raw_string: str) -> None:
        """
        Everything typed into the menu comes through here. Before a line
        is acted on, the menu is made current.

        If the account already has its living sleeve (it was made on the
        website while this menu sat open), no step has anything left to
        ask. The line is not taken: the menu says so, closes, and wakes
        them in the sleeve (#3986).

        If a sleeve of this account was archived after the menu opened,
        the line was chosen from a screen about an earlier body. It is
        not taken. Every connection on the account is told so and shown
        the respawn choice for the sleeve now on record (#3982).
        """
        if ended_because_the_sleeve_exists(self):
            return
        if _turned_to_the_latest_archive(self, tell=True):
            return
        super().parse_input(raw_string)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def generate_random_template():
    """
    Generate a random character template with 300 GRIM points distributed.
    
    Returns:
        dict: Template with 'grit', 'resonance', 'intellect', 'motorics', 
              'first_name', 'last_name'
    """
    from world.namebank import (
        FIRST_NAMES_FEMALE, FIRST_NAMES_MALE, draw_free_name,
    )
    
    # Randomly pick gender for name selection and character sex
    sex_choices = ['male', 'female', 'ambiguous']
    sex = random.choice(sex_choices)
    
    # Use gendered names for male/female, random choice for ambiguous
    if sex == 'ambiguous':
        use_male = random.choice([True, False])
    else:
        use_male = (sex == 'male')
    
    # A sleeve is never offered under a name somebody already goes by,
    # player or NPC (`draw_free_name`). If every draw were taken the
    # last one stands, and the decant refuses it when another sleeve is
    # stored under that key.
    first_name, last_name = draw_free_name(
        FIRST_NAMES_MALE if use_male else FIRST_NAMES_FEMALE
    )

    # Generate GRIM distribution totaling 300 points
    # Use weighted random distribution to create varied but viable templates
    points_left = 300
    stats = []
    
    # Assign 3 stats randomly, then give remainder to 4th
    for i in range(3):
        # Each stat gets between 25-100 points (avoid extremes)
        min_points = max(25, points_left - (150 * (3 - i)))  # Ensure enough left
        max_points = min(100, points_left - (25 * (3 - i)))  # Ensure minimum for others
        
        if max_points > min_points:
            points = random.randint(min_points, max_points)
        else:
            points = min_points
            
        stats.append(points)
        points_left -= points
    
    # Give remainder to 4th stat (clamped to max 150)
    stats.append(min(150, points_left))
    
    # Shuffle so variance isn't predictable by position
    random.shuffle(stats)
    
    # Generate random identity attributes
    height = random.choice(HEIGHTS)
    build = random.choice(BUILDS)
    # ~15% chance of bald; otherwise random color and style
    if random.random() < 0.15:
        hair_color = None
        hair_style = None
    else:
        hair_color = random.choice(HAIR_COLORS)
        hair_style = random.choice(HAIR_STYLES)
    
    return {
        'first_name': first_name,
        'last_name': last_name,
        'name': f"{first_name} {last_name}",  # Full name for display
        'sex': sex,
        'grit': stats[0],
        'resonance': stats[1],
        'intellect': stats[2],
        'motorics': stats[3],
        'height': height,
        'build': build,
        'hair_color': hair_color,
        'hair_style': hair_style,
    }


def build_name_from_death_count(base_name, death_count):
    """
    Build character display name with Roman numeral based on death_count.

    The death_count is the source of truth — set to 1 at character
    creation and incremented at death (at_death()). Every sleeve renders
    with a Roman numeral so the first sleeve is "<name> I", the second
    is "<name> II", etc.

    - death_count = 1 → "<name> I"   (original sleeve)
    - death_count = 2 → "<name> II"  (first clone)
    - death_count = 3 → "<name> III" (second clone)

    Examples:
        ("Brock", 1)  → "Brock I"
        ("Brock", 2)  → "Brock II"
        ("Marcus", 10) → "Marcus X"

    Args:
        base_name (str): Character base name (may include old Roman
            numeral, which will be stripped).
        death_count (int | None): Current death_count value. ``None`` or
            values < 1 fall back to 1 (defensive — covers legacy
            characters that pre-date the default flip).

    Returns:
        str: Name with appropriate Roman numeral suffix.
    """
    # Strip an existing generation numeral from base_name -- STRICTLY.
    # The suffix we ourselves append is always canonical uppercase
    # (`int_to_roman`), so that is all we recognise. A case-insensitive
    # match read every surname spelled with only I/V/X/L/C/D/M as a numeral
    # and ate it: "Mary Dix" decanted as "Mary I" (#3359).
    base_name, _ = split_roman_suffix(base_name)

    # Defensive fallback for None / pre-fix legacy values.
    if death_count is None or death_count < 1:
        death_count = 1

    roman = int_to_roman(death_count)
    return f"{base_name} {roman}"


def int_to_roman(num):
    """Convert integer to Roman numeral."""
    values = [
        (1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
        (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
        (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')
    ]
    
    result = ''
    for value, numeral in values:
        count = num // value
        if count:
            result += numeral * count
            num -= value * count
    return result


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def roman_value(token):
    """
    Return the integer value of a canonical Roman numeral, else None.

    Strict on purpose. Our generation suffixes are always the uppercase
    canonical form `int_to_roman` emits, so anything else is a NAME:
    "Dix", "Mill", "Mix" (any lowercase), "IIII" (not canonical). Requires
    uppercase, Roman letters only, and ``int_to_roman(value) == token``.
    """
    if not token or not token.isupper() or any(c not in _ROMAN_VALUES for c in token):
        return None
    total = prev = 0
    for char in reversed(token):
        value = _ROMAN_VALUES[char]
        total = total - value if value < prev else total + value
        prev = max(prev, value)
    return total if total and int_to_roman(total) == token else None


def split_roman_suffix(name):
    """
    Split "Brock III" into ("Brock", 3); a name with no canonical numeral
    suffix comes back as (name, None). Whitespace before the token is
    required (so "Drivel" keeps its L) and the token must satisfy
    `roman_value` (so "Mary Dix" keeps its Dix).
    """
    name = (name or "").strip()
    base, sep, last = name.rpartition(" ")
    if not sep:
        return name, None
    value = roman_value(last)
    if value is None:
        return name, None
    return base.strip(), value


def validate_name(name):
    """
    Validate a character name.
    
    Rules:
    - 2-30 characters
    - Letters, spaces, hyphens, apostrophes only
    - Cannot start/end with space or punctuation
    - No profanity (basic filter)
    
    Args:
        name (str): Name to validate
        
    Returns:
        tuple: (is_valid: bool, error_message: str or None)
    """
    name = name.strip()
    
    if len(name) < 2:
        return (False, "Name must be at least 2 characters long.")
    
    if len(name) > 30:
        return (False, "Name must be 30 characters or less.")
    
    # Check allowed characters
    if not re.match(r"^[a-zA-Z][a-zA-Z\s\-']*[a-zA-Z]$", name):
        return (False, "Name can only contain letters, spaces, hyphens, and apostrophes.")
    
    # Basic profanity filter (expandable)
    profanity_list = ['fuck', 'shit', 'damn', 'bitch', 'ass', 'cunt', 'dick', 'cock', 'pussy']
    name_lower = name.lower()
    for word in profanity_list:
        if word in name_lower:
            return (False, "That name is not allowed.")
    
    if name_is_taken(name):
        return (False, "That name is already taken.")

    return (True, None)


def name_is_taken(name: str) -> bool:
    """
    True when somebody already goes by this first and last name.

    Names stay unique (owner, 2026-11-29, #3950), and an NPC's name is
    taken like a player's (owner, 2026-11-29, #3952).

    Asked of every object by key and decided by class. `Character.objects`
    cannot answer it: its `filter` looks at the one typeclass, which
    leaves out `LLMNpc`, and its `filter_family` knows only the
    subclasses this process has imported so far.

    Compared against the name AS STORED (#2550). A player's sleeve is
    never stored under a bare "First Last": `build_name_from_death_count`
    appends a Roman numeral, so the first one is keyed "First Last I".
    The comparison is therefore on the BASE name, using the same strict
    split `build_name_from_death_count` strips with, so "First Last" is
    taken whether the existing sleeve is I, II or XIV. An NPC is keyed
    without a numeral and is matched as written. A prefix query narrows
    the scan; the numeral test is what decides.

    Args:
        name: "First Last", without a numeral.

    Returns:
        Whether a character, player's or NPC, holds the name.
    """
    from evennia.objects.models import ObjectDB
    from typeclasses.characters import Character
    name = name.strip()
    wanted = name.lower()
    for other in ObjectDB.objects.filter(db_key__iexact=name):
        if isinstance(other, Character):
            return True
    for other in ObjectDB.objects.filter(db_key__istartswith=f"{name} "):
        if not isinstance(other, Character):
            continue
        base, value = split_roman_suffix(other.db_key)
        if value is not None and base.lower() == wanted:
            return True
    return False


def validate_grim_distribution(grit, resonance, intellect, motorics):
    """
    Validate GRIM stat distribution.
    
    Rules:
    - All stats between 1 and 150
    - Total equals 300
    
    Args:
        grit, resonance, intellect, motorics (int): Stat values
        
    Returns:
        tuple: (is_valid: bool, error_message: str or None)
    """
    stats = [grit, resonance, intellect, motorics]
    
    # Check range
    for stat in stats:
        if stat < 1:
            return (False, "All stats must be at least 1.")
        if stat > 150:
            return (False, "No stat can exceed 150.")
    
    # Check total
    total = sum(stats)
    if total != 300:
        return (False, f"Stats must total 300 (current total: {total}).")
    
    return (True, None)


def discard_unfinished_sleeve(account, char):
    """
    Remove a body whose creation did not finish. Returns whether it is
    gone.

    A new body counts as a living sleeve from the moment it exists, so one
    left behind by a failed decant would use up the account's slot and
    stand in the way of the next attempt.

    Never raises (#4014). It is called while another failure is being
    handled, and a failure raised from here would take that one's place:
    the caller would report the wrong thing, and what it does next to
    undo the rest would be skipped (`create_flash_clone` puts the policy
    back after this). A removal that fails is logged. What is left then
    depends on how far it got: the body may be off the account's list
    and still exist, in the staging room, holding its name.
    """
    try:
        account.characters.remove(char)
    except Exception:  # noqa: BLE001 — the delete below is what matters
        pass
    from evennia.utils import logger
    try:
        char.delete()
    except Exception:  # noqa: BLE001 — see above
        logger.log_trace(
            f"An unfinished body (#{char.id}) of account #{account.id} "
            f"could not be removed (#4014).")
    else:
        if char.pk:
            # Evennia's `delete` refuses without raising when the
            # body's own hook says no. None does today.
            logger.log_err(
                f"An unfinished body (#{char.id}) of account "
                f"#{account.id} was not removed: it refused (#4014).")
    return not char.pk


def create_character_from_template(account, template, sex="ambiguous"):
    """
    Create a character from a template (for respawn).

    A failure leaves nothing behind: a body that did not finish is
    removed before the error is raised.

    Args:
        account: Account object
        template (dict): Template with name and GRIM stats
        sex (str): Biological sex

    Returns:
        Character: New character object
    """
    from typeclasses.characters import Character

    # Get spawn location
    start_location = get_start_location()

    # Create full name with Roman numeral suffix (first sleeve → "I").
    # death_count defaults to 1 via AttributeProperty; pass it explicitly
    # because the attribute isn't readable until after create_character.
    full_name = build_name_from_death_count(
        f"{template['first_name']} {template['last_name']}", 1
    )

    char = None
    try:
        # Use Evennia's proper character creation method
        char, errors = account.create_character(
            key=full_name,
            location=start_location,
            home=start_location,
            typeclass="typeclasses.characters.Character"
        )

        if errors:
            # Handle creation errors
            raise Exception(f"Character creation failed: {errors}")

        # Set GRIM stats
        char.grit = template['grit']
        char.resonance = template['resonance']
        char.intellect = template['intellect']
        char.motorics = template['motorics']

        # Set sex
        char.sex = sex

        # The manifest assigned everyone a berth, a department and a rating
        # before the gateway died. It never stood up, nobody has used it in
        # sixty-one years, and it is still the truest record of who this
        # person was — so the envelope prints it (#3033).
        from world.manifest import ensure_manifest
        ensure_manifest(char)

        # Set identity attributes from template
        char.height = template.get('height')
        char.build = template.get('build')
        char.hair_color = template.get('hair_color')
        char.hair_style = template.get('hair_style')
        # sdesc_keyword defaults via get_sdesc() based on gender

        # Set defaults
        # death_count starts at 1 via AttributeProperty in Character class
        char.unarchive_character()   # attribute + sleeve-tag index in sync

        # One-shot: the first puppet plays the decant scene to the room
        # (at_post_puppet consumes this). Covers web-created characters too,
        # whose first puppet happens at first login.
        char.db.decant_announce_pending = True
    except Exception:
        if char is not None:
            discard_unfinished_sleeve(account, char)
        raise

    return char


def flash_clone_death_count(old_character):
    """The generation counter a flash clone of `old_character` inherits.

    Already incremented on the old sleeve at death; the clone carries it
    forward so its name numeral and its own death_count agree.
    """
    return old_character.death_count if old_character.death_count is not None else 1


def flash_clone_name(old_character):
    """
    The name a flash clone of `old_character` will be decanted under.

    `archive_character` bumps death_count BEFORE the respawn menu renders,
    so the incoming name is computable at render time. Both respawn doors
    label the flash-clone option with THIS, not with the outgoing key --
    a card reading "Jorge Jackson I" that delivers "Jorge Jackson II" told
    the player the wrong identity (#3364). `create_flash_clone` uses the
    same function, so label and result cannot drift apart.
    """
    return build_name_from_death_count(old_character.key,
                                      flash_clone_death_count(old_character))


def create_flash_clone(account, old_character):
    """
    Create a flash clone from a dead character.
    Inherits: GRIM stats, longdesc, desc, sex, skintone
    Name: Built from base name + Roman numeral based on old_character's death_count
    
    Note: death_count is incremented on the OLD character at death (at_death()).
    The Roman numeral in the name reflects this death_count value.
    The NEW clone starts with default death_count=1 from AttributeProperty.
    
    Args:
        account: Account object
        old_character: Dead character to clone from
        
    Returns:
        Character: New cloned character
    """
    from typeclasses.characters import Character
    
    # Get spawn location
    start_location = get_start_location()
    
    # Get old character's death_count (already incremented at death)
    # Use AttributeProperty directly to access the correct categorized attribute
    new_name = flash_clone_name(old_character)  # same expression the menu label shows (#3364)
    
    # NOTE: We do NOT remove old_character from account.characters here.
    # check_available_slots() excludes archived characters from the count,
    # so the slot check passes with the archived char still in the list.
    # Keeping it ensures archived characters appear on the manage sleeves page.
    
    # THE GATE (#3667, Slice C). A return is paid by the dead body's own
    # policy or it does not happen. The doors asked `flash_clone_refusal`
    # before offering the card; it is asked again here because the web
    # POST and the telnet menu can both reach this function, and only the
    # atomic take below decides who gets the body. "Still dying" is
    # a build-time check only: at a live death the menu's first render
    # happens while the progression script is still attached.
    from world.insurance import (NO_POLICY, STILL_DYING, PolicyRefused,
                                 flash_clone_refusal, renew_perpetual,
                                 restore_policy, take_policy)
    refusal = flash_clone_refusal(old_character)
    if refusal:
        raise PolicyRefused(refusal)
    if old_character.scripts.get("death_progression"):
        raise PolicyRefused(STILL_DYING)
    record = take_policy(old_character.sleeve_uid, old_character.id)
    if record is None:
        raise PolicyRefused(NO_POLICY)          # lost the race to another door

    # Everything below is a sequence of steps with one undo: a fresh body
    # that never finished is removed and the record goes back on file.
    char = None
    try:
        # Use Evennia's proper character creation method
        char, errors = account.create_character(
            key=new_name,
            location=start_location,
            home=start_location,
            typeclass="typeclasses.characters.Character"
        )
    
        if errors:
            # Handle creation errors
            raise Exception(f"Flash clone creation failed: {errors}")
    
        # INHERIT: GRIM stats (with fallback defaults)
        char.grit = old_character.grit if old_character.grit is not None else 1
        char.resonance = old_character.resonance if old_character.resonance is not None else 1
        char.intellect = old_character.intellect if old_character.intellect is not None else 1
        char.motorics = old_character.motorics if old_character.motorics is not None else 1
    
        # INHERIT: Appearance
        char.db.desc = old_character.db.desc
        if old_character.longdesc:
            char.longdesc = dict(old_character.longdesc)  # Copy dictionary
    
        # INHERIT: Biology
        char.sex = old_character.sex
        if old_character.db.skintone is not None:
            char.db.skintone = old_character.db.skintone

        # INHERIT: SPECIES. The body you get back is the body you had.
        #
        # Without this a bioroid came back mechanically HUMAN while keeping
        # every bioroid longdesc: the description, the sdesc keyword and the
        # synthetic skintone all survived death and the species did not.
        # Cobalt blood turned crimson, the wetcore became a brain, ×1.25
        # durability and infection immunity quietly vanished, and the corpse
        # would rot instead of going inert. Nothing surfaced the
        # contradiction until somebody opened them up and found a liver
        # where the filter gland should be.
        #
        # The medical state is REBUILT rather than copied, because the clone
        # was created — and its organs seeded — before we knew its species.
        # Longdescs are inherited above and deliberately NOT re-seeded from
        # species defaults here: that is authored text, not anatomy.
        old_species = old_character.db.species
        if old_species and old_species != char.db.species:
            from world.medical.core import MedicalState
            char.db.species = old_species
            char._medical_state = MedicalState(char)
            char.db.medical_state = char._medical_state.to_dict()
    
        # INHERIT: Physical identity — same body means same sleeve_uid
        if old_character.sleeve_uid is not None:
            char.sleeve_uid = old_character.sleeve_uid
        # Inherit identity attributes (same physical body)
        if old_character.height is not None:
            char.height = old_character.height
        if old_character.build is not None:
            char.build = old_character.build
        if old_character.hair_color is not None:
            char.hair_color = old_character.hair_color
        if old_character.hair_style is not None:
            char.hair_style = old_character.hair_style
        if old_character.sdesc_keyword is not None:
            char.sdesc_keyword = old_character.sdesc_keyword
        # INHERIT: who they knew, as of their last backup (#2188).
        # Restored through `world.imprint`, the same function an NPC
        # resleeve uses, so players and the cast can never drift into
        # different rules about what survives a death. The gap still
        # applies: the stranger met in the alley an hour before you died
        # never made the backup — and may be why you died.
        #
        # The imprint is stamped onto the body at death. Falling back to a
        # live capture covers anyone who predates it, so no incarnation
        # wakes emptier than it should.
        try:
            from world import imprint as imprint_mod
            snap = old_character.db.imprint or imprint_mod.capture(old_character)
            imprint_mod.restore(char, snap)
        except Exception:  # noqa: BLE001 — a blank brain beats a failed decant
            pass
    
        # INHERIT: death_count from old character
        # The old character's death_count was already incremented at death (at_death())
        # The new clone inherits this value to continue the progression
        # Use AttributeProperty directly, not db.death_count
        char.death_count = flash_clone_death_count(old_character)
    
        # Link to previous incarnation
        char.db.previous_clone_dbref = old_character.dbref
    
        # Stack ID (consciousness identifier)
        # A designation is a SERVICE RECORD -- resleeving does not issue you
        # a new one, so the clone carries the dead body's (#3033). Without
        # `inherit_from` one player's thirty-three sleeves would read as
        # thirty-three different careers.
        from world.manifest import ensure_manifest
        ensure_manifest(char, inherit_from=old_character)

        old_stack_id = old_character.db.stack_id
        if old_stack_id is not None:
            char.db.stack_id = old_stack_id
        else:
            # Create new stack ID if old char didn't have one
            import uuid
            char.db.stack_id = str(uuid.uuid4())
        char.db.decant_announce_pending = True
    
        # Reset state
        char.unarchive_character()   # attribute + sleeve-tag index in sync
        char.db.current_sleeve_birth = time.time()

        # The return is verified before the record is settled: a body that
        # is archived, dead or wearing another uid is not the one paid for.
        if char.is_archived or char.is_dead() or char.sleeve_uid != record["uid"]:
            raise RuntimeError("flash clone did not verify")

        # An ordinary record is spent by this return; a standing one is
        # re-issued in the new body's name, so the next death is covered
        # too. Inside the undo: if the re-issue itself fails, the caller
        # is told no clone was made, and that has to be true (#3932).
        renew_perpetual(record, char)
    except Exception:
        if char is not None:
            discard_unfinished_sleeve(account, char)
        restore_policy(record)
        raise

    return char


def get_start_location():
    """
    Get the staging location where characters are initially created.
    
    Characters are created in Limbo (#2) as a safe staging area,
    then teleported to the spawn location on creation completion.
    
    Returns:
        Room: Limbo (#2) or None as last resort
    """
    from evennia import search_object
    
    try:
        return search_object("#2")[0]
    except (IndexError, AttributeError):
        return None


def get_spawn_location():
    """
    Get the in-game spawn location where characters appear after creation.
    
    Uses START_LOCATION from settings (e.g. "#1989" for Thawn-Harrison
    Cryogenics). Falls back to Limbo (#2) if not configured or not found.
    
    Returns:
        Room: Spawn location object
    """
    from evennia.objects.models import ObjectDB
    
    start_location_setting = getattr(settings, 'START_LOCATION', None)
    if start_location_setting:
        spawn = ObjectDB.objects.get_id(start_location_setting)
        if spawn:
            return spawn
    
    # Fallback to Limbo (#2)
    from evennia import search_object
    try:
        return search_object("#2")[0]
    except (IndexError, AttributeError):
        return None


# =============================================================================
# MAIN ENTRY POINT
# =============================================================================

def _charcreate_exit_callback(caller, menu):
    """
    Called when the character creation menu exits.
    Only disconnects if character creation was NOT completed.
    """
    # Check if they have any ACTIVE (non-archived) characters (tag-indexed)
    active_characters = caller.active_sleeves
    
    if active_characters:
        # They completed creation - just close menu, don't disconnect
        return
    
    # No active characters - the menu was abandoned. Disconnect the session
    # that was RUNNING this menu so it restarts creation on reconnect — but
    # only if that session is still alive. When a connection drops mid-menu,
    # the stale menu is closed by EvMenu.__init__ at the NEXT login; kicking
    # the account's current (fresh) session there would boot every reconnect
    # in an endless "decantation incomplete" loop until a server reload.
    menu_session = getattr(menu, "_session", None)
    if menu_session and menu_session in caller.sessions.all():
        menu_session.sessionhandler.disconnect(
            menu_session,
            reason="|ySleeve decantation incomplete. Please reconnect to try again.|n")


def one_decant_at_a_time(step: Callable) -> Callable:
    """
    Run a menu step that decants under the account's decant lock (#4002).

    Such a step asks whether the account has its sleeve already
    (`_has_its_sleeve_already`) and then builds one. The menu runs on
    the game's own thread and the website on threads beside it, so a
    submit on the website could land between the question and the build,
    and each door made a sleeve. Under the lock the step waits for a
    submit that is in progress and then finds its sleeve there; a submit
    that arrives during the step waits for the step. See `decanting` in
    typeclasses/accounts.py, which also says how long the wait may be.

    The menu's way out for an account that has its sleeve already is
    under the lock too (#4006): `already_decanted` is one of these
    steps, and `ended_because_the_sleeve_exists` and the respawn pick
    (`_respawn_process_choice`) ask under it.

    The step keeps its name, which is how the menu finds it.
    """
    @functools.wraps(step)
    def under_the_lock(caller, raw_string, **kwargs):
        with decanting(caller):
            return step(caller, raw_string, **kwargs)
    return under_the_lock


def _has_its_sleeve_already(caller):
    """
    True when the account has a living sleeve and no decant left to make.

    The menus start only for an account with no living sleeve, but they
    are not the only door: the website can finish a first character or a
    respawn while a telnet menu is still open. From then on the account
    has its living sleeve, and either is owed no respawn (the website
    closed it out) or has no free slot.

    The website asks the same thing in the same terms before it acts on
    a card (`CharacterCreateView.handle_respawn_submission`), so the two
    doors give one answer to one state.

    Staff are answered like anybody else. Owner, 2026-12-23 (#3971),
    shown a staff account that finishes its respawn on the website and
    then picks a sleeve in the menu still open: the menu treats staff
    the same as everyone. The slot limit does not apply to staff, so
    until then this was never true for them and the menu made a second
    sleeve. One staff case still decants, here as on the website: a
    respawn that is owed while the account holds another living sleeve.
    (A death is owed to the account that OWNS the body, so staff who had
    a body of another account's die under them are owed nothing and, with
    a sleeve of their own, are woken in it.)
    """
    if not caller.active_sleeves:
        return False
    return not caller.respawn_owed() or bool(caller.check_available_slots())


def _menu_session(caller):
    """
    The session that last answered this account's menu.

    EvMenu notes the session behind each line of input on the menu
    (`CmdEvMenuNode`), so with two connections on one account this is the
    one that typed. Falls back to the account's first session, and to
    None when nobody is connected. The menu's text goes to every
    connection whichever this is (`CharCreateEvMenu.msg`); this one is
    the first to wake (`_wake_in`) and the one a screen is laid out for.
    """
    connected = caller.sessions.all()
    session = getattr(caller.ndb._evmenu, "_session", None)
    if session is not None and session in connected:
        return session
    return connected[0] if connected else None


#: Said to a connection that a waking left out of the sleeve because
#: the waking raised: by the closing step when its own try fails
#: (`already_decanted`), to one of the others that did not wake beside
#: the connection that typed (`_wake_in`, #4004), and to one that a
#: restart's placing could not wake (`place_connections_after_a_restart`,
#: #4012). Not said of a waking Evennia refuses by message: it has said
#: why, and reconnecting would be refused the same way.
MSG_RECONNECT_TO_WAKE = "|yReconnect to wake in it.|n"


def _wake_in(caller: Any, char: Any) -> None:
    """
    Wake the account's connections in *char*, the sleeve its menu ends
    in: the connection that answered the menu first, then every other
    connection that is in no body (#3988).

    Owner, 2026-12-31, shown two windows at the character menu, with the
    recommendation that both wake in the new sleeve: "You may." Before
    that only the one that typed was woken (#3958; owner, 2026-11-29, to
    the recommendation that the sleeve wakes in the window they typed in
    and not in the account's first: "You may."). It still wakes first.

    Who is where is asked the way Evennia asks it (`get_puppet`):

    - A connection already in *char* is not woken again. Evennia answers
      that with "You are already puppeting this object." (#3986). It got
      there by logging in beside a connection that kept the menu open.
    - The connection that typed is woken even from another body, as it
      was before: Evennia takes it out of that one. Only staff can hold
      a second living sleeve.
    - Any other connection that is in a body is left in that body. It
      was not left out of the menu: the menu sits on the account, so
      until it ends that connection reads its screens too and its lines
      are answered by it.

    The second connection to wake joins the first the way a second login
    joins a character in play: Evennia tells both that the sleeve is
    shared, and `at_post_puppet` shows the room to the one that joins
    (#3996).

    The others follow the one that typed. A failure in waking it is
    raised before any of them is tried, as it was when it was the only
    one woken. A refusal Evennia makes by message ("You don't have
    permission to puppet ...") is said once, and nobody else is tried.

    One of the others failing to wake stops nothing. The decant is done
    and is not reported as failed; the failure is noted for staff, and
    that connection is left as Evennia left it:

    - not in the sleeve. It is told to reconnect
      (`MSG_RECONNECT_TO_WAKE`, #4004). A login wakes an account in its
      living sleeve, and with several (staff) in the one it played last,
      which is this sleeve once the connection that typed has woken in
      it (#4005). If whatever failed the waking lasts, the login fails
      the same way;
    - or in the sleeve, possibly without its look at the room, when it
      was the hook after the waking that failed. It is told nothing.

    What that connection has read by then: the decant's banner, and as
    a rule Evennia's "Sharing NAME with another of your sessions.",
    which `puppet_object` sends before the steps that can fail. The
    connections in the sleeve have read "NAME is now shared from another
    of your sessions." for it. Those two lines are Evennia's and are not
    taken back.

    Owner, 2026-12-31, shown four cases with a recommendation for each.
    The fourth: a player has two windows at the character menu, the
    second fails to wake at the end, and it is told nothing;
    recommended, that it is told to reconnect. His answer to the four:
    "Your recommmendation is fine but situation 3 should never occur,
    no?" (Situation 3 was an account with two living sleeves, #4005.)

    Not covered:

    - the line can be said twice to one connection. If a later step of
      the same decant fails after this returns, the closing step
      (`already_decanted`) tries again every connection that is in no
      body; one that fails again is told again, and one that wakes was
      told to reconnect first. It takes two separate failures;
    - a connection Evennia refuses by message, with nothing raised, is
      told nothing more. The one way found to that, once the connection
      that typed has woken, is the sleeve being archived from the
      website while the others are woken; reconnecting would not wake
      it then.
    """
    typed = _menu_session(caller)
    if typed is None:
        return
    if caller.get_puppet(typed) != char:
        caller.puppet_object(typed, char)
        if caller.get_puppet(typed) != char:
            return
    # By identity: sessions compare equal by address, and two windows
    # from one place are two connections.
    for session in caller.sessions.all():
        if session is not typed and caller.get_puppet(session) is None:
            try:
                caller.puppet_object(session, char)
            except Exception as e:  # noqa: BLE001 — must not stop the others
                from world.combat.debug import get_splattercast
                get_splattercast().msg(
                    f"CHARCREATE_PUPPET_ERROR: {char.key}: {e}")
                if caller.get_puppet(session) != char:
                    caller.msg(MSG_RECONNECT_TO_WAKE, session=session)


@one_decant_at_a_time
def already_decanted(caller, raw_string, **kwargs):
    """
    End the menu for an account that already has its living sleeve, and
    wake them in it.

    Under the account's decant lock (#4006): the sleeve may have been
    found on the account's list while the website was still building
    it. This step waits for the page to finish, and then reads the
    account's sleeves for itself.

    Owner, 2026-11-29 (#3932), asked about a player who finishes a respawn
    on the website and then picks a sleeve in the telnet menu that is
    still open: the menu tells them they already have a new body, closes,
    and puts them in it. The first-character menu does the same.

    Also where a decant ends when the sleeve was made and a later step
    failed: the sleeve is theirs, so the choice is not offered again.

    Returns None on purpose. A node with no options closes the menu, and
    with a living sleeve on the account `_charcreate_exit_callback`
    leaves the session connected.

    Every connection that is at the menu is woken in the sleeve
    (`_wake_in`). With several living sleeves, which staff may hold, it
    is the newest (`Account.newest_sleeve`, #4005): the one that was
    decanted, at the website while this menu sat open or by the step
    that has just failed. It is not the one a login would pick, the
    sleeve played last: staff whose other sleeve was played last would
    be told that one "has already been decanted" for them and put in
    it, and the new sleeve would go unmentioned. Once woken here, the
    new sleeve is the one played last.

    With no living sleeve at all (it was archived in the moment since
    the question was asked; or the question was asked without the lock,
    after a wait for it ran out, of a body whose build then failed)
    this step says nothing, and the pointer to
    the dead sleeve is kept. The menu's own notes are cleared and the
    menu closes, which disconnects the connection that typed with
    "Sleeve decantation incomplete", as an abandoned menu does
    (`_charcreate_exit_callback`). The next login opens the menu again.
    """
    char = caller.newest_sleeve(caller.active_sleeves)
    _cleanup_charcreate_ndb(caller)
    if char is None:
        return None
    # With a living sleeve there is nothing left to respawn from, as after
    # any finished respawn. The next death sets it again.
    caller.db.last_character = None

    caller.msg(f"|yA sleeve has already been decanted for you: |c{char.key}|y. "
               f"Transferring consciousness.|n")
    try:
        _wake_in(caller, char)
    except Exception as e:  # noqa: BLE001 — they keep the sleeve either way
        # Said to each connection it is true of: one that is not in the
        # sleeve. Another may be playing it already (#3986), and the one
        # that typed is in it when the failure came after its waking.
        left_out = [s for s in caller.sessions.all()
                    if caller.get_puppet(s) != char]
        if left_out:
            caller.msg(MSG_RECONNECT_TO_WAKE, session=left_out)
        from world.combat.debug import get_splattercast
        get_splattercast().msg(f"CHARCREATE_PUPPET_ERROR: {char.key}: {e}")
    return None


def ended_because_the_sleeve_exists(menu: Any, arriving: Any = None) -> bool:
    """
    End an open character menu for an account that already has its living
    sleeve and no decant left to make (`_has_its_sleeve_already`). Returns
    whether the menu was ended. False, having changed nothing, for any
    other account and for a menu that is not the character menu.

    A login opens the menu only for an account with no living sleeve, and
    the website can make that sleeve while the menu sits open. From then
    on no step of it has anything left to ask, whichever step is on show,
    so it goes to `already_decanted`: the account is told, the menu
    closes, and they are woken in the sleeve (#3986).

    Asked in two places:

    - a line typed (`CharCreateEvMenu.parse_input`). The line is not taken
      as an answer to the step on show. The menu already notes who typed,
      and that connection is the first woken (`_wake_in`).
    - a player who logs in alone with the menu still attached to the
      account (`Account.at_post_login`): nothing closes the character
      menu when its connection drops. *arriving* is their connection;
      the menu is pointed at it, as `at_post_login` does before
      `show_menu_again`. Ended there, nothing they type is lost to it.

    The steps that decant ask `_has_its_sleeve_already` again for
    themselves: the website runs on its own thread, and a sleeve can be
    made between a line typed and the step it leads to.
    """
    if not isinstance(menu, CharCreateEvMenu):
        return False
    # Asked and acted on under the account's decant lock (#4006). A body
    # is on the account's list from the moment the website has made it,
    # while the page is still building it: asked then, the answer was
    # "it has its sleeve" and the player was woken in a body the page
    # went on to take off the grid, or to remove when its build failed.
    # Under the lock the question waits for the page, and is answered
    # about what the page left.
    with decanting(menu.caller):
        if not _has_its_sleeve_already(menu.caller):
            return False
        if arriving is not None:
            menu._session = arriving
        menu.goto("already_decanted", "")
    # EvMenu reports some faults in a step and carries on with the menu
    # still open. Then it was not ended, and the caller goes on as it
    # would have without this: the login puppets, the line is passed on.
    return menu.caller.ndb._evmenu is not menu


#: Said when a line typed in a menu was chosen from a screen about an
#: earlier body than the sleeve now on record (#3982).
MSG_CHOICES_UPDATED = (
    "|yYour sleeve records changed while this menu was open. "
    "These are your choices now.|n")


def _set_menu_context(account: Any, is_respawn: bool, old_character: Any) -> None:
    """
    Note on the account what its menu is for, and when it was opened: a
    first character, or a respawn from *old_character*. Nothing typed or
    rolled so far is kept.
    """
    account.ndb.charcreate_is_respawn = is_respawn
    account.ndb.charcreate_old_character = old_character
    account.ndb.charcreate_data = {}
    account.ndb.charcreate_opened_at = time.time()


def _archived_since_the_menu_opened(caller: Any) -> Optional[Any]:
    """
    The sleeve this account's respawn is owed for, when it is not the one
    the open menu was opened for and was archived after the menu opened.
    None while the menu is current.

    A menu is opened for one body (none, for a first character) and notes
    it in `ndb.charcreate_old_character`. Nothing closes the character
    menu when its connection drops (it sits on the account), and the
    website is a second door, so an account can
    pick a sleeve on the website and have that sleeve archived in turn
    while a menu sits open (#3982). An archive names itself on the account
    that owns the sleeve (`archive_character` sets `last_character`) and
    dates itself (`archived_date`).

    Never changes the pointer. None for an empty pointer, for one that
    names a sleeve that is not archived, and for a sleeve archived before
    the menu opened: the menu carries on as it was opened. None too for
    an account that already has its living sleeve and no decant left to
    make (`_has_its_sleeve_already`): `ended_because_the_sleeve_exists`
    answers that, and is asked first.

    The two times are the wall clock's. A sleeve archived in the same
    instant the menu opened counts as archived since. One with no date
    yet does not: an archive writes its date after the flag that marks
    the sleeve archived, and the website's shelve runs on its own thread,
    so a line typed between the two is acted on as the menu stood.
    """
    opened_at = caller.ndb.charcreate_opened_at
    if opened_at is None or not caller.respawn_owed():
        return None
    owed = caller.db.last_character     # may have been cleared since the line above
    if owed is None or owed == caller.ndb.charcreate_old_character:
        return None
    if (owed.db.archived_date or 0) < opened_at:
        return None
    if _has_its_sleeve_already(caller):
        return None
    return owed


def _turned_to_the_latest_archive(menu: Any, tell: bool) -> bool:
    """
    Make an open menu the respawn menu for a sleeve archived since it
    opened, and show it from the start. Returns False when the menu was
    current: nothing was changed or shown. Returns True when it was
    behind, and a line typed into it must not be taken.

    The new choice is shown to every connection on the account, as
    every screen of the menu is (`CharCreateEvMenu.msg`), with
    `MSG_CHOICES_UPDATED` above it when *tell*. After this each of them
    is looking at the choice it can actually make.

    If the new choice is not built (its node raised, or EvMenu reported
    a fault in it and carried on), nothing is said about a change, and
    the menu's notes are put back as they were, so that it still reads
    as behind.

    The menu object stays. In a window that was left sitting, a new menu
    would close this one, and closing a menu on an account with no living
    sleeve disconnects the connection still using it
    (`_charcreate_exit_callback`).
    """
    caller = menu.caller
    owed = _archived_since_the_menu_opened(caller)
    if owed is None:
        return False

    ndb = caller.ndb
    notes = (ndb.charcreate_is_respawn, ndb.charcreate_old_character,
             ndb.charcreate_data, ndb.charcreate_opened_at)
    screen = menu.nodetext
    _set_menu_context(caller, True, owed)
    try:
        if tell:
            menu.goto("respawn_welcome", "", notice=MSG_CHOICES_UPDATED)
        else:
            menu.goto("respawn_welcome", "")
    finally:
        if menu.nodetext is screen:         # the new choice was not built
            (ndb.charcreate_is_respawn, ndb.charcreate_old_character,
             ndb.charcreate_data, ndb.charcreate_opened_at) = notes
    return True


def show_menu_again(menu: Any) -> None:
    """
    Show an open menu to the connection it has just been pointed at: a
    player who reconnects alone (`Account.at_post_login`, #3980).

    At the step where they left off; or, when a sleeve of the account was
    archived after the menu opened, from the start of the respawn menu for
    that sleeve (#3982). Nothing is said about it: they typed nothing from
    the old screen. If that choice cannot be built, the old screen is not
    shown in its place: nothing on it could be taken.
    """
    if (isinstance(menu, CharCreateEvMenu)
            and _turned_to_the_latest_archive(menu, tell=False)):
        return
    menu.display_nodetext()


def show_the_step_to(menu: Any, session: Any) -> None:
    """
    Show one connection the step an open menu is at: a connection that
    logs in while another is at the menu (`Account.at_post_login`,
    #3988). The others already have that screen, so it goes to this one
    alone. From then on it reads every screen as they do, and may answer.

    Owner, 2026-12-31, shown a second window logging in while the first
    is at the character menu, with the recommendation that it shows the
    menu at the same step and that the "already decanting a sleeve in
    another session" line is no longer used: "You may."

    The menu is not turned to a later archive here (#3982): the other
    connections are still looking at the screen it shows, and the first
    line typed into any of them turns it for all of them.
    """
    menu.caller.msg(text=(menu.nodetext, {"type": "menu"}), session=session)


def start_the_respawn_menu_after_a_death(account: Any, old_character: Any) -> None:
    """
    Give an account the respawn menu for a sleeve that has just died
    under it (`DeathProgressionScript`).

    A character menu may already be open on the account: one connection
    sat at it while another played the sleeve (#3986 is how that comes
    about). Starting a new menu would close that one, and closing a menu
    on an account with no living sleeve disconnects the connection that
    was using it (`_charcreate_exit_callback`). A death is not to cut a
    player's window off (#3988), so the open menu becomes the respawn
    menu for the body that died, as it does for any sleeve archived
    since it opened (`_turned_to_the_latest_archive`), and every
    connection is shown it. Nothing is said about a change: the death
    notice has just said it.

    A menu that does not turn is replaced as before, and where it was a
    character menu on an account with no living sleeve of its own, the
    connection that was using it is disconnected as before
    (`_charcreate_exit_callback`). That is the menu of a staff account
    when the body that died under it belongs to another account (the
    death is owed to the owner, so nothing on the staff account names
    it), and a menu that is already the respawn menu for this same body
    (the body would have to be unarchived by hand to die again). A menu
    on the account that is not the character menu is replaced too.
    """
    menu = account.ndb._evmenu
    if (isinstance(menu, CharCreateEvMenu)
            and _turned_to_the_latest_archive(menu, tell=False)):
        return
    start_character_creation(account, is_respawn=True, old_character=old_character)


def start_character_creation(account, is_respawn=False, old_character=None):
    """
    Start the character creation process.
    
    Args:
        account: Account object
        is_respawn (bool): True if respawning after death, False if first character
        old_character: If respawn, the dead character object
    """
    # Store context in account NDB for menu access
    _set_menu_context(account, is_respawn, old_character)
    
    # Start appropriate menu
    if is_respawn:
        # Respawn menu: show templates + flash clone option
        CharCreateEvMenu(
            account,
            "commands.charcreate",
            startnode="respawn_welcome",
            cmdset_mergetype="Replace",
            cmd_on_exit=_charcreate_exit_callback,
            **_NO_MENU_BUILTINS,
        )
    else:
        # First character menu: custom creation
        CharCreateEvMenu(
            account,
            "commands.charcreate",
            startnode="first_char_welcome",
            cmdset_mergetype="Replace",
            cmd_on_exit=_charcreate_exit_callback,
            **_NO_MENU_BUILTINS,
        )


def _may_step_out_of_character(account: Any) -> bool:
    """
    Whether *account* has an `ooc` command that it may use.

    An account that has goes out of character when it chooses, and may
    be found there because it chose to be. An account that has not did
    not choose it. Asked of the command itself, in the account's own
    command set, and not of a rank: who has `ooc` is decided where the
    command's lock is (#4000).
    """
    commands = account.cmdset.current
    command = commands.get("ooc") if commands is not None else None
    return command is not None and bool(command.access(account, "cmd"))


def _tell_it_to_reconnect(account: Any, connection: Any) -> None:
    """Tell *connection* its waking failed. A failure in the telling is
    logged and goes no further: the account's other windows are still
    to be tried."""
    from evennia.utils import logger
    try:
        account.msg(MSG_RECONNECT_TO_WAKE, session=connection)
    except Exception:  # noqa: BLE001 — the other windows are still tried
        logger.log_trace(
            f"A connection of account #{account.id} could not be told to "
            f"reconnect (#4012).")


def _out_of_archived_sleeves(account: Any, connections: list) -> list:
    """
    Take out of its body each of *connections* that a restart has put
    back in an archived sleeve (#4015). Returns those taken out.

    A player's character dies: the game takes the player out of the
    body, archives it and opens the respawn menu. None of that is told
    to the Portal. If the Server then restarts on a record from before
    the death, Evennia puts the connection back in the body that record
    names, with no hook and no access check (`ServerSession.at_sync`),
    so the refusal of archived sleeves in `Account.puppet_object`
    (#3990) is never asked. The record is that old when the Server
    died some time after the death, whether or not the player has
    respawned since. It is also that old for a beheading that finishes
    in the moment after a reload's hand-over: a beheading is completed
    by a delayed call, which a stopping Server does not pause; any
    other death is completed by its script, which is paused before the
    hand-over. (At a reset the hand-over comes before the scripts are
    paused, so there any death can.) The player was then inside the
    archived body with no respawn menu and nothing on screen, until
    they reconnected.

    Owner, 2027-01-01, shown that case and what would change (after a
    restart, the game checks for a connection sitting in an archived
    body, takes it out, and opens the respawn menu as a login would),
    and asked "Shall I narrow #4015 to the dead-character case and
    close the other cases as Evennia's own behaviour?": "Yes."

    Taken out here with Evennia's own `unpuppet_object`; the placing
    that follows then finds the connection in no body and treats it as
    a login would: a player who has not respawned gets the respawn
    choice, and one who has is woken in their living sleeve. (The
    second was not spelled out to the owner.) Whichever account it is
    and whoever the sleeve belongs to: an archived sleeve is not woken,
    whichever door asks.

    The body's own leaving hook runs. The room it stands in is told
    the sleeve went vacant, as it was at the death. The hook then takes
    the body off the grid. A body that stood in Limbo is put back
    there: that is where a death leaves an archived body, and where the
    return of an essential NPC looks for one. A body that stood
    anywhere else is left off the grid, as the hook left it.

    A window that cannot be taken out is logged, and the account's
    other windows are still taken out. No menu is opened for an account
    while one of its windows still reads as in a body, so those other
    windows are then in no body with nothing on screen, until they
    reconnect.
    """
    from evennia.utils import logger

    taken_out = []
    for connection in connections:
        body = connection.puppet
        if body is None or not getattr(body, "is_archived", False):
            continue
        stood = body.location
        try:
            account.unpuppet_object(connection)
        except Exception:  # noqa: BLE001 — the other windows are still tried
            logger.log_trace(
                f"A connection of account #{account.id} could not be "
                f"taken out of an archived sleeve (#{body.id}) after the "
                f"restart (#4015).")
            continue
        if (stood is not None and body.location is None
                and stood == get_start_location()):
            body.location = stood
        taken_out.append(connection)
        logger.log_info(
            f"Account #{account.id} came back from the restart in an "
            f"archived sleeve (#{body.id}) and was taken out of it "
            f"(#4015).")
    return taken_out


def _show_it_is_out_of_character(account: Any, connection: Any) -> None:
    """Show *connection* its account's out-of-character screen: it has
    been taken out of an archived sleeve and its account is one that is
    not placed (staff). Not among the cases put to the owner, which was
    a player. A failure in the showing is logged and goes no further."""
    from evennia.utils import logger

    from typeclasses.accounts import characters_listed
    try:
        account.msg(account.at_look(target=characters_listed(account),
                                    session=connection),
                    session=connection)
    except Exception:  # noqa: BLE001 — a courtesy must not stop the rest
        logger.log_trace(
            f"The out-of-character screen could not be shown to account "
            f"#{account.id} after the restart (#4015).")


def place_connections_after_a_restart() -> tuple:
    """
    Put the connections that a restart of the Server left out of
    character where a login would put them (#4012). Returns how many
    character menus were opened and how many connections were woken.

    The character menu lives in memory: EvMenu keeps itself in the
    account's `ndb` and its commands in a command set that is not
    persistent, and what the player has answered so far is in `ndb`
    too. A restart of the Server clears all of it, and the Portal keeps
    the connection. A player who was at the menu was left connected,
    out of character, with nothing on the screen but Evennia's restart
    notice, and no line they typed was answered by a menu.

    Owner, 2026-12-31, asked whether to build a small menu that wakes a
    player who is out of character: "I don't think a new menu makes
    sense. The game design should be setup in such a fashion where
    ic/ooc isn't ever required to be entered. Mind you, this would be
    subject to change." Then shown four cases with a recommendation for
    each. The first: the game reloads while a player is at the character
    menu, the menu vanishes, and they are connected with nothing on
    screen; recommended, that the game puts the menu back for them after
    the reload. His answer to the four: "Your recommmendation is fine
    but situation 3 should never occur, no?" (Situation 3 was an account
    with two living sleeves, #4005.)

    **First**, a connection the restart has put back in an archived
    sleeve is taken out of it (`_out_of_archived_sleeves`, #4015), for
    every account of the game's own kind. It is then in no body, and
    is placed or left like any other.

    **Who is placed.** A connected account of the game's own kind that
    has no menu, has a connection in no body, and has no `ooc` command
    it may use (`_may_step_out_of_character`). Such an account has no
    command to get itself back in, so the game does it:

    - with no living sleeve, the character menu is opened as a login
      opens it (`Account.open_character_menu`): the respawn choice when
      a respawn is owed (with three sleeves newly rolled), the
      first-character menu otherwise, from its first screen. What was
      answered before the restart is gone: it was in memory too. Not
      when one of the account's connections is in a body;
    - with a living sleeve, each of its connections that is in no body
      is woken in the sleeve a login would wake it in
      (`Account.sleeve_to_wake`), as at the end of the menu (`_wake_in`,
      #4004): a connection whose waking raises is told to reconnect
      (`MSG_RECONNECT_TO_WAKE`) and the others are still tried; a waking
      Evennia refuses by message is said once, by Evennia, and the
      others are not tried. This second case was not one of the owner's
      four. It is the same stranding: the player had the menu open and
      made their sleeve on the website (#3986), and the restart took
      the menu that would have woken them at their next line; or they
      had typed `ooc` before it became a staff command.

    **Who is left as they are.** An account that may use `ooc`: it may
    be out of character because it chose to be. With no living sleeve
    too: staff with no sleeve of their own are not put at the character
    menu by a restart, nor given back one they were at. (The owner's
    case was a player at the menu; this narrowing was not put to him.)
    `ooc` is a staff command (#4000), so players are placed and staff
    are left. (With stock Evennia's `ooc`, which every account with
    the Player permission may use, nobody would be.) A connection of
    such an account that was taken out of an archived sleeve is shown
    its out-of-character screen, and left there.

    Each account is asked under its decant lock (`decanting`), as a
    login is: the website may be building its sleeve at that moment. A
    failure with one account is logged and does not stop the rest.

    Called once the connections that were open are attached again
    (`at_server_start` in server/conf/at_server_startstop.py), after
    every start of the Server.

    **What it can rely on.** After a reload or a reset Evennia puts
    each connection back in the body it was in: the Server hands the
    Portal that record as it stops, and a waking or a leaving by itself
    tells the Portal nothing. After a Server that died under a Portal
    that stayed up, the Portal's record is as old as the last reload
    (or as the last time the stock `option` command sent it): a
    connection can come back in no body though it was playing, or in a
    body it has left since. The first is placed here like any other.
    Of the second, one kind is put right: an archived sleeve
    (`_out_of_archived_sleeves`, above).

    The rest is how stock Evennia restores connections after a Server
    that died or was stopped alone, and is left as Evennia leaves it. Owner,
    2027-01-01 (#4015): "Is there a method to Evennia's path? We want
    to respect vanilla evennia, do we not?", and to "Shall I narrow
    #4015 to the dead-character case and close the other cases as
    Evennia's own behaviour?": "Yes." So a connection that comes back
    in a living body it had left is left there, with another window of
    the same account that came back in no body; and a body keeps the
    ids of connections that are no longer in it.
    """
    import evennia
    from evennia.utils import logger

    from typeclasses.accounts import Account

    opened = woken = 0
    asked = set()
    for session in evennia.SESSION_HANDLER.get_sessions():
        account = session.account
        if not isinstance(account, Account) or account.id in asked:
            continue
        asked.add(account.id)
        try:
            connections = list(account.sessions.all())
            taken_out = _out_of_archived_sleeves(account, connections)
            if account.ndb._evmenu is not None:
                continue
            in_no_body = [s for s in connections if not s.puppet]
            if not in_no_body:
                continue
            if _may_step_out_of_character(account):
                for connection in taken_out:
                    _show_it_is_out_of_character(account, connection)
                continue
            with decanting(account):
                living, archived = account._sleeves_split()
                if not living:
                    if len(in_no_body) < len(connections):
                        continue
                    account.open_character_menu(archived)
                    menu = account.ndb._evmenu
                    if menu is not None and menu.nodetext:
                        opened += 1
                    continue
                sleeve = account.sleeve_to_wake(living)
                for connection in in_no_body:
                    try:
                        account.puppet_object(connection, sleeve)
                    except Exception:  # noqa: BLE001 — the other windows are still tried
                        logger.log_trace(
                            f"A connection of account #{account.id} was "
                            f"not woken after the restart (#4012).")
                        _tell_it_to_reconnect(account, connection)
                        continue
                    if account.get_puppet(connection) != sleeve:
                        # Evennia refused by message, and has told every
                        # connection of the account why. The others
                        # would be refused the same way.
                        break
                    woken += 1
        except Exception:  # noqa: BLE001 — one account must not stop the rest
            logger.log_trace(
                f"Account #{account.id} was not placed after the restart "
                f"(#4012).")
    return opened, woken


# =============================================================================
# RESPAWN MENU NODES
# =============================================================================

def _respawn_process_choice(caller, raw_string, **kwargs):
    """
    Process user's respawn menu choice and route to appropriate node.

    Always returns a node NAME, never None. From a goto-callable None
    means "run the current node again", and the current node is the one
    EvMenu last ran, which is not always `respawn_welcome`: the two
    decant nodes show this choice again after a failure by returning
    `respawn_welcome(...)`. A None from here would then run the decant
    again on a stray keypress (#3932).
    """
    choice = raw_string.strip()
    old_char = caller.ndb.charcreate_old_character

    # The respawn was finished through another door while this menu sat
    # open: nothing here can be chosen any more. Asked under the
    # account's decant lock (#4006), so that the answer is about what
    # a page that is still building will have left: its body is on the
    # account's list before it is finished, and is taken off again if
    # the build fails.
    with decanting(caller):
        if _has_its_sleeve_already(caller):
            return "already_decanted"

    if choice == "1":
        return "respawn_confirm_template", {"template_idx": 0}
    elif choice == "2":
        return "respawn_confirm_template", {"template_idx": 1}
    elif choice == "3":
        return "respawn_confirm_template", {"template_idx": 2}
    elif choice == "4" and old_char:
        # The gate's own question (#3667): refuse here and re-display,
        # never inside the node (a node returning a bare string closes
        # the menu and drops the session).
        from world.insurance import flash_clone_refusal
        refusal = flash_clone_refusal(old_char)
        if refusal:
            caller.msg(f"|y{refusal}|n")
            return "respawn_welcome"
        return "respawn_flash_clone"
    else:
        caller.msg("|rInvalid choice. Please enter a number from the available options.|n")
        return "respawn_welcome"


def respawn_welcome(caller, raw_string, **kwargs):
    """Respawn menu entry point - combined welcome + options screen."""
    
    # Generate 3 random templates (only on first view)
    if not caller.ndb.charcreate_data.get('templates'):
        templates = [generate_random_template() for _ in range(3)]
        caller.ndb.charcreate_data['templates'] = templates
    else:
        templates = caller.ndb.charcreate_data['templates']
    
    text = """
|r╔════════════════════════════════════════════════════════════════╗
║  CONSCIOUSNESS BACKUP PROTOCOL INITIATED                       ║
║  VECTOR INDUSTRIES - MEDICAL RECONSTRUCTION DIVISION           ║
╚════════════════════════════════════════════════════════════════╝|n

|yYour previous sleeve has been terminated.|n
|yMemory upload successful. Stack integrity: |g98.7%|n

|wPreparing new sleeve for consciousness transfer...|n

|w╔════════════════════════════════════════════════════════════════╗
║  AVAILABLE SLEEVES                                             ║
╚════════════════════════════════════════════════════════════════╝|n

Select a consciousness vessel:

"""

    # Said above the choice when the menu has just turned to this body
    # (`_turned_to_the_latest_archive`). One message with the choice it
    # speaks of: a connection reads both, or neither.
    notice = kwargs.get("notice")
    if notice:
        text = f"\n{notice}\n{text}"
    
    # Display templates
    for i, template in enumerate(templates, 1):
        text += f"\n|w[{i}]|n |c{template['first_name']} {template['last_name']}|n\n"
        # Physical summary
        h = template.get('height', 'average')
        b = template.get('build', 'average')
        hc = template.get('hair_color')
        hs = template.get('hair_style')
        if hc and hs:
            hair_desc = f"{hc} {hs} hair"
        elif hc:
            hair_desc = f"{hc} hair"
        elif hs:
            hair_desc = f"{hs} hair"
        else:
            hair_desc = "bald"
        text += f"    |wPhysique:|n {h}, {b} — {hair_desc}\n"
        text += f"    |gGrit:|n {template['grit']:3d}  "
        text += f"|yResonance:|n {template['resonance']:3d}  "
        text += f"|bIntellect:|n {template['intellect']:3d}  "
        text += f"|mMotorics:|n {template['motorics']:3d}\n"
    
    # Flash clone option: offered only when the dead body's own policy
    # pays for it (#3667); otherwise the card says why not, in the words
    # the gate itself would use.
    old_char = caller.ndb.charcreate_old_character
    refusal = None
    if old_char:
        from world.insurance import flash_clone_refusal
        refusal = flash_clone_refusal(old_char)
        if refusal:
            text += (f"\n|xFLASH CLONE|n - |c{flash_clone_name(old_char)}|n: "
                     f"|y{refusal}|n\n")
        else:
            # Who you'll WAKE UP AS, not who you just lost (#3364).
            text += f"\n|w[4]|n |rFLASH CLONE|n - |c{flash_clone_name(old_char)}|n (preserve current identity)\n"
            text += f"    |gGrit:|n {old_char.grit:3d}  "
            text += f"|yResonance:|n {old_char.resonance:3d}  "
            text += f"|bIntellect:|n {old_char.intellect:3d}  "
            text += f"|mMotorics:|n {old_char.motorics:3d}\n"
            text += f"    |wInherits appearance, stats, and memories from previous incarnation|n\n"
    
    # Build prompt based on available options
    if old_char and not refusal:
        text += "\n|wEnter choice [1-4]:|n"
    else:
        text += "\n|wEnter choice [1-3]:|n"
    
    # Use only _default to catch all input (prevents EvMenu from displaying option keys)
    # IMPORTANT: Must be a tuple, not a bare dict, or EvMenu will auto-generate numbered options
    # The goto points to a callable that processes the input and routes to the correct node
    options = ({"key": "_default", "goto": _respawn_process_choice},)
    
    return text, options


def respawn_confirm_template(caller, raw_string, template_idx=0, **kwargs):
    """Confirm template selection. The sleeve comes as rolled.

    Sex is NOT chosen here. `generate_random_template` rolls it first and
    draws the first name from the bank keyed to it, so overriding it after
    the fact produced a sleeve named from one bank whose sex said the
    other. The web door already takes the template as rolled (commit
    802985d9 "Remove manual sex selection"); this node was the leftover
    (#3358, owner ruling A: telnet matches the web).
    """
    
    templates = caller.ndb.charcreate_data.get('templates', [])
    if template_idx >= len(templates):
        return respawn_welcome(caller, "")

    template = templates[template_idx]
    caller.ndb.charcreate_data['selected_template'] = template
    sex_label = (template.get('sex') or 'ambiguous').capitalize()
    
    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  SLEEVE CONFIGURATION                                          ║
╚════════════════════════════════════════════════════════════════╝|n

Selected: |c{template['first_name']} {template['last_name']}|n ({sex_label})

|gGrit:|n      {template['grit']:3d}
|yResonance:|n {template['resonance']:3d}
|bIntellect:|n {template['intellect']:3d}
|mMotorics:|n {template['motorics']:3d}

|w[Y]|n Decant into this sleeve
|w[B]|n Back to template selection

|wEnter choice:|n """
    
    options = (
        {"key": ("y", "yes"),
         "goto": "respawn_finalize_template"},
        {"key": ("b", "back"),
         "goto": "respawn_welcome"},
        {"key": "_default",
         "goto": ("respawn_confirm_template", {"template_idx": template_idx})},
    )
    
    return text, options


@one_decant_at_a_time
def respawn_finalize_template(caller, raw_string, **kwargs):
    """Create character from template and finalize respawn."""
    
    template = caller.ndb.charcreate_data.get('selected_template')
    if not template:
        return respawn_welcome(caller, "")

    if _has_its_sleeve_already(caller):
        return already_decanted(caller, "")

    # Nobody is connected to wake in the sleeve, so none is made. A node
    # with no options closes the menu; the next login starts it again.
    if _menu_session(caller) is None:
        return None

    # The sleeve's sex is what the template was rolled with -- the same
    # value the web door passes (#3358). Never a menu choice.
    sex = template.get('sex', 'ambiguous')

    # Create character. A failure here leaves no body behind
    # (`create_character_from_template` removes its own), so the choice
    # is shown again with the error above it. A node that returns a bare
    # node name prints the name and closes the menu (#3932).
    try:
        char = create_character_from_template(caller, template, sex)
    except Exception as e:
        caller.msg(f"|rError creating character: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"CHARCREATE_ERROR: {e}")
        return respawn_welcome(caller, "")

    # From here the sleeve exists and is theirs.
    try:
        # A fresh start after an insured death spends the policy (#3667,
        # Q5): the dead body's own record goes, so no orphaned row can
        # revive an abandoned self later.
        old_char = getattr(caller.ndb, "charcreate_old_character", None)
        if old_char is not None:
            from world.insurance import forfeit_policy
            forfeit_policy(old_char)

        # Teleport out of the Limbo staging area BEFORE puppeting: the
        # puppet hook auto-looks at the character's current room, and the
        # player must never see staging (or its archived sleeves). With no
        # session attached yet, the move renders to no one.
        # The manifest assigned everyone a berth, a department and a
        # rating before the gateway died. It never stood up, nobody has
        # used it in sixty-one years, and it is still the truest record
        # of who this person was — so the envelope prints it.
        # (The manifest is stamped inside
        # `create_character_from_template` now — this node used to be the
        # ONLY place it happened, which is why no first character ever
        # got one.)

        spawn_location = get_spawn_location()
        if spawn_location and spawn_location != char.location:
            char.move_to(spawn_location, quiet=True)

        # Welcome banner before the puppet-look, so the spawn room
        # description lands as the payoff of "you open your eyes".
        caller.msg(f"""__________________________________________________________________

|g╔════════════════════════════════════════════════════════════════╗
║  CONSCIOUSNESS TRANSFER COMPLETE                               ║
╚════════════════════════════════════════════════════════════════╝|n

|wThe envelope unseals around an unfamiliar body. Yellow print slides past your face:|n

|y    THAWN-HARRISON SINGLE-USE SLEEVE ENVELOPE
    CONTENTS: {char.key.upper()}
    DECANTED: {gametime.colony_now().strftime('%d %b %Y').upper()}
    {envelope_line(char)}
    BIOSTATIC · FRAGILE · DO NOT CONSUME NUTRIGEL|n

|wThe memories feel... borrowed. But they're yours now.|n
__________________________________________________________________
""")

        # Wake every connection at the menu in it, the one that answered
        # first (looks at the room).
        _wake_in(caller, char)
        
        # Clear last_character after successful respawn (matches web path behavior)
        caller.db.last_character = None
        
        # Clean up
        _cleanup_charcreate_ndb(caller)
        
        # Exit menu
        return None

    except Exception as e:
        # The sleeve was made and a later step failed: say so and end
        # the menu in the sleeve, not back at the choice.
        caller.msg(f"|rError creating character: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"CHARCREATE_ERROR: {e}")
        return already_decanted(caller, "")


@one_decant_at_a_time
def respawn_flash_clone(caller, raw_string, **kwargs):
    """Create flash clone and finalize respawn."""

    old_char = caller.ndb.charcreate_old_character
    if not old_char:
        caller.msg("|rError: No previous character found.|n")
        return respawn_welcome(caller, "")

    if _has_its_sleeve_already(caller):
        return already_decanted(caller, "")

    # Nobody is connected to wake in the clone, so none is made. A node
    # with no options closes the menu; the next login starts it again.
    if _menu_session(caller) is None:
        return None

    # Create flash clone. A failure here leaves no body behind and the
    # record back on file (`create_flash_clone` undoes its own work), so
    # the choice is shown again with the reason above it. A node that
    # returns a bare node name prints the name and closes the menu (#3932).
    from world.insurance import PolicyRefused
    try:
        char = create_flash_clone(caller, old_char)
    except PolicyRefused as e:
        # The record does not pay (#3667).
        caller.msg(f"|y{e}|n")
        return respawn_welcome(caller, "")
    except Exception as e:
        caller.msg(f"|rError creating flash clone: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"FLASH_CLONE_ERROR: {e}")
        return respawn_welcome(caller, "")

    # From here the clone exists and is theirs.
    try:
        # Teleport out of the Limbo staging area BEFORE puppeting: the
        # puppet hook auto-looks at the character's current room, and the
        # player must never see staging (or its archived sleeves). With no
        # session attached yet, the move renders to no one.
        spawn_location = get_spawn_location()
        if spawn_location and spawn_location != char.location:
            char.move_to(spawn_location, quiet=True)

        # Framed decant block before the puppet-look; the envelope label
        # carries the vitals of the fiction (name, date, prior termination,
        # death count) so the prose can stay sensory.
        # Use AttributeProperty to access the correct categorized attribute
        death_count = char.death_count
        
        # Death count-specific flavor
        if death_count == 2:
            flavor = (
                "|wThis is your first death. The sensation of resleeving is disorienting. Your old body's final moments echo in your mind like static on a dead channel.|n"
            )
        elif death_count < 5:
            flavor = (
                "|wThe memories of your previous body fade like analog videotape degradation. You know you've done this before, but each time feels like the first.|n"
            )
        elif death_count < 10:
            flavor = (
                "|wYou've died enough times to know: this never gets easier. But at least you're still you. Mostly.|n"
            )
        else:
            flavor = (
                "|rHow many times have you done this? The memories blur together like overexposed film. Are you still the person who first stepped into this world?|n"
            )
        
        caller.msg(f"""__________________________________________________________________

|r╔════════════════════════════════════════════════════════════════╗
║  FLASH CLONE PROTOCOL COMPLETE                                 ║
╚════════════════════════════════════════════════════════════════╝|n

|wThe envelope unseals around a body you already know by heart. Yellow print slides past your face:|n

|y    THAWN-HARRISON SINGLE-USE SLEEVE ENVELOPE
    CONTENTS: {char.key.upper()}
    DECANTED: {gametime.colony_now().strftime('%d %b %Y').upper()}
    PRIOR TERMINATION: {(old_char.db.death_cause or 'UNKNOWN').upper()}
    DEATH COUNT: {death_count}
    {envelope_line(char)}
    BIOSTATIC · FRAGILE · DO NOT CONSUME NUTRIGEL|n

{flavor}
__________________________________________________________________
""")

        # Wake every connection at the menu in it, the one that answered
        # first (looks at the room).
        _wake_in(caller, char)
        
        # Clear last_character after successful respawn (matches web path behavior)
        caller.db.last_character = None
        
        # Clean up
        _cleanup_charcreate_ndb(caller)
        
        # Exit menu
        return None

    except Exception as e:
        # The clone was made and a later step failed: say so and end the
        # menu in the clone, not back at the choice.
        caller.msg(f"|rError creating flash clone: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"FLASH_CLONE_ERROR: {e}")
        return already_decanted(caller, "")


# =============================================================================
# FIRST CHARACTER MENU NODES
# =============================================================================

def first_char_welcome(caller, raw_string, **kwargs):
    """First character creation entry point."""
    
    text = f"""
|b╔════════════════════════════════════════════════════════════════╗
║  WELCOME TO THE GELATINOUS MONSTER                             ║
║  CHARACTER INITIALIZATION PROTOCOL                             ║
╚════════════════════════════════════════════════════════════════╝|n

|wConsciousness upload in progress.|n

|wCarrier: LOCKED. Year: {gametime.tst_now().year}. The broadcast never ends.|n
|wMemory integrity: PARTIAL. Identity reconstruction required.|n

Press |w<Enter>|n to begin reconstruction.
"""
    
    options = (
        {"key": "_default",
         "goto": "first_char_name_first"},
    )
    
    return text, options


def first_char_name_first(caller, raw_string, **kwargs):
    """Get first name."""
    
    # If input provided, validate it
    if raw_string and raw_string.strip():
        name = raw_string.strip()
        
        # Validate format (not uniqueness yet - need full name)
        if len(name) < 2 or len(name) > 30:
            caller.msg(f"|rInvalid name: Name must be 2-30 characters.|n")
            # Re-display THIS node with the error already shown. A bare
            # `return None` closes the menu (EvMenu treats no-options as
            # done), which disconnects a first-time player mid-chargen.
            return first_char_name_first(caller, "", **kwargs)
        
        if not re.match(r"^[a-zA-Z][a-zA-Z\-']*[a-zA-Z]$", name):
            caller.msg(f"|rInvalid name: Only letters, hyphens, and apostrophes allowed.|n")
            # Re-display THIS node with the error already shown. A bare
            # `return None` closes the menu (EvMenu treats no-options as
            # done), which disconnects a first-time player mid-chargen.
            return first_char_name_first(caller, "", **kwargs)
        
        # Store first name and advance to next node
        caller.ndb.charcreate_data['first_name'] = name
        # Call next node directly and return its result
        return first_char_name_last(caller, "", **kwargs)
    
    # Display prompt (first time or after error)
    text = """
|w╔════════════════════════════════════════════════════════════════╗
║  IDENTITY VERIFICATION                                         ║
╚════════════════════════════════════════════════════════════════╝|n

|wWhat is your FIRST name?|n

(2-30 characters, letters only; first and last name together may be at most 30)

|w>|n """
    
    options = (
        {"key": "_default",
         "goto": "first_char_name_first"},
    )
    
    return text, options


def first_char_name_last(caller, raw_string, **kwargs):
    """Get last name."""
    
    first_name = caller.ndb.charcreate_data.get('first_name', '')
    
    # If input provided, validate it
    if raw_string and raw_string.strip():
        name = raw_string.strip()
        
        if len(name) < 2 or len(name) > 30:
            caller.msg(f"|rInvalid name: Name must be 2-30 characters.|n")
            # Re-display THIS node with the error already shown. A bare
            # `return None` closes the menu (EvMenu treats no-options as
            # done), which disconnects a first-time player mid-chargen.
            return first_char_name_last(caller, "", **kwargs)
        
        if not re.match(r"^[a-zA-Z][a-zA-Z\-']*[a-zA-Z]$", name):
            caller.msg(f"|rInvalid name: Only letters, hyphens, and apostrophes allowed.|n")
            # Re-display THIS node with the error already shown. A bare
            # `return None` closes the menu (EvMenu treats no-options as
            # done), which disconnects a first-time player mid-chargen.
            return first_char_name_last(caller, "", **kwargs)
        
        # The budget is COMBINED (#3436): `validate_name` caps the whole
        # "First Last" at 30 while each field allows 2-30 on its own, so
        # say so with the numbers instead of a bare "30 characters or
        # less" the player was never shown coming.
        full_name = f"{first_name} {name}"
        if len(full_name) > 30:
            caller.msg(f"|rInvalid name: first and last name together may be at most 30 characters; "
                       f"'{full_name}' is {len(full_name)}.|n")
            return first_char_name_last(caller, "", **kwargs)

        # Check full name uniqueness
        is_valid, error = validate_name(full_name)
        if not is_valid:
            caller.msg(f"|r{error}|n")
            # Re-display THIS node with the error already shown. A bare
            # `return None` closes the menu (EvMenu treats no-options as
            # done), which disconnects a first-time player mid-chargen.
            return first_char_name_last(caller, "", **kwargs)
        
        # Store last name and advance to next node
        caller.ndb.charcreate_data['last_name'] = name
        # Sent back for a new name from the last step (the first one was
        # taken while they were deciding): everything else they chose
        # still stands, so return to the confirmation instead of asking
        # it all again.
        if caller.ndb.charcreate_data.pop('renaming', False):
            return first_char_confirm(caller, "", **kwargs)
        # Call next node directly and return its result
        return first_char_sex(caller, "", **kwargs)
    
    # Display prompt (first time or after error)
    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  IDENTITY VERIFICATION                                         ║
╚════════════════════════════════════════════════════════════════╝|n

First name: |c{first_name}|n

|wWhat is your LAST name?|n

(2-30 characters, letters only; first and last name together may be at most 30)

|w>|n """
    
    options = (
        {"key": "_default",
         "goto": "first_char_name_last"},
    )
    
    return text, options


def first_char_sex(caller, raw_string, **kwargs):
    """Select biological sex."""
    
    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    
    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  BIOLOGICAL CONFIGURATION                                      ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n

Select biological sex:

|w[1]|n Male
|w[2]|n Female
|w[3]|n Androgynous

|wEnter choice:|n """
    
    options = (
        {"key": "1",
         "goto": ("first_char_height", {"sex": "male"})},
        {"key": "2",
         "goto": ("first_char_height", {"sex": "female"})},
        {"key": "3",
         "goto": ("first_char_height", {"sex": "ambiguous"})},
        {"key": "_default",
         "goto": "first_char_sex"},
    )
    
    return text, options


# -------------------------------------------------------------------------
# Identity Selection Nodes (between sex selection and GRIM distribution)
# -------------------------------------------------------------------------

def first_char_height(caller, raw_string, **kwargs):
    """Select character height."""
    # Store sex if arriving from sex selection
    if 'sex' in kwargs:
        caller.ndb.charcreate_data['sex'] = kwargs['sex']

    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')

    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  PHYSICAL CONFIGURATION                                        ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n
Sex: |c{sex.capitalize()}|n

Select your height:

"""
    for i, h in enumerate(HEIGHTS, 1):
        text += f"|w[{i}]|n {h.capitalize()}\n"

    text += "\n|wEnter choice:|n "

    # Build option list dynamically from HEIGHTS
    option_list = []
    for i, h in enumerate(HEIGHTS, 1):
        option_list.append({
            "key": str(i),
            "goto": ("first_char_build", {"height": h}),
        })
    option_list.append({
        "key": "_default",
        "goto": "first_char_height",
    })

    return text, tuple(option_list)


def first_char_build(caller, raw_string, **kwargs):
    """Select character build."""
    if 'height' in kwargs:
        caller.ndb.charcreate_data['height'] = kwargs['height']

    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    height = caller.ndb.charcreate_data.get('height', 'average')

    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  PHYSICAL CONFIGURATION                                        ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n
Sex: |c{sex.capitalize()}|n
Height: |c{height.capitalize()}|n

Select your build:

"""
    for i, b in enumerate(BUILDS, 1):
        text += f"|w[{i}]|n {b.capitalize()}\n"

    text += "\n|wEnter choice:|n "

    option_list = []
    for i, b in enumerate(BUILDS, 1):
        option_list.append({
            "key": str(i),
            "goto": ("first_char_hair_color", {"build": b}),
        })
    option_list.append({
        "key": "_default",
        "goto": "first_char_build",
    })

    return text, tuple(option_list)


def first_char_hair_color(caller, raw_string, **kwargs):
    """Select character hair color (or bald)."""
    if 'build' in kwargs:
        caller.ndb.charcreate_data['build'] = kwargs['build']

    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    height = caller.ndb.charcreate_data.get('height', 'average')
    build = caller.ndb.charcreate_data.get('build', 'average')

    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  PHYSICAL CONFIGURATION                                        ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n
Sex: |c{sex.capitalize()}|n
Height: |c{height.capitalize()}|n
Build: |c{build.capitalize()}|n

Select your hair color:

"""
    for i, c in enumerate(HAIR_COLORS, 1):
        text += f"|w[{i:2d}]|n {c.capitalize()}\n"
    text += f"|w[{len(HAIR_COLORS) + 1:2d}]|n Bald / No hair\n"

    text += "\n|wEnter choice:|n "

    option_list = []
    for i, c in enumerate(HAIR_COLORS, 1):
        option_list.append({
            "key": str(i),
            "goto": ("first_char_hair_style", {"hair_color": c}),
        })
    # Bald option
    option_list.append({
        "key": str(len(HAIR_COLORS) + 1),
        "goto": ("first_char_grim", {"hair_color": None, "hair_style": None}),
    })
    option_list.append({
        "key": "_default",
        "goto": "first_char_hair_color",
    })

    return text, tuple(option_list)


def first_char_hair_style(caller, raw_string, **kwargs):
    """Select character hair style."""
    if 'hair_color' in kwargs:
        caller.ndb.charcreate_data['hair_color'] = kwargs['hair_color']

    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    height = caller.ndb.charcreate_data.get('height', 'average')
    build = caller.ndb.charcreate_data.get('build', 'average')
    hair_color = caller.ndb.charcreate_data.get('hair_color', '')

    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  PHYSICAL CONFIGURATION                                        ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n
Sex: |c{sex.capitalize()}|n
Height: |c{height.capitalize()}|n
Build: |c{build.capitalize()}|n
Hair Color: |c{hair_color.capitalize() if hair_color else 'N/A'}|n

Select your hair style:

"""
    for i, s in enumerate(HAIR_STYLES, 1):
        text += f"|w[{i:2d}]|n {s.capitalize()}\n"

    text += "\n|wEnter choice:|n "

    option_list = []
    for i, s in enumerate(HAIR_STYLES, 1):
        option_list.append({
            "key": str(i),
            "goto": ("first_char_grim", {"hair_style": s}),
        })
    option_list.append({
        "key": "_default",
        "goto": "first_char_hair_style",
    })

    return text, tuple(option_list)


def first_char_grim(caller, raw_string, **kwargs):
    """Distribute GRIM points."""
    
    # Store identity attrs if explicitly provided in kwargs (from EvMenu goto dict)
    # Only update if key exists in kwargs to avoid overwriting with default
    for attr_key in ('sex', 'height', 'build', 'hair_color', 'hair_style'):
        if attr_key in kwargs:
            caller.ndb.charcreate_data[attr_key] = kwargs[attr_key]
    
    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    
    # Get current GRIM values (or defaults)
    grit = caller.ndb.charcreate_data.get('grit', 75)
    resonance = caller.ndb.charcreate_data.get('resonance', 75)
    intellect = caller.ndb.charcreate_data.get('intellect', 75)
    motorics = caller.ndb.charcreate_data.get('motorics', 75)
    
    total = grit + resonance + intellect + motorics
    remaining = 300 - total
    
    # Process input ONLY if it's a valid command (not just transitioning from previous node)
    # Valid commands: stat assignments, reset, done
    # Invalid to process: single numbers like "1", "2", "3" from sex selection
    if raw_string and raw_string.strip():
        args = raw_string.strip().lower().split()
        
        if not args:
            # Re-display current node (ignore empty command)
            return first_char_grim(caller, "", **kwargs)
        
        command = args[0]
        
        # Only process if it's a known command (not leftover input from previous node)
        # Commands: grit, resonance, intellect, motorics, reset, done
        # Ignore: single digits (from sex selection) or other garbage
        valid_commands = ['grit', 'g', 'resonance', 'r', 'res', 'intellect', 'i', 'int', 
                         'motorics', 'm', 'mot', 'reset', 're', 'done', 'd', 'finish', 'finalize']
        
        if command in valid_commands:
            # Reset command
            if command in ["reset", "re"]:
                caller.ndb.charcreate_data['grit'] = 75
                caller.ndb.charcreate_data['resonance'] = 75
                caller.ndb.charcreate_data['intellect'] = 75
                caller.ndb.charcreate_data['motorics'] = 75
                # Re-display the menu with reset values by calling self recursively
                return first_char_grim(caller, "", **kwargs)
            
            # Done command
            if command in ["done", "d", "finish", "finalize"]:
                # Validate distribution
                is_valid, error = validate_grim_distribution(grit, resonance, intellect, motorics)
                if not is_valid:
                    caller.msg(f"|r{error}|n")
                    # Re-display current node with error message
                    return first_char_grim(caller, "", **kwargs)
                # Call next node directly and return its result
                return first_char_confirm(caller, "", **kwargs)
            
            # Stat assignment commands
            if len(args) < 2:
                caller.msg("|rUsage: <stat> <value>  (e.g., 'grit 100')|n")
                # Re-display current node
                return first_char_grim(caller, "", **kwargs)
            
            try:
                value = int(args[1])
            except ValueError:
                caller.msg("|rValue must be a number.|n")
                # Re-display current node
                return first_char_grim(caller, "", **kwargs)
            
            if value < 1 or value > 150:
                caller.msg("|rValue must be between 1 and 150.|n")
                # Re-display current node
                return first_char_grim(caller, "", **kwargs)
            
            # Set the stat
            if command in ["grit", "g"]:
                caller.ndb.charcreate_data['grit'] = value
            elif command in ["resonance", "r", "res"]:
                caller.ndb.charcreate_data['resonance'] = value
            elif command in ["intellect", "i", "int"]:
                caller.ndb.charcreate_data['intellect'] = value
            elif command in ["motorics", "m", "mot"]:
                caller.ndb.charcreate_data['motorics'] = value
            
            # Re-display the menu with updated values by calling self recursively
            return first_char_grim(caller, "", **kwargs)
        # If not a valid command, just ignore and display the menu
    
    # Display the GRIM distribution screen
    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  G.R.I.M. ATTRIBUTE DISTRIBUTION                               ║
╚════════════════════════════════════════════════════════════════╝|n

Name: |c{first_name} {last_name}|n
Sex: |c{sex.capitalize()}|n

Distribute |w300 points|n across your attributes (min 1, max 150 per stat):

|gGrit:|n      {grit:3d}  (Physical resilience, endurance, toughness)
|yResonance:|n {resonance:3d}  (Social awareness, empathy, influence)
|bIntellect:|n {intellect:3d}  (Mental acuity, reasoning, knowledge)
|mMotorics:|n  {motorics:3d}  (Physical coordination, reflexes, dexterity)

|wTotal:|n {total}/300  {'REMAINING: ' + str(remaining) if remaining >= 0 else '|rOVER BY:|n ' + str(abs(remaining))}

Commands:
  |wgrit <value>|n     - Set Grit
  |wresonance <value>|n - Set Resonance
  |wintellect <value>|n - Set Intellect
  |wmotorics <value>|n  - Set Motorics
  |wreset|n             - Reset to defaults (75 each)
  |wdone|n              - Finalize character (when total = 300)

|w>|n """
    
    options = (
        {"key": "_default",
         "goto": "first_char_grim"},
    )
    
    return text, options


def first_char_confirm(caller, raw_string, **kwargs):
    """Final confirmation and character creation."""
    
    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    height = caller.ndb.charcreate_data.get('height', 'average')
    build = caller.ndb.charcreate_data.get('build', 'average')
    hair_color = caller.ndb.charcreate_data.get('hair_color')
    hair_style = caller.ndb.charcreate_data.get('hair_style')
    grit = caller.ndb.charcreate_data.get('grit', 75)
    resonance = caller.ndb.charcreate_data.get('resonance', 75)
    intellect = caller.ndb.charcreate_data.get('intellect', 75)
    motorics = caller.ndb.charcreate_data.get('motorics', 75)

    # Format hair display
    if hair_color and hair_style:
        hair_display = f"{hair_color.capitalize()}, {hair_style}"
    elif hair_color:
        hair_display = hair_color.capitalize()
    elif hair_style:
        hair_display = hair_style.capitalize()
    else:
        hair_display = "Bald"
    
    text = f"""
|w╔════════════════════════════════════════════════════════════════╗
║  FINAL CONFIRMATION                                            ║
╚════════════════════════════════════════════════════════════════╝|n

|wName:|n |c{first_name} {last_name}|n
|wSex:|n |c{sex.capitalize()}|n
|wHeight:|n |c{height.capitalize()}|n
|wBuild:|n |c{build.capitalize()}|n
|wHair:|n |c{hair_display}|n

|wG.R.I.M. Attributes:|n
  |gGrit:|n      {grit:3d}
  |yResonance:|n {resonance:3d}
  |bIntellect:|n {intellect:3d}
  |mMotorics:|n {motorics:3d}

|wTotal:|n 300/300

|yOnce created, your name cannot be changed.|n
|yStats can be modified through gameplay.|n

Create this character?

|w[Y]|n Yes, finalize character
|w[N]|n No, go back to GRIM distribution

|w>|n """
    
    options = (
        {"key": ("y", "yes"),
         "goto": "first_char_finalize"},
        {"key": ("n", "no"),
         "goto": "first_char_grim"},
        {"key": "_default",
         "goto": "first_char_confirm"},
    )
    
    return text, options


@one_decant_at_a_time
def first_char_finalize(caller, raw_string, **kwargs):
    """Create the character and enter game."""
    
    from typeclasses.characters import Character
    
    # Get data
    first_name = caller.ndb.charcreate_data.get('first_name', '')
    last_name = caller.ndb.charcreate_data.get('last_name', '')
    # First sleeve renders with Roman numeral "I"; helper is the single
    # source of truth for display name composition.
    full_name = build_name_from_death_count(
        f"{first_name} {last_name}", 1
    )
    sex = caller.ndb.charcreate_data.get('sex', 'ambiguous')
    height = caller.ndb.charcreate_data.get('height', 'average')
    build = caller.ndb.charcreate_data.get('build', 'average')
    hair_color = caller.ndb.charcreate_data.get('hair_color')
    hair_style = caller.ndb.charcreate_data.get('hair_style')
    grit = caller.ndb.charcreate_data.get('grit', 75)
    resonance = caller.ndb.charcreate_data.get('resonance', 75)
    intellect = caller.ndb.charcreate_data.get('intellect', 75)
    motorics = caller.ndb.charcreate_data.get('motorics', 75)
    
    # The first character was made through another door (the website)
    # while this menu sat open.
    if _has_its_sleeve_already(caller):
        return already_decanted(caller, "")

    # Get spawn location
    start_location = get_start_location()

    # Create character. A failure here leaves no body behind, so the
    # player is shown a node again with the error above it. A node that
    # returns a bare node name prints the name and closes the menu, which
    # disconnects an account with no sleeve (#3932).
    char = None
    try:
        # Use Evennia's proper character creation method
        char, errors = caller.create_character(
            key=full_name,
            location=start_location,
            home=start_location,
            typeclass="typeclasses.characters.Character"
        )

        if errors:
            # Handle creation errors
            raise Exception(f"Character creation failed: {errors}")

        # Set GRIM stats
        char.grit = grit
        char.resonance = resonance
        char.intellect = intellect
        char.motorics = motorics
        
        # Set sex
        char.sex = sex
        
        # Set identity attributes (physical configuration from chargen)
        char.height = height
        char.build = build
        char.hair_color = hair_color
        char.hair_style = hair_style
        # sdesc_keyword defaults via get_sdesc() based on gender
        
        # The manifest assigned everyone a berth, a department and a
        # rating before the gateway died (#3033). This path never
        # stamped one, so `first_char_finalize` printed
        # "MANIFEST: NO RECORD" to every new player in the game.
        from world.manifest import ensure_manifest
        ensure_manifest(char)

        # Set defaults
        # death_count starts at 1 via AttributeProperty in Character class
        char.unarchive_character()   # attribute + sleeve-tag index in sync
        
        # Generate unique Stack ID
        import uuid
        char.db.stack_id = str(uuid.uuid4())
        char.db.decant_announce_pending = True
        char.db.original_creation = time.time()
        char.db.current_sleeve_birth = time.time()
    except Exception as e:
        if char is not None:
            discard_unfinished_sleeve(caller, char)
        # A name collision is the one failure a player can DO something
        # about, so it gets its own message and goes back to the name
        # prompt (#2550). `renaming` brings them straight back to the
        # confirmation once the new name is in.
        text = str(e).lower()
        if "already exists" in text or "unique" in text or "taken" in text:
            caller.msg(
                "|rThat name was taken while you were deciding. Pick "
                "another and we'll carry the rest through.|n"
            )
            from world.combat.debug import get_splattercast
            get_splattercast().msg(f"CHARCREATE_NAME_TAKEN: {e}")
            caller.ndb.charcreate_data['renaming'] = True
            return first_char_name_first(caller, "")
        # Anything else: the error, then the confirmation again.
        caller.msg(f"|rError creating character: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"CHARCREATE_ERROR: {e}")
        return first_char_confirm(caller, "")

    # From here the sleeve exists and is theirs.
    try:
        # Teleport out of the Limbo staging area BEFORE puppeting: the
        # puppet hook auto-looks at the character's current room, and the
        # player must never see staging (or its archived sleeves). With no
        # session attached yet, the move renders to no one.
        spawn_location = get_spawn_location()
        if spawn_location and spawn_location != char.location:
            char.move_to(spawn_location, quiet=True)

        # Decant narrative before the puppet-look, so the spawn room
        # description lands as the payoff of "you open your eyes". The
        # character's name (numeral and all) is revealed diegetically as
        # the sleeve envelope's CONTENTS line.
        caller.msg(f"""__________________________________________________________________

|g╔════════════════════════════════════════════════════════════════╗
║  CONSCIOUSNESS UPLOAD COMPLETE                                 ║
╚════════════════════════════════════════════════════════════════╝|n

|wPressure equalizes with a hiss. Nutrigel drains in slow pulses, and the envelope's seam parts tooth by tooth along its zipper. Yellow print slides past your face:|n

|y    THAWN-HARRISON SINGLE-USE SLEEVE ENVELOPE
    CONTENTS: {char.key.upper()}
    MANIFEST: {_manifest_stamp(char)}
    DECANTED: {gametime.colony_now().strftime('%d %b %Y').upper()}
    {envelope_line(char)}
    BIOSTATIC · FRAGILE · DO NOT CONSUME NUTRIGEL|n

|wGloved hands peel the breather from your face. Your first breath in this body tastes of refrigerant and copper. Overhead, a console ticks through your vitals and finds nothing to flag.

The static clears. You open your eyes.|n
__________________________________________________________________
""")

        # Wake every connection at the menu in it, the one that answered
        # first (looks at the room).
        _wake_in(caller, char)

        char.msg("")
        char.msg("|yType |whelp|y for a list of commands.|n")
        char.msg("")
        
        # Clean up
        _cleanup_charcreate_ndb(caller)
        
        # Exit menu
        return None
        
    except Exception as e:
        # The sleeve was made and a later step failed: say so and end
        # the menu in the sleeve, not back at the confirmation.
        caller.msg(f"|rError creating character: {e}|n")
        from world.combat.debug import get_splattercast
        splattercast = get_splattercast()
        splattercast.msg(f"CHARCREATE_ERROR: {e}")
        return already_decanted(caller, "")


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def _manifest_stamp(char):
    """The manifest line as the envelope prints it: uppercase, and
    indifferent. A chart that never stood up still knew your berth."""
    from world import manifest as manifest_mod
    return (manifest_mod.designation_line(char) or "NO RECORD").upper()


def _cleanup_charcreate_ndb(caller):
    """Clean up character creation NDB data."""
    if hasattr(caller.ndb, 'charcreate_is_respawn'):
        delattr(caller.ndb, 'charcreate_is_respawn')
    if hasattr(caller.ndb, 'charcreate_old_character'):
        delattr(caller.ndb, 'charcreate_old_character')
    if hasattr(caller.ndb, 'charcreate_data'):
        delattr(caller.ndb, 'charcreate_data')
    if hasattr(caller.ndb, 'charcreate_opened_at'):
        delattr(caller.ndb, 'charcreate_opened_at')
