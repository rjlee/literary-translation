"""Native orchestration tests for the translation CLI.

Ports the ~120 checks from the retired shell orchestration suite to plain
unittest: same sandbox layout, same roster bindings, same per-check env
overrides, same final-file assertions. State accumulates across methods
exactly like the shell suite did (one sandbox, one fixture text, numeric
method order) — this is what makes the port honest: a ported check proves
the same claim the shell check did, on the same sequential run.

No network: every model call is served by tests/fixtures/fake_opencode.py.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_harness import Harness, R_BP, R_DS, R_FABLE, R_MM, R_MIMO, R_GEM, DEFAULT_ROSTER_ENV  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
# An independent shadow model: no producer or judge/critic family in the
# suite's roster. The hand-seeded shadow files carry this model, and publish is
# run with SHADOW_MODEL set to it (the shadow phase refuses anything unset).
INDEP_SHADOW = "example/foxtrot-flash"


def seed_idiom_audit(text, cand):
    """Stage a clean, calibrated audit for a hand-seeded finalise tree.

    The publish gate requires the audit for every run. A NO-ISSUES audit is a
    legitimate clean result; the fixture stages it directly so these tests keep
    exercising publish, not the auditor.
    """
    import hashlib

    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    fx = REPO / "literary_translation" / "data" / "idiom"
    d = Path(text) / "07_fixes" / "idiom"
    d.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Idiom audit",
        f"target: 05_pass2/{Path(cand).name}",
        f"target-sha: {sha(cand)}",
        f"prompt-sha: {sha(REPO / 'prompts' / 'idiom-audit.md')}",
        f"calib-sha: {sha(fx / 'calib.md')}",
        f"calib-key-sha: {sha(fx / 'calib.key')}",
        f"regression-sha: {sha(fx / 'regression.md')}",
        f"regression-key-sha: {sha(fx / 'regression.key')}",
    ]
    for j in ("mm", "gem"):
        lines += [f"judge: {j}", f"calib: {j} PASS", f"regression: {j} PASS"]
    lines += ["---", "NO-ISSUES"]
    (d / "audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (d / "dispositions.md").write_text("", encoding="utf-8")


class TestOrchestration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness()
        cls.h.fixture_text()
        cls.sandbox = cls.h.sandbox
        cls.texts = cls.sandbox / "texts"

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    # convenience ----------------------------------------------------------

    def text(self, slug):
        return self.h.text(slug)

    def run_cli(self, *args, env=None, timeout=300):
        return self.h.run(*args, env=env, timeout=timeout)

    def run_call(self, *args, env=None, timeout=120):
        return self.h.run_call(*args, env=env, timeout=timeout)

    def approve(self, slug, rel, env=None):
        return self.h.approve(slug, rel, env=env)

    def stamp_evidence(self, slug, name, *paths):
        """Record a .deps/<name>.json stamp for hand-written evidence.

        Mirrors deps.dep_record_required exactly — hand-written verdicts must
        satisfy the fail-closed evidence gates in pick exactly as pipeline-
        produced evidence does, so the fixture records the same stamps the
        real phases do (this is what the real record path does, never a
        hand-rolled JSON write).
        """
        from literary_translation import context as context_mod
        from literary_translation import deps as translation_deps
        from literary_translation import roster as roster_mod
        env = dict(os.environ)
        env.update(DEFAULT_ROSTER_ENV)
        roster = roster_mod.resolve_roster(env)
        ctx = context_mod.Context(root=self.sandbox, textslug=slug, roster=roster,
                                 roster_pinned=None, t=self.text(slug))
        translation_deps.dep_record_required(ctx, name, *[str(p) for p in paths])

    # 01-02 -- src_file priority / fallback --------------------------------

    def test_01_src_file_priority(self):
        r = self.run_cli("fixture", "digest")
        self.assertEqual(r.rc, 0, r.text)
        digest = self.text("fixture") / "01_digest" / "digest-1.md"
        self.assertTrue(digest.is_file())
        self.assertIn("FAKE", digest.read_text(encoding="utf-8"))
        self.assertIn("source.txt", digest.read_text(encoding="utf-8"))

    def test_02_src_file_fallback(self):
        (self.text("fixture") / "00_source" / "source.txt").unlink()
        r = self.run_cli("fixture", "digest")
        self.assertEqual(r.rc, 0, r.text)
        digest = self.text("fixture") / "01_digest" / "digest-1.md"
        self.assertIn("source.md", digest.read_text(encoding="utf-8"))

    # 03-06 -- health -------------------------------------------------------

    def test_03_health_ok(self):
        r = self.run_cli("health")
        self.assertEqual(r.rc, 0, r.text)
        self.assertGreaterEqual(
            sum(1 for e in ("bp", "ds", "fable", "mm", "mimo", "gem")
                     if f"[ok]  {e}" in r.text), 6,
            r.text)
        self.assertIn("health OK", r.text)
        for e in ("bp", "ds", "fable", "mm", "mimo", "gem"):
            self.assertTrue((self.sandbox / "00_health" / f"{e}-ping.md").is_file(),
                           f"health missing {e}-ping.md")
        self.assertIn("\tping\t", (self.sandbox / "RUNLOG.tsv").read_text(encoding="utf-8"))
        self.assertIn("[ok]  mm format", r.text)

    def test_04_health_format_probe_fails(self):
        r = self.run_cli("health", env={"FAKE_JUDGE": "not a verdict", "LT_TIMEOUT": "10"})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertRegex(r.text, r"\[FAIL\] (mm|mimo|gem) format")

    def test_05_health_format_probe_skipped(self):
        r = self.run_cli("health", env={"HEALTH_FORMAT": "0", "FAKE_VERDICT": "not a verdict",
                                    "LT_TIMEOUT": "10"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("health OK", r.text)

    def test_06_health_engine_error(self):
        r = self.run_cli("health", env={"FAKE_MODE": "error", "LT_TIMEOUT": "10"})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("health FAILED", r.text)

    def test_07_health_needs_slug(self):
        r = self.run_cli("bogus")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("Usage:", r.text)

    # 08-12 -- guard rails in the authoring/pick area -----------------------

    def test_08_pass1_rejects_unknown_engine(self):
        r = self.run_cli("fixture", "pass1", "nope")
        self.assertIn("pass1 ENGINE must be", r.text)

    def test_09_pass2_label_required(self):
        r = self.run_cli("fixture", "pass2", "bp", "C")
        self.assertIn("pass2 needs candidate label", r.text)

    def test_10_pass2_requires_draft(self):
        r = self.run_cli("fixture", "pass2", "bp", "A")
        self.assertIn("missing", r.text)

    def test_11_pick_requires_questions(self):
        r = self.run_cli("fixture", "pick")
        self.assertIn("run qlist first", r.text)

    def test_12_mutate_requires_parent(self):
        r = self.run_cli("fixture", "mutate")
        self.assertIn("mutate needs a good candidate", r.text)

    def test_13_unknown_phase_prints_usage(self):
        r = self.run_cli("fixture", "bogus")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("Usage:", r.text)

    # 14-21 -- the call wrapper ------------------------------------------------

    def test_14_call_success_documents_model_and_attachments(self):
        src = self.text("fixture") / "00_source" / "source.txt"
        out = self.text("fixture") / "call-out.md"
        r = self.run_call("opencode/big-pickle", "digest", str(out), str(src))
        self.assertEqual(r.rc, 0, r.text)
        self.assertRegex(out.read_text(encoding="utf-8"), r"FAKE:opencode/big-pickle:.*source\.txt")

    def test_15_call_missing_prompt_template_fails_before_call(self):
        out = self.text("fixture") / "call-nop.md"
        if out.exists():
            out.unlink()
        r = self.run_call("opencode/big-pickle", "no-such-prompt", str(out))
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("no prompt file", r.text)
        self.assertFalse(out.exists())

    def test_16_call_runlog_row(self):
        log = (self.sandbox / "RUNLOG.tsv").read_text(encoding="utf-8")
        self.assertIn("\topencode/big-pickle\tdigest\t", log)
        self.assertIn("tokens=100", log)

    def test_17_call_error_event_fails(self):
        src = self.text("fixture") / "00_source" / "source.txt"
        out = self.text("fixture") / "call-err.md"
        r = self.run_call("opencode/big-pickle", "digest", str(out), str(src),
                        env={"FAKE_MODE": "error"})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("provider/model error", r.text)

    def test_18_call_empty_output_fails_and_removes_file(self):
        src = self.text("fixture") / "00_source" / "source.txt"
        out = self.text("fixture") / "call-empty.md"
        if out.exists():
            out.unlink()
        r = self.run_call("opencode/big-pickle", "digest", str(out), str(src),
                        env={"FAKE_MODE": "empty"})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertFalse(out.exists())
        self.assertIn("empty output", r.text)

    def test_19_call_nonzero_exit_fails_with_stderr(self):
        src = self.text("fixture") / "00_source" / "source.txt"
        out = self.text("fixture") / "call-crash.md"
        r = self.run_call("opencode/big-pickle", "digest", str(out), str(src),
                        env={"FAKE_MODE": "exit"})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("opencode run failed", r.text)

    def test_20_call_timeout_budget_follows_the_model(self):
        # The budget is no longer passed to a `timeout` binary — it is the
        # subprocess timeout, enforced in-process. The policy itself is asserted
        # in-process in test_call.py; here we simply prove the CLI still runs the
        # engine under the knob and writes the artefact.
        out = self.text("fixture") / "call-budget.md"
        r = self.run_call("example/charlie-flash", "ping", str(out),
                        env={"LT_TIMEOUT": "42"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue(out.is_file(), out)

    def test_21_call_timeout_keeps_own_exit_code(self):
        src = self.text("fixture") / "00_source" / "source.txt"
        out = self.text("fixture") / "call-timeout.md"
        r = self.run_call("opencode/big-pickle", "digest", str(out),
                        env={"FAKE_MODE": "timeout", "LT_TIMEOUT": "10"})
        self.assertEqual(r.rc, 124, r.text)

    # 22 -- checkpoint: approve gates downstream phases ----------------------

    def test_22_approve_gates_downstream(self):
        self.approve("fixture", "02_brief/brief.md")
        r = self.run_cli("fixture", "review")
        self.assertIn("02_brief/brief.md", r.text)
        self.assertRegex(r.text, r"02_brief/brief\.md\s+approved")
        (self.text("fixture") / "02_brief" / "brief.md").write_text(
            (self.text("fixture") / "02_brief" / "brief.md").read_text(encoding="utf-8") + "\n# edit\n",
            encoding="utf-8")
        r = self.run_cli("fixture", "qlist")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("needs approval", r.text)
        self.approve("fixture", "02_brief/brief.md")

    # 23 -- qlist wiring ------------------------------------------------------
    # (sections 23-27, baseline, gate, pairs, pick: the shared-state sequence)

    def test_23_qlist_wiring(self):
        (self.text("fixture") / "02_brief" / "ucp-list.md").write_text("# ucp\n",
                                                                       encoding="utf-8")
        r = self.run_cli("fixture", "qlist")
        self.assertEqual(r.rc, 0, r.text)
        quality = self.text("fixture") / "06_qa" / "questions-quality.md"
        sugg = self.text("fixture") / "06_qa" / "questions-suggestions.md"
        self.assertTrue(sugg.is_file() and sugg.stat().st_size > 0)
        self.assertTrue(quality.is_file() and quality.stat().st_size > 0)
        self.assertRegex(quality.read_text(encoding="utf-8"), r"^Q01\|QG\|")
        # the self-consistency stamp: qlist's own output must not be an input
        r2 = self.h.scores("dep-check",
                           str(self.text("fixture") / ".deps" / "qlist.json"), "--self")
        self.assertEqual(r2.rc, 0, r2.text)
        rulings = self.text("fixture") / "06_qa" / "rulings-uncited.md"
        with rulings.open("a", encoding="utf-8") as fh:
            fh.write("changed\n")
        r3 = self.h.scores("dep-check",
                           str(self.text("fixture") / ".deps" / "qlist.json"), "--self")
        self.assertEqual(r3.rc, 0, r3.text)

    # 24-26 -- brief wiring -------------------------------------------------

    def _brief_env(self, extra=None):
        env = dict(extra or {})
        # brief's mock answer is driven by the pipeline defaults
        return env

    def test_24_brief_wiring(self):
        text = self.text("fixture")
        (text / "00_source" / "audience.md").write_text(
            "# Audience\n\nFixture readers; keep the register plain.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").unlink()
        r = self.run_cli("fixture", "brief")
        self.assertEqual(r.rc, 0, r.text)
        brief = (text / "02_brief" / "brief.md").read_text(encoding="utf-8")
        self.assertIn("FAKE:example/alpha-flash", brief)
        self.assertIn("source.md", brief)
        self.assertIn("digest-1.md", brief)
        self.assertIn("digest-2.md", brief)
        self.assertIn("audience.md", brief)
        self.assertIn("Audience:", brief)
        # a missing digest is refused
        (text / "01_digest" / "digest-2.md").replace(text / "01_digest" / ".ds.bak")
        r = self.run_cli("fixture", "brief")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("run digest first", r.text)
        (text / "01_digest" / ".ds.bak").replace(text / "01_digest" / "digest-2.md")

    def test_25_brief_audience_note_refused_when_uncited(self):
        text = self.text("fixture")
        brief = text / "02_brief" / "brief.md"
        backup = text / "02_brief" / ".brief.aud"
        backup.write_text(brief.read_text(encoding="utf-8"), encoding="utf-8")
        r = self.run_cli("fixture", "brief",
                     env={"FAKE_BRIEF": "# Brief\n\n- [R1] Fixture decision (waived: mock brief; no prose is produced from it)."})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("Audience", r.text)
        brief.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
        backup.unlink()
        (text / "00_source" / "audience.md").unlink()

    def test_26_brief_no_numbered_decisions_refused(self):
        text = self.text("fixture")
        brief = text / "02_brief" / "brief.md"
        backup = text / "02_brief" / ".brief.keep"
        backup.write_text(brief.read_text(encoding="utf-8"), encoding="utf-8")
        r = self.run_cli("fixture", "brief",
                     env={"FAKE_BRIEF": "# Brief\nNo numbered decisions here."})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("no numbered decisions", r.text)
        brief.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
        backup.unlink()

    def test_27_baseline_wiring(self):
        (self.text("fixture") / "05_pass2").mkdir(parents=True, exist_ok=True)
        r = self.run_cli("fixture", "baseline")
        self.assertEqual(r.rc, 0, r.text)
        for e in ("bp", "ds", "fable"):
            self.assertTrue((self.text("fixture") / "05_pass2" / f"{e}-Z.md").is_file(),
                           f"baseline missing {e}-Z.md")
        self.assertIn("FAKE:local/example-model",
                      (self.text("fixture") / "05_pass2" / "bp-Z.md").read_text(encoding="utf-8"))

    def test_28_gate_wiring(self):
        text = self.text("fixture")
        for e in ("bp", "ds", "fable"):
            (text / "05_pass2" / f"{e}-A.md").write_text(f"candidate {e} A\n", encoding="utf-8")
        r = self.run_cli("fixture", "gate")
        self.assertEqual(r.rc, 0, r.text)
        gd = text / "05_pass2" / "_jury" / "gate"
        for a in ("bp-A", "ds-A", "fable-A", "bp-Z", "ds-Z", "fable-Z"):
            for j in ("mm", "mimo", "gem"):
                self.assertTrue((gd / f"{a}--{j}.md").is_file(), f"gate missing {a}--{j}.md")
        self.assertIn("source.md", (gd / "bp-A--mm.md").read_text(encoding="utf-8"))
        self.assertIn("golf", (gd / "bp-A--mm.md").read_text(encoding="utf-8").lower())
        self.assertFalse((gd / "bp-A--qwen.md").exists(), "retired qwen still judging")
        self.assertIn("delta", (gd / "bp-A--mimo.md").read_text(encoding="utf-8"))
        self.assertIn("example/echo-flash", (gd / "bp-A--gem.md").read_text(encoding="utf-8"))
        for f in gd.glob("*.md"):
            self.assertNotRegex(f.name, r"--(bp|ds|fable)\.md$",
                               "a producer acted as gate judge: " + f.name)
        self.assertTrue((text / "06_qa" / "source-sentences.md").is_file(),
                        "gate did not number source sentences")
        self.assertTrue((text / "05_pass2" / "_jury" / "align").is_dir(),
                        "gate did not run the align coverage step")

    def test_29_gate_rerun_writes_r2(self):
        r = self.run_cli("fixture", "gate", "2")
        self.assertEqual(r.rc, 0, r.text)
        gd = self.text("fixture") / "05_pass2" / "_jury" / "gate"
        self.assertTrue((gd / "bp-A--mm-r2.md").is_file(), "gate rerun did not write -r2")

    def test_30_pairs_wiring(self):
        r = self.run_cli("fixture", "pairs", "bp-A", "ds-A")
        self.assertEqual(r.rc, 0, r.text)
        pd = self.text("fixture") / "05_pass2" / "_jury" / "pairs"
        for j in ("mm", "mimo", "gem"):
            for f in ("bp-A__ds-A", "ds-A__bp-A"):
                self.assertTrue((pd / f"{f}--{j}.md").is_file(), f"pairs missing {f}--{j}.md")
        self.assertTrue((pd / "_in" / "bp-A__ds-A.md").read_text(encoding="utf-8").startswith("TRANSLATION A"))
        self.assertIn("candidate bp A", (pd / "_in" / "bp-A__ds-A.md").read_text(encoding="utf-8"))
        self.assertIn("candidate ds A", (pd / "_in" / "bp-A__ds-A.md").read_text(encoding="utf-8"))

    def test_30b_pairs_refuses_duplicate_alias(self):
        # A duplicated alias buys self-comparison calls (the same text under
        # both display orders), pollutes the pairs evidence with verdicts that
        # mean nothing, and can trip the reliability probe with a meaningless
        # order-consistency figure. Refuse before any stamp is cleared or bought.
        r = self.run_cli("fixture", "pairs", "bp-A", "bp-A")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("duplicate alias", r.text)

    def pick_gate_files(self, text, aliases=("ds-A", "fable-A"), verdicts="Q01|Yes|ok\nQ02|Yes|ok\nQ03|Yes|ok\n"):
        """Hand-written gate verdicts for a pick fixture (the shell-suite pattern)."""
        gd = text / "05_pass2" / "_jury" / "gate"
        gd.mkdir(parents=True, exist_ok=True)
        for a in aliases:
            for j in ("mm", "mimo", "gem"):
                (gd / f"{a}--{j}.md").write_text(verdicts, encoding="utf-8")
        return gd

    def pick_factqa_files(self, text, aliases=("ds-A", "fable-A")):
        """Hand-written fact-QA comparison files for a pick fixture."""
        fq = text / "06_qa" / "factqa"
        fq.mkdir(parents=True, exist_ok=True)
        (fq / "questions.md").write_text("Q1: what is it?\n", encoding="utf-8")
        for a in aliases:
            (fq / f"{a}.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        return fq

    def pick_candidates(self, text, aliases=("ds-A", "fable-A")):
        """Candidate texts + terms, the inputs every pick run requires."""
        (text / "05_pass2").mkdir(parents=True, exist_ok=True)
        for a in aliases:
            (text / "05_pass2" / f"{a}.md").write_text(f"candidate {a}\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")

    def pick_questions(self, text):
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\nQ03|QG|negation kept.\nQ04|QQ|rhythm breathes.\n",
            encoding="utf-8")

    def pick_sent(self, text):
        sent = text / "06_qa" / "source-sentences.md"
        sent.write_text("S1: test sentence\n", encoding="utf-8")
        return sent

    def stamp_calib(self, slug, text):
        """Record .deps/calib.json (+ calib-align.json when the dir exists) for
        hand-written calibration evidence — the same paths the real calib phase
        records, so rank's fail-closed gates see the same provenance."""
        prompts = self.sandbox / "prompts"
        qfile = text / "06_qa" / "questions-quality.md"
        brief = text / "02_brief" / "brief.md"
        glos = text / "03_glossary" / "binding.md"
        src = self.fixture_src(text)
        mut = text / "06_qa" / "mutants"
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        sent = text / "06_qa" / "source-sentences.md"
        self.stamp_evidence(slug, "calib", qfile, brief, glos,
                            prompts / "judge-fidelity.md", src,
                            mut / "parent.md", *sorted(mut.glob("m*.md")), mut / "KEY.md",
                            *sorted(cal.glob("*.md")))
        if cala.is_dir():
            self.stamp_evidence(slug, "calib-align", glos, prompts / "align.md", brief, src, sent,
                                mut / "parent.md", *sorted(mut.glob("m*.md")), mut / "KEY.md",
                                *sorted(cala.glob("*.md")))

    def fixture_src(self, text):
        """The source file pick will resolve (same priority as context.src_file)."""
        for name in ("source.txt", "source.md"):
            p = text / "00_source" / name
            if p.is_file():
                return p
        src_dir = text / "00_source"
        files = sorted(p for p in src_dir.iterdir() if p.is_file()) if src_dir.is_dir() else []
        return files[0] if files else src_dir / "source.txt"

    def stamp_gate(self, text, qfile=None):
        prompts = self.sandbox / "prompts"
        self.stamp_evidence("fixture", "gate", text / "06_qa" / "questions-quality.md",
                            text / "02_brief" / "brief.md", text / "03_glossary" / "binding.md",
                            prompts / "judge-fidelity.md", self.fixture_src(text))

    def stamp_factqa(self, text, aliases=("ds-A", "fable-A")):
        prompts = self.sandbox / "prompts"
        cand = [text / "05_pass2" / f"{a}.md" for a in aliases]
        fqev = [text / "06_qa" / "factqa" / f"{a}.cmp.md" for a in aliases]
        fqev += [p for p in (text / "06_qa" / "factqa").glob("*.cmp2.md")]
        self.stamp_evidence("fixture", "factqa-evidence", self.fixture_src(text),
                            text / "02_brief" / "brief.md",
                            prompts / "factqa-questions.md", prompts / "factqa-answer.md",
                            prompts / "factqa-compare.md", prompts / "backtranslate.md",
                            prompts / "factqa-source-agree.md", *cand, *fqev)

    def test_31_pick_wiring(self):
        text = self.text("fixture")
        (text / "06_qa").mkdir(parents=True, exist_ok=True)
        # Mirrors the shell suite: the fixture writes deterministic verdicts by
        # hand, so the whole gate/pairs/align tree (and every -Z baseline and
        # bp-A) is wiped before the pick — stale per-alias stamps from an earlier
        # real gate run must not leak into the hand-written flow.
        for f in ("05_pass2/_jury/gate", "05_pass2/_jury/pairs", "05_pass2/_jury/align"):
            shutil.rmtree(text / f, ignore_errors=True)
        for f in text.glob("05_pass2/*-Z.md"):
            f.unlink()
        (text / "05_pass2" / "bp-A.md").unlink(missing_ok=True)
        self.pick_candidates(text)
        self.pick_questions(text)
        # The fixture writes deterministic verdicts by hand; any stamp from an
        # earlier real gate run no longer describes them. The shared stamps are
        # re-recorded for the hand-written evidence — pick refuses evidence it
        # cannot proveance (fail-closed), exactly like the shell's publish.
        for stamp in ("gate.json", "align.json", "factqa.json", "pairs.json",
                      "factqa-evidence.json"):
            (text / ".deps" / stamp).unlink(missing_ok=True)
        self.pick_sent(text)
        self.pick_gate_files(text)
        self.pick_factqa_files(text)
        gd = text / "05_pass2" / "_jury" / "gate"
        pd = text / "05_pass2" / "_jury" / "pairs"
        pd.mkdir(parents=True, exist_ok=True)
        self.stamp_gate(text)
        self.stamp_factqa(text)
        r = self.run_cli("fixture", "pick")
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("Pairwise judgments missing",
                      (text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8"))
        # the verdict-summary sidecar is written alongside the sheet even when
        # pick stops for pairs (additive, regenerable, never a verdict source)
        summary = json.loads((text / "05_pass2" / "_jury" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["schema"], "verdict-summary-v1")
        self.assertIsNone(summary["decision"]["winner"])
        self.assertTrue(summary["decision"]["need_pairs"])
        self.assertTrue((text / "05_pass2" / "MAPPING.keep-private").is_file())
        # fable-A wins every judgment in both orders
        (pd / "ds-A__fable-A--mm.md").write_text("WINNER|B\nWHY|x\n", encoding="utf-8")
        (pd / "ds-A__fable-A--mimo.md").write_text("WINNER|B\nWHY|x\n", encoding="utf-8")
        (pd / "ds-A__fable-A--gem.md").write_text("WINNER|B\nWHY|x\n", encoding="utf-8")
        (pd / "fable-A__ds-A--mimo.md").write_text("WINNER|A\nWHY|x\n", encoding="utf-8")
        (pd / "fable-A__ds-A--mm.md").write_text("WINNER|A\nWHY|x\n", encoding="utf-8")
        (pd / "fable-A__ds-A--gem.md").write_text("WINNER|A\nWHY|x\n", encoding="utf-8")
        cand = [text / "05_pass2" / "ds-A.md", text / "05_pass2" / "fable-A.md"]
        pairs_files = sorted(p for p in pd.glob("*.md") if p.is_file())
        self.stamp_evidence("fixture", "pairs", text / "02_brief" / "brief.md",
                            text / "06_qa" / "questions-quality.md",
                            self.fixture_src(text), *cand, *pairs_files)
        r = self.run_cli("fixture", "pick")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("AUTO-SELECT: fable-A",
                      (text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8"))
        # the sidecar records the decision the sheet made, with the panel mode
        summary = json.loads((text / "05_pass2" / "_jury" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["decision"]["winner"], "fable-A")
        self.assertEqual(summary["mode"], "panel")
        self.assertEqual(summary["ranking"][0]["alias"], "fable-A")

    def test_32_pick_coverage_majority_miss_fails(self):
        text = self.text("fixture")
        (text / "06_qa").mkdir(parents=True, exist_ok=True)
        self.pick_candidates(text)
        self.pick_questions(text)
        self.pick_sent(text)
        self.pick_gate_files(text)
        self.pick_factqa_files(text)
        gd = text / "05_pass2" / "_jury" / "gate"
        self.stamp_gate(text)
        self.stamp_factqa(text)
        shutil.rmtree(text / "05_pass2" / "_jury" / "align", ignore_errors=True)
        ad = text / "05_pass2" / "_jury" / "align"
        ad.mkdir(parents=True, exist_ok=True)
        (ad / "fable-A--mm.md").write_text("S1|MISSING|dropped clause\n", encoding="utf-8")
        (ad / "fable-A--mimo.md").write_text("S1|MISSING|dropped clause\n", encoding="utf-8")
        (ad / "fable-A--gem.md").write_text("S1|OK|\n", encoding="utf-8")
        (ad / ".stamp" / "fable-A.json").unlink(missing_ok=True)
        sent = text / "06_qa" / "source-sentences.md"
        prompts = self.sandbox / "prompts"
        self.stamp_evidence("fixture", "align", text / "03_glossary" / "binding.md",
                            prompts / "align.md", text / "02_brief" / "brief.md",
                            self.fixture_src(text), sent)
        r = self.run_cli("fixture", "pick")
        self.assertEqual(r.rc, 0, r.text)
        sheet = (text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8")
        self.assertIn("| fable-A | FAIL |", sheet)
        self.assertIn("S1x2", sheet)
        self.assertIn("AUTO-SELECT: ds-A", sheet)

    def test_33_auto_fix_gate(self):
        text = self.text("fixg2")
        (text / "00_source").mkdir(parents=True)
        (text / "02_brief").mkdir(parents=True)
        (text / "03_glossary").mkdir(parents=True)
        (text / "06_qa").mkdir(parents=True)
        (text / "05_pass2").mkdir(parents=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        gd.mkdir(parents=True)
        for j in ("mm", "mimo", "gem"):
            (gd / f"fable-A--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (gd / f"ds-A--{j}.md").write_text("Q01|Yes|ok\nQ02|No|dropped a number\n", encoding="utf-8")
        r = self.run_cli("fixg2", "gate")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "07_fixes" / "ds-A.fixed.md").is_file())
        self.assertTrue((text / "05_pass2" / "ds-A-F.md").is_file())
        self.assertFalse((text / "07_fixes" / "fable-A.fixed.md").exists())
        self.assertFalse((text / "05_pass2" / "fable-A-F.md").exists())
        self.assertIn("No confirmed gate votes",
                      (text / "07_fixes" / "_hot" / "fable-A.flags.md").read_text(encoding="utf-8"))
        self.assertRegex((text / "07_fixes" / "_hot" / "ds-A.flags.md").read_text(encoding="utf-8"), r"(?m)^## Q02", )
        for j in ("mm", "mimo", "gem"):
            self.assertTrue((gd / f"ds-A-F--{j}.md").is_file(),
                            f"auto fix-gate did not re-gate ds-A-F ({j})")
        # Re-run with nothing changed: the per-candidate stamps must carry the
        # whole gate. Forcing every -F re-judged the repair (3 calls) on every run.
        r = self.run_cli("fixg2", "gate")
        self.assertIn("model calls 0", r.text, r.text)
        # A rebuilt repair must not inherit verdicts about the previous text.
        (text / "07_fixes" / "_hot" / "ds-A.fixed.sha").unlink(missing_ok=True)
        (gd / ".stamp" / "ds-A-F.json").unlink(missing_ok=True)
        (gd / "ds-A-F--mm.md").write_text("Q01|No|stale repair verdict\nQ02|Yes|ok\n",
                                          encoding="utf-8")
        r = self.run_cli("fixg2", "gate")
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn("stale repair verdict", (gd / "ds-A-F--mm.md").read_text(encoding="utf-8"))

    def test_34_rebuilt_f_rejudged(self):
        text = self.text("fixg3")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2/_jury/gate",
                  "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        for j in ("mm", "mimo", "gem"):
            (gd / f"fable-A--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (al / f"fable-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        (gd / "ds-A--mm.md").write_text("Q01|Yes|ok\nQ02|No|dropped a number\n", encoding="utf-8")
        (gd / "ds-A--mimo.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "ds-A--gem.md").write_text("Q01|Yes|ok\nQ02|No|dropped a number\n", encoding="utf-8")
        r = self.run_cli("fixg3", "gate")
        self.assertEqual(r.rc, 0, r.text)
        # fable-A's align verdicts were written by hand with no per-candidate
        # record: adopting them is the documented fail-open, but it must say so.
        self.assertIn("no per-candidate record", r.text)
        self.assertTrue((text / "07_fixes" / "_hot" / "ds-A.fixed.sha").is_file())
        self.assertTrue((text / "07_fixes" / "_hot" / "ds-A.fixed-text.sha").is_file())
        (gd / "ds-A-F--mm.md").write_text("Q01|Yes|ok\nQ02|No|lone repair dissent\n", encoding="utf-8")
        (gd / "ds-A-F--mimo.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "ds-A-F--gem.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        r = self.run_cli("fixg3", "fix-gate", "ds-A-F", env={"FIX_SEVERITY": "any"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("ds-A-F.flags.md", (text / "05_pass2" / "ds-A-F.md").read_text(encoding="utf-8"))
        self.assertFalse((gd / "ds-A-F--mm.md").exists())
        import hashlib
        text_hash = hashlib.sha256((text / "05_pass2" / "ds-A-F.md").read_bytes()).hexdigest()
        self.assertIn(text_hash, (text / "07_fixes" / "_hot" / "ds-A.fixed-text.sha").read_text(encoding="utf-8"))
        r = self.run_cli("fixg3", "gate")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("ds-A-F.flags.md", (text / "05_pass2" / "ds-A-F.md").read_text(encoding="utf-8"))
        self.assertNotIn("lone repair dissent", (gd / "ds-A-F--mm.md").read_text(encoding="utf-8"))
        self.assertIn("Q02|Yes|ok", (gd / "ds-A-F--mm.md").read_text(encoding="utf-8"))

    def test_35_gate_parse_guard(self):
        text = self.text("gpar5")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        r = self.run_cli("gpar5", "gate", env={"FAKE_JUDGE": "this is prose, not a verdict"})
        self.assertNotEqual(r.rc, 0, r.text)

    def test_36_reset(self):
        text = self.text("rst6")
        for d in ("00_source", "01_digest", "05_pass2", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "01_digest" / "big-pickle.md").write_text("x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("x\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("x\n", encoding="utf-8")
        (text / "APPROVALS.tsv").write_text("x\n", encoding="utf-8")
        r = self.run_cli("rst6", "reset")
        self.assertNotEqual(r.rc, 0, r.text)
        r = self.run_cli("rst6", "reset", "--yes")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "00_source" / "source.txt").is_file())
        self.assertFalse((text / "01_digest").exists())
        self.assertFalse((text / "05_pass2").exists())
        self.assertFalse((text / "APPROVALS.tsv").exists())

    @unittest.skipUnless(os.name == "posix", "symlink-based slug-escape test (POSIX-only)")
    def test_37_slug_validation(self):
        escape = self.sandbox / "escape-outside"
        (escape / "01_digest").mkdir(parents=True, exist_ok=True)
        (escape / "01_digest" / "sentinel.md").write_text("keep me\n", encoding="utf-8")
        r = self.run_cli("../escape-outside", "reset", "--yes")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue((escape / "01_digest" / "sentinel.md").is_file())
        os.symlink(escape, self.texts / "esclink")
        r = self.run_cli("esclink", "reset", "--yes")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue((escape / "01_digest" / "sentinel.md").is_file())

    # 38 -- rank: whole pick-v2 loop ----------------------------------------

    def _seed_calib_verdicts(self, text):
        """The rank3 seed's hand-written calibration verdicts (shared with test_39's restore)."""
        cal = text / "05_pass2" / "_jury" / "calib"
        cal.mkdir(parents=True, exist_ok=True)
        for j in ("mm", "mimo", "gem"):
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        for m in ("m1", "m2", "m3", "m4", "m5"):
            for j in ("mm", "mimo"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
            (cal / f"{m}--gem.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        return cal

    def _seed_rank3(self):
        text = self.text("rank3")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        for a in ("ds-A", "fable-A"):
            for j in ("mm", "mimo", "gem"):
                (gd / f"{a}--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        al = text / "05_pass2" / "_jury" / "align"
        al.mkdir(parents=True, exist_ok=True)
        for a in ("ds-A", "fable-A"):
            for j in ("mm", "mimo", "gem"):
                (al / f"{a}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        mut = text / "06_qa" / "mutants"
        mut.mkdir(parents=True, exist_ok=True)
        (mut / "KEY.md").write_text(
            "M1|negation\nM2|lexical\nM3|voice\nM4|quantity\nM5|omission\n", encoding="utf-8")
        self._seed_calib_verdicts(text)
        self.stamp_calib("rank3", text)
        for c in ("02_brief/brief.md", "03_glossary/binding.md",
                  "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("rank3", c)
        return text

    def test_38_rank_whole_loop(self):
        text = self._seed_rank3()
        r = self.run_cli("rank3", "rank", env={"FAKE_VERDICT": "WINNER|A"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / "decision-sheet.md").is_file())
        self.assertRegex((text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8"),
                         r"AUTO-SELECT|ESCALATE")
        self.assertTrue((text / "05_pass2" / "_jury" / "pairs" / "ds-A__fable-A--mm.md").is_file())
        self.assertTrue((text / "05_pass2" / "_jury" / "pairs" / "fable-A__ds-A--mm.md").is_file())
        # a baseline can never be selected, so rank must not spend gate calls on it
        for f in text.glob("05_pass2/_jury/gate/*-Z--*.md"):
            self.fail("rank judged a zero-shot baseline at the gate: " + f.name)

    def test_39_evidence_integrity_malformed_calib(self):
        text = self.text("rank3")
        cal = text / "05_pass2" / "_jury" / "calib"
        (cal / "m1--mm.md").write_text("not a verdict\n", encoding="utf-8")
        r = self.run_cli("rank3", "rank")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("calibration stale - re-judging", r.text)
        # The stale run cleared and re-judged the directory; restore the seed's
        # hand-written verdicts and re-record the stamp so the next part starts fresh.
        self._seed_calib_verdicts(text)
        self.stamp_calib("rank3", text)
        # The key is part of the stamp too.
        key = text / "06_qa" / "mutants" / "KEY.md"
        backup_key = text / "06_qa" / "mutants" / "KEY.md.bak"
        backup_key.write_text(key.read_text(encoding="utf-8"), encoding="utf-8")
        key.write_text("M1|negation changed\nM2|lexical\nM3|voice\nM4|quantity\nM5|omission\n",
                       encoding="utf-8")
        r = self.run_cli("rank3", "rank")
        self.assertIn("calibration stale - re-judging", r.text)
        backup_key.replace(key)

    def test_40_align_stamp_covers_sentence_file(self):
        text = self.text("rank3")
        sent = text / "06_qa" / "source-sentences.md"
        self.assertTrue(sent.is_file(), "rank3 did not leave a source-sentences.md to test")
        backup = text / "06_qa" / "source-sentences.md.bak"
        backup.write_text(sent.read_text(encoding="utf-8"), encoding="utf-8")
        sent.write_text("S1: a different sentence\n", encoding="utf-8")
        r = self.run_cli("rank3", "pick")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertRegex(r.text, r"STALE: align verdict evidence|coverage evidence no longer matches what was judged")
        backup.replace(sent)

    def test_41_hand_edited_cached_verdict_refused(self):
        text = self.text("rank3")
        gd = text / "05_pass2" / "_jury" / "gate"
        (gd / "ds-A--mm.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
        r = self.run_cli("rank3", "pick")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertRegex(r.text, r"STALE: gate verdict evidence|gate evidence no longer matches what was judged")
        # restore
        (gd / "ds-A--mm.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")

    def test_41b_skip_baselines_ignores_a_stale_baseline_stamp(self):
        # rank skips the reference-only -Z at gate/align, so an old baseline
        # stamp can never be refreshed. pick must not let it wedge the run:
        # the baseline is not selectable, so its evidence decides nothing.
        text = self.text("rank3")
        cand = text / "05_pass2" / "bp-Z.md"
        cand.write_text("baseline zero-shot text\n", encoding="utf-8")
        # The shared fact-QA evidence stamp records the candidate set; adding a
        # candidate invalidates it. Save it and restore it after the check so
        # the tests that reuse rank3 see the state they expect.
        evidence = text / ".deps" / "factqa-evidence.json"
        saved_evidence = evidence.read_bytes() if evidence.is_file() else None
        pairs_stamp = text / ".deps" / "pairs.json"
        saved_pairs = pairs_stamp.read_bytes() if pairs_stamp.is_file() else None
        gd = text / "05_pass2" / "_jury" / "gate"
        for j in ("mm", "mimo", "gem"):
            (gd / f"bp-Z--{j}.md").write_text("Q01|No|x\nQ02|No|y\n", encoding="utf-8")
        stamp = gd / ".stamp" / "bp-Z.json"
        self.h.dep_write(stamp, gd / "bp-Z--mm.md")
        # Re-record the shared fact-QA evidence as factqa-all would after
        # ranking this pool (the baseline carries no fact-QA files).
        self.stamp_evidence(
            "rank3", "factqa-evidence",
            text / "00_source" / "source.txt",
            text / "02_brief" / "brief.md",
            *(self.h.sandbox / "prompts" / n for n in (
                "factqa-questions.md", "factqa-answer.md", "factqa-compare.md",
                "backtranslate.md", "factqa-source-agree.md")),
            *sorted((text / "05_pass2").glob("*-[ABFZ].md")),
            *sorted((text / "06_qa" / "factqa").glob("*.md")))
        self.stamp_evidence(
            "rank3", "pairs",
            text / "02_brief" / "brief.md",
            text / "06_qa" / "questions-quality.md",
            text / "00_source" / "source.txt",
            *sorted((text / "05_pass2").glob("*-[ABFZ].md")),
            *sorted((text / "05_pass2" / "_jury" / "pairs").glob("*.md")))
        # the verdict changes after the stamp recorded it: the stamp is now stale
        with (gd / "bp-Z--mm.md").open("a", encoding="utf-8") as fh:
            fh.write("Q01|No|edited\n")
        try:
            r = self.run_cli("rank3", "pick")
            self.assertNotEqual(r.rc, 0, r.text)
            self.assertIn("gate evidence no longer matches what was judged", r.text)
            r = self.run_cli("rank3", "pick", env={"SKIP_BASELINES": "1"})
            self.assertEqual(r.rc, 0, r.text)
        finally:
            cand.unlink(missing_ok=True)
            stamp.unlink(missing_ok=True)
            for f in gd.glob("bp-Z--*.md"):
                f.unlink()
            if saved_evidence is not None:
                evidence.write_bytes(saved_evidence)
            if saved_pairs is not None:
                pairs_stamp.write_bytes(saved_pairs)

    def test_42_rank_exit_4_no_pairs_dir_not_abort(self):
        text = self.text("rank4")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "06_qa/mutants",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align", "05_pass2/_jury/calib",
                  "05_pass2/_jury/calib-align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        for j in ("mm", "mimo", "gem"):
            (gd / f"ds-A--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (al / f"ds-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            (al / f"fable-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (cala / f"parent--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            for m in ("m1", "m2", "m3", "m4", "m5"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
                (cala / f"{m}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        (gd / "fable-A--mm.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "fable-A--mimo.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "fable-A--gem.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text("M1|x\nM2|x\nM3|x\nM4|x\nM5|x\n", encoding="utf-8")
        self.stamp_calib("rank4", text)
        for c in ("02_brief/brief.md", "03_glossary/binding.md",
                  "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("rank4", c)
        r = self.run_cli("rank4", "rank")
        self.assertNotEqual(r.rc, 1, r.text)
        self.assertIn("rank: pick (round 2)", r.text)
        self.assertNotIn("rank: gate (round 5)", r.text)
        self.assertNotIn("== rank: factqa-all ==", r.text)
        gate_line = r.text.find("== rank: gate (round 1) ==")
        fqa_line = r.text.find("== rank: factqa-all (round 1) ==")
        self.assertTrue(gate_line >= 0 and fqa_line >= 0 and gate_line < fqa_line,
                        f"rank must gate before fact-QA (gate {gate_line}, factqa {fqa_line})")

    def test_43_rank_refuses_without_calibration(self):
        text = self.text("rank3")
        key = text / "06_qa" / "mutants" / "KEY.md"
        backup = text / "06_qa" / "mutants" / "KEY.md.keep"
        backup.write_text(key.read_text(encoding="utf-8"), encoding="utf-8")
        key.unlink()
        r = self.run_cli("rank3", "rank")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("no calibration yet", r.text)
        backup.replace(key)
        # make m1 invisible to the gate: all three judges pass it -> calib FAILS
        for j in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "calib" / f"m1--{j}.md").write_text(
                "Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        r = self.run_cli("rank3", "rank")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("calibration FAILED", r.text)

    def test_44_rank_rejudges_stale_calib(self):
        text = self.text("rank23")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "05_pass2/_jury/calib", "05_pass2/_jury/calib-align",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        for a in ("ds-A", "fable-A"):
            for j in ("mm", "mimo", "gem"):
                (gd / f"{a}--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
                (al / f"{a}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text("M1|negation\nM2|lexical\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("parent\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "m1.md").write_text("m1\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "m2.md").write_text("m2\n", encoding="utf-8")
        for j in ("mm", "mimo", "gem"):
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (cala / f"parent--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            for m in ("m1", "m2"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
                (cala / f"{m}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        # record the calib stamps against the CURRENT inputs, then change the source
        self.stamp_calib("rank23", text)
        (text / "00_source" / "source.txt").write_text("Source francais changed.\n", encoding="utf-8")
        for c in ("02_brief/brief.md", "03_glossary/binding.md",
                  "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("rank23", c)
        r = self.run_cli("rank23", "rank")
        self.assertIn("calibration stale - re-judging", r.text)
        self.assertIn("clearing", r.text)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("calibration FAILED", r.text)

    def test_45_factqa_split_rerun(self):
        text = self.text("factqa24")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "06_qa/factqa", "05_pass2/_jury/gate", "05_pass2/_jury/align",
                  "05_pass2/_jury/calib", "05_pass2/_jury/calib-align",
                  "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        for a in ("ds-A", "fable-A"):
            for j in ("mm", "mimo", "gem"):
                (gd / f"{a}--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
                (al / f"{a}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: Red.\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source2.md").write_text("Q1: Red.\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.cmp.md").write_text("Q1|DIFF|A: red / B: blue\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.cmp2.md").write_text("Q1|DIFF|A: red / B: blue\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "fable-A.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        fj = text / "05_pass2" / "_jury" / "factqa"
        (fj / "ds-A--mm.md").write_text("Q01|Maybe|unsure\n", encoding="utf-8")
        (fj / "ds-A--mimo.md").write_text("Q01|No|contradicts source\n", encoding="utf-8")
        (fj / "ds-A--gem.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text("M1|x\nM2|x\nM3|x\nM4|x\nM5|x\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("parent\n", encoding="utf-8")
        for m in ("m1", "m2", "m3", "m4", "m5"):
            (text / "06_qa" / "mutants" / f"{m}.md").write_text(f"{m}\n", encoding="utf-8")
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        for j in ("mm", "mimo", "gem"):
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (cala / f"parent--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            for m in ("m1", "m2", "m3", "m4", "m5"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
                (cala / f"{m}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        sent = text / "06_qa" / "source-sentences.md"
        sent.write_text("S1: test sentence\n", encoding="utf-8")
        src = text / "00_source" / "source.txt"
        brief = text / "02_brief" / "brief.md"
        glos = text / "03_glossary" / "binding.md"
        qfile = text / "06_qa" / "questions-quality.md"
        cand = [text / "05_pass2" / "ds-A.md", text / "05_pass2" / "fable-A.md"]
        fq = text / "06_qa" / "factqa"
        fqev = [fq / "ds-A.cmp.md", fq / "ds-A.cmp2.md", fq / "fable-A.cmp.md"]
        prompts = self.sandbox / "prompts"
        self.stamp_evidence("factqa24", "gate", qfile, brief, glos,
                            prompts / "judge-fidelity.md", src)
        self.stamp_evidence("factqa24", "align", glos, prompts / "align.md", brief, src, sent)
        self.stamp_evidence("factqa24", "factqa-evidence", src, brief,
                            prompts / "factqa-questions.md", prompts / "factqa-answer.md",
                            prompts / "factqa-compare.md", prompts / "backtranslate.md",
                            prompts / "factqa-source-agree.md", *cand, *fqev)
        self.stamp_calib("factqa24", text)
        for c in ("02_brief/brief.md", "03_glossary/binding.md",
                  "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("factqa24", c)
        r = self.run_cli("factqa24", "pick")
        self.assertEqual(r.rc, 4, r.text)
        self.assertIn("fqa rerun needed: ds-A", r.text)
        r = self.run_cli("factqa24", "rank")
        self.assertIn("factqa-adjudicate 2 for ds-A", r.text)
        self.assertTrue((fj / "ds-A--mm-r2.md").is_file())
        self.assertEqual(r.rc, 0, r.text)
        self.assertRegex((text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8"),
                         r"AUTO-SELECT|ESCALATE")

    def test_46_later_round_repair_is_progress(self):
        text = self.text("rank25")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "06_qa/factqa", "05_pass2/_jury/gate", "05_pass2/_jury/align",
                  "05_pass2/_jury/calib", "05_pass2/_jury/calib-align",
                  "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        for j in ("mm", "mimo", "gem"):
            (gd / f"fable-A--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (al / f"fable-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            (al / f"ds-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        (gd / "ds-A--mm.md").write_text("Q01|No|lone dissent\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "ds-A--mimo.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (gd / "ds-A--gem.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: Red.\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source2.md").write_text("Q1: Red.\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.cmp.md").write_text("Q1|DIFF|A: red / B: blue\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.cmp2.md").write_text("Q1|DIFF|A: red / B: blue\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "fable-A.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text("M1|x\nM2|x\nM3|x\nM4|x\nM5|x\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("parent\n", encoding="utf-8")
        for m in ("m1", "m2", "m3", "m4", "m5"):
            (text / "06_qa" / "mutants" / f"{m}.md").write_text(f"{m}\n", encoding="utf-8")
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        for j in ("mm", "mimo", "gem"):
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (cala / f"parent--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            for m in ("m1", "m2", "m3", "m4", "m5"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
                (cala / f"{m}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        self.stamp_calib("rank25", text)
        for c in ("02_brief/brief.md", "03_glossary/binding.md",
                  "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("rank25", c)
        r = self.run_cli("rank25", "rank")
        g2line = r.text.find("rank: gate 2 for ds-A")
        p2line = r.text.find("rank: pick (round 2)")
        self.assertTrue(g2line >= 0 and p2line >= 0 and p2line < g2line,
                        "rank25 did not defer the gate rerun to round 2: " + r.text[-2000:])
        self.assertIn("rank: pick (round 3)", r.text)
        self.assertNotIn("no progress", r.text)

    def test_47_fix_gate_hard_checks(self):
        text = self.text("term26")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2/_jury/gate",
                  "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("widget\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A with the widget.\n", encoding="utf-8")
        (text / "05_pass2" / "fable-A.md").write_text("candidate fable A.\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        for j in ("mm", "mimo", "gem"):
            (gd / f"ds-A--{j}.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
            (gd / f"fable-A--{j}.md").write_text("Q01|Yes|ok\n", encoding="utf-8")
            (al / f"ds-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            (al / f"fable-A--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        r = self.run_cli("term26", "fix-gate", "fable-A")
        self.assertEqual(r.rc, 0, r.text)
        self.assertRegex((text / "07_fixes" / "_hot" / "fable-A.flags.md").read_text(encoding="utf-8"), r"(?m)^## TERM: widget", )
        self.assertTrue((text / "05_pass2" / "fable-A-F.md").is_file())

    def test_48_digest_brief_chain(self):
        text = self.text("prod4")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        r = self.run_cli("prod4", "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "02_brief" / "brief.md").is_file())
        self.assertIn("FAKE:example/alpha-flash",
                      (text / "02_brief" / "brief.md").read_text(encoding="utf-8"))

    def test_49_produce_requires_approvals(self):
        r = self.run_cli("prod4", "produce")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("needs approval", r.text)
        self.approve("prod4", "02_brief/brief.md")
        self.approve("prod4", "03_glossary/binding.md")

    def test_50_produce_pass1_pass2_baseline(self):
        r = self.run_cli("prod4", "produce")
        self.assertEqual(r.rc, 0, r.text)
        text = self.text("prod4")
        for e in ("bp", "ds", "fable"):
            self.assertTrue((text / "04_pass1" / f"draft-{e}.md").is_file())
            self.assertTrue((text / "05_pass2" / f"{e}-A.md").is_file())
            self.assertTrue((text / "05_pass2" / f"{e}-B.md").is_file())
            self.assertTrue((text / "05_pass2" / f"{e}-Z.md").is_file())

    def test_50a_produce_resumes_instead_of_resampling(self):
        """A second produce on unchanged inputs must not rewrite the candidates.

        Re-sampling on every restart silently changes the text and invalidates the
        align/gate/pair verdicts already bought; --force is the deliberate re-roll.
        """
        text = self.text("prod4b")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        self.approve("prod4b", "02_brief/brief.md")
        self.approve("prod4b", "03_glossary/binding.md")

        r = self.run_cli("prod4b", "produce")
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn("skipping", r.text)
        draft = text / "05_pass2" / "ds-A.md"
        before = draft.read_text(encoding="utf-8")

        r = self.run_cli("prod4b", "produce")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("candidates are current", r.text)
        self.assertEqual(draft.read_text(encoding="utf-8"), before)

        r = self.run_cli("prod4b", "produce", "--force")
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn("candidates are current", r.text)

    def test_50b_produce_rebuilds_when_an_output_is_missing(self):
        text = self.text("prod4c")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        self.approve("prod4c", "02_brief/brief.md")
        self.approve("prod4c", "03_glossary/binding.md")
        self.assertEqual(self.run_cli("prod4c", "produce").rc, 0)

        (text / "05_pass2" / "ds-A.md").unlink()
        r = self.run_cli("prod4c", "produce")
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn("candidates are current", r.text)
        self.assertTrue((text / "05_pass2" / "ds-A.md").is_file())

    def test_51_mutate_calib_chain(self):
        text = self.text("prod4")
        (text / "05_pass2" / "_jury" / "calib").mkdir(parents=True, exist_ok=True)
        (text / "05_pass2" / "_jury" / "calib-align").mkdir(parents=True, exist_ok=True)
        cal = text / "05_pass2" / "_jury" / "calib"
        cala = text / "05_pass2" / "_jury" / "calib-align"
        for j in ("mm", "mimo", "gem"):
            (cal / f"parent--{j}.md").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (cala / f"parent--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
            for m in ("m1", "m2", "m3", "m4", "m5"):
                (cal / f"{m}--{j}.md").write_text("Q01|No|x\nQ02|Yes|ok\n", encoding="utf-8")
                (cala / f"{m}--{j}.md").write_text("S1|OK|\n", encoding="utf-8")
        mutants = (
            "=== M1 ===\na\n=== M2 ===\na\n=== M3 ===\na\n=== M4 ===\na\n=== M5 ===\na\n"
            "=== KEY ===\nM1|negation")
        # The seeded verdicts describe a mutant set that mutate is about to replace,
        # so the chain re-derives calibration rather than adopting them: the mutants
        # must carry a planted fault for the fresh judgement to catch.
        r = self.run_cli("prod4", "mutate", str(text / "05_pass2" / "ds-A.md"),
                     env={"FAKE_VERDICT": mutants,
                          "FAKE_FAULT_PATH": "/06_qa/mutants/m"})
        self.assertEqual(r.rc, 0, r.text)
        mut = text / "06_qa" / "mutants"
        self.assertTrue((mut / "KEY.md").is_file())
        self.assertTrue((mut / "m1.md").is_file())
        self.assertTrue((mut / "parent.md").is_file())
        self.assertTrue((cal / "parent--mm.md").is_file())

    def test_52_run_summary(self):
        r = self.run_cli("fixture", "digest")
        self.assertIn("== run summary: digest (fixture) ==", r.text)
        self.assertIn("est cost", r.text)

    def test_53_review_and_approve_stay_quiet(self):
        r = self.run_cli("fixture", "review")
        self.assertNotIn("run summary", r.text)
        r = self.run_cli("fixture", "approve", "02_brief/brief.md")
        self.assertNotIn("run summary", r.text)

    def _check_home(self):
        """A hermetic HOME with the two runner agents, so the check phase's
        setup section does not depend on the host's ~/.config."""
        home = self.h.tmp / "home-check"
        agent = home / ".config" / "opencode" / "agent"
        agent.mkdir(parents=True, exist_ok=True)
        (agent / "headless.md").write_text("# headless\n", encoding="utf-8")
        (agent / "headless-strict.md").write_text("# headless-strict\n", encoding="utf-8")
        return home

    def test_54_check_phase_reports_and_never_writes(self):
        text = self.text("check1")
        (text / "02_brief").mkdir(parents=True, exist_ok=True)
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        home = self._check_home()
        env = {"HOME": str(home)}
        self.approve("check1", "02_brief/brief.md")
        before = {p: (p.read_bytes() if p.is_file() else None) for p in text.rglob("*") if p.is_file()}
        r = self.run_cli("check1", "check", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("check: OK", r.text)
        self.assertIn("1 approvals current", r.text)
        self.assertIn("next: ", r.text)
        after = {p: (p.read_bytes() if p.is_file() else None) for p in text.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "check must not write to the text directory")

    def test_54b_check_fails_on_a_stale_approval(self):
        text = self.text("check2")
        (text / "02_brief").mkdir(parents=True, exist_ok=True)
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        home = self._check_home()
        env = {"HOME": str(home)}
        self.approve("check2", "02_brief/brief.md")
        (text / "02_brief" / "brief.md").write_text("# brief edited\n", encoding="utf-8")
        r = self.run_cli("check2", "check", env=env)
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("check: FAIL", r.text)
        self.assertIn("stale", r.text)

    def test_54c_review_next_hint_is_opt_in(self):
        home = self._check_home()
        env = {"HOME": str(home)}
        r = self.run_cli("fixture", "review", env=env)
        self.assertNotIn("next: ", r.text)
        r = self.run_cli("fixture", "review", "--next", env=env)
        self.assertIn("next: ", r.text)

    # 54 -- winner finalisation: critique -> polish (regression) -> publish ----

    def _fin8_seed(self, slug="fin8"):
        text = self.text(slug)
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align",
                  "09_final", "08_shadow"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n## 10. Context note\nloaded material.\n", encoding="utf-8")
        (text / "02_brief" / "ucp-list.md").write_text("# ucp\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        # A real candidate carries more than two words: the fixture critiques
        # below quote several distinct spans, all locatable here - phantom
        # quotes are dropped from the polish list at intake, so an unlocatable
        # fixture span would silently vanish from the merged list.
        (text / "05_pass2" / "ds-A.md").write_text(
            "winner text\nthe winner arrived\nsome text follows\n", encoding="utf-8")
        (text / "09_final" / "target.md").write_text("original winner\n", encoding="utf-8")
        for j in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "gate" / f"ds-A-P--{j}.md").write_text(
                "Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "align" / f"ds-A-P--{j}.md").write_text(
                "S1|OK|\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A-P.bt.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A-P.ans.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A-P.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        (text / "08_shadow" / "model.txt").write_text(
            INDEP_SHADOW + "\n", encoding="utf-8")
        self.h.dep_write(
            text / "08_shadow" / "dep.json",
            text / "00_source" / "source.txt",
            text / "02_brief" / "brief.md",
            text / "03_glossary" / "binding.md",
            self.h.sandbox / "prompts" / "shadow.md",
            text / "08_shadow" / "model.txt",
            text / "08_shadow" / "independent.md",
        )
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve(slug, rel)
        seed_idiom_audit(text, text / "05_pass2" / "ds-A.md")
        return text

    def test_54a_idiom_audit_retries_a_short_calibration_draw(self):
        """One missing item on the first draw must not fail the gate.

        A judge is a sampling process: Qwen passed the same fixture 8/8 and then
        missed one item minutes later on an unchanged file. The phase takes a
        second sample, and the header must describe the file that survived.
        """
        text = self._fin8_seed("fin8a")
        counter = text / "07_fixes"
        counter.mkdir(parents=True, exist_ok=True)
        env = {"FAKE_IDIOM_CALIB_FIRST_MISS": "1",
               "FAKE_IDIOM_CALIB_COUNTER": str(counter)}
        r = self.run_cli("fin8a", "idiom-audit", "ds-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("missed on the first sample", r.text)
        audit = (text / "07_fixes" / "idiom" / "audit.md").read_text(encoding="utf-8")
        self.assertIn("calib: example/golf-flash PASS", audit)
        self.assertIn("calib: example/delta-flash PASS", audit)
        # the surviving calibration output is the second draw: all 8 faults
        self.assertEqual(audit.count("IDIOM"), 0)  # the audit body is clean
        calib = (text / "07_fixes" / "idiom" / "calib.md").read_text(encoding="utf-8")
        self.assertNotIn("FAIL", calib)

    def test_54_winner_finalisation(self):
        text = self._fin8_seed()
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        counter = CD / "counter"
        # run 1 and run 2 share ONE entry (dedup) and each hold a unique one
        # (union); run 3 (the extra family) adds a third unique entry.
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM|"the winner" vs « le texte » - stilted\n', encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
            'P2|FLAT IDIOM|"some text" vs « le texte » - weak\n', encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P1|OVER-GENERALISING|"winner" vs « le texte » - generic\n', encoding="utf-8")
        counter.unlink(missing_ok=True)
        r = self.run_cli("fin8", "critique", "ds-A", env={
            "CRITIC_RUNS": "2", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(counter.read_text(encoding="utf-8"), "3", r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertRegex(critique, r"(?m)^P1\|")
        self.assertIn("the winner", critique)
        self.assertIn("some text", critique)
        self.assertIn("generic", critique)
        self.assertEqual(critique.count("winner text"), 1, "dedup failed")
        self.assertIn("merged from 3 run", critique)
        # single-run mode (CRITIC_RUNS=0, no extra) is a passthrough
        counter.unlink(missing_ok=True)
        r = self.run_cli("fin8", "critique", "ds-A", env={
            "CRITIC_RUNS": "0", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(counter.read_text(encoding="utf-8"), "1", r.text)
        self.assertTrue((text / "07_fixes" / "_critique").is_dir())
        self.approve("fin8", "07_fixes/critique.md")
        # a timeout is not retried: it is the model's own budget verdict
        TC = self.sandbox / ".critic-calls"
        TC.write_text("", encoding="utf-8")
        counter.unlink(missing_ok=True)
        r = self.run_cli("fin8", "critique", "ds-A", env={
            "FAKE_MODE": "timeout", "FAKE_CALL_LOG": str(TC),
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertEqual(len(TC.read_text(encoding="utf-8").splitlines()), 1, "a timeout was retried")
        self.assertIn("hit its timeout", r.text)
        # the union list has n entries; fix-polish must log one FIXLOG per P
        import re
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        NP = sum(1 for line in critique.splitlines() if re.match(r"^P[0-9]+\|", line))
        fixlog = "\n".join(f"P{i} - re-translated" for i in range(1, NP + 1))
        r = self.run_cli("fin8", "polish", "ds-A", env={
            "FAKE_VERDICT": f"candidate polished text\nFIXLOG\n{fixlog}"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / "ds-A-P.md").is_file())
        self.assertEqual((text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8").splitlines()[0],
                         "candidate polished text")
        self.assertNotIn(
            "FIXLOG", (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8"))
        self.assertIn("VERIFY PASS",
                      (text / "09_final" / "polish-report.md").read_text(encoding="utf-8"))
        # publish refuses without -P approval
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertNotEqual(r.rc, 0, r.text)
        self.approve("fin8", "05_pass2/ds-A-P.md")
        # the brief carries a context note, so publish also refuses without the
        # approved translator's foreword
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertNotEqual(r.rc, 0, r.text)
        # A foreword may quote the translation, not invent its wording: a phrase
        # the approved text does not contain must fail the drafting phase
        r = self.run_cli("fin8", "foreword", env={
            "FAKE_FOREWORD": 'Readers meet a phrase "not in the translated text" here.'})
        self.assertNotEqual(r.rc, 0, r.text)
        r = self.run_cli("fin8", "foreword")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "09_final" / "foreword.md").stat().st_size > 0)
        self.approve("fin8", "09_final/foreword.md")
        # missing question set: publish must refuse rather than skip the check
        q = text / "06_qa" / "questions-quality.md"
        q_off = text / "06_qa" / "questions-quality.off"
        q.replace(q_off)
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("original winner",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        q_off.replace(q)
        # an empty question set would make the gate pass vacuously
        q_bak = text / "06_qa" / "questions-quality.bak"
        q.replace(q_bak)
        q.write_text("", encoding="utf-8")
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertEqual(r.rc, 2, r.text)
        q_bak.replace(q)
        # an edited question set lapses its approval
        q_bak2 = text / "06_qa" / "questions-quality.bak2"
        q.replace(q_bak2)
        with q.open("a", encoding="utf-8") as fh:
            fh.write("\n# edited after approval\n")
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertNotEqual(r.rc, 0, r.text)
        q_bak2.replace(q)

    def test_publish_no_foreword_opt_out_is_explicit(self):
        # The brief's §10 context note normally requires an approved foreword.
        # --no-foreword is the operator's explicit per-invocation opt-out: it
        # lifts precisely that gate (and announces itself), while any unknown
        # option is still refused - the escape hatch is never guessable nor
        # silent.
        text = self._fin8_seed("finNF")
        CD = text / "crit-nf"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        r = self.run_cli("finNF", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("finNF", "07_fixes/critique.md")
        r = self.run_cli("finNF", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - re-translated"})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("finNF", "05_pass2/ds-A-P.md")
        r = self.run_cli("finNF", "publish", "ds-A")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("foreword", r.text)
        r2 = self.run_cli("finNF", "publish", "ds-A", "--no-foreword")
        self.assertNotIn("unknown option", r2.text)
        self.assertNotIn("foreword.md", r2.text)
        r3 = self.run_cli("finNF", "publish", "ds-A", "--no-forewordd")
        self.assertEqual(r3.rc, 1, r3.text)
        self.assertIn("unknown option '--no-forewordd'", r3.text)

    def test_phantom_quotes_never_reach_the_polish_list(self):
        """A finding whose quoted English is not in the candidate is dropped at
        intake with its reason printed (docs/similar-projects-review.md,
        candidate 4): the fixer must never be sent after text that is not
        there. The merge path and the single-run passthrough both go through
        the same validation."""
        text = self._fin8_seed("fin8p")
        CD = text / "crit-p"
        CD.mkdir(parents=True, exist_ok=True)
        # run 1: one real entry beside one phantom; runs 2 and 3: more phantoms
        # (CRITIC2 falls back to the roster default, so three calls happen even
        # with CRITIC2="" - the fixture supplies every file each call reads)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
            'P2|FLAT IDIOM|"a phantom passage" vs « le vide » - weak\n', encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|OVER-GENERALISING|"nowhere in sight" vs « nulle part » - generic\n',
            encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P1|FLAT IDIOM|"yet another ghost" vs « encore » - weak\n', encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        r = self.run_cli("fin8p", "critique", "ds-A", env={
            "CRITIC_RUNS": "2", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertIn("winner text", critique)
        self.assertNotIn("a phantom passage", critique)
        self.assertNotIn("nowhere in sight", critique)
        self.assertNotIn("yet another ghost", critique)
        self.assertRegex(critique, r"(?m)^P1\|")
        self.assertNotRegex(critique, r"(?m)^P2\|")
        self.assertIn("quoted English not found in the candidate: 'a phantom passage'", r.text)
        self.assertIn("quoted English not found in the candidate: 'nowhere in sight'", r.text)
        self.assertIn("quoted English not found in the candidate: 'yet another ghost'", r.text)
        self.assertRegex(r.text, r"kept 1 of 4 entries")
        # single-run passthrough: a fully hallucinated list empties out loudly,
        # never crashes, and leaves the format warning to speak for itself
        (CD / "run-1.txt").write_text(
            'P1|FLAT IDIOM|"another phantom" vs « rien » - weak\n', encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        r = self.run_cli("fin8p", "critique", "ds-A", env={
            "CRITIC_RUNS": "0", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertNotRegex(critique, r"(?m)^P[0-9]+\|")
        self.assertIn("kept 0 of 1 entries", r.text)

    def _audit_with_finding(self, text, span):
        """Swap the seeded NO-ISSUES audit for one carrying a single finding."""
        d = text / "07_fixes" / "idiom" / "audit.md"
        body = (f"IDIOM01|{span}|« la phrase fantôme »|CALQUE|"
                f"no such passage|cut the phantom reference")
        d.write_text(d.read_text(encoding="utf-8").replace("NO-ISSUES", body),
                     encoding="utf-8")

    def test_appended_idiom_finding_with_a_phantom_span_is_refused(self):
        """An audit finding whose quoted English is not in the candidate is
        appended, then dropped at intake; the finding stays OPEN and the closure
        check refuses the list - the disposition machinery alone would have
        marked it FIXED, because a present entry carries the span in its body
        regardless of what the candidate contains."""
        text = self._fin8_seed("fin8q")
        CD = text / "crit-q"
        CD.mkdir(parents=True, exist_ok=True)
        run = 'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
        (CD / "run-1.txt").write_text(run, encoding="utf-8")
        (CD / "run-2.txt").write_text(run, encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        self._audit_with_finding(text, "phantom grotto music")
        r = self.run_cli("fin8q", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("appended 1 idiom finding(s) from the audit", r.text)
        self.assertIn("dropped P2 (quoted English not found in the candidate: "
                      "'phantom grotto music')", r.text)
        self.assertIn("refusing to present a list that would publish with an "
                      "OPEN finding", r.text)
        disp = (text / "07_fixes" / "idiom" / "dispositions.md").read_text(encoding="utf-8")
        self.assertRegex(disp, r"(?m)^IDIOM01\|OPEN\|")
        # and the refused list is never presented as approvable
        self.assertNotIn("polish list in", r.text)

    def test_appended_idiom_finding_with_a_locatable_span_passes_closure(self):
        """The other half of the chain: a real audit span survives validation,
        reads FIXED, and the phase completes with the entry appended under its
        audit tag."""
        text = self._fin8_seed("fin8r")
        CD = text / "crit-r"
        CD.mkdir(parents=True, exist_ok=True)
        run = 'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
        (CD / "run-1.txt").write_text(run, encoding="utf-8")
        (CD / "run-2.txt").write_text(run, encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        self._audit_with_finding(text, "some text follows")
        r = self.run_cli("fin8r", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("appended 1 idiom finding(s) from the audit", r.text)
        self.assertNotIn("dropped P2", r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertIn("[audit: IDIOM01]", critique)
        self.assertIn('"some text follows"', critique)
        disp = (text / "07_fixes" / "idiom" / "dispositions.md").read_text(encoding="utf-8")
        self.assertRegex(disp, r"(?m)^IDIOM01\|FIXED\|P2\b")

    def test_publish_warns_on_missing_pin_without_refusing(self):
        """pins-present is advisory by contract: a required rendering that did
        not survive polish must NOT block publish, but the warning has to name
        the pin. Failure class per docs/eval-2026-12-12-verne-opencodego.md
        section 8: Verne B shipped castanets where its binding demanded
        crotales, and a planted finger-cymbals omission was seen by one judge
        in three - judges read for fluency, a presence check cannot."""
        text = self._fin8_seed("fin8s")
        CD = text / "crit-s"
        CD.mkdir(parents=True, exist_ok=True)
        # Q01 pins a gloss the polish never carried; Q02 pins wording the -P
        # holds ("candidate polished text"). Neither marker word above is a
        # polarity trigger, so both quotes are pins, not avoided forms. Set
        # before any phase runs: the polish stamp binds the question set.
        q = text / "06_qa" / "questions-quality.md"
        q.write_text('Q01|QG|keep the aside "phantom gloss" intact.\n'
                     'Q02|QG|leave the phrase "polished text" standing.\n',
                     encoding="utf-8")
        self.approve("fin8s", "06_qa/questions-quality.md")
        # "winner text" is in the seeded candidate, so the entry survives intake
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs \u00ab le texte \u00bb - flat; direction: re-solve\n',
            encoding="utf-8")
        r = self.run_cli("fin8s", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8s", "07_fixes/critique.md")
        r = self.run_cli("fin8s", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - re-translated"})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8s", "05_pass2/ds-A-P.md")
        # the seeded brief carries a context note: publish needs a foreword too
        r = self.run_cli("fin8s", "foreword")
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8s", "09_final/foreword.md")
        r = self.run_cli("fin8s", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 0, r.text)  # advisory: warns, never refuses
        self.assertIn('MISSING Q01: "phantom gloss"', r.text)
        self.assertIn("1 of 2 pinned rendering(s) present", r.text)
        self.assertNotIn("MISSING Q02", r.text)
        # the warning changed nothing about the publication itself
        self.assertIn("candidate polished text",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))

    # 55 -- publish refusals through the shadow/reader gates + reuse ---------

    def test_54b_critique_reuse_remerges_stored_runs_without_a_model_call(self):
        """A merge fix must be replayable: --reuse re-merges the stored samples
        deterministically, keeps the approved carry, and makes no model call."""
        text = self._fin8_seed("fin8b")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat\n', encoding="utf-8")
        r = self.run_cli("fin8b", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITICS": "example/golf-flash",
            "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8b", "07_fixes/critique.md")
        # A fresh finding that the stored sample raised but the first merge kept
        run1 = text / "07_fixes" / "_critique" / "run-1.md"
        run1.write_text(run1.read_text(encoding="utf-8")
                        + 'P2|FLAT IDIOM|"winner" vs « le texte » - weak\n', encoding="utf-8")
        log = self.sandbox / ".reuse-calls"
        log.write_text("", encoding="utf-8")
        r = self.run_cli("fin8b", "critique", "ds-A", "--reuse", env={
            "CRITICS": "example/golf-flash", "FAKE_CALL_LOG": str(log)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), [],
                         "reuse must not call a model")
        self.assertIn("reusing 1 existing run(s); no model call", r.text)
        self.assertIn("carrying the previously approved list forward", r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertIn("winner text", critique)
        self.assertIn('"winner"', critique)

    def test_54c_idiom_audit_reuses_cached_verdicts(self):
        text = self._fin8_seed("idiomcache")
        log = self.sandbox / ".idiom-cache-calls"
        log.write_text("", encoding="utf-8")
        env = {"FAKE_CALL_LOG": str(log)}
        r = self.run_cli("idiomcache", "idiom-audit", "ds-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        n1 = len(log.read_text(encoding="utf-8").splitlines())
        self.assertGreater(n1, 0, "idiom-audit made no calls on a fresh run")
        log.write_text("", encoding="utf-8")
        r = self.run_cli("idiomcache", "idiom-audit", "ds-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), [],
                         "idiom-audit re-bought calibration/runs on unchanged inputs")
        self.assertIn("reusing current calibration verdicts", r.text)
        self.assertIn("cached audit run", r.text)
        r = self.run_cli("idiomcache", "idiom-audit", "ds-A",
                         env={**env, "IDIOM_AUDIT_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertGreater(len(log.read_text(encoding="utf-8").splitlines()), 0,
                           "IDIOM_AUDIT_REGEN did not force fresh calls")

    def test_54d_critique_reuses_cached_runs(self):
        text = self._fin8_seed("critcache")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        log = self.sandbox / ".crit-cache-calls"
        log.write_text("", encoding="utf-8")
        env = {"CRITIC_RUNS": "1", "CRITICS": "example/golf-flash",
               "FAKE_CRITIQUE_DIR": str(CD), "FAKE_CALL_LOG": str(log)}
        r = self.run_cli("critcache", "critique", "ds-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertGreater(len(log.read_text(encoding="utf-8").splitlines()), 0)
        log.write_text("", encoding="utf-8")
        r = self.run_cli("critcache", "critique", "ds-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), [],
                         "critique re-bought its critic run on unchanged inputs")
        self.assertIn("reusing", r.text)
        self.assertIn("no model call", r.text)
        r = self.run_cli("critcache", "critique", "ds-A",
                         env={**env, "CRITIQUE_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertGreater(len(log.read_text(encoding="utf-8").splitlines()), 0,
                           "CRITIQUE_REGEN did not force a fresh sample")

    def test_55_publish_shadow_reader_gates(self):
        import hashlib, re
        text = self.text("fin8")
        FD = text / "factqa-disp"
        FD.mkdir(parents=True, exist_ok=True)
        # a missing fact-QA compare would skip the fact-QA class silently
        cmp_md = text / "06_qa" / "factqa" / "ds-A-P.cmp.md"
        cmp_off = text / "06_qa" / "factqa" / "ds-A-P.cmp.off"
        cmp_md.replace(cmp_off)
        r = self.run_cli("fin8", "publish", "ds-A")
        self.assertEqual(r.rc, 2, r.text)
        cmp_off.replace(cmp_md)
        # an unstamped shadow cannot be shown current: a refusal, not a pass
        sh_dep = text / "08_shadow" / "dep.json"
        sh_dep_off = text / "08_shadow" / "dep.off"
        sh_dep.replace(sh_dep_off)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("original winner",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        sh_dep_off.replace(sh_dep)
        # a shadow recorded against a different model cannot be shown independent
        model_txt = text / "08_shadow" / "model.txt"
        model_bak = text / "08_shadow" / "model.bak"
        model_txt.replace(model_bak)
        model_txt.write_text("example/golf-flash\n", encoding="utf-8")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        model_bak.replace(model_txt)
        # (1) the shadow consensus is required
        ind = text / "08_shadow" / "independent.md"
        ind_off = text / "08_shadow" / "independent.off"
        ind.replace(ind_off)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("original winner",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        ind_off.replace(ind)
        # (2) an unanswered reader-probe fact blocks
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "READ_PROBE_REGEN": "1",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: NOT TOLD|BASIS: none"})
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("original winner",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        # (3) every shadow disagreement needs a disposition
        (FD / "f-1.txt").write_text("Q1: red\n", encoding="utf-8")
        (FD / "f-2.txt").write_text("Q1: blue\n", encoding="utf-8")
        for f in ("counter",):
            (FD / f).unlink(missing_ok=True)
        (text / ".deps" / "shadowdiff.json").unlink(missing_ok=True)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "READ_PROBE_REGEN": "1",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("original winner",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        # a KEEP SHADOW disposition blocks adoption
        (text / "08_shadow" / "dispositions.md").write_text(
            "Q1|KEEP SHADOW|the shadow carries the fact\n", encoding="utf-8")
        self.approve("fin8", "08_shadow/dispositions.md")
        (FD / "counter").unlink(missing_ok=True)
        (text / ".deps" / "shadowdiff.json").unlink(missing_ok=True)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertEqual(r.rc, 2, r.text)
        # a KEEP TARGET disposition is required and must be approved
        (text / "08_shadow" / "dispositions.md").write_text(
            "Q1|KEEP TARGET|the source supports the target\n", encoding="utf-8")
        (FD / "counter").unlink(missing_ok=True)
        (text / ".deps" / "shadowdiff.json").unlink(missing_ok=True)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertNotEqual(r.rc, 0, "publish must refuse an unapproved disposition")
        self.approve("fin8", "08_shadow/dispositions.md")
        (FD / "counter").unlink(missing_ok=True)
        (text / ".deps" / "shadowdiff.json").unlink(missing_ok=True)
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("candidate polished text",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        self.assertIn("original winner",
                      (text / "09_final" / "target-unpolished.md").read_text(encoding="utf-8"))
        audit = (text / "09_final" / "audit.md").read_text(encoding="utf-8")
        self.assertIn("final target replaced", audit,
                      "a republish over an existing target must record the replacement")
        self.assertNotIn("final target written", audit,
                      "a republish must not describe the replacement as a fresh write")
        self.assertIn("translator's foreword published", audit)
        self.assertIn("reader probe GATE passed", audit)
        self.assertIn("shadow consensus GATE passed", audit)
        # a second publish with unchanged inputs must reuse the consensus diff
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / ".deps" / "polish.json").is_file())
        self.assertTrue((text / "09_final" / "cost-report.md").is_file())
        self.assertTrue((text / "09_final" / "cost-report.json").is_file())
        # a clean polish that never re-ran a verdict must not record the
        # optional -r2 evidence as null
        import json
        polish_stamp = json.loads((text / ".deps" / "polish.json").read_text(encoding="utf-8"))
        missing = [k for k, v in polish_stamp.items() if v is None]
        self.assertFalse(missing, f"polish stamp records an absent optional file: {missing}")
        # editing -P and re-approving must not reuse the old verdicts
        p_md = text / "05_pass2" / "ds-A-P.md"
        p_saved = text / "05_pass2" / "ds-A-P.saved"
        p_md.replace(p_saved)
        p_md.write_text("edited after regression\n", encoding="utf-8")
        self.approve("fin8", "05_pass2/ds-A-P.md")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("polish stamp is stale", r.text)
        p_saved.replace(p_md)
        self.approve("fin8", "05_pass2/ds-A-P.md")
        # the shadow text is part of its stamp
        ind_saved = text / "08_shadow" / "independent.saved"
        ind.replace(ind_saved)
        ind.write_text("edited shadow after stamping\n", encoding="utf-8")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("shadow translation predates", r.text)
        ind_saved.replace(ind)
        # polish --reuse does not re-stage the fix-polish call, but a
        # change-review FAIL is a gate, not an advisory note: polish refuses
        # instead of steering toward an approval publish would turn down
        # downstream (the run wrapper would otherwise buy foreword/shadow
        # spend against a -P that can never publish).
        r = self.run_cli("fin8", "polish", "ds-A", "--reuse", env={
            "FAKE_REVIEW_JUDGE": "C01|ADDED|brash"})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("polish refused: the change review FAILED", r.text)
        self.assertNotIn("to adopt", r.text)
        self.assertIn("CHANGE-REVIEW FAIL",
                      (text / "09_final" / "polish-report.md").read_text(encoding="utf-8"))
        self.assertEqual((text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8").splitlines()[0],
                         "candidate polished text")
        # the stamp stays bound, so publish refuses with its own precise reason
        # (the FAIL flags), not a misleading stale-stamp error
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("change review FAILED", r.text)
        # the next clean review clears the refusal (and polish --reuse still passes)
        r = self.run_cli("fin8", "polish", "ds-A", "--reuse")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("CHANGE-REVIEW PASS",
                      (text / "09_final" / "polish-report.md").read_text(encoding="utf-8"))
        # a fixer that prefixes a meta-header must have it stripped at staging
        text2 = text
        fixlog = self._fin8_fixlog(text)
        r = self.run_cli("fin8", "polish", "ds-A", "--reuse", env={
            "FAKE_VERDICT": f"**Full corrected translation**\n\ncandidate polished text\nFIXLOG\n{fixlog}"})
        self.assertNotIn("Full corrected translation",
                         (text2 / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8"))
        self.assertEqual((text2 / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8").splitlines()[0],
                         "candidate polished text")
        # protected-token gate: a republish that loses a number is refused
        pol = text / "07_fixes" / "ds-A.polished.md"
        pol.write_text(f"candidate polished text 2\nFIXLOG\n{fixlog}\n", encoding="utf-8")
        r = self.run_cli("fin8", "polish", "ds-A", "--reuse", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text 2"})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8", "05_pass2/ds-A-P.md")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text 2"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("candidate polished text 2",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        pol.write_text(f"candidate polished text\nFIXLOG\n{fixlog}\n", encoding="utf-8")
        r = self.run_cli("fin8", "polish", "ds-A", "--reuse")
        self.assertEqual(r.rc, 0, r.text)
        self.approve("fin8", "05_pass2/ds-A-P.md")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("candidate polished text 2",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        self.assertIn("LOST", (text / "09_final" / "tokens-diff.md").read_text(encoding="utf-8"))
        # an approved token allow-list lets the loss through
        allow = text / "09_final" / "tokens-allow.txt"
        allow.write_text("2\n", encoding="utf-8")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertNotEqual(r.rc, 0, "publish must refuse an unapproved token allow-list")
        self.approve("fin8", "09_final/tokens-allow.txt")
        r = self.run_cli("fin8", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual((text / "09_final" / "target.md").read_text(encoding="utf-8").splitlines()[0],
                         "candidate polished text")
        self.assertIn("protected-token diff vs previous target: clean",
                      (text / "09_final" / "audit.md").read_text(encoding="utf-8"))
        # full-auto accepts shadow disagreements as KEEP TARGET dispositions
        disp = text / "08_shadow" / "dispositions.md"
        disp.unlink(missing_ok=True)
        (text / ".deps" / "dispositions.json").unlink(missing_ok=True)
        (text / ".deps" / "shadowdiff.json").unlink(missing_ok=True)
        (FD / "counter").unlink(missing_ok=True)
        (FD / "f-1.txt").write_text("Q1: red\n", encoding="utf-8")
        (FD / "f-2.txt").write_text("Q1: blue\n", encoding="utf-8")
        r = self.run_cli("fin8", "publish", "ds-A", "--auto-dispositions", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text",
            "FAKE_FACTQA_DIR": str(FD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("KEEP TARGET", disp.read_text(encoding="utf-8"))
        self.assertIn("auto (e2e, shadow-dispositions)",
                      (text / "APPROVALS.tsv").read_text(encoding="utf-8"))
        self.assertIn("shadow dispositions auto-accepted",
                      (text / "09_final" / "audit.md").read_text(encoding="utf-8"))

    def _recheck_seed(self, slug):
        """A self-contained winner-finalisation fixture for --recheck."""
        import hashlib
        text = self.text(slug)
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align",
                  "09_final", "08_shadow", "07_fixes"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n## 10. Context note\nloaded material.\n", encoding="utf-8")
        (text / "02_brief" / "ucp-list.md").write_text("# ucp\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("winner text\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        # A hand-written critique bound to THIS candidate (same rule as the
        # critique phase: sha(candidate) in critique.sha, approvals in APPROVALS.tsv).
        (text / "07_fixes" / "critique.md").write_text(
            "P1|TOO LITERAL|\"winner text\" vs « le texte » — flat\n"
            "P2|FLAT IDIOM|\"some text\" vs « le texte » — weak\n",
            encoding="utf-8")
        (text / "07_fixes" / "critique.sha").write_text(
            hashlib.sha256((text / "05_pass2" / "ds-A.md").read_bytes()).hexdigest() + "\n",
            encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/terms.txt", "07_fixes/critique.md"):
            self.approve(slug, rel)
        return text

    def test_recheck_verifies_the_edited_p_in_place(self):
        # `polish --recheck` proves the -P exactly as it exists on disk: no
        # fixer call, no re-staging, the hand-edits survive, and the stamp
        # re-binds the edited text.
        import hashlib
        import json
        slug = "recheck9"
        text = self._recheck_seed(slug)
        fixlog = "P1 - re-translated\nP2 - re-translated"
        r = self.run_cli(slug, "polish", "ds-A", env={
            "FAKE_VERDICT": f"candidate polished text\nFIXLOG\n{fixlog}"})
        self.assertEqual(r.rc, 0, r.text)
        p = text / "05_pass2" / "ds-A-P.md"
        self.assertTrue(p.is_file())
        # hand-edit the staged -P (one word, like an operator fixing a flagged miss)
        hand_edited = "candidate polished text with a hand-edit\n"
        p.write_text(hand_edited, encoding="utf-8")
        # carry a hand-written operator section in the report
        report = text / "09_final" / "polish-report.md"
        report.write_text(report.read_text(encoding="utf-8") + "\n## hand-edits\n- one-word fix applied by hand\n",
                          encoding="utf-8")
        # a re-run with a DIFFERENT fixer output must not touch the -P
        r = self.run_cli(slug, "polish", "ds-A", "--recheck", env={
            "FAKE_VERDICT": "totally different fixer output\nFIXLOG\nP1 - re-translated\nP2 - re-translated"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("--recheck", r.text)
        self.assertEqual(p.read_text(encoding="utf-8"), hand_edited,
                         "the -P was overwritten instead of verified in place")
        # the stamp re-binds the EDITED -P (stamp keys are canonical: see
        # scores._dep_key, so look the path up the same way)
        stamp = json.loads((text / ".deps" / "polish.json").read_text(encoding="utf-8"))
        edited_hash = hashlib.sha256(p.read_bytes()).hexdigest()
        from literary_translation import deps as translation_deps
        self.assertEqual(stamp.get(translation_deps.dep_key(p)), edited_hash,
                         "polish stamp does not bind the edited -P")
        # the report regenerates but keeps the operator's hand-edits section
        final_report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("## hand-edits", final_report,
                      "the operator's hand-edits section was dropped on regeneration")
        self.assertIn("one-word fix applied by hand", final_report)

    def test_reuse_warns_and_restages_hand_edits(self):
        # --reuse deliberately re-stages the -P from the cached fixer output.
        # When the -P carries hand-edits, that overwrite must be loud - the
        # operator can then opt into --recheck instead.
        slug = "reusewarn1"
        text = self._recheck_seed(slug)
        fixlog = "P1 - re-translated\nP2 - re-translated"
        r = self.run_cli(slug, "polish", "ds-A", env={
            "FAKE_VERDICT": f"candidate polished text\nFIXLOG\n{fixlog}"})
        self.assertEqual(r.rc, 0, r.text)
        p = text / "05_pass2" / "ds-A-P.md"
        p.write_text("candidate polished text with a hand-edit\n", encoding="utf-8")
        r = self.run_cli(slug, "polish", "ds-A", "--reuse", env={
            "FAKE_VERDICT": f"candidate polished text\nFIXLOG\n{fixlog}"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("--reuse: re-staged", r.err)
        self.assertIn("--recheck", r.err)
        # the hand-edit was overwritten (the warning is honest about it)
        self.assertEqual(p.read_text(encoding="utf-8"), "candidate polished text\n")

    def test_recheck_and_reuse_are_mutually_exclusive(self):
        slug = "mutually1"
        self._recheck_seed(slug)
        r = self.run_cli(slug, "polish", "ds-A", "--recheck", "--reuse")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("mutually exclusive", r.text)

    def test_recheck_refuses_missing_p(self):
        slug = "recheck10"
        self._recheck_seed(slug)
        r = self.run_cli(slug, "polish", "ds-A", "--recheck")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("no", r.text.lower())

    def _fin8_fixlog(self, text):
        import re
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        NP = sum(1 for line in critique.splitlines() if re.match(r"^P[0-9]+\|", line))
        return "\n".join(f"P{i} - re-translated" for i in range(1, NP + 1))
    # 56 -- reader-report dispositions: every item must be accounted for ----

    def test_56_reader_report_dispositions(self):
        text = self.text("report25")
        import os
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2", "07_fixes"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(
            "Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        (text / "07_fixes" / "reader-report.md").write_text(
            "# report\nitem one <<1>> and item two <<2>>.\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md"):
            self.approve("report25", rel)
        RD = text / "runs"
        RD.mkdir(parents=True, exist_ok=True)
        counter = RD / "counter"
        (RD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"candidate text" vs « le texte » - flat; direction: re-solve\n'
            'RR<<1>>|ENTRY|\n', encoding="utf-8")
        counter.unlink(missing_ok=True)
        r = self.run_cli("report25", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(RD)})
        self.assertNotEqual(r.rc, 0, "critique must fail when a report item has no disposition")
        self.assertFalse((text / "07_fixes" / "report-dispositions.md").exists()
                         and "RR<<2>>" in (text / "07_fixes" / "report-dispositions.md").read_text(encoding="utf-8"),
                         "the dispositions table fabricated a missing item")
        (RD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"candidate text" vs « le texte » - flat; direction: re-solve\n'
            'RR<<1>>|ENTRY|\n'
            'RR<<2>>|HANDLED|the English carries it\n', encoding="utf-8")
        counter.unlink(missing_ok=True)
        r = self.run_cli("report25", "critique", "ds-A", env={
            "CRITIC_RUNS": "1", "CRITIC2": "", "FAKE_CRITIQUE_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("RR<<2>>|HANDLED|the English carries it",
                      (text / "07_fixes" / "report-dispositions.md").read_text(encoding="utf-8"))
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertRegex(critique, r"(?m)^P1\|")
        self.assertNotIn("RR<<", critique)

    # 57 -- polish robustness: failed regression, FIXLOG leak, stale binding, contested gate ----

    def _fin_seed(self, slug, cand):
        text = self.text(slug)
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align",
                  "09_final", "08_shadow"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "02_brief" / "ucp-list.md").write_text("# ucp\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text(cand + "\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "08_shadow" / "model.txt").write_text(
            INDEP_SHADOW + "\n", encoding="utf-8")
        self.h.dep_write(
            text / "08_shadow" / "dep.json",
            text / "00_source" / "source.txt",
            text / "02_brief" / "brief.md",
            text / "03_glossary" / "binding.md",
            self.h.sandbox / "prompts" / "shadow.md",
            text / "08_shadow" / "model.txt",
            text / "08_shadow" / "independent.md",
        )
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve(slug, rel)
        seed_idiom_audit(text, text / "05_pass2" / "ds-A.md")
        r = self.run_cli(slug, "critique", "ds-A", env={
            "FAKE_VERDICT": 'P1|TOO LITERAL|"candidate" vs « le texte » - flat; direction: re-solve'})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "07_fixes" / "critique.sha").is_file())
        self.approve(slug, "07_fixes/critique.md")
        return text

    def test_57_polish_robustness(self):
        # (A) failed regression: a planted majority-No gate -> polish exits 2
        text = self._fin_seed("finA", "candidate polished text")
        env = {
            "FAKE_JUDGE": "Q01|No|dropped\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - re-translated",
            "FAKE_REPAIR_TEXT": "candidate repaired polished text\nFIXLOG\nP1 - re-solved",
        }
        r = self.run_cli("finA", "polish", "ds-A", env=env)
        self.assertEqual(r.rc, 2, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("VERIFY FAIL", report)
        self.assertIn("one auto-repair pass", report)
        self.assertIn("auto-repair FIXLOG", report)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate repaired polished text", p_text.splitlines())
        self.assertNotIn("candidate polished text", p_text.splitlines())
        self.approve("finA", "05_pass2/ds-A-P.md")
        r = self.run_cli("finA", "publish", "ds-A")
        self.assertEqual(r.rc, 2, r.text)
        # a text with no context note needs no foreword (the phase is a no-op)
        r = self.run_cli("finA", "foreword")
        self.assertFalse((text / "09_final" / "foreword.md").exists(),
                         "foreword drafted for a brief with no context note")
        # (B) FIXLOG leak: a P-line inside the translation text -> fail, nothing staged
        text = self._fin_seed("finB", "candidate polished text")
        r = self.run_cli("finB", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nP1|TOO LITERAL|leaked\nFIXLOG\nP1 - x"})
        self.assertNotEqual(r.rc, 0, "polish must fail on a FIXLOG leak")
        self.assertFalse((text / "05_pass2" / "ds-A-P.md").exists(),
                         "polish staged a leaky -P")
        # (C) stale binding: candidate regenerated after the list was approved
        text = self._fin_seed("finC", "candidate polished text")
        (text / "05_pass2" / "ds-A.md").write_text(
            "the candidate was regenerated\n", encoding="utf-8")
        r = self.run_cli("finC", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - x"})
        self.assertNotEqual(r.rc, 0, "polish must refuse a critique bound to a different candidate")
        # (D) contested gate: exactly one rerun (verdicts -r2), dissent exits 3;
        #     publish adopts on the recorded human approval, with a note
        text = self._fin_seed("finD", "candidate polished text")
        env = {
            "FAKE_JUDGE": "Q01|Maybe|unsure\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - x",
        }
        r = self.run_cli("finD", "polish", "ds-A", env=env)
        self.assertEqual(r.rc, 3, r.text)
        for j in ("mm", "mimo", "gem"):
            self.assertTrue((text / "05_pass2" / "_jury" / "gate" / f"ds-A-P--{j}-r2.md").is_file(),
                            f"polish did not rerun the contested gate for {j}")
        self.assertIn("VERIFY CONTESTED",
                      (text / "09_final" / "polish-report.md").read_text(encoding="utf-8"))
        self.approve("finD", "05_pass2/ds-A-P.md")
        r = self.run_cli("finD", "publish", "ds-A", env={
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: it is a thing|BASIS: candidate polished text"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("CONTESTED", r.text)

    def test_57b_polish_auto_repairs_change_review_fail(self):
        # A change-review FAIL is a gate, not a dead end: the polish auto path
        # buys one fix-review pass, re-stages under the edit-guards, re-runs the
        # regression and accepts the repaired -P only when the review passes.
        text = self._fin_seed("finR1", "candidate polished text")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (RD / f"review-{i}.txt").write_text("FAIL\n", encoding="utf-8")
        r = self.run_cli("finR1", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate polished fixed\nFIXLOG\nC01 - reverted to the OLD wording\n",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate polished fixed", p_text)
        self.assertNotIn("candidate polished words", p_text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("change review FAIL - one auto-repair pass", r.text)
        self.assertIn("change-review auto-repair FIXLOG", report)
        self.assertIn("C01 - reverted to the OLD wording", report)
        self.assertIn("CHANGE-REVIEW PASS", report)

    def test_57c_polish_change_review_repair_still_refuses_when_review_keeps_failing(self):
        # A repair that stages cleanly but leaves the review FAILing must not be
        # accepted: the normal refusal and exit 1 stay in force.
        text = self._fin_seed("finR2", "candidate polished text")
        r = self.run_cli("finR2", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate still brash\nFIXLOG\nC01 - tried again\n",
            "FAKE_REVIEW_JUDGE": "C01|ADDED|brash"})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("polish refused: the change review FAILED", r.text)
        self.assertNotIn("to adopt", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate still brash", p_text)

    def test_57d_change_review_repair_noop_refuses_without_rebuying_verdicts(self):
        text = self._fin_seed("finR3", "candidate polished text")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (RD / f"review-{i}.txt").write_text("FAIL\n", encoding="utf-8")
        r = self.run_cli("finR3", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate polished words\nFIXLOG\nC01 - no change\n",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("change-review repair made no change", r.text)
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "3",
                         "a no-op repair must not re-buy the review verdicts")
        self.assertIn("candidate polished words",
                      (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8"))

    def test_57g_change_review_repair_cannot_undo_an_approved_polish_fix(self):
        # A change-review repair that simply reverts to OLD wording can restore
        # the very span an approved polish entry was written to remove (the
        # Ribemont run: the fix-review pass reverted four approved idiom fixes
        # and the published idiom gate then failed). Refuse the repair, keep
        # the pre-repair -P and its verdicts.
        text = self._fin_seed("finR6", "candidate old phrase here")
        crit = text / "07_fixes" / "critique.md"
        crit.write_text(
            'P1|TOO LITERAL|"old phrase" vs « vieille expression » - flat; direction: re-solve\n',
            encoding="utf-8")
        self.approve("finR6", "07_fixes/critique.md")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (RD / f"review-{i}.txt").write_text("FAIL\n", encoding="utf-8")
        r = self.run_cli("finR6", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate new phrase here\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate old phrase here\nFIXLOG\nC01 - reverted to the OLD wording\n",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("would undo approved polish fix", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate new phrase here", p_text)
        self.assertNotIn("old phrase here", p_text)
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "3",
                         "a refused repair must not re-buy the change-review verdicts")

    def test_57h_regression_repair_may_restore_a_span_a_polish_entry_removed(self):
        # A regression repair serves a gate flag or a binding term, which
        # outranks an editorial polish entry: restoring the verbatim span is
        # allowed (Ribemont: the fix-gate repair restored "measured with the
        # sunflower standard" that polish entry P20 had reworded).
        text = self._fin_seed("finR7", "candidate old phrase here")
        crit = text / "07_fixes" / "critique.md"
        crit.write_text(
            'P1|TOO LITERAL|"old phrase" vs « vieille expression » - flat; direction: re-solve\n',
            encoding="utf-8")
        self.approve("finR7", "07_fixes/critique.md")
        r = self.run_cli("finR7", "polish", "ds-A", env={
            "FAKE_JUDGE": "Q01|No|dropped\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "candidate new phrase here\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REPAIR_TEXT": "candidate old phrase here\nFIXLOG\nP1 - restored term\n"})
        self.assertNotIn("would undo approved polish fix", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate old phrase here", p_text)

    def test_57i_regression_repair_missing_term_gets_one_targeted_retry(self):
        # Ribemont 2026-12-21: the fix-gate repair restored a binding term with
        # "measured them with ..." - the exact term was still missing. The
        # repair must be checked deterministically before buying regression
        # verdicts, and re-asked once with the exact-string requirement.
        text = self._fin_seed("finR8", "candidate polished text")
        r = self.run_cli("finR8", "polish", "ds-A", env={
            "FAKE_JUDGE": "Q01|No|dropped\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - re-translated",
            "FAKE_REPAIR_TEXT": "polished text without the binding term\nFIXLOG\nP1 - re-solved",
            "FAKE_REPAIR_RETRY_TEXT": "candidate polished retry text\nFIXLOG\nP1 - restored term",
        })
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("deterministic flag(s) unresolved", r.text)
        self.assertIn("one targeted re-ask", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate polished retry text", p_text)
        self.assertNotIn("without the binding term", p_text)

    def test_57j_regression_repair_missing_term_refuses_after_one_retry(self):
        text = self._fin_seed("finR9", "candidate polished text")
        r = self.run_cli("finR9", "polish", "ds-A", env={
            "FAKE_JUDGE": "Q01|No|dropped\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - re-translated",
            "FAKE_REPAIR_TEXT": "polished text without the binding term\nFIXLOG\nP1 - re-solved",
            "FAKE_REPAIR_RETRY_TEXT": "still no binding term here\nFIXLOG\nP1 - tried",
        })
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("still leaves deterministic flag(s) unresolved", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate polished text", p_text)
        self.assertNotIn("without the binding term", p_text)

    def test_57l_noop_regression_repair_with_missing_term_still_gets_the_targeted_retry(self):
        # Ribemont 2026-12-21: the fix-gate repair returned NO-FIX and left the
        # text unchanged while the binding term was still missing. The no-op
        # refusal must not skip the targeted re-ask that names the exact string.
        text = self._fin_seed("finR12", "candidate polished text")
        r = self.run_cli("finR12", "polish", "ds-A", env={
            "FAKE_JUDGE": "Q01|No|dropped\nQ02|Yes|ok\nS1|OK|",
            "FAKE_VERDICT": "polished text without binding term\nFIXLOG\nP1 - re-translated",
            "FAKE_REPAIR_TEXT": "polished text without binding term\nFIXLOG\nP1 - NO-FIX",
            "FAKE_REPAIR_RETRY_TEXT": "candidate polished retry text\nFIXLOG\nP1 - restored term",
        })
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("one targeted re-ask", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate polished retry text", p_text)
        self.assertNotIn("without binding term", p_text)

    def test_57k_change_review_repair_missing_term_gets_one_targeted_retry(self):
        text = self._fin_seed("finR10", "candidate polished text")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (RD / f"review-{i}.txt").write_text("FAIL\n", encoding="utf-8")
        r = self.run_cli("finR10", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated",
            "FAKE_REVIEW_REPAIR_TEXT": "polished drafts without term\nFIXLOG\nC01 - tried",
            "FAKE_REPAIR_RETRY_TEXT": "candidate polished retry text\nFIXLOG\nC01 - fixed term",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("deterministic flag(s) unresolved", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate polished retry text", p_text)
        self.assertNotIn("polished drafts without term", p_text)

    def test_57m_polish_targeted_repairs_a_contested_change_review(self):
        # A lone dissent (one judge ADDED, two OK) is not a refusal, but it is
        # not silent either: polish buys one targeted fix-review pass and
        # re-buys the review; when the fresh verdicts clear the -P, adoption
        # proceeds with no waiver and no residual-dissent note.
        text = self._fin_seed("finR13", "candidate rough text")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        # Round 1: mm dissents, mimo and gem pass -> CONTESTED.
        (RD / "review-1.txt").write_text("C01|ADDED|too rough\n", encoding="utf-8")
        (RD / "review-2.txt").write_text("C01|OK|fine\n", encoding="utf-8")
        (RD / "review-3.txt").write_text("C01|OK|fine\n", encoding="utf-8")
        r = self.run_cli("finR13", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": ("candidate smoothed wording\n"
                                        "FIXLOG\nC01 - repaired to the source degree\n"),
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("change review CONTESTED - one targeted repair pass", r.text)
        self.assertNotIn("still records a lone dissent", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate smoothed wording", p_text)
        self.assertNotIn("candidate polished words", p_text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("change-review auto-repair FIXLOG", report)
        self.assertIn("C01 - repaired to the source degree", report)
        self.assertIn("CHANGE-REVIEW PASS", report)
        # The second round's verdicts were really bought (six judge calls), not
        # assumed from the first round's clean-looking tail.
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "6")

    def test_57n_contested_change_review_survives_the_repair_for_the_operator(self):
        # When the fresh review still records the dissent, the repaired text is
        # kept but the contest is not cleared silently: the note steers the
        # operator to the report before adopting (full-auto still waives at
        # approval; --gated still stops there).
        text = self._fin_seed("finR14", "candidate rough text")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        dissent = "C01|ADDED|still too rough\n"
        ok = "C01|OK|fine\n"
        for i, v in enumerate((dissent, ok, ok, dissent, ok, ok), start=1):
            (RD / f"review-{i}.txt").write_text(v, encoding="utf-8")
        r = self.run_cli("finR14", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished words\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate smoother wording\nFIXLOG\nC01 - softened\n",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("change review CONTESTED - one targeted repair pass", r.text)
        self.assertIn("still records a lone dissent", r.text)
        flags = (text / "07_fixes" / "_hot" / "ds-A-P.review-flags.md").read_text(encoding="utf-8")
        self.assertIn("(CONTESTED)", flags.splitlines()[0])
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate smoother wording", p_text)
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "6")

    def test_57o_contested_repair_cannot_undo_an_approved_polish_fix(self):
        # The undo protection of the FAIL seam covers the contested one too: a
        # targeted repair that reverts to OLD wording an approved polish entry
        # removed is refused, and the pre-repair -P and its verdicts stand.
        text = self._fin_seed("finR15", "candidate old phrase here")
        crit = text / "07_fixes" / "critique.md"
        crit.write_text(
            'P1|TOO LITERAL|"old phrase" vs « vieille expression » - flat; direction: re-solve\n',
            encoding="utf-8")
        self.approve("finR15", "07_fixes/critique.md")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        (RD / "review-1.txt").write_text("C01|ADDED|too rough\n", encoding="utf-8")
        (RD / "review-2.txt").write_text("C01|OK|fine\n", encoding="utf-8")
        (RD / "review-3.txt").write_text("C01|OK|fine\n", encoding="utf-8")
        r = self.run_cli("finR15", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate new phrase here\nFIXLOG\nP1 - re-translated\n",
            "FAKE_REVIEW_REPAIR_TEXT": "candidate old phrase here\nFIXLOG\nC01 - reverted\n",
            "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("would undo approved polish fix", r.text)
        self.assertIn("still records a lone dissent", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("candidate new phrase here", p_text)
        self.assertNotIn("old phrase here", p_text)
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "3",
                         "a refused repair must not re-buy the change-review verdicts")

    def test_57e_polish_content_filter_stops_without_auto_repair(self):
        text = self._fin_seed("finR4", "candidate polished text")
        r = self.run_cli("finR4", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - x",
            "FAKE_CONTENT_FILTER_MODEL": "golf-flash"})
        self.assertEqual(r.rc, 76, r.text)
        self.assertIn("provider content filter", r.text)
        self.assertIn("no auto-repair", r.text)
        self.assertFalse((text / "07_fixes" / "ds-A.repair.md").exists(),
                         "content filter must not trigger the regression auto-repair")
        self.assertFalse((text / "07_fixes" / "ds-A.polished.repair.md").exists())

    def test_57f_polish_content_filter_uses_fallback_judge_and_records_it(self):
        text = self._fin_seed("finR5", "candidate polished text")
        r = self.run_cli("finR5", "polish", "ds-A", env={
            "FAKE_VERDICT": "candidate polished text\nFIXLOG\nP1 - x",
            "FAKE_CONTENT_FILTER_MODEL": "golf-flash",
            "JUDGE_FALLBACK_MODEL": "example/hotel-flash"})
        self.assertEqual(r.rc, 0, r.text)
        v = text / "05_pass2" / "_jury" / "gate" / "ds-A-P--mm.md"
        self.assertTrue(v.is_file())
        text_v = v.read_text(encoding="utf-8")
        self.assertIn("# judge-fallback: example/hotel-flash answered for mm on judge-fidelity",
                      text_v)
        self.assertIn("fallback judge example/hotel-flash answered", r.text)
        # The fact-QA backtranslation was also refused for mm and handled by
        # the fallback; its provenance is a sidecar so the attached text stays clean.
        bt = text / "06_qa" / "factqa" / "ds-A-P.bt.md"
        self.assertTrue(bt.is_file())
        self.assertNotIn("# judge-fallback:", bt.read_text(encoding="utf-8"))
        self.assertIn("example/hotel-flash", (text / "06_qa" / "factqa" /
                                                "ds-A-P.bt.md.fallback.txt").read_text(encoding="utf-8"))

    # 58 -- polish cycles: single cap + advisory-only re-critique ------------

    def _seed_polish_cycle(self, slug):
        import hashlib
        text = self.text(slug)
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align", "09_final", "07_fixes"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "02_brief" / "ucp-list.md").write_text("# ucp\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("winner\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("the winner text here\n", encoding="utf-8")
        for j in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "gate" / f"ds-A-P--{j}.md").write_text(
                "Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "align" / f"ds-A-P--{j}.md").write_text(
                "S1|OK|\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve(slug, rel)
        critique = text / "07_fixes" / "critique.md"
        critique.write_text('P1|TOO LITERAL|"the winner text" vs « le texte » - flat\n',
                            encoding="utf-8")
        sha = hashlib.sha256((text / "05_pass2" / "ds-A.md").read_bytes()).hexdigest()
        (text / "07_fixes" / "critique.sha").write_text(sha + "\n", encoding="utf-8")
        self.approve(slug, "07_fixes/critique.md")
        return text

    def test_58_polish_cycles(self):
        # (E) advisory re-critique finds only already-applied entries -> clean
        text = self._seed_polish_cycle("finE")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (CD / f"run-{i}.txt").write_text(
                'P1|TOO LITERAL|"the winner text" vs « le texte » - flat\n', encoding="utf-8")
        PDE = text / "pol"
        PDE.mkdir(parents=True, exist_ok=True)
        (PDE / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("finE", "polish", "ds-A", env={
            "POLISH_ADVISORY": "1", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PDE)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertRegex(report, r"(?m)^cycles: 1 \(single-cycle cap")
        self.assertIn("advisory re-critique: none (clean)", report)
        self.assertEqual((PDE / "counter").read_text(encoding="utf-8"), "1", r.text)
        # (F) advisory re-critique finds a NEW, still-present entry -> surfaced,
        #     NOT applied
        text = self._seed_polish_cycle("finF")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (CD / f"run-{i}.txt").write_text(
                'P1|TOO LITERAL|"the winner text" vs « le texte » - flat\n'
                'P2|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PDF = text / "pol"
        PDF.mkdir(parents=True, exist_ok=True)
        (PDF / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        (PDF / "fix-2.txt").write_text(
            "the winner stands fully reworked now\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("finF", "polish", "ds-A", env={
            "POLISH_ADVISORY": "1", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PDF)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("advisory re-critique:", report)
        self.assertIn("NOT applied", report)
        self.assertIn('P1|RHYTHM|"rewritten here"', report)
        self.assertEqual((PDF / "counter").read_text(encoding="utf-8"), "1", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertNotIn("stands fully reworked", p_text)
        # (G) POLISH_ADVISORY=0: no re-critique calls at all
        text = self._seed_polish_cycle("finG")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        PDG = text / "pol"
        PDG.mkdir(parents=True, exist_ok=True)
        (PDG / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("finG", "polish", "ds-A", env={
            "POLISH_ADVISORY": "0", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PDG)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertFalse((CD / "counter").exists(), "POLISH_ADVISORY=0 must skip re-critique calls")
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("advisory re-critique: skipped", report)
        self.assertEqual((PDG / "counter").read_text(encoding="utf-8"), "1", r.text)

    # -- refinement loop (item 1 of docs/quality-improvements-plan.md) --------
    # POLISH_MAX_ROUNDS >= 2 opts into the bounded refinement loop: re-critique
    # the -P, and while new unsatisfied findings remain and the round/call budget
    # holds, rework the -P (regression re-checked each round). The stop conditions
    # are proved here; the run-wrapper e2e follows in TestRunPhase.

    def test_polish_loop_rounds(self):
        # Round 1 re-critique finds a new finding; the rework applies (regression
        # clean); round 2 re-critique is clean -> the loop stops on the clean
        # re-critique with the reworked -P and a per-round report history.
        text = self._seed_polish_cycle("loopA")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        # Round 1 re-critique: a new finding against the -P the fixer will stage
        # ("the winner text was rewritten here"); "rewritten here" is present and
        # the RHYTHM/"rewritten here" pair is not in the approved critique list.
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        # Round 2 re-critique: the original entry is already applied -> filtered
        # -> clean, so the loop stops.
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(
                'P1|TOO LITERAL|"the winner text" vs « le texte » - flat\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "the winner text reworked again\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopA", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 2 (POLISH_MAX_ROUNDS=2; 1 rework(s) applied; "
                      "stop: clean re-critique)", report)
        self.assertIn("round 1: 1 new, unsatisfied finding(s); rework applied (regression rc 0)",
                      report)
        self.assertIn("round 1 diff (previous -P -> reworked -P):", report)
        self.assertIn("round 2: re-critique clean (no new findings)", report)
        self.assertIn("cycles: 2 (1 reworked, cap 2)", report)
        # The -P is the round-1 rework; one fixer call per rework round.
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text reworked again", p_text)
        self.assertNotIn("was rewritten here", p_text)
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        self.assertEqual((CD / "counter").read_text(encoding="utf-8"), "4", r.text)
        # The polish stamp is re-bound to the reworked -P.
        self.assertTrue((text / ".deps" / "polish.json").is_file())

    def test_polish_loop_round_cap(self):
        # POLISH_MAX_ROUNDS=2: the round-1 rework applies, the round-2 re-critique
        # finds a new finding, but the round cap stops the loop (no second rework).
        text = self._seed_polish_cycle("loopB")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        # Round 2 re-critique: a new finding against the round-1-reworked -P
        # ("the winner text reworked again"); "reworked again" is present and new.
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"reworked again" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "the winner text reworked again\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopB", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 2 (POLISH_MAX_ROUNDS=2; 1 rework(s) applied; "
                      "stop: round cap reached (POLISH_MAX_ROUNDS=2))", report)
        self.assertIn("round 2: 1 new, unsatisfied finding(s); not reworked", report)
        # Only one rework consumed a fixer file; the -P is the round-1 rework.
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text reworked again", p_text)

    def test_polish_loop_deadlock(self):
        # A rework that fails leaves the next re-critique repeating the same
        # finding (its quoted span is still present, so the filter keeps it):
        # the loop stops on the recurrence instead of spending the round budget
        # on a complaint rework cannot settle. docs/similar-projects-review.md,
        # candidate 1. POLISH_MAX_ROUNDS=3 so the cap cannot preempt the stop.
        # (unique slug: _seed_polish_cycle reseeds files but not the whole tree,
        # so two tests must not share one slug's directory)
        text = self._seed_polish_cycle("loopK")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        finding = 'P1|RHYTHM / REGISTER|"rewritten here" vs « le texte » - stilted\n'
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(finding, encoding="utf-8")
        # Round 2 re-critique: the SAME finding survives the round-1 rework.
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(finding, encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        # The round-1 rework keeps the criticized phrase intact (the fixer
        # failed): "rewritten here" is still present, so the filter keeps the
        # round-2 repetition alive and the deadlock check can see it.
        (PD / "fix-2.txt").write_text(
            "the winner text was rewritten here, still dragging\nFIXLOG\nP1 - re-translated\n",
            encoding="utf-8")
        (PD / "fix-3.txt").write_text(
            "SHOULD NEVER BE STAGED\nFIXLOG\nP1 - nope\n", encoding="utf-8")
        r = self.run_cli("loopK", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "3", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("stop: deadlock:", report)
        self.assertIn("DEADLOCK - repeats round 1's finding", report)
        self.assertIn("kept last clean -P for human review", report)
        # One rework only: fix-2 consumed by the round-1 rework, fix-3 never reached.
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        self.assertEqual((CD / "counter").read_text(encoding="utf-8"), "4", r.text)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("still dragging", p_text)
        self.assertNotIn("SHOULD NEVER BE STAGED", p_text)

    def test_polish_loop_edit_guards_reject_leaky_rework(self):
        # The round-2 rework copies a >=6-word run of the French source verbatim
        # into the English -P: scores.py's edit-guards reject it at the staging
        # seam, the loop restores the last clean -P and stops. docs/similar-
        # projects-review.md, candidate 3. POLISH_MAX_ROUNDS=3 so neither the
        # cap nor the call budget can preempt the rejection. (unique slug: see
        # the comment in test_polish_loop_deadlock)
        text = self._seed_polish_cycle("loopL")
        # A source carrying a long French run for the leak to copy: the seed's
        # two-word source cannot produce a GUARD_LEAK_RUN-sized match.
        (text / "00_source" / "source.txt").write_text(
            "Le vieux jardinier marchait le long du fleuve chaque soir quand la brune montait.\n",
            encoding="utf-8")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        # Round-1 re-critique: a new finding against the -P the fixer will stage
        # ("rewritten here" is present in it and absent from the approved list).
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        # Round-2 re-critique: a DIFFERENT span, still present in the round-1
        # rework, so the recurrence detector does not fire and the loop proceeds
        # to the second rework - the one the guards will reject.
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"old rendering" vs « la phrase » - stiff\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "the winner stands fully corrected beyond the old rendering\nFIXLOG\nP1 - re-translated\n",
            encoding="utf-8")
        # The rejected rework: keeps the required term but copies nine consecutive
        # source words verbatim into the English text.
        (PD / "fix-3.txt").write_text(
            "the winner stands corrected - le vieux jardinier marchait le long du fleuve chaque soir\n"
            "FIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopL", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "3", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("stop: edit-guards rejected the rework - kept last clean -P", report)
        self.assertIn("edit-guards rejected", r.text)
        # All three fixer files were consumed; the third was rejected, not staged.
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "3", r.text)
        self.assertEqual((CD / "counter").read_text(encoding="utf-8"), "4", r.text)
        # The kept -P is the round-1 rework; the leak never reached disk.
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("stands fully corrected beyond the old rendering", p_text)
        self.assertNotIn("le vieux jardinier", p_text)

    def test_polish_standalone_rejects_leaky_stage_and_keeps_old_p(self):
        # Single-cycle polish (the POLISH_MAX_ROUNDS=1 default): a fixer output
        # that copies the source verbatim into the -P is refused at staging, the
        # previous -P survives untouched (check-fixlog has already overwritten
        # it by the time the guards fire, so the seam restores it) and the
        # phase exits 1 naming the rejection. (unique slug: see
        # test_polish_loop_deadlock)
        text = self._seed_polish_cycle("loopM")
        (text / "00_source" / "source.txt").write_text(
            "Le vieux jardinier marchait le long du fleuve chaque soir quand la brune montait.\n",
            encoding="utf-8")
        # A previous -P exists, so the stage replaces it and the guards judge
        # the delta between the two.
        p_file = text / "05_pass2" / "ds-A-P.md"
        prev_p = "the winner text was rewritten here and stands complete and correct\n"
        p_file.write_text(prev_p, encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner stands corrected - le vieux jardinier marchait le long du fleuve chaque soir\n"
            "FIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopM", "polish", "ds-A", env={"FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("edit-guards rejected the staged text", r.text)
        self.assertIn("nothing staged", r.text)
        # The rejected replacement never reached disk; the old -P is intact.
        self.assertEqual(p_file.read_text(encoding="utf-8"), prev_p)

    def test_polish_loop_call_budget(self):
        # POLISH_MAX_CALLS=2: the initial fixer + regression calls already exhaust
        # the budget, so the loop stops after the round-1 re-critique with the -P
        # unchanged (no rework).
        text = self._seed_polish_cycle("loopC")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopC", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "POLISH_MAX_CALLS": "2",
            "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertRegex(report, r"(?m)^cycles: 1 \(POLISH_MAX_ROUNDS=2; 0 rework\(s\) applied; "
                                 r"stop: call budget spent \(\d+/2\)\)")
        self.assertIn("round 1: 1 new, unsatisfied finding(s); not reworked", report)
        # The -P is unchanged: no rework was ever staged.
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertNotIn("reworked again", p_text)
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "1", r.text)

    def test_polish_loop_call_budget_zero_is_refused(self):
        # Same rule as POLISH_MAX_ROUNDS: a zero budget is either a typo or a
        # loop that may not rework at all - refuse loudly instead of silently
        # spending nothing and reporting a cap that was never meant.
        self._seed_polish_cycle("loopC0")
        r = self.run_cli("loopC0", "polish", "ds-A", env={"POLISH_MAX_CALLS": "0"})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("POLISH_MAX_CALLS must be a whole number >= 1", r.text)

    def test_polish_loop_unclean_regression(self):
        # The round-1 rework drops the required term "winner": the regression is
        # unclean, the loop restores the last clean -P and stops. The -P and the
        # stamp bind to the kept (clean) text, and the report records the unclean
        # regression against the rework.
        text = self._seed_polish_cycle("loopD")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        # The rework drops "winner" (terms.txt requires it) -> the regression fails.
        (PD / "fix-2.txt").write_text(
            "the champion text rewritten\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopD", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 1 (POLISH_MAX_ROUNDS=2; 0 rework(s) applied; "
                      "stop: regression unclean - kept last clean -P)", report)
        self.assertIn("round 1: 1 new, unsatisfied finding(s); rework regression "
                      "unclean (rc 2) - kept last clean -P", report)
        # The -P is the kept (clean) text; the unclean rework was rolled back.
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertNotIn("the champion text", p_text)
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        self.assertTrue((text / ".deps" / "polish.json").is_file())

    def test_polish_loop_change_review_fail_keeps_last_clean_p(self):
        # A rework whose regression passes but whose change review FAILs is not
        # clean: restore the previous -P (whose review passed) and stop, so the
        # loop never keeps a -P that publish will later refuse.
        text = self._seed_polish_cycle("loopI")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "the winner text reworked again\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        RD = text / "rev"
        RD.mkdir(parents=True, exist_ok=True)
        # Initial -P review OK (3 judge calls); rework review FAIL (3 calls);
        # restored -P review OK again (3 calls).
        for i in (1, 2, 3, 7, 8, 9):
            (RD / f"review-{i}.txt").write_text("OK\n", encoding="utf-8")
        for i in (4, 5, 6):
            (RD / f"review-{i}.txt").write_text("FAIL\n", encoding="utf-8")
        r = self.run_cli("loopI", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD),
            "FAKE_POLISH_DIR": str(PD), "FAKE_REVIEW_DIR": str(RD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 1 (POLISH_MAX_ROUNDS=2; 0 rework(s) applied; "
                      "stop: change review FAIL - kept last clean -P)", report)
        self.assertIn("round 1: 1 new, unsatisfied finding(s); rework change "
                      "review FAILED - kept last clean -P", report)
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertNotIn("reworked again", p_text)
        flags = (text / "07_fixes" / "_hot" / "ds-A-P.review-flags.md").read_text(encoding="utf-8")
        self.assertIn("(PASS)", flags.splitlines()[0])
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        self.assertEqual((RD / "counter").read_text(encoding="utf-8"), "9", r.text)
        self.assertTrue((text / ".deps" / "polish.json").is_file())

    def test_polish_loop_fixer_malformed_keeps_clean_p(self):
        # A rework whose fixer output is malformed (no FIXLOG) stops the loop and
        # restores the last clean -P: a failed rework never leaves a broken -P
        # behind, and the stamp still binds to the kept text.
        text = self._seed_polish_cycle("loopF")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        # The rework output has no FIXLOG header -> check-fixlog rejects it.
        (PD / "fix-2.txt").write_text(
            "the winner text was rewritten here\n", encoding="utf-8")
        r = self.run_cli("loopF", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 1 (POLISH_MAX_ROUNDS=2; 0 rework(s) applied; "
                      "stop: fixer output malformed - kept last clean -P)", report)
        # The -P is the restored (clean) text; the malformed rework was not staged.
        p_text = (text / "05_pass2" / "ds-A-P.md").read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2", r.text)
        self.assertTrue((text / ".deps" / "polish.json").is_file())

    def test_polish_loop_invalid_knob_refused(self):
        # A malformed cost knob is refused loudly before any model call or
        # staging: a typo must not become an unbounded loop or an unexpectedly
        # cheap one, and it must not spend calls or stage a -P first.
        text = self._seed_polish_cycle("loopG")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n", encoding="utf-8")
        r = self.run_cli("loopG", "polish", "ds-A", env={"POLISH_MAX_ROUNDS": "abc"})
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("POLISH_MAX_ROUNDS must be a whole number >= 1", r.text)
        # Nothing was staged: no -P, and no fixer call was made (no counter).
        self.assertFalse((text / "05_pass2" / "ds-A-P.md").exists())
        self.assertFalse((PD / "counter").exists())

    def test_polish_loop_approved_p_not_reworked(self):
        # Non-negotiable 5: a -P that is already approved is never reworked. The
        # loop stops, the -P is unchanged and the approval still stands.
        text = self._seed_polish_cycle("loopE")
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"rewritten here" vs « le texte » - stilted\n', encoding="utf-8")
        PD = text / "pol"
        PD.mkdir(parents=True, exist_ok=True)
        # Both runs stage the same -P, so the approval (content-addressed) stays
        # valid across the re-run.
        fix = "the winner text was rewritten here\nFIXLOG\nP1 - re-translated\n"
        (PD / "fix-1.txt").write_text(fix, encoding="utf-8")
        (PD / "fix-2.txt").write_text(fix, encoding="utf-8")
        r = self.run_cli("loopE", "polish", "ds-A", env={
            "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("loopE", "05_pass2/ds-A-P.md")
        r = self.run_cli("loopE", "polish", "ds-A", env={
            "POLISH_MAX_ROUNDS": "2", "FAKE_CRITIQUE_DIR": str(CD), "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("stop: the -P is approved - the loop will not rework it "
                      "(non-negotiable 5)", report)
        # The -P is unchanged and the approval still matches its content.
        p_path = text / "05_pass2" / "ds-A-P.md"
        p_text = p_path.read_text(encoding="utf-8")
        self.assertIn("the winner text was rewritten here", p_text)
        self.assertNotIn("reworked again", p_text)
        import hashlib
        # Hash the raw bytes, as approvals.sha256_of() does: the -P is staged in
        # text mode, so on Windows it carries CRLF endings and read_text() would
        # normalise them to LF - a different hash that never matches the approval.
        sha = hashlib.sha256(p_path.read_bytes()).hexdigest()
        rows = [line.split("\t") for line in
                (text / "APPROVALS.tsv").read_text(encoding="utf-8").splitlines()
                if line.startswith("05_pass2/ds-A-P.md")]
        self.assertTrue(rows, "the -P approval row vanished")
        self.assertEqual(rows[-1][1], sha, "the -P approval lapsed after the loop run")

    def test_58b_seed_replaces_report_and_copies_evidence(self):
        text = self.text("seed1")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align", "09_final"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("winner\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("winner text\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A-P.md").write_text("winner text\n", encoding="utf-8")
        for j in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "gate" / f"ds-A--{j}.md").write_text(
                "Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "align" / f"ds-A--{j}.md").write_text(
                "S1|OK|\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.bt.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.ans.md").write_text("Q1: a\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        # a stale report from a previous run: seed must replace it, not append
        (text / "09_final" / "polish-report.md").write_text("STALE REPORT FROM A PREVIOUS RUN\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt", "05_pass2/ds-A-P.md"):
            self.approve("seed1", rel)
        r = self.run_cli("seed1", "seed", "ds-A")
        self.assertEqual(r.rc, 0, r.text)
        for j in ("mm", "mimo", "gem"):
            self.assertTrue((text / "05_pass2" / "_jury" / "gate" / f"ds-A-P--{j}.md").is_file(),
                            "seed did not copy the candidate's gate verdicts to the -P")
        self.assertTrue((text / "06_qa" / "factqa" / "ds-A-P.cmp.md").is_file(),
                        "seed did not copy the candidate's fact-QA evidence to the -P")
        self.assertTrue((text / ".deps" / "polish.json").is_file(),
                        "seed did not record the polish stamp")
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertNotIn("STALE REPORT", report)
        self.assertIn("# seeded", report)
        self.assertEqual(report.count("# seeded"), 1)
        # a second seed also replaces (never appends a second block)
        r = self.run_cli("seed1", "seed", "ds-A")
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertEqual(report.count("# seeded"), 1)
        self.assertNotIn("STALE REPORT", report)

    def test_58c_share_chain_guard(self):
        # The fact-QA agreement chain is stamped and verified at pick: a hand-
        # edited answers-source file or a missing stamp with evidence present
        # both refuse; evidence-free runs stay fail-open (the shell policy).
        text = self.text("share1")
        fq = text / "06_qa" / "factqa"
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("winner\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("winner text\n", encoding="utf-8")
        fq.mkdir(parents=True, exist_ok=True)
        (fq / "questions.md").write_text("Q1: q\n", encoding="utf-8")
        (fq / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        (fq / "answers-source2.md").write_text("Q1: a\n", encoding="utf-8")
        (fq / "answers-source.unverified").write_text("", encoding="utf-8")
        self.stamp_evidence("share1", "factqa-share", fq / "answers-source.md",
                            fq / "answers-source2.md",
                            self.sandbox / "prompts" / "factqa-source-agree.md",
                            fq / "answers-source.unverified")
        # Stamped and unedited: the pick reaches the (expected) pairs refusal.
        r = self.run_cli("share1", "pick")
        self.assertNotEqual(r.rc, 1, f"share guard refused a stamped, current chain: {r.text[-500:]}")
        self.assertNotIn("agreement chain", r.text)
        # A hand-edited source answer is invisible to the shared-input stamp but
        # must be caught by the share stamp.
        (fq / "answers-source.md").write_text("Q1: EDITED\n", encoding="utf-8")
        r = self.run_cli("share1", "pick")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("agreement chain", r.text)
        # Re-record for the hand-edited file, then delete the stamp: the
        # unverified list is verdict-bearing evidence and must carry its stamp.
        (fq / "answers-source.md").write_text("Q1: a\n", encoding="utf-8")
        self.stamp_evidence("share1", "factqa-share", fq / "answers-source.md",
                            fq / "answers-source2.md",
                            self.sandbox / "prompts" / "factqa-source-agree.md",
                            fq / "answers-source.unverified")
        (text / ".deps" / "factqa-share.json").unlink()
        r = self.run_cli("share1", "pick")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("has no stamp", r.text)
        # With the unverified list gone too, there is no chain evidence left:
        # fail-open (the shell's deliberate old-run policy).
        (fq / "answers-source.unverified").unlink()
        r = self.run_cli("share1", "pick")
        self.assertNotIn("agreement chain", r.text)
        self.assertNotIn("has no stamp", r.text)

    # 59 -- read: questions redraft on brief change, --gate, probe refusal -----

    def test_59_read_and_probe_independence(self):
        text = self.text("finH")
        for d in ("00_source", "02_brief", "06_qa", "09_final"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "09_final" / "target.md").write_text(
            "A carriage rolled by. The old shopkeeper smiled.\n", encoding="utf-8")
        RQQ = ("RQ1|Q: what rolled by?|MUST SAY: a light carriage|KEY: carriage\n"
               "RQ2|Q: who is the shopkeeper?|MUST SAY: an old woman|KEY: woman")
        RAA = ("RQ1|ANSWER: a carriage|BASIS: a carriage rolled by\n"
               "RQ2|ANSWER: an old man|BASIS: the shopkeeper")
        r = self.run_cli("finH", "read", env={
            "FAKE_READER_QUESTIONS": RQQ, "FAKE_READER_ANSWERS": RAA})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "06_qa" / "reader-questions.md").is_file())
        self.assertTrue((text / "06_qa" / "reader-answers.md").is_file())
        self.assertTrue((text / ".deps" / "reader-questions.json").is_file())
        # A brief edit after the questions were drafted must redraft them
        (text / "02_brief" / "brief.md").write_text("# brief changed after questions\n",
                                                     encoding="utf-8")
        r = self.run_cli("finH", "read", env={
            "FAKE_READER_QUESTIONS": RQQ, "FAKE_READER_ANSWERS": RAA})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("predate the current source/brief", r.text)
        gaps = (text / "06_qa" / "reader-gaps.md").read_text(encoding="utf-8")
        self.assertIn("0 unanswered; 1 possible misread", gaps)
        self.assertIn("| 2 | possible misread |", gaps)
        # --gate: an answered probe passes and the report says GATE; the second
        # pass over unchanged target/questions reuses the paid reader answers.
        r = self.run_cli("finH", "read", "--gate", env={
            "FAKE_READER_ANSWERS": RAA})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("reusing reader answers", r.text)
        self.assertIn("(GATE)", (text / "06_qa" / "reader-gaps.md").read_text(encoding="utf-8"))
        # --gate: an unanswered probe exits 3 (READ_PROBE_REGEN=1 forces a fresh probe)
        r = self.run_cli("finH", "read", "--gate", env={
            "READ_PROBE_REGEN": "1",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: NOT TOLD|BASIS: none\nRQ2|ANSWER: NOT TOLD|BASIS: none"})
        self.assertEqual(r.rc, 3, r.text)
        # the probe must not sit in a producer's family
        r = self.run_cli("finH", "read", env={
            "PRODUCERS_OVERRIDE": "ds=example/alpha-flash",
            "JUDGES": "mm=example/golf-flash",
            "CRITICS": "fable=example/bravo-flash",
            "READ_PROBE": "example/alpha-flash"})
        self.assertNotEqual(r.rc, 0, "read accepted a probe in a producer's family")

    def test_59b_read_drops_a_question_demanding_a_waived_gloss(self):
        # Ribemont 2026-12-21: publish refused because RQ8 demanded the reader
        # know "rue du Dome" is a street, while the brief's MARK row says
        # "no gloss" (so the translation is forbidden to explain it). Read
        # must drop that question before probing, renumber the rest, and gate
        # on what remains.
        text = self.text("finW")
        for d in ("00_source", "02_brief", "06_qa", "09_final"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n| FR item | DECISION | NOTE | INFER |\n|---|---|---|---|\n"
            "| `la rue du Dôme` | MARK | Keep rue du Dôme; no gloss | a real street with outdoor steps |\n",
            encoding="utf-8")
        (text / "09_final" / "target.md").write_text(
            "Going down the steps in the rue du Dome, one enters the vanilla zone.\n",
            encoding="utf-8")
        RQQ = ("RQ1|Q: Is the rue du Dome a street?|MUST SAY: a street with steps|KEY: street, steps\n"
               "RQ2|Q: What zone does the descent reach?|MUST SAY: the vanilla zone|KEY: vanilla")
        RAA = "RQ1|ANSWER: the vanilla zone|BASIS: one enters the vanilla zone"
        r = self.run_cli("finW", "read", "--gate", env={
            "FAKE_READER_QUESTIONS": RQQ, "FAKE_READER_ANSWERS": RAA})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("dropped RQ1", r.text)
        q = (text / "06_qa" / "reader-questions.md").read_text(encoding="utf-8")
        self.assertIn("What zone does the descent reach?", q)
        self.assertNotIn("Is the rue du Dome a street?", q)
        self.assertTrue(q.lstrip().startswith("RQ1|"))
        self.assertIn("GATE passed", r.text)

    def test_59c_read_refuses_when_every_question_demands_a_waived_gloss(self):
        text = self.text("finX")
        for d in ("00_source", "02_brief", "06_qa", "09_final"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n| FR item | DECISION | NOTE | INFER |\n|---|---|---|---|\n"
            "| `la rue du Dôme` | MARK | Keep rue du Dôme; no gloss | a real street with outdoor steps |\n",
            encoding="utf-8")
        (text / "09_final" / "target.md").write_text(
            "Going down the steps in the rue du Dome.\n", encoding="utf-8")
        r = self.run_cli("finX", "read", env={
            "FAKE_READER_QUESTIONS":
                "RQ1|Q: Is the rue du Dome a street?|MUST SAY: a street with steps|KEY: street, steps",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: yes|BASIS: the steps"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("every reader question demanded a waived gloss", r.text)

    # 60 -- shadow: an independent model; same-family refused ----------------

    def test_60_shadow_independence_and_reuse(self):
        text = self.text("shadow30")
        for d in ("00_source", "02_brief", "03_glossary", "09_final", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "09_final" / "target.md").write_text("the target text\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        INDEP = "example/foxtrot-flash"
        r = self.run_cli("shadow30", "shadow", env={
            "SHADOW_MODEL": "example/delta-flash"})
        self.assertNotEqual(r.rc, 0, "shadow accepted a model that is also a judge")
        r = self.run_cli("shadow30", "shadow", env={
            "SHADOW_MODEL": "example/alpha-flash"})
        self.assertNotEqual(r.rc, 0, "shadow should refuse a producer's family")
        r = self.run_cli("shadow30", "shadow", env={"SHADOW_MODEL": INDEP})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "08_shadow" / "independent.md").is_file())
        self.assertIn(f"FAKE:{INDEP}", (text / "08_shadow" / "independent.md").read_text(encoding="utf-8"))
        self.assertTrue((text / "08_shadow" / "answers-shadow.md").is_file())
        self.assertTrue((text / "08_shadow" / "answers-target.md").is_file())
        self.assertTrue((text / "08_shadow" / "shadow-diff.md").is_file())
        self.assertIn("AGREE", (text / "08_shadow" / "shadow-diff.md").read_text(encoding="utf-8"))
        # an existing translation is reused unless SHADOW_REGEN=1
        import glob
        runlog = self.h.sandbox / "RUNLOG.tsv"
        n0 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tshadow\t" in line) if runlog.is_file() else 0
        r = self.run_cli("shadow30", "shadow", env={"SHADOW_MODEL": INDEP})
        self.assertEqual(r.rc, 0, r.text)
        n1 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tshadow\t" in line)
        self.assertEqual(n0, n1, "shadow redrafted without SHADOW_REGEN=1")
        r = self.run_cli("shadow30", "shadow", env={"SHADOW_MODEL": INDEP, "SHADOW_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        n2 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tshadow\t" in line)
        self.assertGreater(n2, n1, "SHADOW_REGEN=1 did not redraft the shadow")
        # a reused shadow cannot silently change model
        r = self.run_cli("shadow30", "shadow", env={
            "SHADOW_MODEL": "example/golf-flash"})
        self.assertNotEqual(r.rc, 0, "shadow reused a draft made by a different model")
        # rank's factqa-all writes 06_qa/factqa/questions.md; read the fallback
        fq = text / "06_qa" / "factqa"
        fq.mkdir(parents=True, exist_ok=True)
        (text / "06_qa" / "questions-source.md").replace(fq / "questions.md")
        r = self.run_cli("shadow30", "shadow", env={
            "SHADOW_MODEL": INDEP, "SHADOW_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "08_shadow" / "answers-shadow.md").is_file())

    # 61 -- idiom-check: advisory native-ear spike ----------------------------

    def test_61_idiom_check(self):
        text = self.text("finI")
        for d in ("00_source", "02_brief", "05_pass2", "07_fixes"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text(
            "the candidate text with more than one blast of heat\n", encoding="utf-8")
        (text / "07_fixes" / "critique.md").write_text(
            'P1|UNIDIOMATIC COLLOCATION|"more than one blast of heat" vs « x » - flag\n',
            encoding="utf-8")
        r = self.run_cli("finI", "idiom-check", "ds-A", env={
            "FAKE_VERDICT": "IDIOM01|CALQUE|no writer would"})
        self.assertEqual(r.rc, 0, r.text)
        report = (text / "07_fixes" / "idiom-check.md").read_text(encoding="utf-8")
        self.assertIn("| 01 | more than one blast of heat | CALQUE |", report)

    # 62 -- gate: a repeated verdict is re-asked once ---------------------------

    def test_62_gate_reask(self):
        text = self.text("gate11")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n",
                                                            encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        JD = self.h.sandbox / "judge-dir"
        JD.mkdir(parents=True, exist_ok=True)
        (JD / "j-1.txt").write_text("Q01|Yes|no omission\nQ01|No|the line is omitted\n",
                                    encoding="utf-8")
        (JD / "j-2.txt").write_text("Q01|Yes|ok\n", encoding="utf-8")
        (JD / "counter").unlink(missing_ok=True)
        r = self.run_cli("gate11", "gate", env={"FAKE_JUDGE_DIR": str(JD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual((JD / "counter").read_text(encoding="utf-8"), "4", r.text)
        self.assertIn("re-asking once", r.text)
        self.assertIn("Q01|Yes|ok",
                      (text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md").read_text(encoding="utf-8"))

    # 62b -- gate: a same-label echo duplicate is deduped, not re-asked ---------

    def test_62b_gate_echo_dedupe_without_reask(self):
        text = self.text("gate12b")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n",
                                                            encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        JD = self.h.sandbox / "judge-dir-echo"
        JD.mkdir(parents=True, exist_ok=True)
        (JD / "j-1.txt").write_text("Q01|Yes|ok\nQ01|Yes|echo repeat\n",
                                    encoding="utf-8")
        (JD / "counter").unlink(missing_ok=True)
        r = self.run_cli("gate12b", "gate", env={"FAKE_JUDGE_DIR": str(JD)})
        self.assertEqual(r.rc, 0, r.text)
        # three judges, no re-ask: the echo was normalised by dedupe
        self.assertEqual((JD / "counter").read_text(encoding="utf-8"), "3", r.text)
        self.assertNotIn("re-asking once", r.text)
        body = (text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md").read_text(encoding="utf-8")
        self.assertEqual(body.count("Q01|"), 1, body)

    # 63 -- staleness guards: stale terms + stale gate verdicts ----------------

    def test_63_staleness_guards(self):
        text = self.text("guard12")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("glossary v1\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("terms v1\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        self.h.dep_write(text / ".deps" / "terms.json",
                         text / "03_glossary" / "binding.md",
                         text / "02_brief" / "brief.md",
                         self.h.sandbox / "prompts" / "terms.md")
        # the glossary changes underneath the terms: pick must refuse
        (text / "03_glossary" / "binding.md").write_text("glossary v2 changed\n", encoding="utf-8")
        r = self.run_cli("guard12", "pick")
        self.assertNotEqual(r.rc, 0, "pick should refuse when terms.txt is stale")
        self.assertIn("STALE", r.text)
        # gate must not reuse a verdict judged against changed inputs
        gate = text / "05_pass2" / "_jury" / "gate"
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "ds-A--mm.md").write_text("stale verdict line\n", encoding="utf-8")
        import glob as _glob
        self.h.dep_write(text / ".deps" / "gate.json",
                         text / "06_qa" / "questions-quality.md",
                         text / "02_brief" / "brief.md",
                         text / "03_glossary" / "binding.md",
                         self.h.sandbox / "prompts" / "judge-fidelity.md",
                         text / "00_source" / "source.txt",
                         *[__import__('pathlib').Path(p) for p in _glob.glob(str(text / "05_pass2" / "*-[ABFZ].md"))])
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|changed question\n",
                                                             encoding="utf-8")
        r = self.run_cli("guard12", "gate")
        self.assertNotIn("stale verdict line",
                         (text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md").read_text(encoding="utf-8"))

    # 64 -- calib records its dependency stamp even when it FAILS ---------------

    def test_64_calib_stamp_on_fail(self):
        text = self.text("calib13")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "m1.md").write_text("m1 text\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "m2.md").write_text("m2 text\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("parent text\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text(
            "M1|x|expects: Q01\nM2|y|expects: Q01\n", encoding="utf-8")
        r = self.run_cli("calib13", "calib")
        self.assertNotEqual(r.rc, 0, "calib should FAIL when the mocked judges pass every mutant")
        self.assertTrue((text / ".deps" / "calib.json").is_file(),
                        "a FAILING calib must still record its dependency stamp")
        (text / "06_qa" / "mutants" / "m1.md").write_text("m1 changed\n", encoding="utf-8")
        r = self.run_cli("calib13", "calib")
        self.assertNotEqual(r.rc, 0, "calib should still FAIL after the mutant change")
        self.assertIn("clearing", r.text)

    # 65 -- align clears verdicts judged against a changed source --------------

    def test_65_align_clears_stale(self):
        text = self.text("align14")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "_jury" / "align" / "ds-A--mm.md").write_text(
            "S1|OK|\n# OLD-STALE\n", encoding="utf-8")
        import glob as _glob
        self.h.dep_write(text / ".deps" / "align.json",
                         text / "03_glossary" / "binding.md",
                         self.h.sandbox / "prompts" / "align.md",
                         text / "00_source" / "source.txt",
                         *[__import__('pathlib').Path(p) for p in _glob.glob(str(text / "05_pass2" / "*-[ABFZ].md"))])
        (text / "00_source" / "source.txt").write_text("Source francais changed.\n",
                                                       encoding="utf-8")
        r = self.run_cli("align14", "gate")
        self.assertNotIn("OLD-STALE",
                         (text / "05_pass2" / "_jury" / "align" / "ds-A--mm.md").read_text(encoding="utf-8"),
                         "align reused a stale verdict after the source changed")

    # 66 -- mutate refuses without the approved question list ------------------

    def test_66_mutate_requires_approved_questions(self):
        text = self.text("mut15")
        for d in ("00_source", "02_brief", "03_glossary", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("cand\n", encoding="utf-8")
        r = self.run_cli("mut15", "mutate", str(text / "05_pass2" / "ds-A.md"))
        self.assertNotEqual(r.rc, 0, "mutate should refuse without the approved question list")
        self.assertIn("needs the approved brief, questions and glossary", r.text)
    # 66b -- mutate resumes instead of re-sampling the mutant set ---------------

    def test_66b_mutate_resumes_when_the_set_is_current(self):
        """A restart must not re-buy the mutant set.

        m*.md is what `calib` stamps against, so re-sampling on a restart
        silently invalidates every calibration verdict bought so far - the
        `produce` defect, in the phase that runs right before rank.
        """
        text = self.text("mut16")
        for d in ("00_source", "02_brief", "03_glossary", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa").mkdir(parents=True, exist_ok=True)
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("cand\n", encoding="utf-8")
        mutants = (
            "=== M1 ===\nvariant one\n=== M2 ===\nvariant two\n=== M3 ===\nvariant three\n"
            "=== M4 ===\nvariant four\n=== M5 ===\nvariant five\n=== KEY ===\n"
            "M1|negation inverted|expects: \"negation\"\nM2|count changed|expects: \"negation\"\n"
            "M3|noun swapped|expects: \"negation\"\nM4|clause dropped|expects: \"negation\"\n"
            "M5|polarity flipped|expects: \"negation\"\n")
        env = {"FAKE_VERDICT": mutants, "FAKE_FAULT_PATH": "/06_qa/mutants/m"}
        runlog = self.h.sandbox / "RUNLOG.tsv"

        def mutate_calls():
            # The outfile column carries host-native separators (call.run records
            # the argument verbatim), and the sandbox temp path renders with
            # backslashes on Windows - so the slug segment is matched after
            # normalising the row, the same trick the fake engine uses for
            # FAKE_FAULT_PATH. The prompt column holds no separators, so its tab
            # match is unchanged.
            if not runlog.is_file():
                return 0
            return sum(1 for line in runlog.read_text(encoding="utf-8").splitlines()
                       if "/mut16/" in line.replace("\\", "/") and "\tmutate\t" in line)

        cand = str(text / "05_pass2" / "ds-A.md")
        r = self.run_cli("mut16", "mutate", cand, env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(mutate_calls(), 1)
        calib = text / "05_pass2" / "_jury" / "calib"
        judged = sorted(calib.glob("m1--*.md"))
        self.assertTrue(judged, "the first mutate left no calibration verdicts")
        before = {p.name: p.read_bytes() for p in judged}
        r = self.run_cli("mut16", "mutate", cand, env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("skipping the sampler", r.text)
        self.assertEqual(mutate_calls(), 1, "a restart re-sampled the mutant set")
        self.assertEqual(before, {p.name: p.read_bytes() for p in judged},
                         "a resume re-judged calibration it should have kept")
        # A gate repair can rewrite the candidate at the same path after mutate
        # ran; a restart must still reuse the mutant set and calibration (the
        # set is tied to mutants/parent.md, not the mutable candidate bytes).
        (text / "05_pass2" / "ds-A.md").write_text("cand repaired\n", encoding="utf-8")
        r = self.run_cli("mut16", "mutate", cand, env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("skipping the sampler", r.text)
        self.assertEqual(mutate_calls(), 1, "a parent repair re-sampled the mutant set")
        self.assertEqual(before, {p.name: p.read_bytes() for p in judged},
                         "a parent repair re-judged calibration it should have kept")
        # An interrupted calib leaves verdicts but no stamp. Those verdicts
        # describe the old m*.md, so a re-sample must clear them itself: calib
        # can only invalidate against a stamp that was never written.
        (text / ".deps" / "calib.json").unlink(missing_ok=True)
        ghost = calib / "m9--mm.md"
        ghost.write_text("Q01|Yes|ok\n", encoding="utf-8")
        r = self.run_cli("mut16", "mutate", cand, "--force", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(mutate_calls(), 2, "--force did not re-sample")
        self.assertFalse(ghost.is_file(),
                         "a re-sample kept calibration verdicts about the old mutant set")

    # 67 -- end-to-end pre-publish chain, mocked models -----------------------

    def test_67_e2e_full_chain(self):
        import hashlib
        text = self.text("e2e16")
        for d in ("00_source", "06_qa", "08_shadow"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(
            "Froides, noires, les châtaignes grillées grillaient.\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        MUTANTS = (
            "=== M1 ===\nvariant one\n=== M2 ===\nvariant two\n=== M3 ===\nvariant three\n"
            "=== M4 ===\nvariant four\n=== M5 ===\nvariant five\n=== KEY ===\n"
            "M1|negation inverted|expects: \"negation\"\nM2|count changed|expects: \"negation\"\n"
            "M3|noun swapped|expects: \"negation\"\nM4|clause dropped|expects: \"negation\"\n"
            "M5|polarity flipped|expects: \"negation\"\n")
        env = {"FAKE_VERDICT": MUTANTS, "FAKE_FAULT_PATH": "/06_qa/mutants/m",
               "FAKE_TERMS": "variant"}
        r = self.run_cli("e2e16", "digest", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", "02_brief/brief.md")
        r = self.run_cli("e2e16", "glossary", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", "03_glossary/binding.md")
        r = self.run_cli("e2e16", "terms", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", "06_qa/terms.txt")
        r = self.run_cli("e2e16", "ucp", env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16", "qlist", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", "06_qa/questions-quality.md")
        r = self.run_cli("e2e16", "produce", env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16", "mutate", str(text / "05_pass2" / "ds-A.md"), env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16", "rank", env=env)
        self.assertTrue((text / ".deps" / "calib.json").is_file(), "e2e: calibration never ran")
        self.assertNotIn("calibration FAILED", r.text, "e2e: calibration failed")
        sheet = text / "05_pass2" / "decision-sheet.md"
        self.assertTrue(sheet.is_file(), "e2e: rank wrote no decision sheet")
        self.assertRegex(sheet.read_text(encoding="utf-8"), r"AUTO-SELECT|ESCALATE")
        # critique -> approve -> polish -> approve -P -> publish
        WIN = "ds-A"
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM|"variant two" vs « le texte » - stilted\n', encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P1|FLAT IDIOM|"variant three" vs « le texte » - weak\n', encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        r = self.run_cli("e2e16", "critique", WIN, env={
            "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", "07_fixes/critique.md")
        import re
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        NP = len(re.findall(r"^P[0-9]+\|", critique, flags=re.M))
        fixlog = "\n".join(f"P{i} - re-translated" for i in range(1, NP + 1))
        PD = text / "polish"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(f"variant polished text\nFIXLOG\n{fixlog}\n",
                                      encoding="utf-8")
        seed_idiom_audit(text, text / "05_pass2" / f"{WIN}.md")
        r = self.run_cli("e2e16", "polish", WIN, env={
            "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16", f"05_pass2/{WIN}-P.md")
        model_txt = text / "08_shadow" / "model.txt"
        model_txt.write_text(INDEP_SHADOW + "\n", encoding="utf-8")
        self.h.dep_write(text / "08_shadow" / "dep.json",
                         text / "00_source" / "source.txt",
                         text / "02_brief" / "brief.md",
                         text / "03_glossary" / "binding.md",
                         self.h.sandbox / "prompts" / "shadow.md",
                         model_txt,
                         text / "08_shadow" / "independent.md")
        (text / "09_final").mkdir(parents=True, exist_ok=True)
        (text / "09_final" / "target.md").write_text("variant old target\n", encoding="utf-8")
        r = self.run_cli("e2e16", "publish", WIN, env={
            "PRODUCERS": "", "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_READER_QUESTIONS": "RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: red|BASIS: red",
            "READ_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / f"{WIN}-P.md").is_file())
        self.assertIn("variant polished text",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        for f in ("06_qa/reader-gaps.md", "08_shadow/shadow-diff.md", "09_final/tokens-diff.md"):
            self.assertTrue((text / f).is_file(), f"e2e: publish gate artefact missing: {f}")
        audit = (text / "09_final" / "audit.md").read_text(encoding="utf-8")
        self.assertIn("reader probe GATE passed", audit)
        self.assertIn("shadow consensus GATE passed", audit)
        self.assertIn("tokens-diff", audit)

    def test_67a_e2e_first_publish_no_predecessor(self):
        """A first publish (no pre-existing 09_final/target.md) must not claim a
        predecessor it never kept.

        test_67 pre-writes 09_final/target.md, so its "unpolished winner kept"
        audit line is true there. This runs the same chain with NO prior target:
        publish must adopt the polished text, leave no target-unpolished.md (or
        target-prev.md) behind, and not claim one in the audit.
        """
        text = self.text("e2e16fp")
        for d in ("00_source", "06_qa", "08_shadow"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(
            "Froides, noires, les châtaignes grillées grillaient.\n", encoding="utf-8")
        (text / "06_qa" / "questions-source.md").write_text("1. What colour?\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        MUTANTS = (
            "=== M1 ===\nvariant one\n=== M2 ===\nvariant two\n=== M3 ===\nvariant three\n"
            "=== M4 ===\nvariant four\n=== M5 ===\nvariant five\n=== KEY ===\n"
            "M1|negation inverted|expects: \"negation\"\nM2|count changed|expects: \"negation\"\n"
            "M3|noun swapped|expects: \"negation\"\nM4|clause dropped|expects: \"negation\"\n"
            "M5|polarity flipped|expects: \"negation\"\n")
        env = {"FAKE_VERDICT": MUTANTS, "FAKE_FAULT_PATH": "/06_qa/mutants/m",
               "FAKE_TERMS": "variant"}
        r = self.run_cli("e2e16fp", "digest", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", "02_brief/brief.md")
        r = self.run_cli("e2e16fp", "glossary", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", "03_glossary/binding.md")
        r = self.run_cli("e2e16fp", "terms", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", "06_qa/terms.txt")
        r = self.run_cli("e2e16fp", "ucp", env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16fp", "qlist", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", "06_qa/questions-quality.md")
        r = self.run_cli("e2e16fp", "produce", env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16fp", "mutate", str(text / "05_pass2" / "ds-A.md"), env=env)
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("e2e16fp", "rank", env=env)
        self.assertTrue((text / ".deps" / "calib.json").is_file(), "e2e: calibration never ran")
        self.assertNotIn("calibration FAILED", r.text, "e2e: calibration failed")
        sheet = text / "05_pass2" / "decision-sheet.md"
        self.assertTrue(sheet.is_file(), "e2e: rank wrote no decision sheet")
        self.assertRegex(sheet.read_text(encoding="utf-8"), r"AUTO-SELECT|ESCALATE")
        # critique -> approve -> polish -> approve -P -> publish
        WIN = "ds-A"
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM|"variant two" vs « le texte » - stilted\n', encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P1|FLAT IDIOM|"variant three" vs « le texte » - weak\n', encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        r = self.run_cli("e2e16fp", "critique", WIN, env={
            "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", "07_fixes/critique.md")
        import re
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        NP = len(re.findall(r"^P[0-9]+\|", critique, flags=re.M))
        fixlog = "\n".join(f"P{i} - re-translated" for i in range(1, NP + 1))
        PD = text / "polish"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(f"variant polished text\nFIXLOG\n{fixlog}\n",
                                      encoding="utf-8")
        seed_idiom_audit(text, text / "05_pass2" / f"{WIN}.md")
        r = self.run_cli("e2e16fp", "polish", WIN, env={
            "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_POLISH_DIR": str(PD)})
        self.assertEqual(r.rc, 0, r.text)
        self.approve("e2e16fp", f"05_pass2/{WIN}-P.md")
        model_txt = text / "08_shadow" / "model.txt"
        model_txt.write_text(INDEP_SHADOW + "\n", encoding="utf-8")
        self.h.dep_write(text / "08_shadow" / "dep.json",
                         text / "00_source" / "source.txt",
                         text / "02_brief" / "brief.md",
                         text / "03_glossary" / "binding.md",
                         self.h.sandbox / "prompts" / "shadow.md",
                         model_txt,
                         text / "08_shadow" / "independent.md")
        (text / "09_final").mkdir(parents=True, exist_ok=True)
        # First publish: there is NO pre-existing target.md, so publish must not
        # keep or claim a predecessor.
        r = self.run_cli("e2e16fp", "publish", WIN, env={
            "PRODUCERS": "", "FAKE_VERDICT": MUTANTS, "FAKE_TERMS": "variant",
            "FAKE_READER_QUESTIONS": "RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            "FAKE_READER_ANSWERS": "RQ1|ANSWER: red|BASIS: red",
            "READ_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / f"{WIN}-P.md").is_file())
        self.assertIn("variant polished text",
                      (text / "09_final" / "target.md").read_text(encoding="utf-8"))
        # The first-publish invariants: no predecessor backup, no false claim.
        self.assertFalse((text / "09_final" / "target-unpolished.md").is_file(),
                         "first publish kept an unpolished predecessor")
        self.assertFalse((text / "09_final" / "target-prev.md").is_file(),
                         "first publish kept a previous target")
        audit = (text / "09_final" / "audit.md").read_text(encoding="utf-8")
        self.assertNotIn("unpolished winner kept", audit,
                         "first publish claimed a predecessor it never kept")
        self.assertIn("final target written", audit,
                      "first publish did not record how the target came to be")
        self.assertNotIn("final target replaced", audit,
                         "first publish claimed a replacement of a target that never existed")
        self.assertIn("reader probe GATE passed", audit)
        self.assertIn("shadow consensus GATE passed", audit)

    # 68 -- model-failure injection: a phase aborts, no artifact --------------

    def test_68_model_failure_injection(self):
        text = self.text("fail17")
        for d in ("00_source", "02_brief", "03_glossary", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        r = self.run_cli("fail17", "pass1", "bp", env={"FAKE_MODE": "empty"})
        self.assertNotEqual(r.rc, 0, "pass1 should abort on an empty model output")
        self.assertFalse((text / "04_pass1" / "draft-bp.md").exists())
        r = self.run_cli("fail17", "pass2", "ds", "A", env={"FAKE_MODE": "exit"})
        self.assertNotEqual(r.rc, 0, "pass2 should abort when the model call exits non-zero")
        self.assertFalse((text / "05_pass2" / "ds-A.md").exists())

    # 69 -- cache matrix: calib-align clears on a changed glossary -------------

    def test_69_calib_align_cache(self):
        import glob as _glob
        text = self.text("cache18")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "05_pass2/_jury/calib-align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("glossary v1\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "m1.md").write_text("m1\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("parent\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text(
            'M1|x|expects: "negation"\n', encoding="utf-8")
        (text / "06_qa" / "source-sentences.md").write_text("S1: Source.\n", encoding="utf-8")
        cal_align = text / "05_pass2" / "_jury" / "calib-align"

        def record_align():
            self.h.dep_write(
                text / ".deps" / "calib-align.json",
                text / "03_glossary" / "binding.md",
                self.h.sandbox / "prompts" / "align.md",
                text / "00_source" / "source.txt",
                text / "06_qa" / "source-sentences.md",
                text / "06_qa" / "mutants" / "parent.md",
                text / "06_qa" / "mutants" / "m1.md",
                text / "06_qa" / "mutants" / "KEY.md",
                cal_align / "m1--mm.md")

        (cal_align / "m1--mm.md").write_text("S1|OK|\n# OLD-ALIGN\n", encoding="utf-8")
        record_align()
        (text / "03_glossary" / "binding.md").write_text("glossary v2 changed\n", encoding="utf-8")
        r = self.run_cli("cache18", "calib")
        self.assertIn("clearing", r.text)
        self.assertNotIn("OLD-ALIGN", (cal_align / "m1--mm.md").read_text(encoding="utf-8"),
                         "calib-align reused a stale verdict")
        (cal_align / "m1--mm.md").write_text("S1|OK|\n# KEEP-ME\n", encoding="utf-8")
        record_align()
        r = self.run_cli("cache18", "calib")
        self.assertIn("KEEP-ME", (cal_align / "m1--mm.md").read_text(encoding="utf-8"))
        (cal_align / "m1--mm.md").write_text("S1|BOGUS|\n", encoding="utf-8")
        record_align()
        r = self.run_cli("cache18", "calib")
        self.assertIn("cached verdict", r.text)
        self.assertNotIn("BOGUS", (cal_align / "m1--mm.md").read_text(encoding="utf-8"))

    # 70 -- an unstamped verdict dir is reused (deliberate fail-open) ─────────

    def test_70_nostamp_reuse(self):
        text = self.text("nostamp19")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("cand\n", encoding="utf-8")
        (text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md").write_text(
            "Q01|Yes|ok\n# UNTRACKED\n", encoding="utf-8")
        r = self.run_cli("nostamp19", "gate")
        self.assertIn("UNTRACKED",
                      (text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md").read_text(encoding="utf-8"))

    # 71 -- PRODUCERS_OVERRIDE runs only the named producers -------------------

    def test_71_producers_override(self):
        text = self.text("prod20")
        for d in ("00_source", "02_brief", "03_glossary"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        self.approve("prod20", "02_brief/brief.md")
        self.approve("prod20", "03_glossary/binding.md")
        r = self.run_cli("prod20", "produce", env={
            "PRODUCERS_OVERRIDE": f"ds=example/alpha-flash"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / "ds-A.md").is_file(), "ds-A missing")
        self.assertFalse((text / "05_pass2" / "bp-A.md").exists(), "bp still ran")
        self.assertFalse((text / "05_pass2" / "fable-A.md").exists(), "fable still ran")

    # 72 -- fact-QA chain clears when its inputs change -----------------------

    def test_72_factqa_chain_clears(self):
        text = self.text("factqa21")
        for d in ("00_source", "02_brief", "06_qa/factqa", "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief v1\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text("stale question\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "answers-source.md").write_text("stale answer\n", encoding="utf-8")
        (text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").write_text(
            "Q01|Yes|old adj verdict\n", encoding="utf-8")
        self.h.dep_write(
            text / ".deps" / "factqa.json",
            text / "00_source" / "source.txt",
            text / "02_brief" / "brief.md",
            self.h.sandbox / "prompts" / "factqa-questions.md",
            self.h.sandbox / "prompts" / "factqa-answer.md",
            self.h.sandbox / "prompts" / "factqa-compare.md",
            self.h.sandbox / "prompts" / "backtranslate.md",
            self.h.sandbox / "prompts" / "factqa-source-agree.md")
        (text / "02_brief" / "brief.md").write_text("# brief v2 changed\n", encoding="utf-8")
        r = self.run_cli("factqa21", "factqa-all")
        self.assertIn("clearing", r.text, r.text)
        self.assertFalse((text / "06_qa" / "factqa" / "questions.md").is_file()
                         and "stale question" in (text / "06_qa" / "factqa" / "questions.md").read_text(encoding="utf-8"),
                         "factqa-all reused a stale question set")
        self.assertFalse((text / "06_qa" / "factqa" / "answers-source.md").is_file()
                         and "stale answer" in (text / "06_qa" / "factqa" / "answers-source.md").read_text(encoding="utf-8"),
                         "factqa-all reused a stale source-answer set")
        self.assertFalse((text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").exists(),
                         "factqa-all did not clear the adjudication verdicts")
        self.assertTrue((text / ".deps" / "factqa.json").is_file(),
                        "factqa-all did not record its dependency stamp")
        # A second run with unchanged inputs must not re-buy the source-agree judge.
        runlog = self.h.sandbox / "RUNLOG.tsv"
        before = runlog.read_text(encoding="utf-8").count("\tfactqa-source-agree\t")
        r2 = self.run_cli("factqa21", "factqa-all")
        self.assertNotIn("Traceback", r2.text)
        self.assertNotIn("incomplete", r2.text)
        after = runlog.read_text(encoding="utf-8").count("\tfactqa-source-agree\t")
        self.assertEqual(after, before, "factqa-all re-bought source agreement for unchanged inputs")
        self.assertTrue((text / ".deps" / "factqa-agree.json").is_file(),
                        "factqa-all did not record the source-agreement stamp")

    # 72aa -- a candidate change clears only that candidate's fact-QA chain ───

    def test_72aa_factqa_candidate_change_scoped(self):
        text = self.text("factqacand")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate A\n", encoding="utf-8")
        (text / "05_pass2" / "ds-B.md").write_text("candidate B\n", encoding="utf-8")
        r = self.run_cli("factqacand", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        fq = text / "06_qa" / "factqa"
        q_before = (fq / "questions.md").read_bytes()
        a1_before = (fq / "answers-source.md").read_bytes()
        b_before = (fq / "ds-B.cmp.md").read_bytes()
        runlog = self.h.sandbox / "RUNLOG.tsv"
        before = len(runlog.read_text(encoding="utf-8").splitlines())
        # Changing one candidate must not re-buy the shared chain or alias B.
        (text / "05_pass2" / "ds-A.md").write_text("candidate A revised\n", encoding="utf-8")
        r = self.run_cli("factqacand", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        new_rows = runlog.read_text(encoding="utf-8").splitlines()[before:]
        new_text = "\n".join(new_rows)
        self.assertIn("ds-A.bt.md", new_text, "the changed candidate was not rebuilt")
        self.assertNotIn("questions.md", new_text, "the shared question set was re-bought")
        self.assertNotIn("answers-source.md", new_text, "the shared source answers were re-bought")
        self.assertNotIn("ds-B.", new_text, "an untouched candidate's chain was re-bought")
        self.assertEqual((fq / "questions.md").read_bytes(), q_before)
        self.assertEqual((fq / "answers-source.md").read_bytes(), a1_before)
        self.assertEqual((fq / "ds-B.cmp.md").read_bytes(), b_before)
        stamp = json.loads((text / ".deps" / "factqa.json").read_text(encoding="utf-8"))
        self.assertFalse(any("ds-A.md" in k or "ds-B.md" in k for k in stamp),
                         "factqa.json must stamp shared inputs only")
        # A shared-input change still clears the whole chain.
        before = len(runlog.read_text(encoding="utf-8").splitlines())
        (text / "02_brief" / "brief.md").write_text("# brief changed\n", encoding="utf-8")
        r = self.run_cli("factqacand", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("clearing", r.text)
        new_text = "\n".join(runlog.read_text(encoding="utf-8").splitlines()[before:])
        self.assertIn("questions.md", new_text)
        self.assertIn("ds-B.bt.md", new_text)

    # 72ab -- adjudication clears only the stale alias's verdicts ─────────────

    def test_72ab_factqa_adj_candidate_change_scoped(self):
        text = self.text("factqaadjcand")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|Fact check.\n", encoding="utf-8")
        for A in ("ds-A", "ds-B"):
            (text / "05_pass2" / f"{A}.md").write_text(f"candidate {A}\n", encoding="utf-8")
            (text / "06_qa" / "factqa" / f"{A}.adj.md").write_text(
                "Q01|QG|Fact check (source Q1): x The source answer is: y.\n", encoding="utf-8")
        r = self.run_cli("factqaadjcand", "factqa-adjudicate")
        self.assertEqual(r.rc, 0, r.text)
        ad = text / "05_pass2" / "_jury" / "factqa"
        b_files = {p.name: p.read_bytes() for p in ad.glob("ds-B--*.md")}
        self.assertTrue(b_files)
        runlog = self.h.sandbox / "RUNLOG.tsv"
        before = len(runlog.read_text(encoding="utf-8").splitlines())
        (text / "06_qa" / "factqa" / "ds-A.adj.md").write_text(
            "Q01|QG|Fact check (source Q1): x The source answer is: z.\n", encoding="utf-8")
        r = self.run_cli("factqaadjcand", "factqa-adjudicate")
        self.assertEqual(r.rc, 0, r.text)
        new_text = "\n".join(runlog.read_text(encoding="utf-8").splitlines()[before:])
        self.assertIn("ds-A--", new_text, "the stale alias was not re-judged")
        self.assertNotIn("ds-B--", new_text, "an untouched alias's verdicts were re-bought")
        for name, data in b_files.items():
            self.assertEqual((ad / name).read_bytes(), data)
        shared = json.loads((text / ".deps" / "factqa-adj.json").read_text(encoding="utf-8"))
        self.assertFalse(any("ds-A.adj.md" in k or "ds-B.adj.md" in k for k in shared),
                         "factqa-adj.json must stamp shared inputs only")

    # 72b -- SKIP_BASELINES: no fact-QA chain for a reference-only -Z ────────

    def test_72b_skip_baselines_skips_factqa_chain(self):
        text = self.text("skipbase72b")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate A\n", encoding="utf-8")
        (text / "05_pass2" / "ds-Z.md").write_text("baseline Z\n", encoding="utf-8")
        fq = text / "06_qa" / "factqa"
        r = self.run_cli("skipbase72b", "factqa-all", env={"SKIP_BASELINES": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((fq / "ds-A.bt.md").is_file(), "the real candidate lost its chain")
        self.assertTrue((fq / "ds-A.ans.md").is_file())
        self.assertFalse((fq / "ds-Z.bt.md").exists(),
                         "the baseline got a back-translation nobody consumes")
        self.assertFalse((fq / "ds-Z.ans.md").exists())
        # Without the flag the same phase builds the baseline chain: the skip is
        # the flag's doing, not a missing candidate.
        r = self.run_cli("skipbase72b", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((fq / "ds-Z.bt.md").is_file())
        self.assertTrue((fq / "ds-Z.ans.md").is_file())

    # 72bb -- SKIP_BASELINES: an old -Z fact-QA chain must not read as unstamped

    def test_72bb_skip_baselines_factqa_evidence_excludes_old_z_chain(self):
        text = self.text("skipbase72bb")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("Name\tName\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate A\n", encoding="utf-8")
        (text / "05_pass2" / "ds-Z.md").write_text("baseline Z\n", encoding="utf-8")
        r = self.run_cli("skipbase72bb", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "06_qa" / "factqa" / "ds-Z.cmp.md").is_file())
        r = self.run_cli("skipbase72bb", "factqa-all", env={"SKIP_BASELINES": "1"})
        self.assertEqual(r.rc, 0, r.text)
        stamp = json.loads((text / ".deps" / "factqa-evidence.json").read_text(encoding="utf-8"))
        self.assertFalse(any("ds-Z" in k for k in stamp),
                         "the skip-baselines evidence stamp recorded the baseline")
        r = self.run_cli("skipbase72bb", "pick", env={"SKIP_BASELINES": "1"})
        self.assertNotIn("fact-QA evidence does not match its stamp", r.text)

    # 72c -- SKIP_BASELINES: no gate/align verdicts for a reference-only -Z ───

    def test_72c_skip_baselines_skips_gate_and_align(self):
        text = self.text("skipgate72c")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n",
                                                             encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate A\n", encoding="utf-8")
        (text / "05_pass2" / "ds-Z.md").write_text("baseline Z\n", encoding="utf-8")
        gd = text / "05_pass2" / "_jury" / "gate"
        al = text / "05_pass2" / "_jury" / "align"
        r = self.run_cli("skipgate72c", "gate", env={"SKIP_BASELINES": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((gd / "ds-A--mm.md").is_file())
        self.assertTrue((al / "ds-A--mm.md").is_file())
        self.assertFalse(any(gd.glob("ds-Z--*.md")), "the baseline was gated")
        self.assertFalse(any(al.glob("ds-Z--*.md")), "the baseline was aligned")
        r = self.run_cli("skipgate72c", "gate")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((gd / "ds-Z--mm.md").is_file(), "unsetting the flag lost the baseline")
        self.assertTrue((al / "ds-Z--mm.md").is_file())

    # 73 -- fact-QA: an incomplete answer set is retried then refused ─────────

    def test_73_factqa_incomplete_retry(self):
        text = self.text("factqa25")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        FQ = text / "fq25d"
        FQ.mkdir(parents=True, exist_ok=True)
        (FQ / "f-1.txt").write_text("Q1: only one\n", encoding="utf-8")
        r = self.run_cli("factqa25", "factqa-all", env={"FAKE_FACTQA_DIR": str(FQ)})
        self.assertNotEqual(r.rc, 0, "factqa-all accepted an incomplete answer set")
        ans = text / "06_qa" / "factqa" / "answers-source.md"
        if ans.is_file():
            r_check = self.h.scores("check-ids", str(ans), f"answer:{text / '06_qa' / 'factqa' / 'questions.md'}")
            self.assertNotEqual(r_check.rc, 0, "an incomplete source-answer file passed validation")

    def test_73b_factqa_retry_recovers_only_the_missing_answer(self):
        # The first answer sheet drops Q2; the retry is asked only for Q2 and
        # its line is spliced in. Re-asking the whole list would fail here,
        # because the fake serves a one-line file per call, not a full sheet.
        text = self.text("retrypartial73b")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        FQ = text / "fq73b"
        FQ.mkdir(parents=True, exist_ok=True)
        # Alternate the dropped question: each answer call's retry gets the
        # missing one. Six files cover source run 1, source run 2 and the
        # candidate's own answers.
        for n in range(1, 7):
            (FQ / f"f-{n}.txt").write_text(
                "Q1: only one\n" if n % 2 else "Q2: two\n", encoding="utf-8")
        r = self.run_cli("retrypartial73b", "factqa-all", env={"FAKE_FACTQA_DIR": str(FQ)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("incomplete", r.text)
        ans = (text / "06_qa" / "factqa" / "answers-source.md").read_text(encoding="utf-8")
        self.assertIn("Q1: only one", ans)
        self.assertIn("Q2: two", ans)

    # 74 -- fact-QA: questions and answers are separate caches ───────────────

    def test_74_factqa_separate_caches(self):
        text = self.text("factqa25b")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        r = self.run_cli("factqa25b", "factqa-all")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "06_qa" / "factqa" / "answers-source.md").is_file())
        agree_file = text / ".deps" / "engines-factqa-share.txt"
        self.assertTrue(agree_file.is_file(), "the agreement judge was not recorded")
        FQAGREE = ""
        with agree_file.open() as fh:
            for line in fh:
                if line.startswith("factqa_agree="):
                    FQAGREE = line.split("=", 1)[1].strip()
        engines_factqa = text / ".deps" / "engines-factqa.txt"
        FQMAIN = ""
        if engines_factqa.is_file():
            with engines_factqa.open() as fh:
                for line in fh:
                    if line.startswith("factqa="):
                        FQMAIN = line.split("=", 1)[1].strip()
        self.assertTrue(FQAGREE and FQAGREE != FQMAIN,
                        f"source agreement reused the model that wrote answers-source ({FQAGREE})")
        runlog = self.h.sandbox / "RUNLOG.tsv"
        if runlog.is_file():
            self.assertIn("example/echo-flash\tfactqa-source-agree\t",
                          runlog.read_text(encoding="utf-8"))
        # questions and answers are separate caches: deleting answers regenerates
        ans = text / "06_qa" / "factqa" / "answers-source.md"
        ans.unlink()
        r = self.run_cli("factqa25b", "factqa-all")
        self.assertTrue(ans.is_file(), "factqa-all did not regenerate deleted source answers")
        # a malformed question list is rejected, not left behind
        text = self.text("factqa25c")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        r = self.run_cli("factqa25c", "factqa-all", env={
            "FAKE_FACTQA_QUESTIONS": "not a numbered list"})
        self.assertNotEqual(r.rc, 0, "factqa-all accepted a malformed question list")
        self.assertFalse((text / "06_qa" / "factqa" / "questions.md").exists(),
                         "factqa-all left a malformed question list behind")

    # 74b -- fact-QA: --shared-only builds the shared chain, not the pool ------

    def test_74b_factqa_shared_only(self):
        text = self.text("factqa-shared27")
        for d in ("00_source", "02_brief", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        r = self.run_cli("factqa-shared27", "factqa-all", "--shared-only")
        self.assertEqual(r.rc, 0, r.text)
        fq = text / "06_qa" / "factqa"
        self.assertTrue((fq / "questions.md").is_file(), "the shared question set was not written")
        self.assertTrue((fq / "answers-source.md").is_file(), "the source answers were not written")
        self.assertTrue((text / ".deps" / "factqa-share.json").is_file(),
                        "the agreement chain was not stamped")
        self.assertFalse((fq / "ds-A.bt.md").exists(),
                         "--shared-only ran a candidate backtranslation")
        self.assertFalse((fq / "ds-A.ans.md").exists(),
                         "--shared-only ran a candidate answer pass")
        self.assertFalse((fq / "ds-A.cmp.md").exists(),
                         "--shared-only ran a candidate comparison")
        self.assertTrue((text / ".deps" / "factqa.json").is_file(),
                        "the chain-input stamp was not written")
        self.assertFalse((text / ".deps" / "factqa-evidence.json").exists(),
                         "a shared-only run wrote the pool-coverage stamp (pick would "
                         "mistake it for a checked pool)")

    def test_74c_factqa_shared_only_pick_refuses_pool_evidence_without_stamp(self):
        """A shared-only stamp must not let pick pass a pool that has verdicts.

        After a shared-only run, `.deps/factqa-evidence.json` is absent. If pool
        comparisons exist on disk (from any source), pick's _require_shared_stamp
        must refuse instead of aggregating unprovenanced verdicts.
        """
        text = self.text("factqa-shared28")
        for d in ("00_source", "02_brief", "05_pass2", "06_qa/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        (text / "03_glossary" ).mkdir(parents=True, exist_ok=True)
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q1|QG|the name is kept.\nQ2|QG|the count is kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("Augustin\n", encoding="utf-8")
        r = self.run_cli("factqa-shared28", "factqa-all", "--shared-only")
        self.assertEqual(r.rc, 0, r.text)
        (text / "06_qa" / "factqa" / "ds-A.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
        r = self.run_cli("factqa-shared28", "pick")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("factqa-evidence.json is missing", r.text)
        self.assertIn("re-run", r.text)

    # 75 -- candidate-specific caches: a changed candidate invalidates pairs ----

    def test_75_pairs_cache_invalidation(self):
        text = self.text("pairs26")
        for d in ("00_source", "02_brief", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate A\n", encoding="utf-8")
        (text / "05_pass2" / "ds-B.md").write_text("candidate B\n", encoding="utf-8")
        r = self.run_cli("pairs26", "pairs", "ds-A", "ds-B")
        self.assertEqual(r.rc, 0, r.text)
        pd26 = text / "05_pass2" / "_jury" / "pairs"
        # a malformed cached pair is re-judged, not silently reused
        (pd26 / "ds-A__ds-B--mm.md").write_text("WINNER|A\nWINNER|B\n", encoding="utf-8")
        r = self.run_cli("pairs26", "pairs", "ds-A", "ds-B")
        self.assertIn("cached verdict", r.text)
        self.assertEqual((pd26 / "ds-A__ds-B--mm.md").read_text(encoding="utf-8").count("WINNER"), 1)
        # a stale cached verdict is dropped with the candidate
        (pd26 / "stale__pair--mm.md").write_text("WINNER|A\nWHY|stale\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("changed candidate A\n", encoding="utf-8")
        r = self.run_cli("pairs26", "pairs", "ds-A", "ds-B")
        self.assertFalse((pd26 / "stale__pair--mm.md").exists(),
                         "pairs kept a verdict after a candidate changed")

    def test_75b_pairs_probe_skips_remaining_pairs_when_panel_unreliable(self):
        import json
        text = self.text("pairs27")
        for d in ("00_source", "02_brief", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        for a in ("ds-A", "ds-B", "fable-A"):
            (text / "05_pass2" / f"{a}.md").write_text(f"candidate {a}\n", encoding="utf-8")
        pd = text / "05_pass2" / "_jury" / "pairs"
        # Fake judge always picks position A: both orders disagree, so the
        # first unordered pair trips the order-consistency floor.
        r = self.run_cli("pairs27", "pairs", "ds-A", "ds-B", "fable-A")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("below the 50% floor", r.text)
        marker = pd / "_panel-unreliable.json"
        self.assertTrue(marker.is_file())
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertIsNotNone(data["order_consistency"])
        self.assertLess(data["order_consistency"], 0.5)
        # 3 candidates x 2 orders x 3 judges would be 18; the probe bought 6.
        self.assertEqual(len(list(pd.glob("*.md"))), 6)

    # 76 -- stale fact-QA chain refused by pick ───────────────────────────────

    def test_76_guard_stale_factqa_chain(self):
        import glob as _glob
        text = self.text("guard27")
        for d in ("00_source", "02_brief", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate text\n", encoding="utf-8")
        self.h.dep_write(
            text / ".deps" / "factqa.json",
            text / "00_source" / "source.txt",
            text / "02_brief" / "brief.md",
            self.h.sandbox / "prompts" / "factqa-questions.md",
            self.h.sandbox / "prompts" / "factqa-answer.md",
            self.h.sandbox / "prompts" / "factqa-compare.md",
            self.h.sandbox / "prompts" / "backtranslate.md",
            self.h.sandbox / "prompts" / "factqa-source-agree.md",
            *[Path(p) for p in _glob.glob(str(text / "05_pass2" / "*-[ABFZ].md"))])
        (text / "05_pass2" / "ds-A.md").write_text("changed candidate text\n", encoding="utf-8")
        r = self.run_cli("guard27", "pick")
        self.assertNotEqual(r.rc, 0, "pick used a stale fact-QA chain after a candidate changed")
        self.assertIn("STALE: the fact-QA chain", r.text)

    # 77 -- factqa-adjudicate clears stale verdicts ───────────────────────────

    def test_77_factqa_adj_clears_stale(self):
        text = self.text("factqa22")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "ds-A.adj.md").write_text(
            "Q01|QG|Fact check (source Q3): x The source answer is: y.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").write_text(
            "Q01|Yes|old adj verdict\n", encoding="utf-8")
        self.h.dep_write(
            text / ".deps" / "factqa-adj.json",
            self.h.sandbox / "prompts" / "judge-fidelity.md",
            text / "02_brief" / "brief.md",
            text / "03_glossary" / "binding.md",
            text / "06_qa" / "factqa" / "ds-A.adj.md")
        (text / "02_brief" / "brief.md").write_text("# brief changed\n", encoding="utf-8")
        r = self.run_cli("factqa22", "factqa-adjudicate")
        self.assertIn("clearing", r.text, r.text)
        self.assertFalse(
            (text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").is_file()
            and "old adj verdict" in (text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").read_text(encoding="utf-8"),
            "factqa-adjudicate reused a stale verdict after the brief changed")

    # 78 -- prep stops at the first artefact a person has to read ─────────────

    def test_78_prep_stops_and_invent_none(self):
        text = self.text("prep35")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Names are kept as they are.\n", encoding="utf-8")
        r = self.run_cli("prep35", "prep")
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("prep stopped", r.text)
        self.assertIn("02_brief/brief.md", r.text)
        self.approve("prep35", "02_brief/brief.md")
        r = self.run_cli("prep35", "prep")
        self.assertEqual(r.rc, 3, r.text)
        # invent records a no-op when the glossary has no invent item
        text = self.text("prep35b")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Names are kept as they are.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "names kept as they are\n", encoding="utf-8")
        self.approve("prep35b", "02_brief/brief.md")
        self.approve("prep35b", "03_glossary/binding.md")
        runlog = self.h.sandbox / "RUNLOG.tsv"
        n0 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tinvent\t" in line) if runlog.is_file() else 0
        r = self.run_cli("prep35b", "invent")
        self.assertTrue((text / ".deps" / "invent-none").is_file(), "invent did not record a no-op")
        self.assertIn("nothing to pin", r.text)
        n1 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tinvent\t" in line)
        self.assertEqual(n0, n1, "invent spent a model call on a text with nothing to pin")
        # a stale invent-none marker must not skip the invent step
        text = self.text("prep35c")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Names are kept as they are.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "names kept as they are\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        self.approve("prep35c", "02_brief/brief.md")
        self.approve("prep35c", "03_glossary/binding.md")
        self.approve("prep35c", "06_qa/terms.txt")
        self.run_cli("prep35c", "invent")
        self.assertTrue((text / ".deps" / "invent-none").is_file(),
                        "setup: invent did not record a no-op")
        (text / "03_glossary" / "binding.md").write_text(
            "names kept as they are\n1. **Ted Deulars** - invent.\n", encoding="utf-8")
        self.approve("prep35c", "03_glossary/binding.md")
        r = self.run_cli("prep35c", "prep")
        self.assertIn("prep: invent", r.text, "prep did not reach the invent step")
        self.assertFalse((text / ".deps" / "invent-none").exists(),
                         "the stale invent marker survived the re-run")
    # 79 -- off-panel verdicts must not vote ─────────────────────────────────

    def test_79_offpanel_verdicts(self):
        text = self.text("offpanel")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|The whole text is rendered.\n", encoding="utf-8")
        (text / "05_pass2" / "x-A.md").write_text("A candidate.\n", encoding="utf-8")
        qd = text / "05_pass2" / "_jury" / "gate"
        (qd / "x-A--mm.md").write_text("Q01|Yes|fine\n", encoding="utf-8")
        (qd / "x-A--mimo-r2.md").write_text("Q01|Yes|fine\n", encoding="utf-8")
        (qd / "x-A--golf_flash.md").write_text("Q01|No|dropped a line\n", encoding="utf-8")
        r = self.run_cli("offpanel", "gate")
        self.assertTrue((qd / ".stale" / "x-A--golf_flash.md").is_file(),
                        "an off-panel verdict was left where it could vote")
        self.assertFalse((qd / "x-A--golf_flash.md").exists(),
                         "the off-panel verdict is still in the voting directory")
        self.assertTrue((qd / "x-A--mimo-r2.md").is_file(),
                        "a run-2 verdict was parked as a judge named 'mimo-r2'")

    # 81 -- a negative "do not invent" tail must not trigger the invent draft ──

    def test_81_negative_do_not_invent_tail_is_not_a_mark(self):
        # The glossary's "Not binding ... do not invent" tail contains the
        # token "invent" but marks nothing bold: the invent phase must record
        # the no-op and spend no model call, and prep must skip it (the
        # glossary is the canonical source of truth, not the token scan).
        text = self.text("negative-invent")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Names are kept as they are.\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "1. **Dorian Ardan** - keep as is (verbatim)\n"
            "Not binding: daïrés; tambourins — brief do-not-drift pins verbatim; "
            "the punchline (idiom core — do not invent)\n", encoding="utf-8")
        self.approve("negative-invent", "02_brief/brief.md")
        self.approve("negative-invent", "03_glossary/binding.md")
        runlog = self.h.sandbox / "RUNLOG.tsv"
        n0 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tinvent\t" in line) if runlog.is_file() else 0
        r = self.run_cli("negative-invent", "invent")
        self.assertIn("nothing to pin", r.text)
        self.assertTrue((text / ".deps" / "invent-none").is_file(),
                        "invent did not record a no-op")
        n1 = sum(1 for line in runlog.read_text(encoding="utf-8").splitlines() if "\tinvent\t" in line) if runlog.is_file() else 0
        self.assertEqual(n0, n1, "invent spent a model call on a text with nothing to pin")
        # prep must not run the phase either (stale-marker guard must not follow
        # the negative tail)
        (text / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
        self.approve("negative-invent", "06_qa/terms.txt")
        r = self.run_cli("negative-invent", "prep")
        self.assertNotIn("prep: invent\n", r.text)
        self.assertIn("prep: invent done (nothing to pin)", r.text)

    # 80 -- one malformed judge abstains instead of aborting the phase ─────────

    def test_80_abstain_on_malformed_judge(self):
        text = self.text("abstain40")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|The whole text is rendered.\nQ02|QG|Nothing is added.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("A candidate.\n", encoding="utf-8")
        JD = self.h.sandbox / "judge40"
        JD.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (JD / f"j-{i}.txt").write_text("not a verdict\n", encoding="utf-8")
        for i in list(range(4, 13)):
            (JD / f"j-{i}.txt").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (JD / "counter").unlink(missing_ok=True)
        r = self.run_cli("abstain40", "gate", env={"FAKE_JUDGE_DIR": str(JD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("abstaining", r.text)
        mm = text / "05_pass2" / "_jury" / "gate" / "ds-A--mm.md"
        self.assertIn("|Maybe|", mm.read_text(encoding="utf-8"))
        mimo = text / "05_pass2" / "_jury" / "gate" / "ds-A--mimo.md"
        self.assertIn("|Yes|", mimo.read_text(encoding="utf-8"))

    # 81 -- judge-stress accepts name:model roster entries ─────────────────────

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"),
                         "judge-stress is a live bash tool (POSIX-only)")
    def test_81_judge_stress_named_roster(self):
        JSM = self.h.sandbox / "jsmock"
        JSM.mkdir(parents=True, exist_ok=True)
        call_sh = JSM / "call.sh"
        call_sh.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$1\" >> \"${CALLLOG:?}\"\n"
            "QF=\"$6\"\n"
            "qid=\"$(grep -i 'Who does what to whom' \"$QF\" | head -1 | sed 's/^Q\\([0-9][0-9]*\\).*/\\1/')\"\n"
            "narrow=\"$(grep -i 'cleft or relative construction' \"$QF\" | head -1 | sed 's/^Q\\([0-9][0-9]*\\).*/\\1/')\"\n"
            "expected=No\n"
            "case \"$5\" in *correct.en.md) expected=Yes ;; esac\n"
            "while IFS= read -r line; do\n"
            "  n=\"${line%%|*}\"\n"
            "  v=\"Maybe|fixture\"\n"
            "  if [ \"$n\" = \"Q${qid}\" ] || [ \"$n\" = \"Q${narrow}\" ]; then\n"
            "    v=\"$expected|fixture\"\n"
            "  fi\n"
            "  printf '%s|%s\\n' \"$n\" \"$v\"\n"
            "done < \"$QF\" > \"$3\"\n"
            "exit 0\n", encoding="utf-8")
        call_sh.chmod(0o755)
        CALLLOG = JSM / "model.log"
        out_log = JSM / "out.log"
        env = dict(self.h.base_env())
        env["CALLLOG"] = str(CALLLOG)
        env["CALL"] = str(call_sh)
        import subprocess as sp
        proc = sp.run(["bash", str(self.h.sandbox / "bin" / "judge-stress.sh"),
                       "mm:example/x", "mimo:example/y"],
                      cwd=self.h.sandbox, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(proc.returncode, 0, "judge-stress failed on a named roster")
        log = CALLLOG.read_text(encoding="utf-8")
        self.assertIn("example/x", log)
        self.assertNotIn("mm:", log, "judge-stress passed a role-spec entry verbatim")
        self.assertIn("STRESS PASS", proc.stdout)

    # 82 -- a failed dependency stamp is loud, not silent ───────────────────────

    def test_82_dep_stamp_failure_loud(self):
        text = self.text("dep38")
        for d in ("00_source", "02_brief", "03_glossary", ".deps"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        self.approve("dep38", "03_glossary/binding.md")
        (text / ".deps" / "glossary.json").mkdir()  # dep-write cannot open a directory
        r = self.run_cli("dep38", "restamp", "glossary")
        # a failed stamp write aborts the phase, loudly: evidence that cannot be
        # stamped must not look current
        self.assertEqual(r.rc, 1, f"a failed stamp write should abort, not pass (rc={r.rc}): {r.text}")
        self.assertIn("dep-record: could not write", r.text)
        self.assertIn("evidence for 'glossary' is now missing", r.text)
        import shutil
        shutil.rmtree(text / ".deps" / "glossary.json")
        r = self.run_cli("dep38", "restamp", "glossary")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / ".deps" / "glossary.json").is_file())

    # 83 -- working-tree guard: added and removed paths are both reported ───────

    def test_83_working_tree_guard(self):
        import subprocess as sp
        import shutil as _shutil
        G39 = self.h.sandbox / "guardrepo39"
        G39.mkdir(parents=True, exist_ok=True)
        (G39 / "bin").mkdir(exist_ok=True)
        (G39 / "prompts").mkdir(exist_ok=True)
        # the guard lives in literary_translation/call.py; give the throwaway repo the same package
        _shutil.copytree(self.h.sandbox / "literary_translation", G39 / "literary_translation",
                         ignore=_shutil.ignore_patterns("__pycache__", "*.pyc"))
        _shutil.copy(self.h.sandbox / "prompts" / "digest.md", G39 / "prompts" / "digest.md")
        (G39 / "tracked.md").write_text("tracked\n", encoding="utf-8")
        sp.run(["git", "-C", str(G39), "init", "-q"], check=True, capture_output=True)
        sp.run(["git", "-C", str(G39), "-c", "user.email=list@example.invalid", "-c", "user.name=list", "add", "-A"],
               check=True, capture_output=True)
        sp.run(["git", "-C", str(G39), "-c", "user.email=list@example.invalid", "-c", "user.name=list", "commit", "-qm", "init"],
               check=True, capture_output=True)
        # the CLI call subcommand, invoked from the git repo
        env = dict(self.h.base_env())
        env["LT_TIMEOUT"] = "10"
        env["FAKE_WRITE"] = str(G39 / "stray39.txt")
        proc = sp.run([sys.executable, "-m", "literary_translation", "call", "fake/model", "digest",
                       str(G39 / "out.md")],
                      cwd=G39, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertIn("call guard: working tree changed", proc.stdout + proc.stderr)
        self.assertIn("stray39.txt", proc.stdout + proc.stderr)
        env2 = dict(self.h.base_env())
        env2["LT_TIMEOUT"] = "10"
        env2["FAKE_DELETE"] = str(G39 / "tracked.md")
        proc = sp.run([sys.executable, "-m", "literary_translation", "call", "fake/model", "digest",
                       str(G39 / "out2.md")],
                      cwd=G39, env=env2, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertIn("call guard: working tree changed", proc.stdout + proc.stderr)
        self.assertIn("tracked.md", proc.stdout + proc.stderr)

    # 84 -- sweep: policy-conflict refusal; failed check is not "nothing to check"

    def test_84_sweep(self):
        text = self.text("sweep36")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Test fixture decision (waived: sweep fixture).\n\n"
            "Inventions policy: license-pun\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "1. **Ted Deulars** - invent a pun name.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("Simon\n", encoding="utf-8")
        (text / "03_glossary" / "inventions.md").write_text(
            "| SOURCE | PINNED ENGLISH | SOUND | JOKE | SCORE | MECHANISM | FUNNY | JOKE PHRASE |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| Ted Deulars | Don Key | sounds like donkey | a donkey is a fool | 0.90 | free | - | - |\n",
            encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|Every invented joke name must be a hearable homophone of the French. (R1)\n",
            encoding="utf-8")
        r = self.run_cli("sweep36", "sweep")
        self.assertNotEqual(r.rc, 0, "sweep accepted a homophone demand the table waives")
        self.assertIn("policy-check", r.text)
        # a failed check is not reported as "nothing to check"
        text = self.text("sweep36b")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Test fixture decision (waived: sweep fixture).\n",
            encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "03_glossary" / "inventions.md").write_text(
            "| SOURCE | PINNED ENGLISH | SOUND | JOKE | SCORE | MECHANISM | FUNNY | JOKE PHRASE |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| Ted Deulars | x |\n", encoding="utf-8")
        r = self.run_cli("sweep36b", "sweep")
        self.assertEqual(r.rc, 2, r.text)
        self.assertNotIn("nothing to check yet", r.text)
        # a delivered text is archived: the check must say so, not refuse silently
        (text / "09_final").mkdir(parents=True, exist_ok=True)
        (text / "09_final" / "target.md").write_text("published prose\n", encoding="utf-8")
        r = self.run_cli("sweep36b", "sweep")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("this text is archived", r.text)

    # 85 -- calib skips the coverage pass when the gate caught every mutant ----

    def test_85_calib_coverage_skip(self):
        text = self.text("calib39")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "05_pass2/_jury/calib", "05_pass2/_jury/calib-align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Une phrase. Deux phrases.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|Names kept.\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "KEY.md").write_text(
            "M1|neg\nM2|term\nM3|drop\nM4|gloss\n", encoding="utf-8")
        (text / "06_qa" / "mutants" / "parent.md").write_text("clean\n", encoding="utf-8")
        for m in (1, 2, 3, 4):
            (text / "06_qa" / "mutants" / f"m{m}.md").write_text(f"mutant {m}\n", encoding="utf-8")
        for J in ("j2", "j3", "j4"):
            (text / "05_pass2" / "_jury" / "calib" / f"parent--{J}.md").write_text(
                "Q01|Yes|ok\n", encoding="utf-8")
            for m in (1, 2, 3, 4):
                (text / "05_pass2" / "_jury" / "calib" / f"m{m}--{J}.md").write_text(
                    "Q01|No|x\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "calib-align" / f"parent--{J}.md").write_text(
                "S1|OK|\nS2|OK|\n", encoding="utf-8")
        env = {"JUDGES": "j2=example/panel/j2 j3=example/panel/j3 j4=example/panel/j4"}
        r = self.run_cli("calib39", "calib", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("coverage pass skipped", r.text)
        self.assertFalse(list((text / "05_pass2" / "_jury" / "calib-align").glob("m*.md")),
                         "calib judged coverage for mutants the gate already caught")
        self.assertIn("model calls 0", r.text)

    # 86 -- corpus: sweep accepts the brief prep actually produced ────────────

    def test_86_corpus_maupassant(self):
        text = self.text("corpus41")
        for d in ("06_qa", ".deps"):
            (text / d).mkdir(parents=True, exist_ok=True)
        fixtures = Path(__file__).resolve().parent / "fixtures" / "maupassant-206"
        shutil.copytree(fixtures / "00_source", text / "00_source")
        shutil.copytree(fixtures / "02_brief", text / "02_brief")
        shutil.copytree(fixtures / "03_glossary", text / "03_glossary")
        shutil.copy2(fixtures / "06_qa" / "questions-quality.md", text / "06_qa" / "questions-quality.md")
        shutil.copy2(fixtures / "06_qa" / "terms.txt", text / "06_qa" / "terms.txt")
        self.h.dep_write(text / ".deps" / "voice-card.json",
                         text / "02_brief" / "brief.md",
                         self.h.sandbox / "prompts" / "voice-card.md")
        r = self.run_cli("corpus41", "sweep")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("sweep PASSED", r.text)
        self.assertEqual(r.text.count("[ok]"), 4, r.text)
        # the voice stamp must notice the brief moving
        with (text / "02_brief" / "brief.md").open("a", encoding="utf-8") as fh:
            fh.write("\n- [R35] drift test\n")
        r = self.run_cli("corpus41", "sweep")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("[FAIL] voice card matches the brief", r.text)

    # 87 -- corpus: sweep certifies an inventions table with its hearings ──────

    def test_87_corpus_inventions(self):
        fixture = Path(__file__).resolve().parent / "fixtures" / "invented-inventions"
        text = self.text("corpus42")
        for d in ("00_source", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(fixture, text, dirs_exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        r = self.run_cli("corpus42", "sweep")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("[ok]   inventions table is publishable", r.text)
        self.assertIn("sweep PASSED", r.text)
        # without hearings the same table must be refused
        shutil.rmtree(text / "03_glossary" / "hear")
        r = self.run_cli("corpus42", "sweep")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("homophone is not hearing-tested", r.text)

    # 88 -- prep refuses to skip a brief that fails check-brief ───────────────

    def test_88_prep_invalid_brief(self):
        text = self.text("prep43")
        for d in ("00_source", "02_brief"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n\nno numbered decisions here\n", encoding="utf-8")
        r = self.run_cli("prep43", "prep")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("fails check-brief", r.text)
        self.assertIn("model calls 0", r.text)

    # 89 -- canary: blanket flags warn; a clean draft plants faults ───────────

    def test_89_canary(self):
        text = self.text("canary37")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|Names kept.\nQ02|QG|Numbers kept.\nQ03|QQ|Rhythm.\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("x\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md", "06_qa/terms.txt"):
            self.approve("canary37", rel)
        r = self.run_cli("canary37", "canary", "ds")
        self.assertRegex(r.text, r"canary: [0-9]+ question\(s\) failed of [0-9]+ \([0-9]+%\)")
        self.assertIn("nothing tripped on a clean first draft", r.text)
        self.assertIn("planting faults in it to test the set", r.text)
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("did not catch every planted fault", r.text)
        # blanket-failure branch: every judge says No on every question
        shutil.rmtree(text / "05_pass2")
        shutil.rmtree(text / "jd", ignore_errors=True)
        jd = text / "jd"
        jd.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (jd / f"j-{i}.txt").write_text("Q01|No|bad\nQ02|No|bad\n", encoding="utf-8")
        for i in (4, 5, 6, 7, 8, 9):
            (jd / f"j-{i}.txt").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (jd / "counter").unlink(missing_ok=True)
        r = self.run_cli("canary37", "canary", "ds", env={"FAKE_JUDGE_DIR": str(jd)})
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("most questions fail one first draft", r.text)
        self.assertRegex(r.text, r"2 question\(s\) failed of 2 \(100%\)")
        # a specific flag (one question caught) is accepted with exit 0
        shutil.rmtree(text / "05_pass2")
        shutil.rmtree(text / "jd", ignore_errors=True)
        jd = text / "jd"
        jd.mkdir(parents=True, exist_ok=True)
        for i in (1, 2, 3):
            (jd / f"j-{i}.txt").write_text("Q01|No|bad\nQ02|Yes|ok\n", encoding="utf-8")
        for i in (4, 5, 6, 7, 8, 9):
            (jd / f"j-{i}.txt").write_text("Q01|Yes|ok\nQ02|Yes|ok\n", encoding="utf-8")
        (jd / "counter").unlink(missing_ok=True)
        r = self.run_cli("canary37", "canary", "ds", env={"FAKE_JUDGE_DIR": str(jd)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("flags are specific", r.text)

    # 90 -- the run summary states the phase against its expected call count ----

    def test_90_budget_summary(self):
        text = self.text("budget34")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|q\n", encoding="utf-8")
        for A in ("ds-A", "ds-B"):
            (text / "05_pass2" / f"{A}.md").write_text(f"cand {A}\n", encoding="utf-8")
        r = self.run_cli("budget34", "gate")
        self.assertRegex(r.text, r"budget [0-9]+ calls vs ~[0-9]+ expected")
        self.assertRegex(r.text, r"budget 12 calls vs ~12 expected")

    # 91 -- adjudication skips a candidate that already failed the gate ─────────

    def test_91_factqa_adj_skips_gate_fail(self):
        text = self.text("factqa23")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/factqa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|Fact check.\n", encoding="utf-8")
        for A in ("ds-A", "ds-B"):
            (text / "05_pass2" / f"{A}.md").write_text(f"candidate {A}\n", encoding="utf-8")
            (text / "06_qa" / "factqa" / f"{A}.adj.md").write_text(
                "Q01|QG|Fact check (source Q1): x The source answer is: y.\n", encoding="utf-8")
        for J in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "gate" / f"ds-A--{J}.md").write_text(
                "Q01|Yes|ok\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "gate" / f"ds-B--{J}.md").write_text(
                "Q01|No|dropped\n", encoding="utf-8")
        r = self.run_cli("factqa23", "factqa-adjudicate")
        self.assertIn("ds-B already failed the gate - skipped", r.text)
        self.assertTrue((text / "05_pass2" / "_jury" / "factqa" / "ds-A--mm.md").is_file(),
                        "adjudication skipped the gate-PASS candidate")
        self.assertFalse((text / "05_pass2" / "_jury" / "factqa" / "ds-B--mm.md").exists(),
                         "adjudication wrote verdicts for a gate-FAILed candidate")

    # 92 -- generic role defaults + role independence ─────────────────────────

    def test_92_generic_roles_and_independence(self):
        text = self.text("roles26")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")

        def role_env():
            return {"PRODUCERS": "example/alpha-flash", "PRODUCERS_OVERRIDE": "",
                    "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
                    "CRITICS": "example/bravo-flash"}

        for C in ("02_brief/brief.md", "03_glossary/binding.md"):
            self.approve("roles26", C, env=role_env())
        r = self.run_cli("roles26", "produce", env=role_env())
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / "alpha_flash-A.md").is_file(),
                        "a bare model id did not derive its slot name")
        r = self.run_cli("roles26", "gate", env=role_env())
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / "05_pass2" / "_jury" / "gate" / "alpha_flash-A--golf_flash.md").is_file(),
                        "the gate did not use the derived judge slot name")
        engines = text / ".deps" / "engines-gate.txt"
        self.assertTrue(engines.is_file(), "the gate roster was not recorded")
        self.assertIn("judges=golf_flash delta_flash echo_flash", engines.read_text(encoding="utf-8"))
        # producer and judge resolving to the same model are refused
        r = self.run_cli("fixture", "review", env={
            "PRODUCERS": "writer:example/alpha-flash",
            "PRODUCERS_OVERRIDE": "",
            "JUDGES": "judge:example/alpha-flash"})
        self.assertNotEqual(r.rc, 0, "a producer and a judge resolving to the same model should be refused")
        self.assertIn("same model", r.text)
        # a duplicated judge model in two slots is refused
        r = self.run_cli("fixture", "review", env={
            "PRODUCERS": "example/alpha-flash",
            "PRODUCERS_OVERRIDE": "",
            "JUDGES": "j1:example/golf-flash j2:example/golf-flash"})
        self.assertNotEqual(r.rc, 0, "a duplicate judge model in two slots should be refused")
        self.assertIn("distinct models", r.text)
        # a judge in the producer's family is refused
        r = self.run_cli("fixture", "review", env={
            "PRODUCERS": "example/alpha-flash",
            "PRODUCERS_OVERRIDE": "",
            "JUDGES": "example/alpha-reasoner"})
        self.assertNotEqual(r.rc, 0, "a judge in the producer's family should be refused")
        self.assertIn("same family as producer", r.text)

    # 93 -- restamp: a deliberate, re-approved edit refreshes its stamp ────────

    def test_93_restamp(self):
        text = self.text("restamp27")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        r = self.run_cli("restamp27", "restamp", "glossary")
        self.assertNotEqual(r.rc, 0, "restamp re-stamped an artefact nobody approved")
        self.assertIn("needs approval", r.text)
        self.approve("restamp27", "03_glossary/binding.md")
        r = self.run_cli("restamp27", "restamp", "glossary")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((text / ".deps" / "glossary.json").is_file())
        r = self.run_cli("restamp27", "restamp", "gate")
        self.assertNotEqual(r.rc, 0, "restamp accepted a verdict cache (gate)")
        self.assertIn("unknown artefact", r.text)
        r = self.run_cli("restamp27", "restamp", "terms")
        self.assertNotEqual(r.rc, 0, "restamp stamped terms.txt that was never approved")

    # 94 -- review names the stale gate cache and the published -P ─────────────

    def test_94_review_stale_gate_cache(self):
        import hashlib
        text = self.text("review28")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/questions",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "bp-A.md").write_text("cand\n", encoding="utf-8")
        (text / "05_pass2" / "bp-A-P.md").write_text("polished\n", encoding="utf-8")
        (text / "05_pass2" / "_jury" / "gate" / "bp-A-P--mm.md").write_text(
            "Q01|Yes|\n", encoding="utf-8")
        r = self.run_cli("review28", "review")
        self.assertNotIn("STALE", r.text, "review called a missing stamp stale")
        deps = [text / "06_qa" / "questions-quality.md", text / "02_brief" / "brief.md",
                text / "03_glossary" / "binding.md", text / "05_pass2" / "bp-A.md",
                text / "05_pass2" / "_jury" / "gate"]
        import json
        rec = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in deps
               if p.is_file()}
        (text / ".deps").mkdir(exist_ok=True)
        (text / ".deps" / "gate.json").write_text(json.dumps(rec))
        (text / "03_glossary" / "binding.md").write_text("# binding v2\n", encoding="utf-8")
        r = self.run_cli("review28", "review")
        self.assertIn("05_pass2/_jury/gate", r.text, "review did not report the stale gate cache")
        self.assertIn("changed:", r.text)
        self.assertIn("binding.md", r.text, "review did not name the changed binding")
        self.assertIn("published target's own verdicts", r.text,
                      "review did not flag the published -P verdicts as separate")

    # 95 -- invent: pin the joke names ─────────────────────────────────────────

    def test_95_invent(self):
        text = self.text("invent30")
        for d in ("00_source", "02_brief", "03_glossary"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source with Ted Deulars.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "5. **Ted Deulars** — invent an English pejorative pun name.\n", encoding="utf-8")
        self.approve("invent30", "02_brief/brief.md")
        self.approve("invent30", "03_glossary/binding.md")
        r = self.run_cli("invent30", "invent")
        self.assertEqual(r.rc, 0, r.text)
        table = text / "03_glossary" / "inventions.md"
        self.assertIn("Ted DeLout", table.read_text(encoding="utf-8"))
        self.assertIn("| homophone |", table.read_text(encoding="utf-8"))
        self.assertIn("| FUNNY |", table.read_text(encoding="utf-8"))
        # funny votes pick the name even when IPA prefers another
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\nInventions policy: license-pun\n", encoding="utf-8")
        self.approve("invent30", "02_brief/brief.md")
        r = self.run_cli("invent30", "invent", env={
            "FAKE_FUNNY_PICK": "Ted Deadloss", "FAKE_HEAR": "dead loss",
            "INVENT_REGEN": "1"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("| Ted Deadloss |", table.read_text(encoding="utf-8"))
        self.assertIn("3x1", table.read_text(encoding="utf-8"))
        r = self.run_cli("invent30", "invent")
        self.assertIn("already pinned", r.text)
        r = self.run_cli("invent30", "produce")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("inventions.md", (text / "05_pass2" / "ds-A.md").read_text(encoding="utf-8"))
        # a failed re-draft keeps the pinned table
        bad30 = ("| SOURCE | PINNED ENGLISH | SOUND | JOKE |\n|---|---|---|---|\n"
                 "| Simon | Simon | Simon ~ Simon | kept as is |")
        r = self.run_cli("invent30", "invent", env={
            "FAKE_INVENTIONS": bad30, "INVENT_REGEN": "1"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("keeping the pinned table", r.text)
        self.assertIn("| Ted Deadloss |", table.read_text(encoding="utf-8"))
        # an incomplete candidate set is refused, no half-table left behind
        table.unlink()
        r = self.run_cli("invent30", "invent", env={
            "FAKE_INVENTIONS": bad30, "INVENT_REGEN": "1"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertFalse(table.exists(), "invent left an invalid table behind")

    # 96 -- doctor: read-only stamp/evidence view ─────────────────────────────

    def test_96_doctor(self):
        text = self.text("doctor")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2", "08_shadow"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A-P.md").write_text("polished\n", encoding="utf-8")
        (text / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        r = self.run_cli("doctor", "doctor")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("## stamps", r.text)
        self.assertIn("## evidence", r.text)
        self.assertIn("polish ds-A-P", r.text)
        self.assertIn("08_shadow/independent.md", r.text)
        self.assertIn("[ok] 08_shadow/independent.md", r.text)
        text = self.text("review28b")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "05_pass2" / "bp-A.md").write_text("candidate\n", encoding="utf-8")
        (text / "05_pass2" / "bp-A-P.md").write_text("polished\n", encoding="utf-8")
        self.approve("review28b", "05_pass2/bp-A-P.md")
        r = self.run_cli("review28b", "doctor")
        self.assertIn("approved but has no polish stamp", r.text)

    # 97 -- pick enforces bold article-bearing binding names ──────────────────

    def test_97_bind29_article_binding(self):
        text = self.text("bind29")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/factqa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(
            "Simon was the son of la Blanchotte.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text(
            "1. **la Blanchotte** - the article is part of the name.\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        (text / "06_qa" / "factqa" / "questions.md").write_text(
            "1. Who is Simon the son of?\n", encoding="utf-8")
        (text / "06_qa" / "terms.txt").write_text("Simon\nkept winking shrewdly\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text(
            "Simon is the son of la Blanchotte.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-B.md").write_text(
            "Simon is the son of Blanchotte.\n", encoding="utf-8")
        for A in ("ds-A", "ds-B"):
            (text / "05_pass2" / "_jury" / "gate" / f"{A}--mm.md").write_text(
                "Q01|Yes|\nQ02|Yes|\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "gate" / f"{A}--mimo.md").write_text(
                "Q01|Yes|\nQ02|Yes|\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "align" / f"{A}--mm.md").write_text(
                "S1|OK|\n", encoding="utf-8")
            (text / "05_pass2" / "_jury" / "align" / f"{A}--mimo.md").write_text(
                "S1|OK|\n", encoding="utf-8")
            (text / "06_qa" / "factqa" / f"{A}.cmp.md").write_text("Q1|SAME|\n", encoding="utf-8")
            (text / "06_qa" / "factqa" / f"{A}.cmp2.md").write_text("Q1|SAME|\n", encoding="utf-8")
        sent = text / "06_qa" / "source-sentences.md"
        sent.write_text("S1: test sentence\n", encoding="utf-8")
        src = text / "00_source" / "source.txt"
        brief = text / "02_brief" / "brief.md"
        glos = text / "03_glossary" / "binding.md"
        qfile = text / "06_qa" / "questions-quality.md"
        cand = [text / "05_pass2" / "ds-A.md", text / "05_pass2" / "ds-B.md"]
        fq = text / "06_qa" / "factqa"
        fqev = [fq / "ds-A.cmp.md", fq / "ds-A.cmp2.md", fq / "ds-B.cmp.md", fq / "ds-B.cmp2.md"]
        prompts = self.sandbox / "prompts"
        self.stamp_evidence("bind29", "gate", qfile, brief, glos,
                            prompts / "judge-fidelity.md", src)
        self.stamp_evidence("bind29", "align", glos, prompts / "align.md", brief, src, sent)
        self.stamp_evidence("bind29", "factqa-evidence", src, brief,
                            prompts / "factqa-questions.md", prompts / "factqa-answer.md",
                            prompts / "factqa-compare.md", prompts / "backtranslate.md",
                            prompts / "factqa-source-agree.md", *cand, *fqev)
        r = self.run_cli("bind29", "pick")
        self.assertEqual(r.rc, 0, r.text)
        sheet = (text / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8")
        self.assertIn("| ds-B | FAIL |", sheet)
        self.assertIn("missing=la Blanchotte", sheet)
        self.assertIn("| ds-A | PASS |", sheet)
        self.assertIn("(+1 suspect)", sheet)
        self.assertIn("so advisory, not a candidate failure", sheet)

    # 98 -- rulings: one generated question per uncited brief decision ─────────

    def test_98_rulings(self):
        text = self.text("rulings31")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] Keep the present tense.\n- [R2] UK English throughout.\n",
            encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|Something already checked (R1).\n", encoding="utf-8")
        self.approve("rulings31", "02_brief/brief.md")
        r = self.run_cli("rulings31", "rulings")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("(R2)", (text / "06_qa" / "questions-quality.md").read_text(encoding="utf-8"))
        self.assertIn("R2 -> Q02", r.text)
        r = self.run_cli("rulings31", "rulings")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("already has a check", r.text)

    # 99 -- fix-gate carries voice faults onto the same repair path ────────────

    def test_99_voice_fault_not_staged(self):
        text = self.text("voice32")
        for d in ("00_source", "02_brief", "03_glossary", "05_pass2",
                  "06_qa", "07_fixes/_hot"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            '# brief\n- [R9] Tags inverted, "croak I".\n', encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "03_glossary" / "voice-card.md").write_text(
            'V4 [R9] Inverted tags: "croak I".\n', encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        self.approve("voice32", "02_brief/brief.md")
        self.approve("voice32", "03_glossary/voice-card.md")
        (text / "05_pass2" / "ds-A.md").write_text(
            "Up! croak I. Then I say it plainly.\n", encoding="utf-8")
        (text / "07_fixes" / "_hot" / "ds-A.voice.md").write_text(
            '## V4 [R9]: tag used both ways\nSPAN: "I say it"\nRULED: "croak I"\nWHY: both forms.\n',
            encoding="utf-8")
        r = self.run_cli("voice32", "fix-gate", "ds-A", env={
            "FAKE_VERDICT": "Up! croak I. Then I say it plainly.\nFIXLOG\nV4 - reworded"})
        self.assertFalse((text / "05_pass2" / "ds-A-F.md").exists(),
                         "fix-gate staged a repair that still contradicts the voice card")

    # 100 -- fact-QA retry survives a failed call and an incomplete answer ─────

    def test_100_retry_survives_failed_call(self):
        text = self.text("retry32")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa/mutants",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        for J in ("mm", "mimo", "gem"):
            (text / "05_pass2" / "_jury" / "gate" / f"ds-A--{J}.md").write_text(
                "Q01|Yes|ok\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md",
                    "06_qa/questions-quality.md"):
            self.approve("retry32", rel)
        RD = text / "fqcounter"
        RD.mkdir(parents=True, exist_ok=True)
        (RD / "f-1.txt").write_text("Q1: only one of two\n", encoding="utf-8")
        for n in range(2, 9):
            (RD / f"f-{n}.txt").write_text("Q1: one\nQ2: two\n", encoding="utf-8")
        (RD / "counter").unlink(missing_ok=True)
        r = self.run_cli("retry32", "factqa-all", env={"FAKE_FACTQA_DIR": str(RD)})
        self.assertNotIn("unbound variable", r.text)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("incomplete", r.text)

    # 101 -- role names are model ids or explicit label=model bindings ─────────

    def test_101_role_names_required(self):
        r = self.run_cli("aliases37", "prep", env={"JUDGES": "qwen"})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("not a model id", r.text)
        r = self.run_cli("aliases37", "prep", env={
            "JUDGES": "mm=example/golf-flash"})
        self.assertNotIn("not a model id", r.text,
                         "an explicit label=model binding was refused")

    # 102 -- a text's .env is the roster that runs ─────────────────────────────

    def test_102_env_roster(self):
        text = self.text("roster36")
        for d in ("00_source", "02_brief", "03_glossary"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(
            "Un texte source pour la panoplie.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / ".env").write_text(
            'PRODUCERS="example/alpha-flash"\n'
            'JUDGES="example/delta-flash example/echo-flash example/charlie-flash"\n'
            'SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")

        def run_clean():
            env = {}
            for k in ("PRODUCERS", "PRODUCERS_OVERRIDE", "JUDGES", "CRITICS", "UTILITY",
                      "FACTQA_MODEL"):
                env[k] = ""
            env["SHADOW_MODEL"] = os.environ.get("SHADOW_MODEL", "")
            return self.run_cli("roster36", "prep", env=env)

        r = run_clean()
        self.assertIn("judges delta_flash echo_flash charlie_flash", r.text)
        self.assertIn("shadow example/foxtrot-flash", r.text)
        # an explicit env var beats the file
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "",
            "SHADOW_MODEL": "example/golf-flash"})
        self.assertIn("shadow example/golf-flash", r.text)
        self.assertIn("judges delta_flash echo_flash charlie_flash |", r.text)
        # LT_ENV names a scenario file directly; a missing file is an error
        (text / ".env").replace(text / "scenario.env")
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "",
            "SHADOW_MODEL": "", "LT_ENV": str(text / "scenario.env")})
        self.assertIn("judges delta_flash echo_flash charlie_flash", r.text)
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "",
            "SHADOW_MODEL": "", "LT_ENV": str(text / "nothing.env")})
        self.assertEqual(r.rc, 2, r.text)
        (text / "scenario.env").replace(text / ".env")
        # the legacy filename still loads
        (text / ".env").replace(text / "roster.env")
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "", "SHADOW_MODEL": ""})
        self.assertIn("judges delta_flash echo_flash charlie_flash", r.text)
        (text / "roster.env").unlink()
        # a shadow from the panel's own families is refused
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "",
            "SHADOW_MODEL": "opencode-go/glm-5.3-flash"})
        self.assertNotEqual(r.rc, 0, "a shadow inside the judge panel was accepted")
        self.assertIn("same family as judge", r.text)
        # inline comments must not leak into values
        (text / ".env").write_text(
            'PRODUCERS="example/alpha-flash"\n'
            'JUDGES="example/delta-flash example/echo-flash example/charlie-flash"  # panel\n'
            'SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "", "SHADOW_MODEL": ""})
        self.assertIn("judges delta_flash echo_flash charlie_flash", r.text)
        # known timeout knobs are accepted; an unknown key is FATAL (a typo must
        # not silently keep a default, and a dropped knob must not silently run)
        with (text / ".env").open("a", encoding="utf-8") as fh:
            fh.write('LT_TIMEOUT_JUDGE_HEAVY="example/charlie-flash"\n')
            fh.write('LT_TIMEOUT_JUDGE="900"\n')
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "", "SHADOW_MODEL": ""})
        self.assertNotIn("unknown key", r.text)
        with (text / ".env").open("a", encoding="utf-8") as fh:
            fh.write('JUDGE="example/charlie-flash"\n')
        r = self.run_cli("roster36", "prep", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "", "SHADOW_MODEL": ""})
        self.assertNotEqual(r.rc, 0, "an unknown .env key was accepted")
        self.assertIn("unknown key 'JUDGE'", r.text)
        self.assertIn("ENV_ALLOWLIST", r.text)
        # drop the bad line so the rest of the case can run
        env_text = (text / ".env").read_text(encoding="utf-8")
        (text / ".env").write_text(
            "".join(l for l in env_text.splitlines(True) if not l.startswith("JUDGE=")),
            encoding="utf-8")
        # LT_ENV must reach `health` too
        he = self.h.sandbox / "health.env"
        he.write_text('SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")
        r = self.run_cli("roster36", "health", env={
            "PRODUCERS": "", "PRODUCERS_OVERRIDE": "", "JUDGES": "", "CRITICS": "",
            "UTILITY": "", "FACTQA_MODEL": "",
            "SHADOW_MODEL": "", "LT_ENV": str(he)})
        self.assertIn("shadow (example/foxtrot-flash)", r.text)

    # 103 -- the shadow phase refuses an unset model ───────────────────────────

    def test_103_noshadow_model_refused(self):
        text = self.text("noshadow")
        for d in ("00_source", "02_brief", "03_glossary"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Un texte.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        r = self.run_cli("noshadow", "shadow", env={"SHADOW_MODEL": ""})
        self.assertNotEqual(r.rc, 0, "shadow drafted with no SHADOW_MODEL")
        self.assertIn("SHADOW_MODEL is not set", r.text)
        self.assertNotIn("next: assemble", r.text)

    # 104 -- critique carry is a live path, not a dead feature ───────────────

    def test_104_critique_carry(self):
        text = self.text("carry104")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate", "05_pass2/_jury/align"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "02_brief" / "ucp-list.md").write_text("# ucp\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("winner text\n", encoding="utf-8")
        for rel in ("02_brief/brief.md", "03_glossary/binding.md"):
            self.approve("carry104", rel)
        CD = text / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"winner text" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM|"winner" vs « le texte » - stilted\n', encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P3|OVER-GENERALISING|"winner" vs « le texte » - generic\n', encoding="utf-8")
        (CD / "counter").unlink(missing_ok=True)
        r = self.run_cli("carry104", "critique", "ds-A", env={
            "CRITICS": "fable=example/bravo-flash",
            "CRITIC_RUNS": "1", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        critique = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertIn("P1|TOO LITERAL", critique)
        self.approve("carry104", "07_fixes/critique.md")
        # A re-critique of the same candidate must carry the approved list forward
        # instead of aborting on the merge's output-equals-carry refusal.
        r = self.run_cli("carry104", "critique", "ds-A", env={
            "CRITICS": "fable=example/bravo-flash",
            "CRITIC_RUNS": "2", "FAKE_CRITIQUE_DIR": str(CD)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("carrying the previously approved list forward", r.text)
        critique2 = (text / "07_fixes" / "critique.md").read_text(encoding="utf-8")
        self.assertIn("+ carry", critique2)
        self.assertIn("RHYTHM", critique2)
        self.assertIn("OVER-GENERALISING", critique2)

    # 105 -- a paratext ruling waived via SKIP|publish is recorded ──────────

    def _seed_waivable_brief(self, slug):
        text = self.text(slug)
        for d in ("00_source", "02_brief", "03_glossary", "06_qa"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text(
            "# brief\n\n- [R1] The edition ships with a translator's foreword.\n",
            encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text("Q01|QG|names kept.\n", encoding="utf-8")
        self.approve(slug, "02_brief/brief.md")
        return text

    def test_105_rulings_waive(self):
        text = self._seed_waivable_brief("waive105")
        r = self.run_cli("waive105", "rulings", env={"FAKE_WAIVE_RULING": "1"})
        self.assertEqual(r.rc, 0, r.text)
        pl = text / "06_qa" / "rulings-publish.md"
        self.assertTrue(pl.is_file(), "the waive was never recorded")
        self.assertIn("R1", pl.read_text(encoding="utf-8"))
        self.assertIn("waived for publish", r.text)
        # the waived ruling must not resurface as a coverage gap
        r = self.run_cli("waive105", "sweep")
        self.assertEqual(r.rc, 0, r.text)

    # 106 -- check and sweep agree on a waived paratext ruling ───────────────

    def test_106_check_sweep_agree(self):
        text = self._seed_waivable_brief("waive106")
        r = self.run_cli("waive106", "rulings", env={"FAKE_WAIVE_RULING": "1"})
        self.assertEqual(r.rc, 0, r.text)
        home = self._check_home()
        r = self.run_cli("waive106", "check", env={"HOME": str(home)})
        self.assertEqual(r.rc, 0, r.text)
        r = self.run_cli("waive106", "sweep")
        self.assertEqual(r.rc, 0, r.text)

    # 107 -- pass1 resolution reads the real producer draft, not a hardcoded name ──

    def test_107_pass1_draft_resolution(self):
        text = self.text("pass107")
        for d in ("00_source", "02_brief", "03_glossary", "04_pass1", "06_qa", "09_final"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "04_pass1" / "draft-ds.md").write_text("candidate ds text\n", encoding="utf-8")
        env = {"PRODUCERS_OVERRIDE": "ds=example/alpha-flash"}
        r = self.run_cli("pass107", "read", "pass1", env=env)
        self.assertNotIn("missing pass1 draft", r.text, r.text)
        self.assertNotIn("draft-bp.md", r.text, r.text)
        r = self.run_cli("pass107", "backtranslate", "pass1", env=env)
        self.assertNotIn("missing pass1 draft", r.text, r.text)
        # factqa pass1 resolves the draft the same way (it falls back to the
        # producer's short name, not a hardcoded bp).
        (text / "06_qa" / "backtranslation.md").write_text("backtranslated pass1 text\n", encoding="utf-8")
        r = self.run_cli("pass107", "factqa", "pass1", env=env)
        self.assertNotIn("missing 04_pass1/draft-bp.md", r.text, r.text)
        self.assertNotIn("missing pass1 draft", r.text, r.text)
        self.assertEqual(r.rc, 0, r.text)

    # 108 -- a stamped verdict that was deleted must not pass the evidence check ──

    def test_108_evidence_deleted_verdict(self):
        import literary_translation.context as context_mod
        import literary_translation.deps as translation_deps
        import literary_translation.roster as roster_mod
        text = self.text("evidence108")
        (text / "00_source").mkdir(parents=True, exist_ok=True)
        src = text / "00_source" / "source.txt"
        src.write_text("Source francais.\n", encoding="utf-8")
        verdict = text / "verdict.md"
        verdict.write_text("Q01|Yes|ok\n", encoding="utf-8")
        self.stamp_evidence("evidence108", "gate", src, verdict)
        env = dict(os.environ)
        env.update(DEFAULT_ROSTER_ENV)
        roster = roster_mod.resolve_roster(env)
        ctx = context_mod.Context(root=self.sandbox, textslug="evidence108",
                                 roster=roster, roster_pinned=None, t=text)
        self.assertEqual(translation_deps.evidence_current(ctx, "gate", "gate verdict", src, verdict), 0)
        verdict.unlink()
        self.assertNotEqual(
            translation_deps.evidence_current(ctx, "gate", "gate verdict", src, verdict), 0,
            "a deleted stamped verdict passed the evidence check")

    # 109 -- a fresh run-2 verdict with its own record survives the cleanup ────

    def test_109_gate_r2_cleanup(self):
        text = self.text("gate109")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        src = text / "00_source" / "source.txt"
        src.write_text("Source francais.\n", encoding="utf-8")
        brief = text / "02_brief" / "brief.md"
        brief.write_text("# brief\n", encoding="utf-8")
        glos = text / "03_glossary" / "binding.md"
        glos.write_text("# binding\n", encoding="utf-8")
        qfile = text / "06_qa" / "questions-quality.md"
        qfile.write_text("Q01|QG|names kept.\n", encoding="utf-8")
        gate_dir = text / "05_pass2" / "_jury" / "gate"
        (gate_dir / ".stamp").mkdir(parents=True, exist_ok=True)
        verdict = gate_dir / "ds-A--mm-r2.md"
        verdict.write_text("Q01|Yes|ok\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        self.h.dep_write(gate_dir / ".stamp" / "ds-A-r2.json", verdict, qfile, brief, glos, src)
        # The shared gate stamp records the shared inputs; stale it, then run gate.
        self.stamp_evidence("gate109", "gate", qfile, brief, glos, src)
        qfile.write_text("Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
        r = self.run_cli("gate109", "gate")
        self.assertTrue(verdict.is_file(),
                        "a fresh run-2 verdict with its own record must survive the stale-shared-stamp cleanup")

    # 110 -- the voice-card stamp records the glossary, so a binding move is caught ──

    def test_110_voice_card_glossary_stamp(self):
        text = self.text("voice110")
        for d in ("00_source", "02_brief", "03_glossary", ".deps"):
            (text / d).mkdir(parents=True, exist_ok=True)
        brief = text / "02_brief" / "brief.md"
        glos = text / "03_glossary" / "binding.md"
        brief.write_text("# brief\n\n- [R1] The edition ships with a translator's foreword.\n", encoding="utf-8")
        glos.write_text("# binding\n", encoding="utf-8")
        stamp = text / ".deps" / "voice-card.json"
        self.h.dep_write(stamp, brief, glos, self.h.sandbox / "prompts" / "voice-card.md")
        r = self.run_cli("voice110", "sweep")
        self.assertEqual(r.rc, 0, r.text)
        glos.write_text("# binding edited\n", encoding="utf-8")
        r = self.run_cli("voice110", "sweep")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("voice card matches the brief", r.text)

    # 111 -- rank clears the repair ledger at the top of every run ────────────

    def test_111_rank_ledger_reset(self):
        text = self._seed_rank3()
        ledger = text / ".deps" / "rank-repaired.txt"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text("ds-A\n", encoding="utf-8")
        r = self.run_cli("rank3", "rank", env={"FAKE_VERDICT": "WINNER|A"})
        self.assertEqual(r.rc, 0, r.text)
        self.assertFalse(ledger.is_file(),
                         "rank must clear the repair ledger at the top of the run")

    # 112 -- "<slug> health" honors the slug's .env and refuses a missing slug ──

    def test_112_health_slug_env(self):
        text = self.text("health112")
        (text / "00_source").mkdir(parents=True, exist_ok=True)
        (text / ".env").write_text(
            'SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")
        r = self.run_cli("health112", "health", env={"SHADOW_MODEL": ""})
        self.assertIn("shadow (example/foxtrot-flash)", r.text)
        r = self.run_cli("nosuchslug", "health")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("missing text directory", r.text)

    # 113 -- approve refuses arguments beyond the artefact ──────────────────

    def test_113_approve_extra_args(self):
        text = self.text("approve113")
        (text / "02_brief").mkdir(parents=True, exist_ok=True)
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        r = self.run_cli("approve113", "approve", "02_brief/brief.md", "--extra")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("unknown argument", r.text)

    # 114 -- reset warns before deleting a published target ─────────────────

    def test_114_reset_warns_about_published_target(self):
        text = self.text("reset114")
        for d in ("00_source", "09_final", ".deps"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (text / "09_final" / "target.md").write_text("published text\n", encoding="utf-8")
        r = self.run_cli("reset114", "reset", "--yes")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("published target", r.text)
        self.assertFalse((text / "09_final" / "target.md").exists())

    # 115 -- the tree guard excludes only the phase's own output file ───────

    def test_115_tree_guard_exact_match(self):
        # NUL-separated porcelain (-z): exact match, not substring; the phase's
        # own output is excluded, including when its path carries characters
        # plain porcelain would quote (accents, spaces, quotes).
        from literary_translation.call import _porcelain_status_lines
        lines = _porcelain_status_lines(" M texts/foo/bar.md\0?? texts/foo/bars.md\0",
                                        "texts/foo/bars.md")
        self.assertEqual(lines, [" M texts/foo/bar.md"])
        # an accented French slug: quoted under plain porcelain, verbatim under -z
        lines = _porcelain_status_lines("?? texts/l\u2019ombre/x.md\0?? texts/autre.md\0",
                                        "texts/l\u2019ombre/x.md")
        self.assertEqual(lines, ["?? texts/autre.md"])
        # a rename touching the output is excluded on either side
        lines = _porcelain_status_lines("R  texts/foo/new.md\0texts/foo/old.md\0?? keep.md\0",
                                        "texts/foo/old.md")
        self.assertEqual(lines, ["?? keep.md"])

    # 116 -- a judge that hits its budget is not retried with the same budget ─

    def test_116_judge_timeout_not_retried(self):
        text = self.text("timeout116")
        for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                  "05_pass2/_jury/gate"):
            (text / d).mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        (text / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (text / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (text / "06_qa" / "questions-quality.md").write_text(
            "Q01|QG|names kept.\n", encoding="utf-8")
        (text / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
        log = self.sandbox / "calls.log"
        r = self.run_cli("timeout116", "gate", env={"FAKE_MODE": "timeout",
                                                     "FAKE_CALL_LOG": str(log)})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("hit its timeout", r.text)
        calls = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
        self.assertEqual(len(calls), 1,
                         f"a judge timeout must not be retried with the same budget (calls: {calls!r})")

    # 117 -- a phase returning a non-int exit code is a failure, not a pass ──

    def test_117_dispatch_non_int_phase_return(self):
        text = self.text("disp117")
        (text / "00_source").mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        driver = self.sandbox / "driver.py"
        driver.write_text(
            "import collections\n"
            "import literary_translation.phases._registry as registry\n"
            "from literary_translation import cli\n"
            "def stub(ctx, args):\n"
            "    return 'not-an-int'\n"
            "registry._PHASES['review'] = stub\n"
            "cli.main(['disp117', 'review'])\n", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(driver)], cwd=self.sandbox,
            env=self.h.base_env({}), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("non-integer exit code", proc.stderr)


# ─── run phase: the end-to-end choreography ──────────────────────────────
#
# The `run` phase drives the whole pipeline with human sign-offs auto-approved
# through the real content-addressed approval machinery (note "auto (e2e)").
# The deterministic gates are never waived. Each test builds its own sandbox
# (fresh text dir), because a run mutates it and failed runs must not carry
# state into other tests.

RUN_MUTANTS = (
    "=== M1 ===\nvariant one\n=== M2 ===\nvariant two\n=== M3 ===\nvariant three\n"
    "=== M4 ===\nvariant four\n=== M5 ===\nvariant five\n=== KEY ===\n"
    "M1|negation inverted|expects: \"negation\"\nM2|count changed|expects: \"negation\"\n"
    "M3|noun swapped|expects: \"negation\"\nM4|clause dropped|expects: \"negation\"\n"
    "M5|polarity flipped|expects: \"negation\"\n")


class TestRunPhase(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.sandbox = self.h.sandbox
        self.tx = self.h.text("run-t")
        (self.tx / "00_source").mkdir(parents=True)
        (self.tx / "00_source" / "source.txt").write_text(
            "Froides, noires, les châtaignes grillées grillaient.\n", encoding="utf-8")

    def tearDown(self):
        self.h.cleanup()

    def _base_env(self, **extra):
        env = {"FAKE_VERDICT": RUN_MUTANTS,
               "FAKE_FAULT_PATH": "/06_qa/mutants/m",
               "FAKE_TERMS": "variant"}
        env.update(extra)
        return env

    def _polish_fixtures(self):
        """The critique and polish fake-backends' input fixtures."""
        CD = self.tx / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM / REGISTER|"variant two" vs « le texte » - stilted\n',
            encoding="utf-8")
        (CD / "run-3.txt").write_text(
            'P1|FLAT IDIOM|"variant three" vs « le texte » - weak\n',
            encoding="utf-8")
        PD = self.tx / "polish"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "variant polished text\nFIXLOG\nP1 - re-translated\nP2 - re-translated\n",
            encoding="utf-8")
        return CD, PD

    def _run(self, *args, env=None, timeout=900):
        return self.h.run("run-t", "run", *args,
                           env=env if env is not None else self._base_env(),
                           timeout=timeout)

    def _ctx(self):
        from literary_translation import context as context_mod
        from literary_translation import roster as roster_mod
        env = dict(os.environ)
        env.update(DEFAULT_ROSTER_ENV)
        roster = roster_mod.resolve_roster(env)
        return context_mod.Context(root=self.sandbox, textslug="run-t", roster=roster,
                                   roster_pinned=None, t=self.tx)

    def _auto_approvals(self):
        tsv = self.tx / "APPROVALS.tsv"
        rows = {}
        for line in tsv.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if parts and parts[0] and len(parts) >= 4 and "auto (e2e" in parts[3]:
                rows[parts[0]] = parts
        return rows

    # -- happy path ─────────────────────────────────────────────────────────

    def test_run_happy_path_through_polish(self):
        CD, PD = self._polish_fixtures()
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD))
        # --gated keeps the historic behavior: the run stops before publish and
        # hands the operator the publish command (the full-auto default publishes;
        # see test_run_default_publishes).
        r = self._run("--gated", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("[AUTO RUN] human sign-offs waived", r.text)
        self.assertIn("run: --gated", r.text)
        # the run stops before publish and hands the operator the publish command
        self.assertIn("next: literary-translation run-t publish bp-A", r.text)
        # the winner was adopted and the polished text staged
        self.assertTrue((self.tx / "05_pass2" / "bp-A-P.md").is_file())
        self.assertIn("variant polished text",
                      (self.tx / "05_pass2" / "bp-A-P.md").read_text(encoding="utf-8"))
        # the calibrated audit ran before critique, and its evidence is staged
        self.assertIn("idiom-audit: calibration PASS", r.text)
        audit = (self.tx / "07_fixes" / "idiom" / "audit.md").read_text(encoding="utf-8")
        self.assertIn("NO-ISSUES", audit)
        self.assertEqual(audit.count("judge: "), 2)
        for j in ("mm", "mimo", "gem"):
            if f"judge: {j}" in audit:
                self.assertIn(f"calib: {j} PASS", audit)
                self.assertIn(f"regression: {j} PASS", audit)
        self.assertTrue((self.tx / "07_fixes" / "idiom" / "calib.md").is_file())
        # every human sign-off the run waived is recorded by the real machinery
        rows = self._auto_approvals()
        for rel in ("02_brief/brief.md", "03_glossary/binding.md", "06_qa/terms.txt",
                    "03_glossary/voice-card.md", "06_qa/questions-quality.md",
                    "07_fixes/critique.md", "05_pass2/bp-A-P.md"):
            self.assertIn(rel, rows, f"expected an auto approval for {rel}")
        # auto-approvals are content-addressed: editing an approved file lapses it
        from literary_translation import approvals as _appr
        ctx = self._ctx()
        self.assertTrue(_appr.is_approved(ctx, "02_brief/brief.md"))
        brief = self.tx / "02_brief" / "brief.md"
        brief.write_text(brief.read_text(encoding="utf-8") + "\n- [R9] late edit\n",
                         encoding="utf-8")
        self.assertFalse(_appr.is_approved(ctx, "02_brief/brief.md"))

    def test_run_stops_when_critique_list_fails_format_check(self):
        # Full-auto waives the human sign-off, not a deterministic format check:
        # a merged polish list that fails check-critique is written but not
        # auto-approved, polish never starts, and the run stops with the remedy.
        CD, PD = self._polish_fixtures()
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" - flat; direction: re-solve\n',
            encoding="utf-8")
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD))
        r = self._run("--winner", "bp-A", env=env)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("failed check-critique", r.text)
        self.assertIn("check-critique FAIL", r.text)
        self.assertTrue((self.tx / "07_fixes" / "critique.md").is_file())
        self.assertNotIn("07_fixes/critique.md", self._auto_approvals())
        self.assertFalse((self.tx / "05_pass2" / "bp-A-P.md").exists())

    def test_run_resume_skips_canary_after_produce(self):
        """A resume after produce must not re-enter canary and plant faults again."""
        CD, PD = self._polish_fixtures()
        log = self.tx / "calls.log"
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
                             FAKE_CALL_LOG=str(log))
        r = self._run("--gated", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        first_calls = len(log.read_text(encoding="utf-8").splitlines())
        r = self._run("--gated", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("skipping canary", r.text)
        self.assertNotIn("planting faults", r.text)
        # The -P's polish stamp is current, so resume must not re-buy polish.
        self.assertIn("skipping polish", r.text)
        after_calls = len(log.read_text(encoding="utf-8").splitlines())
        self.assertEqual(after_calls, first_calls,
                         "a resume after a current polish must make no new model calls")

    def test_run_publish_variant(self):
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run("--winner", "bp-A", "--publish", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("published polished bp-A", r.text)
        self.assertIn("variant polished text",
                      (self.tx / "09_final" / "target.md").read_text(encoding="utf-8"))
        audit = (self.tx / "09_final" / "audit.md").read_text(encoding="utf-8")
        self.assertIn("shadow consensus GATE passed", audit)
        self.assertIn("reader probe GATE passed", audit)
        # the publish path waived the same sign-offs (recorded, lapsed on edit)
        rows = self._auto_approvals()
        for rel in ("07_fixes/critique.md", "05_pass2/bp-A-P.md"):
            self.assertIn(rel, rows)

    def test_run_default_publishes(self):
        # The default is full-auto: no --publish needed, the run publishes at the
        # end through publish's own gates.
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run("--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("run: full-auto", r.text)
        self.assertIn("published polished bp-A", r.text)
        self.assertIn("variant polished text",
                      (self.tx / "09_final" / "target.md").read_text(encoding="utf-8"))

    def test_run_no_foreword_skips_the_phase_and_publishes(self):
        # --no-foreword is the operator's explicit per-invocation opt-out: even
        # with a §10 context note in the brief the run drafts no translator's
        # note, carries the flag into the hand-off command (--gated) and the
        # auto-publish (full-auto), and records the deviation in the closing
        # waivers - loud, never silent.
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1",
            FAKE_BRIEF="# Brief\n\n## Decisions\n"
                       "- [R1] Fixture decision (waived: mock brief; no prose "
                       "is produced from it).\n\n"
                       "## 10. Context note\nloaded material.\n")
        r1 = self._run("--gated", "--no-foreword", "--winner", "bp-A", env=env)
        self.assertEqual(r1.rc, 0, r1.text)
        self.assertIn("skipping the translator's note", r1.text)
        # the hand-off command carries the opt-out verbatim, so the operator's
        # manual publish meets the same choice instead of the foreword gate
        self.assertIn("next: literary-translation run-t publish bp-A --no-foreword",
                      r1.text)
        self.assertFalse((self.tx / "09_final" / "foreword.md").exists())
        # resume in full-auto: the flag is per-invocation, so it is re-given
        # here and reaches the automatic publish call
        r2 = self._run("--no-foreword", "--winner", "bp-A", env=env)
        self.assertEqual(r2.rc, 0, r2.text)
        self.assertIn("published polished bp-A", r2.text)
        self.assertIn("variant polished text",
                      (self.tx / "09_final" / "target.md").read_text(encoding="utf-8"))
        self.assertFalse((self.tx / "09_final" / "foreword.md").exists())
        self.assertNotIn("09_final/foreword.md", self._auto_approvals())
        self.assertIn("foreword skipped (--no-foreword)", r2.text)

    def test_run_gated_publish_stops_at_tokens_allow(self):
        # --gated --publish: a pending tokens-allow.txt stops the run for a human
        # (rc=2) — the historic `run --publish` behavior.
        CD, PD = self._polish_fixtures()
        allow = self.tx / "09_final" / "tokens-allow.txt"
        allow.parent.mkdir(parents=True, exist_ok=True)
        allow.write_text("variant\n", encoding="utf-8")
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD))
        r = self._run("--gated", "--publish", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("tokens-allow.txt needs approval", r.text)
        self.assertFalse((self.tx / "09_final" / "target.md").exists())

    def test_run_full_auto_waives_tokens_allow(self):
        # Full-auto: a pending tokens-allow.txt is auto-approved with a distinct
        # note (so the waiver is identifiable in APPROVALS.tsv, not just in the
        # closing summary) and the run publishes anyway; the waiver is reported.
        CD, PD = self._polish_fixtures()
        allow = self.tx / "09_final" / "tokens-allow.txt"
        allow.parent.mkdir(parents=True, exist_ok=True)
        allow.write_text("variant\n", encoding="utf-8")
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run("--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("waivers used: tokens-allow.txt", r.text)
        self.assertIn("published polished bp-A", r.text)
        self.assertIn("09_final/tokens-allow.txt", self._auto_approvals())
        # the waiver note is distinct from the plain auto note
        tsv = (self.tx / "APPROVALS.tsv").read_text(encoding="utf-8")
        rows = [line.split("\t") for line in tsv.splitlines()
                if line.startswith("09_final/tokens-allow.txt\t")]
        self.assertTrue(rows, "the tokens-allow waiver must be recorded")
        self.assertIn("auto (e2e, tokens-allow)", rows[-1][3])

    def test_run_full_auto_waives_contested_polish(self):
        # Full-auto waives the contested-polish stop: the staged -P is approved
        # with the distinct "auto (e2e, contested)" note, the waiver is reported
        # in the closing summary, and the run publishes through publish's own
        # gates (which adopt the contested regression on the recorded approval).
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_JUDGE_CONTESTED_PATH="05_pass2/bp-A-P.md",
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run("--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("waivers used: contested polish for bp-A", r.text)
        self.assertIn("published polished bp-A", r.text)
        self.assertIn("variant polished text",
                      (self.tx / "09_final" / "target.md").read_text(encoding="utf-8"))
        # publish adopts the contested regression on the recorded approval
        self.assertIn("CONTESTED", r.text)
        # the waiver note is distinct from the plain auto note, and it is the
        # valid row (is_approved honours the last one for the artefact)
        tsv = (self.tx / "APPROVALS.tsv").read_text(encoding="utf-8")
        p_rows = [line for line in tsv.splitlines()
                  if line.startswith("05_pass2/bp-A-P.md\t")]
        self.assertTrue(p_rows, "the contested -P must be approved")
        self.assertIn("auto (e2e, contested)", p_rows[-1])

    def test_run_gated_contested_polish_stops(self):
        # --gated keeps the contested-polish stop: rc=3, the run hands off to
        # the operator, nothing is published, and no waiver is recorded.
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_JUDGE_CONTESTED_PATH="05_pass2/bp-A-P.md")
        r = self._run("--gated", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("polish is contested for bp-A", r.text)
        self.assertFalse((self.tx / "09_final" / "target.md").exists())
        self.assertNotIn("05_pass2/bp-A-P.md", self._auto_approvals())

    def test_run_loop_refines_p_gated(self):
        # The refinement loop inside the run wrapper: POLISH_MAX_ROUNDS=2 opts
        # in. The round-1 re-critique finds a new finding against the -P the
        # initial fixer staged; the rework applies (regression clean); the round-2
        # re-critique is clean, so the loop stops with the reworked -P and a
        # per-round report history. The run then continues as gated (stops before
        # publish).
        CD = self.tx / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM / REGISTER|"variant two" vs « le texte » - stilted\n',
            encoding="utf-8")
        # Round-1 re-critique (two critic calls): a new finding against the -P the
        # initial fixer staged.
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"variant polished text" vs « le texte » - stilted; direction: re-solve\n',
                encoding="utf-8")
        # Round-2 re-critique: only already-applied entries -> clean -> stop.
        for i in (5, 6):
            (CD / f"run-{i}.txt").write_text(
                'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
                'P2|RHYTHM / REGISTER|"variant two" vs « le texte » - stilted\n',
                encoding="utf-8")
        PD = self.tx / "polish"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "variant polished text\nFIXLOG\nP1 - re-translated\nP2 - re-translated\n",
            encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "variant polished text reworked\nFIXLOG\nP1 - re-translated\n",
            encoding="utf-8")
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
                             POLISH_MAX_ROUNDS="2")
        r = self._run("--gated", "--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        report = (self.tx / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 2 (POLISH_MAX_ROUNDS=2; 1 rework(s) applied; "
                      "stop: clean re-critique)", report)
        self.assertIn("round 1: 1 new, unsatisfied finding(s); rework applied "
                      "(regression rc 0)", report)
        self.assertIn("round 2: re-critique clean (no new findings)", report)
        p_text = (self.tx / "05_pass2" / "bp-A-P.md").read_text(encoding="utf-8")
        self.assertIn("variant polished text reworked", p_text)
        # 2 critic calls for the critique phase + 2 per re-critique round = 6;
        # 2 fixer calls (initial + rework).
        self.assertEqual((CD / "counter").read_text(encoding="utf-8"), "6")
        self.assertEqual((PD / "counter").read_text(encoding="utf-8"), "2")
        # gated: the run still stops before publish and hands off to the operator
        self.assertIn("next: literary-translation run-t publish bp-A", r.text)

    def test_run_loop_full_auto_approves_reworked_p(self):
        # Full-auto: the loop reworks the -P inside polish, then the run's
        # auto-approval binds to the REWORKED content (content-addressed: the
        # approval row's sha is the reworked -P's sha, not the initial one).
        CD = self.tx / "crit"
        CD.mkdir(parents=True, exist_ok=True)
        (CD / "run-1.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n',
            encoding="utf-8")
        (CD / "run-2.txt").write_text(
            'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
            'P2|RHYTHM / REGISTER|"variant two" vs « le texte » - stilted\n',
            encoding="utf-8")
        for i in (3, 4):
            (CD / f"run-{i}.txt").write_text(
                'P1|RHYTHM|"variant polished text" vs « le texte » - stilted; direction: re-solve\n',
                encoding="utf-8")
        for i in (5, 6):
            (CD / f"run-{i}.txt").write_text(
                'P1|TOO LITERAL|"variant one" vs « le texte » - flat; direction: re-solve\n'
                'P2|RHYTHM / REGISTER|"variant two" vs « le texte » - stilted\n',
                encoding="utf-8")
        PD = self.tx / "polish"
        PD.mkdir(parents=True, exist_ok=True)
        (PD / "fix-1.txt").write_text(
            "variant polished text\nFIXLOG\nP1 - re-translated\nP2 - re-translated\n",
            encoding="utf-8")
        (PD / "fix-2.txt").write_text(
            "variant polished text reworked\nFIXLOG\nP1 - re-translated\n",
            encoding="utf-8")
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD), POLISH_MAX_ROUNDS="2",
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run("--winner", "bp-A", env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("published polished bp-A", r.text)
        report = (self.tx / "09_final" / "polish-report.md").read_text(encoding="utf-8")
        self.assertIn("cycles: 2 (POLISH_MAX_ROUNDS=2; 1 rework(s) applied; "
                      "stop: clean re-critique)", report)
        # The auto-approval binds to the reworked -P (the loop's final text).
        import hashlib
        p_path = self.tx / "05_pass2" / "bp-A-P.md"
        p_text = p_path.read_text(encoding="utf-8")
        self.assertIn("variant polished text reworked", p_text)
        # Hash the raw bytes, as approvals.sha256_of() does; read_text() would
        # normalise Windows CRLF to LF and never match the approval (see the note
        # in test_polish_loop_approved_p_not_reworked).
        sha = hashlib.sha256(p_path.read_bytes()).hexdigest()
        rows = [line.split("\t") for line in
                (self.tx / "APPROVALS.tsv").read_text(encoding="utf-8").splitlines()
                if line.startswith("05_pass2/bp-A-P.md\t")]
        self.assertTrue(rows, "the -P approval row vanished")
        self.assertEqual(rows[-1][1], sha, "the approval must bind to the reworked -P")

    # -- stop-on-failure ──────────────────────────────────────────────────────

    def test_run_bad_winner_hint_stops_before_polish(self):
        CD, PD = self._polish_fixtures()
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD))
        r = self._run("--winner", "not-a-real-alias", env=env)
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("--winner not-a-real-alias is not a gate-PASS candidate", r.text)
        self.assertFalse((self.tx / "05_pass2" / "not-a-real-alias-P.md").exists())

    def test_run_full_auto_picks_gate_health_recommendation_on_escalate(self):
        # The three producers' pairwise verdicts split on position (every judge
        # picks the first-listed translation, in both display orders), so the
        # sheet ESCALATEs on judges-not-reliable. Full-auto adopts the
        # gate-health recommendation from the escalated sheet.
        import re
        CD, PD = self._polish_fixtures()
        env = self._base_env(
            FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD),
            FAKE_READER_QUESTIONS="RQ1|Q: what colour?|MUST SAY: red|KEY: red",
            FAKE_READER_ANSWERS="RQ1|ANSWER: red|BASIS: red",
            READ_REGEN="1")
        r = self._run(env=env)
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("full-auto picked the gate-health recommendation", r.text)
        self.assertIn("run: waivers used:", r.text)
        self.assertIn("escalation pick", r.text)
        sheet = (self.tx / "05_pass2" / "decision-sheet.md").read_text(encoding="utf-8")
        self.assertIn("**ESCALATE**", sheet)
        self.assertNotIn("AUTO-SELECT", sheet)
        m = re.search(r"Recommended operator choice \(gate health, advisory\):\s*(\S+)", sheet)
        self.assertIsNotNone(m)
        self.assertIn(f"gate-health recommendation {m.group(1)}", r.text)
        self.assertTrue((self.tx / "09_final" / "target.md").is_file())

    def test_run_gated_escalate_sheet_stops_without_hint(self):
        # The same hard stop under --gated: the winner decision is never waived,
        # whatever the publish policy.
        CD, PD = self._polish_fixtures()
        env = self._base_env(FAKE_CRITIQUE_DIR=str(CD), FAKE_POLISH_DIR=str(PD))
        r = self._run("--gated", env=env)
        self.assertEqual(r.rc, 3, r.text)
        self.assertIn("the decision sheet says ESCALATE", r.text)
        self.assertFalse((self.tx / "09_final" / "target.md").exists())

    def test_run_unknown_argument_refuses(self):
        r = self._run("--bogus")
        self.assertEqual(r.rc, 1)
        self.assertIn("unknown argument", r.text)

    def test_run_without_source_stops(self):
        empty = self.h.text("run-empty")
        (empty / "00_source").mkdir(parents=True)
        r = self.h.run("run-empty", "run", env=self._base_env())
        self.assertEqual(r.rc, 1)
        self.assertIn("no source", r.text)

    # -- the winner-recovery helpers (pure) ────────────────────────────────────

    def test_winner_parse_and_sheet_recovery(self):
        import tempfile
        from literary_translation.phases.run import (
            _parse_args, _winner_from_sheet, _gate_pass_aliases, _resolve_winner)
        # argument parsing: the default is full-auto (publish unless --gated);
        # --publish stays accepted (now the default) for back-compat. The tuple
        # is (publish, gated, no_canary, winner_hint, no_foreword).
        self.assertEqual(_parse_args(["--winner", "bp-A"]), (True, False, False, "bp-A", False))
        self.assertEqual(_parse_args(["--publish", "--no-canary", "--winner", "ds-A"]),
                         (True, False, True, "ds-A", False))
        self.assertEqual(_parse_args(["--winner=bp-A"]), (True, False, False, "bp-A", False))
        # --gated restores the gated path: no auto-publish, judgment stops remain
        self.assertEqual(_parse_args(["--gated"]), (False, True, False, None, False))
        self.assertEqual(_parse_args(["--gated", "--no-canary", "--winner", "bp-A"]),
                         (False, True, True, "bp-A", False))
        # --gated --publish publishes but keeps the judgment stops (old --publish)
        self.assertEqual(_parse_args(["--gated", "--publish"]), (True, True, False, None, False))
        # --no-foreword is the operator's per-invocation opt-out of the
        # translator's note; it parses alongside every other flag
        self.assertEqual(_parse_args(["--no-foreword", "--winner", "bp-A"]),
                         (True, False, False, "bp-A", True))
        self.assertEqual(_parse_args(["--gated", "--no-foreword"]),
                         (False, True, False, None, True))
        with self.assertRaises(SystemExit):
            _parse_args(["--winner"])
        with self.assertRaises(SystemExit):
            _parse_args(["--winner", "bogus/alias with spaces"])
        import tempfile
        from literary_translation.phases.run import _escalation_recommendation_from_sheet
        with tempfile.TemporaryDirectory() as td:
            text = Path(td) / "rec"
            (text / "05_pass2").mkdir(parents=True)
            sh = text / "05_pass2" / "decision-sheet.md"
            sh.write_text(
                "**ESCALATE**  \nReason: judges not reliable: order-consistency 0.44 below 0.50\n\n"
                "Recommended operator choice (gate health, advisory): bp-A\n",
                encoding="utf-8")
            self.assertEqual(_escalation_recommendation_from_sheet(text), "bp-A")
            sh.write_text(
                "**ESCALATE**  \nReason: a zero-shot baseline leads the ranking\n\n"
                "Recommended operator choice (gate health, advisory): bp-A\n",
                encoding="utf-8")
            self.assertIsNone(_escalation_recommendation_from_sheet(text))
        # sheet recovery
        with tempfile.TemporaryDirectory() as td:
            text = Path(td) / "t"
            (text / "05_pass2").mkdir(parents=True)
            (text / "05_pass2" / "decision-sheet.md").write_text(
                "## Fidelity gate\n\n| alias | gate | QG fail |\n|---|---|---|\n"
                "| bp-A | PASS | - |\n| ds-A | FAIL | Q01 |\n\n"
                "**AUTO-SELECT: bp-A**  \nReason: x\n",
                encoding="utf-8")
            winner, why, gate_pass = _winner_from_sheet(text)
            self.assertEqual(winner, "bp-A")
            self.assertIsNone(why)
            self.assertEqual(gate_pass, ["bp-A"])
            (text / "05_pass2" / "decision-sheet.md").write_text(
                "| bp-A | PASS | - |\n\n**ESCALATE**  \nReason: judges disagree\n",
                encoding="utf-8")
            winner, why, gate_pass = _winner_from_sheet(text)
            self.assertIsNone(winner)
            self.assertIn("ESCALATE", why)
            self.assertEqual(gate_pass, ["bp-A"])
            # a malformed sheet carries no verdict
            (text / "05_pass2" / "decision-sheet.md").write_text("# no verdict here\n",
                                                                  encoding="utf-8")
            winner, why, gate_pass = _winner_from_sheet(text)
            self.assertIsNone(winner)
            self.assertEqual(gate_pass, [])
        # --winner conflicting with an AUTO-SELECT verdict is refused
        winner, note, stop_msg, stop_rc = _resolve_winner("bp-A", "ds-A", ["bp-A", "ds-A"], None)
        self.assertIsNone(winner)
        self.assertEqual(stop_rc, 3)
        self.assertIn("AUTO-SELECT", stop_msg)
        self.assertIn("ds-A", stop_msg)
        # hint matching the AUTO-SELECT is honoured silently
        winner, note, stop_msg, stop_rc = _resolve_winner("bp-A", "bp-A", ["bp-A"], None)
        self.assertEqual(winner, "bp-A")
        self.assertIsNone(note)
        # ESCALATE + hinted gate-PASS candidate: honoured with a note
        winner, note, stop_msg, stop_rc = _resolve_winner(None, "bp-A", ["bp-A"], "ESCALATE")
        self.assertEqual(winner, "bp-A")
        self.assertIn("ESCALATES", note)
        # ESCALATE + hinted non-gate-PASS candidate: refused
        winner, note, stop_msg, stop_rc = _resolve_winner(None, "ds-A", ["bp-A"], "ESCALATE")
        self.assertIsNone(winner)
        self.assertEqual(stop_rc, 3)
        self.assertIn("not a gate-PASS candidate", stop_msg)
        # ESCALATE + no hint: stop with the why
        winner, note, stop_msg, stop_rc = _resolve_winner(None, None, ["bp-A"], "ESCALATE")
        self.assertIsNone(winner)
        self.assertEqual(stop_msg, "ESCALATE")

    # -- --source / --out / collision (lightweight: digest phase) ───────────────

    def test_run_source_copies_and_derives_slug(self):
        src = self.h.sandbox / "source-notes"
        src.mkdir()
        src_file = src / "my-french-text.txt"
        src_file.write_text("Froides, noires, les châtaignes grillées grillaient.\n",
                            encoding="utf-8")
        before = src_file.read_bytes()
        r = self.h.run("--source", str(src_file), "digest")
        self.assertEqual(r.rc, 0, r.text)
        run_dir = self.h.sandbox / "texts" / "my-french-text"
        self.assertTrue((run_dir / "00_source" / "source.txt").is_file())
        # the copy lands in the derived run dir; the original is untouched
        self.assertEqual(src_file.read_bytes(), before)
        self.assertIn("input:", r.text)
        self.assertIn(str(run_dir), r.text)
        self.assertIn("slug: my-french-text", r.text)

    def test_run_source_out_and_collision_refusal(self):
        src = self.h.sandbox / "source-notes"
        src.mkdir()
        src_file = src / "custom-run.txt"
        src_file.write_text("Custom source.\n", encoding="utf-8")
        out_dir = self.h.sandbox / "custom-run"
        r = self.h.run("--source", str(src_file), "--out", str(out_dir), "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue((out_dir / "00_source" / "source.txt").is_file())
        # a second run at the same dir carries state -> refusal
        r = self.h.run("--source", str(src_file), "--out", str(out_dir), "digest")
        self.assertEqual(r.rc, 1)
        self.assertIn("already carries pipeline state", r.text)
        self.assertIn("--out", r.text)

    def test_run_source_collision_refusal_derived_slug(self):
        # pre-seed the derived run dir with pipeline state
        derived = self.h.sandbox / "texts" / "collision-text"
        derived.mkdir(parents=True)
        (derived / "APPROVALS.tsv").write_text("", encoding="utf-8")
        src = self.h.sandbox / "source-notes"
        src.mkdir()
        src_file = src / "collision-text.txt"
        src_file.write_text("Collision source.\n", encoding="utf-8")
        r = self.h.run("--source", str(src_file), "digest")
        self.assertEqual(r.rc, 1)
        self.assertIn("already carries pipeline state", r.text)

    def test_run_source_health_refused(self):
        src = self.h.sandbox / "source-notes"
        src.mkdir()
        src_file = src / "health-source.txt"
        src_file.write_text("Health source.\n", encoding="utf-8")
        r = self.h.run("--source", str(src_file), "health")
        self.assertEqual(r.rc, 2)
        self.assertIn("no --source", r.text)

    def test_run_source_missing_file_refused(self):
        r = self.h.run("--source", "/nonexistent/nope.txt", "digest")
        self.assertEqual(r.rc, 2)
        self.assertIn("no such file", r.text)

    def test_run_source_out_without_source_refused(self):
        r = self.h.run("--out", str(self.h.sandbox / "custom-only"), "digest")
        self.assertEqual(r.rc, 2)
        self.assertIn("--out needs --source", r.text)

    def test_run_in_file_is_an_alias_for_source(self):
        src = self.h.sandbox / "in-alias"
        src.mkdir()
        src_file = src / "alias-source.txt"
        src_file.write_text("Alias source.\n", encoding="utf-8")
        r = self.h.run("--in", str(src_file), "digest")
        self.assertEqual(r.rc, 0, r.text)
        run_dir = self.h.sandbox / "texts" / "alias-source"
        self.assertTrue((run_dir / "00_source" / "source.txt").is_file())
        self.assertIn("slug: alias-source", r.text)

    def test_run_in_dir_reads_artifacts_in_place(self):
        in_dir = self.h.sandbox / "in-artifacts"
        (in_dir / "00_source").mkdir(parents=True)
        (in_dir / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
        # slug omitted: derived from the directory name
        r = self.h.run("--in", str(in_dir), "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("input/run:", r.text)
        self.assertIn("slug: in-artifacts", r.text)
        self.assertTrue((in_dir / "01_digest" / "digest-1.md").is_file())
        # explicit slug wins over the directory name
        other = self.h.sandbox / "in-artifacts-2"
        (other / "00_source").mkdir(parents=True)
        (other / "00_source" / "source.txt").write_text("Autre source.\n", encoding="utf-8")
        r = self.h.run("--in", str(other), "explicit-in", "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("slug: explicit-in", r.text)
        self.assertTrue((other / "01_digest" / "digest-1.md").is_file())

    def test_run_in_dir_out_seeds_and_writes_elsewhere(self):
        in_dir = self.h.sandbox / "in-seed"
        (in_dir / "00_source").mkdir(parents=True)
        (in_dir / "00_source" / "source.txt").write_text("Source a copier.\n", encoding="utf-8")
        (in_dir / "notes.txt").write_text("carried over\n", encoding="utf-8")
        out_dir = self.h.sandbox / "out-seed"
        r = self.h.run("--in", str(in_dir), "--out", str(out_dir), "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("out:", r.text)
        self.assertTrue((out_dir / "00_source" / "source.txt").is_file())
        self.assertTrue((out_dir / "notes.txt").is_file())
        self.assertTrue((out_dir / "01_digest" / "digest-1.md").is_file())
        self.assertFalse((in_dir / "01_digest").exists(),
                         "the input directory must stay read-only when --out is given")

    def test_run_in_dir_out_refuses_to_mix(self):
        in_dir = self.h.sandbox / "in-mix"
        (in_dir / "00_source").mkdir(parents=True)
        (in_dir / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        out_dir = self.h.sandbox / "out-mix"
        out_dir.mkdir()
        (out_dir / "unrelated.txt").write_text("not pipeline state\n", encoding="utf-8")
        r = self.h.run("--in", str(in_dir), "--out", str(out_dir), "digest")
        self.assertEqual(r.rc, 1)
        self.assertIn("refusing to mix", r.text)

    def test_run_out_slug_phase_uses_chosen_dir(self):
        out_dir = self.h.sandbox / "slug-out"
        (out_dir / "00_source").mkdir(parents=True)
        (out_dir / "00_source" / "source.txt").write_text("Source du slug.\n", encoding="utf-8")
        r = self.h.run("--out", str(out_dir), "chosen-slug", "digest")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("run summary: digest (chosen-slug)", r.text)
        self.assertTrue((out_dir / "01_digest" / "digest-1.md").is_file())
        self.assertFalse((self.h.sandbox / "texts" / "chosen-slug").exists())
        # the run dir is outside texts/<slug>/ and the RUNLOG row records the
        # outfile verbatim, so the cumulative "this text so far" line must
        # count the calls by run dir, not by the /<slug>/ path segment
        self.assertIn("model calls 3", r.text)
        self.assertIn("this text so far: 3 calls", r.text)

    def test_run_out_prefers_run_dir_env_over_slug_env(self):
        out_dir = self.h.sandbox / "env-out"
        for d in ("00_source", "02_brief", "03_glossary", "06_qa", "05_pass2"):
            (out_dir / d).mkdir(parents=True, exist_ok=True)
        (out_dir / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (out_dir / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
        (out_dir / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
        (out_dir / "06_qa" / "questions-quality.md").write_text("Q01|QG|x\n", encoding="utf-8")
        (out_dir / ".env").write_text(
            'PRODUCERS="example/alpha-flash"\n'
            'JUDGES="example/delta-flash example/echo-flash example/golf-flash"\n'
            'CRITICS="example/bravo-flash"\n'
            'SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")
        # a different panel on the slug: the explicit run directory's .env wins
        slug_dir = self.h.sandbox / "texts" / "envslug"
        slug_dir.mkdir(parents=True, exist_ok=True)
        (slug_dir / ".env").write_text(
            'PRODUCERS="example/bravo-flash"\n'
            'JUDGES="example/alpha-flash example/delta-flash example/echo-flash"\n'
            'CRITICS="example/golf-flash"\n'
            'SHADOW_MODEL="example/foxtrot-flash"\n', encoding="utf-8")
        r = self.h.run("--out", str(out_dir), "envslug", "doctor")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn(f"roster {out_dir / '.env'}", r.text)

    def test_run_source_unknown_phase_creates_no_run_dir(self):
        src_file = self.h.sandbox / "unknown-phase.txt"
        src_file.write_text("Unknown phase source.\n", encoding="utf-8")
        derived = self.h.sandbox / "texts" / "unknown-phase"
        r = self.h.run("--source", str(src_file), "bogus-phase")
        self.assertEqual(r.rc, 1)
        self.assertFalse(derived.exists(), "the run dir must not be created for an unknown phase")

    def test_run_source_populated_00_source_refused(self):
        # a populated 00_source is pipeline state -> refusal, no silent repurpose
        derived = self.h.sandbox / "texts" / "populated-source"
        (derived / "00_source").mkdir(parents=True)
        (derived / "00_source" / "source.txt").write_text("old", encoding="utf-8")
        src_file = self.h.sandbox / "populated-source.txt"
        src_file.write_text("New source.\n", encoding="utf-8")
        r = self.h.run("--source", str(src_file), "digest")
        self.assertEqual(r.rc, 1)
        self.assertIn("already carries pipeline state", r.text)

    def test_health_trailing_source_flag_refused(self):
        r = self.h.run("health", "--source")
        self.assertEqual(r.rc, 2)
        self.assertIn("no --source", r.text)

    def test_health_accepts_project_local_agents(self):
        # A hermetic HOME with no global agents: health must still pass the
        # agent check from the project-local copies in .opencode/agents/.
        home = self.h.tmp / "home-project-agents"
        (home / ".config" / "opencode").mkdir(parents=True, exist_ok=True)
        agents = self.sandbox / ".opencode" / "agents"
        agents.mkdir(parents=True, exist_ok=True)
        (agents / "headless.md").write_text("# headless\n", encoding="utf-8")
        (agents / "headless-strict.md").write_text("# headless-strict\n", encoding="utf-8")
        r = self.h.run("health", env={"HOME": str(home)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("[ok]  agent headless present", r.text)
        self.assertIn("[ok]  agent headless-strict present", r.text)

    def test_health_fails_without_any_agent(self):
        # Same hermetic HOME, and no project-local agents either -> the agent
        # check must fail loudly (the pipeline is not self-contained).
        home = self.h.tmp / "home-no-agents"
        (home / ".config" / "opencode").mkdir(parents=True, exist_ok=True)
        # The sandbox mirrors a real clone, which ships .opencode/agents/.
        # "Nowhere" means removing them from the sandbox too.
        shutil.rmtree(self.sandbox / ".opencode" / "agents")
        r = self.h.run("health", env={"HOME": str(home)})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("agent headless.md missing", r.text)
