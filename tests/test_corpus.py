"""The pipeline must still accept artefacts a model actually wrote.

Every other fixture in this suite is prose we wrote to satisfy a check, so a
prompt regression is invisible to it: `prompts/brief.md` stopped asking for
[Rn] decisions and nothing failed, because the mock brief had
none either. These fixtures are real output: `maupassant-206` is a full authoring
pass on a 206-word text, and `invented-inventions` is the licensed-invention
path for an original fixture, which the Maupassant corpus does not touch.
"""
import os
import subprocess
import sys
import tempfile
import unittest

from common import REPO, SCORES

FIX = os.path.join(REPO, "tests", "fixtures", "maupassant-206")
INV = os.path.join(REPO, "tests", "fixtures", "invented-inventions")


def run_scores(*args):
    return subprocess.run([sys.executable, str(SCORES), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


class TestCorpusArtefacts(unittest.TestCase):
    """Checks that run on the artefacts alone, with no model and no approvals."""

    def test_brief_is_numbered(self):
        r = run_scores("check-brief", os.path.join(FIX, "02_brief", "brief.md"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("34 numbered decision(s)", r.stdout)

    def test_questions_are_well_formed(self):
        r = run_scores("check-questions",
                       os.path.join(FIX, "06_qa", "questions-quality.md"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_every_brief_decision_is_cited(self):
        r = run_scores("rulings-check",
                       os.path.join(FIX, "02_brief", "brief.md"),
                       os.path.join(FIX, "06_qa", "questions-quality.md"),
                       "--binding", os.path.join(FIX, "03_glossary", "binding.md"),
                       "--terms", os.path.join(FIX, "06_qa", "terms.txt"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("every brief decision has a check", r.stdout)


class TestCorpusCalibration(unittest.TestCase):
    def test_the_planted_set_still_passes(self):
        """Golden verdicts: 3 judges caught all 8 faults and passed the parent.

        If calib's majority rule or KEY parsing changes, this fails and the
        change has to be argued against a set that was already certified.
        """
        r = run_scores("calib",
                       os.path.join(FIX, "06_qa", "questions-quality.md"),
                       os.path.join(FIX, "_jury", "calib"),
                       os.path.join(FIX, "06_qa", "mutants", "KEY.md"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("mutants caught by gate 8/8", r.stdout)
        self.assertIn("CALIB PASS", r.stdout)


class TestInventionsCorpus(unittest.TestCase):
    """The licensed-invention path: table, policy and questions must agree.

    an earlier text was the only one whose names were machine-pinned end to end, and this is
    the only deterministic gate the Maupassant corpus cannot reach. A regression
    here means a comic text ships a table nobody could certify, or a gate that
    rejects wording the table licenses.
    """

    def test_table_is_publishable_against_the_brief_and_the_hearings(self):
        r = run_scores(
            "inventions-check",
            os.path.join(INV, "03_glossary", "inventions.md"),
            os.path.join(INV, "03_glossary", "binding.md"),
            "--brief", os.path.join(INV, "02_brief", "brief.md"),
            "--hear", os.path.join(INV, "03_glossary", "hear", "verdicts"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("inventions complete: 3 pinned name(s)", r.stdout)
        self.assertIn("homophone 1", r.stdout)
        self.assertIn("blend 1", r.stdout)
        self.assertIn("free 1", r.stdout)

    def test_questions_do_not_demand_a_waived_homophone(self):
        r = run_scores(
            "policy-check",
            os.path.join(INV, "06_qa", "questions-quality.md"),
            os.path.join(INV, "03_glossary", "inventions.md"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("policy consistent", r.stdout)

    def test_free_row_needs_the_license_pun_policy(self):
        """The coupling that made three judges vote No on compliant text.

        Same table, same hearings, brief switched to the default homophone
        policy: the free row becomes illegal and the check must say so.
        """
        with open(os.path.join(INV, "02_brief", "brief.md"), encoding="utf-8") as fh:
            brief = fh.read()
        d = tempfile.mkdtemp()
        p = os.path.join(d, "brief.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(brief.replace("Inventions policy: license-pun",
                                   "Inventions policy: homophone"))
        r = run_scores(
            "inventions-check",
            os.path.join(INV, "03_glossary", "inventions.md"),
            os.path.join(INV, "03_glossary", "binding.md"),
            "--brief", p,
            "--hear", os.path.join(INV, "03_glossary", "hear", "verdicts"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("MECHANISM free needs", r.stderr)

    def test_a_missing_pin_is_refused(self):
        with open(os.path.join(INV, "03_glossary", "inventions.md"), encoding="utf-8") as fh:
            rows = [l for l in fh if not l.startswith("| hamster-de-brumaire ")]
        d = tempfile.mkdtemp()
        p = os.path.join(d, "inventions.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.writelines(rows)
        r = run_scores("inventions-check", p,
                       os.path.join(INV, "03_glossary", "binding.md"),
                       "--brief", os.path.join(INV, "02_brief", "brief.md"),
                       "--hear", os.path.join(INV, "03_glossary", "hear", "verdicts"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("hamster-de-brumaire: marked invent in the glossary but missing", r.stderr)

    def test_a_question_that_demands_the_waived_homophone_is_refused(self):
        with open(os.path.join(INV, "06_qa", "questions-quality.md"), encoding="utf-8") as fh:
            qs = fh.read()
        d = tempfile.mkdtemp()
        p = os.path.join(d, "questions.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(qs + "\nQ99|QG|escargot-de-brumaire lands as a homophone of the "
                          "French name.\n")
        r = run_scores("policy-check", p,
                       os.path.join(INV, "03_glossary", "inventions.md"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Q99", r.stderr)
        self.assertIn("escargot-de-brumaire", r.stderr)
        self.assertIn("pinned free", r.stderr)


if __name__ == "__main__":
    unittest.main()
