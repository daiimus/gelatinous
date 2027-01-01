"""
Laying text out for a window's width.

The one place that knows how wide a player's window is, how a block of
text is centred in it, and how to send a character something that is laid
out for a width: once for each window the character is played from, at
that window's own width (#3998).

An account may be in one sleeve from several connections at once (two
telnet clients, a telnet client and the web client), and they need not be
the same width. Each screen that centres itself used to measure the first
of them, build its text once and send it to the character, which reaches
them all: in a narrower window the text was pushed to the right and
wrapped. Owner, 2026-12-31, shown that for the `stats` panel and the
dying messages, with the recommendation that each window gets them laid
out for its own width: "Yeah." And, asked whether one core function does
this for anything that is centred: this module is it.

Anything that is laid out for a width goes through `msg_each_window`, or
`msg_centered` when centring is all it needs. Do not measure
`character.sessions.all()[0]`.
"""
import re
from typing import Any, Callable, List, Optional, Tuple

#: The width assumed when a window's is not known.
DEFAULT_WIDTH = 78

#: Anything a client reports below this is taken as this.
MIN_WIDTH = 60


def get_terminal_width(session: Any = None) -> int:
    """
    The width of *session*'s window in characters: what its client
    reported (`SCREENWIDTH`), at least `MIN_WIDTH`, or `DEFAULT_WIDTH`
    when there is no session or it reported nothing usable.
    """
    if session:
        try:
            detected_width = session.protocol_flags.get(
                "SCREENWIDTH", [DEFAULT_WIDTH])[0]
            return max(MIN_WIDTH, detected_width)
        except (IndexError, KeyError, TypeError, AttributeError):
            pass
    return DEFAULT_WIDTH


def strip_color_codes(text: str) -> str:
    """*text* without Evennia colour codes (`|x`), to count what shows."""
    return re.sub(r'\|.', '', text)


def center_text(text: str, width: Optional[int] = None, session: Any = None) -> str:
    """
    Centre each line of *text* for a window *width* wide (or as wide as
    *session*'s), by what shows of it: colour codes are not counted.

    Lines are padded on the left only, in one column less than the
    window, the way the death curtain is drawn. A line with nothing
    showing (empty, or only spaces) becomes an empty line.
    """
    if width is None:
        width = get_terminal_width(session)
    message_width = width - 1
    centered_lines = []
    for line in text.split('\n'):
        if not line.strip():
            centered_lines.append("")
            continue
        left_padding = (message_width - len(strip_color_codes(line))) // 2
        centered_lines.append(" " * left_padding + line)
    return '\n'.join(centered_lines)


def windows_of(character: Any) -> List[Tuple[Any, int]]:
    """
    The windows *character* is being played from, as (session, width)
    pairs in the order the body lists them (normally the order they
    joined; Evennia does not promise it). With nobody connected, one
    pair: no session and the default width, so that a caller still
    builds and sends its text once, as it always did.

    Pairs, not a mapping: two windows from one address compare, and
    hash, as equal.
    """
    # Counted, not asked for its truth: a handler that answers with
    # something other than a list still means "these sessions".
    sessions = list(character.sessions.all())
    if not sessions:
        return [(None, DEFAULT_WIDTH)]
    return [(session, get_terminal_width(session)) for session in sessions]


def msg_each_window(character: Any, render: Callable[[int], str], **kwargs: Any) -> None:
    """
    Send *character* something that is laid out for a width: *render* is
    called with each window's width and what it returns is sent to that
    window alone. With nobody connected it is rendered once at the
    default width and sent to the character.

    Keyword arguments go to `character.msg` (`from_obj`, and so on).
    """
    for session, width in windows_of(character):
        if session is None:
            character.msg(render(width), **kwargs)
        else:
            character.msg(render(width), session=session, **kwargs)


def msg_centered(character: Any, text: str, **kwargs: Any) -> None:
    """Send *character* *text* centred, in each of its windows for that
    window's own width (`center_text`, `msg_each_window`)."""
    msg_each_window(character, lambda width: center_text(text, width=width), **kwargs)
