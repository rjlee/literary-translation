"""Offline regression harness for our own 25 annotated footnotes.

Every footnote maps to a detection channel. The deterministic channels - typeset
rules, prompt/phase structure, and evidence grounding in the invented
source/target - run here; the model channels (actual scan, reader-probe and
qlist output) are run manually as part of a re-run.

Success criterion: >=80% of the 25 items covered, the top-stakes items 100%,
every waiver recorded with a reason, and the fixture's evidence present in the
invented source/target (the clean parent), so the fixture cannot drift from the
artefact.
"""
import re
import unittest
from pathlib import Path

from common import REPO, PROMPTS, load_scores

scores = load_scores()

FIX = REPO / "tests" / "fixtures" / "annotation-invented"
TEXT = REPO / "tests" / "fixtures" / "invented-text"
TOP_STAKES = {"1", "2", "5", "6", "7", "9", "15", "16"}
MARKER_RE = re.compile(r"<<\d+>>")


def norm(s):
    s = s.casefold().replace("’", "'").replace("‘", "'")
    s = s.replace("“", '"').replace("”", '"')
    return " ".join(s.split())


class TestFootnoteRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (FIX / "items.tsv").exists():
            raise AssertionError("tracked fixture missing: tests/fixtures/annotation-invented/items.tsv")
        if not (TEXT / "00_source" / "source.txt").exists():
            raise AssertionError("tracked invented source missing: tests/fixtures/invented-text/00_source/source.txt")
        cls.items = []
        for line in (FIX / "items.tsv").read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if parts[0] == "id":          # the column header
                continue
            cls.items.append({
                "id": parts[0], "class": parts[1], "channel": parts[2],
                "fr": parts[3], "en": parts[4], "stakes": parts[5], "note": parts[6],
            })
        cls.target_raw = (FIX / "annotated-target.md").read_text(encoding="utf-8")
        cls.target = norm(MARKER_RE.sub("", cls.target_raw))
        cls.clean = norm((TEXT / "09_final" / "target.md").read_text(encoding="utf-8"))
        cls.source = norm((TEXT / "00_source" / "source.txt").read_text(encoding="utf-8"))
        cls.typeset = scores.typeset_text(cls.target_raw, indent=2)
        cls.critique = (PROMPTS / "critique.md").read_text(encoding="utf-8")
        cls.qlist = (PROMPTS / "qlist.md").read_text(encoding="utf-8")
        cls.pipeline = (REPO / "literary_translation" / "phases" / "after.py").read_text(encoding="utf-8")

    # -- per-channel deterministic checks -------------------------------------

    def check_channel(self, channel):
        if channel.startswith("scan:"):
            cat = channel.split(":", 1)[1]
            return cat in scores.CRITIQUE_CATEGORIES and cat in self.critique
        if channel == "reader":
            return ("def read" in self.pipeline
                    and (PROMPTS / "reader-questions.md").exists()
                    and (PROMPTS / "reader-probe.md").exists())
        if channel.startswith("qlist:"):
            return channel.split(":", 1)[1].casefold() in self.qlist.casefold()
        if channel == "typeset:quotes":
            return '"' not in self.typeset and "'" not in self.typeset
        if channel == "typeset:blank-runs":
            return "\n\n\n" not in self.typeset
        if channel == "typeset:paragraphs":
            paras = [l for l in self.typeset.split("\n")
                     if l.strip() and not l.lstrip().startswith("#")]
            return bool(paras) and not paras[0].startswith(" ") and any(
                p.startswith("  ") for p in paras[1:])
        return False

    def evidence_ok(self, item):
        if item["fr"] != "-":
            if norm(item["fr"]) not in self.source:
                return False
        if item["en"] != "-":
            if norm(item["en"]) not in self.target:
                return False
        return True

    # -- tests ----------------------------------------------------------------

    def test_every_channel_is_known(self):
        for it in self.items:
            for ch in it["channel"].split("+"):
                if ch == "waiver":
                    continue
                self.assertTrue(self.check_channel(ch),
                                f"item {it['id']}: channel {ch} is not satisfied by the pipeline")

    def test_waivers_have_reasons(self):
        for it in self.items:
            if it["channel"] == "waiver":
                self.assertGreater(len(it["note"]), 15,
                                   f"item {it['id']}: waiver needs a recorded reason")

    def test_evidence_is_grounded_in_the_real_pair(self):
        for it in self.items:
            with self.subTest(item=it["id"]):
                self.assertTrue(self.evidence_ok(it),
                                f"item {it['id']}: evidence not found in the invented source/target")

    def test_fixture_target_is_the_clean_parent(self):
        # every English span in the fixture must occur in the published target too,
        # so the annotated fixture and the clean parent cannot diverge
        for it in self.items:
            if it["en"] != "-":
                with self.subTest(item=it["id"]):
                    self.assertIn(norm(it["en"]), self.clean,
                                  f"item {it['id']}: fixture evidence not in the clean target")

    def test_typeset_leaves_the_parent_content_intact(self):
        alnum = lambda s: re.sub(r"[^0-9A-Za-z\u00c0-\u024f]", "", s)
        self.assertEqual(alnum(self.typeset), alnum(self.target_raw))

    def test_idiom_spike_reaches_our_four(self):
        """The advisory idiomaticity spike must be able to extract our four
        unidiomatic items (#2, #19, #22, #24) from a critique list."""
        import subprocess
        import sys
        import tempfile
        four = [x for x in self.items if x["id"] in {"2", "19", "22", "24"}]
        rows = [f'P{i}|UNIDIOMATIC COLLOCATION|"{it["en"]}" vs ⟨ x ⟩ - flag'
                for i, it in enumerate(four, 1)]
        with tempfile.TemporaryDirectory() as d:
            crit = Path(d) / "critique.md"
            out = Path(d) / "candidates.md"
            crit.write_text("\n".join(rows) + "\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(scores.__file__), "idiom-candidates",
                                str(crit), str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(r.returncode, 0, r.stderr)
            body = out.read_text(encoding="utf-8")
            self.assertEqual(body.count("IDIOM"), 4, body)
            for it in four:
                self.assertIn(it["en"], body)

    def test_coverage(self):
        footnotes = [it for it in self.items if it["id"] != "0"]
        self.assertEqual(len(footnotes), 25, "the fixture must hold our 25 footnotes")
        covered = set()
        for it in footnotes:
            channels_ok = all(self.check_channel(ch) for ch in it["channel"].split("+")
                              if ch != "waiver")
            waiver_ok = it["channel"] != "waiver" or len(it["note"]) > 15
            if channels_ok and waiver_ok and self.evidence_ok(it):
                covered.add(it["id"])
        self.assertGreaterEqual(len(covered), 20,
                                f"coverage {len(covered)}/25 below the 80% target")
        missing_top = sorted(TOP_STAKES - covered, key=int)
        self.assertFalse(missing_top,
                         f"top-stakes items not covered: {missing_top}")


if __name__ == "__main__":
    unittest.main()
