"""Behavioral tests for literary_translation/call.py — the per-call environment, the
failure paths and the atomic write (review, High findings 1-2)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import literary_translation.call as call
import literary_translation.runlog as runlog
from literary_translation import helpers


def _write_prompt(tmp):
    (tmp / "prompts").mkdir(parents=True, exist_ok=True)
    (tmp / "prompts" / "brief.md").write_text("Write the brief.\n", encoding="utf-8")


def _events():
    return [
        {"type": "text", "part": {"text": "hello world"}},
        {"type": "step_finish", "part": {"tokens": {"total": 10}, "cost": 0.001}},
    ]


class TestPerCallEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="call-test."))
        _write_prompt(self.tmp)
        self.ctx = SimpleNamespace(root=self.tmp)
        self._saved_config = os.environ.get("OPENCODE_CONFIG")
        self._saved_config_content = os.environ.get("OPENCODE_CONFIG_CONTENT")

    def tearDown(self):
        os.environ.pop("OPENCODE_CONFIG", None)
        os.environ.pop("OPENCODE_CONFIG_CONTENT", None)
        if self._saved_config is not None:
            os.environ["OPENCODE_CONFIG"] = self._saved_config
        elif self._saved_config_content is not None:
            os.environ["OPENCODE_CONFIG_CONTENT"] = self._saved_config_content
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _spy(self, captured, proc_rc=0, raise_exc=None, events=None):
        """Spy the engine launch. Replaces _run_engine (the subprocess seam):
        captures (argv, env), writes the events to the stdout file and returns
        the process exit code — the same contract the real _run_engine has."""
        def fake_launch(argv, out_fh, call_env, timeout, cwd=None):
            if raise_exc is not None:
                raise raise_exc
            captured.append((argv, call_env))
            for ev in (events if events is not None else _events()):
                out_fh.write(json.dumps(ev) + "\n")
            return proc_rc, ""
        return fake_launch

    def test_local_call_gets_no_overlay_and_env_does_not_leak(self):
        # A local/ model keeps full thinking: the medium pin was measured flaky
        # through opencode (generation past the 40,960 output cap at the 300s
        # reduced budget on the gate shape), so nothing is pinned for local/.
        captured = []
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured)):
            call.run(self.ctx, "local/example-model", "brief", "out/pick.md")
        self.assertEqual(len(captured), 1)
        argv, env = captured[0]
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", env)
        # the overlay must not persist after the call (the review's High 1)
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", os.environ)

    def test_reasoning_default_model_gets_overlay_without_leak(self):
        captured = []
        # a reasoning-off model that is NOT local
        with mock.patch.dict(os.environ, {"LT_REASONING_OFF": "example/delta-flash"}):
            with mock.patch.object(call, "_run_engine",
                                   side_effect=self._spy(captured)):
                call.run(self.ctx, "example/delta-flash", "brief", "out/judge.md")
        _, env = captured[0]
        content = json.loads(env.get("OPENCODE_CONFIG_CONTENT", "{}"))
        self.assertEqual(content["providers"]["example"]["models"]["delta-flash"]["settings"]["reasoningEffort"],
                         "minimal")
        # the overlay must not persist after the call (the review's High 1)
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", os.environ)

    def test_gateway_model_after_reasoning_default_call_gets_no_overlay(self):
        """The exact regression: a gateway model invoked after a judge must not
        inherit the reasoning overlay via a sticky env var."""
        captured = []
        with mock.patch.dict(os.environ, {"LT_REASONING_OFF": "example/delta-flash"}):
            with mock.patch.object(call, "_run_engine",
                                   side_effect=self._spy(captured)):
                call.run(self.ctx, "example/delta-flash", "brief", "out/judge.md")
                call.run(self.ctx, "example/alpha-flash", "brief", "out/producer.md")
        self.assertEqual(len(captured), 2)
        env_gateway = captured[1][1]
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", env_gateway,
                         "gateway model inherited the reasoning overlay")
        self.assertNotIn("alpha-flash", env_gateway.get("OPENCODE_CONFIG_CONTENT", ""))

    def test_reasoning_override_forces_overlay_for_unlisted_model(self):
        """An explicit level overrides the env-list policy: even a model nobody
        listed gets the reasoning overlay on a QA evidence call."""
        captured = []
        with mock.patch.dict(os.environ, {}, clear=False):
            with mock.patch.object(call, "_run_engine",
                                   side_effect=self._spy(captured)):
                call.run(self.ctx, "example/alpha-flash", "brief", "out/x.md", reasoning_effort="medium")
        _, env = captured[0]
        content = json.loads(env.get("OPENCODE_CONFIG_CONTENT", "{}"))
        self.assertEqual(content["providers"]["example"]["models"]["alpha-flash"]["settings"]["reasoningEffort"],
                         "medium")

    def test_reasoning_override_false_keeps_full_thinking(self):
        """False bypasses BOTH the local and the reasoning overlays, so a
        producer call keeps full thinking even for a model the env lists
        or that is local/*."""
        captured = []
        with mock.patch.dict(os.environ, {"LT_REASONING_OFF": "local/example-model example/delta-flash"}):
            with mock.patch.object(call, "_run_engine",
                                   side_effect=self._spy(captured)):
                call.run(self.ctx, "local/example-model", "brief", "out/x.md", reasoning_effort=False)
                call.run(self.ctx, "example/delta-flash", "brief", "out/y.md", reasoning_effort=False)
        for _, env in captured:
            self.assertNotIn("OPENCODE_CONFIG_CONTENT", env)

    def test_reasoning_override_forces_thinking_budget_and_overlay(self):
        # _timeout_for documents the per-call override directly.
        # Lighter levels get the reduced QA budget (default 300s).
        self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="medium"), 300)
        self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="minimal"), 300)
        # High-class levels keep the wide thinking budget.
        self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="high"), 900)
        self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="xhigh"), 900)
        # False: explicit full thinking keeps the plain budget...
        self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort=False), 600)
        # ...and the wide local budget for a local model.
        self.assertEqual(call._timeout_for("local/example-model", reasoning_effort=False), 900)

    def test_reasoning_qa_budget_env_override_and_invalid(self):
        # LT_TIMEOUT_QA overrides the reduced budget; garbage falls back.
        with mock.patch.dict(os.environ, {"LT_TIMEOUT_QA": "123"}):
            self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="medium"), 123)
        with mock.patch.dict(os.environ, {"LT_TIMEOUT_QA": "garbage"}):
            self.assertEqual(call._timeout_for("example/alpha-flash", reasoning_effort="medium"), 300)
        # A pinned-light local model also gets the reduced budget.
        self.assertEqual(call._timeout_for("local/example-model", reasoning_effort="medium"), 300)

    def test_reasoning_false_keeps_wide_budget_for_env_list_model(self):
        # A sensitivity-critical phase (False) on a thinking-capable model
        # keeps the wide thinking budget, like an unforced call.
        self.assertEqual(call._timeout_for("commandcode/z-ai/glm-5.3-flash", reasoning_effort=False), 900)
        self.assertEqual(call._timeout_for("commandcode/z-ai/glm-5.3-flash"), 900)

    def test_qa_reasoning_effort_knob_parses_levels(self):
        import literary_translation.helpers as helpers
        for v, expected in [("medium", "medium"), ("none", "none"), ("low", "low"),
                           ("HIGH", "high"), ("", None), ("  ", None), ("0", None),
                           ("not-a-level", None)]:
            with mock.patch.dict(os.environ, {"LT_QA_REASONING_EFFORT": v}):
                self.assertEqual(helpers.qa_reasoning_effort(), expected, v)

    def test_inline_overlay_always_names_the_model(self):
        """The overlay is built per call, so no static file can silently no-op
        on a model it does not list."""
        captured = []
        with mock.patch.object(call, "_run_engine", side_effect=self._spy(captured)):
            call.run(self.ctx, "example/alpha-flash", "brief", "out/x.md", reasoning_effort="low")
            call.run(self.ctx, "another/model", "brief", "out/y.md", reasoning_effort="medium")
        for (argv, env), (provider, name) in zip(captured, [("example", "alpha-flash"), ("another", "model")]):
            content = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            self.assertIn(name, content["providers"][provider]["models"])

    def test_reasoning_effort_content_rejects_unknown_levels(self):
        self.assertIsNone(call._reasoning_effort_content("example/alpha-flash", "banana"))
        self.assertIsNone(call._reasoning_effort_content("no-provider-here", "medium"))

    def test_out_resolves_against_root_not_cwd(self):
        captured = []
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured)):
            call.run(self.ctx, "local/example-model", "brief", "01_digest/foo.md")
        self.assertTrue((self.tmp / "01_digest" / "foo.md").is_file())
        self.assertEqual((self.tmp / "01_digest" / "foo.md").read_text(encoding="utf-8"), "hello world\n")

    def test_launch_failure_reports_cause_and_exits_127(self):
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy([], raise_exc=FileNotFoundError("no opencode"))):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "local/example-model", "brief", "out/x.md")
        self.assertEqual(ctx.exception.code, 127)

    def test_empty_output_raises_and_writes_nothing(self):
        # no text events: provider returns error events or nothing
        captured = []
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, events=[
                                   {"type": "step_finish", "part": {"tokens": {"total": 0}, "cost": 0}},
                               ])):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "local/example-model", "brief", "out/empty.md")
        self.assertEqual(ctx.exception.code, 1)
        self.assertFalse((self.tmp / "out" / "empty.md").exists())

    def test_real_budget_expiry_kills_and_exits_124(self):
        """An engine that outlives its budget must be killed and reported as 124.

        Uses a real subprocess (the hermetic ctx's opencode knob is pointed at
        a bare Python sleep) so the TERM -> grace -> KILL path is exercised
        end to end. Not a mocked-bind test: the point is the real kill.
        """
        import shlex
        ctx = SimpleNamespace(root=self.tmp)
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(30)'",
            "LT_TIMEOUT": "2",
        }):
            with mock.patch.object(call, "KILL_GRACE_S", 1):
                with self.assertRaises(SystemExit) as ctx_err:
                    call.run(ctx, "local/example-model", "brief", "out/slow.md")
        self.assertEqual(ctx_err.exception.code, 124)

    def test_stop_engine_bounded_when_the_pipe_survives_the_kill(self):
        """A grandchild holding the stderr pipe must not hang the stop.

        After the SIGKILL escalation the drain is bounded: if EOF never comes
        (a surviving pipe-holder), the killed child is reaped with a bounded
        wait and the stop returns instead of hanging the phase (finding F4).
        """
        import subprocess
        import time

        class StubbornProc:
            def __init__(self):
                self.kills = 0
                self.waits = 0
                self.communicates = 0

            def send_signal(self, sig):
                pass

            def kill(self):
                self.kills += 1

            def communicate(self, timeout=None):
                self.communicates += 1
                raise subprocess.TimeoutExpired(cmd="stubborn", timeout=timeout)

            def wait(self, timeout=None):
                self.waits += 1
                return 0

        p = StubbornProc()
        started = time.monotonic()
        with mock.patch.object(call, "KILL_GRACE_S", 0.2):
            err = call._stop_engine(p)
        self.assertEqual(err, "")
        self.assertEqual(p.communicates, 2, "the post-kill drain was not attempted")
        self.assertEqual(p.kills, 1)
        self.assertEqual(p.waits, 1, "the killed child was not reaped")
        self.assertLess(time.monotonic() - started, 3)

    @unittest.skipUnless(hasattr(os, "fork"), "needs fork(2)")
    def test_budget_expiry_survives_a_grandchild_holding_stderr(self):
        """End to end: an engine that ignores SIGTERM and leaves a forked
        grandchild holding the stderr pipe blocks EOF on the pipes. The stop
        must stay bounded (finding F4); the old bare communicate() waited for
        an EOF that never came."""
        import shlex
        import subprocess
        import time
        script = (
            "import os, signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    time.sleep(30)\n"
            "    os._exit(0)\n"
            "time.sleep(60)\n"
        )
        ctx = SimpleNamespace(root=self.tmp)
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}",
            "LT_TIMEOUT": "2",
        }):
            with mock.patch.object(call, "_POLL_SLICE_S", 1):
                with mock.patch.object(call, "KILL_GRACE_S", 1):
                    started = time.monotonic()
                    with self.assertRaises(SystemExit) as ctx_err:
                        call.run(ctx, "local/example-model", "brief", "out/orphan.md")
                    elapsed = time.monotonic() - started
        self.assertEqual(ctx_err.exception.code, 124)
        self.assertLess(elapsed, 12,
                        "the stop waited on a pipe held by a surviving grandchild")

    def test_quota_refusal_stops_at_once_instead_of_waiting_out_the_budget(self):
        """A 402 must not sit in the engine's retry loop until the budget dies.

        opencode schedules the retry hours later, so a quota stop used to look
        exactly like a slow model: the phase burned its whole budget and `run`
        reported a phase failure. The event stream carries the refusal, so the
        budget loop must stop within a slice.
        """
        import shlex
        import time
        ctx = SimpleNamespace(root=self.tmp)
        script = ("import sys,time;"
                  "sys.stdout.write('{\"type\":\"retry\",\"error\":{\"type\":"
                  "\"provider.quota\",\"message\":\"Go limit is used up\"}}\\n');"
                  "sys.stdout.flush();"
                  "time.sleep(30)")
        started = time.monotonic()
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}",
            "LT_TIMEOUT": "60",
        }):
            with mock.patch.object(call, "_POLL_SLICE_S", 1):
                with mock.patch.object(call, "KILL_GRACE_S", 1):
                    with self.assertRaises(SystemExit) as ctx_err:
                        call.run(ctx, "local/example-model", "brief", "out/quota.md")
        self.assertEqual(ctx_err.exception.code, call.QUOTA_EXIT)
        self.assertLess(time.monotonic() - started, 20,
                        "the quota refusal was not detected until the whole budget expired")
        self.assertFalse((self.tmp / "out" / "quota.md").exists())

    def test_quota_refusal_on_an_immediate_exit_is_also_a_stop(self):
        """An engine that exits non-zero with a 402 is a quota stop, not a failure."""
        import shlex
        ctx = SimpleNamespace(root=self.tmp)
        script = ("import sys;"
                  "sys.stdout.write('{\"type\":\"retry\",\"error\":{\"type\":"
                  "\"provider.quota\",\"message\":\"Go limit is used up\"}}\\n');"
                  "sys.exit(1)")
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}",
            "LT_TIMEOUT": "10",
        }):
            with self.assertRaises(SystemExit) as ctx_err:
                call.run(ctx, "local/example-model", "brief", "out/quota2.md")
        self.assertEqual(ctx_err.exception.code, call.QUOTA_EXIT)

    def test_invalid_output_retries_stop_at_once_instead_of_waiting_out_the_budget(self):
        """opencode retries a provider.invalid-output step inside the same
        session, re-buying the whole prompt each time. On a deterministic
        truncation that loops until the call budget expires, so the budget loop
        must stop the engine once a second retry is seen and classify it as a
        refusal (exit 77)."""
        import shlex
        import time
        ctx = SimpleNamespace(root=self.tmp)
        retry = ('{"type":"retry","attempt":2,"error":{"type":"provider.invalid-output",'
                 '"message":"The provider response ended unexpectedly.","status":200}}')
        script = ("import sys,time\n"
                  f"sys.stdout.write({retry!r} + chr(10))\n"
                  f"sys.stdout.write({retry!r} + chr(10))\n"
                  "sys.stdout.flush()\n"
                  "time.sleep(30)")
        started = time.monotonic()
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}",
            "LT_TIMEOUT": "60",
        }):
            with mock.patch.object(call, "_POLL_SLICE_S", 1):
                with mock.patch.object(call, "KILL_GRACE_S", 1):
                    with self.assertRaises(SystemExit) as ctx_err:
                        call.run(ctx, "local/example-model", "brief", "out/invalid.md")
        self.assertEqual(ctx_err.exception.code, call.PROVIDER_INVALID_OUTPUT_EXIT)
        self.assertLess(time.monotonic() - started, 20,
                        "the retry loop was not detected until the whole budget expired")
        self.assertFalse((self.tmp / "out" / "invalid.md").exists())

    def test_repeated_invalid_output_on_an_immediate_exit_is_also_a_refusal(self):
        import shlex
        ctx = SimpleNamespace(root=self.tmp)
        retry = ('{"type":"retry","attempt":2,"error":{"type":"provider.invalid-output",'
                 '"message":"The provider response ended unexpectedly.","status":200}}')
        script = ("import sys\n"
                  f"sys.stdout.write({retry!r} + chr(10))\n"
                  f"sys.stdout.write({retry!r} + chr(10))\n"
                  "sys.exit(1)")
        with mock.patch.dict(os.environ, {
            "LT_OPENCODE_CMD": f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}",
            "LT_TIMEOUT": "10",
        }):
            with self.assertRaises(SystemExit) as ctx_err:
                call.run(ctx, "local/example-model", "brief", "out/invalid2.md")
        self.assertEqual(ctx_err.exception.code, call.PROVIDER_INVALID_OUTPUT_EXIT)

    def test_single_invalid_output_retry_followed_by_success_is_accepted(self):
        captured = []
        events = [
            {"type": "retry", "attempt": 2,
             "error": {"type": "provider.invalid-output",
                       "message": "The provider response ended unexpectedly."}},
            {"type": "text", "part": {"text": "recovered answer"}},
            {"type": "step_finish", "part": {"tokens": {"total": 5}, "cost": 0.0}},
        ]
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, events=events)):
            call.run(self.ctx, "local/example-model", "brief", "out/recovered.md")
        self.assertEqual((self.tmp / "out" / "recovered.md").read_text(encoding="utf-8").strip(),
                         "recovered answer")

    def test_invalid_output_retry_counter_ignores_unrelated_retries(self):
        events = [
            {"type": "retry", "attempt": 2,
             "error": {"type": "provider.rate-limit", "message": "slow down"}},
            {"type": "retry", "attempt": 2,
             "error": {"type": "provider.invalid-output",
                       "message": "The provider response ended unexpectedly."}},
        ]
        self.assertEqual(call._invalid_output_retries(events), 1)

    def test_missing_prompt_fails_before_the_call(self):
        with mock.patch.object(call, "_run_engine", side_effect=self._spy([])) as m:
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "local/example-model", "does-not-exist", "out/x.md")
        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(m.call_count, 0)

    def test_failed_call_records_spent_tokens_and_error(self):
        """A killed or timed-out call still spent the tokens its partial output
        accounts for. The events are parsed before the exit code is checked, so
        the failure row carries the token parts and the real cause — the cost
        report counts attempts, not just successful outputs."""
        captured = []
        events = [
            {"type": "text", "part": {"text": "partial translation"}},
            {"type": "step_finish", "part": {
                "tokens": {"input": 100, "output": 20, "reasoning": 5},
                "cost": 0.002}},
        ]
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, proc_rc=137, events=events)):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "example/judge", "brief", "out/killed.md")
        self.assertEqual(ctx.exception.code, 137)
        rows = (self.tmp / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1, "the failed call logged no RUNLOG row")
        cols = rows[0].split("\t")
        self.assertIn("status=failed", cols)
        self.assertIn("in=100", cols)
        self.assertIn("out=20", cols)
        self.assertIn("reasoning=5", cols)
        self.assertTrue(any(c.startswith("err=engine exit 137") for c in cols),
                        f"no err= cause in row: {cols}")

    def test_quota_failure_row_names_the_cause_not_a_generic_exit(self):
        # A quota stop on the failure path must be identifiable in the log by
        # scanning alone: a scanner reading status=failed needs to tell an
        # exhausted window (resume later) from a genuine engine failure.
        captured = []
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, proc_rc=call.QUOTA_EXIT)):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "example/judge", "brief", "out/quota-fail.md")
        self.assertEqual(ctx.exception.code, call.QUOTA_EXIT)
        cols = (self.tmp / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[0].split("\t")
        self.assertIn("status=failed", cols)
        self.assertTrue(any(c.startswith("err=quota refused (provider exhausted)")
                            for c in cols), f"no quota err= cause in row: {cols}")

    def test_content_filter_refusal_is_its_own_exit_and_logged(self):
        captured = []
        events = [
            {"type": "step_start", "sessionID": "ses_fake"},
            {"type": "error", "sessionID": "ses_fake", "error": {
                "type": "provider.content-filter",
                "message": "Upstream request failed: [DataInspectionFailed] "
                           "Input text data may contain inappropriate content.",
                "status": 400}},
        ]
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, proc_rc=1, events=events)):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "example/qwen", "brief", "out/filtered.md")
        self.assertEqual(ctx.exception.code, call.CONTENT_FILTER_EXIT)
        self.assertFalse((self.tmp / "out" / "filtered.md").exists())
        cols = (self.tmp / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[0].split("\t")
        self.assertIn("status=failed", cols)
        self.assertTrue(any(c.startswith("err=provider content filter:")
                            for c in cols), f"no content-filter err= cause in row: {cols}")

    def test_content_filter_on_a_zero_exit_event_stream_is_also_refused(self):
        captured = []
        events = [{"type": "error", "error": {
            "type": "provider.content-filter", "message": "blocked"}}]
        with mock.patch.object(call, "_run_engine",
                               side_effect=self._spy(captured, proc_rc=0, events=events)):
            with self.assertRaises(SystemExit) as ctx:
                call.run(self.ctx, "example/qwen", "brief", "out/filtered2.md")
        self.assertEqual(ctx.exception.code, call.CONTENT_FILTER_EXIT)



class TestMalformedOutput(unittest.TestCase):
    def test_errors_with_non_dict_error_or_data_do_not_crash(self):
        events = [
            {"type": "error", "error": "boom"},
            {"type": "error", "error": {"name": "n", "data": "not-a-dict"}},
            {"type": "error", "error": {"name": "ok", "data": {"message": "real"}}},
        ]
        msgs = call._jq_errors(events)
        self.assertEqual(len(msgs), 3)
        self.assertIn("ok: real", msgs)

    def test_content_filter_error_shape_is_parsed(self):
        events = [{"type": "error", "error": {
            "type": "provider.content-filter",
            "message": "Upstream request failed: [DataInspectionFailed] ..."}}]
        self.assertIn("provider.content-filter: Upstream request failed",
                      call._jq_errors(events)[0])
        self.assertIn("DataInspectionFailed",
                      call._content_filter_reason(events))

    def test_totals_with_malformed_tokens_do_not_crash(self):
        events = [
            {"type": "step_finish", "part": {"tokens": "bad", "cost": "bad"}},
            {"type": "step_finish", "part": {"tokens": {"total": "oops"}, "cost": None}},
        ]
        tokens, cost = call._jq_totals(events)
        # both step_finish events carry no usable total/cost: zero is the
        # faithful jq equivalent of `// 0 | add`
        self.assertEqual(tokens, "0")
        self.assertEqual(cost, "0")

    def test_totals_sum_the_input_output_reasoning_cache_shape(self):
        """opencode emits {input, output, reasoning, cache:{read,write}} with no
        "total" key (measured live). RUNLOG recorded tokens=0 for every call
        until this was summed."""
        events = [
            {"type": "step_finish", "part": {
                "tokens": {"input": 2057, "output": 5, "reasoning": 10,
                           "cache": {"read": 3676, "write": 100}},
                "cost": 0.001}},
        ]
        tokens, cost = call._jq_totals(events)
        self.assertEqual(tokens, str(2057 + 5 + 10 + 3676 + 100))
        self.assertEqual(cost, "0.001")

    def test_totals_prefer_an_explicit_numeric_total(self):
        events = [{"type": "step_finish", "part": {
            "tokens": {"total": 100, "input": 90, "output": 10, "reasoning": 0,
                       "cache": {"write": 0, "read": 0}}}}]
        tokens, _ = call._jq_totals(events)
        self.assertEqual(tokens, "100")

    def test_fmt_num_handles_nan_and_inf(self):
        self.assertEqual(call._fmt_num(float("nan")), "")
        self.assertEqual(call._fmt_num(float("inf")), "")
        self.assertEqual(call._fmt_num(10.0), "10")

    def test_text_parts_coerce_non_string_parts_without_crashing(self):
        events = [
            {"type": "text", "part": {"text": 42}},
            {"type": "text", "part": {"text": ["x", "y"]}},
            {"type": "text", "part": {"text": None}},
            {"type": "text", "part": "not-a-dict"},
        ]
        parts = call._jq_text_parts(events)
        self.assertEqual(parts, ["42", '["x", "y"]', "null", "null"])

    def test_timeout_budget_follows_the_model_policy(self):
        # The budget follows the model (ported from the orchestration suite's
        # timeout-log assertion, now that the budget is an in-process subprocess
        # timeout instead of argv to a `timeout` binary).
        env = {"LT_TIMEOUT": "", "LT_TIMEOUT_JUDGE": "900",
               "LT_TIMEOUT_JUDGE_HEAVY": "example/charlie-flash",
               "LT_TIMEOUT_JUDGE_HEAVY_S": "1500"}
        with mock.patch.dict(os.environ, env):
            # heavy model -> 1500
            self.assertEqual(call._timeout_for("example/charlie-flash"), 1500)
            # normal model -> judge budget 900
            self.assertEqual(call._timeout_for("opencode/big-pickle"), 900)
        with mock.patch.dict(os.environ, {**env, "LT_TIMEOUT": "42"}):
            # explicit LT_TIMEOUT wins
            self.assertEqual(call._timeout_for("example/charlie-flash"), 42)

    def test_timeout_garbage_values_fall_back_instead_of_crashing(self):
        with mock.patch.dict(os.environ, {"LT_TIMEOUT": "abc"}):
            self.assertEqual(call._timeout_for("local/example-model"), 900)
        with mock.patch.dict(os.environ, {"LT_TIMEOUT_DEFAULT": "garbage",
                                          "LT_TIMEOUT_JUDGE": "bad"}):
            # neither valid: default wins
            self.assertEqual(call._timeout_for("example/delta-flash"), 600)


class TestArtefactOverwriteIsPortable(unittest.TestCase):
    """Re-writing an existing artefact must work on Windows.

    The atomic write used os.rename, which on Windows refuses an existing
    destination (WinError 183), so every retry over a prior artefact failed
    with "could not write output artefact". os.replace is the portable
    primitive; this pins the call site so a future edit cannot restore rename.
    """

    def test_the_artefact_write_uses_replace_not_rename(self):
        import inspect
        from literary_translation import call as call_mod
        src = inspect.getsource(call_mod)
        self.assertNotIn("os.rename(", src)
        self.assertIn("os.replace(", src)

class TestCallsForText(unittest.TestCase):
    """RUNLOG 'this text so far' accounting: a row matches by the /<textslug>/
    path segment, or — when a run dir is given, for --out runs outside
    texts/<slug>/ whose outfile is recorded verbatim — by resolving under that
    run dir. Each row counts once, never twice."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="runlog-test."))

    def _log(self, rows):
        lines = []
        for i, (outfile, cost) in enumerate(rows, start=1):
            lines.append(f"2026-12-08T00:00:0{i}\tm\tp\t{outfile}\ttokens=10\tcost={cost}\n")
        (self.tmp / "RUNLOG.tsv").write_text("".join(lines), encoding="utf-8")

    def test_textslug_segment_matches_without_run_dir(self):
        self._log([("/repo/texts/book/05_pass2/a.md", "0.5")])
        self.assertEqual(runlog.calls_for_text(self.tmp, "book"), (1, 0.5))

    def test_run_dir_matches_outside_texts(self):
        # the --out flow: the outfile carries no /<slug>/ segment at all
        self._log([("/elsewhere/out/05_pass2/a.md", "0.25")])
        self.assertEqual(runlog.calls_for_text(self.tmp, "book"), (0, 0.0))
        self.assertEqual(
            runlog.calls_for_text(self.tmp, "book", run_dir="/elsewhere/out"),
            (1, 0.25))

    def test_relative_outfile_resolves_against_root(self):
        self._log([("outrel/05_pass2/a.md", "0.125")])
        self.assertEqual(
            runlog.calls_for_text(self.tmp, "book", run_dir=str(self.tmp / "outrel")),
            (1, 0.125))

    def test_no_double_count_and_no_cross_match(self):
        self._log([("/repo/texts/book/a.md", "0.5"),
                   ("/elsewhere/out/a.md", "0.25"),
                   ("/elsewhere/other/a.md", "0.125")])
        self.assertEqual(
            runlog.calls_for_text(self.tmp, "book", run_dir="/elsewhere/out"),
            (2, 0.75))


class TestRunlogInstrumentation(unittest.TestCase):
    """Extended RUNLOG columns, per-invocation ids and the cost summary."""

    def test_token_parts_are_recorded_separately_and_absent_channels_blank(self):
        events = [
            {"type": "step_finish", "part": {
                "tokens": {"input": 100, "output": 20, "reasoning": 7,
                           "cache": {"read": 30, "write": 4}}, "cost": 0.02}},
        ]
        parts = call._jq_token_parts(events)
        self.assertEqual(parts, {"input": "100", "output": "20", "reasoning": "7",
                                 "cache_read": "30", "cache_write": "4"})
        self.assertEqual(call._jq_token_parts([]),
                         {"input": "", "output": "", "reasoning": "",
                          "cache_read": "", "cache_write": ""})

    def test_append_row_adds_details_without_changing_base_columns(self):
        import contextlib
        import io
        import tempfile
        from types import SimpleNamespace
        from literary_translation import runlog
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "texts" / "book").mkdir(parents=True)
            ctx = SimpleNamespace(root=root, textslug="book", t=root / "texts" / "book",
                                  roster=SimpleNamespace(single_mode=False))
            runlog.append_row(ctx, "example/j", "prompts/idiom-audit.md",
                              "texts/book/x.md", "42", "0.1",
                              details={"run": "r1", "purpose": "retry",
                                       "status": "ok", "input": "30", "output": "12"})
            line = (root / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[0]
            cols = line.split("\t")
            self.assertEqual(cols[1:4], ["example/j", "prompts/idiom-audit.md", "texts/book/x.md"])
            self.assertEqual(cols[4:6], ["tokens=42", "cost=0.1"])
            self.assertIn("phase=idiom-audit", cols)
            self.assertIn("run=r1", cols)
            self.assertIn("purpose=retry", cols)
            self.assertIn("in=30", cols)
            self.assertIn("out=12", cols)
            rows = runlog.rows_for_text(root, "book")
            s = runlog.summarize(rows)
            self.assertEqual(s["calls"], 1)
            self.assertEqual(s["tokens"], 42)
            self.assertIn("idiom-audit", s["by_phase"])
            md = runlog.render_report(s)
            self.assertIn("## By invocation", md)
            self.assertIn("| idiom-audit | 1 | 42 |", md)

    def test_repeated_output_is_reported_as_rebuy_signal(self):
        from literary_translation import runlog
        rows = [
            {"phase": "fix-polish", "out_resolved": "/x/p.md", "tokens": 10,
             "cost": 0.0, "input": 0, "output": 0, "reasoning": 0,
             "cache_read": 0, "cache_write": 0, "status": "ok", "run": "r1",
             "time": "2026-01-01T00:00:00Z"},
            {"phase": "fix-polish", "out_resolved": "/x/p.md", "tokens": 15,
             "cost": 0.0, "input": 0, "output": 0, "reasoning": 0,
             "cache_read": 0, "cache_write": 0, "status": "ok", "run": "r2",
             "time": "2026-01-01T00:01:00Z"},
        ]
        s = runlog.summarize(rows)
        self.assertEqual(len(s["repeated"]), 1)
        self.assertEqual(s["repeated"][0]["call"], 2)
        self.assertIn("Repeated outputs", runlog.render_report(s))

    def test_multiline_and_tabbed_detail_values_stay_on_one_line(self):
        """A tab or newline inside an appended value splits one row across lines,
        corrupting RUNLOG.tsv and every line-counting consumer (the call budgets,
        the cost report). Engine error messages are the usual source; append_row
        must keep each row single-line."""
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = SimpleNamespace(root=root, textslug="book", t=root / "texts" / "book",
                                  roster=SimpleNamespace(single_mode=False))
            runlog.append_row(ctx, "example/j", "prompts/gate.md", "out/x.md",
                              "10", "0.1",
                              details={"run": "r1", "status": "failed",
                                       "err": "line one\n\tindented continuation\r\ntrailing"})
            content = (root / "RUNLOG.tsv").read_text(encoding="utf-8")
            self.assertEqual(len(content.splitlines()), 1,
                             f"a multi-line err= split the row across lines: {content!r}")
            cols = content.rstrip("\n").split("\t")
            errs = [c for c in cols if c.startswith("err=")]
            self.assertEqual(len(errs), 1)
            self.assertIn("line one", errs[0])
            self.assertNotIn("\n", errs[0])
            self.assertNotIn("\t", errs[0])

    def test_count_rows_since_filters_by_run_id_and_window(self):
        # A call budget must reflect this invocation's own spend, not the
        # repository's: rows from another process id (a concurrent text or an
        # earlier resume attempt) are excluded, legacy rows without a run=
        # column count (they cannot be attributed), and the timestamp window
        # still applies.
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [
                "2026-12-07T23:59:59Z\tm\tp\tout1\ttokens=10\tcost=0.1\trun=r1\tstatus=ok\n",
                "2026-12-08T00:00:01Z\tm\tp\tout2\ttokens=10\tcost=0.1\trun=r1\tstatus=ok\n",
                "2026-12-08T00:00:02Z\tm\tp\tout3\ttokens=10\tcost=0.1\trun=r2\tstatus=ok\n",
                "2026-12-08T00:00:03Z\tm\tp\tout4\ttokens=10\tcost=0.1\tstatus=ok\n",
            ]
            (root / "RUNLOG.tsv").write_text("".join(lines), encoding="utf-8")
            n = runlog.count_rows_since(root, "2026-12-08T00:00:00Z", "r1")
            self.assertEqual(n, 2, "expected the r1 in-window row plus the unattributable legacy row")

    def test_unreadable_runlog_fails_loudly_never_silently_zero(self):
        # A budget that cannot be measured must not read as an unused budget.
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log = root / "RUNLOG.tsv"
            log.write_text("2026-12-08T00:00:01Z\tm\tp\tout\ttokens=1\tcost=0.0\n",
                           encoding="utf-8")
            with mock.patch.object(Path, "read_text", side_effect=OSError("boom")):
                with self.assertRaises(SystemExit) as ctx:
                    runlog.count_rows_since(root, "2026-12-08T00:00:00Z", "r1")
            self.assertEqual(ctx.exception.code, 1)



class TestRetryPolicy(unittest.TestCase):
    """review 2026-12-08 finding 6: a launch failure (rc=127) is an environment
    fault, not a transient one — retrying buys the same broken launch twice, and
    sleeping after the final attempt delays the failure report for no benefit."""

    def setUp(self):
        self.ctx = SimpleNamespace(roster=SimpleNamespace(engine_model=lambda j: "example/judge"))

    def _call(self, fn, *args, exit_code=1):
        err = io.StringIO()
        with mock.patch.object(call, "run", side_effect=SystemExit(exit_code)) as m, \
             mock.patch("time.sleep") as slp, \
             contextlib.redirect_stderr(err):
            rc = fn(self.ctx, *args)
        return rc, m, slp, err.getvalue()

    def test_judge_call_does_not_retry_a_launch_failure(self):
        rc, m, slp, err = self._call(helpers.judge_call, "j1", "prompt", "out.md",
                                      exit_code=127)
        self.assertEqual(rc, 127)
        self.assertEqual(m.call_count, 1, "a broken toolchain must not be relaunched")
        slp.assert_not_called()
        self.assertIn("not retrying", err)

    def test_judge_call_still_retries_a_transient_failure_but_never_sleeps_last(self):
        rc, m, slp, _ = self._call(helpers.judge_call, "j1", "prompt", "out.md",
                                   exit_code=1)
        self.assertEqual(rc, 1)
        self.assertEqual(m.call_count, 2)
        self.assertEqual(slp.call_count, 1, "sleep between attempts only, never after the last")

    def test_judge_call_timeout_is_still_not_retried(self):
        rc, m, slp, _ = self._call(helpers.judge_call, "j1", "prompt", "out.md",
                                   exit_code=124)
        self.assertEqual(rc, 124)
        self.assertEqual(m.call_count, 1)
        slp.assert_not_called()

    def test_judge_call_does_not_retry_a_quota_refusal(self):
        """A refused judge call is a stop, not a transient failure (exit 75)."""
        rc, m, slp, err = self._call(helpers.judge_call, "j1", "prompt", "out.md",
                                      exit_code=call.QUOTA_EXIT)
        self.assertEqual(rc, call.QUOTA_EXIT)
        self.assertEqual(m.call_count, 1, "a refused call must not be re-bought")
        slp.assert_not_called()
        self.assertIn("quota is exhausted", err)

    def test_judge_call_content_filter_uses_configured_fallback_once(self):
        """A provider content filter must not retry the refused model; the
        configured independent fallback answers the call and its identity is
        recorded in the verdict header and RUNLOG purpose."""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "verdict.md"
            models = []
            purposes = []

            def fake_run(ctx, model, prompt, outfile, *attachments,
                         reasoning_effort=None, purpose=None):
                models.append(model)
                purposes.append(purpose)
                if model == "example/primary":
                    raise SystemExit(call.CONTENT_FILTER_EXIT)
                Path(outfile).write_text("Q01|Yes|ok\n", encoding="utf-8")

            roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                     judge_fallback="example/backup")
            ctx = SimpleNamespace(roster=roster)
            err = io.StringIO()
            with mock.patch.object(call, "run", side_effect=fake_run), \
                 mock.patch("time.sleep") as slp, \
                 contextlib.redirect_stderr(err):
                rc = helpers.judge_call(ctx, "j1", "align", str(out))
            self.assertEqual(rc, 0)
            self.assertEqual(models, ["example/primary", "example/backup"])
            self.assertEqual(purposes, [None, "judge-fallback"])
            slp.assert_not_called()
            text = out.read_text(encoding="utf-8")
            self.assertIn("# judge-fallback: example/backup answered for j1 on align "
                          "after provider content filter refusal", text)
            self.assertIn("Q01|Yes|ok", text)
            self.assertIn("fallback judge example/backup answered", err.getvalue())

    def test_judge_call_content_filter_without_fallback_stops_cleanly(self):
        err = io.StringIO()
        with mock.patch.object(call, "run",
                               side_effect=SystemExit(call.CONTENT_FILTER_EXIT)) as m, \
             mock.patch("time.sleep") as slp, \
             contextlib.redirect_stderr(err):
            rc = helpers.judge_call(self.ctx, "j1", "prompt", "out.md")
        self.assertEqual(rc, call.CONTENT_FILTER_EXIT)
        self.assertEqual(m.call_count, 1, "a content-filter refusal must not be retried")
        slp.assert_not_called()
        self.assertIn("content filter", err.getvalue())
        self.assertIn("JUDGE_FALLBACK_MODEL", err.getvalue())

    def test_judge_call_fallback_also_filtered_does_not_loop(self):
        err = io.StringIO()
        roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                 judge_fallback="example/backup")
        ctx = SimpleNamespace(roster=roster)
        with mock.patch.object(call, "run",
                               side_effect=SystemExit(call.CONTENT_FILTER_EXIT)) as m, \
             mock.patch("time.sleep") as slp, \
             contextlib.redirect_stderr(err):
            rc = helpers.judge_call(ctx, "j1", "prompt", "out.md")
        self.assertEqual(rc, call.CONTENT_FILTER_EXIT)
        self.assertEqual(m.call_count, 2, "primary once + fallback once, no loop")
        slp.assert_not_called()
        self.assertIn("fallback judge example/backup was also refused", err.getvalue())

    def test_judge_call_invalid_output_refusal_uses_fallback_once(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "verdict.md"
            models = []
            purposes = []

            def fake_run(ctx, model, prompt, outfile, *attachments,
                         reasoning_effort=None, purpose=None):
                models.append(model)
                purposes.append(purpose)
                if model == "example/primary":
                    raise SystemExit(call.PROVIDER_INVALID_OUTPUT_EXIT)
                Path(outfile).write_text("Q01|Yes|ok\n", encoding="utf-8")

            roster = SimpleNamespace(engine_model=lambda j: "example/primary",
                                     judge_fallback="example/backup")
            ctx = SimpleNamespace(roster=roster)
            err = io.StringIO()
            with mock.patch.object(call, "run", side_effect=fake_run), \
                 mock.patch("time.sleep") as slp, \
                 contextlib.redirect_stderr(err):
                rc = helpers.judge_call(ctx, "j1", "align", str(out))
            self.assertEqual(rc, 0)
            self.assertEqual(models, ["example/primary", "example/backup"])
            self.assertEqual(purposes, [None, "judge-fallback"])
            slp.assert_not_called()
            text = out.read_text(encoding="utf-8")
            self.assertIn("# judge-fallback: example/backup answered for j1 on align "
                          "after repeated provider invalid-output refusal", text)
            self.assertIn("Q01|Yes|ok", text)

    def test_judge_call_invalid_output_refusal_without_fallback_stops_cleanly(self):
        err = io.StringIO()
        with mock.patch.object(call, "run",
                               side_effect=SystemExit(call.PROVIDER_INVALID_OUTPUT_EXIT)) as m, \
             mock.patch("time.sleep") as slp, \
             contextlib.redirect_stderr(err):
            rc = helpers.judge_call(self.ctx, "j1", "prompt", "out.md")
        self.assertEqual(rc, call.PROVIDER_INVALID_OUTPUT_EXIT)
        self.assertEqual(m.call_count, 1, "a repeated invalid-output refusal must not be retried")
        slp.assert_not_called()
        self.assertIn("JUDGE_FALLBACK_MODEL", err.getvalue())

    def test_model_call_does_not_retry_an_invalid_output_refusal(self):
        rc, m, slp, err = self._call(helpers.model_call, "example/model", "prompt",
                                      "out.md", exit_code=call.PROVIDER_INVALID_OUTPUT_EXIT)
        self.assertEqual(rc, call.PROVIDER_INVALID_OUTPUT_EXIT)
        self.assertEqual(m.call_count, 1)
        slp.assert_not_called()
        self.assertIn("not retrying", err)

    def test_model_call_does_not_retry_a_content_filter_refusal(self):
        rc, m, slp, err = self._call(helpers.model_call, "example/model", "prompt",
                                      "out.md", exit_code=call.CONTENT_FILTER_EXIT)
        self.assertEqual(rc, call.CONTENT_FILTER_EXIT)
        self.assertEqual(m.call_count, 1)
        slp.assert_not_called()
        self.assertIn("content filter", err)

    def test_model_call_does_not_retry_a_launch_failure(self):
        rc, m, slp, err = self._call(helpers.model_call, "example/model", "prompt",
                                      "out.md", exit_code=127)
        self.assertEqual(rc, 127)
        self.assertEqual(m.call_count, 1)
        slp.assert_not_called()
        self.assertIn("not retrying", err)

    def test_model_call_does_not_retry_a_quota_refusal(self):
        """A quota refusal is a stop, not a transient failure (exit 75)."""
        rc, m, slp, err = self._call(helpers.model_call, "example/model", "prompt",
                                      "out.md", exit_code=call.QUOTA_EXIT)
        self.assertEqual(rc, call.QUOTA_EXIT)
        self.assertEqual(m.call_count, 1, "a refused call must not be re-bought")
        slp.assert_not_called()
        self.assertIn("quota is exhausted", err)

    def test_model_call_still_retries_a_transient_failure(self):
        rc, m, slp, _ = self._call(helpers.model_call, "example/model", "prompt",
                                   "out.md", exit_code=1)
        self.assertEqual(rc, 1)
        self.assertEqual(m.call_count, 3)
        self.assertEqual(slp.call_count, 2)


class TestTokenCostLevers(unittest.TestCase):
    """The three measured per-call costs: AGENTS.md injection, token totals, QQ lines."""

    def test_neutral_cwd_carries_agents_and_no_agents_md(self):
        tmp = Path(tempfile.mkdtemp(prefix="neutral-root."))
        try:
            (tmp / ".opencode" / "agents").mkdir(parents=True)
            (tmp / ".opencode" / "agents" / "headless-strict.md").write_text("agent\n", encoding="utf-8")
            (tmp / "AGENTS.md").write_text("repo instructions\n", encoding="utf-8")
            base = call._neutral_cwd(tmp)
            self.assertIsNotNone(base)
            self.assertNotEqual(base.resolve(), tmp.resolve())
            self.assertTrue((base / ".opencode" / "agents" / "headless-strict.md").is_file())
            self.assertFalse((base / "AGENTS.md").exists(),
                             "the neutral cwd must not carry the repo AGENTS.md")
            # a changed agent definition is refreshed
            (tmp / ".opencode" / "agents" / "headless-strict.md").write_text("agent v2\n", encoding="utf-8")
            call._neutral_cwd(tmp)
            self.assertEqual((base / ".opencode" / "agents" / "headless-strict.md").read_text(encoding="utf-8"),
                             "agent v2\n")
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)

    def test_qg_only_questions_strips_qq_lines_and_keeps_qg(self):
        q = Path(tempfile.mkdtemp(prefix="qg.")) / "questions-quality.md"
        q.write_text("Q01|QG|names kept\nQ10|QQ|register kept\nQ02|QG|numbers kept\n",
                     encoding="utf-8")
        out = helpers.qg_only_questions(q)
        self.assertNotEqual(out, str(q))
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn("Q01|QG|names kept", text)
        self.assertIn("Q02|QG|numbers kept", text)
        self.assertNotIn("|QQ|", text)
        self.assertEqual(text.count("\n"), 2)
        # stable path for identical content (keeps prompt prefixes cacheable)
        self.assertEqual(helpers.qg_only_questions(q), out)

    def test_qg_only_questions_returns_the_original_when_nothing_to_filter(self):
        q = Path(tempfile.mkdtemp(prefix="qg.")) / "questions-quality.md"
        q.write_text("Q01|QG|names kept\n", encoding="utf-8")
        self.assertEqual(helpers.qg_only_questions(q), str(q))

    def test_qq_only_questions_keeps_qq_and_drops_qg(self):
        q = Path(tempfile.mkdtemp(prefix="qq.")) / "questions-quality.md"
        q.write_text("Q01|QG|names kept\nQ10|QQ|register kept\nQ02|QG|numbers kept\n",
                     encoding="utf-8")
        out = helpers.qq_only_questions(q)
        self.assertNotEqual(out, str(q))
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn("Q10|QQ|register kept", text)
        self.assertNotIn("|QG|", text)
        self.assertEqual(text.count("\n"), 1)

    def test_duplicate_labels_agree_distinguishes_echo_from_revision(self):
        d = Path(tempfile.mkdtemp(prefix="dupl."))
        echo = d / "echo.md"
        echo.write_text("Q01|Yes|ok\nQ02|No|missing word\nQ01|Yes|repeat not permitted\n",
                        encoding="utf-8")
        self.assertEqual(helpers._duplicate_labels_agree(echo), (True, True))
        rev = d / "rev.md"
        rev.write_text("Q01|Yes|ok\nQ01|No|the line is omitted\n", encoding="utf-8")
        self.assertEqual(helpers._duplicate_labels_agree(rev), (True, False))
        clean = d / "clean.md"
        clean.write_text("Q01|Yes|ok\nQ02|No|missing word\n", encoding="utf-8")
        self.assertEqual(helpers._duplicate_labels_agree(clean), (False, True))


if __name__ == "__main__":
    unittest.main()
