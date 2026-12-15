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

    def test_deadlock_stops_re_gate_of_a_repaired_alias(self):
        # Recurring-objection deadlock on the repair path (docs/similar-
        # projects-review.md, candidate 1): pick asks to re-gate ds-A again
        # after this invocation already gave it the one repair pass. The rework
        # did not settle the dissent, so another round would spend gate +
        # fact-QA calls to learn the same thing - stop for human review
        # instead of looping to the round cap or exhausting RANK_MAX_CALLS.
        calls = {"pick": 0, "gate2": 0, "fixgate": [], "adjudicate": 0}

        def fake_run_nested(_ctx, name, args=None):
            if name == "pick":
                calls["pick"] += 1
                print("gate rerun needed: ds-A")
                return 4
            if name == "gate" and args and list(args)[0] == "2":
                calls["gate2"] += 1
                # A real gate 2 writes verdict files here; this also changes
                # _pass_sig so the progress guard lets round 2 happen.
                gate_dir = self.t / "05_pass2" / "_jury" / "gate"
                gate_dir.mkdir(parents=True, exist_ok=True)
                (gate_dir / f"ds-A-{calls['gate2']}.md").write_text(
                    "Q01|Yes|ok\n", encoding="utf-8")
                return 0
            if name == "fix-gate":
                calls["fixgate"].append(tuple(args or ()))
                return 0
            if name == "factqa-adjudicate":
                calls["adjudicate"] += 1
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
             mock.patch.dict(os.environ, {"REPAIR_CONTESTED": "1"}), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                pick.rank(self.ctx, [])
        self.assertEqual(raised.exception.code, 1, out.getvalue())
        self.assertIn("rank: deadlock: ds-A still contested after this run's "
                      "repair pass", out.getvalue())
        # Exactly one repair pass happened; the second re-gate was never bought.
        self.assertEqual(calls["pick"], 2, out.getvalue())
        self.assertEqual(calls["fixgate"], [("ds-A",)], out.getvalue())
        self.assertEqual(calls["gate2"], 1, out.getvalue())


if __name__ == "__main__":
    unittest.main()
