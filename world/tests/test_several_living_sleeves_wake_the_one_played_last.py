"""An account with several living sleeves is woken in the one it played
last (#4005).

An account may hold one living sleeve. Staff are exempt from the limit,
and staff can give a player's account a second by hand. Such an account
used to log in to a list of its sleeves and was woken in none of them
(#2614): it picked with `ic <name>`.

Owner, 2026-12-31: "The game design should be setup in such a fashion
where ic/ooc isn't ever required to be entered." Shown an account with
two living sleeves that logs in, is shown a list and picks with
`ic <name>`, as the third of four cases, with the recommendation that the
game wakes it in the sleeve it played last: "Your recommmendation is fine
but situation 3 should never occur, no?"

So `Account.sleeve_to_wake` picks: the one living sleeve; with several,
the one played last (`db._last_puppet`); when that one is not among them,
the newest (not put to the owner). A login wakes the account there, and
so does the end of a character menu that finds the account has its sleeve
already (that door is in test_a_failed_decant_keeps_the_menu and
test_a_menu_ends_once_the_sleeve_exists).

`puppet_object` is stood in for, so "woken" is the call it was given.
That the real one notes each body it wakes as the last played is in
test_an_archived_sleeve_is_not_woken.
"""
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from evennia import create_object
from evennia.utils.test_resources import EvenniaTest


class _TwoSleeves(EvenniaTest):
    """`self.account2` is an ordinary player. Its own character is one
    living sleeve, `self.older`; `self.newer` is a second, made after
    it."""

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.older = self.char2
        if self.older not in self.player.characters:
            self.player.characters.add(self.older)
        self.newer = self.sleeve("Ottilie Brandt I", made_after=self.older)
        self.assertEqual(list(self.player.active_sleeves),
                         [self.older, self.newer],
                         "harness: two living sleeves, the older first")
        self.puppet = mock.Mock()
        patcher = mock.patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)

    def sleeve(self, key, made_after=None):
        """A living sleeve on the player's account. *made_after* puts its
        making a few seconds after that body's, whatever the clock's
        grain. That is done before the account's list holds it: Evennia
        keeps an object's creation time in every stored reference to it,
        and drops a reference whose time no longer matches."""
        body = create_object("typeclasses.characters.Character", key=key,
                             location=self.room1)
        if made_after is not None:
            body.db_date_created = (
                made_after.date_created + timedelta(seconds=5))
            body.save(update_fields=["db_date_created"])
        self.player.characters.add(body)
        return body

    def log_in(self):
        """What a login does once the password is taken. Returns the
        connection and everything the account was sent."""
        session = mock.MagicMock()
        with mock.patch.object(self.player, "msg") as told, \
                mock.patch.object(self.player, "_send_to_connect_channel"):
            self.player.at_post_login(session=session)
        return session, [str(c.args[0]) if c.args else str(c.kwargs)
                         for c in told.call_args_list]


class WhichSleeve(_TwoSleeves):

    def test_the_one_played_last(self):
        for last in (self.older, self.newer):
            with self.subTest(last=last.key):
                self.player.db._last_puppet = last
                self.assertEqual(
                    self.player.sleeve_to_wake(self.player.active_sleeves),
                    last)

    def test_the_newest_when_neither_was_played(self):
        self.player.db._last_puppet = None
        self.assertEqual(
            self.player.sleeve_to_wake(self.player.active_sleeves),
            self.newer)

    def test_the_newest_whatever_order_they_are_listed_in(self):
        self.player.db._last_puppet = None
        self.assertEqual(
            self.player.sleeve_to_wake([self.newer, self.older]), self.newer)

    def test_the_newest_when_the_one_played_last_has_died(self):
        dead = self.sleeve("Jorge Jackson I")
        self.player.db._last_puppet = dead
        dead.archive_character(reason="death")
        self.assertEqual(list(self.player.active_sleeves),
                         [self.older, self.newer])
        self.assertEqual(
            self.player.sleeve_to_wake(self.player.active_sleeves),
            self.newer)

    def test_the_newest_when_the_one_played_last_is_somebody_elses(self):
        """Staff may have been in another account's body last."""
        self.player.db._last_puppet = self.char1
        self.assertEqual(
            self.player.sleeve_to_wake(self.player.active_sleeves),
            self.newer)

    def test_the_newest_when_the_one_played_last_was_deleted(self):
        gone = self.sleeve("Jorge Jackson I")
        self.player.db._last_puppet = gone
        self.player.characters.remove(gone)
        gone.delete()
        self.assertEqual(
            self.player.sleeve_to_wake(self.player.active_sleeves),
            self.newer)

    def test_control_one_living_sleeve_is_that_one_whoever_was_played_last(self):
        self.player.db._last_puppet = self.newer
        self.assertEqual(self.player.sleeve_to_wake([self.older]), self.older)

    def test_no_living_sleeve_is_none(self):
        self.assertIsNone(self.player.sleeve_to_wake([]))


class ALogin(_TwoSleeves):

    def test_wakes_the_account_in_the_one_played_last(self):
        for last in (self.older, self.newer):
            with self.subTest(last=last.key):
                self.puppet.reset_mock()
                self.player.db._last_puppet = last
                session, told = self.log_in()
                self.puppet.assert_called_once_with(session, last)
                self.assertEqual(told, [])

    def test_shows_no_list(self):
        self.player.db._last_puppet = self.older
        with mock.patch.object(type(self.player), "at_look") as screen:
            session, told = self.log_in()
        screen.assert_not_called()
        self.assertEqual(told, [])

    def test_wakes_in_the_newest_when_neither_was_played(self):
        self.player.db._last_puppet = None
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.newer)

    def test_an_archived_sleeve_is_not_the_one(self):
        """The one played last has died since; it is not woken."""
        self.player.db._last_puppet = self.newer
        self.newer.archive_character(reason="death")
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.older)

    def test_staff_are_woken_the_same_way(self):
        self.player.permissions.add("Developer")
        self.player.db._last_puppet = self.older
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.older)
        self.assertEqual(told, [])

    # -- controls: the other branches of a login ----------------------

    def test_control_one_living_sleeve_is_woken_as_before(self):
        self.newer.archive_character(reason="death")
        self.player.db._last_puppet = None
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

    @override_settings(MAX_NR_CHARACTERS=1)
    def test_the_limit_of_one_changes_nothing_here(self):
        """The limit stops a second sleeve being made; it does not
        decide where an account that has two is woken."""
        self.player.db._last_puppet = self.older
        session, told = self.log_in()
        self.puppet.assert_called_once_with(session, self.older)
