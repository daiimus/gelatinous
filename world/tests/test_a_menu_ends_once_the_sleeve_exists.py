"""A character menu ends once the account has its sleeve (#3986).

A character menu is opened for an account with no living sleeve. The
website is a second door: the sleeve can be made there while the menu sits
open, in a window left sitting or on an account whose connection dropped
(nothing closes the character menu when its connection drops). The menu
then has
nothing left to ask, but only some of its steps found that out:

* the first-character menu took a name, then every other answer, and said
  so only at `y` on its last screen;
* at the respawn confirmation `b` showed a choice that could not be made;
* after a reconnect the login put the player in the sleeve with the menu
  still attached, and it took every line they typed that was not an exit.

Owner, 2026-12-30, shown a player who leaves the character menu open,
makes their sleeve on the website, then logs back in, with the
recommendation that the menu notices on the first line typed, says the
existing "A sleeve has already been decanted for you" line, and closes:
"Verify the issue and then fix if necessary."

What is pinned here:

* **A line typed** (`CharCreateEvMenu.parse_input`, which everything typed
  passes through): at every step of both menus the line is not taken, the
  account is told, the menu closes and the connection that typed is woken,
  with any other connection that is in no body (#3988).
* **Logging in alone** (`Account.at_post_login`): the menu is ended at the
  login, before anything is typed, and the player is woken once. Not put
  to the owner.
* **With another connection on the account** the menu is left alone at
  the login and ended by the first line typed into it. Another window
  from the same address is another connection.
* **A closing step that does not close the menu** (EvMenu reports some
  faults in a step and carries on) did not end it: the login goes on as
  usual and a line typed is passed on.
* **A connection that is already in the sleeve** is not woken again
  (Evennia answers that with "You are already puppeting this object.").
  When the line comes from that one, the connection left at the menu is
  woken (#3988; before that it stayed out of character).
* **What is left alone**: a staff account that still has a decant to make,
  and a menu on the account that is not the character menu.

Harness notes: a real account, the real menu stepped with `parse_input`
(synchronous; no reactor under `evennia test`, #3211), plain `Mock`
connections (a `MagicMock` iterates as an empty list of sessions), and
`puppet_object` stood in for, so "woken" is the call it was given. The
stand-in notes on the connection which body it was put in, as Evennia
does, and a connection starts in none: that is what the menu asks. The
website is stood in for by `made_on_the_website`: the sleeve is on the
account, off the grid, and nothing is owed.
"""
import itertools
from unittest.mock import Mock, patch

from django.test import override_settings
from evennia import create_object
from evennia.utils.evmenu import EvMenuCmdSet
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import forfeit_policy, void_policy

DEAD = "Jorge Jackson I"
WEB = "Web Made I"

ALREADY = "A sleeve has already been decanted for you"
SEVERAL = "You already have living sleeves"
WELCOME = "CHARACTER INITIALIZATION PROTOCOL"
FIRST_NAME = "What is your FIRST name?"
LAST_NAME = "What is your LAST name?"
SEX = "BIOLOGICAL CONFIGURATION"
HEIGHT = "Select your height"
GRIM = "G.R.I.M. ATTRIBUTE DISTRIBUTION"
FINAL = "FINAL CONFIRMATION"
CHOICE = "AVAILABLE SLEEVES"                  # respawn_welcome
CONFIRM = "SLEEVE CONFIGURATION"              # respawn_confirm_template

_CARD_NAMES = [("Ilse", "Varga"), ("Odile", "Brandt"), ("Runa", "Strand")]


def _card(first, last):
    return {'first_name': first, 'last_name': last, 'name': f"{first} {last}",
            'sex': 'female', 'grit': 75, 'resonance': 75, 'intellect': 75,
            'motorics': 75, 'height': 'average', 'build': 'average',
            'hair_color': None, 'hair_style': None}


class _Tab:
    """A connection that compares the way Evennia's sessions do: equal
    to any other from the same address. Two tabs open in one place."""
    address = "one place"
    puppet = puid = None        # what the test's own teardown reads

    def __init__(self):
        self.protocol_flags = {}
        self.data_out = Mock()
        self.msg = Mock()               # the login's `logged_in` message
        self.sessionhandler = Mock()

    def __eq__(self, other):
        return getattr(other, "address", None) == self.address

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(self.address)


@override_settings(MAX_NR_CHARACTERS=1)
class _Stage(EvenniaTest):
    """An ordinary player's account with no sleeve. `self.connected` is
    who is connected on it at the moment."""

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.assertEqual(list(self.player.active_sleeves), [],
                         "harness: the account must start with no living sleeve")
        self.connected = []
        patcher = patch.object(self.player.sessions, "all",
                               side_effect=lambda: list(self.connected))
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        # What `puppet_object` leaves on a connection: the body it is in.
        self.puppet = Mock(
            side_effect=lambda session, body: setattr(session, "puppet", body))
        patcher = patch.object(self.player, "puppet_object", self.puppet)
        patcher.start(); self.addCleanup(patcher.stop)
        for name in ("get_start_location", "get_spawn_location"):
            patcher = patch(f"commands.charcreate.{name}", return_value=self.room2)
            patcher.start(); self.addCleanup(patcher.stop)
        cards = itertools.cycle(_CARD_NAMES)
        patcher = patch("commands.charcreate.generate_random_template",
                        side_effect=lambda: _card(*next(cards)))
        patcher.start(); self.addCleanup(patcher.stop)

    def tearDown(self):
        menu = self.player.ndb._evmenu
        if menu:
            menu.close_menu()       # while the stand-in sessions still stand
        charcreate._cleanup_charcreate_ndb(self.player)
        super().tearDown()

    # -- who is connected --------------------------------------------

    def connect(self, tab=False):
        if tab:
            session = _Tab()
        else:
            session = Mock()
            session.protocol_flags = {}      # the menu reads the screen width
            session.puppet = None            # in no body yet
        self.connected.append(session)
        return session

    def log_in(self, tab=False):
        session = self.connect(tab=tab)
        self.player.at_post_login(session=session)
        return session

    def drop(self, session):
        self.connected.remove(session)

    def types(self, session, *lines):
        """What `CmdEvMenuNode` does with a line: note who typed, then
        hand it to the menu."""
        for line in lines:
            menu = self.player.ndb._evmenu
            menu._session = session
            menu.parse_input(line)

    def texts_sent_to(self, session):
        return [str(c.kwargs.get("text")) for c in session.data_out.call_args_list
                if c.kwargs.get("text") is not None]

    def shown(self, session, fragment):
        return any(fragment in t for t in self.texts_sent_to(session))

    def times_shown(self, session, fragment):
        return sum(fragment in t for t in self.texts_sent_to(session))

    def last_screen(self, session):
        """The last menu screen sent (a menu screen is framed by rules)."""
        return [t for t in self.texts_sent_to(session) if "___" in t][-1]

    # -- the menus ---------------------------------------------------

    def opens_the_first_character_menu(self, tab=False):
        session = self.log_in(tab=tab)
        self.menu = self.player.ndb._evmenu
        self.assertIsInstance(self.menu, charcreate.CharCreateEvMenu)
        self.assertTrue(self.shown(session, WELCOME), self.texts_sent_to(session))
        return session

    def opens_the_respawn_menu(self):
        self.dead = create_object("typeclasses.characters.Character",
                                  key=DEAD, location=self.room1)
        self.player.characters.add(self.dead)
        self.addCleanup(void_policy, self.dead.sleeve_uid)
        self.dead.archive_character(reason="death")
        session = self.log_in()
        self.menu = self.player.ndb._evmenu
        self.assertIsInstance(self.menu, charcreate.CharCreateEvMenu)
        self.assertTrue(self.shown(session, CHOICE), self.texts_sent_to(session))
        return session

    # -- the other door ----------------------------------------------

    def made_on_the_website(self, key=WEB):
        """The website makes the sleeve: a first character, or a card on
        the Decant Sleeve page. It is on the account and off the grid,
        the dead body's record is forfeited, and nothing is owed."""
        body = create_object("typeclasses.characters.Character", key=key,
                             location=None)
        self.player.characters.add(body)
        self.addCleanup(void_policy, body.sleeve_uid)
        owed = self.player.db.last_character
        if owed is not None:
            forfeit_policy(owed)
            self.player.db.last_character = None
        return body

    # -- what "ended" means ------------------------------------------

    def assert_ended_in(self, body, session):
        self.assertIsNone(self.player.ndb._evmenu, "the menu stayed open")
        self.assertFalse(self.player.cmdset.has(EvMenuCmdSet),
                         "the menu's commands are still on the account")
        self.assertTrue(self.shown(session, ALREADY), self.texts_sent_to(session))
        self.assertTrue(self.shown(session, body.key), self.texts_sent_to(session))
        self.puppet.assert_called_once_with(session, body)
        self.assertIsNone(self.player.ndb.charcreate_data)
        session.sessionhandler.disconnect.assert_not_called()


class ALineTypedIntoTheFirstCharacterMenu(_Stage):

    # The lines that lead to each step, the words on its screen, and a
    # line that step would take.
    BALD = str(len(charcreate.HAIR_COLORS) + 1)
    STEPS = [
        ("the welcome", [], WELCOME, ""),
        ("the first name", [""], FIRST_NAME, "Vera"),
        ("the last name", ["", "Vera"], LAST_NAME, "Halloway"),
        ("the sex", ["", "Vera", "Halloway"], SEX, "1"),
        ("the height", ["", "Vera", "Halloway", "1"], HEIGHT, "3"),
        ("the points", ["", "Vera", "Halloway", "1", "3", "4", BALD], GRIM, "done"),
        ("the last screen, going back",
         ["", "Vera", "Halloway", "1", "3", "4", BALD, "done"], FINAL, "n"),
        ("the last screen, saying yes",
         ["", "Vera", "Halloway", "1", "3", "4", BALD, "done"], FINAL, "y"),
    ]

    def test_control_with_no_sleeve_every_step_takes_its_line(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        self.assertIn(FIRST_NAME, self.last_screen(here))
        self.types(here, "Vera")
        self.assertIn(LAST_NAME, self.last_screen(here))
        self.assertEqual(self.player.ndb.charcreate_data['first_name'], "Vera")
        self.types(here, "Halloway", "1", "3", "4", self.BALD, "done")
        self.assertIn(FINAL, self.last_screen(here))
        self.assertIs(self.player.ndb._evmenu, self.menu)
        self.assertTrue(self.player.cmdset.has(EvMenuCmdSet),
                        "harness: an open menu must show on the account")
        self.assertFalse(self.shown(here, ALREADY))
        self.puppet.assert_not_called()

    def test_a_name_typed_after_the_sleeve_was_made_is_not_taken(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        body = self.made_on_the_website()
        self.types(here, "Vera")
        self.assert_ended_in(body, here)
        self.assertFalse(self.shown(here, LAST_NAME), "the name was taken")

    def test_every_step_ends_the_menu(self):
        for step, lines, words, line in self.STEPS:
            with self.subTest(step=step):
                body = None
                try:
                    here = self.opens_the_first_character_menu()
                    self.types(here, *lines)
                    self.assertIn(words, self.last_screen(here),
                                  "harness: not at the step this case is about")
                    screens = len(self.texts_sent_to(here))
                    body = self.made_on_the_website()

                    self.types(here, line)

                    self.assert_ended_in(body, here)
                    later = self.texts_sent_to(here)[screens:]
                    self.assertFalse([t for t in later if "___" in t],
                                     "another screen of the menu was shown")
                    self.assertEqual(
                        [c.key for c in self.player.characters.all()], [WEB],
                        "a second body was made")
                finally:
                    self.back_to_no_sleeve(body)

    def test_a_closing_step_that_does_not_close_the_menu_passes_the_line_on(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        self.made_on_the_website()

        def broken(caller, raw_string, **kwargs):
            raise KeyError("boom")

        with patch.dict(self.menu._menutree, {"already_decanted": broken}):
            self.types(here, "Vera")

        self.assertIs(self.player.ndb._evmenu, self.menu)
        self.assertIn(LAST_NAME, self.last_screen(here), "the line was dropped")
        self.puppet.assert_not_called()

    def back_to_no_sleeve(self, body):
        """Each step starts from an account with no sleeve and no menu,
        whatever the step before it left."""
        menu = self.player.ndb._evmenu
        if menu:
            menu.close_menu()
        charcreate._cleanup_charcreate_ndb(self.player)
        if body is not None:
            self.player.characters.remove(body)
            body.delete()
        self.connected.clear()
        self.puppet.reset_mock()


class ALineTypedIntoTheRespawnMenu(_Stage):

    def test_control_with_no_sleeve_back_shows_the_choice_again(self):
        here = self.opens_the_respawn_menu()
        self.types(here, "1")
        self.assertIn(CONFIRM, self.last_screen(here))
        self.types(here, "b")
        self.assertEqual(self.times_shown(here, CHOICE), 2)
        self.assertIs(self.player.ndb._evmenu, self.menu)
        self.puppet.assert_not_called()

    def test_back_at_the_confirmation_does_not_show_a_choice_that_is_gone(self):
        here = self.opens_the_respawn_menu()
        self.types(here, "1")
        body = self.made_on_the_website()
        self.types(here, "b")
        self.assert_ended_in(body, here)
        self.assertEqual(self.times_shown(here, CHOICE), 1,
                         "the choice of sleeves was shown again")

    def test_any_other_line_at_the_confirmation_ends_it_too(self):
        here = self.opens_the_respawn_menu()
        self.types(here, "1")
        body = self.made_on_the_website()
        self.types(here, "look")
        self.assert_ended_in(body, here)
        self.assertEqual(self.times_shown(here, CONFIRM), 1,
                         "the confirmation was shown again")

    def test_a_line_at_the_choice_ends_it_as_before(self):
        here = self.opens_the_respawn_menu()
        body = self.made_on_the_website()
        self.types(here, "2")
        self.assert_ended_in(body, here)
        self.assertFalse(self.shown(here, CONFIRM))

    def test_the_pointer_is_cleared_as_after_any_finished_respawn(self):
        # A pointer left naming a living sleeve (the website clears it
        # last): nothing is owed, and the closing step clears it.
        here = self.opens_the_respawn_menu()
        body = self.made_on_the_website()
        self.player.db.last_character = body
        self.types(here, "look")
        self.assert_ended_in(body, here)
        self.assertIsNone(self.player.db.last_character)


class LoggingInAlone(_Stage):

    def test_control_with_no_sleeve_made_the_menu_is_shown_again(self):
        gone = self.opens_the_first_character_menu()
        self.types(gone, "", "Vera")
        self.drop(gone)
        back = self.log_in()
        self.assertIs(self.player.ndb._evmenu, self.menu)
        self.assertIn(LAST_NAME, self.last_screen(back))
        self.assertFalse(self.shown(back, ALREADY))
        self.puppet.assert_not_called()

    def test_the_first_character_menu_is_ended_at_the_login(self):
        gone = self.opens_the_first_character_menu()
        self.types(gone, "", "Vera")
        self.drop(gone)
        body = self.made_on_the_website()

        back = self.log_in()

        # Woken once: by the closing step, and not again by the login.
        self.assert_ended_in(body, back)
        self.assertFalse(self.shown(back, LAST_NAME),
                         "the old screen was shown to a player who has their sleeve")

    def test_the_respawn_menu_is_ended_at_the_login(self):
        gone = self.opens_the_respawn_menu()
        self.types(gone, "1")
        self.drop(gone)
        body = self.made_on_the_website()

        back = self.log_in()

        self.assert_ended_in(body, back)
        self.assertFalse(self.shown(back, CONFIRM))
        self.assertFalse(self.shown(back, CHOICE))

    def test_the_menu_is_pointed_at_the_connection_that_arrived(self):
        # What the menu sends as it closes goes to the menu's session.
        # The one it had is gone.
        gone = self.opens_the_first_character_menu()
        self.types(gone, "")
        self.drop(gone)
        self.made_on_the_website()
        sent = len(gone.data_out.call_args_list)

        back = self.log_in()

        self.assertIs(self.menu._session, back)
        self.assertEqual(len(gone.data_out.call_args_list), sent,
                         "something was sent to the connection that dropped")

    def test_with_several_living_sleeves_they_are_woken_in_the_newest(self):
        # #4005. Until then the list was shown and nobody was woken. The
        # newest is the one that was decanted while the menu sat open;
        # the one played last is not asked here.
        self.player.permissions.add("Developer")      # staff may hold several
        gone = self.opens_the_first_character_menu()
        self.drop(gone)
        played = self.made_on_the_website("Web Made I")
        newest = self.made_on_the_website("Web Other I")
        self.player.db.sleeve_played_last = played

        back = self.log_in()

        self.assert_ended_in(newest, back)
        self.assertFalse(self.shown(back, SEVERAL), self.texts_sent_to(back))
        self.assertFalse(self.shown(back, "Web Made I"),
                         self.texts_sent_to(back))

    def test_control_staff_with_a_decant_still_to_make_keep_their_menu(self):
        # Staff owed a respawn beside another living sleeve: the slot
        # limit does not apply to them, so there is a decant left to make
        # (`_has_its_sleeve_already`). The login is as it was.
        self.player.permissions.add("Developer")
        gone = self.opens_the_respawn_menu()
        self.drop(gone)
        other = create_object("typeclasses.characters.Character",
                              key="Other Living I", location=None)
        self.player.characters.add(other)
        self.assertTrue(self.player.respawn_owed())

        back = self.log_in()

        self.assertIs(self.player.ndb._evmenu, self.menu, "the menu was ended")
        self.assertFalse(self.shown(back, ALREADY))
        self.puppet.assert_called_once_with(back, other)

    def test_another_kind_of_menu_on_the_account_is_left_alone(self):
        body = self.made_on_the_website()
        other_menu = Mock()
        other_menu._session = "as it was"
        self.player.ndb._evmenu = other_menu
        try:
            back = self.log_in()
        finally:
            self.player.ndb._evmenu = None
        other_menu.goto.assert_not_called()
        self.assertEqual(other_menu._session, "as it was")
        self.assertFalse(self.shown(back, ALREADY))
        self.puppet.assert_called_once_with(back, body)        # the usual login

    def test_a_closing_step_that_does_not_close_the_menu_leaves_the_usual_login(self):
        # EvMenu turns a KeyError inside a step into a fault it reports
        # and carries on from, with the menu still open.
        gone = self.opens_the_first_character_menu()
        self.types(gone, "")
        self.drop(gone)
        body = self.made_on_the_website()

        def broken(caller, raw_string, **kwargs):
            raise KeyError("boom")

        with patch.dict(self.menu._menutree, {"already_decanted": broken}):
            back = self.log_in()

        self.assertIs(self.player.ndb._evmenu, self.menu,
                      "harness: the closing step was meant to fail")
        self.assertFalse(self.shown(back, ALREADY))
        self.puppet.assert_called_once_with(back, body)        # the usual login


class LoggingInBesideAnotherConnection(_Stage):

    def test_the_menu_is_left_alone_at_the_login(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        body = self.made_on_the_website()

        second = self.log_in()

        self.assertIs(self.player.ndb._evmenu, self.menu, "the menu was ended")
        self.assertFalse(self.shown(second, ALREADY))
        self.assertFalse(self.shown(here, ALREADY))
        self.puppet.assert_called_once_with(second, body)      # the usual login

    def test_another_window_from_the_same_address_is_another_connection(self):
        # Evennia's sessions compare equal by address. Asked with `!=`,
        # the second window would read as alone and end a menu that the
        # first is still using.
        here = self.opens_the_first_character_menu(tab=True)
        self.types(here, "")
        body = self.made_on_the_website()

        second = self.log_in(tab=True)

        self.assertEqual(here, second, "harness: the two must compare equal")
        self.assertIs(self.player.ndb._evmenu, self.menu, "the menu was ended")
        self.assertIsNot(self.menu._session, second)
        self.assertEqual(self.puppet.call_count, 1)             # the usual login
        self.assertIs(self.puppet.call_args.args[0], second)
        self.assertIs(self.puppet.call_args.args[1], body)

    def test_a_line_from_the_connection_at_the_menu_wakes_it_there(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        body = self.made_on_the_website()
        second = self.log_in()
        self.puppet.reset_mock()

        self.types(here, "Vera")

        self.assertIsNone(self.player.ndb._evmenu, "the menu stayed open")
        self.puppet.assert_called_once_with(here, body)
        # The line goes to the account: both connections read it.
        self.assertTrue(self.shown(here, ALREADY))
        self.assertTrue(self.shown(second, ALREADY))

    def test_a_line_from_the_connection_in_the_sleeve_does_not_wake_it_again(self):
        here = self.opens_the_first_character_menu()
        self.types(here, "")
        body = self.made_on_the_website()
        second = self.log_in()
        self.puppet.assert_called_once_with(second, body)
        self.puppet.reset_mock()

        self.types(second, "look")

        self.assertIsNone(self.player.ndb._evmenu, "the menu stayed open")
        self.assertTrue(self.shown(second, ALREADY))
        # The one left at the menu is woken; the one that typed is in
        # the sleeve already.
        self.puppet.assert_called_once_with(here, body)


class AConnectionAlreadyInTheSleeve(_Stage):
    """`already_decanted` itself."""

    def stage(self, typed, in_the_sleeve):
        body = self.made_on_the_website()
        self.player.ndb._evmenu = Mock(_session=typed)
        self.addCleanup(setattr, self.player.ndb, "_evmenu", None)
        for session in in_the_sleeve:
            session.puppet = body           # as `puppet_object` leaves it
        return body

    def test_it_is_told_and_not_woken_again(self):
        here = self.connect()
        self.stage(typed=here, in_the_sleeve=[here])
        self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.assertTrue(self.shown(here, ALREADY), self.texts_sent_to(here))
        self.puppet.assert_not_called()

    def test_control_a_connection_not_in_it_is_woken(self):
        here = self.connect()
        body = self.stage(typed=here, in_the_sleeve=[])
        self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.puppet.assert_called_once_with(here, body)

    def test_another_tab_from_the_same_place_is_still_woken(self):
        # Sessions compare equal by address, so the question is asked of
        # each connection itself: the tab in the sleeve is not the tab
        # that typed.
        in_it, typed = _Tab(), _Tab()
        self.assertEqual(in_it, typed, "harness: the two tabs must compare equal")
        self.connected.extend([in_it, typed])
        body = self.stage(typed=typed, in_the_sleeve=[in_it])
        self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.assertEqual(self.puppet.call_count, 1)
        self.assertIs(self.puppet.call_args.args[0], typed)
        self.assertIs(self.puppet.call_args.args[1], body)

    def test_a_tab_left_at_the_menu_is_woken_when_the_one_in_the_sleeve_types(self):
        # The same two tabs the other way round: told apart by identity,
        # or the tab at the menu would read as the one that typed.
        in_it, at_the_menu = _Tab(), _Tab()
        self.connected.extend([in_it, at_the_menu])
        body = self.stage(typed=in_it, in_the_sleeve=[in_it])
        self.assertIsNone(charcreate.already_decanted(self.player, ""))
        self.assertEqual(self.puppet.call_count, 1)
        self.assertIs(self.puppet.call_args.args[0], at_the_menu)
        self.assertIs(self.puppet.call_args.args[1], body)
