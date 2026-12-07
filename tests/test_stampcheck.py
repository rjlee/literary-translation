import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

from common import REPO

STAMPCHECK = REPO / "bin" / "stampcheck.py"


def run_check(t):
    return subprocess.run(
        [sys.executable, str(STAMPCHECK), str(t)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")


class TestStampcheck(unittest.TestCase):
    """The pre-rank report: every .deps stamp re-hashed against its inputs."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.deps = os.path.join(self.d, ".deps")
        os.makedirs(self.deps)
        self.a = os.path.join(self.d, "a.md")
        with open(self.a, "w", encoding="utf-8") as f:
            f.write("one\n")
        self.stamp = os.path.join(self.deps, "gate.json")
        with open(self.a, "rb") as f:
            h = hashlib.sha256(f.read()).hexdigest()
        with open(self.stamp, "w", encoding="utf-8") as f:
            json.dump({self.a: h}, f)

    def test_current_stamp_passes(self):
        r = run_check(self.d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok", r.stdout)

    def test_changed_input_is_reported(self):
        with open(self.a, "w", encoding="utf-8") as f:
            f.write("two\n")
        r = run_check(self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("STALE gate.json", r.stdout)
        self.assertIn("changed: a.md", r.stdout)

    def test_missing_input_is_reported(self):
        os.unlink(self.a)
        r = run_check(self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing: a.md", r.stdout)

    def test_unreadable_stamp_is_stale_not_a_crash(self):
        with open(self.stamp, "w", encoding="utf-8") as f:
            f.write("{not json")
        r = run_check(self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("STALE gate.json", r.stdout)
        self.assertIn("unreadable", r.stdout)

    def test_a_text_without_deps_is_an_error_not_a_pass(self):
        empty = tempfile.mkdtemp()
        r = run_check(empty)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no", r.stderr)


class TestWindowsPaths(unittest.TestCase):
    """Reported paths must be displayed relative to the text dir on every
    platform. The first cut stripped ``str(t) + "/"``, which never matches a
    Windows path, so CI printed the full ``C:\\Users\\...`` path."""

    def test_display_path_strips_a_windows_prefix(self):
        from pathlib import Path
        sys.path.insert(0, str(STAMPCHECK.parent))
        import stampcheck
        t = Path("C:/Users/runner/AppData/Local/Temp/t1")
        self.assertEqual(
            stampcheck.display_path("C:\\Users\\runner\\AppData\\Local\\Temp\\t1\\a.md", t),
            "a.md")

    def test_display_path_strips_a_posix_prefix(self):
        from pathlib import Path
        sys.path.insert(0, str(STAMPCHECK.parent))
        import stampcheck
        t = Path("/tmp/t1")
        self.assertEqual(stampcheck.display_path("/tmp/t1/a.md", t), "a.md")

    def test_display_path_leaves_an_outside_path_alone(self):
        from pathlib import Path
        sys.path.insert(0, str(STAMPCHECK.parent))
        import stampcheck
        self.assertEqual(stampcheck.display_path("/elsewhere/a.md", Path("/tmp/t1")),
                         "/elsewhere/a.md")


if __name__ == "__main__":
    unittest.main()
