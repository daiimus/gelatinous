# New-Player Experience Spec

The first thirty minutes of contact: connection screen → account →
character initialization → decant → first look. This spec records that
flow and the **messaging conventions** the owner locked in while polishing
it (2026-08-04, #1572–#1591). Anything touching chargen, death/respawn, or
system-to-player messaging should follow these rules.

---

## 1 · The flow

1. **Connection screen** (`server/conf/connection_screens.py`) — the
   test-pattern broadcast. `YEAR:` is derived from the clock at render
   time via `world.gametime.tst_now()`. Accounts are **email-keyed**;
   `create` does **not** auto-login — the player must `connect` after.
2. **Login routing** — `typeclasses/accounts.py::at_post_login` decides
   what happens next. It replaces Evennia's default outright;
   `AUTO_PUPPET_ON_LOGIN = False` (`server/conf/settings.py`) is what hands
   it the decision.
   - Zero live sleeves → chargen, or the respawn menu when
     `respawn_candidate()` returns one (#2615).
   - Zero sleeves with a menu already open and another session connected
     on the account → the menu is not restarted, so a second tab cannot
     tear down a decant in progress (#2625). The session that arrives is
     shown the step the menu is at, and only that session (#3988; see
     "One menu, every connection").
   - Zero sleeves with a menu still attached and nobody else connected
     on the account (the connection that ran it dropped; nothing closes
     the character menu when that happens: it sits on the account) → the
     menu is shown again to the returning
     session, at the step where they left off, and no message is given
     (#3980). When a sleeve of the account was archived after the menu
     opened, it is shown from the start instead, as the respawn menu for
     that sleeve (#3982; see "A menu left open while a later sleeve is
     archived").
   - Exactly one live sleeve → auto-puppet.
   - Two or more → auto-puppet in the one of them the account played
     last (`Account.sleeve_to_wake`, #4005; see "Several living
     sleeves").
   - A live sleeve with a character menu still attached that has nothing
     left to ask, and nobody else connected on the account → the menu is
     ended first: it says a sleeve has already been decanted and wakes
     them in it, with several in the newest (#3986; see "A
     menu left open while the sleeve is made elsewhere").

   It also re-sends the non-puppeting preamble Evennia's default owns:
   saved protocol flags, the `logged_in` OOB message, and the
   connect-channel line (#2613).
3. **Character initialization** (`commands/charcreate.py`, EvMenu) —
   protocol-voiced nodes: a welcome screen, identity (first/last name,
   each 2-30 characters and at most 30 together, #3436), biological sex,
   height/build/hair (bald skips the style node), G.R.I.M. point
   distribution (300 points in all, each stat 1-150, each starting at 75),
   final confirmation. Node furniture (underscore rules) comes from
   EvMenu's default `node_formatter`.

   **Names are unique.** A first and last name that any character already
   goes by, whatever its numeral, is refused with "That name is already
   taken." (`name_is_taken`; the website's form asks the same function).
   Owner, 2026-11-29 (#3950), asked whether a second player may take
   `John Smith` while another player's John Smith exists: "identically
   named characters can be frustrating especially considering our
   playerbase would max out at 100 people if this was wildly successful
   and be more like 10-20 active." And to keeping it refused: "I concur."

   An NPC's name is taken in the same way. Owner, 2026-11-29 (#3952),
   asked about a new player typing the first and last name of an NPC
   already living in the colony, with the recommendation that it be
   refused with the same message: "I concur".

   A name the game picks is drawn again while somebody has it
   (`draw_free_name` in `world/namebank.py`): the random respawn
   sleeves, and the NPCs the game generates with a random name (a new
   resident, a civilian). `build_successor` asks it too, though nothing
   in the game calls that function. Owner, 2026-11-29 (#3955), asked
   about a new resident whose random name is one a player already has,
   and one whose random name is another NPC's, with the recommendation
   that the game pick another name: "1. Recommendation is valid. 2. Also
   valid. Good suff." A name staff choose is not checked: the named cast
   built from blueprints, and a name typed with `@spawnmob`.

   If the name is taken by the time the sleeve is created, the player goes
   back to the first-name prompt, and the new name returns them to the
   final confirmation with the rest of their choices kept (#2550, #3932).

   **This menu and the website are the only doors that make a sleeve, and
   no player command deletes one.** Evennia's stock `charcreate` and
   `chardelete` are taken off the account command set (`AccountCmdSet`,
   #3992), and the out-of-character screen does not name them
   (`Account.ooc_appearance_template`; `Account.at_look` takes out the
   line stock Evennia has for an account with no character, which names
   `charcreate`). Stock `chardelete` deleted a
   player's own sleeve for good, living or archived, and stock
   `charcreate` made a body with none of what this step gives one.

   **`ooc` and `ic` are staff commands** (#4000). They are Evennia's own
   commands under a staff lock (`CmdOOC` and `CmdIC` in
   `commands/CmdAdmin.py`, `cmd:perm(Builder)`), with their stock
   aliases `unpuppet` and `puppet`. A player has one sleeve: logging in
   wakes it and `quit` leaves it. Owner, 2026-12-31, shown a player
   typing `ooc` (the sleeve leaves the room at once, as on `quit`, and
   the player sits at an out-of-character screen) and `ic` (which puts
   them back), with the recommendation that both are taken away from
   players and kept for staff: "You may." Asked afterwards whether to
   build a small menu that wakes a player who is out of character: "I
   don't think a new menu makes sense. The game design should be setup
   in such a fashion where ic/ooc isn't ever required to be entered.
   Mind you, this would be subject to change."

   So the game puts a player in their sleeve itself in the states where
   `ic` used to be their way in:

   - a login wakes them, with several living sleeves in the one played
     last ("Several living sleeves", #4005);
   - the character menu wakes them at its end, and a window whose
     waking raised is told to reconnect ("One menu, every connection",
     #4004);
   - a restart of the Server opens the menu again, or wakes them ("A
     restart while a player is at the menu", #4012);
   - a sleeve that another account is in goes back to its own account
     ("A sleeve goes back to its own account", #4011).

   A player can still be left out of character, with the
   out-of-character screen and nothing else. Reconnecting is the way in
   from each of these. A window whose waking raised at the end of the
   menu is told so; in the others nothing tells them:

   - a waking that raised (if whatever raised it lasts, the login fails
     the same way);
   - a connection Evennia puts back in a living body it had left, after
     the Server died, with another window of the same account that came
     back in no body (Evennia's own restore, left as it is: "What it can
     rely on", below);
   - a waking Evennia refuses by message (`ic` was refused the same
     way);
   - by staff's hand: their body destroyed while they were in it (their
     next login opens the character menu), or a sleeve they were in
     given to another account, whose login puts them out of it.

   The lock is asked of the character when the account is in one, and
   of the account when it is in none. Out of a body quelling is not
   read, so staff who have quelled keep both commands there. In a body,
   staff who have quelled are answered by the lower of their own rank
   and the body's. A sleeve has staff rank only if it was given it: the
   telnet menu, the website's cards and a respawn copy the account's
   rank as it is when the sleeve is made; the website's first-character
   form does not, and neither does a later promotion of the account.
   Quelled in a sleeve without it, staff are refused the four names
   until they `unquell`. Helper rank does not pass the lock. The
   out-of-character screen does not name `ic` or `ooc` to an account
   that does not have them (`Account.at_look`).
4. **Finalize** — the decant. Ordering is load-bearing; see §2.
5. **First look** — the spawn room (`START_LOCATION`, secret settings)
   arrives as the payoff of "you open your eyes", *outside* the framed
   protocol block.

### Respawn and the web door

Respawn (template sleeves / flash clone) and web-created characters share
the same conventions for the room-facing and data side; the player-facing
frame differs on the web door (§5). The flash-clone envelope doubles as a
morgue tag (§4).

- **Flash clone gate** (#3667, 2026-09-25). The flash clone is offered only
  when the body died (archived as a death, not shelved) and held its own
  sleeve policy; otherwise the respawn menu shows the refusal in its place.
  `create_flash_clone` asks the same question again before it builds the
  clone, and also refuses while the dead body's death progression is still
  running ("That sleeve is still dying. Try again in a minute or two.").
- **Template sleeve** — comes as rolled: its sex is the one it was
  generated with, and the respawn menu does not ask for it
  (`respawn_confirm_template`, #3358). It is not offered under a name in
  use: `draw_free_name` draws the name again (#3932).
- **Flash-clone option name** — names the sleeve the player will wake up
  as, numeral included (`flash_clone_name`, #3364).

### When the last step fails (#3932)

The last step of each telnet menu (`first_char_finalize`,
`respawn_finalize_template`, `respawn_flash_clone`) ends one of three ways
when it does not simply succeed:

- **No sleeve was made.** The error is shown and the player is back at the
  choice of sleeves (respawn) or the final confirmation (first character).
  Nothing is left on the account: a body that did not finish is removed
  (`create_character_from_template`, `create_flash_clone` and
  `first_char_finalize` each undo their own).
- **The account already has its living sleeve** (`already_decanted`). The
  menu says so, closes, and wakes the player in it. Owner, 2026-11-29,
  asked about a player who dies, picks a new body on the website, then
  picks one in the telnet menu that is still open, with this as the
  recommendation: "Agreed." It is asked of every line typed into either
  menu, and at a lone login, before the step on show is reached (#3986;
  see "A menu left open while the sleeve is made elsewhere"). The respawn
  pick and the steps that decant ask it again for themselves.
  The three steps that decant ask and build under the account's decant
  lock (`one_decant_at_a_time`, #4002), which the website's page holds
  for the whole of a submit: a submit cannot land between one of those
  steps' question and its build, and of two decants at the same moment
  the second waits and finds the first's sleeve. The question asked of
  every line typed and at a lone login (`ended_because_the_sleeve_exists`)
  and at the respawn pick (`_respawn_process_choice`) is asked under the
  same lock, and the closing step (`already_decanted`) runs under it: a
  body is on the account's list while the website is still building it,
  and the menu waits for the page before it wakes anybody in it (#4006;
  `WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Edge cases, 4).
  What is checked (`_has_its_sleeve_already`): the account has a living
  sleeve, and either is owed no respawn (`Account.respawn_owed()`) or has
  no free slot. The website asks the same before it acts on a card
  (`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Submitting), so one state of
  an account gets one answer at both doors. Staff are answered like
  anybody else: owner, 2026-12-23 (#3971), shown a staff account that
  finishes its respawn on the website and then picks a sleeve in the menu
  still open, with the recommendation that the menu treats staff the same
  as everyone: "You may." With several living sleeves the menu wakes them
  in the newest, the one that was decanted (#4005; see "Several living
  sleeves"). One staff case still decants: a respawn owed while the
  account holds another living sleeve, since staff may hold several.
- **The sleeve was made and a later step failed** (the move, the banner,
  the puppet). The error is shown and the menu ends the same way, in the
  sleeve; the choice is not offered again. Not put to the owner.

The website's pages follow the same rule as far as a page can (#4014;
`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Submitting, "When a submit
fails"): a body that did not finish is removed, and a sleeve that was
made stays, with the choice not offered again. A page shows no error
text of its own (only an error Evennia's `create` reports) and wakes
nobody; and the first-character form, sent again by an
account that now has its sleeve, is answered as a respawn card sent
late is: on Manage Sleeves, told a sleeve has already been decanted for
it, or that its sleeve is dying (#4008).

A staff account that is in the menu because a body it was puppeting died,
when that body belongs to another account, is owed nothing itself (the
respawn is recorded on the owning account). If it has a living sleeve of its
own it is answered by the second case and woken in that sleeve.

### A restart while a player is at the menu (#4012)

The character menu lives in memory: EvMenu keeps itself in the account's
`ndb` and its commands in a command set that is not persistent, and what
the player has answered so far is in `ndb` too. A restart of the Server
clears all of it, and the Portal keeps the connection.

After every start of the Server, once the connections that were open are
attached again, the game places the connections that were left out of
character and have no command to get back in
(`place_connections_after_a_restart` in commands/charcreate.py).

**Who is placed:** a connected account of the game's own kind that has no
menu, has a connection in no body, and has no `ooc` command it may use
(`_may_step_out_of_character` asks the account's own command).

- **With no living sleeve** the character menu is opened as a login opens
  it (`Account.open_character_menu`): the respawn choice when a respawn is
  owed, with three sleeves newly rolled, and the first-character menu
  otherwise, from its first screen. What was answered before the restart
  is gone; it was in memory too. (A reconnect with no restart keeps the
  answers, #3980.) Not when one of the account's connections is in a body.
- **With a living sleeve** each of its connections that is in no body is
  woken in the sleeve a login would wake it in, as at the end of the menu
  ("A connection that does not wake"): one whose waking raises is told
  "Reconnect to wake in it." and the others are still tried; a waking
  Evennia refuses by message is said once, by Evennia, and the others are
  not tried. The room reads what it reads at any waking: that the body
  stirs, or the decant scene when this is the sleeve's first waking (a
  sleeve made on the website has not been woken yet).

**Who is left as they are:** an account that may use `ooc`. It may be out
of character because it chose to be. That holds with no living sleeve too:
staff with no sleeve of their own are not put at the character menu by a
restart, nor given back one they were at.

`ooc` is a staff command (#4000), so players are placed and staff are
left. (With stock Evennia's `ooc`, which every account with the Player
permission may use, nobody would be.) A player who was out of character
at the restart that made it a staff command is placed at that restart
like any other: woken in their living sleeve, or given the character
menu if they have none.

Owner, 2026-12-31, asked whether to build a small menu that wakes a player
who is out of character: "I don't think a new menu makes sense. The game
design should be setup in such a fashion where ic/ooc isn't ever required
to be entered. Mind you, this would be subject to change." Then shown four
cases with a recommendation for each. The first: the game reloads while a
player is at the character menu, the menu vanishes, and they are connected
with nothing on screen; recommended, that the game puts the menu back for
them after the reload. His answer to the four: "Your recommmendation is
fine but situation 3 should never occur, no?" (Situation 3 was an account
with two living sleeves.)

Not put to the owner: the waking of a player who has a living sleeve (the
menu sat open while they made their sleeve on the website, "A menu left
open while the sleeve is made elsewhere", and the restart took the menu
that would have woken them at their next line); that a player with no
living sleeve who was not at a menu gets one (their sleeve was shelved on
the website while they were out of character, or staff destroyed their
last body), as a login would give them; and that staff are not given back
a menu they were at, which narrows his case to players.

A line typed while the Server was starting is answered by the menu that
comes back. At the respawn choice that menu offers three newly rolled
sleeves, so a number typed for the old ones picks among the new; the
confirmation that follows shows which. Each restart is in that way a new
roll for a player at the respawn choice, as a reconnect after a restart
already was (`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Not decided,
Re-rolling).

Evennia calls the game's start hooks before it attaches the connections
that were open again (`run_init_hooks`, then `portal_sessions_sync`, in
the one step that handles the Portal's reply to the Server's request for
its sessions), so `at_server_start` (server/conf/at_server_startstop.py)
schedules the placing for the moment that step is over. The menu's screen
follows Evennia's restart notice.

**What it can rely on.** After a reload or a reset Evennia puts each
connection back in the body it was in: the Server hands the Portal that
record as it stops, and a waking or a leaving by itself tells the Portal
nothing. Evennia restores with no hook and no access check, on purpose: a
reload is meant to be invisible. After a Server that died under a Portal
that stayed up, the Portal's record is as old as the last reload (or as
the last time the stock `option` command sent it). A connection can then
come back in no body though it was playing: it is placed like any other.
Or it can come back in a body it has left since.

**A connection put back in an archived sleeve is taken out of it**
(#4015; `_out_of_archived_sleeves`, the first thing the step after a start
does, for every account of the game's own kind). A player's character
dies: the game takes the player out of the body, archives it and opens
the respawn menu, and none of that is told to the Portal. If the Server
restarts on a record from before the death, the player was put back
inside the archived body with no respawn menu and nothing on screen,
until they reconnected. The record is that old when the Server died some
time after the death, whether or not the player has respawned since; and
for a beheading that finishes in the moment after a reload's hand-over (a
beheading is completed by a delayed call, which a stopping Server does
not pause; any other death is completed by its script, which is paused
before the hand-over; at a reset the hand-over comes first, so there any
death can). The refusal of archived sleeves (#3990) is not
asked by Evennia's restore. Owner, 2027-01-01, shown that case and what
would change (after a restart, the game checks for a connection sitting
in an archived body, takes it out, and opens the respawn menu as a login
would), and asked "Shall I narrow #4015 to the dead-character case and
close the other cases as Evennia's own behaviour?": "Yes." Taken out, the
connection is in no body and is placed as a login would place it: a
player who has not respawned gets the respawn choice, and one who has is
woken in their living sleeve. Staff are taken out too and, as the step
leaves staff where they are, get no menu; they are shown the
out-of-character screen. Neither the player who has respawned nor staff
was spelled out to him. The body's own leaving hook runs: its room is
told the sleeve went vacant, as it was at the death, and the hook takes
the body off the grid. A body that stood in Limbo is put back there
(where a death leaves an archived body, and where the return of an
essential NPC looks for one); one that stood anywhere else is left off
the grid. A window that cannot be taken out is logged and the account's
other windows are still taken out; no menu is opened while one of its
windows still reads as in a body, so those other windows are then in no
body with nothing on screen, until they reconnect.

**The rest is left as Evennia leaves it.** It is how stock Evennia
restores connections after a Server that died or was stopped alone; the
same ruling, and his "Is there a method to Evennia's path? We want to respect
vanilla evennia, do we not?" before it. A connection can come back in a
living body it had left, and another window of the same account that came
back in no body is then left as it is. A body keeps the ids of
connections that are no longer in it, so a player woken after a Server
that died may read Evennia's "shared" lines for a sleeve nobody else is
in, and with two windows one of them may not be shown the room; Evennia
clears those ids itself at a start after a shutdown, and not after a
Server that died (read in Evennia 6.1.0's source, not run). And after a
Server that was stopped alone, a connection is put back in its body with
the body in no room.

### A sleeve goes back to its own account (#4011)

Staff of Developer rank can step into any body, a player's sleeve
included. Stock Evennia then refuses that sleeve to its own account ("NAME
is already puppeted by another Account."), which left a player who logged
in connected and out of character, with no menu.

When an account wakes in a sleeve of its own and connections of another
account are in it, those connections are put out of the body and the
sleeve's own account is woken in it (`Account._take_back`). It is done
under every door that wakes a body (`Account.puppet_object`): a login, the
end of the character menu, and staff's `ic` for a sleeve of their own.

- **The room** is told nothing, when the body stands in one. The body was
  awake and stays awake: it is not taken off the grid and put back, and
  it keeps its posture (`Character.at_post_unpuppet` and `at_post_puppet`
  read a mark the hand-over sets on the body for its length).
- **The connection that arrives** is shown the room, once, and wakes
  wherever the body was left. A connection of the same account that was
  already in the body is not shown the room again. If the sleeve's decant
  is still owed (the other account's first waking failed part-way) the
  whole first waking is given instead, and the room the decant scene.
- **Each connection that is put out** reads "NAME has been taken back by
  the account it belongs to. You are out of character."
  (`MSG_SLEEVE_TAKEN_BACK`) and is then shown its account's
  out-of-character screen. In practice that is staff. Not put to the
  owner.
- **Whatever is open on the body** (a menu, an editor, a pager, a
  question that waits for one line: `describe`, `bug`, a long `help`,
  what a staff command asks) is closed first: Evennia keeps it on the
  body, where it would take lines the sleeve's own account typed. What
  is closed, and how, is under "When the last connection leaves", in
  Puppet lifecycle messages.

**Who is put out** is every connection that is in the body and belongs to
another account, whosever name the body carries. Ordinarily that is one
account, the one named on the body. After a Server that died, Evennia
puts every connection back in the body the Portal last knew it in, with
no check, and writes each one's account on the body in turn: two accounts
can then be in one body under the name of the one that came back last,
which may be the sleeve's own. A connection is in the sleeve when the
sleeve is the body it has; the body's own list of connections is a list
of ids that after such a stop still names connections that came back in
no body or went on into another one. When a sleeve is taken back those
ids are taken off its list. (On a body nothing is taken back from they
stay: "What it can rely on", above.)

**A body that is off the grid** with another account's connection in it
(Evennia can put one back there after a Server that stopped alone)
is not handed over quietly: the connection is put out and told, and the
body is then woken as any sleeve is. The room is told it stirs (or given
the decant scene, if that is still owed). Not when a connection of the
sleeve's own account was in that body too: the arrival is then taken for
a second window joining, the room is told nothing, and the window that
was already in it is not shown the room.

Owner, 2026-12-31, asked whether to build a small menu that wakes a player
who is out of character: "I don't think a new menu makes sense. The game
design should be setup in such a fashion where ic/ooc isn't ever required
to be entered. Mind you, this would be subject to change." Then shown four
cases with a recommendation for each. The second: a player logs in while
staff are in their sleeve, reads "NAME is already puppeted by another
Account." and is left out of character; recommended, that the player gets
their body and the staff member is put out of it and told why. (The other
way was put too: the player waits and is woken when staff step out.) His
answer to the four: "Your recommmendation is fine but situation 3 should
never occur, no?" (Situation 3 was an account with two living sleeves.)

**Another account's name left on the sleeve, with nobody of another
account in it** (a Server that died; a connection that dropped while the
Server was down): the name is taken off and the waking is an ordinary
one. Nobody is told, and nobody is put out of anything. Left on, Evennia
refuses the sleeve to its own account for as long as that other account
is connected anywhere. Whatever was left open on such a body is closed
when nobody at all is in it. (The body may have stood in
its room all that time with nobody in it; the room is told it stirs.)

**If the waking is then refused or fails** (Evennia's limit of one body at
a time for an account below Developer; an error), those put out are not
put back. When no connection of the sleeve's own account was in the body
already, nobody is in it then, and a body that stood in a room leaves as
any body does that its last connection has left: off the grid, standing,
and the room is told it went vacant.

Unchanged: an account is refused a body that is not its own while another
account is in it; an archived sleeve is refused whoever is in it; nobody is
put out of a sleeve whose lock refuses its own account.

Not covered:

- When the other account was the first ever to wake in the sleeve (a
  sleeve made on the website, stepped into by staff before its own
  account), it has read the decant scene and the policy card, and the
  sleeve's own account is not shown them again.

A menu, an editor or a pager that staff opened on a player's sleeve and
left by closing their window is closed as their connection leaves ("When
the last connection leaves", in Puppet lifecycle messages).

### Several living sleeves (#4005)

An account may hold one living sleeve. Staff are exempt from the limit,
and staff can give a player's account a second by hand (unarchive one, or
make one). No list of them is shown at a login or at the end of a menu;
the list is what `ooc` shows, and Manage Sleeves on the website.

Owner, 2026-12-31, asked whether to build a small menu that wakes a player
who is out of character: "I don't think a new menu makes sense. The game
design should be setup in such a fashion where ic/ooc isn't ever required
to be entered. Mind you, this would be subject to change." Then shown four
cases with a recommendation for each. The third: an account with two
living sleeves logs in, is shown a list of them and picks with
`ic <name>`; recommended, that the game wakes it in the sleeve it played
last. His answer to the four: "Your recommmendation is fine but situation
3 should never occur, no?" Answered: for a player it should not (two
decants at once no longer make two sleeves, #4002); this is for when
staff's hand causes it, and for staff accounts.

**A login** wakes the account in the sleeve of its own that it played
last (`Account.sleeve_to_wake`). That is `db.sleeve_played_last`, which
`Account.puppet_object` writes when the account wakes in one of its own
sleeves, and at no other time. Evennia's own note, `db._last_puppet`, is
not used for this: Evennia also writes it when an account's first
character is made, when stock `ic` is refused, and for any body staff step
into.

- When there is no note, or the sleeve it names is not among the living
  (it died, or was removed), the newest is woken. Not put to the owner.
  An account that had several living sleeves before this was built has no
  note until it next wakes in one.
- A dying sleeve counts as living until its death is recorded, as it does
  for an account with one sleeve: if it was played last, the login wakes
  the account in it.
- If another account is in the chosen sleeve, it is put out and the
  sleeve's own account wakes in it ("A sleeve goes back to its own
  account").
- A login waits for a sleeve the website is still building
  (`Account._wake_or_decant` runs under the account's decant lock,
  #4006).

**The end of a character menu** that finds the account has its sleeve
already (`already_decanted`) wakes it in the newest living sleeve
(`Account.newest_sleeve`): the one that was decanted, on the website while
the menu sat open or by the step that has just failed. It says "A sleeve
has already been decanted for you: NAME." of that one. It is not the
sleeve played last: staff who respawn while another of their sleeves was
played last would be told that other sleeve had been decanted for them.
Once woken there, the new sleeve is the one played last. Not put to the
owner.

The website wakes nobody, so its answer for an account with several is
unchanged: "You already have living sleeves."
(`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Submitting).

### One menu, every connection (#3988)

An account may be connected several times over (`MULTISESSION_MODE = 1`:
two telnet clients, two tabs of the web client, one of each), and its
connections share one character. They share its character menu the same
way: each is shown every screen, any of them may answer, and at the end
each of them wakes in the sleeve.

Owner, 2026-12-31, shown two cases. Two windows on one character that
dies, where the first window got the death notice and the respawn menu
and the other was disconnected and told to reconnect, with the
recommendation that both stay connected, both show the death notice and
the menu, an answer typed in either shows in both, and both wake in the
new sleeve. And a second window that logs in while the first is at the
character menu, where it was told "You're already decanting a sleeve in
another session. Finish there, or disconnect it and reconnect here.",
with the recommendation that it shows the menu at the same step, as a
mirror, and that the line is no longer used. To both: "You may."

- **Every screen goes to every connection** (`CharCreateEvMenu.msg`).
  Stock EvMenu answers one connection, the one that typed last. A screen
  is laid out once, for that connection's width (`node_formatter`), and
  sent as it is to the others.
- **A connection that logs in beside one at the menu** is shown the step
  the menu is at, and only that connection: the others have the screen
  (`show_the_step_to`, called by `at_post_login`). The menu is not turned
  to a later archive there (#3982): the others are still looking at the
  screen it shows, and the first line typed turns it for all of them.
- **A death takes every connection out of the body** before the body is
  archived (`_transition_character_to_death`), so `archive_character`
  finds nobody in it to disconnect. The death notice and the respawn
  menu go to the account, so to each of them.
- **The end of the menu wakes every connection that is at it**
  (`_wake_in`): the one that answered first, then every other connection
  of the account that is in no body. See §2.

This replaces an earlier answer. Owner, 2026-11-29 (#3958), shown a
player with two connections whose new body could wake in the window they
were not typing in, with the recommendation that it wakes in the window
they typed in: "You may." That window still wakes, and first; the rule
that the other stays out of character is the part that went.

What follows from the rule, none of it put to the owner:

- **A death while a menu is already open.** One connection sat at a menu
  while another played the sleeve (see "A menu left open while the
  sleeve is made elsewhere"). The open menu becomes the respawn menu for
  the body that died, from the start, as it does for any sleeve archived
  since it opened (`start_the_respawn_menu_after_a_death`); nothing is
  said about a change, since the death notice has just said it. A new
  menu would close the open one, and closing a menu on an account with
  no living sleeve disconnects the connection that was using it
  (Abandonment, §2). A menu that does not turn is replaced as before: a
  staff account's own menu when a body that belongs to another account
  dies under it. If that staff account has no living sleeve of its own,
  the connection that was using the menu is disconnected as before
  ("Sleeve decantation incomplete. Please reconnect to try again."). So
  a death can still cut a connection off there.
- **A connection that is in another body** (staff, who may hold two
  living sleeves) is left in that body, at a death and at the end of the
  menu. It is not left out of the menu, which sits on the account: until
  the menu ends, that connection reads its screens and its lines are
  answered by it. If it types the last answer it wakes in the new
  sleeve, as the connection that typed always did, and leaves the other
  body.
- **A connection that does not wake.** The others follow the one that
  typed: a failure in waking it is raised before any of them is tried.
  It ends the menu as any failure after the sleeve is made does ("When
  the last step fails"): the error is shown and the closing step tries
  once more, skipping a connection that is in the sleeve by then, and
  wakes the rest if that works. If the closing step's own try fails,
  "Reconnect to wake in it." is said to each connection that is not in
  the sleeve, and to no other. A refusal Evennia makes by message is
  said once and nobody is woken. If one of the others fails to wake, the
  decant is not reported as failed, and the failure is noted for staff.
  That connection is then one of two things. Not in the sleeve: it is
  told "Reconnect to wake in it." (#4004). A login wakes an account in
  its living sleeve, and with several (staff) in the one played last,
  which is this sleeve once the connection that typed has woken in it
  ("Several living sleeves"); if whatever failed the waking lasts, the
  login fails the same way. Or in the sleeve, possibly without its look
  at the room (when the hook after the waking failed): it is told
  nothing. By then it has read the decant's banner and, as a rule,
  Evennia's "Sharing NAME with another of your sessions.", which Evennia
  sends before the steps that can fail; the connections in the sleeve
  have read "NAME is now shared from another of your sessions." for it.
  Owner, 2026-12-31, shown four cases with a recommendation for each; the
  fourth was a second window that fails to wake at the end of the menu
  and is told nothing, recommended to be told to reconnect. His answer to
  the four: "Your recommmendation is fine but situation 3 should never
  occur, no?" (Situation 3 was an account with two living sleeves.)
  Not covered: the line is said again to a connection that fails again
  when a later step of the same decant fails and the closing step
  retries; and a connection Evennia refuses by message, with nothing
  raised, is told nothing more. No ordinary cause of any of these is
  known.
- **How the second connection wakes.** It joins the first the way a
  second login joins a character in play (§5, "A connection that
  joins"): Evennia tells the one that joins "Sharing NAME with another
  of your sessions." and the one already there "NAME is now shared from
  another of your sessions.", and the one that joins is shown the room.
  The card line `at_post_puppet` sends on a first waking goes to the
  first connection to wake, the one that typed; the envelope block,
  which every connection reads, carries the same line.
- **The "another session" line has one use left**: a menu with nothing
  to show, one whose first step failed. A connection that logs in to
  that is told the line, alone or not, as before.

### A menu left open while the sleeve is made elsewhere (#3986)

A login opens a character menu only for an account with no living sleeve.
The website can make that sleeve while the menu sits open: in a window left
sitting, or on an account whose connection dropped (nothing closes the
character menu then). From that moment no step of the menu has anything
left to ask
(`_has_its_sleeve_already`, above), and the menu is ended by
`already_decanted` whichever step is on show
(`ended_because_the_sleeve_exists`).

Owner, 2026-12-30, shown a player who leaves the character menu open,
makes their sleeve on the website, then logs back in, with the
recommendation that the menu notices on the first line typed, says the
existing "A sleeve has already been decanted for you" line, and closes:
"Verify the issue and then fix if necessary."

It is asked in two places:

- **A line typed** (`CharCreateEvMenu.parse_input`, which all input to the
  menu passes through). The line is not taken as an answer to the step on
  show: no name is kept and no card is picked. The connection that typed
  is woken in the sleeve, and so is any other that is in no body (#3988).
- **Logging in alone** (`Account.at_post_login`). With the menu still
  attached, the login would put the player in the sleeve while the menu
  went on taking every line they typed that was not an exit. The menu is
  ended at the login, before anything is typed, with the same line; with
  several living sleeves they are woken in the newest. Not put to
  the owner: he was shown the first line typed, and this is earlier.

With another connection on the account at the login, the menu is left
alone (it may be in use there) and the login goes on as usual. The first
line typed into the menu from either connection ends it. A connection that
is already in the sleeve is not woken a second time; when the line comes
from that one, the connection left at the menu is woken beside it (#3988).
Both read the line, which goes to the account.

Not touched: a staff account that is owed a respawn while it holds another
living sleeve still has a decant to make, so its menu stays open, at a
line typed and at a login alike.

The respawn pick and the steps that decant (`respawn_finalize_template`,
`respawn_flash_clone`, `first_char_finalize`) still ask for themselves:
the website runs on its own thread, and a sleeve can be made between a
line typed and the step it leads to.

If the closing step fails with a `KeyError`, which EvMenu reports before
carrying on with the menu still open, the menu was not ended: the login
goes on as usual, and a line typed is passed on to the step on show,
which may find the menu's notes already cleared by the closing step. Any
other error in the closing step is raised, as it is from any step.
Nothing in the closing step is known to raise either.

Not covered:

- **The website half-way through making the sleeve.** It runs on its own
  thread, and the sleeve is on the account before the page has finished
  with it (`create_character_from_template`; `form_valid` for a first
  character). A line typed into the menu, the respawn pick, a login and
  every waking now wait for the page (#4006: each runs under the account's
  decant lock, which the page holds for the whole of a submit;
  `WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Edge cases, 4). What is left:
  - the wait has an end. A door whose wait ran out goes on without the
    lock and can wake the player in the sleeve early, as before: the page
    then takes the sleeve off the grid with the player in it, or removes
    it if its build fails, with the pointer to the dead sleeve already
    cleared.

  A page that fails after the body is made is meant to leave a finished
  sleeve or none (#4014): the first-character form removes a body it
  could not finish, and a respawn card whose sleeve was made ends with
  that sleeve, doing again what it does after a build. Where that can
  still fall short (a step that fails twice, a body that cannot be
  removed) is listed in `WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`,
  Submitting, "When a submit fails".

  When the page is making a template sleeve for a respawn, the dead
  body's policy record is forfeited all the same: the page reads which
  body died before it makes the sleeve
  (`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Submitting).
- **A sleeve that is dying** counts as living until its death completes.
  With one connection at the menu and another in the sleeve when it is
  killed, a line typed at the menu in that window wakes that connection
  in the dying body. When the death completes, every connection in the
  body is taken out of it and each is shown the respawn menu (#3988). The
  website answers a dying sleeve with its own line (`MSG_SLEEVE_DYING`),
  so the two doors differ here.

### A menu left open while a later sleeve is archived (#3982)

A menu is opened for one body (none, for a first character) and notes it,
with the time it opened (`_set_menu_context`). Nothing closes the
character menu when its connection drops, and the website is a second
door. So an account can
pick a sleeve on the website and have that sleeve archived in turn while a
menu sits open. The ordinary way is to shelve it on the website. A death is
far rarer: a sleeve with nobody in it is off the grid and cannot be
attacked, and a death that completes with its player in the body turns
the open menu in the death step itself (see "One menu, every
connection").

An archive names itself on the account that owns the sleeve
(`last_character`) and dates itself (`archived_date`). The open menu is
behind when that pointer names an archived sleeve that is not the menu's
own and was archived after the menu opened
(`_archived_since_the_menu_opened`; it never changes the pointer). An
account that
already has its living sleeve and no decant left to make is left out of
this: its menu is ended (see "A menu left open while the sleeve is made
elsewhere", which is asked first).

A menu that is behind becomes the respawn menu for that sleeve, from the
start: new cards, that body's flash clone line or its refusal, and nothing
typed so far kept. The flash clone it offers and the policy a new sleeve
forfeits are then that body's.

It is asked in two places:

- **Reconnecting alone** (`show_menu_again`, called by `at_post_login`):
  the menu is shown for that sleeve and no message is given. Owner,
  2026-12-26, shown a player whose sleeve dies while they are connected,
  whose connection drops before they choose, who picks a new sleeve on the
  website, and whose new sleeve dies before they come back and reconnect,
  with the recommendation that when the open menu belongs to an earlier
  death it is closed and a fresh one opened for the body that just died:
  "You may."
- **A line typed** (`CharCreateEvMenu.parse_input`, which all input to
  the menu passes through). In a window that was left sitting the old
  screen is still up, so the line was chosen from it. It is not taken,
  whatever it was. Every connection on the account is shown the choice
  for that sleeve, as it is shown every screen of the menu (#3988), with
  "Your sleeve records changed while this menu was open. These are your
  choices now." above it: none of them is left looking at a choice it
  can no longer make. The line and the choice are one message, laid out
  for the connection that typed; a reconnect before anything is chosen
  shows that screen again as it was, line included. Not put to the
  owner, neither the case nor the line.

What follows from the rule, none of it put to the owner:

- **A first-character menu** left open while a first character made on the
  website lived and was archived becomes the respawn menu in the same two
  ways.
- **Staff, who may hold several sleeves,** and shelve another living
  sleeve while a death's menu is open: the menu turns to the shelved
  sleeve, which is never cloned, so the dead body's clone is no longer
  offered in that menu. The website's Decant Sleeve page answers that
  state the same way.
- **What does not turn a menu:** an empty pointer; a pointer to a sleeve
  that is not archived; a sleeve archived before the menu opened (so the
  menu a staff account is given for another account's body is not turned
  by an older death of its own). The menu carries on as it was opened and
  the pointer is left alone.

Not covered: an archive that is half-way when the question is asked, by
a line typed or by a reconnect (the website's shelve runs on its own
thread). Of what `archive_character` writes, three things matter here, in
this order: `last_character`, the flag that marks the sleeve archived,
`archived_date`.

- Between the first and the second the sleeve still reads as living. A
  load of the Decant Sleeve page then clears the pointer
  (`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`, Submitting and Edge cases,
  4), and the menu carries on as it was opened. A line typed into the
  menu, or a lone login with the menu still attached, is answered by
  `already_decanted`, which clears the pointer too and wakes the player
  in the sleeve that is being shelved (staff with several living sleeves
  are woken in the newest of them, #4005). An account that the shelve then leaves with no
  living sleeve has an empty pointer until its next login in the game,
  which restores it from the archived sleeves (`at_post_login`); until
  then the website offers it the first-character form.
- Between the second and the third the sleeve is owed for but has no date
  yet. A reconnect then shows the menu as it stood. A line typed then is
  acted on as the menu stood, and if it is the line that decants (`y` at
  the confirmation, or a `4` that is accepted), the fault this section is
  about happens.
- A menu that turns notes the time it turned. A second archive dated in
  the instant between the question and that note reads as older than the
  menu, and the menu does not turn to it. It takes two archives at once,
  so staff.

If the choice for the later sleeve is not built (its node fails), nothing
is said about a change, a line typed is still not taken, the menu's notes
are put back as they were, and the menu still reads as behind. On a
reconnect the old screen is not shown in its place.

The menu object is the same one throughout. In a window left sitting,
starting a new menu would close the open one, and the `cmd_on_exit`
callback would disconnect that window (Abandonment, §2); the reconnect
uses the same code. To the player it is a fresh menu.

## 2 · Finalize ordering — move BEFORE puppet

All three telnet finalize paths (first character, template respawn, flash
clone) do, in order:

1. `char.move_to(spawn, quiet=True)` — **before puppeting**. Pre-puppet
   the character has no session, so nothing renders; the player never sees
   the Limbo staging area (boilerplate desc, archived sleeves).
2. Send the framed decant block to the **account** (`caller.msg`).
3. `_wake_in(...)` last — the puppet-look of the spawn room lands after
   the narrative (#1572). The sleeve wakes first on the connection that
   answered the menu (`_menu_session`): with two connections on the
   account, the one the player typed in, not the account's first (#3958).
   Then it wakes on every other connection of the account that is in no
   body (#3988; see "One menu, every connection"). `already_decanted`
   wakes them the same way. Every connection reads the decant block,
   which goes to the account.

**Abandonment:** the menu's `cmd_on_exit` callback disconnects only the
session that was actually running the abandoned menu, and only while that
session is still alive (`menu._session`). Kicking the account's *current*
session instead locks every reconnect out until a reload (#1574). Any
`cmd_on_exit` that disconnects must make the same check.

## 3 · Messaging conventions (owner-locked)

- **Standard frame.** Post-menu narrative blocks wear the menus' own
  furniture: a 66-underscore rule, the box banner, body, closing rule —
  sent as **one message** so blank lines survive intact and the block
  lands atomically. The room description always arrives *outside* the
  frame: the protocol ends, the world begins.
- **Terminal-informed wrap.** Prose paragraphs are **single unwrapped
  lines** — the client wraps to its own width, exactly like room
  descriptions. Never hand-wrap narrative at ~64 columns. Fixed layout is
  reserved for banners, rules, and label print.
- **TST dates, never real-world.** Every displayed year/date derives from
  `world/gametime.py` (Terran Standard Time = real year + 1200; e.g.
  `DECANTED: 04 AUG 3226`, `YEAR: 3226`). No hardcoded years — everything
  ticks with the clock. The functions differ by display: `YEAR:` on the
  connection screen reads `gametime.tst_now()`, while `DECANTED` reads
  `gametime.colony_now()` in all three telnet finalize nodes (#1581). Same
  TST calendar, but colony-local at a fixed UTC-8 (`COLONY_UTC_OFFSET` in
  `world/gametime.py`), so the two can name different dates for eight
  hours of every day.
- **Informing, not telling.** The world reports; the narrator does not
  assert. State arrives through labels, consoles, and readouts ("Memory
  integrity: PARTIAL", "a console ticks through your vitals and finds
  nothing to flag") — never "You are real." The envelope label is the
  canonical example: name, numeral, date, prior termination, death count
  — all fiction-legible facts, zero meta.
- **Branding.** The sleeve envelope is a **THAWN-HARRISON SINGLE-USE
  SLEEVE ENVELOPE** (`BIOSTATIC · FRAGILE · DO NOT CONSUME NUTRIGEL`).
  Imagery homages its inspirations; all print text and marks are ours
  (world rule: everything branded, nothing lifted). The respawn menu's
  banner (`respawn_welcome`) prints
  `VECTOR INDUSTRIES - MEDICAL RECONSTRUCTION DIVISION`, the only use of
  that brand (whether it is canon is not decided — see Not decided).

## 4 · The envelope as record

The yellow print does the informing:

```
    THAWN-HARRISON SINGLE-USE SLEEVE ENVELOPE
    CONTENTS: <NAME> <NUMERAL>
    MANIFEST: <RANK, DEPT — HULL>   (first character only)
    DECANTED: <DD MON YYYY, TST>
    PRIOR TERMINATION: <CAUSE>      (flash clone only)
    DEATH COUNT: <N>                (flash clone only)
    SLEEVE POLICY: <NONE ON FILE · POLICY TERMINAL IN LOBBY | ON FILE | STANDING>
    BIOSTATIC · FRAGILE · DO NOT CONSUME NUTRIGEL
```

- **`CONTENTS`** is the diegetic name reveal — the sleeve numbering
  fiction doing its own worldbuilding.
- **`MANIFEST`** (#2139, *Designation P1: the manifest*) is printed by
  `commands/charcreate.py::first_char_finalize` via `_manifest_stamp` →
  `world.manifest.designation_line`, e.g.
  `CHIEF, LIFE SYSTEMS — SBL-0117 HALCYON DAYS`, or `NO RECORD` for anyone
  the manifest never listed — "which is its own kind of record", as that
  function's docstring puts it. It is the purest case of the "informing,
  not telling" rule: a chart that never stood up, still knowing your
  berth. It prints on the **first-character** envelope only. All four
  creation doors *stamp* a designation with `ensure_manifest` (#3033): the
  telnet first character, both respawn doors
  (`create_character_from_template`, and `create_flash_clone`, which
  inherits it via `ensure_manifest(char, inherit_from=old_character)`), and
  the website (which stamps a designation but sends no envelope to print
  it). Neither respawn label prints it (`respawn_finalize_template`,
  `respawn_flash_clone`).
- **`DECANTED`** reads `gametime.colony_now()` (§3).
- **`PRIOR TERMINATION`** reads `old_char.db.death_cause`, which the death
  flow mirrors onto the character at corpse construction (#1582). If it is
  still empty when the body is archived, it is filled from the medical
  state's cause, or `unknown`; the envelope prints `UNKNOWN` when it is
  empty.
- **`SLEEVE POLICY`** (#3667, 2026-09-25; `world.insurance.envelope_line`)
  tells the player where they stand before it matters: every body starts
  uninsured and an uninsured death is permanent. The web door sends no
  envelope, so the same line is also read off a card in the pod lid at the
  first puppet (§5), which every creation door reaches.

## 5 · Puppet lifecycle messages

`typeclasses/characters.py` overrides both puppet hooks; **no stock
Evennia meta lines** ("You become X.", "X has entered/left the game.")
reach players. All room broadcasts go through
`world.identity_utils.msg_room_identity` (per-observer recognition;
capitalization only at genuine sentence starts, #1588).

| Event | Player sees | Room sees |
|-------|-------------|-----------|
| First puppet ever | framed decant block, then the room (telnet doors only today — see below), then "A card is taped inside the pod lid: SLEEVE POLICY: …" (every door, #3667); on the telnet first-character door, then "Type help for a list of commands." | the tech scene: pod cracked, envelope unzipped, body peeled from the nutrigel (one-shot `db.decant_announce_pending`, set at every creation point incl. web) |
| Later logins (nobody of the account in the sleeve yet) | the room | "{Actor} stirs as consciousness returns." Nothing, when the account takes the sleeve from another account that is in it ("A sleeve goes back to its own account"). |
| Logout | — | "{Actor} goes still, eyes emptying to static; the vacant sleeve is quietly gone." (stow-away behavior preserved: `prelogout_location`, body off-grid) |

**When the last connection leaves** a sleeve, whatever is open on it is
closed (#4020; `close_what_is_open_on` in typeclasses/accounts.py, from
`Character.at_post_unpuppet`): a menu, an editor, a pager, and a question
that waits for one line. Evennia keeps each on the body, with a command
set that takes the lines typed there, and closes none of them when the
connection goes. The game's own commands open the first three on the
character: `describe`, `operate` and the mixing at a bar (menus), `bug` (a
menu, then an editor), a long `help` (a pager). One left open stayed on
the body until the Server next restarted and took the first line of
whoever woke in it next. Owner, 2027-01-01, shown three cases, each with
what happened then and a recommendation: staff step into a player's
character, open `describe`, and close their window without leaving the
menu (the player's first line was taken by it; recommended, closed when
the connection leaves); a player's own connection drops in the middle of
`describe` (still open at their next login, though nothing on screen said
so; recommended, closed when they leave, and nothing they entered is
lost, because each part is saved as it is typed); a player's connection
drops while they are typing a `bug` report (still open at their next
login with what they typed; recommended, closed when they leave, and the
unfinished text is lost, as it is at a restart). Told that the third is
the one with a real cost, and asked "Shall I make the game close whatever
is open on a character when its last connection leaves?": "Makes sense."

A menu and an editor are each closed as its own way out closes it: a
menu runs what it runs on exit, and an editor is left without saving, so
a report half typed into `bug` is not filed, also when the editor was
left at its question whether to save. A pager and a question are taken
off the body and nothing more. What a closing would say
reaches nobody: the connection is already out of the body. While another
window of the account is still in the sleeve, what is open stays open.
The hook is the same however the last connection leaves: a window that
closes or drops, staff's `ooc`, staff stepping into another body, a
death, a shutdown.

Two things follow that were not among the cases, and only staff meet
them. A question that waits for one line is dropped unanswered; on a
body only stock staff commands ask one (`destroy` before it destroys;
`py` alone, a console that takes every line as code). And an editor that
stock `desc/edit`, `py/edit` or `sethelp/edit` opened is closed too,
with its text: those are kept across a reload of the Server, so a
dropped connection now loses what a reload would have kept.

**A connection that joins** a sleeve its account is already in (a second
window: by logging in, by staff's `ic` from out of character, or as the other
windows wake at the end of the character menu) is shown the room, and that
is all (#3996). The sleeve was awake: the connections already in it are not
shown the room again, and the room is told nothing. Owner, 2026-12-31, shown a second window joining a
character that is already awake, where the window already in it was shown
the room a second time and the room read the stir line again, with the
recommendation that only the joining window is shown the room and nobody
else in the room is told anything: "You may." Evennia's own two lines
("Sharing NAME with another of your sessions." to the one that joins,
"NAME is now shared from another of your sessions." to the others) are
left as they are. A window that leaves while another stays: stock `quit`
tells it how many are still connected ("Quitting. One session is still
connected."), a window that is closed or drops is told nothing, and in both
cases the others and the room are told nothing, as before.

Two things follow from how the hook tells a join, neither put to the
owner. A sleeve whose decant has not been played yet is not joined
quietly: if its first waking failed part-way, the next connection gets the
whole waking, scene and card. And the connection that joins is taken to be
the last on the body's list, as Evennia documents; after an unclean stop of
the Server that list can carry old entries in another order, and the room
may be shown to another of the account's windows (`look` shows it).

A hidden character stays hidden across login and logout: the decant, stir
and logout lines reach only observers who can perceive them (#3037).
Logout also stands the body up and frees any seat before it leaves the
grid (#2579).

**The web door sends no framed block.** The table's row is left as
intent, not narrowed to telnet. The envelope exists in exactly
three places, all telnet EvMenu finalize nodes in `commands/charcreate.py`:
`respawn_finalize_template` (template respawn), `respawn_flash_clone`
(flash clone) and `first_char_finalize` (first character). Both web doors
end in a Django `messages.success(...)` and a redirect
(`web/website/views/characters.py`: both branches of
`CharacterCreateView.handle_respawn_submission`, and
`CharacterCreateView.form_valid`), and nothing replays the envelope at that
character's first puppet (`at_post_puppet` sends `at_look`, the room scene
and the pod-lid `SLEEVE POLICY` card — nothing else). So a web player's
first puppet is the room plus that one card, and a web-respawned player
never sees their own `PRIOR TERMINATION` or `DEATH COUNT` — the §4 morgue
tag, unread. This is held as an open gap for an owner call, not as correct
behavior: the last time this table and the web door disagreed, the code
was the defect and was fixed (#2449, which added
`decant_announce_pending` to the web path on the strength of this table's "set at every creation point incl. web"; its test file,
`world/tests/test_web_sleeves_are_not_second_class.py`, opens on "two doors
onto the same act, and only one of them carries the act's obligations").

The **room** column holds on every path: `decant_announce_pending` is set
at all four creation points (`create_character_from_template`,
`create_flash_clone` and `first_char_finalize` in
`commands/charcreate.py`, and `CharacterCreateView.form_valid` in
`web/website/views/characters.py`). The other known divergence on the web
door — hair is neither asked for nor set, leaving every web sleeve bald in
its sdesc — is recorded in
[`WEB_CHARACTER_CREATION_ALIGNMENT.md`](WEB_CHARACTER_CREATION_ALIGNMENT.md)
§Notes (2026-09-11, #2449).

The logout stow-away is slated to become in-world sleeping persistence
eventually — see
[`proposals/SLEEPING_SLEEVES_SPEC.md`](proposals/SLEEPING_SLEEVES_SPEC.md).

## 6 · Testing

End-to-end verification runs a raw-socket telnet probe **inside the game
container** (port 23; strip IAC negotiation; email-keyed accounts;
create-then-connect). Walk the full menu, capture every screen, assert on
the finale (no "Limbo", no stock meta lines, banner before room).
Throwaway accounts/characters are deleted afterward via the external
shell, followed by a reload so the server drops its cached copies
(idmapper): `@reload` from a logged-in developer character, asked for when
it is due (`AGENTS.md`, "Reload from inside the game"). The probe scripts
live in session scratch space, not the repo — they are ten lines of socket
code and this spec is their documentation.

## Not decided

All open on #3320 unless noted.

- **Respawn banner brand.** `respawn_welcome` prints
  `VECTOR INDUSTRIES - MEDICAL RECONSTRUCTION DIVISION`: is that canon, or
  should it read Thawn-Harrison?
- **`MANIFEST` on respawn labels.** Both respawn doors stamp a designation
  but neither label prints it: should the respawn labels print it?
- **Web envelope.** Should a web sleeve get the framed envelope at its
  first puppet, or does the "First puppet ever" row cover telnet only?
- **Web hair.** Web sleeves are neither asked for nor given hair; an open
  owner call recorded in
  [`WEB_CHARACTER_CREATION_ALIGNMENT.md`](WEB_CHARACTER_CREATION_ALIGNMENT.md)
  §Notes (2026-09-11, #2449), not on #3320.
- **Testing method.** Is the raw-socket telnet probe (§6) still the
  end-to-end method?
- **Narrator lines at respawn.** The closing lines of the template and
  flash-clone respawns state the player's condition ("they're yours
  now", "at least you're still you"). Does "Informing, not telling"
  (§3) cover interior flavour like this, so the lines are cut or recast
  as a readout, or only meta assertions such as "You are real", so they
  stay? Not on #3320.

## Related

- [`WEB_CHARACTER_CREATION_ALIGNMENT.md`](WEB_CHARACTER_CREATION_ALIGNMENT.md)
  (web/telnet data parity)
- [`EVMENU_PATTERNS_SPEC.md`](EVMENU_PATTERNS_SPEC.md) (menu mechanics)
- [`TIME_SYSTEM_SPEC.md`](TIME_SYSTEM_SPEC.md) (the clock)
- [`IDENTITY_RECOGNITION_SPEC.md`](IDENTITY_RECOGNITION_SPEC.md)
  (per-observer rendering)
- [`proposals/DEATH_AND_SLEEVE_LIFECYCLE_SPEC.md`](proposals/DEATH_AND_SLEEVE_LIFECYCLE_SPEC.md)
  (what happens at the other end)
- [`SLEEVE_INSURANCE_SPEC.md`](SLEEVE_INSURANCE_SPEC.md) (the
  `SLEEVE POLICY` line and the flash-clone gate)
- [`WEB_RESPAWN_CHARACTER_CREATION_SPEC.md`](WEB_RESPAWN_CHARACTER_CREATION_SPEC.md)
  (the web respawn door)
- [`proposals/SLEEPING_SLEEVES_SPEC.md`](proposals/SLEEPING_SLEEVES_SPEC.md)
  (sleeping persistence for the logout stow-away)
