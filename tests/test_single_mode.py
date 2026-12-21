"""Single-model mode (LT_SINGLE=1): the waived roster path and the hard boundaries.

The waiver is opt-in, loud, and must never be able to certify or publish:
  * the local-model roster resolves only with the env var set;
  * validation guards still fire (missing producer, malformed entry);
  * the banner renders in exactly one form;
  * dep stamps record the mode so a later real run sees the roster change;
  * publish refuses, calib cannot certify, rank proceeds with the banner.
"""
import io
import contextlib
import os
import pathlib
import unittest

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import roster as roster_mod
from literary_translation import deps


def local_model_env(single_mode=False):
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


def resolve(env):
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        r = roster_mod.resolve_roster(env)
    return r, stderr.getvalue()


class TestRosterWaiver(unittest.TestCase):
    def test_local_model_panel_resolves_in_single_mode(self):
        r, _ = resolve(local_model_env(single_mode=True))
        self.assertTrue(r.single_mode)
        self.assertEqual(r.producers, ["example_model"])

    def test_local_model_panel_refused_without_single_mode(self):
        with self.assertRaises(SystemExit) as ctx:
            resolve(local_model_env(single_mode=False))
        self.assertEqual(ctx.exception.code, 1)

    def test_waiver_is_loud(self):
        _, err = resolve(local_model_env(single_mode=True))
        self.assertIn("[SINGLE MODE] waived:", err)

    def test_validation_guards_still_fire_in_single_mode(self):
        # An empty model in an entry is a validation failure, not an independence
        # failure: it must refuse in single-model mode just as it does outside it.
        env = local_model_env(single_mode=True)
        env["PRODUCERS"] = "x:"
        with self.assertRaises(SystemExit):
            resolve(env)

    def test_malformed_entry_still_refused_in_single_mode(self):
        env = local_model_env(single_mode=True)
        env["PRODUCERS"] = "not-a-model-id"
        with self.assertRaises(SystemExit):
            resolve(env)

    def test_mode_is_stringy_and_recognised(self):
        for v in ("1", "true", "yes", "on", "TRUE", "On"):
            env = local_model_env(single_mode=True)
            env["LT_SINGLE"] = v
            r, _ = resolve(env)
            self.assertTrue(r.single_mode, f"value {v!r} not recognised as single-model mode")
        env = local_model_env(single_mode=True)
        env["LT_SINGLE"] = "0"
        with self.assertRaises(SystemExit):
            resolve(env)


class TestBanner(unittest.TestCase):
    def test_banner_present_in_single_mode(self):
        r, _ = resolve(local_model_env(single_mode=True))
        self.assertEqual(roster_mod.single_mode_banner(r),
                         "[SINGLE MODE - LT_SINGLE=1 profile=lean: one voice; neutral savings only; "
                         "not a certification; publish is refused]")

    def test_full_profile_keeps_the_old_banner(self):
        env = local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        r, _ = resolve(env)
        self.assertEqual(roster_mod.single_mode_banner(r),
                         "[SINGLE MODE - LT_SINGLE=1: one voice; not a certification; publish is refused]")

    def test_banner_empty_otherwise(self):
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
            "CRITICS": "example/charlie-flash",
        }
        r, _ = resolve(env)
        self.assertFalse(r.single_mode)
        self.assertEqual(roster_mod.single_mode_banner(r), "")


class TestProfileSelection(unittest.TestCase):
    def test_default_is_lean_in_single_mode(self):
        r, _ = resolve(local_model_env(single_mode=True))
        self.assertEqual(r.single_profile, "lean")

    def test_default_is_full_outside_single_mode(self):
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
            "CRITICS": "example/charlie-flash",
        }
        r, _ = resolve(env)
        self.assertEqual(r.single_profile, "full")

    def test_explicit_full_in_single_mode(self):
        env = local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        r, _ = resolve(env)
        self.assertEqual(r.single_profile, "full")

    def test_invalid_profile_exits_2(self):
        env = local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "safe"
        with self.assertRaises(SystemExit) as ctx:
            resolve(env)
        self.assertEqual(ctx.exception.code, 2)

    def test_lean_without_single_mode_exits_2(self):
        env = local_model_env(single_mode=False)
        env["LT_SINGLE_PROFILE"] = "lean"
        with self.assertRaises(SystemExit) as ctx:
            resolve(env)
        self.assertEqual(ctx.exception.code, 2)

    def test_full_without_single_mode_is_allowed(self):
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
            "CRITICS": "example/charlie-flash",
            "LT_SINGLE_PROFILE": "full",
        }
        r, _ = resolve(env)
        self.assertFalse(r.single_mode)
        self.assertEqual(r.single_profile, "full")


class TestLeanRefusals(unittest.TestCase):
    """Lean refuses the opt-in savings that can weaken a check, and only those."""

    def _lean(self, **extra):
        env = local_model_env(single_mode=True)
        env.update(extra)
        return env

    def _refused(self, env):
        with self.assertRaises(SystemExit) as ctx:
            resolve(env)
        self.assertEqual(ctx.exception.code, 2)

    def test_qa_effort_below_medium_refused(self):
        for level in ("none", "minimal", "low"):
            self._refused(self._lean(LT_QA_REASONING_EFFORT=level))

    def test_measured_safe_qa_effort_allowed(self):
        # medium is the measured-safe floor: direct-POST it reproduced every
        # approved verdict, while minimal/low missed a real drift catch.
        for level in ("medium", "high", "xhigh", "max"):
            r, _ = resolve(self._lean(LT_QA_REASONING_EFFORT=level))
            self.assertEqual(r.single_profile, "lean")

    def test_fewer_than_four_mutants_refused(self):
        self._refused(self._lean(MUTANTS_MAX="3"))

    def test_four_mutants_allowed(self):
        r, _ = resolve(self._lean(MUTANTS_MAX="4"))
        self.assertEqual(r.single_profile, "lean")

    def test_malformed_mutants_refused(self):
        self._refused(self._lean(MUTANTS_MAX="lots"))

    def test_rank_budget_below_default_refused(self):
        self._refused(self._lean(RANK_MAX_CALLS="399"))

    def test_rank_budget_at_default_allowed(self):
        r, _ = resolve(self._lean(RANK_MAX_CALLS="400"))
        self.assertEqual(r.single_profile, "lean")

    def test_malformed_rank_budget_refused(self):
        self._refused(self._lean(RANK_MAX_CALLS=""))

    def test_no_contested_repair_refused(self):
        self._refused(self._lean(REPAIR_CONTESTED="0"))

    def test_contested_repair_allowed(self):
        r, _ = resolve(self._lean(REPAIR_CONTESTED="1"))
        self.assertEqual(r.single_profile, "lean")

    def test_full_profile_allows_the_same_knobs(self):
        env = self._lean(LT_SINGLE_PROFILE="full",
                         LT_QA_REASONING_EFFORT="minimal",
                         MUTANTS_MAX="2",
                         RANK_MAX_CALLS="10",
                         REPAIR_CONTESTED="0")
        r, _ = resolve(env)
        self.assertEqual(r.single_profile, "full")


class TestApplyProfileEnv(unittest.TestCase):
    """Lean is a whole-run contract, so the CLI sets SKIP_BASELINES once."""

    def _with_env(self, profile):
        saved = os.environ.get("SKIP_BASELINES")
        os.environ.pop("SKIP_BASELINES", None)
        try:
            env = local_model_env(single_mode=True)
            if profile is not None:
                env["LT_SINGLE_PROFILE"] = profile
            r, _ = resolve(env)
            roster_mod.apply_profile_env(r)
            return os.environ.get("SKIP_BASELINES")
        finally:
            if saved is None:
                os.environ.pop("SKIP_BASELINES", None)
            else:
                os.environ["SKIP_BASELINES"] = saved

    def test_lean_sets_skip_baselines(self):
        self.assertEqual(self._with_env(None), "1")
        self.assertEqual(self._with_env("lean"), "1")

    def test_full_leaves_skip_baselines_unset(self):
        self.assertIsNone(self._with_env("full"))


class TestDepStampRecordsMode(unittest.TestCase):
    def _ctx_for(self, env):
        import tempfile
        from literary_translation import context as context_mod

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        t = pathlib.Path(td.name)
        r, _ = resolve(env)
        slug = "test-single-model"
        ctx = context_mod.Context(root=t, textslug=slug, roster=r,
                                  roster_pinned=None, t=t / "texts" / slug)
        (t / "texts" / slug / ".deps").mkdir(parents=True)
        return ctx

    def _text(self, env, name=""):
        ctx = self._ctx_for(env)
        f = deps.engine_roster(ctx, name)
        return pathlib.Path(f).read_text(encoding="utf-8"), ctx

    def test_engines_roster_writes_single_mode_and_lean_lines(self):
        text, _ = self._text(local_model_env(single_mode=True))
        self.assertIn("single_mode=1", text)
        self.assertIn("single_profile=lean", text)

    def test_full_profile_records_no_profile_line(self):
        env = local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        text, _ = self._text(env)
        self.assertIn("single_mode=1", text)
        self.assertNotIn("single_profile=", text)

    def test_profile_swap_changes_the_roster_identity(self):
        lean, _ = self._text(local_model_env(single_mode=True))
        env = local_model_env(single_mode=True)
        env["LT_SINGLE_PROFILE"] = "full"
        full, _ = self._text(env)
        self.assertNotEqual(lean, full)
        self.assertIn("single_profile=lean", lean)
        self.assertNotIn("single_profile=", full)

    def test_profile_line_survives_the_phase_filter(self):
        ctx = self._ctx_for(local_model_env(single_mode=True))
        lines = dict(deps.roster_lines(ctx, "gate"))
        self.assertEqual(lines.get("single_profile"), "lean")

    def test_engines_roster_omits_mode_when_not_local(self):
        text, _ = self._text({
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
            "CRITICS": "example/charlie-flash",
        })
        self.assertNotIn("single_mode=1", text)
        self.assertNotIn("single_profile=", text)



class TestJudgeFallbackRoster(unittest.TestCase):
    """JUDGE_FALLBACK_MODEL is an optional independent substitute used only on
    provider content-filter refusal; it never joins the three-judge panel."""

    def _env(self, fallback):
        env = {
            "PRODUCERS": "example/alpha-flash",
            "JUDGES": "example/golf-flash example/delta-flash example/echo-flash",
            "CRITICS": "example/charlie-flash",
        }
        if fallback is not None:
            env["JUDGE_FALLBACK_MODEL"] = fallback
        return env

    def test_valid_fallback_resolves_outside_the_panel(self):
        r, _ = resolve(self._env("example/foxtrot-flash"))
        self.assertEqual(r.judge_fallback, "example/foxtrot-flash")
        self.assertEqual(r.judges, ["golf_flash", "delta_flash", "echo_flash"])

    def test_fallback_same_model_as_a_judge_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("example/golf-flash"))
        self.assertEqual(cm.exception.code, 1)

    def test_fallback_same_family_as_a_judge_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("example/golf-other"))
        self.assertEqual(cm.exception.code, 1)

    def test_fallback_same_family_as_producer_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("example/alpha-other"))
        self.assertEqual(cm.exception.code, 1)

    def test_fallback_same_family_as_critic_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("example/charlie-other"))
        self.assertEqual(cm.exception.code, 1)

    def test_fallback_same_family_as_shadow_is_refused(self):
        env = self._env("example/foxtrot-flash")
        env["SHADOW_MODEL"] = "example/foxtrot-other"
        with self.assertRaises(SystemExit) as cm:
            resolve(env)
        self.assertEqual(cm.exception.code, 1)

    def test_fallback_must_be_a_model_id(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("foxtrot-flash"))
        self.assertEqual(cm.exception.code, 2)

    def test_fallback_must_be_a_single_model_id(self):
        with self.assertRaises(SystemExit) as cm:
            resolve(self._env("example/foxtrot-flash example/extra-flash"))
        self.assertEqual(cm.exception.code, 2)

    def test_fallback_key_is_in_the_env_allowlist(self):
        from literary_translation import envload
        self.assertIn("JUDGE_FALLBACK_MODEL", envload.ENV_ALLOWLIST)


class TestSourceContracts(unittest.TestCase):
    """The single-model boundaries, asserted against the real sources."""

    REPO = pathlib.Path(__file__).resolve().parent.parent

    def pkg(self, rel):
        return (self.REPO / rel).read_text(encoding="utf-8")

    def test_publish_refuses_unconditionally_in_single_mode(self):
        src = self.pkg("literary_translation/phases/finalise.py")
        publish = src.split("def publish", 1)[1].split("\n@register", 1)[0]
        self.assertIn("single_mode", publish, "publish must check the single-model mode")
        self.assertIn("publish refused:", publish)
        self.assertIn("raise SystemExit(2)", publish)

    def test_calib_cannot_certify_in_single_mode(self):
        src = self.pkg("literary_translation/phases/produce.py")
        calib = src.split('@register("calib")', 1)[1].split('@register', 1)[0]
        self.assertIn("not a certification", calib)
        guard = calib.index("if ctx.roster.single_mode:")
        return_zero = calib.index("return 0", guard)
        certifying = calib.index('checks.run_scores("calib"')
        self.assertLess(return_zero, certifying,
                        "calib must return before the certifying check in single-model mode")

    def test_rank_skips_calibration_gate_in_single_mode(self):
        src = self.pkg("literary_translation/phases/pick.py")
        rank = src.split('@register("rank")', 1)[1].split('\n@register', 1)[0]
        self.assertIn("single_mode", rank)
        self.assertIn("NOT A CERTIFICATION", rank)
        self.assertIn("not ctx.roster.single_mode", rank,
                      "the certifying calib check must be gated off in single-model mode")

    def test_cli_prints_banner(self):
        src = self.pkg("literary_translation/cli.py")
        self.assertIn("single_mode_banner", src)

    def test_cli_applies_the_profile_env(self):
        # Lean's SKIP_BASELINES contract is whole-run: the CLI must apply it
        # after roster resolution, not leave it to rank.
        src = self.pkg("literary_translation/cli.py")
        self.assertIn("apply_profile_env", src)

    def test_deps_records_mode(self):
        src = self.pkg("literary_translation/deps.py")
        self.assertIn("single_mode", src)
        self.assertIn('("single_mode", "1")', src)

    def test_dependent_phases_waive_in_single_mode(self):
        # shadow + read: the two phases whose independence guards are not in
        # the roster resolver itself.
        after = self.pkg("literary_translation/phases/after.py")
        self.assertIn("[SINGLE MODE] waived: SHADOW_MODEL", after)
        self.assertIn("[SINGLE MODE] waived: ALT_MODEL", after)
        self.assertIn("[SINGLE MODE] waived: READ_PROBE", after)
        produce = self.pkg("literary_translation/phases/produce.py")
        self.assertIn("[SINGLE MODE] waived: FACTQA_MODEL", produce)
        helpers = self.pkg("literary_translation/helpers.py")
        self.assertIn("[SINGLE MODE] waived: FACTQA_AGREE_MODEL", helpers)

if __name__ == "__main__":
    unittest.main()
