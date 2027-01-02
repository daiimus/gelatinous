"""The web client calls a GMCP handler only for a name it gave one to (#4026).

`handleGMCP()` in web/static/webclient/js/gel.js looked the package name up
in a plain object. A plain object also answers to every name all objects
carry (`constructor`, `valueOf`, `__proto__`), so a message with one of those
names called a built-in function or threw, where the client means to ignore a
name it does not know. The handlers are now kept in a `Map`, which answers
only to the names put into it, and what comes back is called only if it is a
function.

No JavaScript runs in this repository's tests, so this pins the shape at
source level, as `test_the_webclient_measures_the_screen_it_has.py` does.
What the function does with each name was run by hand in a JavaScript shell,
before and after; the results are recorded on the issue.

It reads the file with its comments taken out. In the code it holds three
things: the table, the function that takes a name off the wire, and the one
place that hands that function a frame. There it is strict on purpose, and
each of these fails it:

- a use of the table that is not making it, `.get(` or `.set(`;
- a square bracket anywhere in `handleGMCP`;
- a use there of the frame (`raw`) that is not taking it apart, or of the name
  (`pkg`) that is not setting it or looking it up in the table, so neither
  can be handed to something else, before the lookup or after it;
- a second use of the frame, or of the event, in the socket's message handler;
- a second `ws.onmessage =`, or a `ws.addEventListener("message", ...)`.

It finds the two functions by the file's layout (the closing brace at the
function's own indent), so re-indenting the file fails it too. It does not
hold code written to get round it, such as a patched `Map.prototype.get` or a
listener added under a computed name. Nor does it hold a table entry that is
not a function: that is not this fault, since such an entry is never called.
"""
import re
from pathlib import Path
from unittest import TestCase

GEL = Path(__file__).resolve().parents[2] / "web" / "static" / "webclient" / "js" / "gel.js"

#: One lookup in the table: by the name as sent, or by its lower-case form.
_GET = r"gmcpHandlers\.get\(pkg(?:\.toLowerCase\(\))?\)"
_DECLARE = r"(?:var|let|const)"


def _without_comments(src: str) -> str:
    """JavaScript text with its comments taken out; what is inside quotes is kept.

    Good enough for gel.js, not a JavaScript reader: it does not know a
    regular-expression literal, so one holding a quote, two slashes in a row,
    or a slash followed by a star would mislead it. gel.js has none today.
    The first test class checks it on a sample.
    """
    out = []
    quote = None
    i = 0
    while i < len(src):
        char = src[i]
        if quote:
            out.append(char)
            if char == "\\" and i + 1 < len(src):
                i += 1
                out.append(src[i])
            elif char == quote or (char == "\n" and quote != "`"):
                quote = None
        elif char in "\"'`":
            quote = char
            out.append(char)
        elif src.startswith("//", i):
            end = src.find("\n", i)
            i = len(src) if end == -1 else end
            continue
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            i = len(src) if end == -1 else end + 2
            continue
        else:
            out.append(char)
        i += 1
    return "".join(out)


def _code() -> str:
    return _without_comments(GEL.read_text(encoding="utf-8"))


def _function(code: str, opening: str) -> str:
    """From the line `opening` to the first later line that only closes it.

    `opening` carries its own indent; the closing line is a brace at that
    indent, with or without a semicolon. Space left behind by a comment that
    followed the brace is dropped.
    """
    start = code.index(opening)
    indent = len(opening) - len(opening.lstrip(" "))
    closing = re.compile(r"^ {%d}\};?[ \t]*$" % indent, re.M).search(code, start)
    if closing is None:
        raise AssertionError(f"no closing line found for {opening.strip()!r}")
    return code[start:closing.end()].rstrip(" \t")


def _handle_gmcp() -> str:
    return _function(_code(), "    function handleGMCP(raw) {")


def _on_message() -> str:
    return _function(_code(), "        ws.onmessage = function (event) {")


class TestTheCommentsAreTakenOutAndTheCodeIsKept(TestCase):
    """Controls for the reader itself."""

    def test_on_a_sample(self):
        sample = (
            "/* a header\n   with it's own } and [ */\n"
            "var a = \"it's // not a comment\"; // it's one, with a } and a [\n"
            "var b = 'say \"hi\" /* kept */'; /* gone */ var c = 1;\n"
            "var d = \"a \\\" quote // kept\"; // gone\n"
            "var e = x.replace(/\\n/g, \"<br>\");\n"
        )
        self.assertEqual(
            _without_comments(sample),
            "\n"
            "var a = \"it's // not a comment\"; \n"
            "var b = 'say \"hi\" /* kept */';  var c = 1;\n"
            "var d = \"a \\\" quote // kept\"; \n"
            "var e = x.replace(/\\n/g, \"<br>\");\n",
        )

    def test_the_file_has_comments_to_take_out(self):
        src = GEL.read_text(encoding="utf-8")
        self.assertLess(len(_code()), len(src))

    def test_the_two_functions_are_found_whole(self):
        body = _handle_gmcp()
        self.assertTrue(body.startswith("    function handleGMCP(raw) {"))
        self.assertTrue(body.endswith("\n    }"))
        self.assertIn("handler(data)", body)
        self.assertNotIn("new Map", body)
        handler = _on_message()
        self.assertTrue(handler.endswith("\n        };"))
        self.assertIn("instanceof ArrayBuffer", handler)
        self.assertNotIn("ws.onclose", handler)


class TestTheHandlersAreInAMap(TestCase):
    def test_the_table_is_a_map_made_once(self):
        code = _code()
        self.assertEqual(
            len(re.findall(rf"\b{_DECLARE} gmcpHandlers = new Map\(\);", code)), 1
        )
        self.assertEqual(len(re.findall(r"\bgmcpHandlers\s*=[^=]", code)), 1)

    def test_the_table_is_only_made_read_and_filled(self):
        """Every use of the table is `new Map()`, `.get(` or `.set(`.

        `gmcpHandlers[name]` reaches the names all objects carry, and so does
        a copy of the table made into a plain object.
        """
        uses = re.findall(r"\bgmcpHandlers\b(?=([\s\S]{0,40}))", _code())
        self.assertTrue(uses)
        for rest in uses:
            self.assertIsNotNone(
                re.match(r" = new Map\(\);|\s*\.(?:get|set)\(", rest),
                f"the table is used some other way: gmcpHandlers{rest!r}",
            )

    def test_both_handlers_are_put_into_it(self):
        code = _code()
        for name in ("Core.Ping", "Core.Goodbye"):
            found = re.findall(
                r"gmcpHandlers\s*\.set\(\s*[\"']" + re.escape(name) + r"[\"']\s*,",
                code,
            )
            self.assertEqual(len(found), 1, name)


class TestANameOffTheWireIsLookedUpInTheMap(TestCase):
    def test_the_handler_comes_from_the_map_and_nowhere_else(self):
        """One statement sets it, and every term of that statement is a lookup."""
        body = _handle_gmcp()
        self.assertEqual(len(re.findall(r"\bhandler\s*=[^=]", body)), 1, body)
        self.assertIsNotNone(
            re.search(rf"{_DECLARE} handler = {_GET}(?:\s*\|\|\s*{_GET})*;", body),
            body,
        )
        self.assertIn("gmcpHandlers.get(pkg)", body)

    def test_the_function_indexes_nothing(self):
        """No square bracket at all: `anything[pkg]` is the fault itself."""
        self.assertNotIn("[", _handle_gmcp())

    def test_the_name_is_only_set_and_looked_up(self):
        """Every use of `pkg` is its declaration, setting it from the frame, or a lookup."""
        body = _handle_gmcp()
        self.assertEqual(len(re.findall(_GET, body)), len(re.findall(r"\.get\(", body)))
        rest = re.sub(_GET, "", body)
        rest = re.sub(rf"\b{_DECLARE} pkg, data;", "", rest)
        rest, set_from_frame = re.subn(
            r"\bpkg = raw(?:\.substring\(0, spaceIdx\))?;", "", rest
        )
        self.assertEqual(set_from_frame, 2, body)
        self.assertIsNone(re.search(r"\bpkg\b", rest), rest)

    def test_the_frame_is_only_taken_apart(self):
        """Every use of `raw` is the parameter, `indexOf`, `substring`, or `pkg = raw`."""
        body = _handle_gmcp()
        rest = body.replace("function handleGMCP(raw) {", "", 1)
        rest = re.sub(r"\braw\.(?:indexOf|substring)\(", "", rest)
        rest = re.sub(r"\bpkg = raw;", "", rest)
        self.assertIsNone(re.search(r"\braw\b", rest), rest)

    def test_only_a_function_is_called(self):
        """The one use of the handler is a call inside the check that it is one."""
        body = _handle_gmcp()
        self.assertEqual(len(re.findall(r"\bhandler\s*[.(\[]", body)), 1, body)
        self.assertIsNotNone(
            re.search(
                r'if \(typeof handler === "function"\) \{\s*handler\(data\);\s*\}',
                body,
            ),
            body,
        )


class TestATextFrameGoesOnlyThroughHandleGMCP(TestCase):
    def test_the_function_is_defined_once_and_called_once(self):
        self.assertEqual(len(re.findall(r"\bhandleGMCP\b", _code())), 2)

    def test_the_text_branch_hands_the_frame_over_and_does_nothing_else(self):
        handler = _on_message()
        self.assertIsNotNone(
            re.search(r"\} else \{\s*handleGMCP\(event\.data\);\s*\}\s*\};$", handler),
            handler,
        )

    def test_the_frame_is_used_three_times_and_the_event_no_other_way(self):
        """Tested, decoded, or handed to handleGMCP."""
        handler = _on_message()
        self.assertEqual(handler.count("event.data"), 3, handler)
        self.assertEqual(len(re.findall(r"\bevent\b", handler)), 4, handler)

    def test_the_socket_has_the_one_message_handler(self):
        code = _code()
        self.assertEqual(len(re.findall(r"\bws\.onmessage\s*=", code)), 1)
        self.assertIsNone(
            re.search(r"\bws\s*\.\s*addEventListener\(\s*[\"']message", code)
        )
