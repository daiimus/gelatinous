"""A flash clone has the sex of the body it replaces (#3959).

`create_flash_clone` copies `sex` from the dead body, and `gender` (what
pronouns and the default sdesc keyword are picked by) is read from it.
Nothing ran the real creator and looked: the only watch was a line the
function wrote to the combat audit log for a person to read.

Two bodies, two values: neither is the default (`ambiguous`), and no one
constant satisfies both tests.
"""
from evennia import create_object
from evennia.utils.test_resources import EvenniaTest

from commands import charcreate
from world.insurance import restore_policy, void_policy


class AFlashCloneKeepsTheSexOfTheBody(EvenniaTest):

    def _clone_of_a_body_whose_sex_is(self, sex):
        old = create_object("typeclasses.characters.Character",
                            key="Jorge Jackson I")
        old.sex = sex
        old.death_count = 1
        old.archive_character(reason="death")
        # A return is paid by the dead body's own policy (#3667).
        restore_policy({"uid": old.sleeve_uid, "buyer_dbref": old.id,
                        "bought_at": 0, "buyer_key": old.key,
                        "blueprint_key": None, "account_id": None})
        self.addCleanup(void_policy, old.sleeve_uid)
        clone = charcreate.create_flash_clone(self.account, old)
        self.assertIsNot(clone, old)
        return clone

    def test_a_female_body(self):
        clone = self._clone_of_a_body_whose_sex_is("female")
        self.assertEqual(clone.sex, "female")
        self.assertEqual(clone.gender, "female")

    def test_a_male_body(self):
        clone = self._clone_of_a_body_whose_sex_is("male")
        self.assertEqual(clone.sex, "male")
        self.assertEqual(clone.gender, "male")
