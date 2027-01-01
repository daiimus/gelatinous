"""An account with several living sleeves is woken in the one it played
last (#4005).

An account may hold one living sleeve. Staff are exempt from the limit,
and staff can give a player's account a second by hand. Such an account
used to log in to a list of its sleeves and was woken in none of them
(#2614): it picked with `ic <name>`.

Owner, 2026-12-31, asked whether to build a small menu that wakes a
player who is out of character: "I don't think a new menu makes sense.
The game design should be setup in such a fashion where ic/ooc isn't ever
required to be entered. Mind you, this would be subject to change." Then
shown four cases with a recommendation for each; the third was an account
with two living sleeves that logs in, is shown a list and picks with
`ic <name>`, recommended to be woken in the sleeve it played last. His
answer to the four: "Your recommmendation is fine but situation 3 should
never occur, no?"

`Account.sleeve_to_wake` picks the sleeve a login wakes: the one living
sleeve; with several, the sleeve of its own that the account played last
(`db.sleeve_played_last`, written by `Account.puppet_object` when the
account wakes in one of its own sleeves); without such a note, or when
the sleeve it names is not among the living, the newest (not put to the
owner).

Evennia's own note, `db._last_puppet`, is not what is read: Evennia also
writes it when a first character is made, when `ic` is refused, and for
any body staff step into. The last class of this module logs in for
real, with nothing standing in for `puppet_object`, to show the note is
written by a waking and by nothing else.

The end of a character menu wakes the newest sleeve, the one that was
decanted; that door is in test_a_failed_decant_keeps_the_menu and
test_a_menu_ends_once_the_sleeve_exists.
"""
from datetime import timedelta
from unittest import mock

import evennia
from evennia import create_object
from evennia.server.serversession import ServerSession
from evennia.utils.test_resources import EvenniaTest

from typeclasses.characters import Character
from world.insurance import void_policy


class _TwoSleeves(EvenniaTest):
    """`self.account2` is an ordinary player with nobody connected. It
    has two living sleeves: `self.older`, and `self.newer`, made after
    it."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player = self.account2
        for body in list(self.player.characters):
            self.player.characters.remove(body)
        self.older = self.sleeve("Jorge Jackson I")
        self.newer = self.sleeve("Ottilie Brandt I", made_after=self.older)
        self.player.db._last_puppet = None
        self.assertIsNone(self.player.db.sleeve_played_last)
        self.assertEqual(list(self.player.active_sleeves),
                         [self.older, self.newer],
                         "harness: two living sleeves, the older first")

    def sleeve(self, key, made_after=None):
        """A living sleeve on the player's account, off the grid as a
        sleeve nobody is in. *made_after* puts its making a few seconds
        after that body's, whatever the clock's grain. That is done
        before the account's list holds it: Evennia keeps an object's
        creation time in every stored reference to it, and drops a
        reference whose time no longer matches."""
        body = create_object(Character, key=key, location=None)
        body.db.prelogout_location = self.room1
        if made_after is not None:
            body.db_date_created = (
                made_after.date_created + timedelta(seconds=5))
            body.save(update_fields=["db_date_created"])
        # The lock `create_character` gives a sleeve: its account may
        # wake in it.
        body.locks.add(f"puppet:id({body.id}) or pid({self.player.id}) "
                       "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        return body


class WhichSleeve(_TwoSleeves):

    def pick(self):
        return self.player.sleeve_to_wake(self.player.active_sleeves)

    def test_the_one_played_last(self):
        for last in (self.older, self.newer):
            with self.subTest(last=last.key):
                self.player.db.sleeve_played_last = last
                self.assertEqual(self.pick(), last)

    def test_the_newest_when_there_is_no_note(self):
        self.assertEqual(self.pick(), self.newer)

    def test_the_newest_whatever_order_they_are_listed_in(self):
        self.assertEqual(
            self.player.sleeve_to_wake([self.newer, self.older]), self.newer)

    def test_evennias_own_note_is_not_what_is_read(self):
        """Evennia writes `_last_puppet` for a first character that was
        never woken, for a refused `ic`, and for any body staff step
        into."""
        self.player.db._last_puppet = self.older
        self.assertEqual(self.pick(), self.newer)
        self.player.db.sleeve_played_last = self.older
        self.player.db._last_puppet = self.newer
        self.assertEqual(self.pick(), self.older)

    def test_the_newest_when_the_one_played_last_has_died(self):
        dead = self.sleeve("Ilse Varga I")
        self.player.db.sleeve_played_last = dead
        dead.archive_character(reason="death")
        self.assertEqual(list(self.player.active_sleeves),
                         [self.older, self.newer])
        self.assertEqual(self.pick(), self.newer)

    def test_the_newest_when_the_one_played_last_was_deleted(self):
        gone = self.sleeve("Ilse Varga I")
        self.player.db.sleeve_played_last = gone
        self.player.characters.remove(gone)
        gone.delete()
        self.assertEqual(self.pick(), self.newer)

    def test_a_dying_sleeve_counts_as_living(self):
        """Its death is not recorded yet. An account with one sleeve is
        woken in a dying body too."""
        self.older.db.death_processed = True
        self.player.db.sleeve_played_last = self.older
        self.assertEqual(self.pick(), self.older)

    def test_control_one_living_sleeve_is_that_one_whoever_was_played_last(self):
        self.player.db.sleeve_played_last = self.newer
        self.assertEqual(self.player.sleeve_to_wake([self.older]), self.older)

    def test_no_living_sleeve_is_none(self):
        self.assertIsNone(self.player.sleeve_to_wake([]))

    def test_the_newest_of_none_is_none(self):
        self.assertIsNone(self.player.newest_sleeve([]))
        self.assertEqual(
            self.player.newest_sleeve([self.newer, self.older]), self.newer)


class ALoginAsksThePicker(_TwoSleeves):
    """`puppet_object` is stood in for, so "woken" is the call it was
    given."""

    def setUp(self):
        super().setUp()
        self.puppet = mock.Mock()
        patcher = mock.patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)

    def log_in(self):
        """What a login does once the password is taken. Returns the
        connection and everything the account was sent."""
        session = mock.MagicMock()
        with mock.patch.object(self.player, "msg") as told, \
                mock.patch.object(self.player, "_send_to_connect_channel"):
            self.player.at_post_login(session=session)
        return session, [str(c.args[0]) if c.args else str(c.kwargs)
                         for c in told.call_args_list]

    def test_wakes_the_account_in_the_one_played_last(self):
        for last in (self.older, self.newer):
            with self.subTest(last=last.key):
                self.puppet.reset_mock()
                self.player.db.sleeve_played_last = last
                session, told = self.log_in()
                self.puppet.assert_called_once_with(session, last)
                self.assertEqual(told, [])

    def test_shows_no_list(self):
        self.player.db.sleeve_played_last = self.older
        with mock.patch.object(type(self.player), "at_look") as screen:
            session, told = self.log_in()
        screen.assert_not_called()
        self.assertEqual(told, [])

    def test_wakes_in_the_newest_when_there_is_no_note(self):
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.newer)

    def test_an_archived_sleeve_is_not_the_one(self):
        """The one played last has died since; it is not woken."""
        self.player.db.sleeve_played_last = self.newer
        self.newer.archive_character(reason="death")
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.older)

    # -- controls: the other branches of a login ----------------------

    def test_control_one_living_sleeve_is_woken_as_before(self):
        self.newer.archive_character(reason="death")
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.older)

    def test_control_no_living_sleeve_opens_the_character_menu(self):
        self.older.archive_character(reason="death")
        self.newer.archive_character(reason="death")
        with mock.patch(
                "commands.charcreate.start_character_creation") as menu:
            session, told = self.log_in()
        self.assertEqual(menu.call_count, 1)
        self.puppet.assert_not_called()

    def test_control_the_connect_line_is_still_announced(self):
        session = mock.MagicMock()
        with mock.patch.object(self.player,
                               "_send_to_connect_channel") as announced:
            self.player.at_post_login(session=session)
        announced.assert_called_once()
        session.msg.assert_called()


class ARealLogin(_TwoSleeves):
    """Nothing stands in for `puppet_object`: connections are made the
    way the Portal makes them, and a login is the game's own."""

    def setUp(self):
        super().setUp()
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the account must start with nobody connected")
        self.addCleanup(self._leave)

    def tearDown(self):
        # Before `EvenniaTest` deletes the account, which disconnects
        # whoever is still on it.
        self._leave()
        super().tearDown()

    def _leave(self):
        for session in list(self.player.sessions.all()):
            self.player.unpuppet_object(session)
            del evennia.SESSION_HANDLER[session.sessid]

    def log_in(self, sessid=70):
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"),
                           evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        session = evennia.SESSION_HANDLER.session_from_sessid(sessid)
        evennia.SESSION_HANDLER.login(session, self.player, testmode=True)
        return session

    def log_out(self):
        self._leave()
        self.assertEqual(list(self.player.sessions.all()), [])

    def test_with_no_note_it_wakes_in_the_newest_and_notes_it(self):
        window = self.log_in()
        self.assertEqual(window.puppet, self.newer)
        self.assertEqual(self.player.db.sleeve_played_last, self.newer)

    def test_the_sleeve_played_is_the_one_the_next_login_wakes(self):
        """Either of them: the older is woken by hand here, as staff's
        `ic <name>` does it."""
        window = self.log_in()
        self.player.puppet_object(window, self.older)
        self.assertEqual(window.puppet, self.older)
        self.assertEqual(self.player.db.sleeve_played_last, self.older)
        self.log_out()
        window = self.log_in(sessid=71)
        self.assertEqual(window.puppet, self.older)

    def test_a_body_that_is_not_its_own_is_not_noted(self):
        """Staff step into an NPC and disconnect there. The sleeve they
        played last is still their own."""
        self.player.permissions.add("Developer")
        somebody = create_object(Character, key="A Bartender",
                                 location=self.room1)
        window = self.log_in()
        self.player.puppet_object(window, self.older)
        self.player.puppet_object(window, somebody)
        self.assertEqual(window.puppet, somebody)
        self.assertEqual(self.player.db._last_puppet, somebody)
        self.assertEqual(self.player.db.sleeve_played_last, self.older)
        self.log_out()
        window = self.log_in(sessid=71)
        self.assertEqual(window.puppet, self.older)

    def test_a_waking_that_is_refused_is_not_noted(self):
        """An archived sleeve is refused (#3990)."""
        shelved = self.sleeve("Ilse Varga I")
        shelved.archive_character(reason="manual")
        window = self.log_in()
        self.player.puppet_object(window, self.older)
        self.player.puppet_object(window, shelved)
        self.assertEqual(window.puppet, self.older)
        self.assertEqual(self.player.db.sleeve_played_last, self.older)

    def test_a_waking_refused_because_another_account_is_in_it_is_not_noted(self):
        """Evennia refuses by message and returns: the account is not in
        the sleeve, and it is not the one it played last."""
        window = self.log_in()
        self.assertEqual(self.player.db.sleeve_played_last, self.newer)
        # Staff step into the player's other sleeve.
        self.account.puppet_object(self.session, self.older)
        try:
            self.assertEqual(self.session.puppet, self.older)

            self.player.puppet_object(window, self.older)

            self.assertEqual(window.puppet, self.newer)
            self.assertEqual(self.player.db.sleeve_played_last, self.newer)
        finally:
            # Before tearDown deletes the staff account.
            self.account.unpuppet_object(self.session)

    def test_a_first_sleeve_that_was_never_woken_is_not_the_one_played_last(self):
        """Evennia notes a first character as `_last_puppet` when it is
        made (`at_post_create_character`), before anybody wakes in it."""
        self.player.db._last_puppet = self.older
        window = self.log_in()
        self.assertEqual(window.puppet, self.newer)

    def test_control_an_account_with_one_sleeve_is_woken_in_it_and_it_is_noted(self):
        self.newer.archive_character(reason="death")
        window = self.log_in()
        self.assertEqual(window.puppet, self.older)
        self.assertEqual(self.player.db.sleeve_played_last, self.older)
