"""
ServerSession

The serversession is the Server-side in-memory representation of a
user connecting to the game.  Evennia manages one Session per
connection to the game. So a user logged into the game with multiple
clients (if Evennia is configured to allow that) will have multiple
sessions tied to one Account object. All communication between Evennia
and the real-world user goes through the Session(s) associated with that user.

It should be noted that modifying the Session object is not usually
necessary except for the most custom and exotic designs - and even
then it might be enough to just add custom session-level commands to
the SessionCmdSet instead.

The game's settings name the class in this module
(``SERVER_SESSION_CLASS = "server.conf.serversession.ServerSession"``), for
one reason: ``ServerSession.data_out`` below.
"""

from evennia.server.serversession import ServerSession as BaseServerSession

#: What Evennia itself sends beside a line: ``{"type": "look"}``, and a
#: channel's ``{"from_channel": id}``.
EVENNIAS_OWN = ("type", "from_channel")


class ServerSession(BaseServerSession):
    """
    This class represents a player's session and is a template for
    individual protocols to communicate with Evennia.

    Each account gets one or more sessions assigned to them whenever they connect
    to the game server. All communication between game and account goes
    through their session(s).
    """

    def data_out(self, **kwargs):
        """
        Send to the client, without the facts a line carries for the
        game's own receivers.

        A line that tells its receiver more than its words is sent as
        Evennia's text pair, ``msg(text=(line, {...}))``. The second half
        is read by a receiver's ``at_msg_receive``
        (``world.perception.line_and_facts``): what kind of line it is,
        the words spoken, whether it was aimed at them, the band it came
        in on. It is not for the player's client. A client standing
        beside somebody else's radio was told the radio's band that way,
        which the line on the screen does not name (#4028).

        Telnet ignores the second half. Evennia's own web protocols put
        it in the frame beside the line. So the game's facts are dropped
        here, once, on the Server side, before any protocol sees them.
        What Evennia itself sends there (``EVENNIAS_OWN``) goes on as
        Evennia sends it; anything else is the game's and stays here. A
        pair that holds nothing of the game's goes on untouched, and a
        pair stays a pair, so an empty line is still sent as Evennia
        sends it.

        Keyword Args:
            text (str or tuple): The line, or the line and its facts.
            any (str or tuple): Other send-commands, and "options", go on
                unchanged.
        """
        text = kwargs.get("text")
        if (isinstance(text, (tuple, list)) and len(text) > 1
                and isinstance(text[-1], dict)):
            beside = text[-1]
            kept = {key: value for key, value in beside.items()
                    if key in EVENNIAS_OWN}
            if len(kept) != len(beside):
                kwargs["text"] = (*text[:-1], kept)
        super().data_out(**kwargs)
