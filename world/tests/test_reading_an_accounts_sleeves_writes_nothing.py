"""Reading an account's sleeves writes nothing (#4009).

Evennia keeps an account's characters in one stored list and hands it
out through a handler, `account.characters`, that stores the list again
every time it is read (`CharactersHandler._clean`): a read, then a write
of what was read. The website answers on threads beside the game's own,
so such a read on one thread can overlap an add on another and store the
list as it was before the add. The body that was added is then on no
account's list.

The game's own readers go through `characters_listed`
(typeclasses/accounts.py), which reads the stored list and writes
nothing.

What is pinned here:

* **`characters_listed` writes nothing** and gives what the handler
  gives: the same bodies in the same order, without the empty entries,
  for any account, with a list or with none stored.
* **The game's readers write nothing**: the split into living and
  archived sleeves and everything built on it (the site's header asks it
  on every page a logged-in account loads), the question whether a
  sleeve is in other hands, the
  atlas, and the website's character pages.
* **No page of the game's inherits Evennia's list of an account's
  characters**, which reads through the handler. The Manage Sleeves page
  did, through `super()`: no file of the game's spelled the read.
* **No file of the game's spells a read through the handler.** The
  game's source and its templates are read: `.characters` appears only
  where a character is added to the list or removed from it. That shows
  what the game's files spell, not what they inherit; the point above is
  for that.

The controls: Evennia's handler does write on a read, an iteration, a
`len` and an `in`, and the way writes are counted here sees each. If
Evennia stops rewriting the list, the controls fail and this module can
go.

The overlap itself is not staged: it needs two threads inside a few
statements of Evennia's. What is tested is that the readers named here
no longer take part in it.

Writes are counted where an attribute is stored whole
(`AttributeHandler.add`), which is how the handler's rewriting stores
the list. A change made inside a stored list (`append`) is saved another
way and is not counted; no reader here does that.
"""
import ast
import pathlib
from unittest import mock

from django.conf import settings
from evennia.typeclasses.attributes import AttributeHandler
from evennia.utils.test_resources import EvenniaTest

from evennia.web.website.views.characters import CharacterMixin

from typeclasses.accounts import Account, characters_listed
from typeclasses.characters import Character
from web.website.views import characters as pages

STORED = "_playable_characters"


class _Listed(EvenniaTest):
    """`self.account2` with two characters on its list, in that order."""

    account_typeclass = Account
    character_typeclass = Character

    def setUp(self):
        super().setUp()
        self.owner = self.account2
        for body in list(self.owner.characters):
            self.owner.characters.remove(body)
        self.owner.characters.add(self.char2)
        self.owner.characters.add(self.char1)

    def writes_during(self, read):
        """How many times the stored list of any account is written
        while *read* runs."""
        real = AttributeHandler.add
        written = []

        def add(handler, key, *args, **kwargs):
            if key == STORED:
                written.append(handler.obj)
            return real(handler, key, *args, **kwargs)

        with mock.patch.object(AttributeHandler, "add", add):
            read()
        return len(written)


class ControlEvenniasHandlerWritesWhenItIsRead(_Listed):

    def test_a_read(self):
        self.assertGreater(
            self.writes_during(lambda: self.owner.characters.all()), 0)

    def test_an_iteration(self):
        self.assertGreater(
            self.writes_during(lambda: list(self.owner.characters)), 0)

    def test_a_len(self):
        self.assertGreater(
            self.writes_during(lambda: len(self.owner.characters)), 0)

    def test_an_in(self):
        self.assertGreater(
            self.writes_during(lambda: self.char2 in self.owner.characters), 0)


class TheGamesOwnReader(_Listed):

    def test_it_writes_nothing(self):
        self.assertEqual(
            self.writes_during(lambda: characters_listed(self.owner)), 0)

    def test_it_gives_what_the_handler_gives(self):
        self.assertEqual(characters_listed(self.owner),
                         [self.char2, self.char1])
        self.assertEqual(characters_listed(self.owner),
                         self.owner.characters.all())

    def test_an_empty_entry_is_left_out_and_left_stored(self):
        """The handler would store the list again without it. The
        reader leaves it out of what it gives, and leaves the stored
        list alone."""
        self.owner.attributes.add(STORED, [self.char2, None, self.char1])
        before = self.writes_during(lambda: None)
        self.assertEqual(before, 0)
        given = []
        wrote = self.writes_during(
            lambda: given.extend(characters_listed(self.owner)))
        self.assertEqual(given, [self.char2, self.char1])
        self.assertEqual(wrote, 0)
        self.assertEqual(len(self.owner.attributes.get(STORED)), 3)

    def test_an_account_with_no_list_stored(self):
        self.owner.attributes.remove(STORED)
        self.assertIsNone(self.owner.attributes.get(STORED))
        given = []
        wrote = self.writes_during(
            lambda: given.extend(characters_listed(self.owner)))
        self.assertEqual(given, [])
        self.assertEqual(wrote, 0)
        self.assertIsNone(self.owner.attributes.get(STORED))

    def test_what_it_gives_is_the_callers_own_list(self):
        """Changing it changes nothing that is stored."""
        given = characters_listed(self.owner)
        given.clear()
        self.assertEqual(characters_listed(self.owner),
                         [self.char2, self.char1])


class TheGamesReadersWriteNothing(_Listed):

    def assert_writes_nothing(self, read):
        result = []
        wrote = self.writes_during(lambda: result.append(read()))
        self.assertEqual(wrote, 0)
        return result[0]

    def test_the_split_into_living_and_archived(self):
        living, archived = self.assert_writes_nothing(
            self.owner._sleeves_split)
        self.assertEqual(living, [self.char2, self.char1])
        self.assertEqual(archived, [])

    def test_the_living_sleeves(self):
        self.assertEqual(
            self.assert_writes_nothing(lambda: self.owner.active_sleeves),
            [self.char2, self.char1])

    def test_the_archived_sleeves(self):
        self.assertEqual(
            self.assert_writes_nothing(lambda: self.owner.archived_sleeves),
            [])

    def test_the_question_the_sites_header_asks_on_every_page(self):
        self.assertIsInstance(
            self.assert_writes_nothing(
                lambda: self.owner.at_character_limit), bool)

    def test_whether_a_sleeve_is_in_other_hands(self):
        self.assertFalse(self.assert_writes_nothing(
            lambda: self.owner._my_sleeve_is_in_other_hands(self.char2)))

    def test_the_atlas(self):
        """With a place on the grid for each, so that an atlas that
        reads nobody is not taken for one that writes nothing: it
        swallows its own errors."""
        from world import atlas
        with mock.patch("world.spatial.get_xyz", return_value=(3, 4, 0)):
            here = self.assert_writes_nothing(
                lambda: atlas.player_positions(self.owner))
        self.assertEqual(here, [
            {"name": self.char2.key, "xyz": [3, 4, 0]},
            {"name": self.char1.key, "xyz": [3, 4, 0]},
        ])


class TheWebsitesCharacterPages(_Listed):
    """Each page's own list of the account's characters, asked the way
    Django asks it."""

    def page(self, cls):
        view = cls()
        view.request = mock.Mock(user=self.owner)
        view.kwargs = {}
        return view

    def assert_writes_nothing(self, read):
        result = []
        wrote = self.writes_during(lambda: result.append(read()))
        self.assertEqual(wrote, 0)
        return result[0]

    def test_control_evennias_own_list_writes(self):
        view = self.page(pages.CharacterManageView)
        found = []
        wrote = self.writes_during(
            lambda: found.extend(CharacterMixin.get_queryset(view)))
        self.assertGreater(wrote, 0)
        self.assertEqual(sorted(body.id for body in found),
                         sorted([self.char1.id, self.char2.id]))

    def test_the_manage_page(self):
        found = self.assert_writes_nothing(
            self.page(pages.CharacterManageView).get_queryset)
        self.assertEqual(sorted(body.id for body in found),
                         sorted([self.char1.id, self.char2.id]))

    def test_the_manage_page_is_in_order_of_lineage_and_numeral(self):
        """With names whose order by text is the other way round: "IX"
        comes before "V" as text, and after it as a numeral."""
        self.char2.key = "Laszlo IX"
        self.char1.key = "Laszlo V"
        by_text = list(pages.OwnCharacters.get_queryset(
            self.page(pages.CharacterManageView)))
        self.assertEqual([body.key for body in by_text],
                         ["Laszlo IX", "Laszlo V"],
                         "harness: the two orders must differ")
        found = self.page(pages.CharacterManageView).get_queryset()
        self.assertEqual([body.key for body in found],
                         ["Laszlo V", "Laszlo IX"])

    def test_the_manage_page_lists_only_the_accounts_own(self):
        found = self.page(pages.CharacterManageView).get_queryset()
        self.owner.characters.remove(self.char1)
        fewer = self.page(pages.CharacterManageView).get_queryset()
        self.assertEqual(len(found), 2)
        self.assertEqual([body.id for body in fewer], [self.char2.id])

    def test_the_other_pages_that_would_inherit_evennias(self):
        for cls in (pages.CharacterCreateView, pages.CharacterArchiveView):
            with self.subTest(page=cls.__name__):
                found = self.assert_writes_nothing(
                    lambda: list(self.page(cls).get_queryset()))
                self.assertEqual(sorted(body.id for body in found),
                                 sorted([self.char1.id, self.char2.id]))

    def test_the_pages_that_show_and_edit_one(self):
        self.owner.is_staff = False
        for cls in (pages.OwnerOnlyCharacterDetailView,
                    pages.OwnerOnlyCharacterUpdateView):
            with self.subTest(page=cls.__name__):
                found = self.assert_writes_nothing(
                    lambda: list(self.page(cls).get_queryset()))
                self.assertEqual(sorted(body.id for body in found),
                                 sorted([self.char1.id, self.char2.id]))

    def test_no_page_of_the_games_inherits_evennias_list(self):
        """Every page the game defines over Evennia's character pages
        answers `get_queryset` with something other than
        `CharacterMixin`'s, which reads through the handler.

        This does not see a page whose own `get_queryset` calls
        `super()` into Evennia's, which is how the Manage Sleeves page
        read it. Counting writes does: the tests above."""
        ours = [cls for cls in vars(pages).values()
                if isinstance(cls, type) and issubclass(cls, CharacterMixin)
                and cls.__module__ == pages.__name__]
        self.assertGreaterEqual(len(ours), 6, ours)
        for cls in ours:
            with self.subTest(page=cls.__name__):
                self.assertIsNot(cls.get_queryset, CharacterMixin.get_queryset)


class NothingInTheGameReadsThroughTheHandler(EvenniaTest):
    """The game's source, read. `X.characters` may appear only as
    `X.characters.add(...)` and `X.characters.remove(...)`."""

    FOLDERS = ("typeclasses", "commands", "web", "world", "server")

    def sources(self):
        root = pathlib.Path(settings.GAME_DIR)
        for folder in self.FOLDERS:
            for path in sorted((root / folder).rglob("*.py")):
                if "tests" in path.parts or path.name.startswith("test_"):
                    continue
                yield path

    @staticmethod
    def reads_in(source):
        """Line numbers where `.characters` is read and not followed by
        `.add(` or `.remove(`."""
        tree = ast.parse(source)
        allowed = set()
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("add", "remove")
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "characters"):
                allowed.add(id(node.func.value))
        found = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute)
                    and node.attr == "characters"
                    and id(node) not in allowed
                    and not (isinstance(node.value, ast.Name)
                             and node.value.id == "typeclasses")):
                found.append(node.lineno)
        return sorted(found)

    def test_control_the_reading_finds_a_read_and_passes_an_add(self):
        self.assertEqual(self.reads_in(
            "account.characters.add(body)\n"
            "account.characters.remove(body)\n"
            "import typeclasses.characters\n"
            "cls = typeclasses.characters.Character\n"), [])
        self.assertEqual(self.reads_in(
            "a = account.characters\n"
            "b = [x for x in self.characters if x]\n"
            "if body in request.user.characters:\n    pass\n"
            "n = len(account.characters.all())\n"), [1, 2, 3, 5])

    def test_the_games_source_has_files_to_read(self):
        self.assertGreater(len(list(self.sources())), 50)

    def test_no_source_file_reads_the_list_through_the_handler(self):
        root = pathlib.Path(settings.GAME_DIR)
        found = []
        for path in self.sources():
            for line in self.reads_in(path.read_text()):
                found.append(f"{path.relative_to(root)}:{line}")
        self.assertEqual(found, [])

    def test_no_template_reads_it_either(self):
        root = pathlib.Path(settings.GAME_DIR) / "web"
        templates = sorted(root.rglob("*.html"))
        self.assertGreater(len(templates), 5)
        found = [str(path.relative_to(root)) for path in templates
                 if ".characters" in path.read_text()]
        self.assertEqual(found, [])
