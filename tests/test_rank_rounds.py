"""Rank must keep looping while a round makes progress past the fourth pass.

Regression for the Verne B run: rounds 1-4 were spent on fact-QA adjudication,
two contested repairs and the pairwise slate; the pairs bought in round 4 were
never aggregated because the loop stopped at its hard-coded fourth round.
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import context as context_mod
from literary_translation import phases
from literary_translation import roster as roster_mod
pick = phases.pick

ROSTER_ENV = {
    "PRODUCERS_OVERRIDE": "ds=example/alpha-flash",
    "JUDGES": "mm=example/golf-flash mimo=example/delta-flash gem=example/echo-flash",
    "CRITICS": "crit=example/bravo-flash",
    "SHADOW_MODEL": "example/foxtrot-flash",
    "SOURCE_LANG": "fr",
}


class TestRankRoundBudget(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        env = dict(os.environ)
        env.update(ROSTER_ENV)
        with contextlib.redirect_stderr(io.StringIO()):
            roster = roster_mod.resolve_roster(env)
        slug = "rounds"
        t = root / "texts" / slug
        (t / "00_source").mkdir(parents=True)
        (t / "02_brief").mkdir(parents=True)
        (t / "03_glossary").mkdir(parents=True)
        (t / "05_pass2" / "_jury" / "calib").mkdir(parents=True)
        (t / "05_pass2" / "_jury" / "pairs").mkdir(parents=True)
        (t / "06_qa" / "mutants").mkdir(parents=True)
        (t / ".deps").mkdir(parents=True)
        (t / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (t / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (t / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (t / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\n", encoding="utf-8")
        (t / "06_qa" / "terms.txt").write_text("term\n", encoding="utf-8")
        (t / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        (t / "05_pass2" / "_jury" / "calib" / "parent--mm.md").write_text(
            "Q01|Yes|ok\n", encoding="utf-8")
        (t / "06_qa" / "mutants" / "KEY.md").write_text("M1|x\n", encoding="utf-8")
        (t / ".deps" / "calib.json").write_text("{}", encoding="utf-8")
        self.ctx = context_mod.Context(root=root, textslug=slug, roster=roster,
                                       roster_pinned=None, t=t)
        self.t = t

    def test_round_five_decides_after_round_four_bought_pairs(self):
        pairs_dir = self.t / "05_pass2" / "_jury" / "pairs"
        rounds = {"pick": 0, "pairs": 0}

        def fake_run_nested(_ctx, name, args=None):
            if name == "pick":
                rounds["pick"] += 1
                if rounds["pick"] <= 4:
                    print("need pairs: ds-A")
                    return 3
                (self.t / "05_pass2" / "decision-sheet.md").write_text(
                    "**AUTO-SELECT: ds-A**\n", encoding="utf-8")
                return 0
            if name == "pairs":
                rounds["pairs"] += 1
                (pairs_dir / f"p{rounds['pairs']}.md").write_text(
                    "WINNER|A\n", encoding="utf-8")
                return 0
            return 0

        out = io.StringIO()
        with mock.patch.object(phases, "run_nested", fake_run_nested), \
             mock.patch.object(pick.approvals, "require_approved", lambda *a, **k: None), \
             mock.patch.object(pick.helpers, "qg_count_or_exit", lambda *a, **k: None), \
             mock.patch.object(pick.helpers, "factqa_agree_guard", lambda *a, **k: 0), \
             mock.patch.object(pick.helpers, "fidelity_cache_ok", lambda *a, **k: True), \
             mock.patch.object(pick.deps, "dep_stale", lambda *a, **k: False), \
             mock.patch.object(pick.checks, "run_scores", lambda *a, **k: 0), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = pick.rank(self.ctx, [])

        self.assertEqual(rc, 0, out.getvalue())
        self.assertEqual(rounds["pick"], 5, out.getvalue())
        self.assertIn("rank: gate (round 5)", out.getvalue())
        self.assertIn("rank: decided -> **AUTO-SELECT: ds-A**", out.getvalue())


if __name__ == "__main__":
    unittest.main()
