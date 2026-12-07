"""Behavioral CLI tests (literary_translation/cli.py) — read-only invocations only.

These never run a pipeline phase or a model call. `health` is excluded on
purpose: it pings every engine (real model calls), so it is never invoked here.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "literary_translation", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(REPO), timeout=60,
    )


class TestVersionAndHelp(unittest.TestCase):
    def test_version_prints_and_exits_zero(self):
        proc = run_cli("--version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(proc.stdout, r"^literary-translation \d+\.\d+\.\d+")

    def test_version_long_flag_and_short_flag(self):
        self.assertEqual(run_cli("-V").returncode, 0)

    def test_help_prints_usage_and_exits_zero(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Usage: literary-translation <text> <phase>", proc.stdout)
        self.assertIn("Phases (see README", proc.stdout)

    def test_help_short_flag(self):
        self.assertEqual(run_cli("-h").returncode, 0)

    def test_usage_renders_real_engines_not_shell_literals(self):
        # The shell's usage heredoc printed literal ${ENGINES[*]} and ${ROLE_JUDGES[*]}.
        proc = run_cli("--help")
        self.assertNotIn("${ENGINES[*]}", proc.stdout)
        self.assertNotIn("${ROLE_JUDGES[*]}", proc.stdout)
        self.assertNotIn("$(for j in", proc.stdout)

    def test_usage_phase_list_lists_every_registered_phase(self):
        # W2: the phase-list section is generated from the phase manifest — the
        # hand-written heredoc drifted (invent listed twice, ucp/qlist merged,
        # brief/foreword missing, review/after/finalise rows merged). Every
        # registered phase must appear exactly once in the usage text.
        sys.path.insert(0, str(REPO))
        from literary_translation.phases.manifest import PHASES
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for p in PHASES:
            self.assertRegex(proc.stdout, rf"(^|\s){p.name}(\s|$|\()",
                             f"{p.name} missing from usage text")
        invent_rows = [ln for ln in proc.stdout.splitlines() if ln.lstrip().startswith("invent")]
        self.assertEqual(len(invent_rows), 1, f"expected exactly one invent row, got {invent_rows!r}")


class TestArgumentErrors(unittest.TestCase):
    def test_empty_argv_prints_usage_and_refuses(self):
        proc = run_cli()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("Usage: literary-translation", proc.stdout)

    def test_call_subcommand_requires_three_args(self):
        proc = run_cli("call")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("call: <model> <prompt> <out>", proc.stderr)

    def test_missing_text_directory_is_named(self):
        proc = run_cli("no-such-text-slug", "gate")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("missing text directory", proc.stderr)
        self.assertIn("no-such-text-slug", proc.stderr)

    def test_invalid_slug_is_rejected(self):
        proc = run_cli("../evil", "gate")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("invalid text slug", proc.stderr)



class TestBrokenRosterStillPrintsUsage(unittest.TestCase):
    """High #1: a broken roster must never keep usage unprintable.

    The roster error prints to stderr; the usage text still prints on stdout
    and the process exits with the error's own rc.
    """

    def _run(self, *args, broken_env):
        env = dict(os.environ)
        env.update(broken_env)
        return subprocess.run(
            [sys.executable, "-m", "literary_translation", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(REPO), timeout=60, env=env)

    def test_help_prints_usage_and_exits_zero_with_broken_roster(self):
        proc = self._run("--help", broken_env={"PRODUCERS": "bogus-entry"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Usage: literary-translation <text> <phase>", proc.stdout)
        self.assertIn("Phases (see README", proc.stdout)
        self.assertIn("role entry 'bogus-entry'", proc.stderr)

    def test_empty_argv_prints_usage_and_exits_one_with_broken_roster(self):
        proc = self._run(broken_env={"PRODUCERS": "bogus-entry"})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("Usage: literary-translation <text> <phase>", proc.stdout)

    def test_unknown_phase_prints_usage_and_exits_two_with_broken_roster(self):
        # The roster error (exit 2) wins over the phase dispatch, but usage
        # is still printed (the roster error is not the whole story).
        proc = self._run("some-slug", "no-such-phase",
                         broken_env={"PRODUCERS": "bogus-entry"})
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("Usage: literary-translation <text> <phase>", proc.stdout)
        self.assertIn("(unresolved)", proc.stdout)
        self.assertIn("role entry 'bogus-entry'", proc.stderr)

if __name__ == "__main__":
    unittest.main()
