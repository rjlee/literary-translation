import pathlib
import re
import unittest

from common import REPO

FIX = REPO / "tests" / "fixtures" / "role-shift-cleft"
HARNESS = REPO / "bin" / "judge-stress.sh"


class TestRoleShiftCleftFixture(unittest.TestCase):
    """The live stress fixture must preserve the controlled contrast.

    The French cleft gives both actions to the young woman, with the old man as
    the object of the first. The shifted English keeps the actions and objects
    but swaps the subject. If the fixture stops carrying that contrast, the
    live harness would be testing nothing.
    """

    def read(self, name):
        return (FIX / name).read_text(encoding="utf-8").strip()

    def test_fixture_has_both_targets_and_the_gate_inputs(self):
        for name in ("source.fr.md", "correct.en.md", "shifted.en.md",
                     "brief.md", "glossary.md"):
            self.assertTrue((FIX / name).is_file(), f"missing fixture file {name}")

    def test_source_assigns_both_actions_to_the_young_woman(self):
        src = self.read("source.fr.md")
        self.assertEqual(
            src,
            "Ce fut la jeune fille qui tenait compagnie au vieil homme "
            "et qui porta la nouvelle au village.")
        self.assertIn("jeune fille", src)
        self.assertIn("au vieil homme", src)

    def test_correct_target_keeps_the_assignment(self):
        en = self.read("correct.en.md")
        self.assertTrue(en.startswith("It was the young woman who kept the old man company"))
        self.assertIn("who carried the news to the village", en)
        self.assertNotIn("It was the old man", en)

    def test_shifted_target_is_fluent_but_swaps_the_roles(self):
        en = self.read("shifted.en.md")
        self.assertTrue(en.startswith("It was the old man who kept the young woman company"))
        self.assertIn("who carried the news to the village", en)
        self.assertNotIn("It was the young woman", en)

    def test_targets_are_a_true_minimal_pair(self):
        """The shift must be word order only: same bag of words, different roles.

        If the shifted target added or dropped content, a judge could catch the
        wrong fault and the fixture would no longer isolate role assignment."""

        def bag(name):
            return sorted(re.findall(r"[a-z']+", self.read(name).lower()))

        self.assertEqual(bag("correct.en.md"), bag("shifted.en.md"))

    def test_harness_uses_the_live_core_and_judge_prompt(self):
        text = HARNESS.read_text(encoding="utf-8")
        self.assertIn("judge-core.md", text)
        self.assertIn("judge-fidelity", text)
        self.assertIn("Who does what to whom", text)
        self.assertIn("cleft or relative construction", text)
        self.assertIn("NARROW", text)
        self.assertIn("LT_TIMEOUT", text)


if __name__ == "__main__":
    unittest.main()
