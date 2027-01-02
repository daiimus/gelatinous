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

What a test of this kind can hold is the one function that takes a name off
the wire, the table it reads and the one place that calls it. It is strict
there on purpose: any mention of the table that is not `new Map()`, `.get(`
or `.set(`, and any square bracket inside `handleGMCP`, fails it, a comment
included. It cannot stop new code somewhere else from doing the same thing.
"""
import re
from pathlib import Path
from unittest import TestCase

GEL = Path(__file__).resolve().parents[2] / "web" / "static" / "webclient" / "js" / "gel.js"

#: One lookup in the table: by the name as sent, or by its lower-case form.
_GET = r"gmcpHandlers\.get\(pkg(?:\.toLowerCase\(\))?\)"


def _source() -> str:
    return GEL.read_text(encoding="utf-8")


def _block(src: str, opening: str) -> str:
    """The text from `opening` (which ends in a brace) to the brace closing it.

    Braces inside a quoted string do not count.
    """
    start = src.index(opening)
    depth = 0
    quote = None
    i = start
    while i < len(src):
        char = src[i]
        if quote:
            if char == "\\":
                i += 1
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    raise AssertionError(f"no closing brace found for {opening!r}")


def _handle_gmcp_source() -> str:
    return _block(_source(), "function handleGMCP(raw) {")


class TestTheHandlersAreInAMap(TestCase):
    def test_the_table_is_a_map(self):
        self.assertEqual(_source().count("var gmcpHandlers = new Map();"), 1)

    def test_the_table_is_assigned_once(self):
        self.assertEqual(len(re.findall(r"\bgmcpHandlers\s*=[^=]", _source())), 1)

    def test_the_table_is_only_made_read_and_filled(self):
        """Every mention of the table is `new Map()`, `.get(` or `.set(`.

        `gmcpHandlers[name]` reaches the names all objects carry, and so does
        a copy of the table made into a plain object.
        """
        after = re.findall(r"\bgmcpHandlers\b(.{0,14})", _source())
        self.assertTrue(after)
        for rest in after:
            self.assertIsNotNone(
                re.match(r" = new Map\(\);|\.get\(|\.set\(", rest),
                f"the table is used some other way: gmcpHandlers{rest!r}",
            )

    def test_both_handlers_are_put_into_it(self):
        src = _source()
        for name in ("Core.Ping", "Core.Goodbye"):
            found = re.findall(
                r'gmcpHandlers\.set\(\s*"' + re.escape(name) + r'"\s*,', src
            )
            self.assertEqual(len(found), 1, name)


class TestANameOffTheWireIsLookedUpInTheMap(TestCase):
    def test_the_control_finds_the_function(self):
        body = _handle_gmcp_source()
        self.assertTrue(body.startswith("function handleGMCP(raw) {"))
        self.assertTrue(body.endswith("}"))
        self.assertIn("handler(data)", body)
        self.assertNotIn("var gmcpHandlers", body)

    def test_the_handler_comes_from_the_map_and_nowhere_else(self):
        """One statement sets it, and every term of that statement is a lookup."""
        body = _handle_gmcp_source()
        self.assertEqual(len(re.findall(r"\bhandler\s*=[^=]", body)), 1, body)
        self.assertIsNotNone(
            re.search(rf"var handler = {_GET}(?:\s*\|\|\s*{_GET})*;", body), body
        )
        self.assertIn("gmcpHandlers.get(pkg)", body)

    def test_the_function_indexes_nothing(self):
        """No square bracket at all: `anything[pkg]` is the fault itself."""
        self.assertNotIn("[", _handle_gmcp_source())

    def test_only_a_function_is_called(self):
        """The one use of the handler is a call inside the check that it is one."""
        body = _handle_gmcp_source()
        self.assertEqual(len(re.findall(r"\bhandler\s*[.(\[]", body)), 1, body)
        self.assertIsNotNone(
            re.search(
                r'if \(typeof handler === "function"\) \{\s*handler\(data\);\s*\}',
                body,
            ),
            body,
        )


class TestATextFrameGoesOnlyThroughHandleGMCP(TestCase):
    def test_the_frame_is_handed_over_and_nothing_else_is_done_with_it(self):
        """The branch for a TEXT frame holds the one call, and comments."""
        src = _source()
        self.assertEqual(len(re.findall(r"\bhandleGMCP\(", src)), 2, "one definition, one call")
        handler = _block(src, "ws.onmessage = function (event) {")
        self.assertIsNotNone(
            re.search(
                r"\} else \{\s*(?://[^\n]*\n\s*)*handleGMCP\(event\.data\);\s*\}\s*\}$",
                handler,
            ),
            handler,
        )
        self.assertEqual(
            handler.count("event.data"), 3,
            "the frame is tested, decoded, or handed to handleGMCP: nothing else",
        )
