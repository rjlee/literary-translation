"""Behavioral single-model tests — real code paths, no model calls.

The source-contract tests in test_single_mode.py pin the shape of the guards;
these pin them executing: the publish refusal fires before any approval or
stamp check (and writes nothing), and a dep stamp recorded in one mode is
invalidated by flipping to the other.
"""
import contextlib
import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import context as context_mod
from literary_translation import deps as deps_mod
from literary_translation import phases
finalise = phases.finalise
from literary_translation import roster as roster_mod


def _local_model_env(single_mode):
    env = {
        "PRODUCERS": "local/example-model",
        "JUDGES": "local/example-model",
        "CRITICS": "local/example-model",
        "UTILITY": "local/example-model",
        "FACTQA_MODEL": "local/example-model",
        "SHADOW_MODEL": "local/example-model",
    }
    if single_mode:
        env["LT_SINGLE"] = "1"
    return env


def _resolve(env):
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        return roster_mod.resolve_roster(env)


def _make_ctx(root, slug, roster):
    t = root / "texts" / slug
    return context_mod.Context(root=root, textslug=slug, roster=roster,
                               roster_pinned=None, t=t), t


class _Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _single_ctx(self, slug="runtime-single-model"):
        r = _resolve(_local_model_env(single_mode=True))
        ctx, t = _make_ctx(self.root, slug, r)
        (t / "05_pass2").mkdir(parents=True)
        return ctx, t


class TestPublishRefusal(_Fixture):
    def test_publish_refuses_with_rc2_before_any_approval_or_stamp_check(self):
        # Seed a polished text that IS approved and IS stamped: the refusal is
        # unconditional, so it must still fire (rc 2) and write nothing.
        ctx, t = self._single_ctx()
        art = t / "05_pass2" / "ds-A-P.md"
        art.write_text("polished candidate text\n", encoding="utf-8")
        h = hashlib.sha256(art.read_bytes()).hexdigest()
        (t / "APPROVALS.tsv").write_text(
            f"05_pass2/ds-A-P.md\t{h}\t2026-12-03T00:00:00Z\t\n", encoding="utf-8")
        (t / ".deps").mkdir(exist_ok=True)
        (t / ".deps" / "polish.json").write_text("{}", encoding="utf-8")

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as cm:
                finalise.publish(ctx, ["ds-A"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("publish refused", stderr.getvalue())

        # No publish artifacts: no target, no unpolished unpublished text, no audit.md.
        self.assertFalse((t / "09_final" / "target.md").exists())
        self.assertFalse((t / "09_final" / "target-unpolished.md").exists())
        self.assertFalse((t / "09_final" / "audit.md").exists())

    def test_publish_refuses_even_with_no_args(self):
        ctx, _ = self._single_ctx()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as cm:
                finalise.publish(ctx, [])
        self.assertEqual(cm.exception.code, 2)


class TestDepStampModeFlip(_Fixture):
    def test_stamp_recorded_in_one_mode_is_invalidated_by_the_flip(self):
        slug = "mode-flip"
        root, t = self.root, None
        r = _resolve(_local_model_env(single_mode=True))
        ctx, t = _make_ctx(root, slug, r)
        (t / "06_qa").mkdir(parents=True)
        inp = t / "06_qa" / "questions-quality.md"
        inp.write_text("QG: question text\n", encoding="utf-8")

        # Record a polish stamp under the single-model roster.
        (t / ".deps").mkdir(exist_ok=True)
        deps_mod.dep_record_required(ctx, "polish", str(inp))
        engines = (t / ".deps" / "engines-polish.txt").read_text(encoding="utf-8")
        self.assertIn("single_mode=1", engines)

        # Flip the roster to non-single-model mode (same slots, no mode line): the stamp
        # must be viewed as stale, exactly as a model swap would be.
        r.single_mode = False
        flip_ctx, _ = _make_ctx(root, slug, r)
        self.assertTrue(deps_mod.dep_stale(flip_ctx, "polish", str(inp)),
                        "mode flip must invalidate the recorded stamp")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(deps_mod.dep_guard(flip_ctx, "polish", "polish", str(inp)), 1)
        self.assertIn("STALE", stderr.getvalue())

        # And the flip back restores it: back to the recorded identity, no drift.
        r.single_mode = True
        flip_ctx, _ = _make_ctx(root, slug, r)
        self.assertFalse(deps_mod.dep_stale(flip_ctx, "polish", str(inp)))


class TestShadowWaiverInLocalMode(_Fixture):
    """The shadow's independence guards are waived (not refused) in single-model mode.

    A shadow model that shares the producer family is waived — loudly — so a
    one-voice panel can run the shadow path; without LT_SINGLE=1 the same
    roster is refused by the resolver itself. The phase then proceeds to the
    reuse path (no model call) and reports the missing questions, proving the
    waiver fired and the phase is not stuck at the guard.
    """

    def _shadow_fixture(self, slug, env):
        r = _resolve(env)
        ctx, t = _make_ctx(self.root, slug, r)
        (t / "00_source").mkdir(parents=True)
        (t / "00_source" / "source.txt").write_text("Source text.\n", encoding="utf-8")
        (t / "02_brief").mkdir(parents=True)
        (t / "02_brief" / "brief.md").write_text("brief\n", encoding="utf-8")
        (t / "08_shadow").mkdir(parents=True)
        (t / "08_shadow" / "independent.md").write_text("shadow text\n", encoding="utf-8")
        (t / "08_shadow" / "model.txt").write_text(
            env["SHADOW_MODEL"] + "\n", encoding="utf-8")
        return ctx, t

    def test_conflicted_shadow_is_waived_not_refused(self):
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash",
            "CRITICS": "example/charlie-flash",
            "SHADOW_MODEL": "example/alpha-flash",
            "LT_SINGLE": "1",
        }
        ctx, t = self._shadow_fixture("shadow-waive", env)
        stderr = io.StringIO()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(stderr):
            rc = phases.after.shadow(ctx, [])
        self.assertEqual(rc, 0, stderr.getvalue() + out.getvalue())
        self.assertIn("waived: SHADOW_MODEL", stderr.getvalue())
        self.assertIn("reusing", out.getvalue())

    def test_same_conflicted_shadow_refused_without_single_mode(self):
        # Without LT_SINGLE the roster resolver refuses the conflicted
        # SHADOW_MODEL itself; the phase never sees a roster it would waive.
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash",
            "CRITICS": "example/charlie-flash",
            "SHADOW_MODEL": "example/alpha-flash",
        }
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                roster_mod.resolve_roster(env)
        self.assertIn("shadow", stderr.getvalue())


class TestEnvLocalModelFile(unittest.TestCase):
    def test_tracked_env_file_parses_and_carries_the_expected_keys(self):
        from literary_translation import envload
        from literary_translation.envload import ENV_ALLOWLIST

        f = REPO / ".env.local-model"
        self.assertTrue(f.is_file(), ".env.local-model is tracked and expected to parse")
        saved = {k: os.environ.get(k) for k in ENV_ALLOWLIST}
        try:
            # A clean slate: a stale env entry would make the file value look
            # ignored; the file must supply every key the roster test assumes.
            for k in ENV_ALLOWLIST:
                os.environ.pop(k, None)
            with contextlib.redirect_stderr(io.StringIO()):
                loaded = envload.load_env_file(f)
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
                else:
                    os.environ.pop(k, None)

        self.assertIsNotNone(loaded)
        expected = {
            "PRODUCERS": "local/example-model",
            "JUDGES": "local/example-model",
            "CRITICS": "local/example-model",
            "UTILITY": "local/example-model",
            "FACTQA_MODEL": "local/example-model",
            "SHADOW_MODEL": "local/example-model",
        }
        for k, v in expected.items():
            self.assertEqual(loaded.get(k), v, f"{k} missing or wrong in .env.local-model")
        # CRITIC_RUNS=1: one critic run, not the default two.
        self.assertEqual(loaded.get("CRITIC_RUNS"), "1")
        # Every key in the file is in the allowlist (an unknown key would be
        # silently ignored and the roster would read the code defaults instead).
        for raw in f.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            key = raw.split("=", 1)[0].strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            self.assertIn(key, ENV_ALLOWLIST, f"unknown key {key!r} in .env.local-model")


class TestRunlogModeMarker(_Fixture):
    """A single-model run leaves a durable marker in RUNLOG.tsv."""

    def test_lean_single_mode_appends_mode_and_profile_columns(self):
        from literary_translation import runlog
        ctx, _ = self._single_ctx("runlog-mode")
        runlog.append_row(ctx, "local/example-model", "ping",
                          "texts/runlog-mode/00_health/ping.md", "42", "0.001")
        line = (self.root / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[-1]
        cols = line.split("\t")
        self.assertIn("single_mode=1", cols)
        self.assertEqual(cols[-1], "profile=lean", cols)
        self.assertEqual(cols[2], "ping")

    def test_full_profile_row_keeps_todays_mode_column(self):
        from literary_translation import runlog
        env = _local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        r = _resolve(env)
        ctx, _ = _make_ctx(self.root, "runlog-mode-full", r)
        runlog.append_row(ctx, "local/example-model", "ping",
                          "texts/runlog-mode-full/00_health/ping.md", "42", "0.001")
        line = (self.root / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[-1]
        cols = line.split("\t")
        self.assertEqual(cols[-1], "single_mode=1", cols)
        self.assertFalse(any(c == "profile=lean" for c in cols))

    def test_non_local_row_has_no_mode_column(self):
        from literary_translation import runlog
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash",
            "CRITICS": "example/charlie-flash",
        }
        with contextlib.redirect_stderr(io.StringIO()):
            r = roster_mod.resolve_roster(env)
        ctx, t = _make_ctx(self.root, "runlog-normal", r)
        runlog.append_row(ctx, "example/golf-flash", "ping",
                          "texts/runlog-normal/00_health/ping.md", "42", "0.001")
        line = (self.root / "RUNLOG.tsv").read_text(encoding="utf-8").splitlines()[-1]
        cols = line.split("\t")
        self.assertEqual(len(cols), 6, cols)
        self.assertFalse(any(c == "single_mode=1" for c in cols))


class TestProduceSkipsBaselineUnderLean(_Fixture):
    """produce spends no call on the reference-only -Z under lean; full does."""

    def _produce(self, profile):
        from unittest import mock

        from literary_translation import approvals
        from literary_translation.phases import authoring_extra

        env = _local_model_env(single_mode=True)
        if profile is not None:
            env["LT_SINGLE_PROFILE"] = profile
        r = _resolve(env)
        slug = f"produce-{profile or 'default'}"
        ctx, t = _make_ctx(self.root, slug, r)
        (t / "00_source").mkdir(parents=True, exist_ok=True)
        (t / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (t / "02_brief").mkdir(parents=True, exist_ok=True)
        (t / "02_brief" / "brief.md").write_text("brief\n", encoding="utf-8")
        (t / "03_glossary").mkdir(parents=True, exist_ok=True)
        (t / "03_glossary" / "binding.md").write_text("binding\n", encoding="utf-8")
        calls = []

        def fake_model_call(_ctx, model, prompt, outfile, *attachments, **kw):
            calls.append(prompt)
            Path(outfile).parent.mkdir(parents=True, exist_ok=True)
            Path(outfile).write_text("x\n", encoding="utf-8")
            return 0

        out = io.StringIO()
        with mock.patch.object(approvals, "require_approved", lambda *a, **k: None), \
             mock.patch.object(authoring_extra.helpers, "model_call", fake_model_call), \
             contextlib.redirect_stdout(out):
            authoring_extra.produce(ctx, [])
        return calls, out.getvalue()

    def test_lean_produces_no_zs(self):
        calls, text = self._produce(None)  # lean is the single-mode default
        self.assertEqual(calls, ["pass1", "passtwo", "passtwo"])
        self.assertIn("zero-shot baseline skipped (lean)", text)

    def test_explicit_lean_produces_no_zs(self):
        calls, _ = self._produce("lean")
        self.assertNotIn("baseline", calls)

    def test_full_still_produces_the_zs(self):
        calls, text = self._produce("full")
        self.assertEqual(calls, ["pass1", "passtwo", "passtwo", "baseline"])
        self.assertIn("zero-shot baselines x1", text)


class TestProduceReusesCanaryParts(_Fixture):
    """Produce reuses the stamped draft and A that canary already bought."""

    def test_stamped_draft_and_a_are_not_rebought(self):
        from unittest import mock

        from literary_translation import approvals
        from literary_translation.phases import authoring_extra

        env = _local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        r = _resolve(env)
        ctx, t = _make_ctx(self.root, "produce-reuse", r)
        (t / "00_source").mkdir(parents=True)
        (t / "00_source" / "source.txt").write_text("Source.\n", encoding="utf-8")
        (t / "02_brief").mkdir(parents=True)
        (t / "02_brief" / "brief.md").write_text("brief\n", encoding="utf-8")
        (t / "03_glossary").mkdir(parents=True)
        (t / "03_glossary" / "binding.md").write_text("binding\n", encoding="utf-8")
        prompts = self.root / "prompts"
        prompts.mkdir()
        for name in ("pass1.md", "passtwo.md", "baseline.md"):
            (prompts / name).write_text(name + "\n", encoding="utf-8")
        eng = r.producers[0]

        def fake_call_run(_ctx, _model, _prompt, outfile, *att, **kw):
            Path(outfile).parent.mkdir(parents=True, exist_ok=True)
            Path(outfile).write_text("canary part\n", encoding="utf-8")

        with mock.patch.object(approvals, "require_approved", lambda *a, **k: None), \
             mock.patch.object(authoring_extra.call, "run", fake_call_run), \
             contextlib.redirect_stdout(io.StringIO()):
            authoring_extra.pass1(ctx, [eng])
            authoring_extra.pass2(ctx, [eng, "A"])

        calls = []

        def fake_model_call(_ctx, _model, prompt, outfile, *att, **kw):
            calls.append(prompt)
            Path(outfile).parent.mkdir(parents=True, exist_ok=True)
            Path(outfile).write_text("produced\n", encoding="utf-8")
            return 0

        out = io.StringIO()
        with mock.patch.object(approvals, "require_approved", lambda *a, **k: None), \
             mock.patch.object(authoring_extra.helpers, "model_call", fake_model_call), \
             contextlib.redirect_stdout(out):
            authoring_extra.produce(ctx, [])
        self.assertEqual(calls, ["passtwo", "baseline"], out.getvalue())
        self.assertIn("reusing current draft", out.getvalue())
        self.assertIn("reusing current candidate", out.getvalue())
        self.assertEqual((t / "04_pass1" / f"draft-{eng}.md").read_text(encoding="utf-8"),
                         "canary part\n")
        self.assertEqual((t / "05_pass2" / f"{eng}-A.md").read_text(encoding="utf-8"),
                         "canary part\n")

        calls.clear()
        with mock.patch.object(approvals, "require_approved", lambda *a, **k: None), \
             mock.patch.object(authoring_extra.helpers, "model_call", fake_model_call), \
             contextlib.redirect_stdout(io.StringIO()):
            authoring_extra.produce(ctx, ["--force"])
        self.assertEqual(calls, ["pass1", "passtwo", "passtwo", "baseline"],
                         "--force must re-sample every part")


class TestWindowsSeparators(unittest.TestCase):
    """Stamp bookkeeping must work when paths carry backslashes.

    The roster-key pattern was POSIX-only, so on Windows no roster entry ever
    matched: a model swap (or a single-mode flip) silently failed to invalidate
    the stamp. These assert the parsing directly, which fails on any platform
    if the pattern regresses to forward slashes only.
    """

    def test_roster_key_with_backslashes_is_recognised(self):
        key = "C:\\run\\texts\\t1\\.deps\\engines-polish.txt"
        self.assertEqual(deps_mod._roster_name_from_key(key), "polish")

    def test_roster_key_with_mixed_separators_is_recognised(self):
        key = "C:\\run/texts/t1/.deps/engines.txt"
        self.assertEqual(deps_mod._roster_name_from_key(key), "")

    def test_roster_key_on_posix_is_unchanged(self):
        key = "/run/texts/t1/.deps/engines-rank.txt"
        self.assertEqual(deps_mod._roster_name_from_key(key), "rank")

    def test_a_plain_input_path_is_not_a_roster_key(self):
        self.assertIsNone(deps_mod._roster_name_from_key(
            "C:\\run\\texts\\t1\\06_qa\\questions-quality.md"))


class TestRosterFileHashInvariant(unittest.TestCase):
    """The roster file's bytes must hash to roster_sha().

    roster_sha() hashes LF text; engine_roster() writes the file. In text mode
    Windows translates LF to CRLF, so the on-disk hash never equalled
    roster_sha() and every stamp reported "judged under a different roster" —
    which is what kept the Windows orchestration tests red. This asserts the
    invariant directly, so it also holds on a future platform.
    """

    def test_written_roster_hashes_as_the_live_roster(self):
        root = Path(tempfile.mkdtemp())
        r = _resolve(_local_model_env(single_mode=True))
        ctx, t = _make_ctx(root, "roster-hash", r)
        path = deps_mod.engine_roster(ctx, "polish")
        on_disk = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.assertEqual(on_disk, deps_mod.roster_sha(ctx, "polish"))
        self.assertNotIn(b"\r\n", Path(path).read_bytes())


class TestCandFreshRosterRequirement(unittest.TestCase):
    """A caller-supplied roster path must still be recorded in the stamp.

    cand_fresh() exempts the roster entry from the per-path hash check because
    the recorded-keys loop already verified it against roster_sha(). Once stamp
    keys were canonicalised, the exemption briefly skipped the *membership*
    check too, so a stamp with no roster entry read as fresh. Pin both halves.
    """

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        r = _resolve(_local_model_env(single_mode=True))
        self.ctx, self.t = _make_ctx(self.root, "cand-fresh", r)
        (self.t / "05_pass2").mkdir(parents=True, exist_ok=True)
        self.cand = self.t / "05_pass2" / "ds-A.md"
        self.cand.write_text("candidate\n", encoding="utf-8")
        self.stamp = self.t / ".deps" / "gate-ds-A.json"

    def _record(self, *paths):
        deps_mod.cand_stamp(self.ctx, str(self.stamp), *paths)

    def test_a_recorded_roster_entry_is_fresh(self):
        roster = self.t / ".deps" / "engines-gate.txt"
        deps_mod.engine_roster(self.ctx, "gate")
        self._record(self.cand, roster)
        self.assertTrue(deps_mod.cand_fresh(self.ctx, str(self.stamp),
                                            str(roster)))

    def test_an_unrecorded_roster_path_is_not_fresh(self):
        roster = self.t / ".deps" / "engines-gate.txt"
        deps_mod.engine_roster(self.ctx, "gate")
        self._record(self.cand)
        self.assertFalse(deps_mod.cand_fresh(self.ctx, str(self.stamp),
                                             str(roster)))


if __name__ == "__main__":
    unittest.main()
