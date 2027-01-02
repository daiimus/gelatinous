"""A line reaches a player's connection without the facts it carries (#4028).

What the game does. A line that tells its receiver more than its words is
sent as Evennia's text pair, ``msg(text=(line, {...}))``. The second half
holds the facts: what kind of line it is (``type``), the words spoken
(``speech``), whether it was aimed at the receiver (``addressed``), the verb
a refusal is about (``verb``), and for radio traffic the band and whether
this receiver is the one to answer (``radio_frequency``, ``radio_elected``).
An NPC or a fixture reads them in ``at_msg_receive``
(``world.perception.line_and_facts``). A player's connection is sent the
line. ``ServerSession.data_out`` drops the game's facts on the Server side,
before any protocol sees them, and lets through only what Evennia itself
sends beside a line (its ``type``, a channel's ``from_channel``).

What it was. The facts were keywords of their own (``msg(line, type="say",
speech=..., radio_frequency=...)``), and Evennia sends every such keyword on
to the connection as a message of its own. Nothing showed on a screen. But a
character standing beside somebody else's radio was sent the radio's band,
which the line on their screen does not name.

How this is checked here, and what is left out. The lines are sent by the
real commands, typed by characters this test makes for itself. The listener
is the test class's own character with its connection. What is recorded is
what that connection's ``ServerSession`` hands on toward the Portal, and,
for the frames, what this game's websocket class writes once that has been
through Evennia's clean-up of outgoing data, the pickle round trip between
Server and Portal, and the Portal's hand-out to the protocol. The socket
and a browser are left out. Telnet is not run: it is handed the same thing
the websocket is.

The last class reads the source: no send in the game's code attaches a
keyword of its own, apart from the ones listed there with their reasons.
It goes by the name a send is called under. It does not see a send reached
another way (``send = obj.msg`` and then ``send(...)``), or a new wrapper
that passes keywords on to ``msg`` under a name of its own.
"""
import ast
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

import evennia
from django.conf import settings
from evennia.server.portal.amp import dumps, loads
from evennia.server.portal.portalsessionhandler import PortalSessionHandler
from evennia.utils import create
from evennia.utils.test_resources import EvenniaTest

from server.conf.gmcp_websocket import GmcpWebSocketClient
from server.conf.serversession import ServerSession
from world.perception import REFUSAL, line_and_facts

REPO = Path(__file__).resolve().parents[2]
BAND = "27MHz"
WORDS = "copy that, moving now"


class TestLineAndFacts(TestCase):
    def test_a_plain_line_has_no_facts(self):
        self.assertEqual(line_and_facts("a line"), ("a line", {}))

    def test_a_pair_is_the_line_and_its_facts(self):
        facts = {"type": "say", "speech": "hello"}
        self.assertEqual(line_and_facts(("a line", facts)), ("a line", facts))

    def test_nothing_is_nothing(self):
        self.assertEqual(line_and_facts(None), (None, {}))

    def test_a_tuple_with_no_facts_is_its_first_part(self):
        self.assertEqual(line_and_facts(("a line",)), ("a line", {}))
        self.assertEqual(line_and_facts(("a line", "more")), ("a line", {}))
        self.assertEqual(line_and_facts(()), (None, {}))


class TestTheSessionSendsTheLineAlone(TestCase):
    """`ServerSession.data_out`, on its own."""

    def handed_on(self, **kwargs):
        session = ServerSession()
        session.sessionhandler = MagicMock()
        session.data_out(**kwargs)
        session.sessionhandler.data_out.assert_called_once()
        call = session.sessionhandler.data_out.call_args
        self.assertIs(call.args[0], session)
        return call.kwargs

    def test_the_settings_name_the_games_session_class(self):
        self.assertEqual(settings.SERVER_SESSION_CLASS,
                         "server.conf.serversession.ServerSession")

    def test_the_games_facts_stay_behind(self):
        facts = {"speech": "hello", "addressed": True, "verb": "transmit",
                 "radio_frequency": BAND, "radio_elected": False}
        handed = self.handed_on(text=("a line", facts))
        self.assertEqual(handed, {"text": ("a line", {})})

    def test_what_evennia_itself_sends_beside_a_line_goes_on(self):
        handed = self.handed_on(
            text=("a line", {"type": "radio", "radio_frequency": BAND}))
        self.assertEqual(handed, {"text": ("a line", {"type": "radio"})})
        handed = self.handed_on(text=("a line", {"from_channel": 3}))
        self.assertEqual(handed, {"text": ("a line", {"from_channel": 3})})

    def test_the_senders_own_facts_are_left_as_they_were(self):
        facts = {"type": "radio", "radio_frequency": BAND}
        self.handed_on(text=("a line", facts))
        self.assertEqual(facts, {"type": "radio", "radio_frequency": BAND})

    def test_a_line_in_several_parts_keeps_its_parts(self):
        handed = self.handed_on(text=("one", "two", {"speech": "hello"}))
        self.assertEqual(handed, {"text": ("one", "two", {})})
        handed = self.handed_on(
            text=("one", "two", {"type": "say", "speech": "hello"}))
        self.assertEqual(handed, {"text": ("one", "two", {"type": "say"})})

    def test_a_pair_with_nothing_of_the_games_goes_on_untouched(self):
        """Evennia's own pairs: the very same object goes on."""
        for pair in (("a line", {"type": "look"}), ("a line", {}),
                     ("a line", {"from_channel": 3, "type": "channel"})):
            handed = self.handed_on(text=pair)
            self.assertIs(handed["text"], pair)

    def test_an_empty_line_is_still_a_line(self):
        """``msg_contents("")`` reaches the session as ``("", {})``, and
        Evennia sends that as a blank line. A bare ``""`` it would not
        send at all, so the pair stays a pair."""
        pair = ("", {})
        self.assertIs(self.handed_on(text=pair)["text"], pair)
        handed = self.handed_on(text=("", {"speech": "hello"}))
        self.assertEqual(handed, {"text": ("", {})})

    def test_a_plain_line_goes_on_as_it_is(self):
        self.assertEqual(self.handed_on(text="a line"), {"text": "a line"})

    def test_a_tuple_with_no_facts_goes_on_as_it_is(self):
        self.assertEqual(self.handed_on(text=("one", "two")),
                         {"text": ("one", "two")})

    def test_everything_but_the_line_goes_on_as_it_is(self):
        """The control for the tests above: the session is not simply
        dropping whatever it is given."""
        sent = {"text": "a line", "options": {"raw": True}, "logged_in": {},
                "prompt": (">", {"kept": True})}
        self.assertEqual(self.handed_on(**sent), sent)

    def test_a_send_with_no_line_goes_on_as_it_is(self):
        self.assertEqual(self.handed_on(logged_in={}), {"logged_in": {}})


class _Heard(EvenniaTest):
    """A listener with a connection, and somebody else to speak."""

    def setUp(self):
        super().setUp()
        self.listener = self.char1
        if not self.listener.sessions.count():
            self.listener.sessions.add(self.session)
        # So a command can name the listener ("to man ...").
        self.listener.height, self.listener.build = "tall", "lean"
        self.listener.sdesc_keyword = "man"
        self.here = create.create_object(settings.BASE_ROOM_TYPECLASS,
                                         key="Here")
        self.listener.location = self.here
        # A character with no account: the commands it types run.
        self.speaker = create.create_object(
            settings.BASE_CHARACTER_TYPECLASS, key="Speaker",
            location=self.here)
        # What the receiving hook is handed: where an NPC reads the facts.
        self.hooked = []
        real = type(self.listener).at_msg_receive

        def spy(text=None, from_obj=None, **kwargs):
            others = {k: v for k, v in kwargs.items() if k != "options"}
            self.hooked.append((text, others))
            return real(self.listener, text=text, from_obj=from_obj, **kwargs)

        patcher = patch.object(self.listener, "at_msg_receive", new=spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sent(self, act):
        """Run *act*. Return what the listener's connection handed on
        toward the Portal, one dict for each send."""
        handler = evennia.SESSION_HANDLER
        handler.data_out.reset_mock()
        del self.hooked[:]
        act()
        return [dict(call.kwargs) for call in handler.data_out.call_args_list
                if call.args and call.args[0] is self.session]

    def facts(self):
        """The facts the receiving hook was handed, one dict for each
        line. Also checks they came in the pair and not as keywords."""
        found = []
        for text, others in self.hooked:
            self.assertEqual(others, {}, "a fact came as a keyword of its own")
            found.append(line_and_facts(text)[1])
        return found

    def frames(self, handed, gmcp=True):
        """The websocket frames those sends become."""
        handler = evennia.SESSION_HANDLER
        proto = GmcpWebSocketClient()
        proto.gmcp_mode = gmcp
        proto.protocol_flags = {"ANSI": True, "XTERM256": True,
                                "TRUECOLOR": True, "UTF-8": True, "OOB": True}
        if not gmcp:
            from evennia.server.portal.wire_formats import WIRE_FORMATS
            proto.wire_format = WIRE_FORMATS["v1.evennia.com"]
        written = []
        proto.sendMessage = lambda payload, isBinary=False: written.append(
            ("BINARY" if isBinary else "TEXT", payload.decode("utf-8")))
        portal = PortalSessionHandler()
        for kwargs in handed:
            cleaned = type(handler).clean_senddata(
                handler, self.session, dict(kwargs))
            _sessid, over = loads(dumps((self.session.sessid, cleaned)))
            portal.data_out(proto, **over)
        return written

    def assert_the_line_alone(self, handed, words):
        """Each send is a line and the send options, with nothing beside
        the line but its ``type``; one of the lines holds *words*; and
        in this game's web protocol each is one BINARY frame."""
        self.assertTrue(handed, "the connection was sent nothing")
        lines = []
        for kwargs in handed:
            self.assertEqual(sorted(kwargs), ["options", "text"])
            line, beside = line_and_facts(kwargs["text"])
            self.assertIsInstance(line, str)
            self.assertLessEqual(set(beside), {"type"})
            lines.append(line)
        self.assertTrue(any(words in line for line in lines), lines)
        written = self.frames(handed)
        self.assertEqual([kind for kind, _body in written],
                         ["BINARY"] * len(handed))


class TestTheRecorderSeesAKeyword(_Heard):
    """The control for everything below: a fact sent the old way, as a
    keyword of its own, is seen here reaching the connection."""

    def test_a_keyword_of_its_own_reaches_the_connection(self):
        handed = self.sent(lambda: self.listener.msg(
            "a line", from_obj=self.speaker, radio_frequency=BAND))
        self.assertEqual(sorted(handed[0]),
                         ["options", "radio_frequency", "text"])
        self.assertIn(("TEXT", f'radio_frequency "{BAND}"'),
                      self.frames(handed))

    def test_a_plain_line_is_one_binary_frame(self):
        handed = self.sent(lambda: self.listener.msg("a line"))
        self.assert_the_line_alone(handed, "a line")
        self.assertEqual(len(self.frames(handed)), 1)

    def test_the_listeners_session_is_the_games_class(self):
        self.assertIsInstance(self.session, ServerSession)


class TestADeadCharacterIsSparedSocialLinesFromStaff(_Heard):
    """The dead-character filter (``Character.msg``) lets staff lines
    through unless they are social, and knows a social line by the
    ``type`` sent beside it."""

    def setUp(self):
        super().setUp()
        for patcher in (
                patch.object(type(self.listener), "is_dead",
                             return_value=True),
                patch("typeclasses.characters._is_staff", return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def told(self, text):
        return self.sent(
            lambda: self.listener.msg(text=text, from_obj=self.speaker))

    def test_control_a_staff_line_that_is_not_social_gets_through(self):
        handed = self.told(("The server restarts in five minutes.",
                            {"type": "notice"}))
        self.assertEqual(len(handed), 1)

    def test_a_pose_sent_with_its_type_is_kept_from_the_dead(self):
        self.assertEqual(self.told(("Speaker waves.", {"type": "pose"})), [])

    def test_a_say_sent_with_its_type_is_kept_from_the_dead(self):
        said = ("Speaker asks something.",
                {"type": "say", "speech": "well?", "addressed": False})
        self.assertEqual(self.told(said), [])

    def test_a_plain_line_is_still_judged_by_its_words(self):
        self.assertEqual(self.told('Speaker says, "hello"'), [])

    def test_a_line_sent_with_facts_is_not_judged_by_its_words(self):
        """The patterns are for a plain line. A line that comes as a pair
        and has no social ``type`` is passed, whatever its words. Evennia's
        own pairs (``msg_contents``, ``help``) were always passed so."""
        handed = self.told(("The blade whispers past.", {}))
        self.assertEqual(len(handed), 1)

    def test_a_radio_line_from_staff_reaches_the_dead_whatever_it_says(self):
        """The one line this change judges differently. A radio line was a
        plain line with its type as a keyword, so its words were tried,
        and a staff transmission that happened to say " whispers" was
        kept from the dead where every other staff transmission got
        through. It comes as a pair now and is judged by its type, like
        the rest."""
        words = "he whispers a lot"
        heard = (f'A voice crackles over the radio: "{words}"',
                 {"type": "radio", "radio_frequency": BAND,
                  "radio_elected": False, "speech": words})
        self.assertEqual(len(self.told(heard)), 1)


class TestSpeechReachesTheClientAsALine(_Heard):
    def test_say(self):
        handed = self.sent(lambda: self.speaker.execute_cmd("say hello there"))
        self.assert_the_line_alone(handed, 'says, "hello there"')
        self.assertEqual(self.facts(), [
            {"type": "say", "speech": "hello there", "addressed": False}])

    def test_to(self):
        handed = self.sent(
            lambda: self.speaker.execute_cmd("to man hello there"))
        self.assert_the_line_alone(handed, 'says to you, "hello there"')
        self.assertEqual(self.facts(), [
            {"type": "say", "speech": "hello there", "addressed": True}])

    def test_emote_with_words(self):
        handed = self.sent(
            lambda: self.speaker.execute_cmd('emote nods, "over here"'))
        self.assert_the_line_alone(handed, '"over here"')
        self.assertEqual(self.facts(), [
            {"type": "pose", "speech": "over here", "addressed": False}])

    def test_emote_without_words(self):
        handed = self.sent(lambda: self.speaker.execute_cmd("emote waves."))
        self.assert_the_line_alone(handed, "waves.")
        self.assertEqual(self.facts(), [{"type": "pose", "addressed": False}])

    def test_dot_pose(self):
        handed = self.sent(
            lambda: self.speaker.execute_cmd('.nod, "over here"'))
        self.assert_the_line_alone(handed, '"over here"')
        self.assertEqual(self.facts(), [
            {"type": "pose", "speech": "over here", "addressed": False}])

    def test_a_social_command(self):
        handed = self.sent(lambda: self.speaker.execute_cmd("wave"))
        self.assert_the_line_alone(handed, "waves")
        self.assertEqual(self.facts(), [{"type": "pose"}])

    def test_a_social_command_aimed_at_the_listener(self):
        handed = self.sent(lambda: self.speaker.execute_cmd("wave man"))
        self.assert_the_line_alone(handed, "waves")
        self.assertEqual(self.facts(), [{"type": "pose", "addressed": True}])

    def test_a_whisper_to_the_listener(self):
        handed = self.sent(
            lambda: self.speaker.execute_cmd('whisper "a secret" to man'))
        self.assert_the_line_alone(handed, '"a secret"')
        self.assertEqual(self.facts(), [
            {"type": "whisper", "speech": "a secret", "addressed": True}])

    def test_a_whisper_to_somebody_else(self):
        third = create.create_object(
            settings.BASE_CHARACTER_TYPECLASS, key="Third",
            location=self.here)
        third.height, third.build = "short", "stocky"
        third.sdesc_keyword = "woman"
        handed = self.sent(
            lambda: self.speaker.execute_cmd('whisper "a secret" to woman'))
        self.assert_the_line_alone(handed, "whispers something to")
        self.assertEqual(self.facts(), [{"type": "whisper"}])
        self.assertNotIn("a secret", json.dumps(handed))
        self.assertNotIn("a secret", repr(self.hooked))


class TestRadioReachesTheClientAsALine(_Heard):
    def setUp(self):
        super().setUp()
        self.far = create.create_object(settings.BASE_ROOM_TYPECLASS,
                                        key="Far")
        self.holder = create.create_object(
            settings.BASE_CHARACTER_TYPECLASS, key="Holder",
            location=self.here)
        self.caller = create.create_object(
            settings.BASE_CHARACTER_TYPECLASS, key="Caller",
            location=self.far)
        self.receiver = self.radio("a walkie", self.holder)
        self.handset = self.radio("a handset", self.caller)
        self.caller.wield_item(self.handset)

    def radio(self, key, where):
        radio = create.create_object("typeclasses.items.Radio", key=key,
                                     location=where)
        radio.db.radio_on = True
        radio.db.frequency = BAND
        return radio

    def transmit(self):
        return self.sent(
            lambda: self.caller.execute_cmd(f"transmit {WORDS}"))

    def test_beside_somebody_elses_radio_the_client_is_not_told_the_band(self):
        handed = self.transmit()
        self.assert_the_line_alone(
            handed, f'crackles over the radio: "{WORDS}"')
        self.assertNotIn("27", json.dumps(handed))
        self.assertNotIn("27", repr(self.frames(handed)))
        self.assertEqual(self.facts(), [
            {"type": "radio", "radio_frequency": BAND,
             "radio_elected": False, "speech": WORDS}])

    def test_the_same_in_evennias_own_web_protocol(self):
        """A websocket that did not ask for GMCP is spoken to in Evennia's
        own web protocol, which puts what comes with a line in the frame
        beside it. Only the line's type comes with it."""
        written = self.frames(self.transmit(), gmcp=False)
        self.assertEqual(len(written), 1)
        kind, body = written[0]
        self.assertEqual(kind, "TEXT")
        name, parts, beside = json.loads(body)
        self.assertEqual(name, "text")
        self.assertIn("crackles over the radio", parts[0])
        self.assertEqual(beside, {"type": "radio"})
        self.assertNotIn("27", body)

    def test_a_sweeping_radio_names_the_band_on_the_screen(self):
        """The other side of the band test: where the screen does name
        the band, the line carries it."""
        self.receiver.db.frequency = "scan"
        handed = self.transmit()
        self.assert_the_line_alone(handed, f"[{BAND}] ")

    def test_the_listeners_own_radio(self):
        self.receiver.location = self.listener
        handed = self.transmit()
        self.assert_the_line_alone(handed, "crackles over the radio")
        self.assertEqual(self.facts()[0]["radio_frequency"], BAND)

    def test_with_the_radio_switched_off_nothing_is_sent(self):
        """The control: the line above comes from the radio."""
        self.receiver.db.radio_on = False
        self.assertEqual(self.transmit(), [])
        self.assertEqual(self.hooked, [])

    def test_the_low_voice_beside_the_one_transmitting(self):
        self.listener.location = self.far
        handed = self.transmit()
        self.assert_the_line_alone(handed, "into the radio")
        self.assertEqual(self.facts()[0]["type"], "say")

    def test_a_refused_transmission(self):
        from world.radio import transmit
        self.receiver.db.radio_on = False
        handed = self.sent(
            lambda: transmit(self.listener, WORDS, self.receiver))
        self.assert_the_line_alone(handed, "is switched off.")
        self.assertEqual(self.facts(),
                         [{"type": REFUSAL, "verb": "transmit"}])


class TestNoSendAttachesAKeywordOfItsOwn(TestCase):
    """Read from the source. Evennia sends every keyword of a ``msg`` call
    that it does not know on to the connection. So a send in the game's
    code has the keywords below and no others, apart from the listed
    exceptions. A fact for the receiver goes in the text pair:
    ``msg(text=(line, {"type": ...}))``."""

    #: The keywords Evennia's own ``msg``, ``msg_contents`` and
    #: ``Command.msg`` take for themselves and do not send on.
    OURS = {"text", "from_obj", "session", "options", "exclude", "mapping",
            "raise_funcparse_errors", "to_obj"}

    #: file -> keyword -> why it may be sent.
    ALLOWED = {
        "typeclasses/accounts.py": {
            "logged_in": "the login signal Evennia's own account sends",
        },
        "typeclasses/curtain_of_death.py": {
            "death_curtain": "read and removed by Character.msg",
        },
    }

    #: The sends that pass on the keywords they were given (``**kwargs``):
    #: file -> how many, so that one more in a listed file is noticed.
    PASSES_ON = {
        # Character.msg, handing on to Evennia.
        "typeclasses/characters.py": 4,
        # msg_each_window and msg_centered, wrappers of msg.
        "world/utils/layout.py": 3,
        # The debug channel's own msg.
        "world/combat/debug.py": 1,
        # ServerSession.data_out, handing on to Evennia.
        "server/conf/serversession.py": 1,
    }

    #: The calls that send, by the name they are called under.
    SENDS = ("msg", "msg_contents", "msg_each_window", "msg_centered",
             "data_out")

    FOLDERS = ("commands", "typeclasses", "world", "server", "web", "scripts")

    def sends(self):
        """Every call under one of the names in ``SENDS``, outside the
        tests: (file, line, keywords, whether it passes keywords on)."""
        found = []
        for folder in self.FOLDERS:
            for path in sorted((REPO / folder).rglob("*.py")):
                rel = path.relative_to(REPO).as_posix()
                if "/tests/" in rel or "/.static/" in rel:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    name = (node.func.attr
                            if isinstance(node.func, ast.Attribute)
                            else getattr(node.func, "id", None))
                    if name not in self.SENDS:
                        continue
                    names = {k.arg for k in node.keywords if k.arg}
                    passes_on = any(k.arg is None for k in node.keywords)
                    found.append((rel, node.lineno, names, passes_on))
        return found

    def test_the_reader_finds_the_sends(self):
        """The control: the search is not empty, and it sees a keyword
        where there is one."""
        sends = self.sends()
        self.assertGreater(len(sends), 500)
        self.assertTrue(any(rel == "typeclasses/accounts.py"
                            and "logged_in" in names
                            for rel, _line, names, _on in sends))

    def test_no_send_has_a_keyword_evennia_would_send_on(self):
        wrong = []
        for rel, line, names, _passes_on in self.sends():
            extra = names - self.OURS - set(self.ALLOWED.get(rel, ()))
            if extra:
                wrong.append(f"{rel}:{line} {sorted(extra)}")
        self.assertEqual(wrong, [], (
            "These sends attach a keyword of their own, which Evennia "
            "sends on to the player's connection. Put a fact for the "
            "receiver in the text pair, msg(text=(line, {...})), or list "
            "the keyword in ALLOWED with its reason."))

    def test_only_the_listed_sends_pass_keywords_on(self):
        found = {}
        for rel, _line, _names, passes_on in self.sends():
            if passes_on:
                found[rel] = found.get(rel, 0) + 1
        self.assertEqual(found, self.PASSES_ON, (
            "A send in one of these files passes on keywords it was given "
            "(**kwargs), and Evennia sends every keyword it does not know "
            "on to the player's connection. Put a fact for the receiver in "
            "the text pair, msg(text=(line, {...})). Change the count in "
            "PASSES_ON only for a send that does nothing but hand on to "
            "Evennia what a caller gave it."))

    def test_every_exception_is_still_in_use(self):
        used = {}
        for rel, _line, names, _passes_on in self.sends():
            used.setdefault(rel, set()).update(names)
        for rel, keywords in self.ALLOWED.items():
            for keyword in keywords:
                self.assertIn(keyword, used.get(rel, set()),
                              f"{rel} no longer sends {keyword}")
