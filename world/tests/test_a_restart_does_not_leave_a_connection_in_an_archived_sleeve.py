"""A restart does not leave a connection in an archived sleeve (#4015).

A player's character dies: the game takes the player out of the body,
archives it and opens the respawn menu. None of that is told to the
Portal, which keeps every connection across a restart of the Server and
tells the new Server which body each was in. If the Server restarts on a
record from before the death, Evennia puts the connection back in the body
that record names, with no hook and no access check. The player was then
inside the archived body with no respawn menu and nothing on screen, until
they reconnected. The record is that old when the Server dies some time
after the death, and for a beheading that finishes in the moment after a
reload's hand-over (a beheading is completed by a delayed call, which a
stopping Server does not pause).

Owner, 2027-01-01, first asked of this issue "Did you verify it existed?",
"Is there a method to Evennia's path? We want to respect vanilla evennia,
do we not?" and "Are you able to duplicate it or is this pure theory?".
Then, shown that case and what would change (after a restart, the game
checks for a connection sitting in an archived body, takes it out, and
opens the respawn menu as a login would), and asked "Shall I narrow #4015
to the dead-character case and close the other cases as Evennia's own
behaviour?": "Yes."

The rig is what duplicated it. Evennia's real Portal-side session handler
runs beside its real Server-side one. What the Server's own code sends
the Portal here is a login and the syncs (`SLOGIN`, `SSYNC`; the rig
checks, each time a new Server has come up, that nothing else was
sent), and each is delivered to the Portal handler the way
server/portal/amp_server.py delivers it. A new Server is given the
Portal handler's own records, as `PSYNC` gives them, before the game's
step after a start runs. The login is the game's own and is not in test
mode, so the Portal is told of it. The death is the game's own last step
of a death. Missing: the wire between the two halves, the process
boundary, and a process that actually dies.
"""
import copy
from unittest import mock

import evennia
from evennia import create_object, create_script
from evennia.server.portal import amp
from evennia.server.portal.portalsessionhandler import PortalSessionHandler
from evennia.server.session import Session
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from typeclasses.characters import Character
from world.insurance import void_policy
from world.tests.test_a_menu_ends_once_the_sleeve_exists import (
    CHOICE, CONFIRM)

SLEEVE = "Ottilie Brandt I"
TAKEN_OUT = "was taken out of it (#4015)"


class PortalSide(Session):
    """What the Portal keeps for one connection: Evennia's own Session,
    which each of its protocols is."""

    def at_login(self):
        pass

    def disconnect(self, reason=None):
        pass

    def data_out(self, **kwargs):
        pass


class _Rig(EvenniaTest):
    """`self.player` is an ordinary player with one living sleeve and
    nobody connected. `self.staff` is a Developer."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player, self.staff = self.account2, self.account
        for account in (self.player, self.staff):
            for body in list(account.characters):
                account.characters.remove(body)
        self.sleeve = self.a_sleeve(SLEEVE, self.player)
        self.sent = evennia.SESSION_HANDLER.data_out
        told = mock.patch("world.identity_utils.msg_room_identity")
        self.room_told = told.start()
        self.addCleanup(told.stop)
        self.portal = PortalSessionHandler()
        self.wire = []
        service = mock.Mock()
        service.amp_protocol.send_AdminServer2Portal.side_effect = self.deliver
        wired = mock.patch.object(evennia, "EVENNIA_SERVER_SERVICE", service)
        wired.start()
        self.addCleanup(wired.stop)
        self.addCleanup(self._leave)

    def tearDown(self):
        # Before `EvenniaTest` deletes the accounts.
        self._leave()
        super().tearDown()

    def _leave(self):
        for account in (self.player, self.staff):
            for session in list(account.sessions.all()):
                if session is self.session:
                    continue
                if session.puppet is not None and session.puppet.pk:
                    account.unpuppet_object(session)
                evennia.SESSION_HANDLER.pop(session.sessid, None)

    def a_sleeve(self, key, owner):
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        body.locks.add(f"puppet:id({body.id}) or pid({owner.id}) "
                       "or perm(Developer) or pperm(Developer)")
        owner.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    # -- the Portal's half ------------------------------------------------

    def deliver(self, session, operation="", **kwargs):
        """Server -> Portal, as amp_server.py acts on it. What crosses
        the wire is a copy."""
        kwargs = copy.deepcopy(kwargs)
        data = kwargs.get("sessiondata")
        self.wire.append(operation)
        if operation == amp.SLOGIN:
            kept = self.portal.get(session.sessid)
            if kept:
                self.portal.server_logged_in(kept, data)
        elif operation == amp.SSYNC:
            self.portal.server_session_sync(data, kwargs.get("clean", True))

    def the_portal_holds(self, sessid=80):
        """The body the Portal's record names for a connection."""
        return self.portal[sessid].get_sync_data().get("puid")

    # -- what happens -----------------------------------------------------

    def log_in(self, account=None, sessid=80):
        """A window connects at the Portal and logs in at the Server."""
        account = account or self.player
        kept = PortalSide()
        kept.init_session("telnet", ("localhost", "testmode"), self.portal)
        kept.sessid = sessid
        self.portal[sessid] = kept
        handler = evennia.SESSION_HANDLER
        handler.portal_connect(copy.deepcopy(kept.get_sync_data()))
        session = handler.session_from_sessid(sessid)
        handler.login(session, account)
        return session

    def hand_over(self):
        """What the Server sends the Portal as it stops for a reload."""
        evennia.SESSION_HANDLER.all_sessions_portal_sync()

    def dies(self, body=None):
        """The game's own last step of a death."""
        body = body or self.sleeve
        script = create_script(
            "typeclasses.death_progression.DeathProgressionScript",
            obj=body, autostart=False)
        script._handle_corpse_creation_and_transition(body)
        self.assertTrue(body.is_archived, "harness: the death did not archive")

    def a_new_server_comes_up(self, before_the_step=None):
        """Memory is gone and the database is as it was. The new Server
        is given the Portal's own records; then the game's step after a
        start runs. Returns what that step returns."""
        record = copy.deepcopy(self.portal.get_all_sync_data())
        handler = evennia.SESSION_HANDLER
        for obj in (self.player, self.staff, self.sleeve):
            obj.nattributes.clear()
            # As each is built again at a start, from what is stored.
            obj.cmdset.update(init_mode=True)
        for account in (self.player, self.staff):
            self.assertEqual(
                charcreate._may_step_out_of_character(account),
                account is self.staff,
                "harness: who has `ooc` is not as the game has it")
        kept = {sid: s for sid, s in handler.items() if sid not in record}
        for sid in list(record):
            handler.pop(sid, None)
        handler.portal_sessions_sync(record)
        handler.update(kept)
        self.sent.reset_mock()
        self.room_told.reset_mock()
        if before_the_step is not None:
            before_the_step()
        placed = charcreate.place_connections_after_a_restart()
        self.assertLessEqual(
            set(self.wire), {amp.SLOGIN, amp.SSYNC},
            "harness: the Server sent the Portal something the rig drops")
        return placed

    def window(self, sessid=80):
        return evennia.SESSION_HANDLER.session_from_sessid(sessid)

    def shown(self, sessid=80):
        new = self.window(sessid)
        return [str(call.kwargs.get("text")) for call
                in self.sent.call_args_list
                if call.args and call.args[0] is new
                and call.kwargs.get("text") is not None]

    def times_shown(self, fragment, sessid=80):
        return sum(fragment in text for text in self.shown(sessid))


class WhatTheFixRestsOn(_Rig):
    """Evennia's side, run and not only read."""

    def test_a_waking_tells_the_portal_nothing(self):
        session = self.log_in()
        self.assertEqual(session.puppet, self.sleeve)
        self.assertEqual(self.wire, [amp.SLOGIN])
        self.assertIsNone(self.the_portal_holds())

    def test_a_hand_over_tells_it_the_body(self):
        self.log_in()
        self.hand_over()
        self.assertEqual(self.the_portal_holds(), self.sleeve.id)

    def test_a_death_tells_it_nothing(self):
        self.log_in()
        self.hand_over()
        before = len(self.wire)
        self.dies()
        self.assertEqual(self.wire[before:], [])
        self.assertEqual(self.the_portal_holds(), self.sleeve.id)
        # The game itself has taken the player out and opened the menu.
        self.assertIsNone(self.window().puppet)
        self.assertIsNotNone(self.player.ndb._evmenu)

    def test_control_a_reload_with_nobody_dead_changes_nothing(self):
        self.log_in()
        self.hand_over()
        self.assertEqual(self.a_new_server_comes_up(), (0, 0))
        self.assertEqual(self.window().puppet, self.sleeve)
        self.assertEqual(self.sleeve.location, self.room1)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.shown(), [])
        self.assertEqual(self.room_told.call_count, 0)

    def test_control_a_death_and_then_an_ordinary_reload(self):
        """The hand-over says the player is in no body, and the step
        after a start gives them the menu back (#4012)."""
        self.log_in()
        self.dies()
        self.hand_over()
        self.assertIsNone(self.the_portal_holds())
        self.assertEqual(self.a_new_server_comes_up(), (1, 0))
        self.assertIsNone(self.window().puppet)
        self.assertEqual(self.times_shown(CHOICE), 1)


class APlayerPutBackInTheirDeadBody(_Rig):

    def after_a_death_the_restart_did_not_know_of(self):
        """The Portal's record is from before the death. (The order a
        beheading at a reload gives; a Server that dies some time after
        the death is the test further down.)"""
        self.log_in()
        self.hand_over()
        self.dies()
        self.limbo = self.sleeve.location
        self.assertIsNotNone(self.limbo, "harness: the death left it nowhere")
        return self.a_new_server_comes_up()

    def test_they_are_taken_out_and_given_the_respawn_menu(self):
        self.assertEqual(self.after_a_death_the_restart_did_not_know_of(),
                         (1, 0))
        self.assertIsNone(self.window().puppet)
        self.assertIsNotNone(self.player.ndb._evmenu)
        self.assertEqual(self.times_shown(CHOICE), 1)
        self.assertEqual(self.player.ndb.charcreate_old_character,
                         self.sleeve)
        # The menu is what they are shown, and not the screen of an
        # account that is out of character.
        self.assertEqual(self.times_shown("Out-of-Character"), 0)

    def test_the_body_stays_archived_and_nobody_is_in_it(self):
        self.after_a_death_the_restart_did_not_know_of()
        self.assertTrue(self.sleeve.is_archived)
        self.assertEqual(self.sleeve.sessions.count(), 0)
        self.assertIsNone(self.sleeve.account)
        self.assertEqual(self.player.active_sleeves, [])

    def test_a_line_typed_afterwards_is_answered_by_the_menu(self):
        """The first of the sleeves on offer is picked, and the menu
        goes on to its confirmation."""
        self.after_a_death_the_restart_did_not_know_of()
        self.assertEqual(self.times_shown(CONFIRM), 0)
        evennia.SESSION_HANDLER.data_in(self.window(), text=(("1",), {}))
        self.assertEqual(self.times_shown(CONFIRM), 1, self.shown())

    def test_a_body_that_stood_in_limbo_stays_there(self):
        """The leaving hook takes a body off the grid and tells its
        room; a body that stood in Limbo is put back."""
        self.after_a_death_the_restart_did_not_know_of()
        self.assertEqual(self.limbo, charcreate.get_start_location())
        self.assertEqual(self.sleeve.location, self.limbo)
        self.assertEqual(self.room_told.call_count, 1)
        self.assertEqual(self.room_told.call_args.args[0], self.limbo)
        self.assertIn("goes still", self.room_told.call_args.args[1])

    def test_a_body_that_stood_anywhere_else_is_left_off_the_grid(self):
        """As the leaving hook leaves any body nobody is in."""
        self.log_in()
        self.hand_over()
        self.dies()
        self.sleeve.location = self.room1        # moved there by staff, say
        self.assertEqual(self.a_new_server_comes_up(), (1, 0))
        self.assertIsNone(self.window().puppet)
        self.assertIsNone(self.sleeve.location)

    def test_one_who_has_respawned_since_is_woken_in_the_new_sleeve(self):
        """The likeliest case of a Server that died some time after a
        death: the player has long since picked a new sleeve."""
        self.log_in()
        self.hand_over()
        self.a_new_server_comes_up()            # an earlier, ordinary reload
        self.dies()
        new = self.a_sleeve("Ottilie Brandt II", self.player)
        self.player.ndb._evmenu.close_menu()
        self.player.puppet_object(self.window(), new)
        self.assertEqual(self.window().puppet, new,
                         "harness: the respawn did not wake them")
        self.assertEqual(self.the_portal_holds(), self.sleeve.id)
        self.assertEqual(self.a_new_server_comes_up(), (0, 1))   # no hand-over
        self.assertEqual(self.window().puppet, new)
        self.assertIsNone(self.player.ndb._evmenu)
        self.assertEqual(self.times_shown(CHOICE), 0)
        self.assertEqual(self.sleeve.sessions.count(), 0)

    def test_the_same_after_a_server_that_died_some_time_after_the_death(self):
        self.log_in()
        self.hand_over()
        self.a_new_server_comes_up()            # an earlier, ordinary reload
        self.dies()
        self.assertEqual(self.the_portal_holds(), self.sleeve.id)
        self.assertEqual(self.a_new_server_comes_up(), (1, 0))   # no hand-over
        self.assertIsNone(self.window().puppet)
        self.assertEqual(self.times_shown(CHOICE), 1)

    def test_it_is_written_in_the_log(self):
        with mock.patch("evennia.utils.logger.log_info") as logged:
            self.after_a_death_the_restart_did_not_know_of()
        lines = [call.args[0] for call in logged.call_args_list
                 if call.args and TAKEN_OUT in call.args[0]]
        self.assertEqual(len(lines), 1, logged.call_args_list)
        self.assertIn(f"#{self.player.id}", lines[0])
        self.assertIn(f"#{self.sleeve.id}", lines[0])

    def test_two_windows_both_in_the_dead_body(self):
        self.log_in(sessid=80)
        self.log_in(sessid=81)
        self.hand_over()
        self.dies()
        self.assertEqual((self.the_portal_holds(80), self.the_portal_holds(81)),
                         (self.sleeve.id, self.sleeve.id))
        self.assertEqual(self.a_new_server_comes_up(), (1, 0))
        self.assertEqual((self.window(80).puppet, self.window(81).puppet),
                         (None, None))
        self.assertEqual(self.sleeve.sessions.count(), 0)
        self.assertEqual((self.times_shown(CHOICE, 80),
                          self.times_shown(CHOICE, 81)), (1, 1))

    def test_two_windows_one_in_the_dead_body_and_one_in_none(self):
        """The first was in the body at the last reload; the second
        logged in after it, so the Portal holds no body for it."""
        self.log_in(sessid=80)
        self.hand_over()
        self.a_new_server_comes_up()
        self.log_in(sessid=81)
        self.assertEqual(self.window(81).puppet, self.sleeve)
        self.dies()
        self.assertEqual((self.the_portal_holds(80), self.the_portal_holds(81)),
                         (self.sleeve.id, None))
        self.assertEqual(self.a_new_server_comes_up(), (1, 0))
        self.assertEqual((self.window(80).puppet, self.window(81).puppet),
                         (None, None))
        self.assertEqual((self.times_shown(CHOICE, 80),
                          self.times_shown(CHOICE, 81)), (1, 1))


class Staff(_Rig):
    """Not among the cases put to the owner, which was a player. An
    archived sleeve is not woken, whichever door asks (#3990), so staff
    are taken out of one too; and staff are left as they are by the
    step after a start (#4012), so they get no menu."""

    def in_their_own_dead_body(self):
        self.theirs = self.a_sleeve("Wilhelmina Brandt I", self.staff)
        session = self.log_in(self.staff, sessid=90)
        self.assertEqual(session.puppet, self.theirs)
        self.hand_over()
        self.dies(self.theirs)
        return self.a_new_server_comes_up()

    def test_they_are_taken_out_and_get_no_menu(self):
        self.assertEqual(self.in_their_own_dead_body(), (0, 0))
        self.assertIsNone(self.window(90).puppet)
        self.assertIsNone(self.staff.ndb._evmenu)
        self.assertEqual(self.times_shown(CHOICE, 90), 0)

    def test_they_are_shown_the_out_of_character_screen(self):
        self.in_their_own_dead_body()
        self.assertEqual(self.times_shown("Out-of-Character", 90), 1,
                         self.shown(90))

    def test_in_a_players_dead_body_they_are_taken_out_too(self):
        self.log_in(self.staff, sessid=90)
        self.staff.puppet_object(self.window(90), self.sleeve)
        self.assertEqual(self.window(90).puppet, self.sleeve)
        self.hand_over()
        self.dies()
        self.assertEqual(self.a_new_server_comes_up(), (0, 0))
        self.assertIsNone(self.window(90).puppet)
        self.assertEqual(self.sleeve.sessions.count(), 0)


class WhatIsLeftAsEvenniaLeavesIt(_Rig):
    """The owner's ruling closed these as Evennia's own behaviour."""

    def test_a_living_body_the_record_still_names_is_left(self):
        """The player left it by a way that told the Portal nothing
        (staff put them out of it, say) and the Server died."""
        self.log_in()
        self.hand_over()
        self.a_new_server_comes_up()
        self.player.unpuppet_object(self.window())
        self.assertEqual(self.a_new_server_comes_up(), (0, 0))
        self.assertEqual(self.window().puppet, self.sleeve)
        self.assertEqual(self.shown(), [])


class OneWindowFailing(_Rig):

    def test_it_is_logged_and_the_accounts_other_window_is_still_tried(self):
        self.log_in(sessid=80)
        self.log_in(sessid=81)
        self.hand_over()
        self.dies()
        real = Character.at_post_unpuppet
        calls = []

        def fails_the_first_time(body, *args, **kwargs):
            calls.append(body)
            if len(calls) == 1:
                raise RuntimeError("it failed")
            return real(body, *args, **kwargs)

        with mock.patch.object(Character, "at_post_unpuppet",
                               fails_the_first_time), \
                mock.patch("evennia.utils.logger.log_trace") as logged:
            placed = self.a_new_server_comes_up()
        self.assertEqual(len(calls), 2)
        lines = [call.args[0] for call in logged.call_args_list
                 if call.args and "could not be taken out" in call.args[0]]
        self.assertEqual(len(lines), 1, logged.call_args_list)
        self.assertIn(f"#{self.player.id}", lines[0])
        self.assertIn(f"#{self.sleeve.id}", lines[0])
        out = [self.window(sid).puppet is None for sid in (80, 81)]
        self.assertEqual(sorted(out), [False, True])
        # One window still reads as in a body, so no menu is opened.
        self.assertEqual(placed, (0, 0))


class OneAccountFailing(_Rig):

    def test_it_is_logged_and_the_next_account_is_still_seen_to(self):
        """Staff's connection comes back in a body that cannot be read
        (one that has been deleted, say)."""
        self.log_in(self.staff, sessid=90)
        self.log_in(self.player, sessid=80)
        self.hand_over()
        self.dies()
        broken = mock.Mock()
        type(broken).is_archived = mock.PropertyMock(
            side_effect=RuntimeError("it failed"))

        def staff_are_in_it():
            self.window(90).puppet = broken

        with mock.patch("evennia.utils.logger.log_trace") as logged:
            placed = self.a_new_server_comes_up(before_the_step=staff_are_in_it)
        self.window(90).puppet = None
        self.assertTrue(any(
            call.args and f"#{self.staff.id}" in call.args[0]
            and "was not placed" in call.args[0]
            for call in logged.call_args_list), logged.call_args_list)
        self.assertEqual(placed, (1, 0))
        self.assertIsNone(self.window(80).puppet)
        self.assertEqual(self.times_shown(CHOICE, 80), 1)
