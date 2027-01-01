# Web-Based Respawn Character Creation Specification

## Overview

The website's "Decant Sleeve" page gives a player the same respawn choice the telnet decant menu gives: three rolled templates and, when the dead body is insured, a flash clone. With no sleeve to respawn from, the same page is the first-character form with manual GRIM allocation. The page is `CharacterCreateView` in `web/website/views/characters.py`; it reuses the telnet code in `commands/charcreate.py` (`generate_random_template`, `create_character_from_template`, `create_flash_clone`). Sleeve policies and the flash-clone gate are specified in `specs/SLEEVE_INSURANCE_SPEC.md`.

## The two doors

**Telnet** (`commands/charcreate.py`):
- **First character**: custom stat allocation, 300 points across GRIM.
- **Respawn**: an EvMenu with 3 random templates and the flash clone option (or its refusal, #3667).
- **Confirm**: the confirm node (`respawn_confirm_template`) shows the template's rolled sex and offers only decant / back (#3358, owner ruling A).

**Web** (`web/website/views/characters.py`):
- **Respawn**: when `account.respawn_candidate()` returns an archived sleeve, the page shows three rolled templates and the flash clone card (or its refusal, #3667).
- **First character**: otherwise `CharacterCreateView.get` checks the active-sleeve limit, then shows the manual GRIM form.

## The Decant Sleeve page (GET)

`CharacterCreateView.get` chooses the flow by asking `account.respawn_candidate() is not None`.

- `Account.respawn_candidate` (typeclasses/accounts.py) returns `last_character` only when that sleeve is ARCHIVED. When the attribute points at a living or a deleted sleeve it clears the attribute and returns None (#2615). Both doors use it, so they agree about what is respawnable.
- **Respawn branch** (`show_respawn_interface`):
  - rolls 3 templates with `generate_random_template()` on every load of the page, and keeps what that load showed in the Django session under an id of its own (`respawn_rolls`): its three cards, and which dead sleeve its flash clone card names. The form's address carries the id back (`action="?roll=<id>"`). It is in the address and not in a hidden field because a browser may put a field's old value back when a page is reloaded. What the most recent `RESPAWN_ROLLS_KEPT` loads showed is kept; an older load's is dropped. The session is one row that each request reads and writes back whole, so two requests at the same instant can lose a load; its form is then told the session expired, and no wrong sleeve is made;
  - passes the templates, the old character, `flash_clone_name` and `flash_clone_refusal` to `web/templates/website/character_respawn_create.html`;
  - heads the page "Your previous sleeve has been archived. Select a new sleeve to decant into.";
  - shows one card per template: name, its rolled sex, and numeric GRIM;
  - shows the flash clone card: the name the clone wakes as (with its generation numeral), the old body's sex and GRIM. When the clone is refused, the refusal text replaces the card (see Flash clone);
  - has no sex selection (#3358, ruling A). The only controls are the `sleeve_choice` radios and the Decant Sleeve button.

**The card picked is the sleeve made (#3965).** With the page open twice in one browser, each tab's cards stay its own: picking a card in the first tab makes the sleeve on that card, not the one at the same position in the newer roll. The flash clone card is held to the same thing: it clones the dead sleeve it named, and after another death an old page's clone card is told the session expired. Owner, 2026-12-23, shown that case with the recommendation "the body made is the one on the card you picked, in whichever tab. Nothing else changes; reloading still rolls new cards as it does now": "Reasonable but this is a bit of an exploit. I can keep spawning cards until I find one I like, but currently, this is meaningless." Read as a yes to the fix; what he says about re-rolling is a remark, and is listed under Not decided.

- **First-character branch**: after the max-character check, the view falls through to the standard form (`super().get(...)`): manual stat allocation, unchanged.

The respawn page is styled to the game's dark dissolution/body-horror aesthetic and works at phone width.

## Templates (`generate_random_template`)

A template is a dict:

```python
{
    'first_name': str,
    'last_name': str,
    'name': str,            # "First Last", for display
    'sex': 'male' | 'female' | 'ambiguous',
    'grit': int,
    'resonance': int,
    'intellect': int,
    'motorics': int,
    'height': str,
    'build': str,
    'hair_color': str | None,
    'hair_style': str | None
}
```

- The sex is rolled first; the first name is drawn from the name bank keyed to that roll. The name is drawn again while somebody already has it (`draw_free_name`).
- GRIM: three stats get 25-100 points each, the fourth gets the rest of 300 (max 150); then the four are shuffled.
- Both hair keys are None about 15% of the time (bald).

## Flash clone

### When it is offered (#3667, sleeve insurance Slice C)

Both doors offer the flash clone only when `world.insurance.flash_clone_refusal(old_body)` is None: the body was archived with reason `death` and holds its own sleeve policy (bought alive at the Thawn-Harrison lobby terminal). Otherwise the card gives way to the refusal text. A POST that reaches `create_flash_clone` anyway gets `PolicyRefused`, which the view shows as a message. A shelved body (web archive, reason `manual`) is never cloned back. See `specs/SLEEVE_INSURANCE_SPEC.md`.

### What a clone inherits

> **Owner ruling 2026-09-14:** a flash clone inherits GRIM, appearance, sex and imprint -- **not augments**. Chrome stays on the corpse; the clone's medical state is rebuilt from the species table (`create_flash_clone`). You come back a flesh bag.

`create_flash_clone(account, old_character)`:
- Inherits: GRIM stats, appearance (desc, longdesc), sex, skintone, species (the medical state is rebuilt when it differs from the new body's), `sleeve_uid`, height, build, hair colour and style, sdesc keyword, the imprint (who they knew at the last backup, `world.imprint.restore`), `death_count`, `stack_id` and the manifest designation (`ensure_manifest(..., inherit_from=old_character)`).
- Records the old body in `previous_clone_dbref`.
- Does not inherit augments (ruling above).
- Names the clone with `build_name_from_death_count()` (generation numerals, below). `death_count` is not incremented here; archival already did it.
- Leaves the archived body in `account.characters` (see the comment in `create_flash_clone`); the archived tag keeps it out of the active count.

## Submitting (POST)

The POST carries one field, to an address that names the page load the form came from (`?roll=<id>`):

```python
{'sleeve_choice': 'template_0' | 'template_1' | 'template_2' | 'flash_clone'}
```

No sex is posted. `CharacterCreateView.post` sends any POST carrying `sleeve_choice` to `handle_respawn_submission`.

A POST without `sleeve_choice` is the manual first-character form. That form is for an account that is owed no respawn, so its submit asks `Account.respawn_owed()` before the form is even checked. When a respawn is owed no sleeve is built: the player reads "Session expired. Please try again." and is sent to the create page, which now shows the respawn choice. Without this, a manual form loaded before a respawn became owed (by a death, or by a telnet login that restores `last_character` for an account whose sleeves are all archived) and submitted after it built the next sleeve by hand where the respawn offers rolled cards, and left the respawn recorded as owed beside it; for a staff account with a telnet respawn menu open, that menu then made a second living sleeve. Owner, 2026-12-23 (#3973), shown the staff case: "Fix it." A submit that lands while a death is half archived (`last_character` set, the archived flag not yet) still reads as owed nothing and can be built; 📋 UNBUILT (no issue). The death is recorded on the game's thread, which does not take the lock of Edge cases, 4.

**Has the account its sleeve already?** Asked next, still before the form is checked: whether the account's living sleeves fill its slots (`living_sleeves_at_the_limit` in the view, counted against `MAX_NR_CHARACTERS`). When they do, no body is made and the view's `already_decanted` answers, as it answers a respawn card below: the player lands on Manage Sleeves reading "A sleeve has already been decanted for you: NAME.", or the dying line, or for staff with several "You already have living sleeves." A form with a mistake in it is answered the same way, its mistake not shown. Django checks a form before it calls `form_valid`, and the form's own check of the name finds the account's new sleeve holding it, so asked any later the second of a double click read "That name is already taken." on a form that invites another name. Owner, 2027-01-01 (#4008), shown three cases, each with what it read then and that recommendation (a new player double-clicks Create; a form left open in another tab is sent later with a different name; their character is dying when the form is sent), and asked "Shall I make the first-character form answer these three cases that way?": "Sure." The line for several living sleeves, and the answer to a form with a mistake in it, were not among the cases. `form_valid` asks once more, of a form that has passed its checks, and answers the same way: the lock of Edge cases, 4 is not always held between the two askings. A submit that went on without that lock can still be answered by the form: the same name sent twice reads "That name is already taken." when the first sleeve is made but not yet on the account's list at the first asking, and Evennia's own slot refusal is read when the sleeve is listed after the second.

**Is a respawn still owed?** The page may be old: it was shown while the account was waiting to respawn, and the respawn may have been finished at the other door since. So before either card is acted on, an account that has a living sleeve is asked whether a respawn is owed (`Account.respawn_owed()`) and whether it has a free slot (`check_available_slots()`). With none owed, or no free slot, the view's `already_decanted` answers and no body is made:

- With one living sleeve: the player is sent to Manage Sleeves and reads "A sleeve has already been decanted for you: NAME." (or, when that sleeve is dying, the line under Character limit), the line the telnet menu uses for the same thing (`already_decanted` in commands/charcreate.py). A staff account gets the same answer, although the slot check would let it build a second sleeve. Owner, 2026-12-23 (#3931), shown this case with that recommendation: "Fix is agreeable."
- With several living sleeves (staff): "You already have living sleeves." (or, when one of them is dying, the same line under Character limit, naming it)

`respawn_owed()` only reads. `respawn_candidate()` is not used for this question, because it clears a pointer it finds naming a living sleeve, and `archive_character` sets `last_character` before it sets the archived flag: a request landing between the two would clear the pointer to a death that is still owed. For the same reason `already_decanted` leaves `last_character` alone, where the telnet menu clears it; the menu runs on the game's own thread and a page does not.

An account with no living sleeve is not asked: it has no body, and its card is acted on as below. A staff account that is owed a respawn while it holds another living sleeve still gets it.

Otherwise the view looks up what the named page load showed. A form that names no load (a page from before #3965), or one that is no longer kept (older than the most recent `RESPAWN_ROLLS_KEPT`, or dropped because a submit from this browser session has since made a sleeve or been answered by `already_decanted`), is told "Session expired. Please try again." and sent back to the create page. Then:

- **Template** (`template_0` to `template_2`): the card at that position among the three that page load showed is used: `create_character_from_template` makes the sleeve with the sex the template was rolled with (`template.get('sex', 'ambiguous')`; the default only covers a template dict missing the key). Then `world.insurance.forfeit_policy` deletes the dead body's own sleeve policy, a perpetual one included (#3667). Which body died is read before the sleeve is made: once the sleeve is on the account, a line typed into a telnet menu left open, or a login, ends that menu and clears the pointer (#3986); they wait for the page now (#4006), but not for ever.
- **Flash clone**: `account.respawn_candidate()` is asked; with no sleeve from it the player reads "Flash clone source not found." When that sleeve is not the one this page load's clone card named, the player is told the session expired, as above. Otherwise `create_flash_clone` is called with that sleeve. It spends an ordinary policy and re-issues a perpetual one in the new body's name (`renew_perpetual`). A `PolicyRefused` shows its text and sends the player back to the choice. The view never sets the clone's sex; `create_flash_clone` inherits it.
- **Both**: the new sleeve is taken off the grid (see "Web-created sleeves stay off the grid"), `last_character` is cleared, what every page load showed is dropped from the session, and the player is redirected to Character Management with a success message.

**When a submit fails (#4014).** A submit is meant to leave the account with a finished sleeve or with none. Where it still cannot is said at the end.

- **A respawn card, and no sleeve was made.** A builder failed. Each removes a body it could not finish and then raises what failed; `create_flash_clone` puts the policy back before it does. The player is sent to Character Management and reads "Sleeve decantation failed due to an internal error. Please try again or contact staff." The respawn is still owed.
- **A respawn card, and the sleeve was made.** What failed is a step of the page's after the build: giving up the dead body's policy, taking the sleeve off the grid, the debug line, clearing `last_character`. The page ends as the telnet menu's steps end then, with the sleeve and not back at the choice (`a_later_step_failed`; `NEW_PLAYER_EXPERIENCE_SPEC.md`, "When the last step fails"). What the page does after a build is done again (all but the debug line), each step on its own so that one failing does not stop the next. Each can be done twice. The dead body's policy is given up, on a fresh start (giving up a record that is gone changes nothing). The sleeve is taken off the grid, whether or not it reads as off it: Evennia changes a body's place in memory before it saves it, so after a save that failed the body reads as off the grid while the stored row still has it in the staging room. (The second try mends the row. The staging room's own list of what is in it, which Evennia keeps in memory, still names the body until the Server next restarts.) `last_character` is cleared. The cards are dropped. The player is sent to Character Management and reads "A sleeve has already been decanted for you: NAME.", the line of `already_decanted`, which is true of them; the success line is said last and so is not said. Before #4014 they read the "failed" line above (after the success line, when the step that failed came after it), the sleeve could be left standing in the staging room, and the respawn stayed recorded as owed.
- **The first-character form.** The body is on the account from the moment it is created, and what the page does next is the rest of making it: its stats, sex, height and build, its stack and dates, the manifest, its place off the grid. If a step there fails the body is removed (`discard_unfinished_sleeve`, as the telnet menu's `first_char_finalize` removes its own), and the player is shown the form again and reads "Character creation failed." Before #4014 the request ended in an error page and the body stayed on the account, half set up. Evennia's own `create` can also hand back a body together with errors (it puts the body on the account and then sets its locks and description; when one of those fails it reports the error and returns the body as well): that body is removed too, and the player reads Evennia's error. Once the sleeve is finished, a debug line that cannot be sent does not unmake it.

In each case the failure is written to the log with its traceback, and the page does not show it. The one exception is an error Evennia's `create` reports itself: that text is Evennia's, it names what failed, and the form shows it as it always has. The lines are ones the pages already had. Which line a player reads when the sleeve was made and a later step failed was not put to the owner.

What can still be left:

- **A step that fails at the second try as well** is logged and left as it is: the record on file for a dead body the player started fresh from; the sleeve in the staging room, where its account's next login wakes it; the respawn recorded as owed beside a living sleeve. For a player, a card or a line typed into a menu left open is then answered by `already_decanted`, and a login wakes the sleeve. A staff account, which has a free slot, would be offered the respawn again (Edge cases, 4).
- **A body that cannot be removed** (`discard_unfinished_sleeve` does not raise: it logs, and the failure that was being handled is the one reported). What is left depends on how far the removal got. The body may be off the account's list and still exist, in the staging room, holding its name; the form then answers the same name with "That name is already taken."
- **A body a connection is already in.** When a telnet door's wait for the page ran out (`DECANT_LOCK_WAIT`) and it woke the player in the body before the page failed, or when staff stepped into it in that moment. Removing the body tells that connection its character has been destroyed and leaves it out of character; the player reconnects.

## How a sleeve becomes respawnable

`archive_character()` sets `account.db.last_character = character` and increments `character.death_count`. It finds the owner through `world.ownership.owning_account`, so this holds with no live puppet. A sleeve can be archived by death or from the web; only a death can be flash-cloned (#3667).

## Sex: no selection on either door

Neither door offers a sex choice (#3358, owner ruling A, 2026-09-13). A template sleeve is decanted with the sex `generate_random_template` rolled; a flash clone takes the dead body's sex.

*Overturned intention:* this spec first planned a Male / Female / Ambiguous selector on the respawn page, for templates and flash clones. It was removed from the web page on purpose, because a template rolls its sex first and draws a gendered first name from it, so a selector let the two contradict each other. Ruling A (#3358, 2026-09-13) then removed it from telnet too: no sex selection on either door.

## Generation numerals

- Every sleeve carries a Roman numeral suffix built from `death_count`: the first sleeve renders as `Jorge Jackson I`, the first clone as `Jorge Jackson II`, and so on (issue #50).
- A trailing word is stripped as a generation numeral only when it follows a space, is uppercase, and is exactly the form `int_to_roman` would write (`split_roman_suffix`, `roman_value`, #3359). A name that merely ends in numeral letters is left whole.
- The web Manage Sleeves sort uses the same parser.

## Character limit and superusers

- `at_character_limit` (typeclasses/accounts.py) counts `active_sleeves` (tag-indexed) against `MAX_NR_CHARACTERS`. It drives the "Decant Sleeve" menu item: the item is hidden when the account is at the limit.
- `CharacterCreateView.get` asks first whether the account is waiting to respawn (`respawn_candidate()`) and, if it is, shows the respawn page. Otherwise an account whose living sleeves are at the limit is told so and sent to Manage Sleeves (#3964). That is what a player gets who opens the Decant Sleeve page by a typed address, by the back button, or by reloading it after respawning at the other door. A body that is dying and not yet archived counts as a living sleeve here.
- **While a body is dying** (killed, the death still being recorded: `is_dying` in the view, the test the archive page makes when it is submitted) the player at the limit is not told to archive it, which the archive page would refuse. Opening the page, they read "NAME is dying. Come back in a minute or two to choose your next sleeve." The same line is given where a submit on this page would otherwise tell them they already have their sleeve: `already_decanted` (see Submitting), which answers the manual form and a respawn card, and names the dying sleeve in place of its usual lines. Submitted for a dying body, the archive page says "NAME is dying and can't be archived. The death will be recorded on its own in a minute or two." A flash clone picked before the death has finished recording is refused with "That sleeve is still dying. Try again in a minute or two." (`world.insurance.STILL_DYING`). Owner, 2026-12-23 (#3975), of the wording these replaced ("Sleeve 'NAME' is on the table"): "What does that even mean?" Shown the page being opened, the archive page and the flash clone, each with its new line: "You may."
  A death that a shutdown cut off can leave `death_processed` set with no progression running. That body reads as dying, and "a minute or two" is not true of it, until a boot sweeps it (`is_wedged_death` in typeclasses/death_progression.py). Before, such a player was told to archive a sleeve that the archive page refused.
- Neither `at_character_limit` nor the web create view's own limit check has a superuser bypass. `Account.check_available_slots` still lets superusers and Developers past the slot limit.
- Reason: superusers are meant for administrative access, not regular play, so a superuser backup account is subject to the same rules as regular players.

## Manage Sleeves

- `CharacterManageView` lists every sleeve on the account, archived ones included, sorted by name and then by generation numeral.
- Each row (`character_manage_list.html`) shows the designation (with numeral), decanted date, retired date (deaths only), status (Archived or Active), and an Archive link on active sleeves.
- No image, no GRIM, no death count (the numeral carries it) and no sex field.

## Stat display

- GRIM is a 1-150 scale on a 300-point budget (`GRIM_MIN = 1` / `GRIM_MAX = 150` in web/website/forms.py, applied to all four stat fields).
- The respawn cards (character_respawn_create.html) and the post-creation success message (`handle_respawn_submission`, `form_valid`) show numeric GRIM.
- Tier words come from `STAT_DESCRIPTORS` (world/combat/constants.py): `@stats` / `score` (commands/CmdCharacter.py) and the web character detail page (`get_stat_descriptor`, called from `OwnerOnlyCharacterDetailView`) show them. See specs/proposals/DESCRIPTIVE_STAT_SYSTEM_SPEC.md.

## Web-created sleeves stay off the grid until first puppet

A character made on the web (first-time or respawn) must not stand in the world as an unpuppeted body, looking like an NPC, before the player first connects. Both web paths (`handle_respawn_submission` and `form_valid` in web/website/views/characters.py) do what Evennia's own unpuppet does.

### Creation
1. The view creates the character in Limbo (#2), the staging room (`form_valid`; `get_start_location` on the respawn paths).
2. It sets `db.prelogout_location` to the START_LOCATION room (Limbo if that lookup fails), then sets `location = None`.
3. The character exists in the database but not in the game world.
4. A `WEB_CHAR_CREATE` line goes to splattercast naming the character, the path (first-time or respawn), and the room it will be restored to on login.

### First login
1. The player connects.
2. The game's own `Account.at_post_login` (typeclasses/accounts.py) puppets the account's single active sleeve; `AUTO_PUPPET_ON_LOGIN` is False. With no active sleeve it starts the telnet decant menu instead, and with several it wakes the one the account played last (#4005).
3. Evennia's built-in `at_pre_puppet` (`DefaultCharacter`, evennia/objects/objects.py) sees `location is None` and restores the character to `db.prelogout_location` (or home).
4. The character appears in the game world. On this first puppet `Character.at_post_puppet` sees `decant_announce_pending`, plays the decant scene to the room and shows the player the sleeve-policy card; later logins show "{actor} stirs as consciousness returns." (a second connection that joins a sleeve already awake shows nothing to the room: `NEW_PLAYER_EXPERIENCE_SPEC.md` §5)

### Later sessions
- **Quit**: `Character.at_post_unpuppet` closes whatever is left open on the body (a menu, an editor, a pager, a question that waits for one line; #4020), posts an in-fiction exit line to the room, stands the body up, stores `prelogout_location` and sets location to None.
- **Login**: the character is restored from the None location by `at_pre_puppet`, as above.

### NPCs and player characters
- NPCs (made with `@spawnnpc`) are never puppeted, have no session and no account, and always stand in a room. This mechanism does not touch them.
- Web-created player characters have no session until login, sit at `location = None` until then, and are restored to a room on first puppet: the same mechanics as quit/disconnect.

### Why `location = None`
- It is Evennia's standard way to keep an unpuppeted player character out of the world, so restoration needs no custom hook: Evennia's own `at_pre_puppet` does it (the game's `at_post_puppet` / `at_post_unpuppet` overrides change only the room lines and posture).
- It needs no special case for NPCs.
- Rejected: leaving the character at START_LOCATION behind a visibility check (needs a custom `access()` override and a way to tell NPCs from player characters); parking it in Limbo (needs special handling on login and extra location management).

## Edge cases

1. **Template generation fails**: see Unbuilt.
2. **No `last_character` but all characters archived**: see Not decided.
3. **`last_character` deleted from the database**: `respawn_candidate()` clears the pointer and the page shows the manual form.
4. **Concurrent creation attempts**: one decant at a time for an account (#4002). A website page runs on a web thread beside the game's own thread, and Evennia's `create` asks about the free slot, builds the body, and only then puts it on the account's list; so two submits at the same instant (a double click, or a page and the telnet menu) would both ask before the first body was on the list. Each account has a lock, taken with `decanting(account)` (typeclasses/accounts.py). `CharacterCreateView.post` holds it for the whole of a submit, on both of its paths; the telnet menu's three steps that decant hold it (`one_decant_at_a_time` in commands/charcreate.py); and `Character.create` holds it beneath them all. What wakes an account in a sleeve it finds on its list holds it too, so that it waits for a page that is still building that sleeve (#4006): a login (`Account._wake_or_decant`), the menu's way out for an account that has its sleeve already (`ended_because_the_sleeve_exists`, the respawn pick `_respawn_process_choice`, `already_decanted`), and every waking itself (`Account.puppet_object`, which `ic` reaches too). The second of two waits for the first and is then answered as a late one is:
   - **A respawn card**: by the view's `already_decanted` (see Submitting). A staff account gets the same answer, although the slot check lets staff past: the first submit has cleared `last_character` by the time the second asks.
   - **A step of the telnet menu**: by the menu's `already_decanted`.
   - **The manual form**: by the view's `already_decanted` too (#4008; see Submitting). Whether the account has its sleeve is asked before the form is checked, so under the lock the same form sent twice does not reach the form's check of the name.

   Another account's decant does not wait.

   **The wait has an end** (`DECANT_LOCK_WAIT`, seconds). The game's own thread waits when a menu step, a line typed into an open menu, a login or any waking meets a submit for the same account that is in progress on the website, and the game is stopped for everybody while it does. A thread that has not been given the lock by then goes on without it, as every decant did before there was a lock, and the failure is logged. Once a wait has run out, that account's lock is not waited for again for `DECANT_LOCK_RETRY` seconds (it is taken if free and passed by if not): one login or one typed line asks for the lock several times, and a stuck holder costs the game one wait, not one for each asking. A thread that went on without the lock may act on what it read before a page finished; that is the state of things before there was a lock.

   **Not under the lock:**
   - A death being recorded on the game's thread (see Submitting).
   - The website's archive page: a sleeve archived from a second tab while a page is building it. 📋 UNBUILT (no issue).
   - Reads of the account's list through Evennia's handler. Evennia rewrites the list whenever it is read through `account.characters` (`CharactersHandler._clean`), so such a read on one thread at the moment another adds a body can store the old list back and drop it. The game's own readers do not go through the handler: they read the stored list and write nothing (`characters_listed` in typeclasses/accounts.py, #4009). That covers the site's header on every page a logged-in account loads, the Manage Sleeves page (where every website decant and every archive lands; it took its list from Evennia's own view, and the create, manage and archive pages now take theirs from the game's `OwnCharacters`), the pages that show, edit and archive a character, the atlas, every login and every line typed into the character menu. Evennia's own readers still rewrite it, and are left as they are: `look` while out of character, staff's `ooc` and `ic`, the bookkeeping when a character is made (under the lock, unless the wait for it ran out), the help page on the website, and the website's stock page for choosing a character to play (`characters/puppet/`, which the site does not link; once an account has visited it, Evennia reads the list on every page of that website session). Adding to the list and removing from it are themselves a read and then a write, so two of those at once can also lose one, where one of them is not under the lock: Evennia's own removal when a body somebody is in is deleted, and the admin's button that links an object to an account.

   Flash clone: two doors racing for one policy also get one body and one refusal from the atomic `take_policy` in `create_flash_clone`. A step after the first's build that fails no longer leaves the pointer set: the page clears it when it finishes up (#4014, `a_later_step_failed`). A staff account's next submit passes only if that clearing fails as well.
5. **Invalid sex**: nothing to validate; no sex is submitted on the web respawn path. The `.get('sex', 'ambiguous')` default in `handle_respawn_submission` is the fallback for a template dict missing the key.

## Unbuilt

- **Template generation fails → show an error and fall back to the manual form.** 📋 UNBUILT (no issue; not decided): `show_respawn_interface` does not catch a failure in `generate_random_template`, so the page errors.
- Loading states on form submission. 📋 UNBUILT (no issue)
- Helpful tooltips/descriptions on the respawn page. 📋 UNBUILT (no issue)
- Regenerate templates without a page refresh (AJAX). 📋 UNBUILT (no issue)
- Preview character appearance before decanting. 📋 UNBUILT (no issue)
- A "Randomize All" button for template generation. 📋 UNBUILT (no issue)
- Edit template stats before decanting (within the 300-point limit). 📋 UNBUILT (no issue)
- A character comparison view (side-by-side stats). 📋 UNBUILT (no issue)
- Descriptive stat adjectives (e.g., "Mighty" instead of "5") on the respawn cards and in the decant success message; the web character detail page (`get_stat_descriptor`) and `@stats` already show tier words. 📋 UNBUILT (no issue)

## Not decided

- **No `last_character`, but every character on the account is archived.** The web view treats this as a first character. Telnet login instead points `last_character` at the most recently archived sleeve and offers the respawn menu (`Account.at_post_login`). The two doors differ here; which is wanted is not decided.
- **Re-rolling.** Every load of the Decant Sleeve page rolls three new cards, as often as the player reloads; the telnet menu rolls once per menu. A dropped connection does not close the character menu, which sits on the account: a player who reconnects alone is shown the same one with the same cards (#3980), and a login starts a new menu only when none is open (after a reload, for one). After a restart of the Server the game itself opens a new menu, with new cards, for a player who was at one (#4012). An open menu rolls again when it turns to a sleeve archived since it opened (#3982). Owner, 2026-12-23, in passing while ruling on #3965: "this is a bit of an exploit. I can keep spawning cards until I find one I like, but currently, this is meaningless." Left as it is. Whether it should be limited is not decided.
- **Superusers and the sleeve limit.** Should `Account.check_available_slots` keep letting superusers and Developers past the active-sleeve limit, now that the menu and the web view hold everyone to it?

## Related documents

- `specs/SLEEVE_INSURANCE_SPEC.md`: sleeve policies, the flash-clone gate, `forfeit_policy`, `renew_perpetual`.
- `specs/proposals/DESCRIPTIVE_STAT_SYSTEM_SPEC.md`: GRIM tier words.
- Evennia `DefaultCharacter` (`evennia/objects/objects.py`): `at_pre_puppet`, `at_post_unpuppet`.
