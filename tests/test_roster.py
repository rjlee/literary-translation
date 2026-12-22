"""CRITIC_RUNS validation (review finding F5): the knob takes a whole number
>= 0 - 0 keeps its documented meaning (no primary critic runs, CRITIC2 answers
alone) and anything else refuses loudly naming the knob, before any model call
can misread the configuration."""
import contextlib
import io
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import roster as roster_mod


def base_env(**over):
    env = {
        "PRODUCERS": "example/alpha-flash",
        "JUDGES": "example/golf-flash example/delta-flash",
        "CRITICS": "example/charlie-flash",
    }
    env.update(over)
    return env


class TestCriticRunsValidation(unittest.TestCase):
    def _resolve(self, env):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = roster_mod.resolve_roster(env)
        return r, err.getvalue()

    def test_default_is_one_run(self):
        r, _ = self._resolve(base_env())
        self.assertEqual(r.critique_runs, 1)

    def test_empty_value_keeps_the_default(self):
        r, _ = self._resolve(base_env(CRITIC_RUNS=""))
        self.assertEqual(r.critique_runs, 1)

    def test_zero_is_allowed_secondary_only(self):
        r, _ = self._resolve(base_env(CRITIC_RUNS="0"))
        self.assertEqual(r.critique_runs, 0)

    def test_two_runs_parse(self):
        r, _ = self._resolve(base_env(CRITIC_RUNS="2"))
        self.assertEqual(r.critique_runs, 2)

    def test_garbage_refuses_naming_the_knob(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            roster_mod.resolve_roster(base_env(CRITIC_RUNS="abc"))
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("CRITIC_RUNS", err.getvalue())

    def test_negative_refuses_naming_the_knob(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            roster_mod.resolve_roster(base_env(CRITIC_RUNS="-1"))
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("CRITIC_RUNS", err.getvalue())


if __name__ == "__main__":
    unittest.main()