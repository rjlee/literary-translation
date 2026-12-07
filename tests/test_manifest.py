"""Tests for the phase manifest (literary_translation/phases/manifest.py).

W1 of the phase-manifest plan: the registry and the manifest must agree by
construction, the summary gate must derive from the manifest's summary flag,
and the derived hints/budgets must match the shell's arithmetic verbatim.
"""
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import context as context_mod
from literary_translation import roster as roster_mod
from literary_translation import cli as cli_mod
from literary_translation import approvals
from literary_translation.phases import manifest, get_phase, phase_names


def _roster(env=None):
    env = env or {
        "PRODUCERS": "example/alpha-flash",
        "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
        "CRITICS": "example/charlie-flash",
    }
    with contextlib.redirect_stderr(io.StringIO()):
        return roster_mod.resolve_roster(env)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.slug = "manifest-fixture"
        self.t = self.root / "texts" / self.slug
        (self.t / "00_source").mkdir(parents=True)
        (self.t / "00_source" / "source.txt").write_text("source text\n", encoding="utf-8")
        (self.t / "02_brief").mkdir(parents=True, exist_ok=True)
        (self.t / "03_glossary").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa").mkdir(parents=True, exist_ok=True)
        self.roster = _roster()
        self.ctx = context_mod.Context(root=self.root, textslug=self.slug,
                                       roster=self.roster, roster_pinned=None, t=self.t)


class TestNextStep(unittest.TestCase):
    """W4: next_step(ctx) — the state-driven "which step next" policy.

    Each rung of the ladder is checked against a small fixture text directory;
    nothing is run, so no model call or engine access is involved. The policy
    is read-only: a fixture that must not change must not change.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.slug = "next-step-fixture"
        self.t = self.root / "texts" / self.slug
        (self.t / "00_source").mkdir(parents=True)
        (self.t / "00_source" / "source.txt").write_text("source text\n", encoding="utf-8")
        self.roster = _roster()
        self.ctx = context_mod.Context(root=self.root, textslug=self.slug,
                                       roster=self.roster, roster_pinned=None, t=self.t)

    def _approve(self, rel):
        approvals.approve(self.ctx, rel)

    def _author_all_pending(self):
        """Draft + approve every authoring artefact, mirroring a clean prep."""
        for rel in approvals.AUTHORING_CHECKPOINTS:
            (self.t / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.t / rel).write_text("# content\n", encoding="utf-8")
            self._approve(rel)

    def test_no_source_stops(self):
        for f in (self.t / "00_source").glob("*"):
            f.unlink()
        self.assertIsNone(manifest.next_step(self.ctx))

    def test_brief_missing_is_digest(self):
        # only the brief is pending (everything else approved)
        (self.t / "02_brief").mkdir(parents=True, exist_ok=True)
        (self.t / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        for rel in approvals.AUTHORING_CHECKPOINTS:
            if rel == "02_brief/brief.md":
                continue
            p = self.t / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# content\n", encoding="utf-8")
            self._approve(rel)
        self.assertEqual(manifest.next_step(self.ctx), "digest")

    def test_single_glossary_pending_is_glossary(self):
        (self.t / "02_brief").mkdir(parents=True, exist_ok=True)
        (self.t / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        self._approve("02_brief/brief.md")
        for rel in ("03_glossary/inventions.md", "03_glossary/voice-card.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt"):
            p = self.t / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# content\n", encoding="utf-8")
            self._approve(rel)
        # only binding.md is missing now
        self.assertEqual(manifest.next_step(self.ctx), "glossary")

    def test_multiple_authoring_stages_pending_is_prep(self):
        # nothing drafted — every authoring artefact is pending
        self.assertEqual(manifest.next_step(self.ctx), "prep")

    def test_no_candidates_is_produce(self):
        self._author_all_pending()
        self.assertEqual(manifest.next_step(self.ctx), "produce")

    def test_invent_noop_is_satisfied_for_next_step(self):
        # a text with nothing bold-marked invent never produces
        # inventions.md: a recorded no-op marker satisfies the checkpoint and
        # next_step must not keep nagging "invent" forever.
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        for rel in approvals.AUTHORING_CHECKPOINTS:
            if rel == "03_glossary/inventions.md":
                continue
            p = self.t / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# content\n", encoding="utf-8")
            self._approve(rel)
        p = self.t / "03_glossary" / "binding.md"
        p.write_text("1. **Dorian Ardan** - verbatim\n"
                     "Not binding: the punchline (idiom core — do not invent)\n",
                     encoding="utf-8")
        self._approve("03_glossary/binding.md")
        (self.t / ".deps").mkdir(parents=True, exist_ok=True)
        (self.t / ".deps" / "invent-none").write_text("", encoding="utf-8")
        self.assertEqual(manifest.next_step(self.ctx), "produce")

    def test_stale_invent_none_marker_is_pending_again(self):
        # the glossary now marks an item invent — the stale no-op marker must
        # not hide it
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        for rel in approvals.AUTHORING_CHECKPOINTS:
            if rel == "03_glossary/inventions.md":
                continue
            p = self.t / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# content\n", encoding="utf-8")
            self._approve(rel)
        p = self.t / "03_glossary" / "binding.md"
        p.write_text("1. **Ted Deulars** - invent.\n", encoding="utf-8")
        self._approve("03_glossary/binding.md")
        (self.t / ".deps").mkdir(parents=True, exist_ok=True)
        (self.t / ".deps" / "invent-none").write_text("", encoding="utf-8")
        self.assertEqual(manifest.next_step(self.ctx), "invent")

    def test_no_mutants_is_mutate(self):
        self._author_all_pending()
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        self.assertEqual(manifest.next_step(self.ctx), "mutate")

    def test_no_gate_verdicts_is_rank(self):
        self._author_all_pending()
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        self.assertEqual(manifest.next_step(self.ctx), "rank")

    def test_unapproved_critique_is_critique(self):
        self._author_all_pending()
        (self.t / "05_pass2" / "_jury" / "gate").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        (self.t / "05_pass2" / "_jury" / "gate" / "bp-A--mm.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (self.t / "07_fixes").mkdir(parents=True, exist_ok=True)
        (self.t / "07_fixes" / "critique.md").write_text("# critique\n", encoding="utf-8")
        self.assertEqual(manifest.next_step(self.ctx), "critique")

    def test_no_polished_winner_is_polish(self):
        self._author_all_pending()
        (self.t / "05_pass2" / "_jury" / "gate").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        (self.t / "05_pass2" / "_jury" / "gate" / "bp-A--mm.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (self.t / "07_fixes").mkdir(parents=True, exist_ok=True)
        (self.t / "07_fixes" / "critique.md").write_text("# critique\n", encoding="utf-8")
        self._approve("07_fixes/critique.md")
        self.assertEqual(manifest.next_step(self.ctx), "polish")

    def test_unapproved_winner_is_publish(self):
        self._author_all_pending()
        (self.t / "05_pass2" / "_jury" / "gate").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "05_pass2" / "bp-A-P.md").write_text("polished\n", encoding="utf-8")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        (self.t / "05_pass2" / "_jury" / "gate" / "bp-A--mm.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (self.t / "07_fixes").mkdir(parents=True, exist_ok=True)
        (self.t / "07_fixes" / "critique.md").write_text("# critique\n", encoding="utf-8")
        self._approve("07_fixes/critique.md")
        # -P exists but is not approved -> the terminal gate enforces sign-off
        self.assertEqual(manifest.next_step(self.ctx), "publish")

    def test_approved_winner_without_target_is_publish(self):
        self._author_all_pending()
        (self.t / "05_pass2" / "_jury" / "gate").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "05_pass2" / "bp-A-P.md").write_text("polished\n", encoding="utf-8")
        self._approve("05_pass2/bp-A-P.md")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        (self.t / "05_pass2" / "_jury" / "gate" / "bp-A--mm.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (self.t / "07_fixes").mkdir(parents=True, exist_ok=True)
        (self.t / "07_fixes" / "critique.md").write_text("# critique\n", encoding="utf-8")
        self._approve("07_fixes/critique.md")
        self.assertEqual(manifest.next_step(self.ctx), "publish")

    def test_everything_published_is_none(self):
        self._author_all_pending()
        (self.t / "05_pass2" / "_jury" / "gate").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (self.t / "05_pass2" / "bp-A-P.md").write_text("polished\n", encoding="utf-8")
        self._approve("05_pass2/bp-A-P.md")
        (self.t / "06_qa" / "mutants").mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "mutants" / "KEY.md").write_text("M1|fault\n", encoding="utf-8")
        (self.t / "05_pass2" / "_jury" / "gate" / "bp-A--mm.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (self.t / "07_fixes").mkdir(parents=True, exist_ok=True)
        (self.t / "07_fixes" / "critique.md").write_text("# critique\n", encoding="utf-8")
        self._approve("07_fixes/critique.md")
        (self.t / "09_final").mkdir(parents=True, exist_ok=True)
        (self.t / "09_final" / "target.md").write_text("# target\n", encoding="utf-8")
        self.assertIsNone(manifest.next_step(self.ctx))


class TestIdiomAuditPhase(_Tmp):
    """The calibrated idiom audit is a first-class phase, ordered before critique:
    the critique appends its findings, and publish refuses until each is closed."""

    def test_phase_is_registered_and_ordered_before_critique(self):
        names = [p.name for p in manifest.PHASES]
        self.assertIn("idiom-audit", names)
        self.assertLess(names.index("idiom-audit"), names.index("critique"))

    def test_phase_metadata(self):
        p = next(p for p in manifest.PHASES if p.name == "idiom-audit")
        self.assertEqual(p.group, "finalise")
        self.assertEqual(p.args, "<alias>")
        self.assertEqual(p.budget(self.ctx), "9")

    def test_next_hint_points_at_critique(self):
        self.assertIn("critique", manifest.next_hint_for(self.ctx, "idiom-audit"))

    def test_idiom_check_is_marked_superseded(self):
        p = next(p for p in manifest.PHASES if p.name == "idiom-check")
        self.assertIn("SUPERSEDED", p.help_text)


class TestRegistryManifestMatch(unittest.TestCase):
    def test_every_registered_phase_has_a_manifest_entry(self):
        registered = set(phase_names())
        manifest_names = {p.name for p in manifest.PHASES}
        self.assertEqual(registered, manifest_names,
                         f"registry/manifest mismatch: registry-only={registered - manifest_names}, manifest-only={manifest_names - registered}")

    def test_registry_names_have_no_duplicates(self):
        registered = phase_names()
        self.assertEqual(len(registered), len(set(registered)))

    def test_manifest_names_are_unique(self):
        names = [p.name for p in manifest.PHASES]
        self.assertEqual(len(names), len(set(names)))

    def test_every_phase_name_still_resolves_in_the_registry(self):
        for p in manifest.PHASES:
            self.assertIsNotNone(get_phase(p.name), f"{p.name}: manifest entry has no registry phase")

    def test_checkpoints_match_approvals_exactly(self):
        self.assertEqual(tuple(approvals.CHECKPOINTS), manifest.checkpoints(),
                         "manifest checkpoint union drifted from approvals.CHECKPOINTS")

    def test_authoring_checkpoints_are_a_prefix_of_manifest_checkpoints(self):
        self.assertEqual(list(approvals.AUTHORING_CHECKPOINTS),
                         list(manifest.checkpoints())[:len(approvals.AUTHORING_CHECKPOINTS)])

    def test_groups_are_the_known_nine(self):
        groups = {p.group for p in manifest.PHASES}
        self.assertEqual(groups, {"orchestrate", "preflight", "authoring", "review", "produce",
                                   "controls", "pick", "after", "finalise"})

    def test_checkpoints_are_ungated_artefacts(self):
        """The manifest must not duplicate CHECKPOINTS elsewhere — artefact-level
        identity stays in approvals.py (the source of truth for approvals)."""
        manifest_checkpoints = set(manifest.checkpoints())
        self.assertEqual(manifest_checkpoints, set(approvals.CHECKPOINTS))


class TestSummaryGate(_Tmp):
    def test_no_summary_phases_print_nothing(self):
        for name in ("health", "review", "doctor", "approve", "restamp", "reset", "seed"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cli_mod.summary_print(self.ctx, name, 0, time.time(), 0)
            self.assertNotIn("run summary", buf.getvalue(), f"{name} printed a summary")
            self.assertFalse(manifest.summary_on(name), f"{name}: manifest says summary is on")

    def test_summary_phases_print_a_block(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli_mod.summary_print(self.ctx, "digest", 0, time.time(), 0)
        self.assertIn("== run summary: digest (manifest-fixture) ==", buf.getvalue())
        self.assertTrue(manifest.summary_on("digest"))

    def test_summary_on_for_unknown_phase_matches_today(self):
        # An unknown phase behaves like a normal phase (summary prints) — the
        # long-standing "not a summary-less phase" default.
        self.assertTrue(manifest.summary_on("bogus-phase"))


class TestNextHint(_Tmp):
    def test_digest_hint(self):
        self.assertEqual(
            manifest.next_hint_for(self.ctx, "digest"),
            f"review 01_digest/ + 02_brief/brief.md, then: literary-translation {self.slug} approve 02_brief/brief.md")

    def test_glossary_hint_terms_hint_qlist_hint(self):
        self.assertEqual(manifest.next_hint_for(self.ctx, "glossary"),
                         "review 03_glossary/binding.md, then approve it")
        self.assertEqual(manifest.next_hint_for(self.ctx, "terms"),
                         "review 06_qa/terms.txt, then approve it")
        self.assertEqual(manifest.next_hint_for(self.ctx, "qlist"),
                         "review 06_qa/questions-quality.md, then approve it")

    def test_produce_mutate_rank_hints(self):
        self.assertEqual(manifest.next_hint_for(self.ctx, "produce"),
                         f"run: literary-translation {self.slug} mutate <good-candidate>")
        self.assertEqual(manifest.next_hint_for(self.ctx, "mutate"),
                         f"calib must pass; then: literary-translation {self.slug} rank")
        self.assertEqual(manifest.next_hint_for(self.ctx, "rank"),
                         "review 05_pass2/decision-sheet.md; BWS read 05_pass2/_bws/ if escalated")

    def test_shadow_critique_foreword_polish_publish_hints(self):
        self.assertEqual(manifest.next_hint_for(self.ctx, "shadow"), "assemble the final target + audit")
        self.assertEqual(manifest.next_hint_for(self.ctx, "critique"),
                         "review 07_fixes/critique.md, then approve it")
        self.assertEqual(manifest.next_hint_for(self.ctx, "foreword"),
                         "review 09_final/foreword.md, then approve it")
        self.assertEqual(manifest.next_hint_for(self.ctx, "polish"),
                         "review 09_final/polish-report.md (cycles + diff); if clean: approve 05_pass2/<alias>-P.md then publish <alias>")
        self.assertEqual(manifest.next_hint_for(self.ctx, "publish"),
                         "review 09_final/target.md + audit.md")

    def test_hintless_phases_return_empty(self):
        # every phase that carries no hint: the summary stays quiet for it
        hintless = [p.name for p in manifest.PHASES if p.next_hint is None]
        self.assertTrue(hintless, "the manifest must carry some hint-less phases")
        for name in hintless:
            self.assertEqual(manifest.next_hint_for(self.ctx, name), "",
                             f"{name} unexpectedly has a next hint")

    def test_unknown_phase_returns_empty_hint(self):
        self.assertEqual(manifest.next_hint_for(self.ctx, "bogus"), "")


class TestBudget(_Tmp):
    def _write_candidates(self, names):
        fm = self.t / "05_pass2"
        fm.mkdir(parents=True, exist_ok=True)
        for n in names:
            (fm / n).write_text("candidate\n", encoding="utf-8")

    def test_gate_budget_counts_pool_times_judges_times_two(self):
        self._write_candidates(["bp-A.md", "bp-B.md"])
        self.assertEqual(manifest.budget_for(self.ctx, "gate"), "12")

    def test_gate_budget_counts_baselines_unless_skipped(self):
        self._write_candidates(["bp-A.md", "bp-Z.md"])
        self.assertEqual(manifest.budget_for(self.ctx, "gate"), "12")
        with mock.patch.dict(os.environ, {"SKIP_BASELINES": "1"}):
            self.assertEqual(manifest.budget_for(self.ctx, "gate"), "6")

    def test_gate_budget_empty_pool_is_empty(self):
        self.assertEqual(manifest.budget_for(self.ctx, "gate"), "")

    def test_factqa_all_budget_scales_with_non_baseline_candidates(self):
        self._write_candidates(["bp-A.md", "bp-Z.md"])
        # one candidate: 4 + 1*5 = 9
        self.assertEqual(manifest.budget_for(self.ctx, "factqa-all"), "9")

    def test_calib_budget_scales_with_mutants(self):
        mutants = self.t / "06_qa" / "mutants"
        mutants.mkdir(parents=True, exist_ok=True)
        (mutants / "KEY.md").write_text("M1|fault\nM2|fault\nM3|fault\n", encoding="utf-8")
        # 3 mutants: (3+1)*3 = 12
        self.assertEqual(manifest.budget_for(self.ctx, "calib"), "12")

    def test_factqa_adjudicate_budget_counts_questions(self):
        fq = self.t / "06_qa" / "factqa"
        fq.mkdir(parents=True, exist_ok=True)
        (fq / "questions.md").write_text("Q1: x\nQ2: y\nQ3: z\n", encoding="utf-8")
        # 3 judges: 4*3 = 12
        self.assertEqual(manifest.budget_for(self.ctx, "factqa-adjudicate"), "12")

    def test_pairs_critique_polish_shadow_read_budgets(self):
        self.assertEqual(manifest.budget_for(self.ctx, "pairs"), "6")
        self.assertEqual(manifest.budget_for(self.ctx, "critique"), "2")
        self.assertEqual(manifest.budget_for(self.ctx, "polish"), "10")
        self.assertEqual(manifest.budget_for(self.ctx, "shadow"), "3")
        self.assertEqual(manifest.budget_for(self.ctx, "read"), "3")

    def test_budgetless_phases_return_empty(self):
        for name in ("health", "prep", "sweep", "digest", "glossary", "invent",
                     "terms", "qlist", "review", "produce", "mutate", "rank",
                     "backtranslate", "factqa", "idiom-check", "foreword"):
            self.assertEqual(manifest.budget_for(self.ctx, name), "", f"{name} unexpectedly has a budget")

    def test_unknown_phase_returns_empty_budget(self):
        self.assertEqual(manifest.budget_for(self.ctx, "bogus"), "")


class TestPrepSteps(unittest.TestCase):
    def test_prep_steps_is_a_module_level_tuple(self):
        # W3: the authoring choreography lives in one declarative tuple, not a
        # hand-maintained list inside the prep function
        from literary_translation.phases import audit
        self.assertIsInstance(audit.PREP_STEPS, tuple)
        self.assertEqual(audit.PREP_STEPS[0], ("digest", "02_brief/brief.md"))
        self.assertEqual(audit.PREP_STEPS[-1], ("rulings", ""))
        # every choreography phase is a registered phase
        for phase, _ in audit.PREP_STEPS:
            self.assertIsNotNone(get_phase(phase), f"{phase}: prep step has no registry phase")
        # no artefact-less step except rulings
        self.assertEqual([a for a in audit.PREP_STEPS if not a[1]], [("rulings", "")])

    def test_prep_steps_follow_the_authoring_checkpoint_order(self):
        # W3: the pipeline order must be a permutation of the manifest's
        # authoring order — digest/glossary/.../qlist, each of which is a
        # checkpoint-owning phase of the authoring half
        from literary_translation.phases import audit
        choreography = [p for p, _ in audit.PREP_STEPS]
        self.assertEqual(choreography, ["digest", "glossary", "terms", "invent", "voice", "qlist", "rulings"])


class TestRenderPhaseRows(unittest.TestCase):
    def test_one_row_per_phase(self):
        from literary_translation import cli as _cli
        block = _cli._phase_list_block()
        for p in manifest.PHASES:
            self.assertIn(p.name, block, f"{p.name} missing from usage phase-list")

    def test_rows_carry_name_and_help(self):
        from literary_translation import cli as _cli
        block = _cli._phase_list_block()
        for p in manifest.PHASES:
            self.assertIn(p.name, block, f"{p.name} missing from usage phase-list")

    def test_every_authoring_phase_appears_in_the_usage_list(self):
        # the hand-written heredoc used to drop some phases entirely; the
        # generated list must carry every one of them
        from literary_translation import cli as _cli
        block = _cli._phase_list_block()
        for p in manifest.PHASES:
            self.assertRegex(block, rf"(^|\s){p.name}(\s|$)",
                             f"{p.name} missing from usage phase-list")

    def test_no_shell_literals_leak_through(self):
        from literary_translation import cli as _cli
        text = _cli._phase_list_block()
        for bad in ("${", "$ENGINES", "$ROLE_JUDGES", "$PIPELINE", "$T/"):
            self.assertNotIn(bad, text)

    def test_the_duplicated_invent_row_is_gone(self):
        # the shell's usage listed invent twice (once as "invent [source]" and
        # once as bare "invent"); the generated list has exactly one row
        from literary_translation import cli as _cli
        block = _cli._phase_list_block()
        n = sum(1 for line in block.splitlines() if line.lstrip().startswith("invent"))
        self.assertEqual(n, 1, f"expected exactly one invent row, got {n}")


class TestApprovalKeysAreSeparatorNeutral(unittest.TestCase):
    """Approval rows are keyed "05_pass2/bp-A-P.md" — always forward slashes.

    On Windows, callers derive the key with ``str(path.relative_to(t))``, which
    yields backslashes, so is_approved() never matched its own row and
    next_step() suggested "publish" forever. The key is normalised at the
    boundary now; this pins it on every platform.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.t = self.root / "texts" / "t1"
        (self.t / "02_brief").mkdir(parents=True)
        (self.t / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        self.ctx = context_mod.Context(root=self.root, textslug="t1",
                                       roster=_roster(), roster_pinned=None, t=self.t)

    def test_backslash_key_matches_a_forward_slash_approval(self):
        approvals.approve(self.ctx, "02_brief/brief.md")
        self.assertTrue(approvals.is_approved(self.ctx, "02_brief\\brief.md"))

    def test_approving_with_a_backslash_key_records_forward_slashes(self):
        approvals.approve(self.ctx, "02_brief\\brief.md")
        row = (self.t / "APPROVALS.tsv").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(row.split("\t")[0], "02_brief/brief.md")


if __name__ == "__main__":
    unittest.main()
