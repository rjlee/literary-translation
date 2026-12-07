"""The shipped gateway scenario files must stay runnable.

`.env.opencode-go` and `.env.commandcode` ship in the repo as the two
ready-to-use panels. This pins them: both parse through the same env loader the
pipeline uses, carry the keys the roster expects, and resolve through the real
guard rail - a panel that refuses itself is a shipped file that never works.
No network: roster resolution is local.
"""
import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from literary_translation import envload, roster as roster_mod

REPO = Path(__file__).resolve().parent.parent


def load_scenario(path):
    """Parse a scenario file the way the pipeline does, from a clean env slate.

    load_env_file mutates os.environ; the test must (re)load each file with the
    allow-list keys absent first, and restore the real process env afterwards.
    """
    import os
    saved = {k: os.environ.get(k) for k in envload.ENV_ALLOWLIST}
    try:
        for k in envload.ENV_ALLOWLIST:
            os.environ.pop(k, None)
        with contextlib.redirect_stderr(io.StringIO()):
            return envload.load_env_file(path)
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)


class TestScenarioFiles(unittest.TestCase):
    def test_opencode_go_scenario_parses_and_resolves(self):
        loaded = load_scenario(REPO / ".env.opencode-go")
        self.assertIsNotNone(loaded)
        for key in ("PRODUCERS", "JUDGES", "CRITICS", "UTILITY", "FACTQA_MODEL", "SHADOW_MODEL"):
            self.assertTrue(loaded.get(key), f"missing {key} in .env.opencode-go")
            self.assertIn("opencode-go/", loaded[key], f"{key} is not an opencode-go id")
        for raw in (REPO / ".env.opencode-go").read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            key = raw.split("=", 1)[0].strip()
            self.assertIn(key, envload.ENV_ALLOWLIST, f"unknown key {key!r} in .env.opencode-go")
        with contextlib.redirect_stderr(io.StringIO()):
            r = roster_mod.resolve_roster(dict(loaded))
        self.assertEqual(r.producers, ["deepseek_v4_1_flash"])
        self.assertEqual(r.shadow_model, "opencode-go/minimax-m3")

    def test_commandcode_scenario_parses_and_resolves(self):
        loaded = load_scenario(REPO / ".env.commandcode")
        self.assertIsNotNone(loaded)
        for key in ("PRODUCERS", "JUDGES", "CRITICS", "UTILITY", "FACTQA_MODEL", "SHADOW_MODEL"):
            self.assertTrue(loaded.get(key), f"missing {key} in .env.commandcode")
            self.assertIn("commandcode/", loaded[key], f"{key} is not a commandcode id")
        for raw in (REPO / ".env.commandcode").read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            key = raw.split("=", 1)[0].strip()
            self.assertIn(key, envload.ENV_ALLOWLIST, f"unknown key {key!r} in .env.commandcode")
        with contextlib.redirect_stderr(io.StringIO()):
            r = roster_mod.resolve_roster(dict(loaded))
        self.assertEqual(r.producers, ["deepseek_v4_1_flash"])
        # The third judge is grok-4.7 (argon is unavailable on either tier);
        # the critic is the same model, still never a producer family.
        self.assertEqual(set(r.judges), {"glm_5_3_flash", "qwen3_8_flash", "grok_4_7"})
        self.assertEqual(r.critic, "commandcode/xai/grok-4.7")
        self.assertEqual(r.shadow_model, "commandcode/MiniMaxAI/MiniMax-M3")


class TestEnvLoaderFailClosed(unittest.TestCase):
    """A roster file that cannot be applied exactly as written is refused.

    Fail-closed on purpose: the loader's job is to make the file the run
    actually uses visible; a silently skipped line is how a roster keeps a
    default or a knob silently does nothing.
    """

    def _env_in(self, text):
        import os
        import tempfile
        tmp = tempfile.mkdtemp(prefix="envload-test.")
        path = Path(tmp) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def _saved(self):
        import os
        return {k: os.environ.get(k) for k in envload.ENV_ALLOWLIST}

    def _restore(self, saved):
        import os
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)

    def test_unknown_key_exits_2(self):
        import os
        saved = self._saved()
        try:
            for k in envload.ENV_ALLOWLIST:
                os.environ.pop(k, None)
            path = self._env_in('PRODUCERS="example/alpha-flash"\nJUDGE="example/delta-flash"\n')
            with self.assertRaises(SystemExit) as ctx:
                with contextlib.redirect_stderr(io.StringIO()):
                    envload.load_env_file(path)
            self.assertEqual(ctx.exception.code, 2)
        finally:
            self._restore(saved)

    def test_non_assignment_line_exits_2(self):
        import os
        saved = self._saved()
        try:
            for k in envload.ENV_ALLOWLIST:
                os.environ.pop(k, None)
            path = self._env_in('PRODUCERS="example/alpha-flash"\nset -euo pipefail\n')
            with self.assertRaises(SystemExit) as ctx:
                with contextlib.redirect_stderr(io.StringIO()):
                    envload.load_env_file(path)
            self.assertEqual(ctx.exception.code, 2)
        finally:
            self._restore(saved)

    def test_known_keys_load(self):
        import os
        saved = self._saved()
        try:
            for k in envload.ENV_ALLOWLIST:
                os.environ.pop(k, None)
            path = self._env_in(
                'PRODUCERS="example/alpha-flash"\nJUDGES="example/delta-flash"\n')
            with contextlib.redirect_stderr(io.StringIO()):
                loaded = envload.load_env_file(path)
            self.assertEqual(loaded, {"PRODUCERS": "example/alpha-flash",
                                     "JUDGES": "example/delta-flash"})
        finally:
            self._restore(saved)


if __name__ == "__main__":
    unittest.main()
