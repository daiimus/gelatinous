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
before and after; the table is on the issue.
"""
import re
from pathlib import Path
from unittest import TestCase

GEL = Path(__file__).resolve().parents[2] / "web" / "static" / "webclient" / "js" / "gel.js"


def _source() -> str:
    return GEL.read_text(encoding="utf-8")


def _handle_gmcp_source() -> str:
    """The text of `handleGMCP`, from its first line to the table after it."""
    src = _source()
    start = src.index("function handleGMCP(raw)")
    end = src.index("var gmcpHandlers", start)
    return src[start:end]


class TestTheHandlersAreInAMap(TestCase):
    def test_the_table_is_a_map(self):
        self.assertEqual(_source().count("var gmcpHandlers = new Map();"), 1)

    def test_the_table_is_defined_once(self):
        self.assertEqual(len(re.findall(r"\bgmcpHandlers\s*=[^=]", _source())), 1)

    def test_nothing_indexes_the_table_by_name(self):
        """`gmcpHandlers[name]` on any object reaches the names all objects carry."""
        self.assertIsNone(re.search(r"gmcpHandlers\s*\[", _source()))

    def test_both_handlers_are_put_into_it(self):
        src = _source()
        for name in ("Core.Ping", "Core.Goodbye"):
            self.assertEqual(
                src.count(f'gmcpHandlers.set("{name}", function'), 1, name
            )


class TestANameOffTheWireIsLookedUpInTheMap(TestCase):
    def test_the_name_is_looked_up_with_get(self):
        body = _handle_gmcp_source()
        self.assertIn("gmcpHandlers.get(pkg)", body)
        self.assertIn("gmcpHandlers.get(pkg.toLowerCase())", body)

    def test_the_table_is_reached_no_other_way(self):
        body = _handle_gmcp_source()
        self.assertEqual(
            re.findall(r"gmcpHandlers\.(\w+)", body), ["get", "get"], body
        )

    def test_only_a_function_is_called(self):
        """The one call of a handler sits inside the check that it is one."""
        body = _handle_gmcp_source()
        self.assertEqual(body.count("handler(data)"), 1, body)
        self.assertIsNotNone(
            re.search(
                r'if \(typeof handler === "function"\) \{\s*handler\(data\);\s*\}',
                body,
            ),
            body,
        )
