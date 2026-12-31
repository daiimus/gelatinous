"""
Death Progression Script - Time-Delayed Death System

This script creates a dramatic window between death and final death,
allowing for medical intervention and creating suspenseful RP opportunities.

The system works as follows:
1. Character "dies" - death curtain plays, they enter dying state
2. Timer begins with periodic progression messages
3. Other characters can attempt revival during this window
4. After time expires, final death occurs (permanent until manual revival)

Duration is configurable via DEATH_PROGRESSION_DURATION in world/combat/constants.py:
- Default: 90 seconds (1.5 minutes) - provides RP and revival window
- Testing: Can be reduced to 30 or 60 seconds for faster iteration

This creates urgency for medical response while making death less instantaneous.
"""

from evennia import DefaultScript
from evennia.utils import delay, logger
from world.combat.debug import get_splattercast
from world.combat.constants import (
    DEATH_PROGRESSION_DURATION,
    DEATH_PROGRESSION_CHECK_INTERVAL,
    DEATH_PROGRESSION_MESSAGE_COUNT,
)
import random
import time
import re


def _get_terminal_width(session=None):
    """Get terminal width from session, defaulting to 78 for MUD compatibility."""
    if session:
        try:
            detected_width = session.protocol_flags.get("SCREENWIDTH", [78])[0]
            return max(60, detected_width)  # Minimum 60 for readability
        except (IndexError, KeyError, TypeError):
            pass
    return 78


def _strip_color_codes(text):
    """Remove Evennia color codes from text to get actual visible length."""
    # Remove all |x codes (where x is any character) - same pattern as death curtain
    return re.sub(r'\|.', '', text)


def _center_text(text, width=None, session=None):
    """Center text using same approach as curtain_of_death.py for consistency."""
    if width is None:
        width = _get_terminal_width(session)
    
    # Use same width calculation as curtain for consistent centering
    # Reserve small buffer for color codes like the curtain does
    message_width = width - 1  # Match curtain_width calculation
    
    # Split into lines and center each line - same as curtain
    lines = text.split('\n')
    centered_lines = []
    
    for line in lines:
        if not line.strip():  # Empty line
            centered_lines.append("")
            continue
            
        # Calculate visible text length (without color codes) - same as curtain
        visible_text = _strip_color_codes(line)
        
        # Use Python's built-in center method for proper centering - same as curtain  
        centered_visible = visible_text.center(message_width)
        
        # Calculate the actual padding that center() applied
        padding_needed = message_width - len(visible_text)
        left_padding = padding_needed // 2
        
        # Apply the same left padding to the original colored text
        centered_line = " " * left_padding + line
        centered_lines.append(centered_line)
    
    return '\n'.join(centered_lines)


class DeathProgressionScript(DefaultScript):
    """
    Script that manages the time-delayed death progression.
    
    Attached to a character who is dying but not yet permanently dead.
    Provides a window for medical intervention and creates dramatic tension.

    Lifecycle (#501 §6.2):
    - CREATED by start_death_progression() when a character crosses
      the death threshold (idempotent — returns existing script).
    - TERMINATES via medical revival, via completion (corpse +
      transition), or self-cleanup on an invalid character.
    - SURVIVES reload (persistent Script); progression math is
      already wall-clock (db.start_time), so a reload doesn't skew
      the revival window.  at_start re-asserts the check interval.
    """
    
    def at_msg_send(self, text=None, to_obj=None, **kwargs):
        """
        Called when this script sends a message to someone via msg().
        
        This hook is required for scripts that are passed as from_obj to character.msg().
        Since we send death progression messages with from_obj=self, Evennia calls this
        method to allow the script to intercept or modify outgoing messages.
        
        Args:
            text: The message text being sent
            to_obj: The object receiving the message
            **kwargs: Additional message parameters
            
        Returns:
            None - allows message to be sent normally
        """
        # We don't need to intercept or modify messages, just allow them to pass through
        pass
    
    def at_script_creation(self):
        """Initialize the death progression script."""
        self.key = "death_progression"
        self.desc = f"Time-delayed death progression for {self.obj.key}"
        self.persistent = True
        self.autostart = True  # Can use autostart since we'll use self.obj
        
        # Death progression timing - now configurable via constants
        self.db.total_duration = DEATH_PROGRESSION_DURATION
        
        # Calculate message intervals dynamically based on duration and message count
        # This ensures messages are evenly distributed regardless of total duration
        interval_spacing = DEATH_PROGRESSION_DURATION // DEATH_PROGRESSION_MESSAGE_COUNT
        self.db.message_intervals = [
            interval_spacing * i for i in range(1, DEATH_PROGRESSION_MESSAGE_COUNT + 1)
        ]
        
        self.db.start_time = time.time()
        self.db.messages_sent = []
        self.db.can_be_revived = True
        
        # Start the progression interval - use configurable check interval
        self.interval = DEATH_PROGRESSION_CHECK_INTERVAL
        
        # Debug logging
        splattercast = get_splattercast()
        splattercast.msg(
            f"DEATH_PROGRESSION: Script at_script_creation for {self.obj.key} "
            f"(duration: {DEATH_PROGRESSION_DURATION}s, "
            f"interval: {DEATH_PROGRESSION_CHECK_INTERVAL}s, "
            f"messages: {DEATH_PROGRESSION_MESSAGE_COUNT})"
        )
        
    def at_server_start(self):
        """Re-arm the timer on any boot that had no clean shutdown.

        Same lifecycle gap as `MedicalScript` (#2938 / #3075): a Script's
        timer is `ndb._task`, Evennia's `_pause_task` records
        `db._paused_time` only if a task existed at shutdown, and
        `_unpause_task` re-arms only if it is set.  A crash or kill
        inside the death window therefore left this script
        `db_is_active=True` with no timer -- the body dead, no corpse
        ever spawned, the sleeve never processed, forever.
        `sweep_wedged_deaths` cannot see that case: it restarts a
        progression that never STARTED, and treats an existing script
        row as proof the progression is running.

        `start()` is idempotent, so on a clean reload -- where
        `_unpause_task` has already re-armed -- this is a no-op.
        Evennia's own hook, public API, no framework patch.
        """
        # ONLY re-arm a script that is supposed to be running.  Evennia
        # calls this hook for INACTIVE scripts too (`manager.py`:
        # `for script in self.filter(db_is_active=False): at_server_start()`),
        # and an unconditional `start()` resurrected scripts that were
        # deliberately stopped -- the medical tick stops-but-preserves on
        # death "for potential revival", and that row came back ticking on
        # the next reload.  `db_is_active` IS the "should be running"
        # signal, so gating on it still catches the crash case this hook
        # exists for (active, but no `ndb._task` after an unclean
        # shutdown) while leaving deliberate stops alone.
        if not self.db_is_active:
            return
        self.start()

    def at_start(self):
        """Called when script starts.

        Re-asserts the check interval from constants (#501 Phase 2:
        persisted scripts never trust persisted config).
        """
        character = self.obj
        if not character:
            self.stop()
            return
        if self.interval != DEATH_PROGRESSION_CHECK_INTERVAL:
            # `start(interval=...)`, not `restart(...)` (#2592). No
            # Evennia Script has a `restart` method — `DefaultScript`
            # exposes start / stop / pause / unpause, and `start` is
            # documented as "Start/Unpause timer component, optionally
            # with new values", which is exactly this. The old call was
            # an AttributeError, so the #501 Phase 2 guarantee that a
            # persisted script never trusts persisted config was
            # guaranteed to raise the first time it was needed.
            #
            # Calling `start()` from inside `at_start` DOES re-enter the
            # hook once (`_start_task` invokes it at scripts.py:254),
            # but the second pass finds the interval already correct and
            # does not call `start()` again — so it terminates after one
            # extra pass rather than recursing. Verified by test.
            self.start(interval=DEATH_PROGRESSION_CHECK_INTERVAL)
            
        # Log start of death progression with configurable duration
        splattercast = get_splattercast()
        duration_minutes = DEATH_PROGRESSION_DURATION / 60
        splattercast.msg(
            f"DEATH_PROGRESSION: Started for {character.key} - "
            f"{duration_minutes:.1f} minute revival window"
        )
            
        # Send initial dying message. Not for a beheading (#3835): it
        # tells the player there may still be time for intervention,
        # one moment before the closing lines.
        if not is_beheaded(character):
            self._send_initial_message()
        
    def at_repeat(self):
        """Called every DEATH_PROGRESSION_CHECK_INTERVAL seconds during death progression."""
        character = self.obj
        if not character:
            # Log cleanup for invalid character
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_SCRIPT_CLEANUP: Stopping and deleting death progression script (invalid character)")
            self.stop()
            self.delete()
            return
            
        current_time = time.time()
        elapsed = current_time - self.db.start_time
        
        # Debug logging
        splattercast = get_splattercast()
        splattercast.msg(f"DEATH_PROGRESSION: at_repeat for {character.key}, elapsed: {elapsed:.1f}s")
        
        # Check if medical conditions have been resolved and character should be revived
        # A beheading is a death, not a dying (#3835): no revival check
        # and no dying messages. The curtain completes it the moment it
        # has told the room (`complete_a_beheading`). This is the
        # backstop one tick later, for a completion that never ran: a
        # reload in between, or a raise on the curtain's side. Not on
        # the first tick, which Evennia fires as the script starts and
        # which would build the corpse before the room is told.
        if is_beheaded(character):
            if elapsed >= self.interval:
                self._complete_death_progression()
            return
        if self._check_medical_revival_conditions(character):
            self._handle_medical_revival()
            return
        
        # Check if we should send a progression message
        for interval in self.db.message_intervals:
            if interval not in self.db.messages_sent and elapsed >= interval:
                self._send_progression_message(interval)
                self.db.messages_sent.append(interval)
                
        # Check if death progression is complete
        if elapsed >= self.db.total_duration:
            self._complete_death_progression()
            
    def _check_medical_revival_conditions(self, character):
        """
        Check if the character's medical state has improved enough to warrant revival.
        This integrates with the existing medical system.
        
        Args:
            character: The character to check
            
        Returns:
            bool: True if character should be revived due to medical improvement
        """
        if not hasattr(character, 'medical_state') or not character.medical_state:
            return False
            
        medical_state = character.medical_state
        
        # Check if the character is no longer dead according to medical system
        if not medical_state.is_dead():
            # Medical treatment has resolved the fatal conditions!
            return True
            
        # Additional checks for improvement trends could go here
        # For example: blood level increasing, organ HP being restored, etc.
        
        return False
        
    def _handle_medical_revival(self):
        """Handle revival due to successful medical intervention."""
        character = self.obj
        if not character:
            return
            
        # Log medical revival
        splattercast = get_splattercast()
        elapsed = time.time() - (self.db.start_time or time.time())
        splattercast.msg(f"MEDICAL_REVIVAL: {character.key} revived by medical treatment after {elapsed:.1f}s")
        splattercast.msg(f"DEATH_SCRIPT_CLEANUP: Stopping and deleting death progression script for {character.key} (medical revival)")

        # Medical revival messages
        character.msg(
            "|gThe medical treatment takes effect! You feel life returning to your body.|n\n"
            "|gYou have been pulled back from death's door by skilled medical intervention.|n",
            from_obj=self
        )
        
        if character.location:
            from world.identity_utils import msg_room_identity
            msg_room_identity(
                acting=(),
                location=character.location,
                template="|g{actor} responds to medical treatment and returns from the brink of death!|n",
                char_refs={"actor": character},
                exclude=[character],
            )
            
        # Restore character to living state
        if hasattr(character, 'remove_death_state'):
            character.remove_death_state()
            
        # Stop and delete the death progression script
        self.stop()
        self.delete()
            
    def _is_player_character(self):
        """Return True when the dying character is a PC (has an account).

        Issue #356 follow-up: the dying-experience prose (this
        progression's signature surreal monologue about chewing-gum
        time, hold music from the unemployment office, etc.) is
        heavy-humanoid and reads as nonsense for NPC species like
        rats.  Players never *play* a rat — rats are NPC-only — so
        the prose surface is always either a humanoid PC (for whom
        the prose works) or a non-player NPC (for whom we should
        skip the prose entirely).  The death timer + corpse spawn
        still fire either way; this gate only suppresses the
        verbose player-facing prose.
        """
        character = self.obj
        if character is None:
            return False
        return getattr(character, "account", None) is not None

    def _send_initial_message(self):
        """Send the initial message when death progression begins."""
        character = self.obj
        if not character:
            return
        if not self._is_player_character():
            return
            
        # Message to the dying character - use exact same approach as curtain DEATH message
        # Get session for proper width detection, just like curtain of death does
        session = None
        if hasattr(character, 'sessions') and character.sessions.all():
            session = character.sessions.all()[0]
        
        # Get width using the same function as curtain of death
        width = _get_terminal_width(session)
        
        # Use same width calculation as curtain for consistent centering
        # Reserve small buffer for color codes like the curtain does
        message_width = width - 1  # Match curtain_width calculation
        
        # Use exact same pattern as curtain: "|r" + text.center(message_width) + "|n"
        dying_line1 = "|R" + "You hover at the threshold between life and death.".center(message_width) + "|n"
        dying_line2 = "|r" + "Your essence flickers like a candle in the wind...".center(message_width) + "|n"
        dying_line3 = "|R" + "There may still be time for intervention.".center(message_width) + "|n"
        
        # Send each line separately with line breaks
        centered_dying_msg = dying_line1 + "\n" + dying_line2 + "\n" + dying_line3 + "\n"
        character.msg(centered_dying_msg, from_obj=self)
        
        # Don't send observer messages - they were overwhelming and redundant
        # The death curtain already provides a vivid death notification
            
    def _send_progression_message(self, interval):
        """Send a message at specific intervals during death progression."""
        character = self.obj
        if not character:
            return
        if not self._is_player_character():
            return
            
        # Calculate remaining time
        elapsed = time.time() - self.db.start_time
        remaining = self.db.total_duration - elapsed
        minutes_remaining = int(remaining / 60)
        
        # Calculate which message index to use based on interval position
        # This ensures messages scale with duration
        try:
            message_index = self.db.message_intervals.index(interval)
        except (ValueError, AttributeError):
            message_index = len(self.db.message_intervals) - 1  # Default to last message
        
        # Get all messages as a list
        messages_list = self._get_progression_messages()
        
        # Use modulo to ensure we don't exceed available messages
        message_data = messages_list[message_index % len(messages_list)]
        
        # Send message to dying character with death progression script as from_obj
        character.msg(message_data["dying"], from_obj=self)
        
        # Skip observer messages during progression - they tick too fast and overwhelm
            
        # Log progression
        splattercast = get_splattercast()
        splattercast.msg(f"DEATH_PROGRESSION: {character.key} at {interval}s (msg {message_index + 1}/{len(messages_list)}) - {minutes_remaining}m remaining")
            
    def _get_progression_messages(self):
        """Get the progression messages as an ordered list."""
        return [
            {  # Message 0 - First progression message
                "dying": "|nTime becomes elastic, like chewing gum stretched between your teeth, and the fluorescent lights are humming a song you remember from childhood but can't quite place. The edges of everything are soft now, melting like crayons left in a hot car, and you're floating in this warm red soup that tastes like copper pennies and your mother's disappointment. The clock on the wall is ticking backwards and each second is a small death, a tiny funeral for the person you were just a moment ago. You can taste colors now, hear the weight of silence, feel the texture of your own heartbeat as it stumbles through its final choreography. Someone is playing a violin made of broken dreams in the distance, and the melody sounds suspiciously like that hold music from the unemployment office. Your teeth feel loose in your skull, like Chiclets rattling in a box that someone keeps shaking just to hear the sound.|n\n",
                "observer": "|n{name}'s eyes roll back, showing only whites.|n"
            },
            {  # Message 1
                "dying": "|nYou're sinking through the floor now, through layers of concrete and earth and forgotten promises, and the voices above sound like they're speaking underwater. Everything tastes like iron and regret. Your body feels like it belongs to someone else, some stranger whose story you heard in a bar once but never really believed. The pain has become philosophical, an abstract concept that your meat vessel is interpreting through nerve endings that no longer quite remember their job. You're watching your life insurance policy come to life, literally, walking around the room in a three-piece suit made of your own skin, calculating actuarial tables with your dying breath. The wallpaper is breathing now, in and out, like the lungs of some massive beast that swallowed your apartment whole. Your fingernails taste like the metal part of pencil erasers, and somewhere a cash register is tallying up the cost of your accumulated mistakes.|n\n",
                "observer": "|n{name}'s breathing becomes shallow and erratic.|n"
            },
            {  # Message 2
                "dying": "|nThe world is a television with bad reception and someone keeps changing the channels. Static. Your grandmother's kitchen. Static. That time you nearly drowned. Static. The taste of blood and birthday cake and the sound of someone crying who might be you but probably isn't, because you're somewhere else now, somewhere darker. Your consciousness is a drunk driver careening through memories it doesn't own anymore, sideswiping moments that belonged to other people, other versions of yourself that died small deaths every day until this final, grand production. The static tastes like Saturday mornings and broken promises. The remote control is made of your own ribs, and every channel change cracks another bone in your chest. Your eyeballs feel like they're dissolving into television snow, white noise with a hint of desperation and the aftertaste of commercial jingles.|n\n",
                "observer": "|n{name} makes a low, rattling sound in their throat.|n"
            },
            {  # Message 3
                "dying": "|nYou're watching yourself from the ceiling corner like a security camera recording the most boring crime ever committed. That body down there, that meat puppet with your face, is leaking life like a punctured water balloon. And you're thinking, this is it? This is the grand finale? This wet, messy, disappointing finale? Your ghost is already filling out paperwork in triplicate, applying for unemployment benefits in the afterlife, wondering if death comes with dental coverage. The irony tastes like pennies and pharmaceutical advertisements. The ceiling tiles are counting down in languages you've never heard, and your soul is doing inventory on a warehouse full of unused potential. Your shadow is packing its bags, ready to find employment with someone who might actually cast an interesting silhouette.|n\n",
                "observer": "|n{name}'s skin takes on a waxy, gray pallor.|n"
            },
            {  # Message 4
                "dying": "|nMemory becomes a kaleidoscope where every piece is broken glass and every turn cuts deeper. You taste the last cigarette you ever smoked, feel the first hand you ever held, hear the last lie you ever told, and it's all happening simultaneously in this carnival of consciousness where the rides are broken and the music is playing backward. Your neurons are firing their final clearance sale—everything must go, rock-bottom prices on experiences you can't even remember having. The carousel horses are bleeding carousel blood and the cotton candy tastes like regret. The funhouse mirrors are showing you every version of yourself you never became, and they're all pointing and laughing at the version you did. Your thoughts are circus peanuts dissolving on your tongue, artificially flavored and ultimately disappointing.|n\n",
                "observer": "|n{name}'s fingers twitch spasmodically.|n"
            },
            {  # Message 5
                "dying": "|nThe darkness isn't dark anymore; it's every color that doesn't have a name, every sound that was never made, every word that was never spoken. You're dissolving into the spaces between seconds, becoming the pause between heartbeats, the silence between screams. And it's beautiful and terrible and completely, utterly ordinary. Your soul is a closing-time bar where the lights have come on and everyone can see exactly how pathetic they really are, but the bartender is Death and she's not calling last call — she's calling first call for the next shift. The jukebox is playing your theme song, but it's off-key and the record keeps skipping on the part where you were supposed to matter. Your consciousness is a newspaper blowing down an empty street at 3 AM, full of yesterday's problems and tomorrow's disappointments.|n\n",
                "observer": "|n{name}'s body convulses once, violently.|n"
            },
            {  # Message 6
                "dying": "|nYou're a radio losing signal, static eating away at the song of yourself until there's nothing left but the spaces between the notes. The pain is gone now, replaced by this vast emptiness that feels like Sunday afternoons and unfinished conversations and all the things you meant to say but never did. Your thoughts are evaporating like water on hot asphalt, leaving behind these weird mineral deposits of memory that taste like childhood and smell like hospitals. The static between radio stations sounds like your mother's voice reading you the phone book. Your bones are tuning forks that no longer vibrate at the right frequency, and your blood has become elevator music for a building that's being demolished. The antenna of your soul is bent and rusty, receiving only test patterns from a broadcasting system that went off the air decades ago.|n\n",
                "observer": "|n{name} lies perfectly still except for the barely perceptible rise and fall of their chest.|n"
            },
            {  # Message 7
                "dying": "|nYou're becoming weather now, becoming the wind that carries other people's secrets, the rain that washes away their sins. You're evaporating into stories that will never be told, jokes that will never be finished, dreams that will never be dreamed. And it's okay. It's all okay. Everything is okay in this place between places. Your consciousness is a going-out-of-business sale where everything is marked down 90%, but nobody wants to buy your used thoughts, your secondhand emotions, your clearance-rack dreams. The clouds are made of your exhaled words, and it's starting to rain all the conversations you never had. Your temperature is dropping to match the ambient disappointment of the universe, and your pulse is keeping time with a metronome that's winding down like a broken music box.|n\n",
                "observer": "|n{name}'s breathing has become so faint it's almost imperceptible.|n"
            },
            {  # Message 8
                "dying": "|nThe last thoughts are like photographs burning in a fire, curling at the edges before disappearing into ash. You remember everything and nothing. You are everyone and no one. The boundary between self and not-self becomes as meaningless as the difference between Tuesday and the color blue. Your identity is melting like ice cream in hell—sweet and messy and ultimately disappointing, leaving behind sticky residue that attracts flies and regret. The photographs in your memory are developing in reverse, turning back into silver and chemicals and possibility. Your name tastes like alphabet soup that's gone cold, and your fingerprints are evaporating off your fingers like steam from a cup of coffee nobody wants to drink. The mirror in your mind has cracked down the middle, and both halves are reflecting someone you've never met.|n\n",
                "observer": "|n{name}'s lips have turned blue.|n"
            },
            {  # Message 9
                "dying": "|nYou're the echo of an echo, the shadow of a shadow, the dream that someone else is forgetting. The darkness isn't coming for you anymore because you ARE the darkness, you are the silence, you are the space where something used to be. And in this final moment of dissolution, you understand everything and nothing at all. Your last coherent thought is wondering if this is how mayonnaise feels when it expires—this slow dissolution into component parts that never really belonged together anyway. The universe is yawning, and you're the sound it makes between sleeping and waking, the pause before the snooze button gets hit for the final time. Your existence is a receipt from a store that went out of business, crumpled in the pocket of a coat you never liked but wore anyway because it was practical.|n\n",
                "observer": "|n{name} doesn't appear to be breathing anymore.|n"
            },
            {  # Message 10 - Final progression message
                "dying": "|n...so tired... ...so very... ...tired... ...the light is... ...warm... ...like being... ...held... ...you can hear... ...laughter... ...from somewhere... ...safe... ...you're not... ...scared anymore... ...just... ...tired... ...tell them... ...tell them... ...you tried... ...but... ...so tired... ...|n\n",
                "observer": "|n{name} lies motionless, their body completely still.|n"
            }
        ]
        
    def _complete_death_progression(self):
        """Complete the death progression - character is now permanently dead."""
        character = self.obj
        if not character:
            self.stop()
            self.delete()
            return
            
        # Mark as permanently dead
        self.db.can_be_revived = False
        
        # Send final death messages - use exact same approach as curtain DEATH message
        # Get session for proper width detection, just like curtain of death does
        session = None
        if hasattr(character, 'sessions') and character.sessions.all():
            session = character.sessions.all()[0]
        
        # Get width using the same function as curtain of death
        width = _get_terminal_width(session)
        
        # Use same width calculation as curtain for consistent centering
        # Reserve small buffer for color codes like the curtain does
        message_width = width - 1  # Match curtain_width calculation
        
        # Use exact same pattern as curtain: "|r" + text.center(message_width) + "|n"
        final_line1 = "|R" + "The darkness claims you completely...".center(message_width) + "|n"
        final_line2 = "|r" + "Your consciousness fades into the void.".center(message_width) + "|n"

        # Send each line with line breaks — PC-only; NPCs skip the
        # verbose human-perspective prose.  See ``_is_player_character``.
        if self._is_player_character():
            centered_final_msg = final_line1 + "\n" + final_line2 + "\n"
            character.msg(centered_final_msg, from_obj=self)
        
        # Send final death rattle to observers - this is the transition to permanent death
        if character.location:
            from world.identity_utils import msg_room_identity
            msg_room_identity(
                acting=(),
                location=character.location,
                template="|r{actor}'s form grows utterly still, life's final spark extinguished forever.|n",
                char_refs={"actor": character},
                exclude=[character],
            )
            
        # Apply final death state (if not already done)
        if hasattr(character, 'apply_final_death_state'):
            character.apply_final_death_state()
        
        # Note: Medical script cleanup now happens in _complete_death_progression
        # before teleport to prevent hook spam
            
        # A procedure still in flight on the body (a brain install started
        # late in the window) must not resolve onto the archived husk and
        # eat the donor organ (#3248 review): clear it now; its chart step
        # records why.
        try:
            from world.medical.procedures import interrupt_procedure
            interrupt_procedure(character, reason="the window closed")
        except Exception:  # noqa: BLE001 — never block the transition
            pass
        # Complete death progression - corpse creation and character transition
        self._handle_corpse_creation_and_transition(character)
            
        # Log completion
        splattercast = get_splattercast()
        splattercast.msg(f"DEATH_PROGRESSION: {character.key} completed - corpse created, character transitioned")
        splattercast.msg(f"DEATH_SCRIPT_CLEANUP: Stopping and deleting death progression script for {character.key}")
            
        # Stop and delete the script to clean up completely. Corpse
        # creation/character transition can cascade-delete this script
        # first, and stopping an already-deleted script raises on its
        # id-less attribute handler (seen live 2026-07-06/07) — guard
        # on pk, the same idiom Evennia core uses in Script.delete().
        if self.pk:
            self.stop()
            self.delete()

    def _handle_corpse_creation_and_transition(self, character):
        """
        Complete the death progression by creating corpse and transitioning character.
        This separates the dead character object from the corpse object for investigation.
        """
        try:
            # 0. The post's per-shift record of a slot keeper. A return of an
            # archived body restores that body's OWN imprint (below); this
            # copy serves only the blueprint rebuild of a body that
            # predates archiving, and only when the keeper's own sleeve
            # policy pays (#3667). One writer since #3424.
            try:
                from world.souls.posts import snapshot_imprint
                snapshot_imprint(character)
            except Exception:  # noqa: BLE001 — the imprint never blocks death
                pass

            # EVERYONE gets an imprint, not just post-holders. A player's
            # flash clone reads it to carry forward who they knew, on the
            # same terms and through the same code as an NPC resleeve
            # (#2188). Stored on the body itself, which is archived
            # rather than deleted — when backups move to the insurer,
            # this is a relocation, not a rewrite.
            try:
                from world import imprint as imprint_mod
                character.db.imprint = imprint_mod.capture(character)
            except Exception:  # noqa: BLE001 — the imprint never blocks death
                pass

            # The LIVE cause, not the attribute (#2593).
            #
            # `character.db.death_cause` is not written until the corpse
            # is built ten lines below, so this read was always ahead of
            # both writers: a first death emitted "(unknown)". And
            # because nothing clears the attribute, a character who died
            # a SECOND time emitted the PREVIOUS death's cause — worse
            # than unknown, because it is confidently wrong.
            #
            # `get_death_cause()` derives it from the medical state,
            # which is exactly what the corpse constructor calls, so the
            # signal and the corpse now agree. The stale attribute is
            # deliberately NOT used as a fallback: "unknown" is honest,
            # last death's cause is not.
            try:
                from world import wsis
                try:
                    cause = character.get_death_cause()
                except Exception:  # noqa: BLE001 — unreadable state
                    cause = None
                wsis.emit("death", character.location,
                          note=f"{getattr(character, 'key', '?')} "
                               f"({cause or 'unknown'})")
            except Exception:  # noqa: BLE001 — never block a death
                pass

            # 1. Create corpse object with forensic data
            corpse = self._create_corpse_from_character(character)
            
            # 2. Get account and session before unpuppeting
            account = character.account
            session = None
            if account and account.sessions.all():
                session = account.sessions.all()[0]
            
            # 3. Transition character out of play (includes unpuppeting now)
            self._transition_character_to_death(character)

            # 3b. Link the tombstone to the body (spec §9): the archive above
            # engraved the record; the corpse ref is an internal key that goes
            # stale once the world removes the body — by design. The account
            # is the pre-unpuppet capture, or the ownership record for a
            # player who was offline (the archive resolved its owner the same
            # way, #3667); NPCs (no owner) no-op inside.
            try:
                from world.death_records import stamp_corpse
                from world.ownership import owning_account
                stamp_corpse(character, corpse,
                             account=account or owning_account(character))
            except Exception:  # noqa: BLE001 — the memorial never blocks death
                pass


            # 4. Initiate character creation for account
            if account and session:
                self._initiate_new_character_creation(account, character, session)
                
            # 5. Log the transition
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_COMPLETION: {character.key} -> Corpse created, character transitioned")
                
        except Exception as e:
            # Deliberate guard (#469): completion runs from at_repeat,
            # so an uncaught error here would leave the script alive
            # and retrying every tick — spawning a partial corpse each
            # time.  Containing it means the progression always
            # terminates; worst case is "archived without a corpse".
            # Logged to the audit file AND the server log (traceback)
            # so the failure is loud, just not player-breaking.
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_COMPLETION_ERROR: {getattr(character, 'key', '?')} - {e}")
            logger.log_trace(
                f"Death completion failed for {getattr(character, 'key', '?')}"
            )

    def _create_corpse_from_character(self, character):
        """Create a corpse object that preserves forensic data from the character."""
        from evennia import create_object
        from world.anatomy import get_species_corpse_name
        import time

        # Determine source species (default to human) so the corpse's
        # decay-modulated key reflects the deceased's anatomy.
        species = character.db.species or "human"
        initial_key = get_species_corpse_name(species, "fresh")

        # Create corpse object using specialized Corpse typeclass
        corpse = create_object(
            typeclass="typeclasses.corpse.Corpse",
            key=initial_key,  # Species-aware, decay-modulated anonymous name
            location=character.location
        )

        # The Corpse typeclass automatically sets up most properties in at_object_creation()
        # Just need to transfer the specific forensic data from this character

        # Propagate species to the corpse so decay updates and any organ /
        # severed-part creation downstream can stay species-consistent.
        corpse.db.species = species

        # Transfer forensic data for investigation
        corpse.db.original_character_name = character.key
        corpse.db.original_character_dbref = character.dbref
        corpse.db.original_account_dbref = character.account.dbref if character.account else None
        corpse.db.death_time = time.time()
        # Species-neutral fallback when the character has no authored
        # ``db.desc``.  The previous "A person." hardcoded humanoid
        # vocabulary; "A body." is neutral and works for any species
        # without leaking species-specific tokens into corpse prose
        # for misclassified / unknown species.  Spawned characters get
        # a real desc via ``apply_random_flavor``; this only fires when
        # the desc was somehow stripped.
        corpse.db.physical_description = (
            character.db.desc if character.db.desc is not None else "A body."
        )
        
        # Store identity data for identity-aware corpse description.
        # ``sleeve_uid`` is an AttributeProperty under category="identity", so
        # ``character.db.sleeve_uid`` is always None — must read the property.
        corpse.db.sleeve_uid = character.sleeve_uid
        corpse.db.sdesc_at_death = character.get_sdesc() if hasattr(character, 'get_sdesc') else character.key

        # Snapshot the wearer's identity-signature axes at the moment of
        # death so the corpse's Apparent UID matches the disguise the
        # character died in.  Everything carried moves to
        # ``corpse.contents``; which of it was WORN is recorded below
        # (``worn_at_death``), and :meth:`Corpse.get_worn_items` reads
        # that record whenever the signature is read (#3831).
        corpse.db.height_override = character.db.height_override
        corpse.db.build_override = character.db.build_override
        corpse.db.keyword_override = character.db.keyword_override
        # Record the original Apparent UID so observers who recognised
        # the deceased can still match the corpse before any loot
        # disturbs its presentation.  Also snapshot the full identity
        # signature tuple (spec L808, L1015) so forensic consumers can
        # reconstruct the component axes — the hash alone is one-way.
        try:
            from world.identity import get_apparent_uid, get_identity_signature
            corpse.db.signature_at_death = get_identity_signature(character)
            corpse.db.apparent_uid_at_death = get_apparent_uid(character)
        except (AttributeError, TypeError, ValueError):
            corpse.db.signature_at_death = None
            corpse.db.apparent_uid_at_death = None

        # Spec L1597: clear all live overrides on the dead Character
        # AFTER the snapshot above has captured them.  Order matters —
        # snapshotting first preserves the death-moment disguise on the
        # corpse; clearing after ensures the Character object carries no
        # stale disguise state into limbo or any future
        # resurrection/clone consumer.
        # Deliberate stage guard (#469): an override-clearing bug must
        # not abort corpse construction below (item transfer, wounds).
        try:
            from commands.CmdCharacter import _clear_all_overrides
            _clear_all_overrides(character)
        except Exception as e:
            splattercast = get_splattercast()
            splattercast.msg(
                f"DEATH_OVERRIDE_CLEAR_ERROR: {getattr(character, 'key', '?')} - {e}"
            )
        
        # Preserve character appearance data for proper corpse display
        corpse.db.original_gender = getattr(character, 'gender', 'neutral')
        corpse.db.original_skintone = character.db.skintone
        
        # Transfer medical/death data if available
        if hasattr(character, 'medical_state') and character.medical_state:
            # Park deployed integrated hardware FIRST (#3486): before the
            # snapshot below records ``deployed`` and before the contents
            # sweep would carry a locked, undroppable gun loose into the
            # corpse. Guarded (#469): hardware bookkeeping never aborts
            # corpse construction.
            try:
                from world.medical.augments import park_all_hardware
                park_all_hardware(character)
            except Exception as park_err:
                get_splattercast().msg(
                    f"DEATH_HARDWARE_PARK_ERROR: {getattr(character, 'key', '?')} - {park_err}"
                )
            corpse.db.death_cause = character.get_death_cause()
            # Mirror onto the character: the respawn flow reads
            # old_char.db.death_cause for the sleeve envelope's
            # PRIOR TERMINATION line, and this is the last point the
            # live medical state is guaranteed readable.
            character.db.death_cause = corpse.db.death_cause
            corpse.db.medical_conditions = character.medical_state.get_condition_summary()
            corpse.db.blood_type = character.db.blood_type if character.db.blood_type is not None else 'unknown'

            # Snapshot the full medical state at death so forensic
            # consumers (autopsy, harvest, sever) can render organ
            # inventory and the upcoming surgical commands can mutate
            # the snapshot in place without touching live medical
            # systems.  ``MedicalState.to_dict()`` is the canonical
            # serialization; pre-PR-186 corpses carry None and degrade
            # gracefully in :func:`world.forensics.render_forensic_report`.
            # Deliberate stage guard (#469): a serialization bug must
            # not abort corpse construction — autopsy degrades
            # gracefully on a None snapshot.
            try:
                corpse.db.medical_state_at_death = character.medical_state.to_dict()
                splattercast = get_splattercast()
                organ_count = len(corpse.db.medical_state_at_death.get("organs", {}))
                splattercast.msg(
                    f"DEATH_MEDICAL_SNAPSHOT: {organ_count} organs preserved "
                    f"on corpse for {character.key}"
                )
            except Exception as snapshot_err:
                splattercast = get_splattercast()
                splattercast.msg(
                    f"DEATH_MEDICAL_SNAPSHOT_ERROR: Failed to snapshot "
                    f"medical state for {getattr(character, 'key', '?')}: {snapshot_err}"
                )
            
            # Transfer wound data for corpse wound descriptions
            try:
                from world.medical.wounds import get_character_wounds
                wound_data = get_character_wounds(character)
                if wound_data:
                    # Store wound data with additional forensic information
                    corpse.db.wounds_at_death = []
                    for wound in wound_data:
                        wound_record = {
                            'injury_type': wound['injury_type'],
                            'location': wound['location'],
                            'severity': wound['severity'],
                            'stage': wound['stage'],
                            'organ': wound.get('organ'),
                            # Store organ state for potential forensic analysis
                            'organ_damage': {
                                'current_hp': wound['organ_obj'].current_hp if wound.get('organ_obj') else 0,
                                'max_hp': wound['organ_obj'].max_hp if wound.get('organ_obj') else 100,
                                'container': wound['organ_obj'].container if wound.get('organ_obj') else wound['location']
                            }
                        }
                        corpse.db.wounds_at_death.append(wound_record)
                    
                    splattercast = get_splattercast()
                    splattercast.msg(f"DEATH_WOUNDS_PRESERVED: {len(wound_data)} wounds preserved on corpse for {character.key}")
            except Exception as e:
                # Deliberate stage guard (#469): wound preservation is
                # forensic garnish — never fail the corpse over it.
                splattercast = get_splattercast()
                splattercast.msg(f"DEATH_WOUNDS_ERROR: Failed to preserve wounds for {getattr(character, 'key', '?')}: {e}")
        
        # Transfer character description data
        if hasattr(character, 'longdesc') and character.longdesc:
            corpse.db.longdesc_data = dict(character.longdesc)  # Copy the dictionary data
        
        # Transfer inventory and worn items to corpse
        transferred_items = []

        # WHAT WAS ACTUALLY WORN (#2460), READ FIRST.
        #
        # This capture used to sit below the transfer loop, under a
        # comment saying it ran "BEFORE the clear below because this is
        # the last moment the truth exists". That stopped being true
        # when #2912 gave `Character` an `at_object_leave` hook that
        # releases hand and clothing slots for anything leaving the
        # body -- a good invariant, and the loop below moves every item
        # with default `move_hooks`, so `worn_items` is emptied AS THE
        # LOOP RUNS. The capture then found an empty dict, its
        # `and character.worn_items` guard went falsy, and the record
        # was never written at all.
        #
        # `worn_at_death: None` means "no record, render contents-wide"
        # (see `Corpse.note_dressed`), which is exactly the #2460
        # behaviour: a coat you took off before dying reads as worn and
        # suppresses the longdescs under it. Two commits, each correct
        # alone, and nothing failed loudly.
        #
        # Ids rather than object references, so the record survives the
        # items being looted away.
        # DEDUPED, order preserved. `worn_items` is keyed by body
        # LOCATION, so one garment appears once per slot it covers --
        # a set of scrubs came back as the same id eight times. Harmless
        # to the membership tests that read it, and still eight times
        # the row for one garment; the record should say what it means.
        worn_at_death = []
        try:
            worn_at_death = list(dict.fromkeys(
                itm.id
                for _loc, itms in (getattr(character, "worn_items", None)
                                   or {}).items()
                for itm in (itms or [])
                if itm and itm.id
            ))
        except Exception:  # noqa: BLE001 — a lost record is not a lost death
            worn_at_death = []

        # Transfer regular inventory items (contents) - this includes held items
        for item in character.contents:
            if item != corpse:  # Don't move the corpse itself
                item.move_to(corpse, quiet=True)
                transferred_items.append(f"{item.key} (#{item.dbref}) (inventory)")
        
        # Written from the snapshot taken BEFORE the transfer loop.
        # Deliberately outside the `and character.worn_items` guard
        # below: that guard is now always falsy by this point, because
        # the loop above released every slot on its way out, and it was
        # what swallowed the write entirely.
        # Always, even empty: without a record `worn_garments()` falls
        # back to contents-wide, and since #3577 what a corpse "wears"
        # travels with a severed part -- a naked corpse must not hand a
        # pocketed balaclava to its own severed head.
        corpse.db.worn_at_death = list(worn_at_death or [])

        # Transfer worn clothing items
        if hasattr(character, 'worn_items') and character.worn_items:
            # WHAT WAS ACTUALLY WORN (#2460). Everything in `contents`
            # moves onto the corpse a few lines up — worn kit and merely
            # CARRIED kit alike — and then `worn_items` is cleared, so
            # no record of the difference survived. The corpse's
            # appearance path then admitted any object with a truthy
            # `db.coverage`, which is every garment in the pack: a
            # jacket you took off before dying still read as worn, and
            # it suppressed the chest/back/abdomen/arm longdescs with
            # it.
            #
            # The record itself is written above, from a snapshot taken
            # before the transfer loop. This branch now only sweeps up
            # any worn item the contents loop did not already move.
            for location, items in character.worn_items.items():
                for item in items[:]:  # Create a copy of the list to avoid modification during iteration
                    item.move_to(corpse, quiet=True)
                    transferred_items.append(f"{item.key} (#{item.dbref}) (worn on {location})")
            
            # Clear the worn_items structure
            character.worn_items = {}
        
        # Clear hands (items already moved via contents transfer above).
        # PR-H2: ``hands`` is now a derived view; clearing via the
        # backing store keeps the bookkeeping simple and avoids the
        # pre-PR-H2 mutation-of-derived-view footgun.
        if hasattr(character, 'held_items'):
            character.held_items = {}
        
        # Debug logging for item transfer
        splattercast = get_splattercast()
        if transferred_items:
            splattercast.msg(f"DEATH_ITEMS_TRANSFERRED: {len(transferred_items)} items moved to corpse: {', '.join(transferred_items)}")
        else:
            splattercast.msg(f"DEATH_ITEMS_TRANSFERRED: No items found on {character.key} to transfer")
        
        # Set corpse description using sdesc (identity-aware)
        sdesc = corpse.db.sdesc_at_death if corpse.db.sdesc_at_death is not None else character.key
        corpse.db.desc = f"The lifeless body of a {sdesc}. {corpse.db.physical_description}"
        
        # Combat-driven decapitation (Phase C, issue #245 follow-up): a
        # lethal edged neck hit set ``db.decapitation_pending`` on the
        # dying character in ``ArmorMixin.take_damage``.
        #
        # Issue #343 split the spawn between two paths:
        #
        # * Preferred — the head spawns *immediately* at the killing
        #   blow off the living character via
        #   ``spawn_severed_head_for_living``, which sets
        #   ``character.db.head_severed_at_decap``.  When that path took,
        #   we only need to propagate the corpse-side bookkeeping
        #   (``head_severed`` flag, ``severed_locations``, head-cluster
        #   prose / wound cleanup) so the corpse renders headless and
        #   the legacy spawn is a no-op.
        # * Fallback — if the living-side spawn raised (test stub, DB
        #   hiccup), the legacy ``spawn_severed_head_for_corpse`` builds
        #   the head off the corpse exactly as it always did.
        if character.db.decapitation_pending:
            try:
                from typeclasses.items import (
                    apply_sever_to_corpse,
                    spawn_severed_head_for_corpse,
                )
                if character.db.head_severed_at_decap:
                    # Head item already exists in the world. Mirror the
                    # corpse-side bookkeeping that ``spawn_severed_head_for_corpse``
                    # would have laid down so the corpse renders as a
                    # decapitated body (head_severed flag, severed_locations,
                    # head-cluster prose / wound cleanup, synthesized stump).
                    severed_list = list(corpse.db.severed_locations or ())
                    if "head" not in severed_list:
                        severed_list.append("head")
                        corpse.db.severed_locations = severed_list
                    apply_sever_to_corpse(corpse, "head")
                else:
                    spawn_severed_head_for_corpse(corpse)
            except Exception as e:
                # Deliberate stage guard (#469): the corpse must finish
                # building even if the head-spawn bookkeeping fails —
                # see the two-path design note above.
                splattercast = get_splattercast()
                splattercast.msg(
                    f"DEATH_DECAPITATION_ERROR: {getattr(character, 'key', '?')} - {e}"
                )
            character.db.decapitation_pending = False
        
        return corpse

    def _transition_character_to_death(self, character):
        """Move character out of play and unpuppet from account."""
        from evennia import search_object
        
        # Get account reference before unpuppeting
        account = character.account
        
        # Note: death_count will be incremented by archive_character() below
        # We don't increment here to avoid double-counting
        
        # Stop and delete medical scripts BEFORE teleport to prevent hook spam
        try:
            from evennia.scripts.models import ScriptDB
            medical_scripts = ScriptDB.objects.filter(
                db_obj=character,
                db_key="medical_script"
            )
            
            script_count = medical_scripts.count()
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_MEDICAL_CLEANUP: Found {script_count} medical scripts for {character.key}")
            
            for script in medical_scripts:
                try:
                    script_id = script.id
                    # Stop the script first
                    script.stop()
                    # Force delete from database
                    script.delete()
                    
                    # Verify deletion
                    still_exists = ScriptDB.objects.filter(id=script_id).exists()

                    splattercast = get_splattercast()
                    if still_exists:
                        splattercast.msg(f"DEATH_MEDICAL_CLEANUP_FAIL: Script #{script_id} for {character.key} still exists after delete!")
                    else:
                        splattercast.msg(f"DEATH_MEDICAL_CLEANUP: Successfully deleted script #{script_id} for {character.key}")
                except Exception as e:
                    # Deliberate per-script guard (#469): one broken
                    # script must not block deleting the rest, nor the
                    # teleport/archive below.
                    splattercast = get_splattercast()
                    splattercast.msg(f"DEATH_MEDICAL_CLEANUP_ERROR: {getattr(character, 'key', '?')} - {e}")
                    import traceback
                    splattercast.msg(f"DEATH_MEDICAL_CLEANUP_TRACE: {traceback.format_exc()}")
        except Exception as e:
            # Deliberate stage guard (#469): cleanup-query failure must
            # not block the teleport/unpuppet/archive sequence below.
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_MEDICAL_CLEANUP_FAIL: {getattr(character, 'key', '?')} - {e}")
            import traceback
            splattercast.msg(f"DEATH_MEDICAL_CLEANUP_TRACE: {traceback.format_exc()}")

        # NPCs don't respawn: the corpse created above carries the full
        # forensic record, so a dead NPC object is DELETED outright instead of
        # archived to Limbo (the PC-only respawn flow — last_character, new-char
        # creation). Without this branch every dead NPC accumulates in Limbo
        # forever as a nameless ghost (a long-standing leak; #4590 cleanup).
        # DOUBLE guard: ``account is None`` AND the canonical ``db.is_npc``
        # marker (every spawn path sets it; PCs never carry it) — so a PC that
        # somehow dies accountless (offline death, half-wiped state) can never
        # be deleted. The failure direction is a flagged Limbo ghost, not a
        # lost player character.
        if account is None:
            # ESSENTIAL PERSONNEL are archived, never deleted (#2128).
            # Limbo is where dead PCs already wait; the cast waits there
            # too, so a resleeve restores the person rather than
            # rebuilding a copy of them from a template. The delete
            # branch below stays for generated residents, who are what
            # it was written to stop accumulating.
            if character.db.is_npc is True and character.db.essential:
                splattercast = get_splattercast()
                splattercast.msg(
                    f"DEATH_NPC_ARCHIVE: {getattr(character, 'key', '?')} is "
                    f"Essential Personnel — archiving to Limbo")
            elif character.db.is_npc is True:
                # A generated resident: nothing restores them, so nothing
                # more is kept (their per-shift record, if they held a
                # slot, was written above). The second, thinner copy that
                # used to land here was write-only and went with #3424.
                splattercast = get_splattercast()
                splattercast.msg(f"DEATH_NPC_CLEANUP: deleting dead NPC {getattr(character, 'key', '?')}")
                character.delete()
                return
            splattercast = get_splattercast()
            splattercast.msg(
                f"DEATH_TRANSITION_WARN: {getattr(character, 'key', '?')} is "
                f"accountless but not flagged is_npc — archiving instead of "
                f"deleting (investigate)")

        # Move character to limbo/OOC room (Evennia's default limbo is #2)
        # Use move_hooks=False to prevent medical script spam on teleport
        try:
            limbo_room = search_object("#2")[0]  # Limbo room
            old_location = character.location
            character.move_to(limbo_room, quiet=True, move_hooks=False)
            
            # Debug logging for successful teleportation
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_TELEPORT_SUCCESS: {character.key} moved from {old_location} to {limbo_room}")
                
        except Exception as e:
            # Deliberate stage guard (#469): a teleport failure (Limbo
            # missing, move hook error) must not block the
            # unpuppet/archive below — a dead body left in the room is
            # recoverable, a half-archived character is not.
            splattercast = get_splattercast()
            splattercast.msg(f"DEATH_TELEPORT_ERROR: {getattr(character, 'key', '?')} - {e}")
        
        # Take every connection out of the body (#3988). An account may
        # be in it from several connections at once (two windows), and
        # `archive_character` below disconnects any that is still in the
        # body it archives. Only the account's first connection used to
        # be taken out, so a second window was cut off at the death, and
        # that first connection need not have been in this body at all.
        # Owner, 2026-12-31, shown two windows on one character that
        # dies, with the recommendation that both stay connected and both
        # show the death notice and the respawn menu: "You may."
        if account:
            in_the_body = list(character.sessions.all())
            if in_the_body:
                account.unpuppet_object(in_the_body)

                splattercast = get_splattercast()
                splattercast.msg(f"DEATH_UNPUPPET: {character.key} unpuppeted from {account.key}")

        # Archive the dead character (nobody is in the body by now, so
        # the archive has nobody to disconnect)
        character.archive_character(reason="death")
        if character.db.death_cause is None:
            # Corpse construction usually records the cause; fall back to
            # reading the medical state directly before giving up.
            try:
                character.db.death_cause = character.get_death_cause() or 'unknown'
            except Exception:
                character.db.death_cause = 'unknown'

    def _initiate_new_character_creation(self, account, old_character, session):
        """Start the character creation process for the account after death."""
        # Give the account feedback about what happened
        account.msg("|r" + "=" * 60 + "|n")
        account.msg("|rYour character has died and cannot be revived.|n")
        account.msg("|rA corpse has been left behind for investigation.|n")
        account.msg("|r" + "=" * 60 + "|n")
        account.msg("")
        
        # Start character creation flow (respawn mode). The notice above
        # and the menu go to every connection of the account (#3988).
        try:
            from commands.charcreate import start_the_respawn_menu_after_a_death
            start_the_respawn_menu_after_a_death(account, old_character)
        except ImportError as e:
            # Fallback if character creation not yet implemented
            account.msg("|yCharacter creation system is under development.|n")
            account.msg("|yPlease contact staff for assistance creating a new character.|n")
            
            splattercast = get_splattercast()
            splattercast.msg(f"CHARCREATE_IMPORT_ERROR: {e}")
        account.msg("")
        
        # TODO: Future implementation might:
        # - Set account state to "needs_character_creation"
        # - Redirect to character creation interface
        # - Provide character creation commands
        # - Handle character naming, stats, description setup


def sweep_wedged_deaths():
    """Restart death progressions that a reload dropped (#2450).

    The curtain chains ~60 frames with `delay(...)` — non-persistent by
    construction, and the callback is a bound method of a plain object
    that could not be persisted anyway — and ONLY its completion calls
    `start_death_progression`. A reload inside that ~6s window (plus the
    5s combat deferral) drops every pending call, and nothing re-checks
    at boot.

    What that leaves is not a half-death, it is a permanent one.
    `db.death_processed` is PERSISTENT and `at_death` returns early on
    it forever, so there is no retry. The body keeps DeathCmdSet as its
    default (no look, no movement, `no_exits=True`), stays puppeted, and
    lies in the room: no corpse is ever spawned, the sleeve is never
    archived, and `at_post_login` sees one active character and
    auto-puppets the wedged body straight back. Only a staff `@heal`
    recovers it.

    The house has fixed this exact shape twice at boot already —
    grenade fuses (#505) and stranded channel tells (#2774). Death was
    not covered.

    **The predicate has to exclude a COMPLETED death, not just find an
    unfinished one.** A finished progression moves the body to Limbo
    (#2) and archives it, so `archived` and the Limbo location are what
    separate "never started" from "already done". Restarting a
    progression on a body that has already produced its corpse would
    spawn a second one.

    `start_death_progression` is idempotent (it returns any existing
    script), so this is safe even if the predicate is generous.

    Returns the number of progressions restarted.
    """
    from evennia.objects.models import ObjectDB

    restarted = 0
    for obj in ObjectDB.objects.filter(
            db_attributes__db_key="death_processed").distinct():
        try:
            if not is_wedged_death(obj):
                continue
            start_death_progression(obj)
            restarted += 1
        except Exception:  # noqa: BLE001 — one bad row must not stop the sweep
            continue
    return restarted


def is_wedged_death(obj) -> bool:
    """True when *obj* died but its progression never started.

    Split out from the sweep so the decision is testable on its own:
    creating a real script inside `EvenniaTest` trips an Evennia harness
    artifact (`at_start` cannot read its host during `scripts.add`),
    which would otherwise make the whole sweep untestable.
    """
    if not obj or not obj.pk or not obj.db.death_processed:
        return False
    if obj.db.archived:
        return False                          # already disposed of
    location = obj.location
    if location is None or getattr(location, "id", None) == 2:
        return False                          # in Limbo = already done
    if not hasattr(obj, "scripts"):
        return False
    return not obj.scripts.get("death_progression")


def start_death_progression(character):
    """
    Start the death progression script for a character.
    
    Args:
        character: The character entering death progression
        
    Returns:
        DeathProgressionScript: The created script
    """
    # Check if character already has a death progression script
    existing_script = get_death_progression_script(character)
    if existing_script:
        splattercast = get_splattercast()
        splattercast.msg(f"DEATH_PROGRESSION: Existing script found for {character.key}")
        return existing_script
        
    # Create new death progression script
    splattercast = get_splattercast()
    splattercast.msg(f"DEATH_PROGRESSION: Creating new script for {character.key}")
        
    # Create script using the same pattern as medical script
    script = character.scripts.add(DeathProgressionScript)
    
    splattercast = get_splattercast()
    splattercast.msg(f"DEATH_PROGRESSION: Script created and started: {script} for {character.key}")
        
    return script
def is_beheaded(character):
    """True when this death is a beheading: there is no window (#3835).

    ``decapitation_pending`` is set at the blow, by combat and by the
    surgical door alike, and cleared when the corpse is built. ``is
    True`` and not truthiness, for stand-ins built from ``MagicMock``.
    """
    db = getattr(character, "db", None)
    return db is not None and db.decapitation_pending is True


def complete_a_beheading(character):
    """Build the corpse of a beheaded character now, and say whether it did.

    Owner, 2026-11-14: "is someone really dying if there head is
    missing? They should be a corpse." A beheaded body used to stay a
    character for the whole death window, with a revival check and the
    dying messages of somebody who might yet be saved. Called by the
    death curtain once it has finished and told the room the cause;
    anything else that dies takes the window as before.
    """
    if not is_beheaded(character):
        return False
    script = get_death_progression_script(character)
    if not script:
        return False
    script._complete_death_progression()
    return True


def get_death_progression_script(character):
    """
    Get the death progression script for a character if it exists.
    
    Args:
        character: The character to check
        
    Returns:
        DeathProgressionScript or None: The script if found, None otherwise
    """
    # ScriptHandler.get returns a queryset/list — and a queryset's
    # ``.db`` is Django's database-alias *string*, so returning it raw
    # made get_death_progression_status crash with
    # "'str' object has no attribute 'start_time'" for any character
    # actually in progression (caught by the #477 lifecycle tests).
    scripts = character.scripts.get("death_progression")
    return scripts[0] if scripts else None


def get_death_progression_status(character):
    """
    Get the status of a character's death progression for medical system integration.
    
    Args:
        character: The character to check
        
    Returns:
        dict: Status information including time remaining, condition, etc.
    """
    script = get_death_progression_script(character)
    if not script:
        return {"in_progression": False}
        
    import time
    elapsed = time.time() - script.db.start_time
    remaining = script.db.total_duration - elapsed
    
    return {
        "in_progression": True,
        "time_elapsed": elapsed,
        "time_remaining": remaining,
        "total_duration": script.db.total_duration,
        "can_be_revived": script.db.can_be_revived,
        "time_factor": 1.0 - (elapsed / script.db.total_duration)
    }
