"""Each window is laid out for its own width (#3998).

The `stats` panel, the residence report, the `armor` tables, the dying
messages and the death curtain are laid out for a window's width. Each
measured one connection, the first in the character's list, built its
text once and sent it to the character, which reaches every connection an
account has in the sleeve. In a narrower second window the text was
pushed to the right and wrapped.

Owner, 2026-12-31, shown `stats` typed in the narrower of two windows and
the dying messages in it, with the recommendation that each window gets
them laid out for its own width and the death curtain the same treatment:
"Yeah." Asked then whether a core function does this for anything that is
centred: there was none, and `world/utils/layout.py` is it now. The
copies of the measuring and the centring code that each screen carried
are gone.

What is pinned here:

* **The core** (`world.utils.layout`): a window's width, with its floor
  and its default; `windows_of`; `msg_each_window` renders once for each
  window and sends each its own, and once at the default width when
  nobody is connected; `msg_centered`.
* **With two connections in one sleeve, 160 and 100 wide, the wider one
  first**, each of these reaches each window once, laid out for that
  window: the `stats` panel, the `memory` report, each `armor` view (the
  list, the coverage map, the effectiveness matrix, the comprehensive
  view), the dying messages at the start and at the end of the death
  window.
* **The death curtain** is drawn once for each window, as wide as that
  window; each is sent its own frames; the animation runs as long as the
  longer one; a window that has left the body is sent nothing; a window
  that arrives while it runs (the player's own, back after a drop) is
  drawn one and sent it from the frame the animation has reached.
* **With one connection, or none,** each is as it was.
* **No screen measures the first connection any more**, by the spelling
  the old code used (`sessions.all()[0]`, `sessions[0]`). That is a
  search for a string and another spelling would pass it; the tests
  above are what hold each screen. `typeclasses/death_progression.py`
  still takes the first of an ACCOUNT's sessions, to ask whether the
  account is connected at all, which is not a width.

Harness notes: a real account and real sessions logged in through the
session handler. `EvenniaTest` stands a Mock in for the session handler's
`data_out`: what a connection was sent is read from it. A window's width
is the `SCREENWIDTH` its client reported.
"""
import itertools
from pathlib import Path
from unittest.mock import Mock, patch

import evennia
from django.conf import settings
from django.test import override_settings
from evennia import create_object, create_script
from evennia.server.serversession import ServerSession
from evennia.utils.test_resources import EvenniaTest

from commands.CmdArmor import CmdArmor
from commands.CmdCharacter import CmdMemory, CmdStats
from typeclasses.characters import Character
from typeclasses.curtain_of_death import DeathCurtain
from typeclasses.death_progression import DeathProgressionScript
from world.insurance import void_policy
from world.utils import layout
from world.utils.layout import (
    DEFAULT_WIDTH, MIN_WIDTH, center_text, get_terminal_width, msg_centered,
    msg_each_window, strip_color_codes, windows_of,
)

WIDE, NARROW = 160, 100
HOVER = "You hover at the threshold between life and death."
DARKNESS = "The darkness claims you completely..."


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _centred_indent(visible, width):
    """Where a line of *visible* characters starts when it is centred
    (`center_text`): in one column less than the window, the odd space
    to the right."""
    return (width - 1 - len(visible)) // 2


class TheCore(EvenniaTest):
    """`world.utils.layout`, with stand-ins: no game object is needed to
    say what it does with a width."""

    def window(self, width=None):
        session = Mock()
        session.protocol_flags = {} if width is None else {"SCREENWIDTH": {0: width}}
        return session

    def character(self, *windows):
        character = Mock()
        character.sessions.all.return_value = list(windows)
        return character

    def test_a_windows_width_is_what_its_client_reported(self):
        self.assertEqual(get_terminal_width(self.window(132)), 132)

    def test_a_width_below_the_floor_is_the_floor(self):
        self.assertEqual(get_terminal_width(self.window(40)), MIN_WIDTH)

    def test_no_window_or_none_reported_is_the_default(self):
        self.assertEqual(get_terminal_width(None), DEFAULT_WIDTH)
        self.assertEqual(get_terminal_width(self.window()), DEFAULT_WIDTH)

    def test_centring_counts_what_shows_and_pads_the_left_only(self):
        self.assertEqual(center_text("|rab|n", width=11), "    |rab|n")
        self.assertEqual(center_text("ab\n\ncd", width=11), "    ab\n\n    cd")

    def test_the_windows_of_a_character_in_the_order_they_joined(self):
        first, second = self.window(WIDE), self.window(NARROW)
        self.assertEqual(windows_of(self.character(first, second)),
                         [(first, WIDE), (second, NARROW)])

    def test_with_nobody_connected_there_is_one_window_at_the_default(self):
        self.assertEqual(windows_of(self.character()), [(None, DEFAULT_WIDTH)])

    def test_sessions_that_are_not_a_list_are_counted_not_asked_for_their_truth(self):
        # A `MagicMock` caller, as older command tests use, answers with
        # something truthy that iterates as empty. Read as "connected",
        # it was sent nothing at all.
        from unittest.mock import MagicMock
        caller = MagicMock()
        self.assertEqual(windows_of(caller), [(None, DEFAULT_WIDTH)])
        msg_centered(caller, "ab")
        caller.msg.assert_called_once()

    def test_each_window_is_sent_what_was_rendered_for_its_width(self):
        first, second = self.window(WIDE), self.window(NARROW)
        character = self.character(first, second)
        msg_each_window(character, lambda width: f"{width} wide", from_obj="who")
        self.assertEqual(
            [(call.args, call.kwargs) for call in character.msg.call_args_list],
            [((f"{WIDE} wide",), {"session": first, "from_obj": "who"}),
             ((f"{NARROW} wide",), {"session": second, "from_obj": "who"})])

    def test_with_nobody_connected_it_is_rendered_once_and_sent_to_the_character(self):
        character = self.character()
        msg_each_window(character, lambda width: f"{width} wide")
        character.msg.assert_called_once_with(f"{DEFAULT_WIDTH} wide")

    def test_centred_is_centred_for_each_window(self):
        first, second = self.window(WIDE), self.window(NARROW)
        character = self.character(first, second)
        msg_centered(character, "ab")
        sent = {id(call.kwargs["session"]): call.args[0]
                for call in character.msg.call_args_list}
        self.assertEqual(_indent(sent[id(first)]), _centred_indent("ab", WIDE))
        self.assertEqual(_indent(sent[id(second)]), _centred_indent("ab", NARROW))


class NoScreenMeasuresTheFirstConnection(EvenniaTest):
    """The shortcut this replaces, by its mechanism. A screen that needs
    a width asks `world.utils.layout`."""

    MODULES = ("commands/CmdCharacter.py", "commands/CmdArmor.py",
               "typeclasses/curtain_of_death.py", "world/utils/boxtable.py")

    def test_none_of_them_takes_the_first_of_a_characters_sessions(self):
        root = Path(settings.GAME_DIR)
        for name in self.MODULES:
            source = (root / name).read_text()
            self.assertNotIn("sessions.all()[0]", source, name)
            self.assertNotIn("sessions[0]", source, name)

    def test_the_death_progression_takes_no_characters_first_session(self):
        # It did, twice, for the dying messages. What it still takes is
        # the first of the ACCOUNT's, to ask whether anyone is connected.
        source = (Path(settings.GAME_DIR)
                  / "typeclasses/death_progression.py").read_text()
        self.assertNotIn("character.sessions.all()[0]", source)

    def test_the_width_is_measured_in_one_place(self):
        root = Path(settings.GAME_DIR)
        readers = [path for path in root.rglob("*.py")
                   if "tests" not in path.parts and ".git" not in path.parts
                   and '"SCREENWIDTH"' in path.read_text(errors="ignore")
                   and "protocol_flags.get" in path.read_text(errors="ignore")]
        self.assertEqual([path.relative_to(root).as_posix() for path in readers],
                         ["world/utils/layout.py"])


@override_settings(MAX_NR_CHARACTERS=1)
class _Windows(EvenniaTest):
    """An ordinary player's account in one sleeve."""

    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.player = self.account2
        self.assertEqual(list(self.player.sessions.all()), [],
                         "harness: the account must start with nobody connected")
        self._sessids = itertools.count(80)
        self.sent = evennia.SESSION_HANDLER.data_out          # a Mock, see above
        self.sleeve = create_object(Character, key="Vera Halloway I", location=None)
        self.sleeve.db.prelogout_location = self.room1
        self.sleeve.locks.add(f"puppet:id({self.sleeve.id}) or pid({self.player.id}) "
                              "or perm(Developer) or pperm(Developer)")
        self.player.characters.add(self.sleeve)
        self.addCleanup(void_policy, self.sleeve.sleeve_uid)
        patcher = patch.object(self.player, "_send_to_connect_channel")
        patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(self._everyone_leaves)      # if setUp itself fails

    def tearDown(self):
        # Before `EvenniaTest` puts the real `disconnect` back and deletes
        # the account, which disconnects whoever is still on it.
        self._everyone_leaves()
        super().tearDown()

    def _everyone_leaves(self):
        for session in list(self.player.sessions.all()):
            self.player.unpuppet_object(session)
            del evennia.SESSION_HANDLER[session.sessid]

    def log_in(self, width):
        sessid = next(self._sessids)
        dummy = ServerSession()
        dummy.init_session("telnet", ("localhost", "testmode"), evennia.SESSION_HANDLER)
        dummy.sessid = sessid
        evennia.SESSION_HANDLER.portal_connect(dummy.get_sync_data())
        window = evennia.SESSION_HANDLER.session_from_sessid(sessid)
        evennia.SESSION_HANDLER.login(window, self.player, testmode=True)
        window.protocol_flags["SCREENWIDTH"] = {0: width}
        self.assertEqual(window.puppet, self.sleeve, "harness: the login must wake the sleeve")
        return window

    def mark(self):
        return len(self.sent.call_args_list)

    def sent_to(self, window, since=0):
        texts = []
        for call in self.sent.call_args_list[since:]:
            text = call.kwargs.get("text")
            if call.args and call.args[0] is window and text is not None:
                texts.append(text[0] if isinstance(text, tuple) else str(text))
        return texts

    def lines_with(self, window, fragment, since=0):
        return [line for text in self.sent_to(window, since)
                for line in text.split("\n") if fragment in line]

    def dying(self):
        _ = self.sleeve.medical_state
        self.sleeve.medical_state.blood_level = 0.0
        self.assertTrue(self.sleeve.is_dead(), "harness: the sleeve must be dying")
        script = create_script(DeathProgressionScript, obj=self.sleeve)
        self.addCleanup(lambda: script.pk and script.delete())
        return script


class _TwoWidths(_Windows):

    def setUp(self):
        super().setUp()
        self.wide = self.log_in(WIDE)               # the account's first
        self.narrow = self.log_in(NARROW)
        self.assertIs(self.sleeve.sessions.all()[0], self.wide,
                      "harness: the wider window must be the first in the body")
        self.windows = ((self.wide, WIDE), (self.narrow, NARROW))

    def assert_each_window_once_centred(self, fragment, since):
        """One line holding *fragment* reached each window, and starts
        where a line of its length starts when centred for that window."""
        for window, width in self.windows:
            lines = self.lines_with(window, fragment, since)
            self.assertEqual(len(lines), 1, self.sent_to(window, since))
            shown = strip_color_codes(lines[0])
            self.assertEqual(_indent(shown), _centred_indent(shown.strip(), width))


class TheStatsPanel(_TwoWidths):

    def typed_in(self, window, command=CmdStats, line="@stats"):
        since = self.mark()
        cmd = command()
        cmd.caller, cmd.session = self.sleeve, window
        cmd.cmdstring, cmd.raw_string, cmd.args = line, line, ""
        cmd.parse()
        cmd.func()
        return since

    def test_the_memory_report_is_centred_for_each_window_too(self):
        since = self.typed_in(self.narrow, CmdMemory, "memory")
        self.assert_each_window_once_centred("╔", since)
        wide = _indent(strip_color_codes(self.lines_with(self.wide, "╔", since)[0]))
        narrow = _indent(strip_color_codes(self.lines_with(self.narrow, "╔", since)[0]))
        self.assertEqual(wide - narrow, (WIDE - NARROW) // 2)

    def test_each_window_gets_it_once_centred_for_itself(self):
        self.assert_each_window_once_centred("╔", self.typed_in(self.narrow))

    def test_the_narrow_window_is_not_given_the_wide_ones_layout(self):
        since = self.typed_in(self.narrow)
        wide = _indent(strip_color_codes(self.lines_with(self.wide, "╔", since)[0]))
        narrow = _indent(strip_color_codes(self.lines_with(self.narrow, "╔", since)[0]))
        self.assertEqual(wide - narrow, (WIDE - NARROW) // 2)


class AnArmorTable(_TwoWidths):
    """Read from source, not seen in play: the `armor` tables centred
    themselves for the first connection too."""

    def test_the_effectiveness_matrix_is_centred_for_each_window(self):
        since = self.mark()
        CmdArmor()._show_effectiveness_matrix(self.sleeve)
        tops = {}
        for window, _ in self.windows:
            lines = self.lines_with(window, "╔", since)
            self.assertEqual(len(lines), 1, self.sent_to(window, since))
            tops[window.sessid] = _indent(strip_color_codes(lines[0]))
        self.assertEqual(tops[self.wide.sessid] - tops[self.narrow.sessid],
                         (WIDE - NARROW) // 2)


    def worn(self):
        """A piece of armour, as `armor` is handed what is worn."""
        from evennia.prototypes.spawner import spawn
        from world.prototypes import KEVLAR_VEST
        vest = spawn(dict(KEVLAR_VEST, location=self.sleeve))[0]
        self.assertGreater(vest.armor_rating, 0, "harness: it must be armour")
        return [vest]

    def assert_a_table_for_each_window(self, since):
        tops = {}
        for window, _ in self.windows:
            lines = self.lines_with(window, "╔", since)
            self.assertEqual(len(lines), 1, self.sent_to(window, since))
            tops[window.sessid] = _indent(strip_color_codes(lines[0]))
        self.assertEqual(tops[self.wide.sessid] - tops[self.narrow.sessid],
                         (WIDE - NARROW) // 2)

    def test_the_list_is_centred_for_each_window(self):
        worn = self.worn()
        since = self.mark()
        CmdArmor()._list_armor(self.sleeve, worn)
        self.assert_a_table_for_each_window(since)

    def test_the_coverage_map_is_centred_for_each_window(self):
        worn = self.worn()
        since = self.mark()
        CmdArmor()._show_coverage_map(self.sleeve, worn)
        self.assert_a_table_for_each_window(since)

    def test_the_comprehensive_view_pads_its_lines_for_each_window(self):
        # It builds its own lines and pads each by hand: one padding,
        # measured for the first connection, for every window.
        since = self.mark()
        CmdArmor()._show_comprehensive_view(self.sleeve)
        first_lines = {}
        for window, _ in self.windows:
            texts = self.sent_to(window, since)
            self.assertEqual(len(texts), 1, texts)
            shown = [line for line in texts[0].split("\n") if line.strip()]
            self.assertTrue(shown, texts)
            first_lines[window.sessid] = _indent(strip_color_codes(shown[0]))
        self.assertEqual(
            first_lines[self.wide.sessid] - first_lines[self.narrow.sessid],
            (WIDE - NARROW) // 2)

    def test_control_flush_left_the_comprehensive_view_is_the_same_in_both(self):
        # A player may turn the centring off; then nothing is padded for
        # anybody's width.
        self.sleeve.db.center_armor_headers = False
        since = self.mark()
        CmdArmor()._show_comprehensive_view(self.sleeve)
        texts = [self.sent_to(window, since) for window, _ in self.windows]
        self.assertEqual(len(texts[0]), 1, texts[0])
        self.assertEqual(texts[0], texts[1])


class TheDyingMessages(_TwoWidths):

    def test_the_first_ones_are_centred_for_each_window(self):
        script = self.dying()
        since = self.mark()
        script._send_initial_message()
        self.assert_each_window_once_centred(HOVER, since)

    def test_the_last_ones_are_centred_for_each_window(self):
        script = self.dying()
        since = self.mark()
        with patch.object(script, "_handle_corpse_creation_and_transition"), \
                patch.object(Character, "apply_final_death_state", create=True), \
                patch("world.identity_utils.msg_room_identity"):
            script._complete_death_progression()
        self.assert_each_window_once_centred(DARKNESS, since)


class TheDeathCurtain(_TwoWidths):

    def curtain(self):
        self.dying()
        return DeathCurtain(self.sleeve)

    def frames_for(self, curtain, window):
        return [frames for connection, frames in curtain.curtains
                if connection is window][0]

    def test_one_is_drawn_for_each_window_as_wide_as_that_window(self):
        curtain = self.curtain()
        self.assertEqual(len(curtain.curtains), 2)
        for window, width in self.windows:
            first = strip_color_codes(self.frames_for(curtain, window)[0])
            self.assertEqual(len(first), width - 1)

    def test_each_window_is_sent_its_own_frame(self):
        curtain = self.curtain()
        since = self.mark()
        curtain._send_frame(0)
        for window, width in self.windows:
            got = self.sent_to(window, since)
            self.assertEqual(len(got), 1, got)
            self.assertEqual(got[0], self.frames_for(curtain, window)[0])
            self.assertEqual(len(strip_color_codes(got[0])), width - 1)

    def test_it_runs_as_long_as_the_longer_one_and_the_shorter_just_ends(self):
        curtain = self.curtain()
        wide, narrow = (self.frames_for(curtain, self.wide),
                        self.frames_for(curtain, self.narrow))
        self.assertGreater(len(wide), len(narrow),
                           "harness: a wider curtain must have more frames")
        self.assertEqual(curtain.length, len(wide))
        since = self.mark()
        curtain._send_frame(len(narrow))            # past the end of the narrow one
        self.assertEqual(len(self.sent_to(self.wide, since)), 1)
        self.assertEqual(self.sent_to(self.narrow, since), [])

    def test_a_window_that_has_left_the_body_is_sent_nothing(self):
        curtain = self.curtain()
        self.player.unpuppet_object(self.narrow)
        since = self.mark()
        curtain._send_frame(0)
        self.assertEqual(len(self.sent_to(self.wide, since)), 1)
        self.assertEqual(self.sent_to(self.narrow, since), [])

    def test_a_window_that_arrives_while_it_runs_is_drawn_one(self):
        curtain = self.curtain()
        third = self.log_in(132)
        since = self.mark()
        curtain._send_frame(5)
        got = self.sent_to(third, since)
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0], self.frames_for(curtain, third)[5])
        self.assertEqual(
            len(strip_color_codes(self.frames_for(curtain, third)[0])), 131)
        self.assertEqual(len(curtain.curtains), 3)
        curtain._send_frame(6)                       # the same curtain, not another
        self.assertEqual(len(curtain.curtains), 3)

    def test_the_animation_sends_every_frame_of_each(self):
        curtain = self.curtain()
        since = self.mark()
        with patch("typeclasses.curtain_of_death.delay"), \
                patch.object(curtain, "_on_animation_complete") as done:
            for _ in range(curtain.length + 1):     # `delay` is stood in for
                curtain._show_next_frame()
        done.assert_called_once()
        for window, _ in self.windows:
            self.assertEqual(self.sent_to(window, since),
                             self.frames_for(curtain, window))


class OneWindowOrNone(_Windows):
    """As it was."""

    def test_control_one_window_gets_the_panel_at_its_width(self):
        only = self.log_in(NARROW)
        since = self.mark()
        msg_centered(self.sleeve, "╔══╗")
        got = self.lines_with(only, "╔", since)
        self.assertEqual(len(got), 1)
        self.assertEqual(_indent(got[0]), _centred_indent("╔══╗", NARROW))

    def test_control_one_window_gets_one_curtain_at_its_width(self):
        only = self.log_in(NARROW)
        self.dying()
        curtain = DeathCurtain(self.sleeve)
        self.assertEqual(len(curtain.curtains), 1)
        self.assertIs(curtain.session, only)
        self.assertEqual(curtain.width, NARROW)
        self.assertEqual(len(strip_color_codes(curtain.frames[0])), NARROW - 1)
        self.assertEqual(curtain.length, len(curtain.frames))

    def test_one_window_that_drops_and_comes_back_mid_curtain_gets_the_rest(self):
        # A page refresh, a telnet reconnect. The frames used to go to
        # whoever was in the body when each was sent.
        gone = self.log_in(NARROW)
        self.dying()
        curtain = DeathCurtain(self.sleeve)
        curtain._send_frame(0)
        self.player.unpuppet_object(gone)
        del evennia.SESSION_HANDLER[gone.sessid]
        back = self.log_in(NARROW)
        since = self.mark()
        curtain._send_frame(1)
        got = self.sent_to(back, since)
        self.assertEqual(len(got), 1, got)
        self.assertEqual(len(strip_color_codes(got[0])), NARROW - 1)
        self.assertEqual(self.sent_to(gone, since), [])

    def test_with_nobody_at_the_start_a_window_that_joins_is_drawn_one_too(self):
        self.sleeve.location = self.room1
        self.dying()
        curtain = DeathCurtain(self.sleeve)
        self.assertEqual(curtain.curtains, [])
        joined = self.log_in(NARROW)
        since = self.mark()
        curtain._send_frame(2)
        got = self.sent_to(joined, since)
        self.assertEqual(len(got), 1, got)
        self.assertEqual(len(strip_color_codes(got[0])), NARROW - 1)

    def test_control_with_nobody_connected_everything_is_at_the_default_width(self):
        self.sleeve.location = self.room1
        with patch.object(Character, "msg") as told:
            msg_centered(self.sleeve, "╔══╗")
        told.assert_called_once()
        self.assertEqual(_indent(told.call_args.args[0]),
                         _centred_indent("╔══╗", DEFAULT_WIDTH))
        self.assertNotIn("session", told.call_args.kwargs)
        curtain = DeathCurtain(self.sleeve)
        self.assertEqual(curtain.curtains, [])
        self.assertIsNone(curtain.session)
        self.assertEqual(curtain.width, DEFAULT_WIDTH)
        self.assertEqual(len(strip_color_codes(curtain.frames[0])), DEFAULT_WIDTH - 1)
        with patch.object(Character, "msg") as told:
            curtain._send_frame(0)
        told.assert_called_once_with(curtain.frames[0], death_curtain=True)


class TheModuleIsWhatItSaysItIs(EvenniaTest):

    def test_it_names_what_it_offers(self):
        for name in ("get_terminal_width", "strip_color_codes", "center_text",
                     "windows_of", "msg_each_window", "msg_centered"):
            self.assertTrue(callable(getattr(layout, name)), name)
