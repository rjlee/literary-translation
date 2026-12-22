"""Partial-retry helpers: an incomplete verdict/answer file is repaired by
asking only for the missing IDs, not by re-buying the whole sheet."""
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

from literary_translation import helpers


def _write(path, text):
    Path(path).write_text(text, encoding="utf-8")
    return str(path)


class FactqaPartialRetry(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.q = _write(self.d / "questions.md", "1. one\n2. two\n3. three\n")
        self.out = self.d / "answers.md"

    def tearDown(self):
        self._tmp.cleanup()

    def test_answer_retry_asks_only_for_missing_ids_and_splices(self):
        calls = []
        purposes = []

        def fake_run(ctx, model, prompt, outfile, *attachments, reasoning_effort=None, purpose=None):
            calls.append([Path(a).read_text(encoding="utf-8")
                          if Path(a).is_file() else "" for a in attachments])
            purposes.append(purpose)
            if len(calls) == 1:
                _write(outfile, "Q1: alpha\nQ3: gamma\n")
            else:
                _write(outfile, "Q2: beta\n")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            rc = helpers.factqa_checked(mock.Mock(), "m", "factqa-answer", str(self.out),
                                        "answer", self.q, self.q, "text")
        self.assertEqual(rc, 0)
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("Q1: alpha", text)
        self.assertIn("Q2: beta", text)
        self.assertIn("Q3: gamma", text)
        self.assertEqual(text.count("Q"), 3, "an ID was repeated by the splice")
        # The retry's QUESTIONS attachment must contain only the missing ID.
        self.assertIn("2. two", calls[1][0])
        self.assertNotIn("1. one", calls[1][0])
        self.assertNotIn("3. three", calls[1][0])
        # The re-buy is labelled as a retry in the RUNLOG, not hidden under
        # purpose=call.
        self.assertEqual(purposes, [None, "retry"])

    def test_restricted_compare_filters_both_answer_sheets(self):
        a1 = _write(self.d / "a1.md", "Q1: a\nQ2: b\nQ3: c\n")
        a2 = _write(self.d / "a2.md", "Q1: x\nQ2: y\nQ3: z\n")
        seen = []

        def fake_run(ctx, model, prompt, outfile, *attachments, reasoning_effort=None, purpose=None):
            seen.append([Path(a).read_text(encoding="utf-8") for a in attachments])
            _write(outfile, "Q2|DIFF|A: b / B: y\n")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            rc = helpers.factqa_checked(mock.Mock(), "m", "factqa-compare",
                                        str(self.out), "compare", self.q,
                                        a1, a2, ids=[2])
        self.assertEqual(rc, 0)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "Q2|DIFF|A: b / B: y\n")
        # Attachments are ANSWERS-A and ANSWERS-B; both must be filtered to the
        # requested ID or the comparator sees every question in A again.
        self.assertIn("Q2: b", seen[0][0])
        self.assertNotIn("Q1: a", seen[0][0])
        self.assertIn("Q2: y", seen[0][1])
        self.assertNotIn("Q1: x", seen[0][1])

    def test_failed_first_call_retries_the_whole_sheet(self):
        # A transient failure leaves nothing usable behind; the retry must
        # rebuild the sheet rather than splice into a missing file.
        calls = []

        def fake_run(ctx, model, prompt, outfile, *attachments, reasoning_effort=None, purpose=None):
            calls.append(outfile)
            if len(calls) == 1:
                _write(outfile, "Q1: alpha\n")
                raise SystemExit(1)
            _write(outfile, "Q1: alpha\nQ2: beta\nQ3: gamma\n")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            rc = helpers.factqa_checked(mock.Mock(), "m", "factqa-answer", str(self.out),
                                        "answer", self.q, self.q, "text")
        self.assertEqual(rc, 0)
        self.assertEqual(self.out.read_text(encoding="utf-8"),
                         "Q1: alpha\nQ2: beta\nQ3: gamma\n")

    def test_repeated_record_triggers_a_full_reask(self):
        # Repeats cannot be repaired by splicing (the retry only supplies missing
        # IDs); the file is rebuilt and validated again.
        calls = []

        def fake_run(ctx, model, prompt, outfile, *attachments, reasoning_effort=None, purpose=None):
            calls.append(1)
            if len(calls) == 1:
                _write(outfile, "Q1: alpha\nQ1: alpha again\n")
            else:
                _write(outfile, "Q1: alpha\nQ2: beta\nQ3: gamma\n")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            rc = helpers.factqa_checked(mock.Mock(), "m", "factqa-answer", str(self.out),
                                        "answer", self.q, self.q, "text")
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.out.read_text(encoding="utf-8").count("Q1"), 1)


class JudgePartialRetry(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.q = _write(self.d / "q.md", "Q01|QG|a\nQ02|QG|b\n")
        self.src = _write(self.d / "src.txt", "Source.\n")
        self.cand = _write(self.d / "cand.md", "Candidate.\n")
        self.brief = _write(self.d / "brief.md", "# brief\n")
        self.glos = _write(self.d / "glos.md", "# glossary\n")
        self.out = self.d / "verdict.md"

    def tearDown(self):
        self._tmp.cleanup()

    def test_verdict_retry_targets_only_the_missing_question(self):
        calls = []
        purposes = []

        def fake_call(ctx, judge, prompt, outfile, *attachments, reasoning_effort=None, purpose=None,
                      prefer_fallback=False):
            calls.append(attachments)
            purposes.append(purpose)
            if len(calls) == 1:
                _write(outfile, "Q01|Yes|ok\n")
            else:
                # The retry's questions attachment must carry only Q02.
                qtext = Path(attachments[2]).read_text(encoding="utf-8")
                self.assertIn("Q02|QG|b", qtext)
                self.assertNotIn("Q01|QG|a", qtext)
                _write(outfile, "Q02|Yes|ok\n")
            return 0

        with mock.patch.object(helpers, "judge_call", side_effect=fake_call):
            helpers.judge_verdict(mock.Mock(), "mm", "judge-fidelity", str(self.out),
                                  helpers.RX_FID, 2, self.src, self.cand, self.q,
                                  self.brief, self.glos,
                                  verdict_ids=f"qg:{self.q}")
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("Q01|Yes|ok", text)
        self.assertIn("Q02|Yes|ok", text)
        self.assertEqual(len(calls), 2)
        # The re-ask is labelled as a retry in the RUNLOG, not hidden under
        # purpose=call.
        self.assertEqual(purposes, [None, "retry"])

    def test_empty_question_set_fails_the_fidelity_gate(self):
        # An empty question set would pass the fidelity gate vacuously (a
        # zero min_lines requirement matches no verdicts): the gate must
        # refuse loudly before any judge call is made.
        empty_q = _write(self.d / "empty-q.md", "no questions in this file\n")
        with mock.patch.object(helpers, "judge_call",
                               side_effect=AssertionError("no judge call on an empty question set")):
            with self.assertRaises(SystemExit):
                helpers.judge_fidelity_checked(mock.Mock(), "mm", str(self.out),
                                               self.cand, self.src, empty_q,
                                               self.brief, self.glos)
        self.assertFalse(self.out.exists(),
                         "no verdict file may be written for an empty question set")

    def test_fallback_verdict_retry_skips_the_refused_primary(self):
        # Once the primary judge is refused by the content filter, a missing-ID
        # retry must go straight to the fallback (no second refusal) and the
        # provenance header must survive the splice exactly once.
        from types import SimpleNamespace
        roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                 judge_fallback="example/backup",
                                 judges=["mm"])
        ctx = SimpleNamespace(roster=roster)
        models = []

        def fake_run(c, model, prompt, outfile, *attachments,
                     reasoning_effort=None, purpose=None):
            models.append(model)
            if model == "example/primary":
                raise SystemExit(helpers.call.CONTENT_FILTER_EXIT)
            if models.count("example/backup") == 1:
                Path(outfile).write_text("Q01|Yes|ok\n", encoding="utf-8")
            else:
                Path(outfile).write_text("Q02|Yes|ok\n", encoding="utf-8")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            helpers.judge_verdict(ctx, "mm", "judge-fidelity", str(self.out),
                                  helpers.RX_FID, 2, self.src, self.cand, self.q,
                                  self.brief, self.glos,
                                  verdict_ids=f"qg:{self.q}")
        self.assertEqual(models, ["example/primary", "example/backup", "example/backup"])
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("Q01|Yes|ok", text)
        self.assertIn("Q02|Yes|ok", text)
        self.assertEqual(text.count("# judge-fallback:"), 1)
        self.assertIn("# judge-fallback: example/backup answered for mm", text)

    def test_fallback_verdict_retry_after_invalid_output_keeps_one_header(self):
        # Same retry path after an invalid-output refusal: the provenance header
        # must not be duplicated or reworded when the missing-ID retry goes
        # straight to the fallback.
        from types import SimpleNamespace
        roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                 judge_fallback="example/backup",
                                 judges=["mm"])
        ctx = SimpleNamespace(roster=roster)
        models = []

        def fake_run(c, model, prompt, outfile, *attachments,
                     reasoning_effort=None, purpose=None):
            models.append(model)
            if model == "example/primary":
                raise SystemExit(helpers.call.PROVIDER_INVALID_OUTPUT_EXIT)
            if models.count("example/backup") == 1:
                Path(outfile).write_text("Q01|Yes|ok\n", encoding="utf-8")
            else:
                Path(outfile).write_text("Q02|Yes|ok\n", encoding="utf-8")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            helpers.judge_verdict(ctx, "mm", "judge-fidelity", str(self.out),
                                  helpers.RX_FID, 2, self.src, self.cand, self.q,
                                  self.brief, self.glos,
                                  verdict_ids=f"qg:{self.q}")
        self.assertEqual(models, ["example/primary", "example/backup", "example/backup"])
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(text.count("# judge-fallback:"), 1, text)
        self.assertIn("after repeated provider invalid-output refusal", text)

    def test_content_filter_without_fallback_exits_with_the_distinct_code(self):
        from types import SimpleNamespace
        roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                 judge_fallback="", judges=["mm"])
        ctx = SimpleNamespace(roster=roster)
        with mock.patch.object(helpers.call, "run",
                               side_effect=SystemExit(helpers.call.CONTENT_FILTER_EXIT)) as m:
            with self.assertRaises(SystemExit) as cm:
                helpers.judge_verdict(ctx, "mm", "judge-fidelity", str(self.out),
                                      helpers.RX_FID, 2, self.src, self.cand, self.q,
                                      self.brief, self.glos,
                                      verdict_ids=f"qg:{self.q}")
        self.assertEqual(cm.exception.code, helpers.call.CONTENT_FILTER_EXIT)
        self.assertEqual(m.call_count, 1)
        self.assertFalse(self.out.exists())


class FactqaProviderRefusal(unittest.TestCase):
    """A provider.invalid-output retry loop is a refusal, not an incomplete
    answer: no retry, and the configured fallback judge answers once."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.q = _write(self.d / "questions.md", "1. one\n2. two\n3. three\n")
        self.out = self.d / "answers.md"

    def tearDown(self):
        self._tmp.cleanup()

    def test_invalid_output_refusal_uses_fallback_and_records_provenance(self):
        from types import SimpleNamespace
        ctx = SimpleNamespace(roster=SimpleNamespace(judge_fallback="example/backup"))
        calls = []

        def fake_run(c, model, prompt, outfile, *attachments,
                     reasoning_effort=None, purpose=None):
            calls.append((model, purpose))
            if model == "example/primary":
                raise SystemExit(helpers.call.PROVIDER_INVALID_OUTPUT_EXIT)
            _write(outfile, "Q1: alpha\nQ2: beta\nQ3: gamma\n")

        with mock.patch.object(helpers.call, "run", side_effect=fake_run):
            rc = helpers.factqa_checked(ctx, "example/primary", "factqa-answer",
                                        str(self.out), "answer", self.q, self.q, "text")
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [("example/primary", None),
                                 ("example/backup", "judge-fallback")])
        sidecar = Path(str(self.out) + ".fallback.txt")
        self.assertIn("repeated provider invalid-output refusal",
                      sidecar.read_text(encoding="utf-8"))

    def test_invalid_output_refusal_without_fallback_stops_without_retry(self):
        from types import SimpleNamespace
        ctx = SimpleNamespace(roster=SimpleNamespace(judge_fallback=""))
        with mock.patch.object(helpers.call, "run",
                               side_effect=SystemExit(
                                   helpers.call.PROVIDER_INVALID_OUTPUT_EXIT)) as m:
            rc = helpers.factqa_checked(ctx, "example/primary", "factqa-answer",
                                        str(self.out), "answer", self.q, self.q, "text")
        self.assertEqual(rc, helpers.call.PROVIDER_INVALID_OUTPUT_EXIT)
        self.assertEqual(m.call_count, 1, "a refusal must not be retried")
        self.assertFalse(self.out.exists())


class PolishRegressionRefusal(unittest.TestCase):
    """A provider refusal during polish regression must surface as its refusal
    code, not be turned into 'regression FAIL' (which would trigger a quality
    auto-repair on an unjudged candidate)."""

    def test_factqa_refusal_is_not_a_regression_fail(self):
        from types import SimpleNamespace
        import shutil
        td = tempfile.mkdtemp()
        try:
            t = Path(td)
            (t / "06_qa" / "factqa").mkdir(parents=True)
            (t / "05_pass2" / "_jury").mkdir(parents=True)
            (t / "06_qa" / "source-sentences.md").write_text("S1: x\n", encoding="utf-8")
            (t / "06_qa" / "factqa" / "questions.md").write_text("1. q\n", encoding="utf-8")
            (t / "06_qa" / "factqa" / "ds-A-P.bt.md").write_text("backtranslation\n", encoding="utf-8")
            (t / "05_pass2" / "_jury" / "align").mkdir(parents=True)
            (t / "05_pass2" / "_jury" / "gate").mkdir(parents=True)
            ctx = SimpleNamespace(t=t, roster=SimpleNamespace(judges=["j1"],
                                                             factqa_model="fm"))
            with mock.patch.object(helpers, "judge_fidelity_checked"), \
                 mock.patch.object(helpers, "judge_verdict"), \
                 mock.patch.object(helpers, "factqa_checked",
                                   return_value=helpers.call.PROVIDER_INVALID_OUTPUT_EXIT):
                with self.assertRaises(SystemExit) as cm:
                    helpers.polish_regression(ctx, "ds-A-P", str(t / "c.md"),
                                              str(t / "src.md"), str(t / "q.md"),
                                              str(t / "brief.md"), str(t / "glos.md"))
            self.assertEqual(cm.exception.code, helpers.call.PROVIDER_INVALID_OUTPUT_EXIT)
        finally:
            shutil.rmtree(td, ignore_errors=True)


class SubsetCache(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_exact_subset_matches_only_the_requested_ids(self):
        f = _write(self.d / "a.ans2.md", "Q2: b\nQ4: d\n")
        self.assertTrue(helpers.factqa_subset_cache_ok(f, "answer", [2, 4]))
        self.assertFalse(helpers.factqa_subset_cache_ok(f, "answer", [2]))
        self.assertFalse(helpers.factqa_subset_cache_ok(f, "answer", [2, 3, 4]))

    def test_repeated_record_is_not_a_valid_subset(self):
        f = _write(self.d / "a.cmp2.md", "Q2|SAME|\nQ2|DIFF|\n")
        self.assertFalse(helpers.factqa_subset_cache_ok(f, "compare", [2]))


class DeterministicRepairIdiom(unittest.TestCase):
    """The deterministic repair pre-check includes text-level idiom-gate errors:
    a repair that leaves an approved polish entry's span live (or removes a
    RULED span) must be caught before the regression is re-bought."""

    def test_live_idiom_span_is_reported_as_an_idiom_miss(self):
        from types import SimpleNamespace
        td = tempfile.mkdtemp()
        try:
            t = Path(td)
            for d in ("07_fixes/idiom", "05_pass2", "02_brief", "06_qa"):
                (t / d).mkdir(parents=True)
            for rel in ("07_fixes/idiom/audit.md", "07_fixes/idiom/dispositions.md",
                        "07_fixes/critique.md", "02_brief/brief.md",
                        "06_qa/questions-quality.md", "05_pass2/ds-A.md"):
                (t / rel).write_text("x\n", encoding="utf-8")
            ctx = SimpleNamespace(t=t)
            with mock.patch.object(helpers.scores, "check_idiom_gate",
                                   return_value=[
                                       "IDIOM13: P20 FIXED but the audited span survives in the polished text: 'old'",
                                       "audit is stale: target-sha does not match the candidate",
                                   ]):
                misses = helpers._deterministic_repair_misses(ctx, "ds-A-P", "new text")
            self.assertEqual(misses, [("IDIOM",
                "IDIOM13: P20 FIXED but the audited span survives in the polished text: 'old'")])
        finally:
            import shutil
            shutil.rmtree(td, ignore_errors=True)


class TestRetrySleepKnob(unittest.TestCase):
    """A malformed retry-sleep knob warns and falls back to the default; it must
    never crash the retry sequence with a ValueError traceback after the spend
    (review finding F2)."""

    def _sleep_for(self, name, value):
        env = dict(os.environ)
        env.pop(name, None)
        if value is not None:
            env[name] = value
        err = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(err):
            return helpers._retry_sleep_seconds(name), err.getvalue()

    def test_garbage_warns_and_uses_default(self):
        s, err = self._sleep_for("JUDGE_RETRY_SLEEP", "abc")
        self.assertEqual(s, 15)
        self.assertIn("JUDGE_RETRY_SLEEP", err)

    def test_unset_uses_default_silently(self):
        s, err = self._sleep_for("JUDGE_RETRY_SLEEP", None)
        self.assertEqual(s, 15)
        self.assertEqual(err, "")

    def test_empty_value_uses_default_silently(self):
        s, err = self._sleep_for("MODEL_RETRY_SLEEP", "")
        self.assertEqual(s, 15)
        self.assertEqual(err, "")

    def test_zero_is_a_valid_fast_retry(self):
        s, err = self._sleep_for("JUDGE_RETRY_SLEEP", "0")
        self.assertEqual(s, 0)
        self.assertEqual(err, "")

    def test_negative_warns_and_uses_default(self):
        s, err = self._sleep_for("MODEL_RETRY_SLEEP", "-5")
        self.assertEqual(s, 15)
        self.assertIn("MODEL_RETRY_SLEEP", err)

    def test_whitespace_padded_number_parses(self):
        s, err = self._sleep_for("JUDGE_RETRY_SLEEP", " 7 ")
        self.assertEqual(s, 7)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
