"""Behavioral + contract tests for phases with no coverage by other tests:
seed, voice-diagnose, polish-calib, backtranslate, doctor, plus the
helpers.stage_text wrapper.

The behavior tests call the real phase functions in-process with bare fixture
directories; each stops at its first guard, before any model call.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import context as context_mod
from literary_translation import roster as roster_mod
from literary_translation import phases
from literary_translation import helpers
from literary_translation import deps


def _roster():
    env = {
        "PRODUCERS": "example/alpha-flash",
        "JUDGES": "example/golf-flash example/delta-flash",
        "CRITICS": "example/charlie-flash",
    }
    with contextlib.redirect_stderr(io.StringIO()):
        return roster_mod.resolve_roster(env)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.slug = "coverage-fixture"
        self.t = self.root / "texts" / self.slug
        (self.t / "00_source").mkdir(parents=True)
        (self.t / "00_source" / "source.txt").write_text("source text\n", encoding="utf-8")
        # Seed the fixture minimally: brief + glossary staged, not approved.
        (self.t / "02_brief").mkdir(parents=True, exist_ok=True)
        (self.t / "02_brief" / "brief.md").write_text("brief\n", encoding="utf-8")
        (self.t / "03_glossary").mkdir(parents=True, exist_ok=True)
        (self.t / "03_glossary" / "binding.md").write_text("binding\n", encoding="utf-8")
        (self.t / "06_qa").mkdir(parents=True, exist_ok=True)

    def _ctx(self):
        return context_mod.Context(root=self.root, textslug=self.slug,
                                   roster=_roster(), roster_pinned=None, t=self.t)

    def _run(self, fn, args, stdout_ref=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = None
            try:
                rc = fn(self._ctx(), args)
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if stdout_ref is not None:
            stdout_ref.append(buf.getvalue())
        return rc


def _roster_with_ds_producer():
    env = {
        "PRODUCERS": "ds=example/alpha-flash",
        "JUDGES": "mm=example/golf-flash glm=example/delta-flash",
        "CRITICS": "xai=example/charlie-flash",
    }
    with contextlib.redirect_stderr(io.StringIO()):
        return roster_mod.resolve_roster(env)


class TestAutoFixGateLoudFailure(unittest.TestCase):
    """The gate's auto fix-gate must name the failing candidate on a dying fixer
    call instead of exiting silently (a transient model failure is the one
    silent-death mode seen in a single pass)."""

    def test_fixer_failure_is_legible_and_propagates(self):
        import literary_translation.phases.produce as produce_mod
        import literary_translation.call as translation_call

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            slug = "gate-loud"
            t = root / "texts" / slug
            for d in ("00_source", "02_brief", "03_glossary", "06_qa",
                      "05_pass2/_jury/gate", "05_pass2/_jury/align"):
                (t / d).mkdir(parents=True, exist_ok=True)
            (t / "00_source" / "source.txt").write_text("Source francais.\n", encoding="utf-8")
            (t / "02_brief" / "brief.md").write_text("# brief\n", encoding="utf-8")
            (t / "03_glossary" / "binding.md").write_text("# binding\n", encoding="utf-8")
            (t / "06_qa" / "questions-quality.md").write_text(
                "Q01|QG|names kept.\nQ02|QG|numbers kept.\n", encoding="utf-8")
            (t / "06_qa" / "terms.txt").write_text("candidate\n", encoding="utf-8")
            (t / "05_pass2" / "ds-A.md").write_text("candidate ds A\n", encoding="utf-8")
            gd = t / "05_pass2" / "_jury" / "gate"
            (gd / "ds-A--mm.md").write_text("Q01|Yes|ok\nQ02|No|dropped a number\n", encoding="utf-8")
            (gd / "ds-A--glm.md").write_text("Q01|Yes|ok\nQ02|No|dropped a number\n", encoding="utf-8")

            ctx = context_mod.Context(root=root, textslug=slug,
                                      roster=_roster_with_ds_producer(),
                                      roster_pinned=None, t=t)

            def _boom(*a, **k):
                raise SystemExit(7)

            def _noop(*a, **k):
                return 0

            with mock.patch.object(helpers, "gate_judge_one", _noop), \
                 mock.patch.object(translation_call, "run", _boom):
                out_buf = io.StringIO()
                err_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    with self.assertRaises(SystemExit) as cm:
                        produce_mod.gate(ctx, ["1"])
                self.assertEqual(cm.exception.code, 7,
                                 "the fixer call's exit code must propagate")
            self.assertIn("auto fix-gate: fixer call for ds-A failed (exit 7)",
                          err_buf.getvalue())
            self.assertIn("ds-A-F not staged", err_buf.getvalue())


class TestSeedBehavior(_Tmp):
    def test_refuses_without_alias(self):
        self.assertEqual(self._run(phases.authoring_extra.seed, []), 1)

    def test_refuses_missing_candidate(self):
        self.assertEqual(self._run(phases.authoring_extra.seed, ["ds-A"]), 1)

    def test_refuses_missing_polished_text(self):
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        (self.t / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        self.assertEqual(self._run(phases.authoring_extra.seed, ["ds-A"]), 1)

    def test_refuses_when_polished_differs_from_candidate(self):
        fm = self.t / "05_pass2"
        fm.mkdir(parents=True, exist_ok=True)
        (fm / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        (fm / "ds-A-P.md").write_text("changed\n", encoding="utf-8")
        self.assertEqual(self._run(phases.authoring_extra.seed, ["ds-A"]), 1)

    def _seed_ready_tree(self):
        fm = self.t / "05_pass2"
        fm.mkdir(parents=True, exist_ok=True)
        (fm / "ds-A.md").write_text("candidate\n", encoding="utf-8")
        (fm / "ds-A-P.md").write_text("candidate\n", encoding="utf-8")
        for d in ("_jury/gate", "_jury/align"):
            (fm / d).mkdir(parents=True, exist_ok=True)
        (self.t / "06_qa" / "factqa").mkdir(parents=True, exist_ok=True)

    def test_incomplete_regression_never_stamps_the_seed(self):
        # A non-verdict outcome (an infrastructure failure inside the regression,
        # e.g. the changed-spans computation raising SystemExit) is not an
        # approval signal: the seed must refuse instead of registering an
        # unjudged text as the approved artefact.
        self._seed_ready_tree()
        out = []
        with mock.patch.object(phases.authoring_extra.approvals, "require_approved"), \
                mock.patch.object(helpers, "factqa_guard", return_value=0), \
                mock.patch.object(helpers, "polish_regression",
                                  side_effect=SystemExit(1)), \
                mock.patch.object(deps, "dep_paths") as dp:
            rc = self._run(phases.authoring_extra.seed, ["ds-A"], stdout_ref=out)
        self.assertEqual(rc, 1)
        self.assertIn("did not complete", out[0])
        dp.assert_not_called()
        self.assertFalse((self.t / ".deps" / "polish.json").exists())

    def test_regression_failure_keeps_its_message_and_writes_no_stamp(self):
        self._seed_ready_tree()
        out = []
        with mock.patch.object(phases.authoring_extra.approvals, "require_approved"), \
                mock.patch.object(helpers, "factqa_guard", return_value=0), \
                mock.patch.object(helpers, "polish_regression", return_value=2), \
                mock.patch.object(deps, "dep_paths") as dp:
            rc = self._run(phases.authoring_extra.seed, ["ds-A"], stdout_ref=out)
        self.assertEqual(rc, 2)
        self.assertIn("fails the regression", out[0])
        dp.assert_not_called()


class TestCritiqueZeroRunConfig(unittest.TestCase):
    """CRITIC_RUNS=0 keeps its documented meaning (no primary critic; CRITIC2
    answers alone), but a one-critic panel with CRITIC_RUNS=0 leaves nobody to
    run: the phase must name the configuration gap instead of blaming a
    provider failure that never happened."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.slug = "critgap-fixture"
        self.t = self.root / "texts" / self.slug
        (self.t / "00_source").mkdir(parents=True)
        (self.t / "00_source" / "source.txt").write_text("source text\n", encoding="utf-8")
        (self.t / "05_pass2").mkdir(parents=True)
        (self.t / "05_pass2" / "ds-A.md").write_text("candidate\n", encoding="utf-8")

    def _resolve(self, critics):
        with contextlib.redirect_stderr(io.StringIO()):
            return roster_mod.resolve_roster({
                "PRODUCERS": "example/alpha-flash",
                "JUDGES": "example/golf-flash example/delta-flash",
                "CRITICS": critics,
                "CRITIC_RUNS": "0",
            })

    def _ctx(self, roster):
        return SimpleNamespace(t=self.t, root=self.root, textslug=self.slug,
                               roster=roster,
                               src_file=lambda: self.t / "00_source" / "source.txt")

    def test_zero_runs_single_critic_names_the_configuration_gap(self):
        ctx = self._ctx(self._resolve("example/charlie-flash"))
        err = io.StringIO()
        with mock.patch.object(phases.finalise.approvals, "require_approved"), \
                mock.patch.object(helpers, "model_call") as mc, \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                phases.finalise.critique(ctx, ["ds-A"])
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("CRITIC_RUNS=0", err.getvalue())
        self.assertNotIn("every critic run failed", err.getvalue())
        mc.assert_not_called()

    def test_secondary_attempted_but_failed_keeps_the_provider_message(self):
        ctx = self._ctx(self._resolve("example/charlie-flash example/delta2-flash"))
        err = io.StringIO()
        with mock.patch.object(phases.finalise.approvals, "require_approved"), \
                mock.patch.object(helpers, "model_call", return_value=1) as mc, \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                phases.finalise.critique(ctx, ["ds-A"])
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("every critic run failed", err.getvalue())
        self.assertNotIn("CRITIC_RUNS=0", err.getvalue())
        self.assertEqual(mc.call_count, 1, "only the secondary critic runs at CRITIC_RUNS=0")


class TestVoiceDiagnoseBehavior(_Tmp):
    def test_refuses_without_alias(self):
        self.assertEqual(self._run(phases.authoring.voice_diagnose, []), 1)

    def test_refuses_missing_card(self):
        self.assertEqual(self._run(phases.authoring.voice_diagnose, ["ds-A"]), 1)


class TestPolishCalibBehavior(_Tmp):
    def test_refuses_missing_key(self):
        mut = self.t / "06_qa" / "polish-mutants"
        mut.mkdir(parents=True, exist_ok=True)
        self.assertEqual(self._run(phases.produce.polish_calib, []), 1)

    def test_refuses_missing_base(self):
        mut = self.t / "06_qa" / "polish-mutants"
        mut.mkdir(parents=True, exist_ok=True)
        (mut / "KEY.md").write_text("KEY\n", encoding="utf-8")
        self.assertEqual(self._run(phases.produce.polish_calib, []), 1)


class TestBacktranslateBehavior(_Tmp):
    def test_refuses_without_arg(self):
        self.assertEqual(self._run(phases.authoring.backtranslate, []), 1)

    def test_refuses_missing_target_file(self):
        # Anything not matching the pass1/candidate/draft- classes is refused.
        self.assertEqual(self._run(phases.authoring.backtranslate, ["bogus-arg"]), 1)


class TestStageTextMetaStrip(unittest.TestCase):
    def test_meta_note_line_is_stripped_before_staging(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            src_file = Path(td) / "fixer-out.md"
            src_file.write_text(
                "Here is the full corrected translation. The only changes: the jewels passage.\n\n"
                "The actual translation text.\n",
                encoding="utf-8")
            captured = {}

            def fake_run_scores(sub, argv):
                captured["path"] = argv[0]
                captured["content"] = Path(argv[0]).read_text(encoding="utf-8")
                return 0

            with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
                rc = helpers.stage_text(None, str(src_file), "", "dest.md")
            self.assertEqual(rc, 0)
            self.assertNotEqual(captured["path"], str(src_file))
            self.assertNotIn("Here is the full corrected translation", captured["content"])
            self.assertIn("The actual translation text.", captured["content"])
            # stage_text cleans up the pre-stripped temp file
            self.assertFalse(Path(captured["path"]).exists())

    def test_legit_first_line_survives(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            src_file = Path(td) / "ok.md"
            src_file.write_text("Here is the ballet.\n\nNext line.\n", encoding="utf-8")
            captured = {}

            def fake_run_scores(sub, argv):
                captured["path"] = argv[0]
                return 0

            with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
                rc = helpers.stage_text(None, str(src_file), "", "dest.md")
            self.assertEqual(rc, 0)
            # unchanged path: no temp file was created
            self.assertEqual(captured["path"], str(src_file))

    def test_meta_strip_is_a_noop_when_file_is_missing(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "missing.md"
            captured = {}

            def fake_run_scores(sub, argv):
                captured["path"] = argv[0]
                return 0

            with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
                rc = helpers.stage_text(None, str(missing), "", "dest.md")
            self.assertEqual(rc, 0)
            self.assertEqual(captured["path"], str(missing))


class TestDoctorBehavior(_Tmp):
    def test_prints_sections_and_reports_missing_stamps(self):
        out = []
        self._run(phases.audit.doctor, [], out)
        text = out[0]
        self.assertIn("## approvals", text)
        self.assertIn("## stamps", text)
        self.assertIn("## evidence", text)
        # The terms stamp has no file and no record: missing.
        self.assertIn("06_qa/terms.txt", text)
        self.assertIn("MISSING", text)


class TestStampStateSelfCheckFailure(_Tmp):
    """stamp_state must report a stale stamp without crashing.

    Regression: ``dp`` was bound only inside the ``rc == 0`` block, so the
    STALE branch's ``--exact`` detail line raised UnboundLocalError whenever the
    recorded inputs had changed -- the common "brief edited after the stamp was
    written" case that made ``doctor`` die mid-audit instead of printing the
    STALE line.
    """

    def test_changed_input_reports_stale_without_unbound_error(self):
        import json
        from literary_translation import deps

        # A real file whose recorded hash no longer matches the live content:
        # dep-check --self fails with "changed: <path>".
        target = self.t / "02_brief" / "brief.md"
        target.write_text("edited after the stamp was written\n", encoding="utf-8")
        stamp = self.t / ".deps" / "polish.json"
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({str(target): "0" * 64}), encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            deps.stamp_state(self._ctx(), "polish", "polish ds-A-P", str(target))
        text = buf.getvalue()
        self.assertIn("STALE", text)
        # The error-reporting branch ran and named the changed input.
        self.assertIn("changed:", text)


class TestStageText(unittest.TestCase):
    def test_non_strict_branch_omits_require_log(self):
        captured = []

        def fake_run_scores(sub, argv):
            captured.append((sub, list(argv)))
            return 0

        with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
            rc = helpers.stage_text(None, "out.md", "", "dest.md")
        self.assertEqual(rc, 0)
        self.assertEqual(captured, [("check-fixlog", ["out.md", "--out", "dest.md"])])

    def test_strict_branch_adds_require_log(self):
        captured = []

        def fake_run_scores(sub, argv):
            captured.append(list(argv))
            return 0

        with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
            rc = helpers.stage_text(None, "out.md", "", "dest.md", require_log=True)
        self.assertEqual(rc, 0)
        self.assertEqual(captured, [["out.md", "--out", "dest.md", "--require-log"]])

    def test_list_path_is_included(self):
        captured = []

        def fake_run_scores(sub, argv):
            captured.append(list(argv))
            return 0

        with mock.patch.object(helpers.checks, "run_scores", fake_run_scores):
            rc = helpers.stage_text(None, "out.md", "list.md", "dest.md")
        self.assertEqual(rc, 0)
        self.assertEqual(captured, [["out.md", "list.md", "--out", "dest.md"]])

    def test_rc_is_propagated(self):
        with mock.patch.object(helpers.checks, "run_scores", lambda sub, argv: 2):
            rc = helpers.stage_text(None, "out.md", "", "dest.md")
        self.assertEqual(rc, 2)


class TestStageTextEditGuards(unittest.TestCase):
    """The staging seam runs scores.py's edit-guards on a replacement of an
    existing destination (candidate 3 of docs/similar-projects-review.md) and
    restores the destination when they reject: check-fixlog has already written
    the rejected text by then, so "not staged" only holds if the seam puts the
    previous version back."""

    SRC = ("Le vieux jardinier marchait le long du fleuve chaque soir "
           "quand la brune montait.\n")
    PREV = "the winner text was rewritten here and stands complete\n"
    REJECTING = ("the winner stands corrected - le vieux jardinier marchait "
                 "le long du fleuve chaque soir\nFIXLOG\nP1 - re-translated\n")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.src = self.t / "source.txt"
        self.src.write_text(self.SRC, encoding="utf-8")
        self.ctx = SimpleNamespace(t=self.t, textslug="guard-seam", src_file=lambda: self.src)
        self.dest = self.t / "05_pass2" / "ds-P.md"
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        self.out = self.t / "fixer-out.md"
        self.out.write_text(self.REJECTING, encoding="utf-8")
        # Filled by the fake while the guard dispatch is live: the previous-text
        # temp file is deleted before stage_text returns, so its content must be
        # captured at call time.
        self.guard_before = None

    def _fake_run_scores(self, calls, guard_rc=1):
        """A fake run_scores that mimics check-fixlog writing --out, and records
        every dispatch so the seam's decisions can be asserted. The write uses
        plain open() so a test that patches Path.write_text (to force a failed
        restore) does not break the fixture itself."""

        def fake(sub, argv):
            calls.append((sub, list(argv)))
            if sub == "check-fixlog":
                # The splitter writes the staged replacement over the destination.
                out = argv[argv.index("--out") + 1]
                with open(out, "w", encoding="utf-8") as fh:
                    fh.write(Path(argv[0]).read_text(encoding="utf-8"))
                return 0
            if sub == "edit-guards":
                self.guard_before = Path(argv[0]).read_text(encoding="utf-8")
                return guard_rc
            return 0

        return fake

    def test_guard_rejection_restores_the_previous_text(self):
        self.dest.write_text(self.PREV, encoding="utf-8")
        calls = []
        err = io.StringIO()
        with mock.patch.object(helpers.checks, "run_scores", self._fake_run_scores(calls)):
            with contextlib.redirect_stderr(err):
                rc = helpers.stage_text(self.ctx, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 4)
        self.assertIn("edit-guards rejected", err.getvalue())
        # The rejected text never survives on disk: the previous version is back.
        self.assertEqual(self.dest.read_text(encoding="utf-8"), self.PREV)
        # The guards judged the delta between the previous text and the staged
        # replacement, against the source.
        guard_calls = [(s, a) for s, a in calls if s == "edit-guards"]
        self.assertEqual(len(guard_calls), 1)
        _, gargv = guard_calls[0]
        self.assertEqual(gargv[1], str(self.dest))
        self.assertEqual(gargv[2], str(self.src))
        self.assertEqual(self.guard_before, self.PREV)

    def test_failed_restore_is_reported_loudly(self):
        # A refused stage whose restore hits an OSError must say so: otherwise
        # callers believe "not staged" while the rejected text sits on disk.
        self.dest.write_text(self.PREV, encoding="utf-8")
        calls = []
        err = io.StringIO()
        with mock.patch.object(helpers.checks, "run_scores", self._fake_run_scores(calls)):
            with mock.patch.object(Path, "write_text", side_effect=OSError("disk full")):
                with contextlib.redirect_stderr(err):
                    rc = helpers.stage_text(self.ctx, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 4)  # the rejection stands regardless
        self.assertIn("could not restore", err.getvalue())
        # Restore failed, so the rejected replacement is what sits on disk -
        # which is exactly why the warning must name the mess.
        self.assertIn("le vieux jardinier", self.dest.read_text(encoding="utf-8"))

    def test_unusable_guard_input_fails_open(self):
        # scores' rc 2 (missing/unreadable input) is an environment fault, not a
        # defect in the edit: the stage proceeds.
        self.dest.write_text(self.PREV, encoding="utf-8")
        calls = []
        with mock.patch.object(helpers.checks, "run_scores",
                               self._fake_run_scores(calls, guard_rc=2)):
            rc = helpers.stage_text(self.ctx, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 0)
        # Fail-open means the staged replacement stays put (no restore).
        self.assertNotEqual(self.dest.read_text(encoding="utf-8"), self.PREV)
        self.assertIn("le vieux jardinier", self.dest.read_text(encoding="utf-8"))

    def test_no_source_file_skips_the_guards(self):
        self.dest.write_text(self.PREV, encoding="utf-8")
        calls = []
        ctx = SimpleNamespace(t=self.t, textslug="guard-seam", src_file=lambda: None)
        err = io.StringIO()
        with mock.patch.object(helpers.checks, "run_scores", self._fake_run_scores(calls)):
            with contextlib.redirect_stderr(err):
                rc = helpers.stage_text(ctx, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 0)
        self.assertEqual([s for s, _ in calls], ["check-fixlog"])
        self.assertIn("no source file found", err.getvalue())

    def test_no_context_skips_the_guards(self):
        # ctx=None cannot resolve a source file: skip loudly, never block.
        self.dest.write_text(self.PREV, encoding="utf-8")
        calls = []
        err = io.StringIO()
        with mock.patch.object(helpers.checks, "run_scores", self._fake_run_scores(calls)):
            with contextlib.redirect_stderr(err):
                rc = helpers.stage_text(None, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 0)
        self.assertEqual([s for s, _ in calls], ["check-fixlog"])
        self.assertIn("no text context available", err.getvalue())

    def test_first_write_never_invokes_the_guards(self):
        # Nothing to protect on a first write: no previous text exists to diff
        # against, so the guards are skipped entirely.
        calls = []
        with mock.patch.object(helpers.checks, "run_scores", self._fake_run_scores(calls)):
            rc = helpers.stage_text(self.ctx, str(self.out), "", str(self.dest))
        self.assertEqual(rc, 0)
        self.assertEqual([s for s, _ in calls], ["check-fixlog"])
        self.assertTrue(self.dest.is_file())


class TestCandStampFailure(unittest.TestCase):
    """review 2026-12-08 finding 5: a failed stamp write must abort at the write
    site, not surface later as a confusing MISSING/STALE rejection that blames
    the inputs (dep_record_required and the seed path abort for the same reason)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.ctx = SimpleNamespace(t=self.t, textslug="cand-stamp")
        self.src = self.t / "source.txt"
        self.src.write_text("source\n", encoding="utf-8")

    def test_a_failed_stamp_write_aborts_loudly(self):
        stamp = self.t / ".deps" / "gate.json"
        stamp.mkdir(parents=True)  # dep-write cannot open a directory as a stamp file
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                deps.cand_stamp(self.ctx, str(stamp), str(self.src))
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("could not write the stamp", err.getvalue())

    def test_a_writable_stamp_is_recorded(self):
        stamp = self.t / ".deps" / "gate.json"
        deps.cand_stamp(self.ctx, str(stamp), str(self.src))
        self.assertTrue(stamp.is_file())
        self.assertEqual(len(json.loads(stamp.read_text(encoding="utf-8"))), 1)


class TestClearPolishedVerdicts(unittest.TestCase):
    """review 2026-12-08 finding 5: the _hot review-flags file is verdict-bearing
    (finalise reads it into the polish report), so a re-polish cycle must clear
    it too — a survivor would be reported against the re-polished text."""

    def test_hot_review_flags_are_cleared_other_hot_files_survive(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = Path(tmp.name)
        hot = t / "07_fixes" / "_hot"
        hot.mkdir(parents=True)
        (hot / "ds-P.review-flags.md").write_text("## flags\n", encoding="utf-8")
        (hot / "ds-P.flags.md").write_text("other record\n", encoding="utf-8")
        jury = t / "05_pass2" / "_jury" / "review"
        jury.mkdir(parents=True)
        (jury / "ds-P--j1.md").write_text("verdict\n", encoding="utf-8")
        helpers.clear_polished_verdicts(SimpleNamespace(t=t), "ds-P")
        self.assertFalse((hot / "ds-P.review-flags.md").exists())
        self.assertTrue((hot / "ds-P.flags.md").exists(),
                        "non-review-flags _hot files must survive")
        self.assertFalse((jury / "ds-P--j1.md").exists())


if __name__ == "__main__":
    unittest.main()
