"""
Account

The Account represents the game "account" and each login has only one
Account object. An Account is what chats on default channels but has no
other in-game-world existence. Rather the Account puppets Objects (such
as Characters) in order to actually participate in the game world.


Guest

Guest accounts are simple low-level accounts that are created/deleted
on the fly and allows users to test the game without the commitment
of a full registration. Guest accounts are deactivated by default; to
activate them, add the following line to your settings file:

    GUEST_ENABLED = True

You will also need to modify the connection screen to reflect the
possibility to connect with a guest account. The setting file accepts
several more options for customizing the Guest account system.

"""

import contextlib
import threading
import time

from evennia.accounts.accounts import DefaultAccount, DefaultGuest
from evennia.utils import logger

#: The lock each account's decants are made under (`decanting`), by
#: account id. One is added the first time an account's lock is asked
#: for, and kept for as long as the server runs.
_DECANT_LOCKS: dict = {}

#: The longest a thread waits for an account's decant lock, in seconds.
#: The game's own thread is one of the threads that wait, and while it
#: waits the game is stopped for everybody. A decant takes a fraction of
#: a second, so a wait this long means the holder is stuck; the waiter
#: then goes on without the lock (`decanting`).
DECANT_LOCK_WAIT = 2.0

#: After a wait for an account's lock has run out, how long nobody
#: waits for that lock again, in seconds. A login or one line typed
#: into a menu can ask for the lock several times over (`decanting`
#: inside `decanting`, and one step after another); without this each
#: asking would wait its own `DECANT_LOCK_WAIT` for a holder that is
#: already known to be stuck.
DECANT_LOCK_RETRY = 30.0

#: When each account's lock may be waited for again, by account id: set
#: when a wait runs out, cleared when the lock is next taken.
_DECANT_STUCK_UNTIL: dict = {}


def decant_lock(account) -> "threading.RLock":
    """The lock *account*'s decants are made under. Take it with
    `decanting`; this is for asking whether it is held."""
    return _DECANT_LOCKS.setdefault(account.id, threading.RLock())


@contextlib.contextmanager
def decanting(account):
    """
    Hold *account*'s decant lock for the length of a `with` block (#4002).

    An account may hold one living sleeve. Every door that makes one
    asks whether the account already has one and then builds the body,
    and the body is on the account's list only when it is built
    (Evennia's `create` asks, builds, then adds). The website answers
    each request on a thread of its own, beside the game, so two decants
    could both be told "no" before either body was on the list: two
    submits of one page (a double click), or a page and the character
    menu. Each then made a sleeve.

    Under this lock the second waits for the first and then asks. It is
    answered as a late one is: the respawn page, the manual form
    (#4008) and the menu say "A sleeve has already been decanted for
    you".

    It is held:

    - by the website's page for the whole of a submit
      (`CharacterCreateView.post`);
    - by the menu's three steps that decant, around their question and
      their build (`one_decant_at_a_time` in commands/charcreate.py);
    - by `Character.create` beneath them all, where Evennia asks about
      the free slot and builds;
    - by what wakes an account in a sleeve it finds on its list, so
      that it does not act on one that a page is still building
      (#4006): a login (`Account._wake_or_decant`), the menu's way out
      for an account that has its sleeve already
      (`ended_because_the_sleeve_exists`, `_respawn_process_choice`,
      `already_decanted`), every waking itself
      (`Account.puppet_object`, which `ic` reaches too), and the
      placing of connections after a restart
      (`place_connections_after_a_restart`, #4012).

    The thread that holds it may take it again, so a door keeps it
    across the call beneath. One lock for each account: another
    account's decant does not wait on it. Any account will do, a guest
    included: the lock is found by the account's id.

    The wait has an end (`DECANT_LOCK_WAIT`). The game's own thread
    waits here when a menu step, a line typed into an open menu, a
    login or any waking meets a submit for the same account that is in
    progress on the website, and the game is stopped for everybody
    while it does. A thread that has not been given the lock by then
    goes on without it, as every decant did before there was a lock,
    and the failure is logged. The block is given whether the lock is
    held.

    Once a wait has run out, that account's lock is not waited for
    again for `DECANT_LOCK_RETRY` seconds: it is taken if it is free
    and passed by if it is not. One login, or one line typed, asks for
    the lock several times, and each asking would otherwise wait its
    own `DECANT_LOCK_WAIT` for a holder already known to be stuck. So
    a stuck holder costs the game one wait, not one for every asking.
    What a thread that went on without the lock then reads may be out
    of date by the time it acts: that is the state of things before
    there was a lock.
    """
    lock = decant_lock(account)
    stuck_until = _DECANT_STUCK_UNTIL.get(account.id)
    if stuck_until is not None and time.monotonic() < stuck_until:
        held = lock.acquire(blocking=False)
    else:
        held = lock.acquire(timeout=DECANT_LOCK_WAIT)
        if not held:
            _DECANT_STUCK_UNTIL[account.id] = (
                time.monotonic() + DECANT_LOCK_RETRY)
            logger.log_err(
                f"Decant lock of account #{account.id} was not let go "
                f"within {DECANT_LOCK_WAIT} s; going on without it, and "
                f"not waiting for it again for {DECANT_LOCK_RETRY} s "
                f"(#4002).")
    if held:
        _DECANT_STUCK_UNTIL.pop(account.id, None)
    try:
        yield held
    finally:
        if held:
            lock.release()


def characters_listed(account) -> list:
    """
    The characters on *account*'s list, read without writing (#4009).

    Evennia keeps the list in one stored value and hands it out through
    a handler, `account.characters`, that stores the value again every
    time it is read: each read, each iteration, each `len` and each
    `in` writes the list back without its empty entries
    (`CharactersHandler._clean`). That is a read, then a write of what
    was read. The website answers on threads beside the game's own, so
    such a read on one thread can overlap an add on another and store
    the list as it was before the add. The body that was added is then
    on no account's list: for a sleeve that was just decanted, its
    account has no living sleeve again.

    The game's own readers use this. It reads the stored value and
    leaves out what the handler would drop (an entry whose character
    has been deleted), in memory only: such an entry stays stored until
    the list is next added to, removed from, or read by Evennia, and
    costs each read here one lookup that finds nothing. Adding and
    removing go through the handler, as before.

    Evennia's own readers still go through the handler: `look` while
    out of character, staff's `ooc` and `ic`, the bookkeeping when a
    character is made (`at_post_create_character`), the help page on
    the website, and the website's stock page for choosing a character
    to play, which the site does not link. Those are Evennia's.

    Any account, the game's kind or not.
    """
    return [body for body in (account.db._playable_characters or [])
            if body]


def close_what_is_open_on(obj) -> None:
    """
    Close whatever is open on *obj* and takes the lines typed there.

    Evennia keeps each such thing on the object that opened it, with a
    command set that takes the lines typed, and closes none of them
    when the connection that opened it goes:

    - a menu (`EvMenu`, `ndb._evmenu`);
    - a line editor (`EvEditor`, `ndb._eveditor`), and the question it
      asks when it is left with unsaved text, whether to save;
    - a pager (`EvMore`, `ndb._more`);
    - a question that waits for one line: what a command asks with
      `yield` or `get_input` (`ndb._getinput`), and `ask_yes_no`
      (`ndb._yes_no_question`).

    The game's own commands open the first three on the character:
    `describe`, `operate` and the mixing at a bar (menus), `bug` (a
    menu, then an editor), a long `help` (a pager). The one-line
    questions come from stock commands that staff have: `py` alone is a
    console that takes every line as code, and `destroy` asks before it
    destroys. Left open on a body nobody is in, any of these takes the
    first line typed by whoever wakes in it next.

    Closed here:

    - when the last connection leaves a body
      (`Character.at_post_unpuppet`, #4020);
    - when a sleeve's own account takes it from another account, or
      finds another account's name left on it (`Account._take_back`,
      #4011).

    A menu and an editor are each closed as its own way out closes it:
    a menu runs what it runs on exit, and an editor is left without
    saving, so a report half typed into `bug` is not filed. One that
    fails to close is logged.

    Then every command set of these kinds is taken off the object, and
    the value Evennia reaches each by (the five named above), whether
    or not a way out above did it. That is all the closing a pager and
    a question get: a pager has nothing of the game's to run on its way
    out, and Evennia has no call that closes a question, which is
    dropped unanswered. It also covers the editor's own question, which
    the editor's way out leaves on the object (answered by any line but
    "no", it saves); a menu or an editor that failed to close; and an
    editor opened as persistent, after a reload. Evennia keeps that one
    as stored values and a stored command set and rebuilds it at the
    next line typed.
    Stock `desc/edit`, `py/edit` and `sethelp/edit`, which staff have,
    open theirs that way; the game's own commands open none.

    Not looked for: staff's interactive batch runner
    (`batchcommand/interactive`), whose commands a player cannot use;
    and what a menu whose way out failed, or one opened as persistent,
    leaves beside its command set (`ndb._menutree`, and the stored
    tree of a persistent one). Nothing reads those once the command
    set is off, and neither the game nor a stock command opens a menu
    as persistent.

    The names are Evennia's own (utils/evmenu.py, eveditor.py and
    evmore.py, 6.1.0).
    """
    from evennia.utils import eveditor, evmenu, evmore

    for name, close in (("_evmenu", lambda menu: menu.close_menu()),
                        ("_eveditor", lambda editor: editor.quit())):
        thing = obj.nattributes.get(name)
        if thing is None:
            continue
        try:
            close(thing)
        except Exception:  # noqa: BLE001 — what it was doing is not ours to finish
            logger.log_trace(
                f"{name} left open on #{obj.id} could not be closed "
                f"(#4011, #4020).")
    try:
        if obj.cmdset.has(eveditor.EvEditorCmdSet):
            # No way out ran for this editor, or it failed: what
            # Evennia stored to rebuild it from goes too.
            for name in ("_eveditor_buffer_temp", "_eveditor_saved",
                         "_eveditor_unsaved", "_eveditor_indent"):
                obj.attributes.remove(name)
        for name in ("_evmenu", "_eveditor", "_more", "_getinput",
                     "_yes_no_question"):
            if obj.nattributes.has(name):
                obj.nattributes.remove(name)
        for taking_lines in (evmenu.EvMenuCmdSet, eveditor.EvEditorCmdSet,
                             eveditor.SaveYesNoCmdSet, evmore.CmdSetMore,
                             evmenu.InputCmdSet, evmenu.YesNoQuestionCmdSet):
            if obj.cmdset.has(taking_lines):
                # Every one of the kind: a question asked inside
                # another has put a second on the object.
                obj.cmdset.remove(taking_lines)
    except Exception:  # noqa: BLE001 — a leaving or a waking must still go on
        logger.log_trace(
            f"What was left open on #{obj.id} could not all be taken off "
            f"it (#4011, #4020).")


#: What an account reads when it is put out of a sleeve because the
#: account the sleeve belongs to has woken in it (#4011). In practice
#: that is staff: they pass every sleeve's lock, and a player is in a
#: sleeve that is not on their own list only if staff moved it there
#: under them.
MSG_SLEEVE_TAKEN_BACK = ("|y{name} has been taken back by the account it "
                         "belongs to. You are out of character.|n")

#: What stock Evennia's out-of-character screen says to an account with
#: no character, word for word (`DefaultAccount.at_look`).
_STOCK_NO_CHARACTER_LINE = "You don't have a character yet. Use |wcharcreate|n."

#: The two lines of the out-of-character screen that name `ic` and
#: `ooc`. They are part of `Account.ooc_appearance_template`, and are
#: taken out for an account that does not have the commands (#4000).
_IC_HELP_LINES = (
    "  |wic <name>|n - enter the game as character (|wooc|n to get back here)\n"
    "  |wic|n - enter the game as latest character controlled.\n"
)

#: Where stock Evennia names `ic` in the heading over the list of
#: characters, word for word (`DefaultAccount.at_look`). Taken out for
#: the same accounts.
_STOCK_IC_IN_THE_HEADING = ", |wic <name>|n to play"


class Account(DefaultAccount):
    """
    An Account is the actual OOC player entity. It doesn't exist in the game,
    but puppets characters.

    This is the base Typeclass for all Accounts. Accounts represent
    the person playing the game and tracks account info, password
    etc. They are OOC entities without presence in-game. An Account
    can connect to a Character Object in order to "enter" the
    game.

    Account Typeclass API:

    * Available properties (only available on initiated typeclass objects)

     - key (string) - name of account
     - name (string)- wrapper for user.username
     - aliases (list of strings) - aliases to the object. Will be saved to
            database as AliasDB entries but returned as strings.
     - dbref (int, read-only) - unique #id-number. Also "id" can be used.
     - date_created (string) - time stamp of object creation
     - permissions (list of strings) - list of permission strings
     - user (User, read-only) - django User authorization object
     - obj (Object) - game object controlled by account. 'character' can also
                     be used.
     - is_superuser (bool, read-only) - if the connected user is a superuser

    * Handlers

     - locks - lock-handler: use locks.add() to add new lock strings
     - db - attribute-handler: store/retrieve database attributes on this
                              self.db.myattr=val, val=self.db.myattr
     - ndb - non-persistent attribute handler: same as db but does not
                                  create a database entry when storing data
     - scripts - script-handler. Add new scripts to object with scripts.add()
     - cmdset - cmdset-handler. Use cmdset.add() to add new cmdsets to object
     - nicks - nick-handler. New nicks with nicks.add().
     - sessions - session-handler. Use session.get() to see all sessions connected, if any
     - options - option-handler. Defaults are taken from settings.OPTIONS_ACCOUNT_DEFAULT
     - characters - handler for listing the account's playable characters

    * Helper methods (check autodocs for full updated listing)

     - msg(text=None, from_obj=None, session=None, options=None, **kwargs)
     - execute_cmd(raw_string)
     - search(searchdata, return_puppet=False, search_object=False, typeclass=None,
                      nofound_string=None, multimatch_string=None, use_nicks=True,
                      quiet=False, **kwargs)
     - is_typeclass(typeclass, exact=False)
     - swap_typeclass(new_typeclass, clean_attributes=False, no_default=True)
     - access(accessing_obj, access_type='read', default=False, no_superuser_bypass=False, **kwargs)
     - check_permstring(permstring)
     - get_cmdsets(caller, current, **kwargs)
     - get_cmdset_providers()
     - uses_screenreader(session=None)
     - get_display_name(looker, **kwargs)
     - get_extra_display_name_info(looker, **kwargs)
     - disconnect_session_from_account()
     - puppet_object(session, obj)
     - unpuppet_object(session)
     - unpuppet_all()
     - get_puppet(session)
     - get_all_puppets()
     - is_banned(**kwargs)
     - get_username_validators(validator_config=settings.AUTH_USERNAME_VALIDATORS)
     - authenticate(username, password, ip="", **kwargs)
     - normalize_username(username)
     - validate_username(username)
     - validate_password(password, account=None)
     - set_password(password, **kwargs)
     - get_character_slots()
     - get_available_character_slots()
     - create_character(*args, **kwargs)
     - create(*args, **kwargs)
     - delete(*args, **kwargs)
     - channel_msg(message, channel, senders=None, **kwargs)
     - idle_time()
     - connection_time()

    * Hook methods

     basetype_setup()
     at_account_creation()

     > note that the following hooks are also found on Objects and are
       usually handled on the character level:

     - at_init()
     - at_first_save()
     - at_access()
     - at_cmdset_get(**kwargs)
     - at_password_change(**kwargs)
     - at_first_login()
     - at_pre_login()
     - at_post_login(session=None)
     - at_failed_login(session, **kwargs)
     - at_disconnect(reason=None, **kwargs)
     - at_post_disconnect(**kwargs)
     - at_message_receive()
     - at_message_send()
     - at_server_reload()
     - at_server_shutdown()
     - at_look(target=None, session=None, **kwargs)
     - at_post_create_character(character, **kwargs)
     - at_post_add_character(char)
     - at_post_remove_character(char)
     - at_pre_channel_msg(message, channel, senders=None, **kwargs)
     - at_post_chnnel_msg(message, channel, senders=None, **kwargs)

    """

    #: The out-of-character screen (`ooc`, and `look` while out of
    #: character): Evennia's own template without the two lines that
    #: named `charcreate` and `chardelete`, which the account no longer
    #: has (#3992). Nothing else in it is changed. It is put together
    #: around the two lines that name `ic`, so that `at_look` takes out
    #: the very text that is in it (#4000).
    ooc_appearance_template = (
        """
--------------------------------------------------------------------
{header}

{sessions}

  |whelp|n - more commands
  |wpublic <text>|n - talk on public channel
"""
        + _IC_HELP_LINES
        + """
{characters}
{footer}
--------------------------------------------------------------------
"""
    ).strip()

    def _sleeves_split(self):
        """Split this account's characters into (active, archived) using the
        ``archived`` tag index (spec §9 step 3) — ONE database query for the
        whole split instead of a ``db.archived`` attribute read per character
        (accounts accumulate archived sleeves forever; actives are capped by
        MAX_NR_CHARACTERS). The order of the account's list is preserved.
        The list is read without writing it (`characters_listed`, #4009):
        this runs for the site's header on every page a logged-in
        account loads, on a web thread.

        Self-healing: the few tag-active sleeves are verified against the
        legacy ``db.archived`` attribute — a True without the tag (pre-index
        sleeve, stray staff @py) is healed into the index on the spot, so an
        archived husk can never read as active (at_post_login auto-puppets
        actives)."""
        chars = characters_listed(self)
        if not chars:
            return [], []
        from evennia.objects.models import ObjectDB
        archived_ids = set(ObjectDB.objects.filter(
            id__in=[c.id for c in chars],
            db_tags__db_key="archived",
            db_tags__db_category="sleeve",
        ).values_list("id", flat=True))
        active, archived = [], []
        for char in chars:
            if char.id in archived_ids:
                archived.append(char)
            elif char.db.archived is True:      # legacy flag, no tag: heal
                char.tags.add("archived", category="sleeve")
                archived.append(char)
            else:
                active.append(char)
        return active, archived

    @property
    def active_sleeves(self):
        """This account's non-archived characters (tag-indexed, one query)."""
        return self._sleeves_split()[0]

    @property
    def archived_sleeves(self):
        """This account's archived sleeves (tag-indexed, one query)."""
        return self._sleeves_split()[1]

    def newest_sleeve(self, living):
        """The one of *living* (sleeves) that was made last, or None for
        none."""
        living = list(living)
        if not living:
            return None
        return max(living, key=lambda body: body.date_created)

    def sleeve_to_wake(self, living):
        """
        The one of *living*, this account's living sleeves, that a login
        wakes it in (#4005).

        An account has one living sleeve, and is woken in that. Staff may
        hold several, and a player can be given a second by staff's hand.
        With several it is the sleeve of its own that the account played
        last: `db.sleeve_played_last`, which `puppet_object` notes when
        the account wakes in one of its own sleeves.

        Owner, 2026-12-31, asked whether to build a small menu that
        wakes a player who is out of character: "I don't think a new menu
        makes sense. The game design should be setup in such a fashion
        where ic/ooc isn't ever required to be entered. Mind you, this
        would be subject to change." Then shown four cases with a
        recommendation for each. The third: an account with two living
        sleeves logs in, is shown a list of them and picks with
        `ic <name>`; recommended, that the game wakes it in the sleeve it
        played last. His answer to the four: "Your recommmendation is
        fine but situation 3 should never occur, no?" Answered: for a
        player it should not; this is for when staff's hand causes it,
        and for staff accounts.

        Evennia's own note, `db._last_puppet`, is not what is read. It
        is written at other times than a waking in a sleeve: when an
        account's first character is made, by stock `ic` for a body it
        was refused, and for any body staff step into (an NPC, another
        account's sleeve).

        When there is no note, or the sleeve it names is not among the
        living (it died, or was removed), it is the newest
        (`newest_sleeve`). Not put to the owner. An account that had
        several living sleeves before this was built has no note until
        it next wakes in one.

        A sleeve that is dying counts as living until its death is
        recorded, here as at a login with one sleeve: an account whose
        sleeve played last is dying is woken in it.

        The end of a character menu does not ask this: it wakes the
        account in the sleeve that was decanted (`already_decanted`).

        Args:
            living: The account's living sleeves (`active_sleeves`).

        Returns:
            The sleeve to wake the account in, or None when there is
            none.
        """
        living = list(living)
        if len(living) < 2:
            return living[0] if living else None
        last = self.db.sleeve_played_last
        if last in living:
            return last
        return self.newest_sleeve(living)

    def check_available_slots(self, **kwargs):
        """
        Override Evennia's default to exclude archived characters from slot count.
        
        Helper method used to determine if an account can create additional characters
        using the character slot system. Archived characters don't count toward the limit.

        Returns:
            str (optional): An error message regarding the status of slots. If present, this
               will halt character creation. If not, character creation can proceed.
        """
        from django.conf import settings

        # Get max allowed characters
        max_slots = settings.MAX_NR_CHARACTERS
        if max_slots is None:
            # No limit
            return None

        # Count only active (non-archived) characters
        active_count = len(self.active_sleeves)

        # Check if we have slots available
        available_slots = max(0, max_slots - active_count)
        
        if available_slots <= 0:
            if not (self.is_superuser or self.check_permstring("Developer")):
                plural = "" if max_slots == 1 else "s"
                return f"You may only have a maximum of {max_slots} character{plural}."
        
        return None

    @property
    def at_character_limit(self):
        """
        Check if account has reached the maximum character limit.
        
        Note: This does NOT bypass for superusers anymore. The limit applies to everyone
        for menu display purposes. Character creation itself may still allow bypass.
        
        Returns:
            bool: True if at max characters, False otherwise.
        """
        from django.conf import settings
        
        max_slots = settings.MAX_NR_CHARACTERS
        if max_slots is None:
            return False

        # Count active (non-archived) characters via the tag index
        return len(self.active_sleeves) >= max_slots

    def puppet_object(self, session, obj):
        """
        Put *session* in *obj*, unless *obj* is an archived sleeve.

        An archived sleeve is not woken, whichever door asks (#3990). It
        stays on its account's list of characters, and its puppet lock
        names that account, so `ic <name>` put its owner in it: in
        Limbo, where every archived body is kept and `look` lists them.
        The ways on from an archived sleeve are the respawn menu and the
        website. Refused here, under every caller of this method, with
        the line Evennia gives for a body an account may not enter. Staff
        are answered like anybody else: a sleeve that is to be woken
        again is unarchived first (`unarchive_character`). The refusal
        goes to the connection that asked. With no connection or no body
        named, Evennia raises as it always did.

        A body that is woken is noted as the account's last, which is
        what `ic` with no name follows. Stock Evennia notes it in `ic`,
        in `ooc` and at character creation; the game also wakes sleeves
        at login and from the character menu, which noted nothing, so an
        account that was out of character without having typed `ooc`
        could have it naming a body that had since died. Stock `ic`
        notes whatever body it was asked for, refused or not: after a
        refused `ic <archived sleeve>`, `ic` with no name asks for that
        sleeve again and is refused again, until a living sleeve is
        named.

        A sleeve goes back to its own account (#4011). Staff of
        Developer rank can step into any body, a player's sleeve
        included, and stock Evennia then refuses that sleeve to its own
        account ("NAME is already puppeted by another Account."), which
        left a player who logged in out of character with no menu. When
        the body is one of this account's own sleeves, every connection
        of another account that is in it is put out of it and told why
        (`MSG_SLEEVE_TAKEN_BACK`), and this account is woken in it
        (`_take_back`). A body that stands in a room is not taken off
        the grid and put back, it keeps its posture, and the room is
        told nothing: it was awake and stays awake. A body that is not
        this account's own is refused while another account is in it,
        as before.

        Owner, 2026-12-31, shown four cases with a recommendation for
        each. The second: a player logs in while staff are in their
        sleeve, reads "NAME is already puppeted by another Account." and
        is left out of character; recommended, that the player gets
        their body and the staff member is put out of it and told why.
        (The other way was put too: the player waits and is woken when
        staff step out.) His answer to the four: "Your recommmendation
        is fine but situation 3 should never occur, no?" (Situation 3
        was an account with two living sleeves, #4005.) The line the
        other account reads was not put to him.

        A waking in one of the account's own sleeves is also noted as
        the sleeve it played last (`db.sleeve_played_last`, #4005), which
        is what a login follows for an account with several living
        sleeves (`sleeve_to_wake`). Only a waking writes it, and only for
        a sleeve on the account's own list: a refusal, and a body staff
        step into, leave it as it was.
        """
        if (session is not None and obj is not None
                and getattr(obj, "is_archived", False)):
            self.msg(f"You don't have permission to puppet '{obj.key}'.",
                     session=session)
            return
        # Under the account's decant lock (#4006): the body may be one
        # the website is still building. Every waking comes through
        # here, stock `ic` included, which asks nothing of the doors
        # above it.
        with decanting(self):
            if (session is not None and obj is not None
                    and self._my_sleeve_is_in_other_hands(obj)):
                self._take_back(session, obj)
            else:
                super().puppet_object(session, obj)
        if session is not None and self.get_puppet(session) == obj:
            self.db._last_puppet = obj
            if obj in characters_listed(self):
                self.db.sleeve_played_last = obj

    def _my_sleeve_is_in_other_hands(self, obj):
        """
        Whether *obj* is this account's to take back (#4011).

        That is when *obj* is on this account's own list of sleeves,
        this account's waking would not be refused for want of access,
        and either another account's name is on it or a connection of
        another account is in it. An archived sleeve is refused before
        this is asked.

        Both are asked because neither follows from the other. Evennia
        writes one name on a body, and after a Server that died it puts
        every connection back in the body the Portal last knew it in,
        with no check: two accounts can then be in one body, under the
        name of whichever came back last, which may be this account's
        own. And a name stays on a body nobody is in, after a Server
        that died and after a connection that dropped while the Server
        was down. Evennia's own note of whether an account is connected
        (`is_connected`) says nothing of this body.
        """
        if obj not in characters_listed(self):
            return False
        if not obj.access(self, "puppet"):
            return False
        named = obj.account
        if named is not None and named != self:
            return True
        return any(s.puppet == obj and s.account is not None
                   and s.account != self for s in obj.sessions.all())

    def _take_back(self, session, obj):
        """
        Wake *session* in *obj*, a sleeve of this account's own that is
        in other hands (#4011).

        **Who is in the body** is asked of each connection: it is in
        *obj* when *obj* is the body it has. The body's own list of
        connections is not enough. It is a list of ids, and after a
        Server that died under a Portal that stayed up it still lists
        connections that came back in no body, or went on into another
        one. Ids on the list whose connection is not in the body are
        taken off it. A connection that is in the body is never taken
        off the list without being put out.

        **Nobody of another account in it:** a name was left behind.
        There is nobody to put out or to tell. The name is taken off
        and the waking is an ordinary one. (Left on, Evennia refuses the
        sleeve to its own account for as long as that account is
        connected anywhere.) Whatever was left open on a body nobody is
        in is closed (`close_what_is_open_on`): it would take the first
        line its own account typed.

        **Connections of other accounts in it**, whichever account each
        belongs to and whosever name the body carries: the sleeve
        changes hands.

        - Whatever is open on the body is closed
          (`close_what_is_open_on`).
        - Each of those connections is told why
          (`MSG_SLEEVE_TAKEN_BACK`) and put out, through its own
          account.
        - This account is woken in it. If the body stands in a room it
          is marked for the length of this, and its own hooks read the
          mark and leave the room out of it
          (`Character.at_post_unpuppet`, `at_post_puppet`). A body that
          is off the grid is not marked (Evennia can put a connection
          back in one after a Server that stopped alone): it is woken
          as any sleeve is. The room is told it stirs, unless a
          connection of this account was in the body too: the body's
          arrival hook then takes the waking for a second window
          joining, and the room is told nothing (#4015).
        - Those connections are then shown the out-of-character screen,
          each its own account's.

        If that waking is refused or fails, the others are not put
        back. When no connection of this account was in the body
        already, nobody is in it then. A body that stood in a room
        leaves as any body does that its last connection has left: off
        the grid, standing, and the room is told it went vacant.

        A connection in the body with no account at all is left as it
        is. No way for one to exist is known: Evennia puts a connection
        back in a body only together with its account.
        """
        listed = list(obj.sessions.all())
        in_it = [s for s in listed if s.puppet == obj]
        for listed_only in listed:
            if not any(listed_only is s for s in in_it):
                obj.sessions.remove(listed_only)
        mine = [s for s in in_it if s.account == self]
        theirs = [s for s in in_it
                  if s.account is not None and s.account != self]
        if not theirs:
            if mine:
                obj.account = self
            else:
                close_what_is_open_on(obj)
                del obj.account
            super().puppet_object(session, obj)
            return
        where_it_stands = obj.location is not None
        if where_it_stands:
            obj.ndb.changing_hands = True
        try:
            close_what_is_open_on(obj)
            for leaving in theirs:
                leaving.account.msg(
                    MSG_SLEEVE_TAKEN_BACK.format(name=obj.key),
                    session=leaving)
                leaving.account.unpuppet_object(leaving)
            if mine:
                # Evennia takes a name off a body only when its last
                # connection leaves it.
                obj.account = self
            super().puppet_object(session, obj)
        finally:
            if where_it_stands:
                obj.ndb.changing_hands = None
                if not obj.sessions.count():
                    # The leaving the mark held back.
                    try:
                        obj.at_post_unpuppet(theirs[-1].account)
                    except Exception:  # noqa: BLE001 — must not hide what failed the waking
                        logger.log_trace(
                            f"#{obj.id} could not be taken off the grid "
                            f"after a hand-over that failed (#4011).")
            for left in theirs:
                if left.puppet is not None:
                    continue
                try:
                    left.account.msg(
                        left.account.at_look(
                            target=characters_listed(left.account),
                            session=left),
                        session=left)
                except Exception:  # noqa: BLE001 — a courtesy must not undo the waking
                    logger.log_trace(
                        f"The out-of-character screen could not be shown "
                        f"to account #{left.account.id} (#4011).")

    def at_look(self, target=None, session=None, **kwargs):
        """
        The out-of-character screen lists the sleeves an account can wake
        in, so archived sleeves are left out of it (#3990), as they are
        when a login picks the sleeve to wake (#2614, #4005). Stock `ooc`, and `look` while
        out of character, hand this the account's whole list.

        If that leaves nothing, the list is shown as it was handed over.
        Stock Evennia answers an empty list with "You don't have a
        character yet. Use charcreate.", which is false of an account
        whose sleeves are all archived and names a stock command the
        account does not have (#3992). An account is in that
        state only if its living sleeve was shelved on the website while
        it was out of character; what it should be shown then is not
        decided. (After a restart of the Server such an account is
        given the character menu, if it has no `ooc` it may use: #4012.)
        """
        from evennia.utils.utils import is_iter
        if target and is_iter(target):
            living = [body for body in target
                      if body and not getattr(body, "is_archived", False)]
            target = living or target
        text = super().at_look(target=target, session=session, **kwargs)
        # An account with no character at all (staff destroyed its last
        # body while it was connected): stock Evennia tells it to use
        # `charcreate`, which the account no longer has (#3992). The
        # sentence comes out and nothing is put in its place; its next
        # login opens the character menu.
        text = text.replace(_STOCK_NO_CHARACTER_LINE, "")
        # `ic` and `ooc` are staff's (#4000), and the screen does not
        # name a command the account does not have. This screen belongs
        # to an account that is in no body, so the command is asked
        # about the account.
        from commands.CmdAdmin import CmdIC
        if not CmdIC().access(self, "cmd"):
            text = text.replace(_IC_HELP_LINES, "")
            text = text.replace(_STOCK_IC_IN_THE_HEADING, "")
        return text

    def respawn_candidate(self):
        """The archived sleeve this account may respawn from, or None.

        `db.last_character` is written by the death path and was read
        RAW by the telnet login while the web view validated it first
        (#2615). Whatever sat there -- a living sleeve, a deleted one,
        one transferred to another account -- was handed to the respawn
        flow as the character being replaced.

        One door now. Both callers ask this, and it CLEARS a reference
        that does not qualify, so a stale value is repaired on the way
        past rather than left for the next login to trip over.

        Returns:
            The archived character, or None (having cleared the
            attribute when the reference was alive or broken).
        """
        old = self.db.last_character
        if not old:
            return None
        try:
            _ = old.key                  # a deleted sleeve raises here
            if old.is_archived:
                return old
        except (AttributeError, TypeError):
            self.db.last_character = None
            return None
        # Alive: they are not a respawn candidate, and the stale
        # pointer would misreport the next death.
        self.db.last_character = None
        return None

    def respawn_owed(self) -> bool:
        """Whether `respawn_candidate()` would return a sleeve, asked
        without repairing anything.

        `respawn_candidate()` clears a pointer that does not qualify. That
        is right where a flow is about to start: a login, the Decant
        Sleeve page. It is wrong for a question asked from a website
        request about an account that has a living sleeve.
        `archive_character` sets `last_character` before it sets the
        archived flag, so a request landing between the two would read the
        dying sleeve as living and clear the pointer to a death that is
        still owed (#3931).

        Returns:
            True when `last_character` names an archived sleeve.
        """
        old = self.db.last_character
        if not old:
            return False
        try:
            _ = old.key      # the probe `respawn_candidate()` makes
            return bool(old.is_archived)
        except (AttributeError, TypeError):
            return False

    def at_post_login(self, session=None, **kwargs):
        """
        Called after successful login, handles character detection and auto-puppeting.
        
        We override the default entirely because we have custom logic for:
        - Auto-puppeting single characters
        - Starting character creation for new accounts
        - Handling archived characters

        Overriding the PUPPETING is the reason; overriding the rest was
        an accident (#2613). Evennia's default does three things before
        it puppets — restore saved protocol flags, send the ``logged_in``
        OOB message, and post *"|G{key} connected|n"* to the connect
        channel — and replacing the method wholesale dropped all three.
        `at_disconnect` is NOT overridden, so its matching red line still
        posts: MudInfo held **2,847 disconnects and zero connects**, in
        the channel whose job is telling staff who is on.

        Done here rather than via `super()` deliberately: the default
        ends by auto-puppeting, and calling it would run that a second
        time alongside the custom logic below.
        """
        # -- the non-puppeting preamble of Evennia's default (#2613) --
        protocol_flags = self.attributes.get("_saved_protocol_flags", {})
        if session and protocol_flags:
            session.update_flags(**protocol_flags)
        if session:
            session.msg(logged_in={})
        try:
            self._send_to_connect_channel(f"|G{self.key} connected|n")
        except Exception:  # noqa: BLE001 — an announcement never blocks a login
            from evennia.utils import logger
            logger.log_trace(
                f"connect-channel announcement failed for {self.key}")

        # The rest reads the account's sleeves and acts at once on what
        # it finds, so it waits for a decant that is in progress for this
        # account at another door (#4006).
        with decanting(self):
            self._wake_or_decant(session)

    def open_character_menu(self, archived_sleeves):
        """
        Open the character menu for this account, which has no living
        sleeve: the respawn choice when a respawn is owed, the
        first-character menu otherwise.

        Asked by a login (`_wake_or_decant`), and after a restart of the
        Server for an account it left with no menu and no way back in
        (`place_connections_after_a_restart` in commands/charcreate.py,
        #4012).

        Args:
            archived_sleeves: The account's archived sleeves, as
                `_sleeves_split` gives them.
        """
        # Import here to avoid circular imports
        try:
            from commands.charcreate import start_character_creation

            # Restore last_character if it's missing but we have archived characters
            # This handles cases where last_character was cleared or lost
            if not self.db.last_character and archived_sleeves:
                # Most recently archived sleeve (tag-indexed split above)
                self.db.last_character = max(
                    archived_sleeves,
                    key=lambda c: c.db.archived_date or 0)

            # Check if they have a last_character (from death or manual archival)
            # If so, use respawn flow with flash clone + template options
            # Validated, not read raw (#2615) — the same check the
            # web respawn view makes, so the two doors cannot
            # disagree about what is respawnable.
            old_character = self.respawn_candidate()
            is_respawn = old_character is not None

            start_character_creation(self, is_respawn=is_respawn, old_character=old_character)
        except ImportError:
            # Graceful fallback if charcreate not available yet
            self.msg("|rCharacter creation system not available. Please contact an admin.|n")

    def _wake_or_decant(self, session):
        """
        Put a connection that has just logged in where it belongs: at the
        character menu, or in the account's sleeve.

        `at_post_login` calls this under the account's decant lock
        (`decanting`). The website builds a sleeve on a thread of its
        own, and the body is on the account's list from the moment it is
        made, while the page is still setting it up and has yet to take
        it off the grid. A login that read the list then would wake the
        player in that body; the page would go on to take it off the
        grid under them, or remove it if its build failed (#4006). Under
        the lock the login waits for the page; `decanting` says for how
        long at most, and what a login that went on without the lock is
        then acting on.
        """
        # Split the account's sleeves on the tag index — one query, and the
        # archived list is reused below for the last_character restore.
        active_chars, archived_sleeves = self._sleeves_split()

        # A DECANT ALREADY IN PROGRESS IS NOT RESTARTED (#2625).
        #
        # `at_post_login` runs for EVERY session (MULTISESSION_MODE=1),
        # and with zero sleeves it used to start chargen
        # unconditionally. `EvMenu.__init__` closes any existing menu on
        # the same caller, so a second tab tore down the first one:
        # `_charcreate_exit_callback` then saw zero actives and
        # disconnected the original session with "Sleeve decantation
        # incomplete", while `start_character_creation` reset
        # `ndb.charcreate_data` and discarded everything already typed.
        #
        # Ten fields in on the web client, open a second tab, lose the
        # lot. The menu is not restarted: the session that arrives is
        # shown the menu that is open, at the step it is at.
        menu = getattr(self.ndb, "_evmenu", None)
        if not active_chars and menu:
            # ONE MENU, EVERY CONNECTION (#3988). An account's
            # connections share its menu as they share a character: each
            # is shown every screen (`CharCreateEvMenu.msg`) and any of
            # them may answer. So a session that arrives beside others is
            # shown the screen they are looking at, and only it: they
            # have it already. Owner, 2026-12-31, shown a second window
            # logging in while the first is at the character menu, with
            # the recommendation that it shows the menu at the same step
            # and the "another session" line is no longer used: "You
            # may." (Until then the arriving session was told the decant
            # was in another session and shown nothing: #2625, #3977.)
            #
            # THE CONNECTION THAT RAN THE DECANT MAY BE GONE (#3980).
            # Nothing closes the character menu when its connection
            # drops: it sits on the account, not on a body. With
            # nobody else connected on the account the menu is pointed at
            # this session and shown again, at the step they left off.
            # The menu may also be behind the account (#3982): the player
            # picked a sleeve on the website while it sat open, and that
            # sleeve has been archived since. Then it is shown from the
            # start, as the respawn menu for that sleeve
            # (`show_menu_again`).
            #
            # A menu with nothing to show, one whose first step failed,
            # is left to the notice below, as before: something is better
            # than silence. It is the one use the line still has.
            others = [s for s in self.sessions.all() if s is not session]
            if session is not None and menu.nodetext:
                from commands.charcreate import show_menu_again, show_the_step_to
                if others:
                    show_the_step_to(menu, session)
                else:
                    menu._session = session
                    show_menu_again(menu)
                return
            self.msg(
                "|yYou're already decanting a sleeve in another "
                "session.|n Finish there, or disconnect it and "
                "reconnect here.",
                session=session,
            )
            return

        # A MENU LEFT ATTACHED AFTER THE SLEEVE WAS MADE ELSEWHERE (#3986).
        #
        # The same dropped connection, the other way round: the player
        # left a character menu open, made their sleeve on the website,
        # and logs in again. The branches below would put them in the
        # sleeve with the menu still attached to the account, where it
        # takes every line they type that is not an exit. With nobody
        # else connected, a character menu that has nothing left to ask
        # (`ended_because_the_sleeve_exists`) is ended here, before
        # anything is typed: it says a sleeve has already been decanted
        # and wakes them in it (the newest, with several living
        # sleeves), which is what the login is for. With another
        # connection on the account the menu is left to the first line
        # typed into it. Connections are told apart by identity: two
        # windows from one address compare equal.
        if active_chars and menu:
            others = [s for s in self.sessions.all() if s is not session]
            if session is not None and not others:
                from commands.charcreate import ended_because_the_sleeve_exists
                if ended_because_the_sleeve_exists(menu, arriving=session):
                    return

        # CRITICAL: Only start character creation if there are ZERO active characters
        if not active_chars:
            self.open_character_menu(archived_sleeves)
        else:
            # A living sleeve: the account is woken in it. With several
            # (staff may hold several; a player only by staff's hand) it
            # is the one of them it played last (`sleeve_to_wake`,
            # #4005). The list of them is what `ooc` shows.
            #
            # Another account that is in that sleeve is put out of it
            # (`puppet_object`, #4011).
            #
            # Chosen among `active_chars`, not the account's whole list:
            # archived sleeves are dead and are not woken.
            if session:
                self.puppet_object(session, self.sleeve_to_wake(active_chars))
            else:
                # No session means we can't auto-puppet - this shouldn't happen
                self.msg("|yAuto-puppet failed: No session. Reconnect to wake.|n")


class Guest(DefaultGuest):
    """
    This class is used for guest logins. Unlike Accounts, Guests and their
    characters are deleted after disconnection.
    """

    pass
