"""
Curtain of Death - Death Animation System for Evennia

This module provides a "dripping blood" death animation that creates
a curtain effect by progressively removing characters from a message.
Based on the elegant design that centers text in a "sea" of characters
and creates a dripping effect by removing characters in sequence.
Compatible with Evennia's messaging and delay systems.
"""

import random
from evennia.utils import delay

from world.utils.layout import get_terminal_width, strip_color_codes, windows_of


def _colorize_evennia(text):
    """Apply Evennia color codes to text for a blood-red effect."""
    # Use Evennia's color system - random red variations for blood effect
    colors = ["|r", "|R"]  # Red variations for blood effect
    
    colored = []
    for char in text:
        if char != " ":  # Don't colorize spaces
            colored.append(f"{random.choice(colors)}{char}")
        else:
            colored.append(char)
    
    colored.append("|n")  # Always reset color at the end
    return "".join(colored)


#: The sea is `▓` in the intact first frame and `█` once the curtain
#: starts to drip. DEATH_CURTAIN_SPEC calls `█` the "character used
#: during dripping" and asks for both to be blood-coloured.
SEA_INTACT = "▓"
SEA_DRIPPING = "█"


def _sea_dripping(chars):
    """Render a frame with the sea swapped to its dripping character.

    This used to be `"".join(chars).center(curtain_width, "█")`, which
    was the identity: `chars` is built at full curtain width and is only
    ever mutated in place (characters replaced by spaces, never
    removed), so `.center()` had nothing to pad and returned the string
    unchanged. The two-tone effect the comment described — a dense `█`
    sea collapsing out of a `▓` field — had never rendered once. 43
    frames, zero `█` (#2628).

    The result is not written back into `chars`: the trailing-drip pass
    finds the sea with `c == "▓"`, and mutating it here would leave that
    pass nothing to remove.
    """
    return "".join(SEA_DRIPPING if c == SEA_INTACT else c for c in chars)


def curtain_of_death(text, width=None, session=None):
    """
    Create a "dripping blood" death curtain animation.
    
    Args:
        text (str): The message to animate
        width (int, optional): Width of the display area
        session: Evennia session object for width detection
        
    Returns:
        List[str]: Animation frames
    """
    if width is None:
        width = get_terminal_width(session)
    
    # Reserve small buffer for color codes in curtain animation
    # Since we add color codes to padding blocks, we need to account for them
    curtain_width = width - 1  # Small buffer for color code overhead
    
    # Calculate visible text length (without color codes)
    visible_text = strip_color_codes(text)
    
    # For the first frame, use the text as-is (with its color codes)
    # Center it with colored blocks, but ensure total doesn't exceed width
    padding_needed = curtain_width - len(visible_text)
    
    if padding_needed <= 0:
        # Message is too long for terminal, use as-is without padding
        first_frame = text
    else:
        left_padding = padding_needed // 2
        right_padding = padding_needed - left_padding
        
        # Create colored padding blocks
        left_blocks = _colorize_evennia(SEA_INTACT * left_padding)
        right_blocks = _colorize_evennia(SEA_INTACT * right_padding)
        
        first_frame = left_blocks + text + right_blocks
    
    # For subsequent frames, work with a plain version for character removal
    plain_padded = visible_text.center(curtain_width, SEA_INTACT)
    chars = list(plain_padded)
    
    # Build the "plan": a shuffled list of (index, drop-distance) pairs
    plan = [(i, random.randint(1, i + 1)) for i in range(len(chars))]
    random.shuffle(plan)
    
    frames = [first_frame]  # First frame with proper colors
    
    # Create dripping effect by removing characters in planned sequence
    # Process every 3rd character initially for the main text removal
    # The sea characters are excluded here; `chars` holds SEA_INTACT and
    # the swap to SEA_DRIPPING happens at render time, so both are listed.
    text_chars = [i for i, c in enumerate(chars)
                  if c not in (" ", SEA_INTACT, SEA_DRIPPING)]
    
    for frame_num, (idx, _) in enumerate(plan[::3]):  # Skip every 3rd character to reduce frame count
        if chars[idx] == " ":  # Skip spaces
            continue
        chars[idx] = " "  # 'Erase' the character
        
        # After a few frames, start also removing text characters exponentially
        if frame_num > len(plan) // 6:  # Start text removal after 1/6 of main dripping
            # Exponentially increase text character removal as dripping progresses
            text_removal_rate = min(0.4, 0.05 * (frame_num - len(plan) // 6) ** 1.3)
            chars_to_remove = int(len(text_chars) * text_removal_rate)
            
            for _ in range(min(chars_to_remove, len(text_chars))):
                if text_chars:
                    text_idx = text_chars.pop(random.randint(0, len(text_chars) - 1))
                    chars[text_idx] = " "
        
        frames.append(_colorize_evennia(_sea_dripping(chars)))
    
    # Clean up any remaining text characters more gently
    # Find all remaining non-space, non-block characters (the text)
    remaining_text_chars = [i for i, c in enumerate(chars)
                            if c not in (" ", SEA_INTACT, SEA_DRIPPING)]
    
    # More gradually remove remaining text in fewer frames since most should be gone
    text_removal_frames = 4  # Reduced since most text should already be removed
    for frame_num in range(text_removal_frames):
        if not remaining_text_chars:
            break
        
        # Remove remaining text each frame 
        chars_per_frame = max(1, len(remaining_text_chars) // (text_removal_frames - frame_num + 1))
        
        for _ in range(min(chars_per_frame, len(remaining_text_chars))):
            if remaining_text_chars:
                idx = remaining_text_chars.pop(random.randint(0, len(remaining_text_chars) - 1))
                chars[idx] = " "
        
        frames.append(_colorize_evennia(_sea_dripping(chars)))

    # Add several more frames of continued dripping
    # Create trailing drip effect - scattered blocks that continue falling
    remaining_blocks = [i for i, c in enumerate(chars) if c == SEA_INTACT]    # Create 8-12 trailing frames with sparse dripping
    trailing_frames = 12
    for frame_num in range(trailing_frames):
        # Gradually remove more blocks with each frame, but not all at once
        removal_rate = 0.15 + (frame_num * 0.05)  # Start slow, speed up
        blocks_to_remove = max(1, int(len(remaining_blocks) * removal_rate))
        
        # Remove random blocks with some clustering for more organic feel
        for _ in range(min(blocks_to_remove, len(remaining_blocks))):
            if remaining_blocks:
                # Sometimes remove clustered blocks for streaky drip effect
                if random.random() < 0.3 and len(remaining_blocks) > 1:
                    # Find adjacent blocks occasionally
                    idx = random.choice(remaining_blocks)
                    adjacent = [i for i in remaining_blocks if abs(i - idx) <= 2]
                    if adjacent:
                        idx = random.choice(adjacent)
                else:
                    idx = random.choice(remaining_blocks)
                remaining_blocks.remove(idx)
                chars[idx] = " "
        
        # Create sparse frame with remaining blocks — still dripping,
        # so still the dripping sea character.
        frames.append(_colorize_evennia(_sea_dripping(chars)))
    
    # Add a few final empty frames for smooth transition
    for i in range(3):
        final_frame = " " * curtain_width
        frames.append(_colorize_evennia(final_frame))
    
    return frames


class DeathCurtain:
    """
    Creates a "dripping blood" death animation by progressively removing
    characters from a death message to create a curtain effect.
    """
    
    def __init__(self, character, message=None):
        """
        Initialize the death curtain animation.
        
        Args:
            character: The character object to send the animation to
            message (str, optional): Custom death message
        """
        self.character = character
        self.location = character.location
        
        # Create informed death message based on cause
        if message is None:
            # Always use the beautiful mixed red message for the curtain
            message = "|rA |Rred |rhaze |Rblurs |ryour |Rvision |ras |Rthe |rworld |Rslips |raway|R...|n"
        
        self.message = message

        # One curtain for each connection the dying character has, at
        # that connection's own width (#3998). An account may be in the
        # sleeve from several windows of different widths; drawn for the
        # first and sent to all, the curtain wrapped in a narrower one.
        # Owner, 2026-12-31, shown that for the `stats` panel and the
        # dying messages, with the recommendation that each window gets
        # its own width and the curtain the same treatment: "Yeah."
        # A list of pairs, not a mapping: two windows from one address
        # compare, and hash, as equal.
        windows = windows_of(character)
        self.curtains = [(connection, curtain_of_death(message, width=width))
                         for connection, width in windows
                         if connection is not None]

        # `session`, `width` and `frames` are the first connection's, as
        # they were; with nobody connected, one curtain at the default
        # width, which is what is sent while nobody is in the body.
        self.session, self.width = windows[0]
        self.frames = (self.curtains[0][1] if self.curtains
                       else curtain_of_death(message, width=self.width))
        # A wider window has more frames. The animation runs as long as
        # the longest; a curtain that has ended sends nothing more.
        self.length = max([len(frames) for _, frames in self.curtains]
                          or [len(self.frames)])
        self.current_frame = 0
        self.frame_delay = 0.05  # Start slower than before (was 0.015)
        self.delay_multiplier = 1.02  # More significant slowdown (was 1.005)
        
    def start_animation(self):
        """Start the death curtain animation."""
        # Send initial death messages before the curtain starts
        if self.location:
            # Get death cause for both messages
            death_cause = None
            if hasattr(self.character, 'get_death_cause'):
                death_cause = self.character.get_death_cause()
            
            # Send victim's initial death message
            if self.character:
                if death_cause:
                    victim_msg = f"|rYour body succumbs to {death_cause}. The end draws near...|n"
                else:
                    victim_msg = f"|rYour body fails you. The end draws near...|n"
                # Flagged, not punctuated (#2469): this line carries no
                # block characters, so the old content-sniffing filter
                # ate it and nobody ever learned what killed them.
                self.character.msg(victim_msg, death_curtain=True)
            
            # Don't send initial "dying from" message to observers - 
            # we'll send a combined death message later
        
        self.current_frame = 0
        self._show_next_frame()
        
    def _show_next_frame(self):
        """Show the next frame of the animation."""
        if self.current_frame < self.length:
            # Send current frame to the dying character
            if self.character:
                self._send_frame(self.current_frame)
            
            self.current_frame += 1
            
            # Schedule next frame with increasing delay (like original)
            delay(self.frame_delay, self._show_next_frame)
            self.frame_delay *= self.delay_multiplier
        else:
            # Animation complete, trigger death
            self._on_animation_complete()
            
    def _send_frame(self, index):
        """Send frame *index* to each connection that is in the body
        now, from that connection's own curtain.

        A connection that was not there when the curtain started (the
        player's window dropped and came back, or a second one joined)
        has a curtain drawn for it on its first frame and is sent it
        from the frame the animation has reached. One that has left is
        sent nothing. While nobody is in the body the frame goes to the
        character, as it always did.
        """
        in_the_body = self.character.sessions.all()
        if not in_the_body:
            if index < len(self.frames):
                self.character.msg(self.frames[index], death_curtain=True)
            return
        for connection in in_the_body:
            frames = self._curtain_for(connection)
            if index < len(frames):
                self.character.msg(frames[index], death_curtain=True,
                                   session=connection)

    def _curtain_for(self, connection):
        """The curtain drawn for *connection*, drawing one if it has
        none yet. By identity: sessions compare equal by address."""
        for known, frames in self.curtains:
            if known is connection:
                return frames
        frames = curtain_of_death(self.message,
                                  width=get_terminal_width(connection))
        self.curtains.append((connection, frames))
        return frames

    def _on_animation_complete(self):
        """Finish the curtain: transition the character, then tell the room.

        ORDER MATTERS, and it used to be the wrong way round (#2629).

        The room announcement ran FIRST and unguarded — an import, a
        `get_death_cause_template` lookup, and a broadcast — while the
        actual death-state transition sat inside `except Exception`. So
        the cosmetic half was guaranteed to run and could abort the
        method, and the irreversible half was best-effort.

        A raise anywhere in the announcement meant
        `start_death_progression` was never reached. `at_death` has
        already set `db.death_processed = True` by this point and
        returns early on it forever, so nothing retried: the body stayed
        puppeted in the room with DeathCmdSet, no corpse, no archive,
        and `at_post_login` auto-puppeted the player straight back into
        it.

        `sweep_wedged_deaths` (#2932) now recovers that at the next boot,
        which turns "permanent" into "wedged until the next reload". A
        backstop is not a reason to keep the order inverted: doing the
        transition first means the cosmetic failure costs a death
        message, not a corpse.

        The guard on the transition is kept deliberately (#469) — the
        animation chain must finish either way — and the announcement
        now has one of its own for the same reason.
        """
        # --- the irreversible half, first -------------------------
        try:
            from .death_progression import start_death_progression
            script = start_death_progression(self.character)

            from world.combat.debug import get_splattercast
            get_splattercast().msg(
                f"DEATH_CURTAIN: Death progression started for "
                f"{self.character.key}, script: {script}"
            )
        except Exception as e:  # noqa: BLE001 — see docstring (#469)
            # Loud in BOTH tiers. Splattercast is a game channel nobody
            # greps after the fact; a wedged death needs to reach the
            # server log, where `sweep_wedged_deaths` failing to catch
            # it can be traced.
            from evennia.utils import logger
            logger.log_err(
                f"DEATH_CURTAIN: death progression failed to start for "
                f"{getattr(self.character, 'key', '?')}: {e}"
            )
            from world.combat.debug import get_splattercast
            get_splattercast().msg(
                f"DEATH_CURTAIN_ERROR: Failed to start death progression "
                f"for {getattr(self.character, 'key', '?')}: {e}"
            )

        # --- the cosmetic half, guarded ---------------------------
        # Species-aware (#356 follow-up): rats don't "clutch their
        # chest" or "gasp" — the lookup routes to species overrides for
        # the few cause-cells that need rat-flavored prose; the rest
        # fall through to the human default, which works for any small
        # mammal ("eyes lose focus", "charred form crumples", etc.).
        if not self.location:
            self._finish_a_beheading()
            return
        try:
            from world.identity_utils import msg_room_identity
            from world.medical.medical_messages import (
                get_death_cause_template,
            )

            death_cause = None
            if hasattr(self.character, "get_death_cause"):
                death_cause = self.character.get_death_cause()
            species = getattr(
                getattr(self.character, "db", None), "species", None,
            )
            msg_room_identity(
                acting=(),
                location=self.location,
                template=get_death_cause_template(death_cause, species),
                char_refs={"actor": self.character},
                exclude=[self.character],
            )
        except Exception as e:  # noqa: BLE001 — a lost eulogy is not a lost corpse
            from evennia.utils import logger
            logger.log_err(
                f"DEATH_CURTAIN: death announcement failed for "
                f"{getattr(self.character, 'key', '?')}: {e}"
            )
        self._finish_a_beheading()

    def _finish_a_beheading(self):
        """A beheading has no death window (#3835): the corpse now.

        Last, after the transition has started and the room has been
        told the cause, so the order the docstring above insists on
        holds: a failure here costs nothing that had to happen, and the
        script's own next tick completes the death instead.
        """
        try:
            from .death_progression import complete_a_beheading
            complete_a_beheading(self.character)
        except Exception as e:  # noqa: BLE001 — the tick is the backstop
            from evennia.utils import logger
            logger.log_err(
                f"DEATH_CURTAIN: a beheading was not completed at once "
                f"for {getattr(self.character, 'key', '?')}: {e}"
            )


def show_death_curtain(character, message=None):
    """
    Convenience function to show the death curtain animation.
    
    Args:
        character: The character object to show the animation to
        message (str, optional): Custom death message
    """
    curtain = DeathCurtain(character, message)
    curtain.start_animation()