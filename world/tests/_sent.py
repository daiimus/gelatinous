"""
Shared test helpers: what a recorded ``msg`` call sent.

A line that tells its receiver more than its words is sent as Evennia's text
pair, ``msg(text=(line, {...}))``: the second half holds the facts (``type``,
``speech``, ``addressed``, ``verb``, ``radio_frequency``, ``radio_elected``),
and they are never keywords of their own (#4028). A test that stands a Mock
in for ``msg`` and looks at what it was called with reads the line and the
facts through here, whether the text came as a keyword or as the first
argument.

These read the text and nothing else. They do not notice a fact that was
also sent as a keyword; ``test_a_line_reaches_the_client_without_its_facts``
does.
"""

from __future__ import annotations

from typing import Any

from world.perception import line_and_facts


def _text(call: Any) -> Any:
    """The text a recorded ``msg`` call was handed."""
    if "text" in call.kwargs:
        return call.kwargs["text"]
    return call.args[0] if call.args else None


def line_of(call: Any) -> Any:
    """The line a recorded ``msg`` call sent."""
    return line_and_facts(_text(call))[0]


def facts_of(call: Any) -> dict:
    """The facts a recorded ``msg`` call sent beside its line."""
    return line_and_facts(_text(call))[1]
