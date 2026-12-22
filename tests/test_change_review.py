"""Regression tests for the polish change-review gate (review finding F1).

polish_change_review used to discard the changed-spans exit code: when the
span computation failed, the unreadable span file read as "no changed spans",
any stale review flags were unlinked and the gate returned clean - publish
would then accept the -P without any change review. The gate now fails closed
and leaves previous flags untouched.
"""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from literary_translation import helpers


class TestChangeReviewFailClosed(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.t = Path(self._tmp.name)
        (self.t / "05_pass2").mkdir(parents=True)
        (self.t / "07_fixes" / "_hot").mkdir(parents=True)
        self.ctx = mock.Mock()
        self.ctx.t = self.t
        self.candidate = self.t / "05_pass2" / "ds-A.md"
        self.flags = self.t / "07_fixes" / "_hot" / "ds-A.review-flags.md"

    def tearDown(self):
        self._tmp.cleanup()

    def _run_change_review(self, fake_run_scores):
        """Run polish_change_review; -> (exit_code_or_None, returned_rc, stderr)."""
        err = io.StringIO()
        exited = None
        rc = None
        with mock.patch.object(helpers.checks, "run_scores", side_effect=fake_run_scores), \
                contextlib.redirect_stderr(err):
            try:
                rc = helpers.polish_change_review(self.ctx, "ds-A", str(self.candidate),
                                                  "source.txt", "questions.md", "brief.md",
                                                  "glos.md")
            except SystemExit as e:
                exited = e.code
        return exited, rc, err.getvalue()

    def test_changed_spans_failure_refuses_and_preserves_flags(self):
        self.flags.write_text("# Change-review flags for ds-A (FAIL)\n", encoding="utf-8")

        def fake(sub, argv):
            self.assertEqual(sub, "changed-spans")
            return 2

        exited, _, err = self._run_change_review(fake)
        self.assertEqual(exited, 2)
        self.assertIn("changed-spans", err)
        # the failure never reads as "no changed spans": the previous flag
        # evidence survives, so publish stays closed until a real review lands
        self.assertIn("(FAIL)", self.flags.read_text(encoding="utf-8"))

    def test_unreadable_span_file_is_not_clean(self):
        def fake(sub, argv):
            return 0  # claims success but writes nothing

        exited, _, err = self._run_change_review(fake)
        self.assertEqual(exited, 1)
        self.assertIn("cannot read", err)

    def test_zero_spans_still_clears_flags(self):
        # The legitimate "no changes" path keeps working: an empty span file
        # removes the flags and returns clean without raising.
        self.flags.write_text("# Change-review flags for ds-A (OK)\n", encoding="utf-8")

        def fake(sub, argv):
            Path(argv[2]).write_text("", encoding="utf-8")
            return 0

        exited, rc, err = self._run_change_review(fake)
        self.assertIsNone(exited, err)
        self.assertEqual(rc, 0)
        self.assertFalse(self.flags.exists())