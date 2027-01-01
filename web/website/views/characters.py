"""
Django views for Gelatinous Monster character creation.

Extends Evennia's default CharacterCreateView to add GRIM stats and archiving.
"""

import secrets

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect, Http404
from django.shortcuts import render
from django.urls import reverse_lazy
from django.utils.text import slugify
from django.views.generic import View
from evennia.web.website.views.characters import (
    CharacterCreateView as EvenniaCharacterCreateView,
    CharacterListView as EvenniaCharacterListView,
    CharacterDetailView as EvenniaCharacterDetailView,
    CharacterUpdateView as EvenniaCharacterUpdateView,
    CharacterManageView as EvenniaCharacterManageView,
    CharacterMixin
)

# Import forms module (Evennia pattern)
from typeclasses.accounts import characters_listed, decanting
from web.website import forms

# How many loads of the Decant Sleeve page keep their cards (#3965). Every
# load rolls three new ones; a player with the page open in several tabs
# can pick from any of the most recent few. An older tab's cards are gone:
# its submit is told the session expired.
RESPAWN_ROLLS_KEPT = 5

# What a form is told when the page it came from is out of date: the cards
# it was shown are no longer kept, or it is the manual form and the account
# is now owed a respawn.
MSG_PAGE_STALE = "Session expired. Please try again."

# What a player reads while their body is dying: killed, with the death
# still being recorded (about a minute and a half). The body counts as a
# living sleeve until it is archived, so every "you already have a sleeve"
# answer on these pages would otherwise be given, and the one for the
# sleeve limit tells them to archive a body that cannot be archived yet.
# Owner, 2026-12-23 (#3975), on the wording these replace ("Sleeve 'NAME'
# is on the table"): "What does that even mean?"
MSG_SLEEVE_DYING = ("{name} is dying. Come back in a minute or two to "
                    "choose your next sleeve.")
MSG_DYING_NOT_ARCHIVED = ("{name} is dying and can't be archived. The death "
                          "will be recorded on its own in a minute or two.")


def is_dying(character):
    """Killed, and the death is still being recorded: the death progression
    is running, or it has finished and the body is not archived yet."""
    return bool(character.scripts.get("death_progression")
                or character.db.death_processed)


def dying_among(sleeves):
    """The first of *sleeves* that is dying, or None."""
    for sleeve in sleeves:
        if is_dying(sleeve):
            return sleeve
    return None


def living_sleeves_at_the_limit(account) -> list:
    """
    *account*'s living sleeves when they fill every slot it may have
    (`MAX_NR_CHARACTERS`), and an empty list when a slot is free.

    A body that is dying counts as living until its death is recorded.
    Read once, so that the count and the sleeves an answer then names
    are the same reading.
    """
    from django.conf import settings

    sleeves = account.active_sleeves          # tag-indexed, one query
    limit = settings.MAX_NR_CHARACTERS
    if limit is not None and len(sleeves) >= limit:
        return sleeves
    return []


class OwnCharacters:
    """
    The characters of the account that asks, for the game's character
    pages (#4009).

    Evennia's own (`CharacterMixin.get_queryset`) reads them through
    `account.characters`, which stores the account's list again at
    every read: on a web thread, that can undo an add the game's thread
    is making at that moment. This reads the list without writing
    (`characters_listed`). Listed before Evennia's view in the bases of
    each page of the game that would otherwise inherit Evennia's.
    """

    def get_queryset(self):
        from django.db.models.functions import Lower
        ids = [body.id for body in characters_listed(self.request.user)]
        return self.typeclass.objects.filter(id__in=ids).order_by(
            Lower("db_key"))


class CharacterCreateView(OwnCharacters, EvenniaCharacterCreateView):
    """
    Extended character creation view with GRIM stats and name structure.
    
    Two modes:
    1. Respawn (account.db.last_character exists): Template selection + flash clone
    2. First character: Manual stat allocation form
    """
    
    # Use our extended form with GRIM fields (Evennia pattern: forms.ClassName)
    form_class = forms.CharacterForm
    
    def get(self, request, *args, **kwargs):
        """Determine which character creation flow to show."""
        account = request.user
        
        # Check for respawn scenario FIRST (before max character check)
        # so respawn works even at 0 active characters.
        #
        # The validation this used to do inline now lives on the Account
        # as `respawn_candidate()`, because the TELNET login read
        # `last_character` raw and the two doors disagreed about what is
        # respawnable (#2615). It still clears a reference that does not
        # qualify — that behaviour moved with it, it did not go away.
        if account.respawn_candidate() is not None:
            return self.show_respawn_interface(request, account)

        # Check if account has reached max character limit (tag-indexed split,
        # one query — spec §9 step 3)
        active_characters = account.active_sleeves

        from django.conf import settings
        max_chars = settings.MAX_NR_CHARACTERS
        
        if max_chars is not None and len(active_characters) >= max_chars:
            dying = dying_among(active_characters)
            if dying is not None:
                messages.warning(request,
                                 MSG_SLEEVE_DYING.format(name=dying.key))
                return HttpResponseRedirect(reverse_lazy('character-manage'))
            from evennia.utils.ansi import strip_ansi
            error_msg = strip_ansi(
                f"You already have the maximum of {max_chars} active character(s). "
                f"Archive an existing sleeve before creating a new one."
            )
            messages.error(request, error_msg)
            return HttpResponseRedirect(reverse_lazy('character-manage'))
        
        # Debug: Add info to context to display on page
        debug_info = {
            'account_key': account.key if hasattr(account, 'key') else str(account),
            'has_db': True,
            'last_character': None,
        }
        
        last_char = account.db.last_character
        debug_info['last_character'] = last_char.key if last_char else 'None'
        
        # First character - show manual stat allocation form with debug info
        response = super().get(request, *args, **kwargs)
        # Try to inject debug info into context
        if hasattr(response, 'context_data'):
            response.context_data['debug_info'] = debug_info
        return response
    
    def show_respawn_interface(self, request, account):
        """Display template selection + flash clone options for respawn."""
        from commands.charcreate import generate_random_template
        
        # Generate 3 random templates
        templates = [generate_random_template() for _ in range(3)]
        
        # Get old character for flash clone option
        old_character = account.db.last_character
        
        # Validate old_character exists and is accessible
        if old_character:
            try:
                # Test if we can access the character (it might be deleted/invalid)
                _ = old_character.key
                
                # GRIM stats and sex are AttributeProperty with autocreate=True,
                # so they always exist on Character instances - no need to check/set.
                
                # Ensure archived attribute exists (db attribute, not AttributeProperty)
                if old_character.db.archived is None:
                    # Legacy characters were active when they died
                    old_character.unarchive_character()
                    
            except (AttributeError, TypeError, Exception) as e:
                # Old character reference is invalid/deleted - clear it
                import logging
                logger = logging.getLogger('evennia')
                logger.warning(f"Invalid last_character for {account.key}: {e}")
                account.db.last_character = None
                old_character = None
        
        from commands.charcreate import flash_clone_name
        from world.insurance import flash_clone_refusal
        context = {
            'templates': templates,
            'old_character': old_character,
            # The name the flash clone will be decanted under (#3364).
            'flash_clone_name': flash_clone_name(old_character) if old_character else None,
            # Why the card is not offered (#3667): the gate's own words, or
            # None when the dead body's policy pays.
            'flash_clone_refusal': flash_clone_refusal(old_character) if old_character else None,
        }
        
        # Keep what this load showed in the Django session under an id of
        # its own (#3965): its three cards, and which dead sleeve its
        # flash clone card names. The form's address carries the id back.
        # The cards used to be stored under one name, so a second load of
        # the page replaced the first load's while the first tab went on
        # showing them: the card picked there made the sleeve sitting at
        # the same position in the newer roll.
        #
        # The id rides in the form's address, not in a hidden field: a
        # browser may put a field's old value back when a page is
        # reloaded, and the new cards would then be sent with the old id.
        #
        # Templates are dicts of basic types (str, int), so
        # JSON-serializable.
        roll_id = secrets.token_hex(8)
        rolls = dict(request.session.get('respawn_rolls') or {})
        rolls[roll_id] = {
            'cards': templates,
            'clone_of': old_character.id if old_character else None,
        }
        while len(rolls) > RESPAWN_ROLLS_KEPT:
            del rolls[next(iter(rolls))]          # the oldest load goes
        request.session['respawn_rolls'] = rolls
        context['roll_id'] = roll_id

        return render(request, 'website/character_respawn_create.html', context)
    
    def post(self, request, *args, **kwargs):
        """
        Handle both respawn and first character creation, one submit at
        a time for the account (#4002).

        Each request is answered on a thread of its own, so two submits
        of one page (a double click) used to run side by side: both
        asked whether the account had its sleeve before either had built
        one, and both built. Under the account's decant lock the second
        waits for the first to finish, and is then answered as a late
        submit is: by `already_decanted`, whether it is a respawn card
        or the manual form (#4008). See `decanting` in
        typeclasses/accounts.py.
        """
        account = request.user
        with decanting(account):
            return self._submit(request, account, *args, **kwargs)

    def _submit(self, request, account, *args, **kwargs):
        """What `post` does under the account's decant lock."""
        # Check if this is a respawn submission
        if 'sleeve_choice' in request.POST:
            return self.handle_respawn_submission(request, account)
        else:
            # First character form submission.
            #
            # THE FORM MAY BE OLD (#3973). The manual form is for an
            # account that is owed no respawn; the GET shows the respawn
            # page to one that is. A form loaded earlier and submitted
            # after a death would build the next sleeve by hand where the
            # respawn offers rolled cards, and leave the respawn recorded
            # as owed beside it. Asked with `respawn_owed()`, which only
            # reads (see `handle_respawn_submission`).
            if account.respawn_owed():
                messages.error(request, MSG_PAGE_STALE)
                return HttpResponseRedirect(reverse_lazy('character-create'))
            # THE ACCOUNT MAY HAVE ITS SLEEVE ALREADY (#4008). Asked
            # before the form is checked, as the respawn is above.
            # Django checks a form before it calls `form_valid`, and
            # the form's own check of the name (`CharacterForm.clean`)
            # finds the account's new sleeve holding it. So the second
            # of a double click read "That name is already taken." on a
            # form that invites another name, and nothing said a sleeve
            # had been made.
            sleeves = living_sleeves_at_the_limit(account)
            if sleeves:
                return self.already_decanted(request, sleeves)
            return super().post(request, *args, **kwargs)
    
    def handle_respawn_submission(self, request, account):
        """Process respawn template/flash clone selection."""
        from commands.charcreate import create_flash_clone, create_character_from_template
        from world.insurance import PolicyRefused, forfeit_policy
        
        choice = request.POST.get('sleeve_choice')
        # The sleeve this submit makes, once it is made, and the dead
        # body whose policy a fresh start gives up (#4014).
        character = None
        given_up = None

        try:
            # THE PAGE MAY BE OLD (#3931). It was shown while the account
            # was waiting to respawn; by the time a card is submitted the
            # respawn may have been finished at another door. An account
            # that has its living sleeve and is owed no respawn is told
            # so. So is one with no free slot: the build below would be
            # refused anyway, and that refusal used to reach the player as
            # an internal error.
            #
            # The question is asked with `respawn_owed()`, which only
            # reads. `respawn_candidate()` would clear a pointer it found
            # naming a living sleeve, and a death being archived on the
            # game's thread looks like exactly that for a moment.
            sleeves = account.active_sleeves
            if sleeves and (not account.respawn_owed()
                            or account.check_available_slots()):
                return self.already_decanted(request, sleeves)

            # WHAT THIS PAGE LOAD SHOWED (#3965). The form's address names
            # the load; a form that names none (a page from before this
            # was built), or one no longer kept, has no cards to act on.
            roll = (request.session.get('respawn_rolls') or {}).get(
                request.GET.get('roll'))
            if not roll:
                messages.error(request, MSG_PAGE_STALE)
                return HttpResponseRedirect(reverse_lazy('character-create'))

            if choice == 'flash_clone':
                # Create flash clone. The same validated door the GET used
                # (#2615), so a stale pointer is repaired here too.
                old_character = account.respawn_candidate()
                if not old_character:
                    messages.error(request, "Flash clone source not found.")
                    return HttpResponseRedirect(self.success_url)
                # The card named a dead sleeve. After another death the
                # sleeve to clone is a different one, and this page's card
                # no longer says who the player would wake as.
                if roll.get('clone_of') != old_character.id:
                    messages.error(request, MSG_PAGE_STALE)
                    return HttpResponseRedirect(
                        reverse_lazy('character-create'))
                
                # Flash clone inherits sex from old character automatically
                # No need to override - create_flash_clone() handles inheritance
                character = create_flash_clone(account, old_character)

                decanted = (
                    f"Flash clone '{character.name}' decanted successfully! "
                    f"Consciousness transfer complete."
                )

            else:
                # Create from template: the cards of the page load this
                # form came from (#3965), not of the newest load.
                templates = roll['cards']

                template_idx = int(choice.split('_')[1])
                if template_idx >= len(templates):
                    messages.error(request, "Invalid template selection.")
                    return HttpResponseRedirect(self.success_url)
                
                template = templates[template_idx]
                # Use the template's pre-assigned sex (not user selection)
                template_sex = template.get('sex', 'ambiguous')
                # Which body died is read BEFORE the sleeve is made
                # (#3986). Once the sleeve is on the account, a line
                # typed into a telnet menu left open, or a login, ends
                # that menu and clears the pointer (`already_decanted`)
                # on the game's thread. They wait for this page now
                # (#4006), but not for ever (`decanting`), so the read
                # stays where it is.
                old_character = account.db.last_character
                character = create_character_from_template(account, template, template_sex)

                # A fresh start after an insured death spends the policy
                # (#3667, Q5): the dead body's own record goes.
                if old_character:
                    given_up = old_character
                    forfeit_policy(old_character)

                decanted = (
                    f"Character '{character.name}' decanted successfully! "
                    f"GRIM: Grit {character.grit}, Resonance {character.resonance}, "
                    f"Intellect {character.intellect}, Motorics {character.motorics}"
                )

            # WEB-CREATED CHARACTERS: Make invisible until puppeted
            spawn_location = self.wait_off_the_grid(character)

            # Debug logging via the combat audit sink (lazy import —
            # keep web module load independent of the game packages)
            from world.combat.debug import get_splattercast
            get_splattercast().msg(
                f"WEB_CHAR_CREATE: {character.key} created via web (respawn), "
                f"location set to None for invisibility. "
                f"Will be restored to "
                f"{getattr(spawn_location, 'key', '?')} on telnet login."
            )
            
            # Clear last_character after successful respawn
            # (archive_character() will set it again when this character is archived)
            account.db.last_character = None
            
            # Clean up session data
            request.session.pop('respawn_rolls', None)

            # Said last: a step above that fails is answered by
            # `a_later_step_failed`, and only one of the two speaks.
            messages.success(request, decanted)
            return HttpResponseRedirect(self.success_url)

        except PolicyRefused as refusal:
            # The record does not pay (#3667): the gate's own words, back
            # to the sleeve choice. Not an error; nothing to log.
            messages.error(request, str(refusal))
            return HttpResponseRedirect(reverse_lazy('character-create'))
            
        except Exception:
            # Deliberate request-handler guard: log the full traceback,
            # show the player a friendly error instead of a Django 500.
            # For web views this IS the "let the unexpected surface"
            # posture — it surfaces in the log, not on the player.
            import logging
            logging.getLogger('evennia').exception(
                "Sleeve decantation failed for account %s", account.key
            )
            if character is not None:
                return self.a_later_step_failed(
                    request, account, character, given_up)
            messages.error(
                request,
                "Sleeve decantation failed due to an internal error. "
                "Please try again or contact staff."
            )
            return HttpResponseRedirect(self.success_url)

    @staticmethod
    def wait_off_the_grid(character):
        """
        Take a sleeve made on the website off the grid until its account
        logs in, and note where it wakes. Returns that room.

        Set location to None (standard Evennia unpuppet behavior): this
        makes the sleeve invisible in the room until its first puppet.
        The spawn location is saved for `at_pre_puppet` to restore.
        """
        from evennia.objects.models import ObjectDB
        from django.conf import settings as django_settings
        spawn_location = ObjectDB.objects.get_id(django_settings.START_LOCATION)
        if not spawn_location:
            # Fallback to creation location; on a second try, when the
            # body is off the grid already, to what was noted the first
            # time.
            spawn_location = (character.location
                              or character.db.prelogout_location)
        character.db.prelogout_location = spawn_location
        character.location = None
        return spawn_location

    def a_later_step_failed(self, request, account, character,
                            given_up=None):
        """
        Answer a respawn card when the sleeve was made and a step after
        it failed (#4014).

        The two builders undo their own work: a body they could not
        finish is removed, and a policy they took is put back. What this
        page does once a builder has returned is outside that: the body
        is finished and on the account. The page used to answer any
        failure there with "Sleeve decantation failed" (after the
        success line, when that had been said already), and leave the
        rest undone: the body standing in the staging room, where its
        account's next login would wake it, and the respawn still
        recorded as owed.

        The telnet menu's steps end in the sleeve when that happens, not
        back at the choice ("When the last step fails",
        NEW_PLAYER_EXPERIENCE_SPEC.md). So does this. What the page does
        after a build is done again here (all but the debug line), each
        step on its own so that one failing does not stop the next. Each
        can be done twice: *given_up* is the dead body whose policy a fresh start
        gives up (giving up a record that is gone changes nothing), the
        body is taken off the grid again whether or not it reads as off
        it (Evennia changes a body's place in memory before it saves it,
        so after a save that failed the body reads as off the grid while
        the stored row still has it in the staging room), the pointer is
        cleared, the cards are dropped. The player lands on Manage
        Sleeves and reads the line `already_decanted` uses, which is
        true of them. The failures are in the log; the page does not
        show them.
        """
        import logging
        log = logging.getLogger('evennia')

        def give_up_the_policy():
            if given_up is not None:
                from world.insurance import forfeit_policy
                forfeit_policy(given_up)

        def off_the_grid():
            self.wait_off_the_grid(character)

        def no_longer_owed():
            account.db.last_character = None

        def drop_the_cards():
            request.session.pop('respawn_rolls', None)

        for step in (give_up_the_policy, off_the_grid, no_longer_owed,
                     drop_the_cards):
            try:
                step()
            except Exception:  # noqa: BLE001 — each on its own
                log.exception(
                    "After a sleeve was made for account %s, %s failed too",
                    account.key, step.__name__)
        messages.warning(
            request,
            f"A sleeve has already been decanted for you: {character.key}."
        )
        return HttpResponseRedirect(self.success_url)

    def already_decanted(self, request, sleeves):
        """
        Answer a submit from an account that has its living sleeve: a
        respawn choice, or the manual first-character form.

        The manual form (#4008). Owner, 2027-01-01, shown three cases,
        each with what it read then and a recommendation. A new player
        double-clicks Create, and one character is made: they ended on
        the form again, reading "That name is already taken."; recommended,
        that they land on Manage Sleeves, where the character is listed,
        reading "A sleeve has already been decanted for you: NAME." A
        form left open in another tab is sent later with a different
        name: the form again, reading "You may only have a maximum of 1
        active character(s). Archive an existing sleeve to create a new
        one."; recommended, the same as the first case. Their character
        is dying when the form is sent: the form again, reading "NAME is
        dying. Come back in a minute or two to choose your next sleeve.";
        recommended, the same line, on Manage Sleeves. Asked "Shall I
        make the first-character form answer these three cases that
        way?": "Sure." Two things follow that were not among the cases:
        several living sleeves (staff) get the line this gives a respawn
        card, and a form with a mistake in it is answered like any
        other, its mistake not shown.

        A respawn choice. Owner, 2026-12-23 (#3931), asked about a
        player who respawns somewhere else and then submits a card on
        the page left open: no body is made, they land on Manage
        Sleeves, and they read the line the telnet menu uses for the
        same thing (`already_decanted` in commands/charcreate.py). Staff
        get the same answer instead of a second body: what is asked is
        whether a respawn is still owed, not whether the account may
        hold another sleeve.

        `last_character` is left alone here. The telnet menu clears it at
        this point; it runs on the game's own thread. A page runs on a web
        thread beside it, and a death can be half recorded there when the
        question is asked (the pointer set, the archived flag not yet): a
        clear made then would lose a respawn that is still owed. (A second
        submit no longer arrives while the first is building: `post` holds
        the account's decant lock, #4002.)

        Args:
            sleeves (list): The account's living sleeves, at least one.
        """
        request.session.pop('respawn_rolls', None)
        dying = dying_among(sleeves)
        if dying is not None:
            # Their sleeve is being killed, not waiting for them.
            messages.warning(request, MSG_SLEEVE_DYING.format(name=dying.key))
            return HttpResponseRedirect(self.success_url)
        if len(sleeves) == 1:
            messages.warning(
                request,
                f"A sleeve has already been decanted for you: {sleeves[0].key}."
            )
        else:
            # More than one (staff): there is no one sleeve to name. (The
            # telnet menu wakes them in the newest, #4005; a page wakes
            # nobody.)
            messages.warning(request, "You already have living sleeves.")
        return HttpResponseRedirect(self.success_url)

    def form_valid(self, form):
        """
        Handle character creation with GRIM stats and name structure.
        
        Follows Evennia's pattern: extract form data, call typeclass.create(),
        set additional attributes, return HttpResponseRedirect.
        """
        account = self.request.user
        
        # Whether the account has its sleeve already was asked before
        # the form was checked (`_submit`, #4008). It is asked again
        # here, of a form that has passed its checks, because the
        # account's decant lock is not always held between the two: a
        # submit that has waited `DECANT_LOCK_WAIT` for it goes on
        # without (`decanting`), and another door can then make the
        # account's sleeve after the first asking. The answer is the
        # same one. A form that did not pass its checks is not asked
        # again: without the lock, the second of a double click can
        # still read the form's own line about the name.
        sleeves = living_sleeves_at_the_limit(account)
        if sleeves:
            return self.already_decanted(self.request, sleeves)

        # Extract name components and build full name
        first_name = form.cleaned_data['first_name']
        last_name = form.cleaned_data['last_name']
        # Every sleeve carries a Roman numeral — the first is
        # "First Last I" (WEB_RESPAWN_CHARACTER_CREATION_SPEC, #50).
        # This path was the ONLY creation site in the codebase that
        # skipped the helper (#2449), so a web sleeve was keyed
        # "First Last" and its first death renamed the clone straight to
        # "First Last II" with no "I" having ever existed.
        from commands.charcreate import (build_name_from_death_count,
                                         discard_unfinished_sleeve)
        charname = build_name_from_death_count(f"{first_name} {last_name}", 1)
        
        # Extract other form data
        description = form.cleaned_data.get('desc', '')
        sex = form.cleaned_data['sex']
        
        # Get locations: create at Limbo (#2) staging area, spawn at START_LOCATION
        from django.conf import settings
        from evennia.objects.models import ObjectDB
        from evennia import search_object
        
        # Creation location: Limbo (#2) as safe staging area
        try:
            creation_location = search_object("#2")[0]
        except (IndexError, AttributeError):
            creation_location = None
        
        # Spawn location: where the character will appear on first puppet
        spawn_location = ObjectDB.objects.get_id(settings.START_LOCATION)
        if not spawn_location:
            spawn_location = creation_location  # Fallback to Limbo
        
        # Create character using typeclass.create() - returns (character, errors)
        character, errors = self.typeclass.create(
            charname, account, description=description, location=creation_location, home=creation_location
        )
        
        if errors:
            # WITH ERRORS THERE MAY STILL BE A BODY (#4014). Evennia's
            # `create` makes the body and puts it on the account, then
            # sets its locks and its description; when one of those
            # fails it reports the error and hands the body back as
            # well. It is half a sleeve and is removed, as below.
            if character is not None:
                discard_unfinished_sleeve(account, character)
            # Strip Evennia color codes from error messages before displaying on web
            from evennia.utils.ansi import strip_ansi
            clean_errors = [strip_ansi(str(err)) for err in errors]
            for err in clean_errors:
                messages.error(self.request, err)
            return self.form_invalid(form)
        
        if character:
            # A BODY THAT DOES NOT FINISH IS REMOVED (#4014). The body
            # is on the account from the moment `create` returns, and
            # what follows is the rest of making it: without its stats,
            # its height and build, its stack and its place off the grid
            # it is half a sleeve. If a step here raised, the request
            # ended in an error page and the body stayed: a living
            # sleeve the player was never told they had, standing in the
            # staging room, where their next login would wake it. The
            # telnet menu's last step removes its own the same way
            # (`first_char_finalize`).
            try:
                # Set GRIM stats (using AttributeProperty) - ensure integers
                character.grit = int(form.cleaned_data['grit'])
                character.resonance = int(form.cleaned_data['resonance'])
                character.intellect = int(form.cleaned_data['intellect'])
                character.motorics = int(form.cleaned_data['motorics'])

                # Set sex (using AttributeProperty)
                character.sex = sex

                # Identity axes (#2449). Without BOTH of these `get_sdesc`
                # falls through to `return self.key` and every stranger in
                # the room reads the player's real name instead of "a lanky
                # man" — permanently, in room contents, look, combat lines
                # and every `msg_room_identity` broadcast. The telnet door
                # has always set them; this one never did, and nothing
                # downstream backfills.
                character.height = form.cleaned_data['height']
                character.build = form.cleaned_data['build']

                # Set Stack/clone tracking (matching telnet charcreate.py)
                import uuid
                import time
                character.db.stack_id = str(uuid.uuid4())
                character.db.original_creation = time.time()
                character.db.current_sleeve_birth = time.time()
                character.unarchive_character()   # attribute + sleeve-tag index in sync

                # The one-shot decant scene (#2449). Every other creation
                # point sets this — template respawn, flash clone, telnet
                # first character — and NEW_PLAYER_EXPERIENCE_SPEC says it is
                # "set at every creation point incl. web". Only this path was
                # silent, so the one player the scene was written for, a
                # brand-new website registration, got the routine re-login
                # line instead.
                character.db.decant_announce_pending = True

                # The manifest (#3033) — same stamp every other creation
                # path now makes, so a web sleeve is not a blank record.
                from world.manifest import ensure_manifest
                ensure_manifest(character)
                # death_count defaults to 1 via AttributeProperty in Character class

                # WEB-CREATED CHARACTERS: Make invisible until puppeted
                # Set location to None (standard Evennia unpuppet behavior)
                # This makes them invisible in room until first puppet/login
                # Save spawn location for restoration during at_pre_puppet
                character.db.prelogout_location = spawn_location
                character.location = None
            except Exception:
                import logging
                logging.getLogger('evennia').exception(
                    "First-character decant failed for account %s after "
                    "the body was made", account.key)
                # Does not raise; a removal that fails is logged there.
                discard_unfinished_sleeve(account, character)
                messages.error(self.request, "Character creation failed.")
                return self.form_invalid(form)

            # From here the sleeve is finished and theirs. A debug line
            # that cannot be sent does not unmake it.
            try:
                # Debug logging via the combat audit sink (lazy import —
                # keep web module load independent of the game packages)
                from world.combat.debug import get_splattercast
                get_splattercast().msg(
                    f"WEB_CHAR_CREATE: {character.key} created via web (first-time), "
                    f"location set to None for invisibility. "
                    f"Will be restored to "
                    f"{getattr(spawn_location, 'key', '?')} on telnet login."
                )
            except Exception:  # noqa: BLE001 — the sleeve is made
                import logging
                logging.getLogger('evennia').exception(
                    "The debug line for account %s's first sleeve could "
                    "not be sent", account.key)

            messages.success(
                self.request,
                f"Character '{character.name}' decanted successfully! "
                f"GRIM: Grit {character.grit}, Resonance {character.resonance}, "
                f"Intellect {character.intellect}, Motorics {character.motorics}"
            )
            return HttpResponseRedirect(self.success_url)
        else:
            messages.error(self.request, "Character creation failed.")
            return self.form_invalid(form)


from commands.charcreate import roman_value as _roman_value  # noqa: E402  -- one strict parser for both doors (#3359)


def _sleeve_sort_key(sleeve):
    """
    Sort sleeves by lineage, then by generation.

    "Laszlo XLIV" -> ("laszlo", 44). A sleeve with no trailing numeral sorts
    first within its lineage, since it is the un-numbered original.
    """
    key = (sleeve.key or "").strip()
    base, _, last = key.rpartition(" ")
    value = _roman_value(last) if base else None
    if value is None:
        return (key.lower(), 0)
    return (base.lower(), value)


class CharacterManageView(OwnCharacters, EvenniaCharacterManageView):
    """
    Manage Sleeves (DEATH_AND_SLEEVE_LIFECYCLE_SPEC §9 step 2).

    The tombstone date is folded INTO the sleeve listing rather than rendered
    as a second table beneath it. The spec describes this surface as reading
    "DeathRecord (tombstone: name, born, died) + archived sleeve" — one
    surface, two sources — and asks that it stay minimal so it remains a
    tribute rather than an information side-channel.

    A separate memorial wall duplicated the listing exactly: every death
    record pointed at a sleeve still present above it (32/32, 5/5 and 1/1
    across the accounts holding records), so the page printed the same
    sleeves twice. The only fact the wall carried that the listing did not
    was the date of death, which is now the RETIRED column.

    "Retired" rather than "Died" on purpose: archiving covers both a sleeve
    that died and a living one shelved from the web, and retirement is the
    word that spans both. Only death currently stamps a date, so a shelved
    living sleeve shows an em dash.

    Cause and location never appear here, and the internal corpse/sleeve
    dbrefs are never rendered.

    Pagination is OFF. Evennia's base view sets `paginate_by = 10`, but this
    template renders no pager, so a 33-sleeve account could only ever reach
    its first ten and the header counted a page rather than a registry. A
    sleeve list is short and belongs on one page.

    Ordering is by name, then by ROMAN NUMERAL — not alphabetical, and not by
    id. "Laszlo XLIV" must follow "Laszlo XL", and creation order does not
    rescue us either: Laszlo V is #615 while Laszlo II is #617, so the early
    sleeves were not made in numeral order.
    """

    paginate_by = None

    def get_queryset(self):
        # `super()` is `OwnCharacters`: the list is read without
        # writing it. This page is where every website decant and
        # every archive lands.
        return sorted(super().get_queryset(), key=_sleeve_sort_key)

    def get_context_data(self, **kwargs):
        from datetime import datetime
        context = super().get_context_data(**kwargs)

        # dbref -> date of death. Keyed by dbref rather than name so a
        # renamed sleeve still matches its own tombstone.
        died_by_dbref = {}
        for rec in (self.request.user.db.death_records or []):
            try:
                died = rec.get("died")
                ref = rec.get("sleeve_dbref")
                if not died or not ref:
                    continue
                died_by_dbref[str(ref)] = datetime.fromtimestamp(died)
            except (TypeError, ValueError, OSError, OverflowError):
                continue  # one malformed record never breaks the page

        # Annotate for rendering only — transient, never persisted.
        # NB: archived does NOT imply dead — a living sleeve can be shelved —
        # so this is legitimately None and the template must tolerate it.
        #
        # Dates render in COLONY time (TST, fixed UTC-8), not the stored real
        # UTC. The stored values stay real POSIX/UTC on purpose: durations are
        # subtraction, and a calendar offset must never leak into stored data.
        from world.gametime import format_stamp

        for sleeve in context.get("object_list") or []:
            died = died_by_dbref.get(str(getattr(sleeve, "dbref", "")))
            sleeve.died_on = died
            sleeve.retired_display = (
                format_stamp(died.timestamp()) if died else None
            )
            created = getattr(sleeve, "db_date_created", None)
            sleeve.decanted_display = (
                format_stamp(created.timestamp()) if created else None
            )

        return context


class CharacterArchiveView(LoginRequiredMixin, OwnCharacters, CharacterMixin, View):
    """
    Archive a character instead of deleting it.
    
    Sets character.db.archived = True rather than deleting from database.
    This preserves Stack tracking and death history.
    """
    
    # -- Django constructs --
    template_name = "website/character_confirm_archive.html"
    success_url = reverse_lazy("character-manage")
    
    # -- Evennia constructs --
    access_type = "delete"  # Use delete permission (user must own character)
    
    def get(self, request, *args, **kwargs):
        """Display the archive confirmation page."""
        # Get the character using pk from URL
        pk = kwargs.get('pk')
        slug_param = kwargs.get('slug')
        
        # Get character from database
        try:
            character = self.typeclass.objects.get(pk=pk)
            
            # Verify slug matches
            if slugify(character.name) != slug_param:
                raise Http404("Character not found")
            
            # Verify ownership (user must be in character's account's characters)
            if character not in characters_listed(request.user):
                raise PermissionDenied("You don't have permission to archive this character")
                
        except self.typeclass.DoesNotExist:
            raise Http404("Character not found")
        
        # Render confirmation template
        return render(request, self.template_name, {'object': character})
    
    def post(self, request, *args, **kwargs):
        """Handle the archive action."""
        # Get the character using pk from URL
        pk = kwargs.get('pk')
        slug_param = kwargs.get('slug')
        
        # Get character (same validation as GET)
        try:
            character = self.typeclass.objects.get(pk=pk)
            
            # Verify slug matches
            if slugify(character.name) != slug_param:
                raise Http404("Character not found")
            
            # Verify ownership
            if character not in characters_listed(request.user):
                raise PermissionDenied("You don't have permission to archive this character")
                
        except self.typeclass.DoesNotExist:
            raise Http404("Character not found")

        # A sleeve is shelved once (#3667). A second archive of a dead
        # body would flip its reason from "death" to "manual" (no policy
        # would ever pay for it again), bump its death count and make the
        # husk the account's most recent sleeve.
        if character.is_archived:
            messages.error(request, f"Sleeve '{character.name}' is already shelved.")
            return HttpResponseRedirect(self.success_url)
        # A dying body is not shelved either: the death path archives it
        # as a death, and a manual archive now would race that.
        if is_dying(character):
            messages.error(
                request, MSG_DYING_NOT_ARCHIVED.format(name=character.name))
            return HttpResponseRedirect(self.success_url)
        
        # Archive the character (handles archiving + disconnecting active
        # sessions). The owner is the requesting account, verified above to
        # claim this body; the archive sets last_character on it although
        # the body is not puppeted.
        character.archive_character(reason="manual", owner=request.user)
        
        # Shelving is not a death: no policy pays to bring a shelved sleeve
        # back (owner ruling 2026-09-25, Q3). The message says so.
        messages.success(
            request,
            f"Sleeve '{character.name}' has been shelved. It is off your roster "
            f"and its record stays on file; a shelved sleeve is not a death, so "
            f"no policy brings it back. Your next sleeve starts fresh."
        )
        
        # Redirect to character management page
        return HttpResponseRedirect(self.success_url)


class StaffCharacterListView(EvenniaCharacterListView):
    """
    Staff-only character list view.
    
    Restricts access to the character list to staff members only.
    Regular players attempting to access this page will be redirected.
    """
    
    def dispatch(self, request, *args, **kwargs):
        """Check if user is staff before allowing access."""
        if not request.user.is_staff:
            messages.error(request, "You must be a staff member to access the character list.")
            return HttpResponseRedirect(reverse_lazy("index"))
        return super().dispatch(request, *args, **kwargs)


class OwnerOnlyCharacterDetailView(EvenniaCharacterDetailView):
    """
    Owner-only character detail view.
    
    Only allows viewing character details if you own the character.
    Staff members can view any character.
    """
    
    template_name = "website/character_detail.html"
    
    def get_queryset(self):
        """
        Override to only return characters owned by the current user.
        Staff can view all characters.
        """
        account = self.request.user
        
        # Staff can view all characters
        if account.is_staff:
            return super().get_queryset()
        
        # Regular users can only view their own characters
        ids = [getattr(x, "id") for x in characters_listed(account)]
        return self.typeclass.objects.filter(id__in=ids)
    
    def get_context_data(self, **kwargs):
        """Add GRIM stat descriptors to context."""
        context = super().get_context_data(**kwargs)
        character = self.object
        
        # Import the descriptor function
        from commands.CmdCharacter import get_stat_descriptor
        
        # Decanting date in colony time (TST) rather than raw stored UTC.
        from world.gametime import format_stamp

        created = getattr(character, "db_date_created", None)
        context["decanted_display"] = (
            format_stamp(created.timestamp()) if created else "unrecorded"
        )

        # Get stat descriptors (AttributeProperty with autocreate=True, always exist)
        grit = character.grit
        resonance = character.resonance
        intellect = character.intellect
        motorics = character.motorics
        
        context['grit_descriptor'] = get_stat_descriptor('grit', grit)
        context['resonance_descriptor'] = get_stat_descriptor('resonance', resonance)
        context['intellect_descriptor'] = get_stat_descriptor('intellect', intellect)
        context['motorics_descriptor'] = get_stat_descriptor('motorics', motorics)
        
        return context
    
    def dispatch(self, request, *args, **kwargs):
        """Check ownership before allowing access."""
        # Get the character being requested
        try:
            char = self.get_object()
            account = request.user
            
            # Staff can view any character
            if account.is_staff:
                return super().dispatch(request, *args, **kwargs)
            
            # Check if the character belongs to this account
            if char not in characters_listed(account):
                messages.error(request, "You can only view your own characters.")
                return HttpResponseRedirect(reverse_lazy("character-manage"))
        except Exception:
            # Deliberate guard: bad/forged pk or lookup failure on an
            # access-control path → safe redirect, never a 500.
            messages.error(request, "Character not found.")
            return HttpResponseRedirect(reverse_lazy("index"))
        
        return super().dispatch(request, *args, **kwargs)


class OwnerOnlyCharacterUpdateView(EvenniaCharacterUpdateView):
    """
    Owner-only character update view.
    
    Only allows editing character details if you own the character.
    Staff members can edit any character.
    """
    
    def get_queryset(self):
        """
        Override to only return characters owned by the current user.
        Staff can edit all characters.
        """
        account = self.request.user
        
        # Staff can edit all characters
        if account.is_staff:
            from django.db.models.functions import Lower
            return self.typeclass.objects.all().order_by(Lower("db_key"))
        
        # Regular users can only edit their own characters
        ids = [getattr(x, "id") for x in characters_listed(account)]
        return self.typeclass.objects.filter(id__in=ids)
    
    def dispatch(self, request, *args, **kwargs):
        """Check ownership before allowing access."""
        # Get the character being requested
        try:
            char = self.get_object()
            account = request.user
            
            # Staff can edit any character
            if account.is_staff:
                return super().dispatch(request, *args, **kwargs)
            
            # Check if the character belongs to this account
            if char not in characters_listed(account):
                messages.error(request, "You can only edit your own characters.")
                return HttpResponseRedirect(reverse_lazy("character-manage"))
        except Exception:
            # Deliberate guard: bad/forged pk or lookup failure on an
            # access-control path → safe redirect, never a 500.
            messages.error(request, "Character not found.")
            return HttpResponseRedirect(reverse_lazy("index"))
        
        return super().dispatch(request, *args, **kwargs)
