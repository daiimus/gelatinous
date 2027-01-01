"""A sleeve goes back to its own account (#4011).

Staff of Developer rank can step into any body, a player's sleeve
included. Stock Evennia then refuses that sleeve to its own account
("NAME is already puppeted by another Account."), so a player who logged
in while staff were in their sleeve was left connected and out of
character, with no menu.

Owner, 2026-12-31, asked whether to build a small menu that wakes a
player who is out of character: "I don't think a new menu makes sense.
The game design should be setup in such a fashion where ic/ooc isn't ever
required to be entered. Mind you, this would be subject to change." Then
shown four cases with a recommendation for each; the second was a player
who logs in while staff are in their sleeve, recommended to get their
body, with the staff member put out of it and told why. His answer to the
four: "Your recommmendation is fine but situation 3 should never occur,
no?"

`Account.puppet_object` now puts the other account's connections out of a
sleeve that is the waking account's own, tells them why, and wakes its
own account in it. The body's hooks read a mark the hand-over sets, so
that to the room nothing happens: the body stays on the grid where it
stands, keeps its posture, and the room is told neither that it went
vacant nor that it stirs.

Nothing stands in for `puppet_object`: connections are made the way the
Portal makes them, and the login is the game's own. `EvenniaTest` stands
a Mock in for the session handler's `data_out`, which is where what each
connection is sent can be read.
"""
from unittest import mock

import evennia
from evennia import create_object
from evennia.server.serversession import ServerSession
from evennia.utils.test_resources import EvenniaTest

from typeclasses.characters import Character
from world.insurance import void_policy

SLEEVE = "Ottilie Brandt I"
TAKEN_BACK = ("Ottilie Brandt I has been taken back by the account it "
              "belongs to. You are out of character.")
STOCK_REFUSAL = "is already puppeted by another Account."


class _Staged(EvenniaTest):
    """`self.player` is an ordinary player with one living sleeve and
    nobody connected. `self.staff` is a Developer, connected on
    `self.session`."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player, self.staff = self.account2, self.account
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the player must start with nobody connected")
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.sleeve = self.a_sleeve(SLEEVE)
        self.sent = evennia.SESSION_HANDLER.data_out
        patcher = mock.patch("world.identity_utils.msg_room_identity")
        self.room_told = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._leave)

    def tearDown(self):
        # Before `EvenniaTest` deletes the accounts.
        self._leave()
        super().tearDown()

    def _leave(self):
        for account in (self.player, self.staff):
            for session in list(account.sessions.all()):
                if session.puppet is not None and session.puppet.pk:
                    account.unpuppet_object(session)
                if account is self.player or session is not self.session:
                    del evennia.SESSION_HANDLER[session.sessid]

    def a_sleeve(self, key, owner=None):
        """A living sleeve, off the grid as one nobody is in, with the
        lock `create_character` gives it."""
        owner = owner or self.player
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        body.locks.add(f"puppet:id({body.id}) or pid({owner.id}) "
                       "or perm(Developer) or pperm(Developer)")
        owner.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body

    def connect(self, account, sessid):
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"),
                           evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        return evennia.SESSION_HANDLER.session_from_sessid(sessid)

    def log_in(self, sessid=80):
        """The player logs in. Returns their connection."""
        session = self.connect(self.player, sessid)
        evennia.SESSION_HANDLER.login(session, self.player, testmode=True)
        return session

    def staff_step_in(self, body=None, session=None):
        body = body or self.sleeve
        session = session or self.session
        self.staff.puppet_object(session, body)
        self.assertEqual(session.puppet, body,
                         "harness: staff did not get into the body")
        self.room_told.reset_mock()
        return body

    def texts_sent(self, session):
        return [str(call.kwargs.get("text")) for call
                in self.sent.call_args_list
                if call.args and call.args[0] is session
                and call.kwargs.get("text") is not None]

    def read(self, session, fragment):
        return any(fragment in text for text in self.texts_sent(session))

    def room_lines(self):
        return [call.args[1] for call in self.room_told.call_args_list]


class ThePlayerLogsInWhileStaffAreInTheirSleeve(_Staged):

    def test_the_player_wakes_in_it(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(self.sleeve.account, self.player)
        self.assertEqual(list(self.sleeve.sessions.all()), [window])

    def test_staff_are_put_out_and_told_why(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertIsNone(self.session.puppet)
        self.assertTrue(self.read(self.session, TAKEN_BACK),
                        self.texts_sent(self.session))
        self.assertFalse(self.read(window, TAKEN_BACK))

    def test_the_player_does_not_read_evennias_refusal(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertFalse(self.read(window, STOCK_REFUSAL),
                         self.texts_sent(window))

    def test_the_player_is_shown_the_room(self):
        self.staff_step_in()
        window = self.log_in()
        self.assertTrue(self.read(window, self.room1.key),
                        self.texts_sent(window))

    def test_the_room_is_told_nothing(self):
        self.staff_step_in()
        self.log_in()
        self.assertEqual(self.room_lines(), [])

    def test_the_body_is_not_taken_off_the_grid(self):
        """It is where the other account left it at every moment: when
        the waking begins (an ordinary leaving would have stowed it by
        then, and the waking would put it back) and afterwards."""
        self.staff_step_in()
        self.sleeve.move_to(self.room2, quiet=True)
        where = []
        real = Character.at_pre_puppet

        def waking_begins(body, account, session=None, **kwargs):
            where.append(body.location)
            return real(body, account, session=session, **kwargs)

        with mock.patch.object(Character, "at_pre_puppet", waking_begins):
            self.log_in()
        self.assertEqual(where, [self.room2])
        self.assertEqual(self.sleeve.location, self.room2)

    def test_it_keeps_its_posture(self):
        self.staff_step_in()
        self.sleeve.db.posture = "sitting"
        self.log_in()
        self.assertEqual(self.sleeve.db.posture, "sitting")

    def test_the_mark_is_gone_afterwards(self):
        self.staff_step_in()
        self.log_in()
        self.assertIsNone(self.sleeve.ndb.changing_hands)

    def test_the_mark_is_gone_when_the_waking_then_fails(self):
        self.staff_step_in()
        with mock.patch.object(Character, "at_pre_puppet",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.log_in()
        self.assertIsNone(self.sleeve.ndb.changing_hands)
        self.assertIsNone(self.session.puppet)

    def test_the_sleeve_is_noted_as_the_one_played_last(self):
        self.staff_step_in()
        self.log_in()
        self.assertEqual(self.player.db.sleeve_played_last, self.sleeve)

    def test_every_window_the_other_account_has_in_it_is_put_out(self):
        self.staff_step_in()
        second = self.connect(self.staff, 81)
        with mock.patch.object(self.staff, "at_post_login"):
            evennia.SESSION_HANDLER.login(second, self.staff, testmode=True)
        self.staff_step_in(session=second)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)

        window = self.log_in()

        self.assertEqual([self.session.puppet, second.puppet], [None, None])
        self.assertTrue(self.read(self.session, TAKEN_BACK))
        self.assertTrue(self.read(second, TAKEN_BACK))
        self.assertEqual(list(self.sleeve.sessions.all()), [window])

    def test_a_second_window_of_the_players_then_joins_as_usual(self):
        self.staff_step_in()
        self.log_in()
        second = self.log_in(sessid=82)
        self.assertEqual(second.puppet, self.sleeve)
        self.assertEqual(len(self.sleeve.sessions.all()), 2)
        self.assertEqual(self.room_lines(), [])


class Controls(_Staged):
    """What an ordinary waking and an ordinary leaving do, so that the
    tests above are seen to differ from them."""

    def test_a_login_with_nobody_in_the_sleeve_tells_the_room_it_stirs(self):
        window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("stirs", self.room_lines()[0])
        self.assertFalse(self.read(self.session, TAKEN_BACK))

    def test_stepping_out_takes_the_body_off_the_grid_and_stands_it_up(self):
        self.staff_step_in()
        self.sleeve.db.posture = "sitting"
        self.staff.unpuppet_object(self.session)
        self.assertIsNone(self.sleeve.location)
        self.assertEqual(self.sleeve.db.posture, "standing")
        self.assertEqual(len(self.room_lines()), 1)
        self.assertIn("goes still", self.room_lines()[0])


class WhatIsRefusedAsBefore(_Staged):

    def test_a_body_that_is_not_the_accounts_own(self):
        """The player is given staff rank here so that access is not
        what refuses them: another account is in the body, and it is
        not theirs to take."""
        self.player.permissions.add("Developer")
        somebody = create_object(Character, key="A Bartender",
                                 location=self.room1)
        self.staff_step_in(somebody)
        window = self.log_in()
        self.player.puppet_object(window, somebody)
        self.assertEqual(self.session.puppet, somebody)
        self.assertNotEqual(window.puppet, somebody)
        self.assertTrue(self.read(window, STOCK_REFUSAL),
                        self.texts_sent(window))
        self.assertFalse(self.read(self.session, "taken back"))

    def test_a_sleeve_the_account_has_no_access_to(self):
        """Nobody is put out for a waking that would be refused."""
        self.staff_step_in()
        self.sleeve.locks.add("puppet:perm(Developer)")
        window = self.log_in()
        self.assertEqual(self.session.puppet, self.sleeve)
        self.assertIsNone(window.puppet)
        self.assertFalse(self.read(self.session, "taken back"))
        self.assertTrue(self.read(window, "You don't have permission"),
                        self.texts_sent(window))

    def test_a_body_left_with_an_account_that_is_not_connected(self):
        """Evennia enters such a body; nobody is there to put out or to
        tell."""
        self.staff_step_in()
        with mock.patch.object(type(self.staff), "is_connected",
                               new_callable=mock.PropertyMock,
                               return_value=False):
            window = self.log_in()
        self.assertEqual(window.puppet, self.sleeve)
        self.assertFalse(self.read(self.session, "taken back"))

    def test_staff_cannot_take_a_players_sleeve_while_the_player_is_in_it(self):
        window = self.log_in()
        self.staff.puppet_object(self.session, self.sleeve)
        self.assertEqual(window.puppet, self.sleeve)
        self.assertNotEqual(self.session.puppet, self.sleeve)
        self.assertTrue(self.read(self.session, STOCK_REFUSAL),
                        self.texts_sent(self.session))
        self.assertFalse(self.read(window, "taken back"))


class StaffTakeTheirOwnSleeveBackToo(_Staged):
    """Under `puppet_object`, so under every door: here as staff's `ic`
    calls it, for a sleeve of their own that another staff account is
    in."""

    def test_the_other_staff_account_is_put_out(self):
        self.player.permissions.add("Developer")
        theirs = self.a_sleeve("Jorge Jackson I", owner=self.staff)
        window = self.log_in()                       # in their own sleeve
        self.player.puppet_object(window, theirs)    # then into staff's
        self.assertEqual(window.puppet, theirs)
        self.room_told.reset_mock()

        self.staff.puppet_object(self.session, theirs)

        self.assertEqual(self.session.puppet, theirs)
        self.assertIsNone(window.puppet)
        self.assertTrue(self.read(
            window, "Jorge Jackson I has been taken back by the account it "
                    "belongs to. You are out of character."),
            self.texts_sent(window))
        self.assertEqual(self.room_lines(), [])
