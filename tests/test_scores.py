import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

from common import REPO, SCORES, load_scores

scores = load_scores()


def tmpfile(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


# ---------- parsers ----------

class TestParsers(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_parse_judge_verdicts(self):
        p = tmpfile(self.d, "j.md", "Q01|Yes|good\nq02|No|bad\nQ03|Maybe|eh\nnoise\n")
        v = scores.parse_judge(p)
        self.assertEqual(v[1], ("yes", "good"))
        self.assertEqual(v[2], ("no", "bad"))
        self.assertEqual(v[3], ("maybe", "eh"))
        self.assertEqual(len(v), 3)

    def test_parse_judge_accepts_no_reason(self):
        # A judge sometimes emits "Q01|Yes" with no reason; the verdict still counts
        p = tmpfile(self.d, "j2.md", "Q01|Yes\nQ02|No\n")
        v = scores.parse_judge(p)
        self.assertEqual(v[1], ("yes", ""))
        self.assertEqual(v[2], ("no", ""))
        self.assertEqual(len(v), 2)

    def test_parse_judge_missing_file(self):
        self.assertEqual(scores.parse_judge(os.path.join(self.d, "nope.md")), {})

    def test_parse_questions_tiers_and_junk(self):
        p = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QQ|b\nQ03|XX|c\nheader\n")
        self.assertEqual(scores.parse_questions(p), [(1, "QG", "a"), (2, "QQ", "b")])
        self.assertEqual(scores.parse_questions(os.path.join(self.d, "nope.md")), [])

    def test_split_sentences_folds_punctuation_and_splits_paragraphs(self):
        text = ("Il dit : « Viens ! » Elle partit.\n\n"
                "Deuxième paragraphe sans point final")
        parts = scores.split_sentences(text)
        # the closing guillemet is folded into its sentence, never its own unit;
        # the blank line splits even without terminal punctuation
        self.assertEqual(parts, ["Il dit : « Viens ! »", "Elle partit.",
                                 "Deuxième paragraphe sans point final"])
        self.assertTrue(all(any(c.isalnum() for c in p) for p in parts))

    def test_parse_pair(self):
        self.assertEqual(scores.parse_pair(tmpfile(self.d, "a.md", "WINNER|A\nWHY|x\n")), "a")
        self.assertEqual(scores.parse_pair(tmpfile(self.d, "b.md", "winner | b\nWHY|x\n")), "b")
        self.assertEqual(scores.parse_pair(tmpfile(self.d, "t.md", "WINNER|TIE\n")), "tie")
        self.assertIsNone(scores.parse_pair(tmpfile(self.d, "n.md", "I prefer A.\n")))
        self.assertIsNone(scores.parse_pair(os.path.join(self.d, "nope.md")))

    def test_parse_compare(self):
        p = tmpfile(self.d, "c.md", "Q1|SAME|\nQ2|DIFF|A: x / B: y\nQ3|same|\n")
        self.assertEqual(scores.parse_compare(p), {2})
        self.assertIsNone(scores.parse_compare(os.path.join(self.d, "nope.md")))

    def test_parse_alignment(self):
        p = tmpfile(self.d, "al.md", "S1|OK|\nS2|MISSING|\nS3|CHANGED|substituted name\nnoise\n")
        self.assertEqual(scores.parse_alignment(p),
                         {1: ("ok", ""), 2: ("missing", ""), 3: ("changed", "substituted name")})
        self.assertEqual(scores.parse_alignment(os.path.join(self.d, "nope.md")), {})

    def test_load_mapping_with_baseline_tag(self):
        p = tmpfile(self.d, "m", "bp-A -> bp\nbp-Z -> bp baseline\n")
        self.assertEqual(scores.load_mapping(p), {"bp-A": "bp", "bp-Z": "bp"})

    def test_load_terms_and_presence(self):
        p = tmpfile(self.d, "t", "Odile\n\nmiller\n")
        terms = scores.load_terms(p)
        self.assertEqual(terms, ["Odile", "miller"])
        self.assertEqual(scores.term_presence("the Miller met Odile", terms), (2, 2))
        self.assertEqual(scores.term_presence("nothing", terms), (0, 2))
        # markdown italics and typographic apostrophes are presentation
        self.assertEqual(scores.term_presence("the son of *la Blanchotte*", ["the son of la Blanchotte"]), (1, 1))
        self.assertEqual(scores.term_presence("l\u2019Olympia", ["l'Olympia"]), (1, 1))

    def test_term_consistency_inflection_folds(self):
        # singular/plural of the pinned term are the same rendering
        self.assertEqual(scores.term_consistency("the drums and the drum", ["drums"]), [])
        # a word that shares the stem but is not an inflection is a distinct rendering
        self.assertEqual(
            scores.term_consistency("the drummed and the drum", ["drum"]),
            [("drum", [("drum", 1), ("drummed", 1)])])
        # case and markup are presentation, not renderings
        self.assertEqual(scores.term_consistency("Drums and *drums*", ["drums"]), [])

    def test_term_consistency_ranks_by_count(self):
        self.assertEqual(
            scores.term_consistency("drum drum drum drummed", ["drum"]),
            [("drum", [("drum", 3), ("drummed", 1)])])

    def test_term_consistency_multiword_head_matching(self):
        # a multi-word phrase folds legitimate head inflections ...
        self.assertEqual(
            scores.term_consistency("la blanchotte and la blanchottes", ["la blanchotte"]), [])
        # ... but a head that diverges past the inflections is flagged
        self.assertEqual(
            scores.term_consistency("le tambour and le tambourines", ["le tambour"]),
            [("le tambour", [("le tambour", 1), ("le tambourines", 1)])])
        # documented limitation: determiner variation is not detected
        self.assertEqual(
            scores.term_consistency("la blanchotte et les blanchottes", ["la blanchotte"]), [])
        # a term the text never renders is not flagged
        self.assertEqual(scores.term_consistency("nothing here", ["drums"]), [])

    def test_binding_article_names(self):
        p = tmpfile(self.d, "b.md",
                    "1. **Simon** - no article.\n"
                    "2. **la Blanchotte** - article is part of the name.\n"
                    "3. **le fils de la Blanchotte** - a phrase, not a name.\n"
                    "4. **les meres** - common noun, lower case.\n")
        self.assertEqual(scores.binding_article_names(p), ["la Blanchotte"])

    def test_binding_article_names_keeps_elided_article(self):
        p = tmpfile(self.d, "b2.md", "1. **l'Olympia** - elided article.\n")
        self.assertEqual(scores.binding_article_names(p), ["l'Olympia"])
        p2 = tmpfile(self.d, "b3.md", "1. **l\u2019Olympia** - typographic apostrophe.\n")
        self.assertEqual(scores.binding_article_names(p2), ["l'Olympia"])

    def test_binding_article_names_skips_translated_rendering(self):
        # '**la Table** — "the Table"' is explicitly rendered in English: the
        # article is translated, so 'la Table' is not a literal name the
        # candidate must contain (ri/ribemont 2026-12-16 false positive).
        p = tmpfile(self.d, "b4.md",
                    '17. **la Table** — "the Table"; personified as "she".\n'
                    '18. **la Blanchotte** — keep as is.\n'
                    '19. **l\'Olympia** — "l\'Olympia" (elided article kept).\n')
        self.assertEqual(scores.binding_article_names(p),
                         ["la Blanchotte", "l'Olympia"])
        p2 = tmpfile(self.d, "b5.md", '1. **la Table** — "keep as is".\n')
        self.assertEqual(scores.binding_article_names(p2), ["la Table"])

    def test_missing_binding_names(self):
        names = ["la Blanchotte", "l'Olympia"]
        self.assertEqual(scores.missing_binding_names(
            "the son of la Blanchotte went to l'Olympia", names), [])
        # sentence-initial capital and a typographic apostrophe are the same name
        self.assertEqual(scores.missing_binding_names(
            "La Blanchotte went to l\u2019Olympia", names), [])
        # a dropped article is a miss
        self.assertEqual(scores.missing_binding_names(
            "the son of Blanchotte went to l'Olympia", names), ["la Blanchotte"])
        # lower-cased name is a miss
        self.assertEqual(scores.missing_binding_names(
            "the son of la blanchotte went to l'Olympia", names), ["la Blanchotte"])


# ---------- fidelity gate ----------

QS = [(1, "QG", "a"), (2, "QG", "b"), (3, "QQ", "c")]


class TestGate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def files(self, alias, **judges):
        for name, text in judges.items():
            tmpfile(self.d, f"{alias}--{name}.md", text)
        return scores.gate_files(self.d, alias)

    def test_gate_files_parses_judge_and_run(self):
        tmpfile(self.d, "x-A--mm.md", "")
        tmpfile(self.d, "x-A--qwen-r2.md", "")
        tmpfile(self.d, "x-AB--mm.md", "")  # different alias, must not match
        fs = scores.gate_files(self.d, "x-A")
        self.assertEqual(sorted((j, r) for j, r, _ in fs), [("mm", 1), ("qwen", 2)])

    def test_pass_when_all_yes(self):
        fs = self.files("c", mm="Q01|Yes|\nQ02|Yes|\n", qwen="Q01|Yes|\nQ02|Yes|\nQ03|No|ignored QQ\n")
        status, fails, contested, detail = scores.gate_status(QS, fs)
        self.assertEqual((status, fails, contested), ("PASS", [], []))
        self.assertEqual(detail, {})

    def test_one_no_is_contested(self):
        fs = self.files("c", mm="Q01|No|bad\nQ02|Yes|\n", qwen="Q01|Yes|\nQ02|Yes|\n")
        status, fails, contested, detail = scores.gate_status(QS, fs)
        self.assertEqual((status, fails, contested), ("CONTESTED", [], [1]))
        self.assertEqual(detail[1], [("mm", "no", "bad")])

    def test_two_no_is_fail(self):
        fs = self.files("c", mm="Q01|No|bad\nQ02|Yes|\n", qwen="Q01|No|bad2\nQ02|Yes|\n")
        status, fails, contested, _ = scores.gate_status(QS, fs)
        self.assertEqual((status, fails, contested), ("FAIL", [1], []))

    def test_abstaining_judge_is_not_evidence(self):
        # A judge whose output stayed malformed abstains (all Maybe). Those lines
        # must not turn every question CONTESTED; the two real Yes votes pass.
        fs = self.files("c",
                        mm="Q01|Yes|\nQ02|Yes|\n",
                        mimo="Q01|Yes|\nQ02|Yes|\n",
                        gem="Q01|Maybe|judge output malformed after retry and dedupe; abstaining\n"
                            "Q02|Maybe|judge output malformed after retry and dedupe; abstaining\n")
        status, fails, contested, detail = scores.gate_status(QS, fs)
        self.assertEqual((status, fails, contested), ("PASS", [], []))
        self.assertIn(0, detail)   # the abstention is still visible in the sheet
        self.assertEqual(detail[0][0][0], "gem")

    def test_too_few_real_judges_is_contested(self):
        fs = self.files("c",
                        mm="Q01|Yes|\nQ02|Yes|\n",
                        mimo="Q01|Maybe|abstaining\nQ02|Maybe|abstaining\n",
                        gem="Q01|Maybe|abstaining\nQ02|Maybe|abstaining\n")
        status, _fails, contested, _detail = scores.gate_status(QS, fs)
        self.assertEqual(status, "CONTESTED")
        self.assertEqual(contested, [1, 2])

    def test_two_judge_panel_needs_both_voices(self):
        # A file count decides nothing: with a two-judge panel one abstention
        # leaves one voice, which is not a quorum. This was the bug that let a
        # single judge decide a gate after the other abstained.
        fs = self.files("c",
                        mm="Q01|Yes|\nQ02|Yes|\n",
                        gem="Q01|Maybe|abstaining\nQ02|Maybe|abstaining\n")
        status, _fails, contested, _detail = scores.gate_status(QS, fs)
        self.assertEqual(status, "CONTESTED")
        self.assertEqual(contested, [1, 2])

    def test_rerun_files_do_not_change_the_quorum(self):
        # A rerun adds -r2 files for the same two judges. The panel is still two,
        # so one live voice must still not be enough.
        fs = self.files("c",
                        mm="Q01|Yes|\nQ02|Yes|\n",
                        gem="Q01|Maybe|abstaining\nQ02|Maybe|abstaining\n")
        tmpfile(self.d, "c--mm-r2.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.d, "c--gem-r2.md", "Q01|Maybe|abstaining\nQ02|Maybe|abstaining\n")
        fs = scores.gate_files(self.d, "c")
        status, _fails, _contested, _detail = scores.gate_status(QS, fs)
        self.assertEqual(status, "CONTESTED")

    def test_partial_rerun_does_not_double_count_a_judge(self):
        # gate 2 writes -r2 per judge. If it stops after some judges, the ones left
        # on -r1 must not have their earlier No counted twice against a single
        # other voice: 2 No of 3 files from 2 judges is one dissent, not a majority.
        tmpfile(self.d, "p--mm.md", "Q01|No|first read\nQ02|Yes|\n")
        tmpfile(self.d, "p--mm-r2.md", "Q01|No|second read\nQ02|Yes|\n")
        tmpfile(self.d, "p--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.d, "p--qwen.md", "Q01|Maybe|abstaining (malformed output)\nQ02|Yes|\n")
        status, fails, contested, _ = scores.gate_status(QS, scores.gate_files(self.d, "p"))
        self.assertEqual(status, "CONTESTED")
        self.assertEqual(fails, [])

    def test_rerun_majority_resolves(self):
        # 3 judges: 1 No of 3 -> contested; after rerun 1 of 6 -> lone dissent = note only
        tmpfile(self.d, "c--mm.md", "Q01|No|x\nQ02|Yes|\n")
        tmpfile(self.d, "c--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.d, "c--qwen.md", "Q01|Yes|\nQ02|Yes|\n")
        status, _, contested, _ = scores.gate_status(QS, scores.gate_files(self.d, "c"))
        self.assertEqual((status, contested), ("CONTESTED", [1]))
        for j in ("mm", "mimo", "qwen"):
            tmpfile(self.d, f"c--{j}-r2.md", "Q01|Yes|\nQ02|Yes|\n")
        status, _, contested, detail = scores.gate_status(QS, scores.gate_files(self.d, "c"))
        self.assertEqual((status, contested), ("PASS", []))
        self.assertEqual(detail[1], [("mm", "no", "x")])  # still recorded
        # 2 of 6 -> contested again; 4 of 6 -> fail
        tmpfile(self.d, "c--mm-r2.md", "Q01|No|x2\nQ02|Yes|\n")
        self.assertEqual(scores.gate_status(QS, scores.gate_files(self.d, "c"))[0], "CONTESTED")
        tmpfile(self.d, "c--mimo.md", "Q01|No|y\nQ02|Yes|\n")
        tmpfile(self.d, "c--mimo-r2.md", "Q01|No|z\nQ02|Yes|\n")
        status, fails, _, _ = scores.gate_status(QS, scores.gate_files(self.d, "c"))
        self.assertEqual((status, fails), ("FAIL", [1]))

    def test_unanswered_is_maybe_not_no(self):
        # an unanswered question counts as Maybe, never as No: it cannot FAIL a
        # candidate, but a majority that could not say Yes is not a clean pass
        fs = self.files("c", mm="Q01|Yes|\n", qwen="Q01|Yes|\n")
        status, fails, contested, detail = scores.gate_status(QS, fs)
        self.assertNotEqual(status, "FAIL")
        self.assertEqual(fails, [])
        self.assertIn(2, contested)
        self.assertEqual(detail[2][0][1], "maybe")

    def test_maybe_majority_is_contested(self):
        fs = self.files("c", mm="Q01|Yes|\nQ02|Maybe|eh\n", qwen="Q01|Yes|\nQ02|Maybe|eh\n")
        status, fails, contested, _ = scores.gate_status(QS, fs)
        self.assertEqual(status, "CONTESTED")
        self.assertEqual(fails, [])
        self.assertIn(2, contested)

    def test_no_files_is_no_gate(self):
        self.assertEqual(scores.gate_status(QS, [])[0], "NO-GATE")

    def test_factqa_miss_intersection(self):
        tmpfile(self.d, "questions.md", "Q1: a\nQ2: b\nQ3: c\n")
        tmpfile(self.d, "c.cmp.md", "Q1|DIFF|\nQ2|DIFF|\nQ3|SAME|\n")
        self.assertEqual(scores.factqa_miss(self.d, "c"), [1, 2])
        tmpfile(self.d, "c.cmp2.md", "Q1|SAME|\nQ2|DIFF|\nQ3|SAME|\n")
        self.assertEqual(scores.factqa_miss(self.d, "c"), [2])
        self.assertIsNone(scores.factqa_miss(self.d, "other"))
        self.assertIsNone(scores.factqa_miss(None, "c"))

    def test_filtered_second_compare_is_accepted(self):
        # The recheck pass is restricted to the first run's DIFF set; its file
        # is legitimately partial and must still confirm/clear those misses.
        tmpfile(self.d, "questions.md", "Q1: a\nQ2: b\nQ3: c\n")
        tmpfile(self.d, "c.cmp.md", "Q1|DIFF|\nQ2|DIFF|\nQ3|SAME|\n")
        tmpfile(self.d, "c.cmp2.md", "Q1|SAME|\nQ2|DIFF|\n")
        self.assertEqual(scores.factqa_miss(self.d, "c"), [2])

    def test_second_compare_missing_a_rechecked_id_refuses(self):
        # A truncated recheck (one of the two DIFF questions absent) is not
        # "no second opinion" for the other: it is incomplete evidence.
        tmpfile(self.d, "questions.md", "Q1: a\nQ2: b\nQ3: c\n")
        tmpfile(self.d, "c.cmp.md", "Q1|DIFF|\nQ2|DIFF|\nQ3|SAME|\n")
        tmpfile(self.d, "c.cmp2.md", "Q1|SAME|\n")
        with self.assertRaises(scores.FactqaIncomplete):
            scores.factqa_miss(self.d, "c")

    def test_stale_second_compare_cannot_invent_a_miss(self):
        # Run one is clean, so nothing needs rechecking; an older cmp2 left on
        # disk must not turn its stale DIFF into a miss.
        tmpfile(self.d, "questions.md", "Q1: a\nQ2: b\nQ3: c\n")
        tmpfile(self.d, "c.cmp.md", "Q1|SAME|\nQ2|SAME|\nQ3|SAME|\n")
        tmpfile(self.d, "c.cmp2.md", "Q2|DIFF|old\n")
        self.assertEqual(scores.factqa_miss(self.d, "c"), [])


# ---------- pairwise / Bradley-Terry ----------

class TestBradleyTerry(unittest.TestCase):
    def test_transitive_order(self):
        outs = [("a", "b", 1, "j"), ("b", "c", 1, "j"), ("a", "c", 1, "j")] * 2
        st = scores.bradley_terry(["a", "b", "c"], outs)
        self.assertGreater(st["a"], st["b"])
        self.assertGreater(st["b"], st["c"])
        self.assertGreater(scores.win_prob(st, "a", "c"), scores.win_prob(st, "a", "b"))

    def test_cycle_gives_near_equal_strengths(self):
        outs = [("a", "b", 1, "j"), ("b", "c", 1, "j"), ("c", "a", 1, "j")]
        st = scores.bradley_terry(["a", "b", "c"], outs)
        self.assertLess(max(st.values()) - min(st.values()), 1e-6)

    def test_ties_are_half_wins(self):
        pairs = [("a", "b", "j", "tie"), ("b", "a", "j", "tie")]
        outs = scores.outcomes(pairs)
        self.assertEqual(sum(w for *_, w, _ in outs), 2.0)
        st = scores.bradley_terry(["a", "b"], outs)
        self.assertAlmostEqual(scores.win_prob(st, "a", "b"), 0.5, places=6)

    def test_sweep_stays_finite(self):
        outs = [("a", "b", 1, "j")] * 8
        st = scores.bradley_terry(["a", "b"], outs)
        self.assertTrue(all(0 < v < 1e6 for v in st.values()))
        self.assertGreater(scores.win_prob(st, "a", "b"), 0.9)

    def test_outcomes_orientation(self):
        outs = scores.outcomes([("x", "y", "j", "a"), ("x", "y", "j", "b")])
        self.assertEqual(outs[0][:2], ("x", "y"))
        self.assertEqual(outs[1][:2], ("y", "x"))

    def test_head_to_head(self):
        outs = scores.outcomes([("x", "y", "j", "a"), ("y", "x", "j", "a"), ("x", "y", "k", "tie")])
        self.assertEqual(scores.head_to_head(outs, "x", "y"), (1.5, 3.0))

    def test_agreement_stats(self):
        pairs = [("x", "y", "j", "a"), ("y", "x", "j", "b"),   # j consistent: x wins both orders
                 ("x", "y", "k", "a"), ("y", "x", "k", "a")]   # k position-biased: A wins both
        st = scores.agreement_stats(pairs)
        self.assertAlmostEqual(st["order_consistency"], 0.5)
        self.assertAlmostEqual(st["position_a_rate"], 0.75)
        self.assertAlmostEqual(st["judge_agreement"], 0.5)  # (x,y) agree, (y,x) disagree

    def test_pair_files_parse_names(self):
        d = tempfile.mkdtemp()
        tmpfile(d, "bp-A__ds-B--mm.md", "WINNER|B\n")
        tmpfile(d, "junk.md", "WINNER|A\n")
        self.assertEqual(scores.pair_files(d), [("bp-A", "ds-B", "mm", "b")])


class TestDecide(unittest.TestCase):
    def run_decide(self, pairs, clean, baselines=set()):
        outs = scores.outcomes(pairs)
        st = scores.bradley_terry(clean, outs)
        judges = {j for *_, j, _ in pairs}
        pj = {j: scores.bradley_terry(clean, [o for o in outs if o[3] == j]) for j in judges}
        return scores.decide(clean, st, outs, pj, baselines)

    def unanimous(self, w, l):
        return [(w, l, "j1", "a"), (l, w, "j1", "b"), (w, l, "j2", "a"), (l, w, "j2", "b")]

    def test_no_clean_escalates(self):
        self.assertEqual(scores.decide([], {}, [], {}, set())[0], None)

    def test_single_clean_auto_selects(self):
        self.assertEqual(scores.decide(["a"], {"a": 1}, [], {}, set())[0], "a")

    def test_unanimous_winner(self):
        w, r = self.run_decide(self.unanimous("a", "b"), ["a", "b"])
        self.assertEqual(w, "a")

    def test_split_judges_escalate(self):
        pairs = [("a", "b", "j1", "a"), ("b", "a", "j1", "b"),
                 ("a", "b", "j2", "b"), ("b", "a", "j2", "a")]
        w, r = self.run_decide(pairs, ["a", "b"])
        self.assertIsNone(w)

    def test_weak_margin_escalates(self):
        pairs = self.unanimous("a", "b") + [("a", "b", "j1", "b"), ("a", "b", "j2", "b")]
        w, r = self.run_decide(pairs, ["a", "b"])
        self.assertIsNone(w)
        self.assertIn("below", r)

    def test_baseline_leading_escalates(self):
        w, r = self.run_decide(self.unanimous("x-Z", "a"), ["a", "x-Z"], {"x-Z"})
        self.assertIsNone(w)
        self.assertIn("baseline", r)

    def test_must_beat_baseline_head_to_head(self):
        pairs = self.unanimous("a", "b") + self.unanimous("a", "x-Z") + self.unanimous("x-Z", "b")
        w, _ = self.run_decide(pairs, ["a", "b", "x-Z"], {"x-Z"})
        self.assertEqual(w, "a")
        pairs = self.unanimous("a", "b") * 3 + [("a", "x-Z", "j1", "b"), ("x-Z", "a", "j1", "a"),
                                                ("a", "x-Z", "j2", "b"), ("x-Z", "a", "j2", "a")] \
            + self.unanimous("b", "x-Z")
        w, r = self.run_decide(pairs, ["a", "b", "x-Z"], {"x-Z"})
        self.assertIsNone(w)

    def run_decide_stats(self, pairs, clean, baselines=set()):
        outs = scores.outcomes(pairs)
        st = scores.bradley_terry(clean, outs)
        judges = {j for *_, j, _ in pairs}
        pj = {j: scores.bradley_terry(clean, [o for o in outs if o[3] == j]) for j in judges}
        return scores.decide(clean, st, outs, pj, baselines,
                             stats=scores.agreement_stats(pairs))

    def test_position_biased_panel_refuses(self):
        # both judges vote the same letter in both A/B orders: order-consistency
        # is 0 - position noise, not judgment - and the ranking is refused
        pairs = [("a", "b", "j1", "a"), ("b", "a", "j1", "a"),
                 ("a", "b", "j2", "a"), ("b", "a", "j2", "a")]
        w, r = self.run_decide_stats(pairs, ["a", "b"])
        self.assertIsNone(w)
        self.assertIn("judges not reliable", r)
        self.assertIn("order-consistency 0%", r)
        self.assertIn("50%", r)  # the floor is stated in the refusal

    def test_split_panel_refuses_on_agreement(self):
        # two individually consistent judges who always disagree with each
        # other: order-consistency is 1.0, but judge agreement is 0 - the
        # panel is not reliable, and the refusal names the agreement floor
        pairs = [("a", "b", "j1", "a"), ("b", "a", "j1", "b"),
                 ("a", "b", "j2", "b"), ("b", "a", "j2", "a")]
        w, r = self.run_decide_stats(pairs, ["a", "b"])
        self.assertIsNone(w)
        self.assertIn("judges not reliable", r)
        self.assertIn("judge agreement 0%", r)

    def test_reliable_panel_unchanged(self):
        # high agreement: the floor does not fire, the winner stands
        w, r = self.run_decide_stats(self.unanimous("a", "b"), ["a", "b"])
        self.assertEqual(w, "a")

    def test_no_complete_pairs_skips_the_floor(self):
        # None means "no data", not "low agreement": a panel with no complete
        # A/B pair is not refused on reliability
        st = {"order_consistency": None, "position_a_rate": None, "judge_agreement": None}
        outs = scores.outcomes([("a", "b", "j1", "a"), ("b", "a", "j1", "b")])
        strength = scores.bradley_terry(["a", "b"], outs)
        pj = {"j1": scores.bradley_terry(["a", "b"], outs)}
        w, r = scores.decide(["a", "b"], strength, outs, pj, set(), stats=st)
        self.assertEqual(w, "a")


# ---------- stylometry ----------

class TestStylometry(unittest.TestCase):
    def test_dash_profile_mixed(self):
        self.assertFalse(scores.dash_profile("a \u2014 b \u2014 c")["mixed"])
        self.assertTrue(scores.dash_profile("a \u2014 b - c")["mixed"])
        self.assertIn("mixed-dashes", scores.stylometry("a \u2014 b - c")["flags"])

    def test_convergence(self):
        mean, sims = scores.convergence({"a": "the cat sat on the mat", "b": "the cat sat on the mat",
                                         "c": "completely different words here now"})
        self.assertEqual(sims[("a", "b")], 1.0)
        self.assertLess(sims[("a", "c")], 0.3)
        self.assertIsNotNone(mean)
        self.assertEqual(scores.convergence({"a": "x"}), (None, {}))

    def test_senlen_cv(self):
        self.assertEqual(scores.senlen_cv(""), 0.0)
        self.assertEqual(scores.senlen_cv("One two three. One two three."), 0.0)
        self.assertGreater(scores.senlen_cv("One. One two three four five six seven eight nine."), 0.5)

    def test_tokens_keep_accents(self):
        self.assertEqual(scores._tokens("Ménilmontant café"), ["ménilmontant", "café"])

    def test_word_echo_flags_close_repetition(self):
        self.assertEqual(scores.word_echo("She drew off her glove and drew up her veil"),
                         ["drew"])
        self.assertIn("word-echo:drew", scores.stylometry(
            "She drew off her glove and drew up her veil")["flags"])

    def test_word_echo_ignores_stopwords_and_short(self):
        self.assertEqual(scores.word_echo("the cat and the dog and the mouse at the door"), [])
        self.assertEqual(scores.word_echo("no repetition here"), [])

    def test_word_echo_distance_respected(self):
        # same word reappearing beyond the window is not an echo
        self.assertEqual(scores.word_echo("apricot orange plum pear fig date kiwi apricot"), [])

    def test_gate_flips_detects_no_to_yes_rerun(self):
        d = tempfile.mkdtemp()
        tmpfile(d, "c--mm.md", "Q01|No|first read\nQ02|Yes|\n")
        tmpfile(d, "c--mm-r2.md", "Q01|Yes|second read\nQ02|Yes|\n")
        tmpfile(d, "c--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        flips = scores.gate_flips(scores.gate_files(d, "c"))
        self.assertEqual(flips, {1: {"mm"}})

    def test_gate_flips_no_poison_when_no_flip(self):
        d = tempfile.mkdtemp()
        tmpfile(d, "c--mm.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(d, "c--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        self.assertEqual(scores.gate_flips(scores.gate_files(d, "c")), {})


# ---------- mutants ----------

class TestMutants(unittest.TestCase):
    def test_split_and_key(self):
        d = tempfile.mkdtemp()
        raw = tmpfile(d, "raw.md", "=== M1 ===\nvariant one\n=== M2 ===\nvariant two\n"
                                   "=== KEY ===\nM1|neg flipped\nM2|term swapped\n")
        out = os.path.join(d, "out")
        self.assertEqual(scores.split_mutants(raw, out), ["m1.md", "m2.md", "KEY.md"])
        with open(os.path.join(out, "m2.md")) as f:
            self.assertEqual(f.read(), "variant two\n")
        self.assertEqual(scores.load_key(os.path.join(out, "KEY.md")),
                         {"m1": "neg flipped", "m2": "term swapped"})

    def test_expected_channel_and_omitted(self):
        self.assertEqual(scores.expected_channel('x|expects: "forfaiture"'), "forfaiture")
        self.assertEqual(scores.expected_channel("x|expects: coverage"), "coverage")
        self.assertEqual(scores.expected_channel("x|expects: Q20"), "Q20")   # legacy ordinal
        self.assertIsNone(scores.expected_channel("no tag here"))
        self.assertTrue(scores.key_omitted("omitted: the text carries no definite fault"))
        self.assertFalse(scores.key_omitted("a real planted fault"))

    def test_resolve_expect(self):
        qs = [(1, "QG", "Is forfaiture rendered as breach of trust?"), (2, "QQ", "style point")]
        self.assertEqual(scores.resolve_expect(qs, "forfaiture"), (1, None))
        self.assertEqual(scores.resolve_expect(qs, "coverage"), ("coverage", None))
        self.assertEqual(scores.resolve_expect(qs, "Q01"), (1, None))
        n, err = scores.resolve_expect(qs, "Q02")            # a QQ question
        self.assertIsNone(n)
        self.assertIn("not a gate question", err)
        n, err = scores.resolve_expect(qs, "nothing here at all")   # matches no question
        self.assertIsNone(n)
        self.assertIn("matches no gate question", err)

    def test_merge_carry_is_monotonic(self):
        # a qlist re-run must never drop an already-approved question
        d = tempfile.mkdtemp()
        core = tmpfile(d, "core.md", "QG|core one\n")
        prev = tmpfile(d, "prev.md", "Q01|QG|core one\nQ02|QG|kept question\n")
        sugg = tmpfile(d, "sugg.md", "QG|new question\n")
        out = os.path.join(d, "merged.md")
        r = run_scores("merge", core, sugg, out, "--carry", prev)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        txt = open(out, encoding="utf-8").read()
        self.assertIn("kept question", txt)          # carried, not dropped
        self.assertIn("new question", txt)           # new suggestion added
        self.assertEqual(txt.count("core one"), 1)   # core question not duplicated

    def test_subprocess_accepts_eight_and_five(self):
        d = tempfile.mkdtemp()
        for n in (8, 5):
            body = "".join(f"=== M{i} ===\nvariant {i}\n" for i in range(1, n + 1))
            body += "=== KEY ===\n" + "".join(f"M{i}|x\n" for i in range(1, n + 1))
            raw = tmpfile(d, f"raw{n}.md", body)
            r = run_scores("split-mutants", raw, os.path.join(d, f"out{n}"))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_subprocess_caps_the_kept_set(self):
        """MUTANTS_MAX trims a canary's set: 8 faults all caught 3/3 on the
        a small fixture run, so 4 demonstrate the same discrimination for half
        the judge calls. The cap must trim the KEY too, or calib sees a KEY
        mutant with no verdicts and fails the run for a fault nobody planted."""
        d = tempfile.mkdtemp()
        body = "".join(f"=== M{i} ===\nvariant {i}\n" for i in range(1, 9))
        body += "=== KEY ===\n" + "".join(f"M{i}|x{i}\n" for i in range(1, 9))
        raw = tmpfile(d, "raw8.md", body)
        out = os.path.join(d, "capped")
        r = run_scores("split-mutants", raw, out, "--max", "4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(f for f in os.listdir(out) if f.startswith("m")),
                         [f"m{i}.md" for i in range(1, 5)])
        self.assertEqual(sorted(scores.load_key(os.path.join(out, "KEY.md"))),
                         ["m1", "m2", "m3", "m4"])
        self.assertIn("kept 4 of 8", r.stdout)

    def test_subprocess_rejects_a_bad_cap(self):
        d = tempfile.mkdtemp()
        raw = tmpfile(d, "raw.md", "=== M1 ===\nv\n=== KEY ===\nM1|x\n")
        r = run_scores("split-mutants", raw, os.path.join(d, "o"), "--max", "0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--max needs a positive number", r.stdout + r.stderr)

    def test_subprocess_rejects_truncated(self):
        d = tempfile.mkdtemp()
        body = "".join(f"=== M{i} ===\nvariant {i}\n" for i in range(1, 5))
        body += "=== KEY ===\n" + "".join(f"M{i}|x\n" for i in range(1, 5))
        raw = tmpfile(d, "raw4.md", body)
        r = run_scores("split-mutants", raw, os.path.join(d, "out4"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("5-8 mutants", r.stdout + r.stderr)


# ---------- subprocess: calib + pick ----------

def run_scores(*args):
    return subprocess.run([sys.executable, str(SCORES), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


class TestNumberSentencesSubprocess(unittest.TestCase):
    def test_splits_and_numbers_sentences(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "Froides, noires. Les châtaignes grillées! "
                                    "Grillaient-elles ? Oui\u2026")
        out = os.path.join(d, "numbered.md")
        r = run_scores("number-sentences", src, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = open(out, encoding="utf-8").read().splitlines()
        self.assertEqual(lines, ["S1: Froides, noires.", "S2: Les châtaignes grillées!",
                                 "S3: Grillaient-elles ?", "S4: Oui\u2026"])


class TestAlignment(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_status_needs_majority(self):
        # MISSING on S2 by two of three judges; CHANGED on S3 by only one -> excluded
        tmpfile(self.d, "c--mm.md", "S1|OK|\nS2|MISSING|\nS3|CHANGED|swapped\n")
        tmpfile(self.d, "c--mimo.md", "S1|OK|\nS2|MISSING|\nS3|OK|\n")
        tmpfile(self.d, "c--gem.md", "S1|OK|\nS2|OK|\nS3|OK|\n")
        self.assertEqual(scores.alignment_status(self.d, "c"), {2: ["mimo", "mm"]})

    def test_lone_judge_excluded(self):
        tmpfile(self.d, "c--mm.md", "S1|MISSING|\n")
        tmpfile(self.d, "c--mimo.md", "S1|OK|\n")
        tmpfile(self.d, "c--gem.md", "S1|OK|\n")
        self.assertEqual(scores.alignment_status(self.d, "c"), {})

    def test_min_judges_override(self):
        tmpfile(self.d, "c--mm.md", "S1|MISSING|\n")
        tmpfile(self.d, "c--mimo.md", "S1|OK|\n")
        tmpfile(self.d, "c--gem.md", "S1|OK|\n")
        self.assertEqual(scores.alignment_status(self.d, "c", min_judges=1), {1: ["mm"]})

    def test_missing_dir(self):
        self.assertEqual(scores.alignment_status(os.path.join(self.d, "nope"), "c"), {})


class TestCheckIds(unittest.TestCase):
    """check-ids: the exact, unique ID set a verdict file must contain, so a
    repeated ID cannot mask a missing one and slip past a line-count check."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.sent = tmpfile(self.d, "sent.md", "S1: one\nS2: two\nS3: three\n")

    def run_it(self, verdict, spec=None):
        v = tmpfile(self.d, "v.md", verdict)
        return run_scores("check-ids", v, spec or f"sentence:{self.sent}")

    def test_exact_set_passes(self):
        r = self.run_it("S1|OK|\nS2|MISSING|\nS3|OK|\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_duplicate_masking_a_missing_id_fails(self):
        # S1 twice, S2 never: line count is still 3, but S2 went unchecked
        r = self.run_it("S1|OK|\nS1|MISSING|\nS3|OK|\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("repeated: S1", r.stdout)
        self.assertIn("missing: S2", r.stdout)

    def test_extra_id_fails(self):
        r = self.run_it("S1|OK|\nS2|OK|\nS3|OK|\nS4|OK|\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected: S4", r.stdout)

    def test_missing_id_fails(self):
        r = self.run_it("S1|OK|\nS3|OK|\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing: S2", r.stdout)

    def test_qg_kind_uses_question_tier(self):
        q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QQ|b\nQ03|QG|c\n")
        v = tmpfile(self.d, "vq.md", "Q01|Yes|\nQ03|No|x\n")
        r = run_scores("check-ids", v, f"qg:{q}")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # a QG question omitted must fail, even though a QQ line is present
        v2 = tmpfile(self.d, "vq2.md", "Q01|Yes|\nQ02|Yes|\n")
        r2 = run_scores("check-ids", v2, f"qg:{q}")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("missing: Q3", r2.stdout)
        self.assertNotIn("unexpected: Q2", r2.stdout)

    def test_qg_tolerates_extra_qq_but_not_a_repeated_gate(self):
        q = tmpfile(self.d, "q3.md", "Q01|QG|a\nQ02|QQ|b\nQ03|QG|c\n")
        # extra QQ verdict, every QG exactly once -> accepted
        v = tmpfile(self.d, "vq3.md", "Q01|Yes|\nQ02|Yes|\nQ03|Yes|\n")
        self.assertEqual(run_scores("check-ids", v, f"qg:{q}").returncode, 0)
        # a repeated gate verdict is a fault
        v2 = tmpfile(self.d, "vq4.md", "Q01|Yes|\nQ01|No|x\nQ02|Yes|\nQ03|Yes|\n")
        r = run_scores("check-ids", v2, f"qg:{q}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("repeated: Q1", r.stdout)

    def test_status_flag_rejects_an_unrecognised_status(self):
        # The ID is present, but the status word is one the parser drops. Without
        # --status the file passes; with it, the line is treated as missing.
        v = tmpfile(self.d, "vbad.md", "S1|OK|\nS2|BOGUS|\nS3|OK|\n")
        self.assertEqual(run_scores("check-ids", v, f"sentence:{self.sent}").returncode, 0)
        r = run_scores("check-ids", v, f"sentence:{self.sent}", "--status")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing: S2", r.stdout)

    def test_change_kind(self):
        ch = tmpfile(self.d, "ch.md", "C01|OLD: a || NEW: b\nC02|OLD: c || NEW: d\n")
        v = tmpfile(self.d, "vc.md", "C01|OK|\nC02|ADDED|\n")
        self.assertEqual(run_scores("check-ids", v, f"change:{ch}").returncode, 0)

    def test_answer_and_compare_kinds_require_the_full_set(self):
        q = tmpfile(self.d, "q.md", "Q1: what?\nQ2: who?\n")
        a = tmpfile(self.d, "a.md", "Q1: red\nQ2: Laura\n")
        self.assertEqual(run_scores("check-ids", a, f"answer:{q}").returncode, 0)
        c = tmpfile(self.d, "c.md", "Q1|SAME|\nQ2|DIFF|A: x / B: y\n")
        self.assertEqual(run_scores("check-ids", c, f"compare:{q}").returncode, 0)
        short = tmpfile(self.d, "short.md", "Q1: red\n")
        r = run_scores("check-ids", short, f"answer:{q}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing: Q2", r.stdout)
        dup = tmpfile(self.d, "dup.md", "Q1: red\nQ1: blue\nQ2: Laura\n")
        r = run_scores("check-ids", dup, f"answer:{q}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("repeated: Q1", r.stdout)


class TestSplitEmbedded(unittest.TestCase):
    """A model that drops the newline between two records must not make a
    complete answer read as a missing one."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_merged_reader_records_are_split(self):
        f = tmpfile(self.d, "a.md", "RQ5|ANSWER: five|BASIS: x RQ6|ANSWER: six|BASIS: y\n")
        r = run_scores("split-embedded", f, r"RQ[0-9]+\|")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(open(f, encoding="utf-8").read(),
                         "RQ5|ANSWER: five|BASIS: x\nRQ6|ANSWER: six|BASIS: y\n")

    def test_idempotent(self):
        f = tmpfile(self.d, "b.md", "RQ1|ANSWER: one|BASIS: x\n")
        run_scores("split-embedded", f, r"RQ[0-9]+\|")
        self.assertEqual(open(f, encoding="utf-8").read(), "RQ1|ANSWER: one|BASIS: x\n")

    def test_reader_ids_complete_after_split(self):
        q = tmpfile(self.d, "q.md", "RQ1|Q: one|MUST SAY: x|KEY: x\nRQ2|Q: two|MUST SAY: y|KEY: y\n")
        f = tmpfile(self.d, "a.md", "RQ1|ANSWER: x|BASIS: x RQ2|ANSWER: y|BASIS: y\n")
        self.assertEqual(run_scores("check-ids", f, f"reader:{q}").returncode, 1)
        run_scores("split-embedded", f, r"RQ[0-9]+\|")
        self.assertEqual(run_scores("check-ids", f, f"reader:{q}").returncode, 0)


class TestRefusalOverride(unittest.TestCase):
    """A refusal is never agreement. An answer that says the text does not state
    the fact cannot be SAME as an answer that states it, however many words the
    two happen to share. This is the earlier-run hangar case, in miniature."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.fq = os.path.join(self.d, "fq")
        os.makedirs(self.fq)

    def seed(self, alias, cand, truth):
        tmpfile(self.fq, alias + ".ans.md", cand)
        tmpfile(self.fq, "answers-source.md", truth)
        tmpfile(self.fq, alias + ".cmp.md", "Q1|SAME|\n")
        tmpfile(self.fq, "questions.md", "1. Where was the helicopter?\n")

    def test_declining_answer_overrides_same(self):
        self.seed("a",
                  "Q1: the text places him in a hangar; the helicopter's own "
                  "location is not stated\n",
                  "Q1: in a hangar of the U.S. Air Forces\n")
        self.assertEqual(scores.factqa_miss(self.fq, "a"), [1])

    def test_both_stating_the_fact_stays_same(self):
        self.seed("b",
                  "Q1: in a hangar belonging to the US Air Force\n",
                  "Q1: in a hangar of the U.S. Air Forces\n")
        self.assertEqual(scores.factqa_miss(self.fq, "b"), [])

    def test_source_refusal_alone_does_not_override(self):
        # The source refusing means there is no truth to contradict. That case is
        # handled by the source-agreement exclusion, not here.
        self.seed("c", "Q1: in a hangar\n", "Q1: NOT COVERED\n")
        self.assertEqual(scores.factqa_miss(self.fq, "c"), [])

    def test_wh_decline_of_a_detail_the_source_lacks_stays_same(self):
        # The source answer does not name the object either, so the candidate's
        # note that the detail is unstated agrees with it; both comparison runs
        # said SAME. This is the Q15 shape.
        self.seed("d",
                  "Q1: The text does not say whom he was ordered to look at; "
                  "he looked\n",
                  "Q1: ordered to look - he looked\n")
        self.assertEqual(scores.factqa_miss(self.fq, "d"), [])

    def test_passive_wh_decline_of_an_unstated_detail_stays_same(self):
        # The same Q15 shape in the passive voice ("whom/what ... is not
        # stated"), which is the phrasing the override used to reject.
        self.seed("h",
                  "Q1: He looked - whom/what he was ordered to look at is not "
                  "stated\n",
                  "Q1: ordered to look - he looked\n")
        self.assertEqual(scores.factqa_miss(self.fq, "h"), [])

    def test_passive_wh_decline_about_a_source_specific_still_overrides(self):
        # The passive form does not blanket-exempt: the source names the
        # air force, the candidate only says "which hangar", so it denies a
        # detail the source states.
        self.seed("i",
                  "Q1: in a hangar, but which hangar he is in is not stated\n",
                  "Q1: in a hangar of the U.S. Air Forces\n")
        self.assertEqual(scores.factqa_miss(self.fq, "i"), [1])

    def test_wh_decline_with_a_source_specific_still_overrides(self):
        # The source gives a specific (U.S. Air Forces) the candidate does not
        # carry: declining "which hangar" denies what the source states.
        self.seed("e",
                  "Q1: it places him in a hangar, but the text does not say "
                  "which hangar\n",
                  "Q1: in a hangar of the U.S. Air Forces\n")
        self.assertEqual(scores.factqa_miss(self.fq, "e"), [1])

    def test_that_clause_denial_stays_an_override(self):
        self.seed("f",
                  "Q1: the text does not state that he looked\n",
                  "Q1: ordered to look - he looked\n")
        self.assertEqual(scores.factqa_miss(self.fq, "f"), [1])

    def test_definite_np_decline_overrides_even_when_words_overlap(self):
        # Containment alone must not exempt a definite-NP refusal: the answer
        # echoes the source phrase and still says its location is not stated.
        self.seed("g",
                  "Q1: in a hangar of the U.S. Air Forces, but its location "
                  "is not stated\n",
                  "Q1: in a hangar of the U.S. Air Forces\n")
        self.assertEqual(scores.factqa_miss(self.fq, "g"), [1])


class TestRulings(unittest.TestCase):
    """Every brief decision must be cited by a question, or say 'waived:'. Token
    overlap was tried first and lied: the earlier-run hangar ruling looked covered because
    the word Curt appears in a question about a different ruling."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def brief(self, *lines):
        return tmpfile(self.d, "b.md", "\n".join(lines) + "\n")

    def test_uncited_ruling_is_reported(self):
        b = self.brief("- [R1] The hangar attaches to the helicopter, not Curt.")
        gap = scores.uncovered_rulings(b, "Q01|QG|nothing here (R2)")
        self.assertEqual([rid for rid, _l in gap], [1])

    def test_cited_ruling_passes(self):
        b = self.brief("- [R1] The hangar attaches to the helicopter.")
        self.assertEqual(scores.uncovered_rulings(b, "Q01|QG|the hangar (R1)"), [])

    def test_one_question_may_cite_several(self):
        b = self.brief("- [R1] one decision here", "- [R2] another decision here")
        self.assertEqual(scores.uncovered_rulings(b, "Q01|QG|both (R1,R2)"), [])

    def test_waived_ruling_is_not_a_gap(self):
        b = self.brief("- [R1] present tense, waived: style only, no check possible")
        self.assertEqual(scores.uncovered_rulings(b, "Q01|QG|none"), [])

    def test_keep_pin_ruled_by_the_idiom_audit_is_not_a_gap(self):
        # A keep-pin can have no question: its check is the idiom gate, which
        # refuses a polished text whose pinned span has gone. The audit's
        # RULED|Rn disposition is the citation.
        b = self.brief('- [R1] Keep "that crowned them" for the coals.')
        disp = tmpfile(self.d, "disp.md", "IDIOM03|RULED|R1\n")
        self.assertEqual(scores.uncovered_rulings(
            b, "Q01|QG|unrelated", idiom_dispositions=disp), [])
        gap = scores.uncovered_rulings(b, "Q01|QG|other (R9)")
        self.assertEqual([r for r, _l in gap], [1])

    def test_a_ruled_disposition_does_not_cover_a_different_ruling(self):
        b = self.brief('- [R1] one decision', '- [R2] another decision')
        disp = tmpfile(self.d, "disp2.md", "IDIOM01|RULED|R2\n")
        self.assertEqual([r for r, _l in scores.uncovered_rulings(
            b, "Q01|QG|none", idiom_dispositions=disp)], [1])

    def test_ruling_outside_the_idiom_gate_cannot_be_covered_by_a_disposition(self):
        # Only a keep-pin's span is enforced at publish; a FREE finding's
        # disposition says nothing about a ruling the idiom gate never reads.
        b = self.brief('- [R1] Keep "that crowned them" for the coals.')
        disp = tmpfile(self.d, "disp3.md", "IDIOM03|FIXED|P5\n")
        self.assertEqual([r for r, _l in scores.uncovered_rulings(
            b, "Q01|QG|none", idiom_dispositions=disp)], [1])

    def test_tagging_is_idempotent_and_numbered(self):
        b = self.brief("- first decision of the brief", "- second decision of the brief")
        self.assertEqual(run_scores("rulings-tag", b).returncode, 0)
        once = open(b, encoding="utf-8").read()
        self.assertIn("[R1]", once)
        self.assertIn("[R2]", once)
        self.assertEqual(run_scores("rulings-tag", b).returncode, 0)
        self.assertEqual(open(b, encoding="utf-8").read(), once)


class TestCheckBrief(unittest.TestCase):
    """A brief with no numbered decisions is invisible to the coverage checks:
    rulings reports an empty gap list. A freshly drafted brief had none."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def brief(self, text):
        return tmpfile(self.d, "b.md", text)

    def test_numbered_decisions_pass(self):
        b = self.brief(
            "# Brief\n\n- [R1] Keep la Blanchotte as a by-name.\n"
            "- [R2] Noon is the noon meal.\n\n"
            "| FR item | DECISION | NOTE | INFER |\n|---|---|---|---|\n"
            "| `la Blanchotte` | MARK | keep it | a village by-name, not a surname |\n")
        r = run_scores("check-brief", b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 numbered decision(s)", r.stdout)

    def test_untagged_brief_is_refused(self):
        r = run_scores("check-brief", self.brief("# Brief\n\nNo tags anywhere.\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no numbered decisions", r.stderr)

    def test_duplicate_id_is_refused(self):
        r = run_scores("check-brief", self.brief(
            "- [R1] one decision\n- [R1] another decision\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("duplicate", r.stderr)

    def test_gap_is_refused(self):
        r = run_scores("check-brief", self.brief(
            "- [R1] one decision\n- [R3] a third decision\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing id(s): R2", r.stderr)

    def test_mark_row_without_infer_is_refused(self):
        r = run_scores("check-brief", self.brief(
            "- [R1] keep the name\n\n"
            "| FR item | DECISION | NOTE |\n|---|---|---|\n"
            "| `la Blanchotte` | MARK | keep it |\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no INFER", r.stderr)


class TestCheckAudience(unittest.TestCase):
    """An audience note is an input to the brief. If it is attached and the brief
    never cites it, every downstream check can pass while the register ignores
    the reader the note named."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.aud = tmpfile(self.d, "audience.md",
                           "# Audience\n\nContemporary readers; no footnotes.\n")

    def brief(self, text):
        return tmpfile(self.d, "brief.md", text)

    def test_numbered_audience_decision_passes(self):
        b = self.brief(
            "- [R1] Audience: contemporary readers; no footnotes, no fake archaism.\n"
            "- [R2] Names are kept as they are.\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("R1 pins the audience", r.stdout)

    def test_brief_without_audience_decision_is_refused(self):
        b = self.brief("- [R1] Names are kept as they are.\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no numbered Audience decision", r.stderr)

    def test_waived_audience_decision_is_refused(self):
        b = self.brief(
            "- [R1] Audience: contemporary readers (waived: not needed).\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 2)
        self.assertIn("waived", r.stderr)

    def test_missing_audience_note_is_an_error(self):
        b = self.brief("- [R1] Audience: contemporary readers; no footnotes.\n")
        r = run_scores("check-audience", b, os.path.join(self.d, "missing.md"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing audience note", r.stderr)

    def test_unrelated_mention_does_not_pin_the_audience(self):
        # The match must be anchored to the decision label: a waived Audience
        # decision next to an unrelated ruling that happens to say "audience:"
        # used to read as a live pin, and the attached note was unenforced.
        b = self.brief(
            "- [R1] Audience: contemporary readers (waived: not needed).\n"
            "- [R2] Do not address the audience: the narrator speaks past it.\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 2)
        self.assertIn("waived", r.stderr)

    def test_contentless_audience_decision_is_refused(self):
        b = self.brief("- [R1] Audience:\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no consequence", r.stderr)

    def test_bold_labelled_audience_decision_passes(self):
        b = self.brief(
            "- [R1] **Audience:** contemporary readers; no footnotes.\n"
            "- [R2] Names are kept as they are.\n")
        r = run_scores("check-audience", b, self.aud)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("R1 pins the audience", r.stdout)


class TestVoiceSpans(unittest.TestCase):
    """fix-gate checks the flagged wording is gone, not just that the card is
    self-consistent. A repair that swaps one flat tag for another passes the
    consistency sweep, which is how an earlier run lost its register with every check green."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_spans_are_listed_in_order(self):
        f = tmpfile(self.d, "v.md",
                    '## V4 [R9]: flat\nSPAN: "I say"\nRULED: "say I"\n'
                    '## V8 [R11]: flat\nSPAN: "he walks"\nRULED: "walks he"\n')
        r = run_scores("voice-spans", f)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split("\n")[:2], ["I say", "he walks"])

    def test_no_spans_exits_nonzero(self):
        f = tmpfile(self.d, "v2.md", "OK V1\nOK V2\n")
        r = run_scores("voice-spans", f)
        self.assertEqual(r.returncode, 1)

    def test_quoted_span_keeps_inner_punctuation(self):
        f = tmpfile(self.d, "v3.md", 'SPAN: "Quite an exploit, that"\n')
        r = run_scores("voice-spans", f)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "Quite an exploit, that")


class TestVoiceMerge(unittest.TestCase):
    """Three unstable judges must not become one confident fault. A rule fails
    only on a majority; a tie is disputed and treated as passing."""

    CARD = "V1 [R7] UK English.\nV2 [R9] Inverted tags: \"croak I\".\n"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.card = tmpfile(self.d, "card.md", self.CARD)
        self.fault = ('## V2 [R9]: tag not inverted\nSPAN: "I say nothing"\n'
                      'RULED: "croak I"\nWHY: flat.\n')
        self.ok = "OK V1\nOK V2\n"

    def merge(self, *bodies):
        for i, b in enumerate(bodies):
            tmpfile(self.d, f"a.voice--j{i}.md", b)
        out = os.path.join(self.d, "merged.md")
        r = run_scores("voice-merge", self.d, self.card, out, "--alias", "a")
        if not os.path.exists(out):
            return r, ""
        with open(out, encoding="utf-8") as fh:
            return r, fh.read()

    def test_majority_fault_survives(self):
        r, body = self.merge(self.fault, self.fault, self.ok)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("## V2", body)
        self.assertNotIn("OK V2", body)

    def test_one_voice_out_of_three_is_disputed_not_a_fault(self):
        # the measured failure: a single call flagged V4, the panel did not.
        r, body = self.merge(self.fault, self.ok, self.ok)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("## V2", body)
        self.assertIn("OK V2", body)
        self.assertIn("DISPUTED", body)


class TestVoiceConsistency(unittest.TestCase):
    """Model-free: a card form and its plain opposite in one text is a
    contradiction, whatever any judge says."""

    CARD = "V4 [R9] Inverted tags: \"croak I\", never \"I croaked\".\n"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.card = tmpfile(self.d, "card.md", self.CARD)

    def run_on(self, text):
        c = tmpfile(self.d, "c.md", text)
        out = os.path.join(self.d, "o.md")
        return run_scores("voice-consistency", self.card, c, out), out

    def test_both_forms_is_a_fault(self):
        r, out = self.run_on("\u201cUp!\u201d croak I. Later: I croak nothing.\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("croak I", open(out, encoding="utf-8").read())

    def test_one_form_is_clean(self):
        # only the ruled inversion appears; no plain "I croak" anywhere.
        r, out = self.run_on("\u201cUp!\u201d croak I, then croak I once more.\n")
        self.assertEqual(r.returncode, 0)

    def test_absent_form_is_clean(self):
        r, _out = self.run_on("Nobody speaks here.\n")
        self.assertEqual(r.returncode, 0)


class TestVoiceCheck(unittest.TestCase):
    """voice-check guards the voice diagnoser: a flag is usable only when its
    span exists in the text, its rule is numbered in the brief, and every rule
    in the pinned card gets exactly one verdict. Without that a diagnoser can
    invent faults and the repairer will chase prose that is not there."""

    CARD = ("V1 [R7] UK English throughout.\n"
            "V2 [R9] Inverted tags: \"croak I\".\n")
    BRIEF = "- [R7] **Variety.** UK English.\n- [R9] **Tags.** Inverted, \"croak I\".\n"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.card = tmpfile(self.d, "card.md", self.CARD)
        self.brief = tmpfile(self.d, "brief.md", self.BRIEF)
        self.cand = tmpfile(self.d, "c.md",
                            "\u201cVery clever,\u201d I croak.\nI say nothing.\n")

    def check(self, flags):
        f = tmpfile(self.d, "f.md", flags)
        return run_scores("voice-check", f, self.cand, self.brief, self.card)

    def test_full_sweep_with_a_true_fault_passes(self):
        r = self.check('OK V1\n## V2 [R9]: tag not inverted\n'
                       'SPAN: "I say nothing"\nRULED: "croak I"\nWHY: flat.\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 rule(s) judged, 1 fault", r.stdout)

    def test_a_skipped_rule_is_refused(self):
        # the failure mode this guards: a diagnoser that reads only the first
        # few rules and calls the text clean.
        r = self.check('OK V1\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("V2: no verdict", r.stderr)

    def test_a_rule_judged_twice_is_refused(self):
        r = self.check('OK V1\nOK V1\nOK V2\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("judged 2 times", r.stderr)

    def test_a_span_that_is_not_in_the_text_is_refused(self):
        r = self.check('OK V1\n## V2 [R9]: x\nSPAN: "words that are absent"\n'
                       'RULED: "croak I"\nWHY: y.\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("SPAN not found", r.stderr)

    def test_typography_does_not_hide_a_true_span(self):
        # a diagnoser retypes a curly quote as ASCII; that must still match.
        r = self.check('## V1 [R7]: x\nSPAN: "Very clever," I croak.\n'
                       'RULED: "UK English"\nWHY: y.\nOK V2\n')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_invented_rule_is_refused(self):
        r = self.check('OK V1\n## V2 [R9]: x\nSPAN: "I say nothing"\n'
                       'RULED: "must rhyme internally"\nWHY: y.\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("shares no wording", r.stderr)

    def test_a_rule_the_brief_does_not_number_is_refused(self):
        r = self.check('OK V1\n## V2 [R99]: x\nSPAN: "I say nothing"\n'
                       'RULED: "croak I"\nWHY: y.\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not number", r.stderr)

    def test_none_is_clean(self):
        r = self.check("NONE\n")
        self.assertEqual(r.returncode, 0, r.stderr)


class TestPolicyCheck(unittest.TestCase):
    """A question may not demand a homophone the inventions table waives.

    an earlier run lost two gate rounds to Q37 asking for homophony while the table pinned
    the Plume row as `free`. Two approved artefacts disagreed, so one judge had
    to vote No and the candidate could never settle.
    """

    HEAD = ("| SOURCE | PINNED ENGLISH | SOUND | JOKE | SCORE | MECHANISM | FUNNY | JOKE PHRASE |\n"
            "|---|---|---|---|---|---|---|---|\n")

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def inv(self, mech, src="Plume-dans-le-prose"):
        return tmpfile(self.d, f"inv-{mech}.md", self.HEAD +
                       f"| {src} | Chief X | sound | joke | 0.10 | {mech} | 1pt | - |\n")

    def q(self, text):
        return tmpfile(self.d, "q.md", text)

    def test_free_row_plus_homophone_question_conflicts(self):
        r = run_scores("policy-check",
                       self.q("Q01|QG|The name is a homophone of Plume-dans-le-prose. (R12)\n"),
                       self.inv("free"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("pinned free", r.stderr)

    def test_homophone_row_is_consistent(self):
        r = run_scores("policy-check",
                       self.q("Q01|QG|The name is a homophone of Plume-dans-le-prose. (R12)\n"),
                       self.inv("homophone"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_explicit_waiver_is_consistent(self):
        r = run_scores("policy-check",
                       self.q("Q01|QG|The name lands as a joke but need not be a homophone "
                              "of Plume-dans-le-prose. (R12)\n"),
                       self.inv("free"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_blend_row_is_not_waived(self):
        # A blend is audible by construction, so demanding the pun is fair.
        r = run_scores("policy-check",
                       self.q("Q01|QG|The name is a homophone of Plume-dans-le-prose. (R12)\n"),
                       self.inv("blend"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_table_is_consistent(self):
        r = run_scores("policy-check", self.q("Q01|QG|anything\n"),
                       os.path.join(self.d, "absent.md"))
        self.assertEqual(r.returncode, 0, r.stderr)


class TestMarkInfer(unittest.TestCase):
    """A MARK decision keeps a French word, so it must declare what the reader
    still has to understand. an earlier run shipped `commissaire` MARK with the note "context
    = the narrator's rank" and nothing in the text ever said he was a police
    officer, so the reader probe failed at publish."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def rows(self, body):
        b = tmpfile(self.d, "brief.md", "# Brief\n\n" + body)
        return scores.mark_rows(b)

    def test_mark_row_with_infer_is_read(self):
        rows = self.rows("| commissaire | MARK | italicise | INFER: he is a senior police officer |\n")
        self.assertEqual(rows, [("commissaire", "italicise",
                                 "INFER: he is a senior police officer")])

    def test_mark_without_infer_is_named(self):
        b = tmpfile(self.d, "b2.md", "| commissaire | MARK | italicise at first use |\n")
        self.assertEqual(scores.mark_rows_without_infer(b), ["commissaire"])

    def test_translate_row_needs_no_infer(self):
        b = tmpfile(self.d, "b3.md", "| calumets | TRANSLATE | peace pipes |\n")
        self.assertEqual(scores.mark_rows_without_infer(b), [])

    def test_obligations_lists_only_rows_with_infer(self):
        b = tmpfile(self.d, "b4.md",
                    "| a | MARK | n | INFER: the narrator holds a rank |\n"
                    "| b | MARK | n | |\n")
        r = run_scores("reader-obligations", b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("a: INFER: the narrator holds a rank", r.stdout)
        self.assertNotIn("b:", r.stdout)

    def test_no_gloss_decision_is_detected(self):
        # The brief's own wording decides, including the qualified forms ("no
        # fair gloss", "no craft gloss") a MARK table actually uses.
        self.assertTrue(scores.mark_row_waives_gloss(
            "Italicise houris; keep Mahomet; no gloss"))
        self.assertTrue(scores.mark_row_waives_gloss("Keep gypsies; no fair gloss"))
        self.assertTrue(scores.mark_row_waives_gloss("Keep Karschi; no craft gloss"))
        self.assertFalse(scores.mark_row_waives_gloss(
            "Italicise doutare; source apposition carries it"))
        self.assertFalse(scores.mark_row_waives_gloss(""))

    def test_deferral_is_detected_separately_from_waiver(self):
        # "context carries"-style notes defer the kept word's sense to the scene
        # instead of refusing a gloss. They are a separate family: the refusal
        # wording keeps its exact behaviour, the deferral wording is curated
        # more gently downstream (only definitional interrogatives drop).
        self.assertTrue(scores.mark_row_defers_gloss(
            "Italicise houris at first use; the paradise context carries it."))
        self.assertTrue(scores.mark_row_defers_gloss(
            "Italicise doutare; source apposition carries it"))
        self.assertTrue(scores.mark_row_defers_gloss(
            "Italicise almées; context supplies the sense"))
        self.assertFalse(scores.mark_row_defers_gloss("Keep gypsies; no fair gloss"))
        self.assertFalse(scores.mark_row_defers_gloss(""))
        self.assertFalse(scores.mark_row_defers_gloss("Keep Italian; gloss if useful"))
        # The waiver matcher stays refusal-only: a deferral note never waives.
        self.assertFalse(scores.mark_row_waives_gloss(
            "Italicise houris at first use; the paradise context carries it."))
        # A note stating a fact about the context is not a deferral either.
        self.assertFalse(scores.mark_row_defers_gloss("context = the narrator's rank"))

    def test_obligations_waive_a_no_gloss_row(self):
        # A MARK row whose decision says "no gloss" has waived its INFER: the
        # brief forbids the text conveying it, so no reader question may demand
        # it. The houris of Mahomet's heaven were once asked of the probe and
        # could only be answered NOT TOLD.
        b = tmpfile(self.d, "b5.md",
                    "| houris | MARK | italicise houris; no gloss | companions of the blessed |\n"
                    "| doutare | MARK | italicise; apposition carries it | a lute |\n")
        r = run_scores("reader-obligations", b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("houris", r.stdout)
        self.assertIn("doutare: a lute", r.stdout)


class TestUntaggedPinnedLiterals(unittest.TestCase):
    """A quoted English rendering stated in prose is a rule no question can cite.
    an earlier run's "Mister Beaumont" lived there, and the text said "Monsieur"."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def check(self, brief_text, terms=""):
        b = tmpfile(self.d, "brief.md", brief_text)
        t = tmpfile(self.d, "terms.txt", terms) if terms else ""
        return [x[0] for x in scores.untagged_pinned_literals(b, open(t, encoding="utf-8").read() if t else "")]

    def test_pinned_rendering_in_prose_is_named(self):
        got = self.check('Address him "Mister Beaumont" throughout.\n')
        self.assertEqual(got, ["Mister Beaumont"])

    def test_french_source_quote_is_not_english(self):
        got = self.check('Keep « "les Viets" » as the source has it, never glossed.\n')
        self.assertEqual(got, [])

    def test_elision_apostrophe_is_not_a_quote(self):
        got = self.check("Places: l'U.S. Air-Forces, La D.C.A. are kept.\n")
        self.assertEqual(got, [])

    def test_literal_enforced_by_terms_needs_no_question(self):
        got = self.check('Render "the Vietnamese" for les Viets.\n', terms="Vietnamese\n")
        self.assertEqual(got, [])

    def test_tagged_ruling_is_not_prose(self):
        got = self.check("- [R26] Use \"Mister Beaumont\" for her address.\n")
        self.assertEqual(got, [])
class TestRulingQuoted(unittest.TestCase):
    """A citation is not a test: a question that says "(R33)" and never names the
    pinned rendering would pass a text saying "Monsieur"."""

    BRIEF = ("- [R33] **Laura's address.** She calls the narrator "
             '"Mister Beaumont" exactly: not "Monsieur".\n'
             "- [R8] **Register.** Keep the collision; no literal pinned here.\n")

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.brief = tmpfile(self.d, "brief.md", self.BRIEF)

    def check(self, text, rid):
        q = tmpfile(self.d, "q.md", text)
        return run_scores("ruling-quoted", q, str(rid), self.brief)

    def test_literal_present_passes(self):
        r = self.check('Q01|QG|Does she say "Mister Beaumont" exactly? (R33)\n', 33)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_citation_without_literal_fails(self):
        r = self.check("Q01|QG|Is Laura's address suitably formal? (R33)\n", 33)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Mister Beaumont", r.stderr)

    def test_ruling_with_no_literal_passes(self):
        r = self.check("Q01|QG|Is the register collision kept? (R8)\n", 8)
        self.assertEqual(r.returncode, 0)

    def test_check_reports_unquoted_citation(self):
        q = tmpfile(self.d, "qs.md", "Q01|QG|Is Laura formal? (R33)\n")
        r = run_scores("rulings-check", self.brief, q)
        self.assertEqual(r.returncode, 2)
        self.assertIn('cites it, never mentions "Mister Beaumont"', r.stderr)

    def test_quoted_citation_is_clean(self):
        # Both rulings cited: an uncited ruling is a different gap (that is
        # uncovered_rulings, asserted elsewhere), not what this test is about.
        q = tmpfile(self.d, "qs.md",
                    'Q01|QG|Does she say "Mister Beaumont" exactly? (R33)\n'
                    'Q02|QG|Is the collision kept? (R8)\n')
        r = run_scores("rulings-check", self.brief, q)
        self.assertEqual(r.returncode, 0, r.stderr)


class TestDedupeVerdict(unittest.TestCase):
    """A verbose judge that echoes every answer and then appends 'repeat not
    permitted' lines is complete, not contradictory. dedupe keeps the first
    verdict per ID so the exact-ID check can pass without inventing a vote."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\n")

    def test_repeats_are_dropped_and_the_first_verdict_kept(self):
        v = tmpfile(self.d, "v.md",
                    "Q01|No|first\nQ02|Yes|ok\n"
                    "Q01|No (repeat not permitted) - see above\n")
        r = run_scores("dedupe-verdict", v, f"qg:{self.q}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 repeated", r.stdout)
        text = open(v, encoding="utf-8").read()
        self.assertEqual(text, "Q01|No|first\nQ02|Yes|ok\n")

    def test_deduped_file_passes_check_ids(self):
        v = tmpfile(self.d, "v2.md", "Q01|No|first\nQ02|Yes|ok\nQ01|No|echo\n")
        run_scores("dedupe-verdict", v, f"qg:{self.q}")
        r = run_scores("check-ids", v, f"qg:{self.q}", "--status")
        self.assertEqual(r.returncode, 0, r.stdout)


class TestAbstainVerdict(unittest.TestCase):
    """A judge that is still malformed after a retry abstains with Maybe on
    every QG: it stays in the denominator but cannot fail the clean parent."""

    def test_writes_a_complete_unique_maybe_set(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "Q01|QG|a\nQ02|QG|b\nQ03|QQ|never\n")
        out = os.path.join(d, "abstain.md")
        r = run_scores("abstain-verdict", q, out, "malformed; abstaining")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = open(out, encoding="utf-8").read()
        self.assertEqual(text,
                         "Q01|Maybe|malformed; abstaining\n"
                         "Q02|Maybe|malformed; abstaining\n")
        c = run_scores("check-ids", out, f"qg:{q}", "--status")
        self.assertEqual(c.returncode, 0, c.stdout)


class TestCheckPair(unittest.TestCase):
    """check-pair: a cached pair file is reusable only with exactly one valid
    WINNER line and no malformed WINNER line."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_valid_pair_passes(self):
        p = tmpfile(self.d, "p.md", "WINNER|A\nWHY|ok\n")
        self.assertEqual(run_scores("check-pair", p).returncode, 0)

    def test_missing_or_malformed_pair_fails(self):
        p = tmpfile(self.d, "p.md", "WINNER|MAYBE\nWHY|x\n")
        r = run_scores("check-pair", p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("0 valid", r.stderr)

    def test_two_winners_fail(self):
        p = tmpfile(self.d, "p.md", "WINNER|A\nWINNER|B\n")
        self.assertEqual(run_scores("check-pair", p).returncode, 1)

    def test_missing_file_fails(self):
        self.assertEqual(run_scores("check-pair", os.path.join(self.d, "nope.md")).returncode, 1)


class TestCheckQuestions(unittest.TestCase):
    """check-questions: a fact-QA question list must number 1..N once."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_numbered_list_passes(self):
        p = tmpfile(self.d, "q.md", "1. What colour?\n2. Who did it?\n")
        self.assertEqual(run_scores("check-questions", p).returncode, 0)

    def test_gap_and_duplicate_fail(self):
        gap = tmpfile(self.d, "gap.md", "1. one\n3. three\n")
        r = run_scores("check-questions", gap)
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing: Q2", r.stderr)
        dup = tmpfile(self.d, "dup.md", "1. one\n1. again\n2. two\n")
        self.assertEqual(run_scores("check-questions", dup).returncode, 1)

    def test_empty_file_fails(self):
        p = tmpfile(self.d, "empty.md", "header only\n")
        self.assertEqual(run_scores("check-questions", p).returncode, 1)


class TestUnverifiedShare(unittest.TestCase):
    """A source-agreement check that excludes most questions silently disables the
    fact-QA gate. Past a third, the run must stop instead of reporting clean."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def run_check(self, answers, unverified):
        return run_scores("factqa-share-check", answers, unverified)

    def test_a_few_exclusions_are_allowed(self):
        a = tmpfile(self.d, "a.md", "Q1: x\nQ2: y\nQ3: z\nQ4: w\n")
        u = tmpfile(self.d, "u.md", "2\n")
        self.assertEqual(self.run_check(a, u).returncode, 0)

    def test_most_excluded_is_refused(self):
        a = tmpfile(self.d, "a2.md", "".join(f"Q{i}: x\n" for i in range(1, 13)))
        u = tmpfile(self.d, "u2.md", "".join(f"{i}\n" for i in range(1, 9)))
        r = self.run_check(a, u)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("more than a third", r.stderr)

    def test_empty_unverified_passes(self):
        a = tmpfile(self.d, "a3.md", "Q1: x\nQ2: y\n")
        u = tmpfile(self.d, "u3.md", "")
        self.assertEqual(self.run_check(a, u).returncode, 0)


class TestFactqaSourceCheck(unittest.TestCase):
    """Two independent source-answer runs must agree; where they disagree the
    question cannot confirm a candidate miss (the wrong-source-answer class)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_agree_tolerant(self):
        self.assertTrue(scores.answers_agree("The Sioux", "Sioux"))
        self.assertTrue(scores.answers_agree("Ten years", "ten years."))
        self.assertFalse(scores.answers_agree("The narrator", "Laura Curtis"))
        self.assertFalse(scores.answers_agree("Not stated explicitly (no tribe named)", "The Sioux"))
        # A short polarity reversal shares most tokens; overlap alone must not pass it.
        self.assertFalse(scores.answers_agree("He did it", "He did not do it"))
        self.assertFalse(scores.answers_agree("The door is open", "The door is not open"))
        self.assertTrue(scores.answers_agree("He didn't go", "He did not go"))

    def test_source_check_writes_unverified(self):
        a1 = tmpfile(self.d, "a1.md", "Q1: The Sioux\nQ2: The narrator\n")
        a2 = tmpfile(self.d, "a2.md", "Q1: Sioux\nQ2: Laura Curtis\n")
        out = os.path.join(self.d, "unverified")
        r = run_scores("factqa-source-check", a1, a2, out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().split(), ["2"])
        self.assertIn("Q02", r.stdout)

    def test_refusal_is_not_a_conflict(self):
        # The earlier-run case: one run answered from nearby context, the other wrote NOT
        # COVERED. Excluding on that dropped Q6, Q15, Q37, Q45, Q51, Q62 - real
        # checks - for no gain, because the adjudication path already resolves a
        # candidate difference with the source visible.
        self.assertTrue(scores.answers_missing("NOT COVERED"))
        self.assertTrue(scores.answers_missing(" not covered")) 
        self.assertTrue(scores.answers_missing(""))
        self.assertFalse(scores.answers_conflict("Curtis", "NOT COVERED"))
        self.assertFalse(scores.answers_conflict("NOT COVERED", "Curtis"))
        self.assertFalse(scores.answers_conflict("NOT COVERED", "NOT COVERED"))

    def test_two_conflicting_facts_still_exclude(self):
        self.assertTrue(scores.answers_conflict("the Sioux", "the Americans"))
        self.assertTrue(scores.answers_conflict("Laura Curtis", "the narrator"))

    def test_paraphrase_is_not_a_conflict(self):
        self.assertFalse(scores.answers_conflict("ten years", "10 years"))
        self.assertFalse(scores.answers_conflict("he did it", "he did it"))

    def test_source_check_keeps_a_refusal(self):
        a1 = tmpfile(self.d, "r1.md", "Q1: Curtis\nQ2: NOT COVERED\n")
        a2 = tmpfile(self.d, "r2.md", "Q1: NOT COVERED\nQ2: B\n")
        out = os.path.join(self.d, "unv-refusal")
        r = run_scores("factqa-source-check", a1, a2, out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().split(), [])

    def test_judge_list_is_trimmed_to_real_conflicts(self):
        # A judge that over-reports cannot shrink the gate on a refusal or a
        # paraphrase, but a genuine conflict it reports still excludes.
        judge = tmpfile(self.d, "agree.md", "Q1\nQ2\n")
        a1 = tmpfile(self.d, "j1.md", "Q1: Curtis\nQ2: the Sioux\n")
        a2 = tmpfile(self.d, "j2.md", "Q1: NOT COVERED\nQ2: the Americans\n")
        out = os.path.join(self.d, "unv-judge")
        r = run_scores("factqa-source-agree-filter", judge, out,
                       "--answers", a1, "--answers2", a2)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().split(), ["2"])
        self.assertIn("not a fact conflict", r.stdout)

    def test_factqa_miss_excludes_unverified(self):
        fq = os.path.join(self.d, "fq")
        os.makedirs(fq)
        tmpfile(fq, "questions.md", "Q1: a\nQ2: b\n")
        tmpfile(fq, "x.cmp.md", "Q1|DIFF|a\nQ2|DIFF|b\n")
        tmpfile(fq, "x.cmp2.md", "Q1|DIFF|a\nQ2|DIFF|b\n")
        self.assertEqual(scores.factqa_miss(fq, "x"), [1, 2])
        tmpfile(fq, "answers-source.unverified", "2\n")
        self.assertEqual(scores.factqa_miss(fq, "x"), [1])

    def test_incomplete_compare_is_not_clean(self):
        fq = os.path.join(self.d, "fqbad"); os.makedirs(fq)
        tmpfile(fq, "questions.md", "Q1: a\nQ2: b\n")
        tmpfile(fq, "x.cmp.md", "Q1|DIFF|a\n")
        with self.assertRaises(scores.FactqaIncomplete):
            scores.factqa_miss(fq, "x")

    def test_empty_second_compare_does_not_clear_misses(self):
        fq = os.path.join(self.d, "fqempty"); os.makedirs(fq)
        tmpfile(fq, "questions.md", "Q1: a\nQ2: b\n")
        tmpfile(fq, "x.cmp.md", "Q1|DIFF|a\nQ2|SAME|\n")
        tmpfile(fq, "x.cmp2.md", "")
        with self.assertRaises(scores.FactqaIncomplete):
            scores.factqa_miss(fq, "x")

    def test_compare_without_questions_is_invalid(self):
        fq = os.path.join(self.d, "fqnoq"); os.makedirs(fq)
        tmpfile(fq, "x.cmp.md", "Q1|SAME|\n")
        with self.assertRaises(scores.FactqaIncomplete):
            scores.factqa_miss(fq, "x")

    def test_agree_filter_none(self):
        j = tmpfile(self.d, "j1.md", "NONE\n")
        out = os.path.join(self.d, "u1")
        r = run_scores("factqa-source-agree-filter", j, out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read(), "")

    def test_agree_filter_numbers(self):
        j = tmpfile(self.d, "j2.md", "Q14\nQ64\n")
        out = os.path.join(self.d, "u2")
        r = run_scores("factqa-source-agree-filter", j, out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read().split(), ["14", "64"])

    def test_agree_filter_unparseable_falls_back(self):
        j = tmpfile(self.d, "j3.md", "the two sets look consistent to me\n")
        out = os.path.join(self.d, "u3")
        self.assertEqual(run_scores("factqa-source-agree-filter", j, out).returncode, 1)


class TestPhonetics(unittest.TestCase):
    def test_identical_is_one(self):
        self.assertEqual(scores.phonetic_similarity("/tɛd dəlaʁ/", "/tɛd dəlaʁ/"), 1.0)

    def test_empty_is_zero(self):
        self.assertEqual(scores.phonetic_similarity("", "/x/"), 0.0)

    def test_closer_candidate_scores_higher(self):
        src = "/tɛd dəlaʁ/"
        near = scores.phonetic_similarity(src, "/tɛd də laʊt/")
        far = scores.phonetic_similarity(src, "/tɛd lɑːdɑːs/")
        self.assertGreater(near, far)


class TestPickInventions(unittest.TestCase):
    """Candidates are ranked by IPA, so the pin does not rest on a model's
    self-reported sound claim, and a weak field falls back to license-pun."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_picks_closest_and_records_mechanism(self):
        g = tmpfile(self.d, "g.md", "1. **Ted Deulars** - invent a pun name.\n")
        c = tmpfile(self.d, "c.md",
                    "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE |\n"
                    "|---|---|---|---|---|\n"
                    "| Ted Deulars | Ted Lardass | /tɛd dəlaʁ/ | /tɛd lɑːdɑːs/ | crude insult |\n"
                    "| Ted Deulars | Ted DeLout | /tɛd dəlaʁ/ | /tɛd də laʊt/ | a lout |\n")
        out = os.path.join(self.d, "out.md")
        r = run_scores("pick-inventions", c, g, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = open(out, encoding="utf-8").read()
        self.assertIn("Ted DeLout", text)
        self.assertNotIn("Ted Lardass", text)
        # no JOKE PHRASE means no sound claim: the honest mechanism is free, not
        # homophone, and the brief must allow it before it can ship
        self.assertIn("| free |", text)

    def test_no_joke_phrase_records_free_not_homophone(self):
        # no phrase means no sound claim, so the row is free and the brief must
        # license it. Calling it a homophone here is a failure.
        g = tmpfile(self.d, "g.md", "1. **Plume-dans-le-prose** - invent.\n")
        c = tmpfile(self.d, "c.md",
                    "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE |\n"
                    "|---|---|---|---|---|\n"
                    "| Plume-dans-le-prose | Chief Feathers | /plym dɑ̃ lə prɔz/ | /tʃiːf fɛðəz/ | feathers |\n")
        out = os.path.join(self.d, "out.md")
        r = run_scores("pick-inventions", c, g, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| free |", open(out, encoding="utf-8").read())

    def test_missing_source_is_refused(self):
        g = tmpfile(self.d, "g.md", "1. **Ted Deulars** - invent.\n")
        c = tmpfile(self.d, "c.md",
                    "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE |\n"
                    "|---|---|---|---|---|\n"
                    "| Someone Else | X | /a/ | /a/ | joke |\n")
        r = run_scores("pick-inventions", c, g, os.path.join(self.d, "out.md"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("no candidates for", r.stderr)


class TestFunnyJudging(unittest.TestCase):
    """Funny judges rank names; sound stays a floor the winner cannot cross."""

    ROWS = """| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE |
|---|---|---|---|---|
| Ted Deulars | Ted DeLouse | /tɛt də laʁ/ | /tɛd də ˈlaʊs/ | louse insult |
| Ted Deulars | Ted Dullard | /tɛt də laʁ/ | /tɛd ˈdʌləd/ | dullard insult |
| Ted Deulars | Ted E. Ous | /tɛt də laʁ/ | /ˈtɛdiəs/ | tedious bore |
"""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def cands(self):
        return tmpfile(self.d, "c.md", self.ROWS)

    def gloss(self):
        return tmpfile(self.d, "g.md", "1. **Ted Deulars** - invent; regimental shout.\n")

    def votes(self, *rankings):
        d = os.path.join(self.d, "funny")
        os.makedirs(d, exist_ok=True)
        for i, order in enumerate(rankings):
            tmpfile(d, f"v{i}.md", "".join(
                f"RANK|{n}|{name}\n" for n, name in enumerate(order, 1)))
        return d

    def test_parse_drops_a_partial_ranking(self):
        d = self.votes(["Ted DeLouse", "Ted Dullard", "Ted E. Ous"])
        tmpfile(d, "partial.md", "RANK|1|Ted DeLouse\n")
        got = scores.parse_funny_verdicts(
            d, expected=["Ted DeLouse", "Ted Dullard", "Ted E. Ous"])
        self.assertEqual(got, [["Ted DeLouse", "Ted Dullard", "Ted E. Ous"]])

    def test_funny_winner_is_pinned_when_it_clears_the_floor(self):
        d = self.votes(["Ted E. Ous", "Ted Dullard", "Ted DeLouse"],
                       ["Ted E. Ous", "Ted DeLouse", "Ted Dullard"])
        out = os.path.join(self.d, "pinned.md")
        r = run_scores("pick-inventions", self.cands(), self.gloss(), out,
                       "--funny-dir", d, "--sound-floor", "0.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        pinned = open(out, encoding="utf-8").read()
        self.assertIn("| Ted E. Ous |", pinned)
        self.assertIn("| 6pt/2x1 |", pinned)

    def test_judge_apostrophe_variant_still_matches(self):
        d = self.votes(["Ted E. Ous", "Ted Dullard", "Ted DeLouse"],
                       ["Ted E. Ous", "Ted DeLouse", "Ted Dullard"])
        # a judge re-typing a typographic apostrophe must not void its vote
        tmpfile(d, "v2.md", "RANK|1|Ted E. Ous\nRANK|2|Ted DeLouse\nRANK|3|Ted Dullard\n")
        out = os.path.join(self.d, "pinned.md")
        r = run_scores("pick-inventions", self.cands(), self.gloss(), out,
                       "--funny-dir", d, "--sound-floor", "0.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3x1", open(out, encoding="utf-8").read())

    def test_funny_winner_wins_even_when_the_score_is_low(self):
        # The phonetic score is advisory now: the blind hearing test is the gate.
        # A funny name the judges prefer must be pinnable, or the score is still
        # deciding and the hearing test is decoration.
        d = self.votes(["Ted E. Ous", "Ted Dullard", "Ted DeLouse"],
                       ["Ted E. Ous", "Ted DeLouse", "Ted Dullard"])
        out = os.path.join(self.d, "pinned.md")
        r = run_scores("pick-inventions", self.cands(), self.gloss(), out,
                       "--funny-dir", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        pinned = open(out, encoding="utf-8").read()
        self.assertIn("| Ted E. Ous |", pinned)
        self.assertIn("(advisory)", pinned)


class TestInventions(unittest.TestCase):
    """The pinned-inventions table: one row per glossary item marked invent, with
    a sound account, a joke account, and a stated MECHANISM that the evidence
    supports. A homophone needs blind hearing evidence; a blend is checked
    mechanically; free is only allowed when the brief licenses it."""

    GLOSSARY = (
        "# Binding\n"
        "5. **Ted Deulars** \u2014 invent an English pejorative pun name; do not keep or calque.\n"
        "6. **Plume-dans-le-prose** \u2014 invent an irreverent pun name.\n"
        "7. **Simon** \u2014 keep as is.\n"
    )
    HEAD = ("| SOURCE | PINNED ENGLISH | SOUND | JOKE | SCORE | MECHANISM | FUNNY | JOKE PHRASE |\n"
            "|---|---|---|---|---|---|---|---|\n")

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.n = 0

    GLOSSARY1 = "# Binding\n5. **Ted Deulars** \u2014 invent an English pejorative pun name.\n"

    def g1(self):
        self.n += 1
        return tmpfile(self.d, f"g1-{self.n}.md", self.GLOSSARY1)

    def table(self, rows):
        self.n += 1
        return tmpfile(self.d, f"inv{self.n}.md", self.HEAD + rows)

    def brief(self, policy="homophone"):
        self.n += 1
        return tmpfile(self.d, f"b{self.n}.md", f"# Brief\n\nInventions policy: {policy}\n")

    def hear(self, sources, heard):
        """sources: row order; heard: list of heard phrases per row."""
        d = tempfile.mkdtemp(dir=self.d)
        with open(os.path.join(d, "manifest.tsv"), "w", encoding="utf-8") as fh:
            for i, src in enumerate(sources, 1):
                fh.write(f"s{i}\t{src}\n")
        for i, phrases in enumerate(heard, 1):
            for j, phrase in enumerate(phrases, 1):
                with open(os.path.join(d, f"s{i}-j{j}.md"), "w", encoding="utf-8") as fh:
                    fh.write(f"HEAR|{phrase}\n")
        return d

    HOMOPHONE = ("| Ted Deulars | Don Key | Deulars ~ donkey, scored from IPA | "
                 "donkey = blockhead | 0.90 | homophone | 13pt/2x1 | donkey |\n")

    def test_extract_only_invent_entries(self):
        g = tmpfile(self.d, "g.md", self.GLOSSARY)
        self.assertEqual(scores.invented_sources(g),
                         ["Ted Deulars", "Plume-dans-le-prose"])

    def test_negated_invent_is_not_a_source(self):
        # A bold line that forbids invention is not a mark: "no invented address
        # forms" and "do not invent" both sent the run chasing a table the
        # glossary had already ruled out.
        g = tmpfile(self.d, "gneg.md",
                    "# Binding\n"
                    "5. **Harry Blount** \u2014 keep as is; no invented address forms.\n"
                    "6. **Ivan Ogareff** \u2014 do not invent a pun name for him.\n"
                    "7. **Simon** \u2014 keep as is.\n")
        self.assertEqual(scores.invented_sources(g), [])

    def test_line_marks_invent_accepts_the_positive_imperative(self):
        self.assertTrue(scores.line_marks_invent(
            "6. **Plume-dans-le-prose** \u2014 invent an irreverent pun name."))
        self.assertFalse(scores.line_marks_invent(
            "5. **Harry Blount** \u2014 no invented address forms."))
        self.assertFalse(scores.line_marks_invent(
            "6. **Ivan Ogareff** \u2014 do not invent a pun name."))

    def test_the_invent_hint_mirrors_the_check(self):
        sys.path.insert(0, str(REPO))
        from literary_translation import helpers
        self.assertFalse(helpers.glossary_marks_invent(
            "5. **Harry Blount** \u2014 keep as is; no invented address forms.\n"))
        self.assertTrue(helpers.glossary_marks_invent(
            "6. **Ted Deulars** \u2014 invent an English pun name.\n"))

    def test_homophone_without_hearing_evidence_fails(self):
        # a gap: a row could declare a joke phrase and skip the blind test
        g = self.g1()
        t = self.table(self.HOMOPHONE)
        r = run_scores("inventions-check", t, g)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not hearing-tested", r.stderr)

    def test_homophone_heard_by_a_reader_passes(self):
        g = self.g1()
        t = self.table(self.HOMOPHONE)
        h = self.hear(["Ted Deulars"], [["donkey", "donkey", "don key"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("homophone 1", r.stdout)

    def test_homophone_nobody_hears_fails(self):
        g = self.g1()
        t = self.table(self.HOMOPHONE)
        h = self.hear(["Ted Deulars"], [["a surname", "donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h, "--hear-min", "2")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no reader heard", r.stderr)

    def test_hearing_verdicts_for_another_row_are_refused(self):
        g = self.g1()
        t = self.table(self.HOMOPHONE)
        h = self.hear(["Plume-dans-le-prose"], [["donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 2)
        self.assertIn("belong to", r.stderr)

    def test_homophone_without_a_joke_phrase_fails(self):
        g = self.g1()
        t = self.table("| Ted Deulars | Don Key | reads as donkey | donkey insult | "
                       "0.90 | homophone | - | - |\n")
        h = self.hear(["Ted Deulars"], [["donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 2)
        self.assertIn("homophone needs JOKE PHRASE", r.stderr)

    def test_blend_checks_the_components(self):
        g = tmpfile(self.d, "g.md", self.GLOSSARY)
        good = self.table("| Hamsterdamer | Hamsterdam | hamster + Amsterdam | "
                          "tobacco brand | 0.73 | blend | 12pt/3x1 | hamster Amsterdam |\n")
        self.assertEqual(run_scores("inventions-check", good, g).returncode, 2)  # row not in glossary
        good2 = self.table("| Ted Deulars | Don Key | Deulars ~ donkey | blockhead | "
                          "0.90 | blend | - | donkey |\n")
        r = run_scores("inventions-check", good2, g)
        self.assertEqual(r.returncode, 2)
        self.assertIn("does not contain every content word", r.stderr)

    def test_blend_is_not_banned_for_writing_its_own_words(self):
        # A blend names its fusion, so name == phrase is the expected shape.
        # The self-joke guard exists for homophones; applying it to blends
        # banned every "Hamster Damper"-style name.
        d = tempfile.mkdtemp()
        t = os.path.join(d, "t.md")
        with open(t, "w", encoding="utf-8") as fh:
            fh.write(self.HEAD +
                     "| Hamsterdamer | Hamster Dam | reads as hamster dam | "
                     "pipe tobacco | 0.80 | blend | - | hamster dam |\n")
        g = tmpfile(d, "g.md", "1. **Hamsterdamer** - invent.\n")
        r = run_scores("inventions-check", t, g)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_blend_must_reuse_the_source(self):
        # 'Squeakweed' contains 'squeak' and 'weed', but neither comes from
        # Hamsterdamer: the brand the joke depends on is gone.
        g = tmpfile(self.d, "g2.md",
                    "1. **Hamsterdamer** - invent an English pipe-tobacco name punning on it.\n")
        bad = self.table("| Hamsterdamer | Squeakweed | no sound claim | hamster squeak + "
                         "tobacco | 1.00 | blend | 13pt/1x1 | squeak weed |\n")
        r = run_scores("inventions-check", bad, g)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not found in the source name", r.stderr)

        good = self.table("| Hamsterdamer | Hamsterdam | hamster + dam from Amsterdamer | "
                          "tobacco brand | 0.73 | blend | 12pt/3x1 | hamster dam |\n")
        self.assertEqual(run_scores("inventions-check", good, g).returncode, 0)

    def test_redraft_keeps_an_incumbent_it_cannot_beat(self):
        # A failure: a re-draft offered fresh names, the pin that already
        # won was not among them, and the table changed with no evidence. The
        # incumbent must compete in the same vote.
        g = self.g1()
        c = tmpfile(self.d, "c.md",
                    "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE PHRASE | "
                    "IPA JOKE | JOKE | MECHANISM |\n"
                    "|---|---|---|---|---|---|---|---|\n"
                    "| Ted Deulars | Ted Dullard | /tɛt də laʁ/ | /tɛd dʌləd/ | - | - | "
                    "dull | free |\n"
                    "| Ted Deulars | Ted E. Ous | /tɛt də laʁ/ | /tɛd iː əs/ | - | - | "
                    "tedious | free |\n")
        old = tmpfile(self.d, "old.md", self.HEAD +
                      "| Ted Deulars | Don Key | s | blockhead | 0.90 | homophone | "
                      "13pt/2x1 | donkey |\n")
        f = tempfile.mkdtemp(dir=self.d)
        orders = (("Don Key", "Ted Dullard", "Ted E. Ous"),
                  ("Ted Dullard", "Don Key", "Ted E. Ous"))
        for j, order in enumerate(orders, 1):
            with open(os.path.join(f, f"s1-j{j}.md"), "w", encoding="utf-8") as fh:
                fh.write("".join(f"RANK|{i}|{n}\n" for i, n in enumerate(order, 1)))
        out = os.path.join(self.d, "pinned.md")
        r = run_scores("pick-inventions", c, g, out, "--funny-dir", f, "--carry", old)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| Don Key |", open(out, encoding="utf-8").read())
        self.assertIn("kept Don Key", r.stderr)

    def test_free_needs_the_license_pun_policy(self):
        g = self.g1()
        t = self.table("| Ted Deulars | Ted Deadloss | no sound claim | dead loss | "
                       "0.20 | free | - | - |\n")
        r = run_scores("inventions-check", t, g)
        self.assertEqual(r.returncode, 2)
        self.assertIn("license-pun", r.stderr)
        r2 = run_scores("inventions-check", t, g, "--brief", self.brief("license-pun"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("free 1", r2.stdout)

    def test_score_is_advisory(self):
        # a low phonetic score no longer decides what a row is: hearing does
        g = self.g1()
        t = self.table("| Ted Deulars | Don Key | invented, low score | blockhead | "
                       "0.20 | homophone | - | donkey |\n")
        h = self.hear(["Ted Deulars"], [["donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_admitted_weak_sound_fails_for_a_homophone(self):
        g = self.g1()
        t = self.table("| Ted Deulars | Ted Doolally | no good English sound match | "
                       "doolally = mad | 0.30 | homophone | - | doolally |\n")
        h = self.hear(["Ted Deulars"], [["doolally"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no usable match", r.stderr)

    def test_missing_row_fails(self):
        g = tmpfile(self.d, "g.md", self.GLOSSARY)
        t = self.table(self.HOMOPHONE)
        h = self.hear(["Ted Deulars"], [["donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing from the table", r.stderr)

    def test_calque_fails(self):
        g = tmpfile(self.d, "g.md", self.GLOSSARY)
        t = self.table("| Ted Deulars | Ted Deulars | same | same name | "
                       "1.00 | free | - | - |\n"
                       "| Plume-dans-le-prose | Chief Sitting Bullocks | bull | crude | "
                       "0.40 | free | - | - |\n")
        r = run_scores("inventions-check", t, g, "--brief", self.brief("license-pun"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("source itself", r.stderr)

    def test_empty_sound_fails(self):
        g = self.g1()
        t = self.table("| Ted Deulars | Don Key | - | blockhead | 0.90 | homophone | - | donkey |\n")
        h = self.hear(["Ted Deulars"], [["donkey"]])
        r = run_scores("inventions-check", t, g, "--hear", h)
        self.assertEqual(r.returncode, 2)
        self.assertIn("SOUND", r.stderr)

    def test_policy_defaults_to_homophone(self):
        self.assertEqual(scores.inventions_policy(None), "homophone")
        b = tmpfile(self.d, "b.md", "no policy line here\n")
        self.assertEqual(scores.inventions_policy(b), "homophone")

    def test_pick_prefers_audible_joke_over_french_spelling(self):
        g = tmpfile(self.d, "g.md", self.GLOSSARY)
        cands = tmpfile(self.d, "c.md",
            "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE PHRASE | IPA JOKE | JOKE |\n"
            "|---|---|---|---|---|---|---|\n"
            "| Ted Deulars | Ted DeLout | /t\u025bt d\u0259 la\u0281/ | /t\u025bd d\u0259\u02c8la\u028at/ | the lout | "
            "/\u00f0\u0259 la\u028at/ | boor |\n"
            "| Ted Deulars | Brock Head | /t\u025bt d\u0259 la\u0281/ | /br\u0252k h\u025bd/ | blockhead | "
            "/\u02c8bl\u0252k.h\u025bd/ | blockhead |\n"
            "| Plume-dans-le-prose | Claude Balls | /plym d\u0251\u0303 l\u0259 p\u0281oz/ | /kl\u0254\u02d0d b\u0254\u02d0lz/ | "
            "clawed balls | /kl\u0254\u02d0d b\u0254\u02d0lz/ | crude |\n")
        out = os.path.join(self.d, "picked.md")
        r = run_scores("pick-inventions", cands, g, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = open(out, encoding="utf-8").read()
        self.assertIn("Brock Head", text.split("| Plume")[0],
                      "the audible joke should beat the spelling imitation")

    def test_segmentation_pun_is_allowed(self):
        c = {"candidate": "Don Key", "joke_phrase": "donkey"}
        self.assertFalse(scores.self_joke(c))
        self.assertTrue(scores.heard_match("donkey", "donkey"))

    def test_literal_repeat_is_still_rejected(self):
        c = {"candidate": "jackass", "joke_phrase": "jackass"}
        self.assertTrue(scores.self_joke(c))

    def test_joke_phrase_equal_to_name_is_not_selectable(self):
        g = tmpfile(self.d, "g3.md", self.GLOSSARY)
        cands = tmpfile(self.d, "c3.md",
            "| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE PHRASE | IPA JOKE | JOKE |\n"
            "|---|---|---|---|---|---|---|\n"
            "| Ted Deulars | Jackass | /t\u025bt d\u0259 la\u0281/ | /\u02c8d\u0292\u00e6k\u00e6s/ | jackass | "
            "/\u02c8d\u0292\u00e6k\u00e6s/ | fool |\n"
            "| Plume-dans-le-prose | Claude Balls | /plym d\u0251\u0303 l\u0259 p\u0281oz/ | /kl\u0254\u02d0d b\u0254\u02d0lz/ | "
            "clawed balls | /kl\u0254\u02d0d b\u0254\u02d0lz/ | crude |\n")
        out = os.path.join(self.d, "picked3.md")
        r = run_scores("pick-inventions", cands, g, out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not selectable", r.stderr)

    def test_missing_pinned_name_detected(self):
        t = self.table("| Ted Deulars | Don Key | donkey | blockhead | 0.90 | homophone | - | donkey |\n")
        self.assertEqual(scores.missing_pinned("said Don Key, mad as a hatter",
                                               scores.pinned_names(t)), [])
        self.assertEqual(scores.missing_pinned("said Ted Deadloss",
                                               scores.pinned_names(t)), ["Don Key"])


class TestCalibSubprocess(unittest.TestCase):
    """calib v2: a mutant counts as caught only when a majority of the judges
    confirm it (FAIL, or >= ceil(N/2) judges voting No)."""

    JUDGES = ("mm", "mimo", "gem")

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\n")
        self.key = tmpfile(self.d, "KEY.md", "M1|neg\nM2|term\n")
        self.cd = os.path.join(self.d, "calib"); os.makedirs(self.cd)

    def seed(self, name, **judges):
        for j, text in judges.items():
            tmpfile(self.cd, f"{name}--{j}.md", text)

    def test_pass_when_mutants_caught_and_parent_clean(self):
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        # m1: two of three judges catch the negation
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        # m2: a different two-judge majority catches the swapped term
        self.seed("m2", mm="Q01|Yes|\nQ02|No|y\n", mimo="Q01|Yes|\nQ02|Yes|\n",
                  gem="Q01|Yes|ok\nQ02|No|y\n")
        r = run_scores("calib", self.q, self.cd, self.key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CALIB PASS", r.stdout)
        self.assertIn("judges=3 majority=2; mutants caught by gate 2/2", r.stdout)

    def test_fail_when_a_mutant_is_missed(self):
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m2", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key)
        self.assertEqual(r.returncode, 1)
        self.assertIn("MISSED", r.stdout)

    def test_fail_when_a_key_mutant_was_never_judged(self):
        # a bug: KEY named a mutant whose verdicts were never produced,
        # so the denominator silently shrank and calib could still report PASS.
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key)   # KEY has M1 and M2
        self.assertEqual(r.returncode, 1)
        self.assertIn("m2", r.stdout)
        self.assertIn("not fully judged", r.stdout + r.stderr)

    def test_skips_coverage_when_the_gate_caught_every_mutant(self):
        """Coverage only rescues a gate miss, so the pass is skipped when there is
        none: 24 of 59 calls re-confirmed a recorded
        failure. The summary must say so rather than report coverage 0/2."""
        adir = os.path.join(self.d, "calib-align"); os.makedirs(adir)
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        for m in ("m1", "m2"):
            self.seed(m, mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                      gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key, adir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("coverage pass skipped", r.stdout)

    def test_a_gate_miss_without_coverage_verdicts_is_a_failure(self):
        """If the gate missed a mutant, coverage is the only channel left; no
        verdicts means it was never asked, which must not read as 'found nothing'."""
        adir = os.path.join(self.d, "calib-align"); os.makedirs(adir)
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        for m in ("m1", "m2"):
            self.seed(m, **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        r = run_scores("calib", self.q, self.cd, self.key, adir)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("coverage never judged", r.stdout)

    def test_tagged_mutant_must_be_caught_by_its_declared_question(self):
        key = tmpfile(self.d, "KEY2.md", "M1|neg|expects: Q01\nM2|term|expects: Q02\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        self.seed("m2", mm="Q01|Yes|\nQ02|No|y\n", mimo="Q01|Yes|\nQ02|Yes|\n",
                  gem="Q01|Yes|ok\nQ02|No|y\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("expects='Q01'", r.stdout)
        self.assertIn("CALIB PASS", r.stdout)

    def test_tag_mismatch_is_a_note_not_a_failure(self):
        # m1 is caught, but by Q01 while the KEY predicts Q02: the gate still
        # caught it, so this is a note (the tag helps curate the mapping)
        key = tmpfile(self.d, "KEY3.md", "M1|neg|expects: Q02\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("expects='Q02'", r.stdout)
        self.assertIn("did not fire", r.stdout)

    def test_tag_on_a_quality_question_is_illegal(self):
        # a mutant planted for a QQ (taste) question must not be in the gate set
        q = tmpfile(self.d, "qq.md", "Q01|QG|a\nQ02|QQ|style\n")
        key = tmpfile(self.d, "KEY5.md", "M1|style|expects: Q02\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|Yes|\nQ02|No|x\n", mimo="Q01|Yes|\nQ02|No|x\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", q, self.cd, key)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a gate question", r.stdout)

    def test_tag_on_a_missing_question_is_a_warning_when_the_catch_is_strong(self):
        # same rule for the ordinal form: a KEY prediction that names Q99 is a
        # wrong prediction, not evidence against a catch two judges reached.
        key = tmpfile(self.d, "KEY6.md", "M1|neg|expects: Q99\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("not a gate question", r.stderr)

    def test_phrase_tag_resolves_across_renumbering(self):
        # the tag is a phrase from the question, so it survives the question being
        # renumbered by a qlist regeneration (the stable-identity fix)
        q = tmpfile(self.d, "qp.md", "Q01|QG|Is forfaiture rendered as breach of trust?\n")
        key = tmpfile(self.d, "KEYP.md", 'M1|trap|expects: "forfaiture"\n')
        self.seed("parent", **{j: "Q01|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\n", mimo="Q01|No|x\n", gem="Q01|Yes|\n")
        r = run_scores("calib", q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("expects='forfaiture'", r.stdout)

    def test_phrase_tag_matching_no_question_is_a_warning_when_the_catch_is_strong(self):
        # `mutate` wrote "expects: daïrés as frame drums" on m8.
        # The tag named no question, so calib failed the whole run even though all
        # three judges caught the fault. A KEY tag is a prediction; an unresolvable
        # one cannot weaken a catch several judges reached on their own.
        key = tmpfile(self.d, "KEYQ.md", 'M1|trap|expects: "nonexistent phrase"\n')
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("matches no gate question", r.stderr)
        self.assertIn("does not depend on it", r.stderr)

    def test_unresolvable_tag_stays_fatal_when_only_one_judge_catches(self):
        # A thin catch cannot be checked against the prediction at all, so the
        # bad tag must still fail: it is the only evidence the mutant was aimed
        # at a question the gate actually asks.
        key = tmpfile(self.d, "KEYR.md", 'M1|trap|expects: "nonexistent phrase"\n')
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|Yes|\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 1)
        self.assertIn("matches no gate question", r.stdout)

    def test_omitted_key_row_needs_no_verdicts(self):
        key = tmpfile(self.d, "KEY4.md",
                      "M1|neg|expects: Q01\nM2|omitted: the text carries no definite fault\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_lone_no_is_not_enough(self):
        # one judge No, two Yes -> contested but not confirmed by a majority: MISSED
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|Yes|\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        self.seed("m2", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key)
        self.assertEqual(r.returncode, 1)
        self.assertIn("MISSED", r.stdout)
        self.assertIn("(1/3)", r.stdout)

    def test_fail_on_parent_false_positive(self):
        self.seed("parent", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|Yes|\nQ02|Yes|\n")
        self.seed("m1", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|No|x\nQ02|Yes|\n")
        self.seed("m2", mm="Q01|No|x\nQ02|Yes|\n", mimo="Q01|No|x\nQ02|Yes|\n",
                  gem="Q01|No|x\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FALSE POSITIVE", r.stdout)

    def test_binding_name_catches_a_dropped_article(self):
        # The judges all say Yes; only the deterministic binding-name check
        # notices that 'la Blanchotte' lost its article. This is the M6 case
        # that a three-judge panel missed.
        binding = tmpfile(self.d, "binding.md",
                          "1. **la Blanchotte** - keep the article.\n")
        cand = os.path.join(self.d, "mutants"); os.makedirs(cand)
        tmpfile(cand, "parent.md", "the son of *la Blanchotte*.\n")
        tmpfile(cand, "m1.md", "the son of *Blanchotte*.\n")
        tmpfile(cand, "m2.md", "the son of *la Blanchotte*.\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m2", mm="Q01|Yes|\nQ02|No|swapped\n",
                  mimo="Q01|Yes|\nQ02|No|swapped\n", gem="Q01|Yes|\nQ02|Yes|\n")
        r = run_scores("calib", self.q, self.cd, self.key,
                       "--binding", binding, "--cand", cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("m1: PASS", r.stdout)
        self.assertIn("caught-by=names", r.stdout)
        self.assertIn("by binding names 1/2", r.stdout)

    def test_binding_name_does_not_false_positive_the_parent(self):
        binding = tmpfile(self.d, "binding.md", "1. **la Blanchotte** - keep.\n")
        cand = os.path.join(self.d, "mutants"); os.makedirs(cand)
        tmpfile(cand, "parent.md", "the son of *Blanchotte*.\n")
        tmpfile(cand, "m1.md", "the son of *Blanchotte*.\n")
        tmpfile(cand, "m2.md", "the son of *la Blanchotte*.\n")
        self.seed("parent", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m1", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        self.seed("m2", **{j: "Q01|Yes|\nQ02|Yes|\n" for j in self.JUDGES})
        r = run_scores("calib", self.q, self.cd, self.key,
                       "--binding", binding, "--cand", cand)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FALSE POSITIVE", r.stdout)


class TestPickSubprocess(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\nQ03|QQ|c\n")
        self.cand = os.path.join(self.d, "cand"); os.makedirs(self.cand)
        self.gate = os.path.join(self.d, "gate"); os.makedirs(self.gate)
        self.pairs = os.path.join(self.d, "pairs"); os.makedirs(self.pairs)
        self.fq = os.path.join(self.d, "factqa"); os.makedirs(self.fq)
        self.sheet = os.path.join(self.d, "sheet.md")
        self.bws = os.path.join(self.d, "bws")
        self.summary = os.path.join(self.d, "summary.json")

    def cand_file(self, alias, text="The miller ate one, two, three baked chestnuts."):
        tmpfile(self.cand, alias + ".md", text)

    def gate_yes(self, alias):
        for j in ("mm", "mimo"):
            tmpfile(self.gate, f"{alias}--{j}.md", "Q01|Yes|\nQ02|Yes|\n")

    def pair(self, x, y, judge, v):
        tmpfile(self.pairs, f"{x}__{y}--{judge}.md", f"WINNER|{v}\nWHY|x\n")

    def unanimous(self, w, l, judges=("mm", "mimo")):
        for j in judges:
            self.pair(w, l, j, "A"); self.pair(l, w, j, "B")

    def pick(self, *aliases, terms=None, binding=None, force=False, judges=None,
             require_factqa=False, align=None, out_summary=None, mode=None,
             panel_unreliable=False):
        args = ["pick", "--gate", self.gate, "--pairs", self.pairs, "--factqa", self.fq,
                "--cand", self.cand, "--questions", self.q, "--out-sheet", self.sheet,
                "--out-shortlist-dir", self.bws]
        if out_summary:
            args += ["--out-summary", out_summary]
        if mode:
            args += ["--mode", mode]
        if terms:
            args += ["--terms", tmpfile(self.d, "terms.txt", terms)]
        if binding:
            args += ["--binding", tmpfile(self.d, "binding.md", binding)]
        if force:
            args += ["--force-escalate"]
        if judges:
            args += ["--judges", " ".join(judges) if isinstance(judges, (list, tuple)) else judges]
        if require_factqa:
            args.append("--require-factqa")
        if align:
            args += ["--align", align]
        if panel_unreliable:
            args.append("--panel-unreliable")
        r = run_scores(*args, *aliases)
        sheet = open(self.sheet, encoding="utf-8").read() if os.path.exists(self.sheet) else ""
        return r, sheet

    def test_needs_pairs_exit_3(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("need pairs: a b", r.stdout)
        self.assertIn("Pairwise judgments missing", sheet)

    def test_partial_order_is_not_a_covered_pair(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.pair("a", "b", "mm", "A")          # only one display order
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("need pairs: a b", r.stdout)
        self.assertIn("Pairwise judgments missing", sheet)

    def test_panel_unreliable_uses_partial_pairs_and_escalates_on_floor(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        # one probe pair both orders; the judge picks position A both times,
        # so the two orders disagree and the order-consistency floor escalates
        for j in ("mm", "mimo"):
            self.pair("a", "b", j, "A"); self.pair("b", "a", j, "A")
        r, sheet = self.pick("a", "b", judges=["mm", "mimo"], panel_unreliable=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ESCALATE", sheet)
        self.assertIn("judges not reliable", sheet)
        self.assertIn("Escalation ranking", sheet)

    def test_missing_judge_is_not_a_covered_pair(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        for j in ("mm", "mimo"):
            self.pair("a", "b", j, "A"); self.pair("b", "a", j, "B")
        r, sheet = self.pick("a", "b", judges=["mm", "mimo", "gem"])
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("need pairs: a b", r.stdout)

    def test_dropped_binding_article_fails_a_gate_clean_candidate(self):
        self.cand_file("a", "the son of la Blanchotte.")
        self.cand_file("b", "the son of Blanchotte.")
        self.gate_yes("a"); self.gate_yes("b")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", binding="1. **la Blanchotte** - keep.\n")
        self.assertIn("| b | FAIL |", sheet)
        self.assertIn("missing=la Blanchotte", sheet)
        self.assertIn("| a | PASS |", sheet)

    def test_binding_name_is_case_sensitive_but_article_is_not(self):
        self.cand_file("a", "La Blanchotte spoke.")
        self.gate_yes("a")
        r, sheet = self.pick("a", binding="1. **la Blanchotte** - keep.\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("| a | PASS |", sheet)
        self.assertIn("| ok |", sheet)

    def test_require_factqa_refuses_a_missing_comparison(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", require_factqa=True)
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("missing fact-QA comparison", r.stderr)

    def test_require_factqa_exempts_the_baseline(self):
        # A zero-shot baseline is reference-only: it can never be selected, so
        # a missing comparison for it is not missing selection evidence.
        self.cand_file("a-Z"); self.cand_file("b")
        self.gate_yes("a-Z"); self.gate_yes("b")
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|SAME|\nQ2|SAME|\n")
        self.unanimous("a-Z", "b")
        r, sheet = self.pick("a-Z", "b", require_factqa=True)
        self.assertNotEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertNotIn("missing fact-QA comparison for a-Z", r.stderr)

    def test_invalid_factqa_evidence_exits_5(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|DIFF|A: x / B: y\n")   # Q2 missing
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("invalid fact-QA evidence", r.stderr)

    def test_unanimous_auto_select_and_no_shortlist(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("AUTO-SELECT: a", sheet)
        self.assertFalse(os.path.exists(os.path.join(self.bws, "01-READ.md")))

    def test_force_escalate_overrides_auto_select(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", force=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ESCALATE", sheet)
        self.assertIn("forced escalation", sheet)

    def test_gate_fail_excluded_from_ranking(self):
        for a in ("a", "b", "c"):
            self.cand_file(a); self.gate_yes(a)
        for j in ("mm", "qwen"):
            tmpfile(self.gate, f"c--{j}.md", "Q01|No|dropped clause\nQ02|Yes|\n")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", "c")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| c | FAIL | Q01 |", sheet)
        self.assertIn("c Q01 mm: no - dropped clause", sheet)
        self.assertIn("AUTO-SELECT: a", sheet)

    def test_contested_listed_with_notes(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        tmpfile(self.gate, "b--mm.md", "Q01|No|maybe wrong\nQ02|Yes|\n")
        r, sheet = self.pick("a", "b")
        self.assertIn("| b | CONTESTED | - | Q01 |", sheet)
        self.assertIn("b Q01 mm: no - maybe wrong", sheet)

    def test_flipped_verdict_marked_in_sheet(self):
        # mm verdict No on run 1, flipped to Yes on full rerun (gate 2): residual risk, marked
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        tmpfile(self.gate, "b--mm.md", "Q01|No|first read worried Q01\nQ02|Yes|\n")
        for j in ("mm", "mimo"):
            tmpfile(self.gate, f"b--{j}-r2.md", "Q01|Yes|cleared on re-check\nQ02|Yes|\n")
        r, sheet = self.pick("a", "b")
        self.assertIn("QG flipped", sheet)
        self.assertIn("b Q01 mm \u2192: no - first read worried Q01", sheet)
        # columns: alias|gate|QGfail|QGcontested|factqa|terms|coverage|stylo|flips
        self.assertIn("| b | PASS | - | - | - | - | ok | - | - | Q01 |", sheet)

    def factqa_source(self):
        tmpfile(self.fq, "questions.md", "Q1: How many chestnuts?\nQ2: Who laughed?\n")
        tmpfile(self.fq, "answers-source.md", "Q1: three\nQ2: Maug\u00e9\n")

    def test_factqa_miss_is_contested_until_adjudicated(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|DIFF|A: x / B: y\nQ2|SAME|\n")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 4, r.stdout)
        self.assertIn("| b | CONTESTED | - | - | Q1 (adjudicate) |", sheet)
        self.assertIn("ESCALATE", sheet)
        self.assertIn("factqa-adjudicate", sheet)
        adj = open(os.path.join(self.fq, "b.adj.md"), encoding="utf-8").read()
        self.assertIn("Q01|QG|Fact check (source Q1): How many chestnuts?", adj)
        self.assertIn("source answer is: three", adj)

    def test_factqa_miss_cleared_by_adjudication(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|DIFF|A: x / B: y\nQ2|SAME|\n")
        adj = os.path.join(self.d, "adj"); os.makedirs(adj)
        for j in ("mm", "mimo"):
            tmpfile(adj, f"b--{j}.md", "Q01|Yes|earthenware = fa\u00efence\n")
        self.unanimous("a", "b")
        args = ["pick", "--gate", self.gate, "--pairs", self.pairs, "--factqa", self.fq,
                "--adjudicate", adj, "--cand", self.cand, "--questions", self.q,
                "--out-sheet", self.sheet, "a", "b"]
        r = run_scores(*args)
        sheet = open(self.sheet, encoding="utf-8").read()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("| b | PASS | - | - | Q1 (cleared) |", sheet)
        self.assertIn("AUTO-SELECT: a", sheet)

    def test_factqa_miss_confirmed_by_adjudication_fails(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|DIFF|A: x / B: y\nQ2|SAME|\n")
        adj = os.path.join(self.d, "adj"); os.makedirs(adj)
        for j in ("mm", "mimo"):
            tmpfile(adj, f"b--{j}.md", "Q01|No|four chestnuts\n")
        args = ["pick", "--gate", self.gate, "--pairs", self.pairs, "--factqa", self.fq,
                "--adjudicate", adj, "--cand", self.cand, "--questions", self.q,
                "--out-sheet", self.sheet, "a", "b"]
        r = run_scores(*args)
        sheet = open(self.sheet, encoding="utf-8").read()
        self.assertIn("| b | FAIL | - | - | Q1 (confirmed) |", sheet)
        self.assertIn("b fq1 mm: no - four chestnuts", sheet)
        self.assertIn("AUTO-SELECT: a", sheet)

    def test_contested_gate_blocks_auto_select(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        tmpfile(self.gate, "b--mm.md", "Q01|No|misread\nQ02|Yes|\n")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 4, r.stdout)
        self.assertIn("ESCALATE", sheet)
        self.assertIn("gate 2", sheet)
        self.assertNotIn("AUTO-SELECT", sheet)

    def test_factqa_rerun_clears_noise(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.factqa_source()
        tmpfile(self.fq, "b.cmp.md", "Q1|DIFF|\nQ2|SAME|\n")
        tmpfile(self.fq, "b.cmp2.md", "Q1|SAME|\nQ2|SAME|\n")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b")
        self.assertIn("| b | PASS |", sheet)

    def test_missing_terms_fail_gate(self):
        self.cand_file("a"); self.gate_yes("a")
        self.cand_file("b", "The shoemaker ate chestnuts."); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="miller\n")
        self.assertIn("| b | FAIL |", sheet)
        self.assertIn("| 0/1 |", sheet)

    def test_markup_does_not_break_a_term(self):
        # italics around a name are presentation, not a missing word
        self.cand_file("a", "Simon, the son of *la Blanchotte*, came in.\n")
        self.cand_file("b", "Simon, the son of la Blanchotte, came in.\n")
        self.gate_yes("a"); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="the son of la Blanchotte\n")
        self.assertIn("| a | PASS |", sheet)
        self.assertIn("| b | PASS |", sheet)
        self.assertIn("| 1/1 |", sheet)

    def test_term_absent_from_every_candidate_is_advisory(self):
        # a phrase no faithful candidate contains is a term-list bug, not a
        # reason to fail the whole pool
        self.cand_file("a", "Simon came in.\n")
        self.cand_file("b", "Simon came in too.\n")
        self.gate_yes("a"); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="kept winking shrewdly\n")
        self.assertIn("| a | PASS |", sheet)
        self.assertIn("| b | PASS |", sheet)
        self.assertIn("(+1 suspect)", sheet)
        self.assertIn("so advisory, not a candidate failure", sheet)
        self.assertIn("`kept winking shrewdly`", sheet)

    def test_single_token_term_missing_everywhere_stays_hard(self):
        # a proper name is not demoted just because every candidate missed it
        self.cand_file("a", "Simon came in.\n")
        self.cand_file("b", "Simon came in too.\n")
        self.gate_yes("a"); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="Odile\n")
        self.assertIn("| a | FAIL |", sheet)
        self.assertIn("| b | FAIL |", sheet)
        self.assertNotIn("suspect", sheet)

    def test_single_token_term_is_advisory_when_only_its_inflection_is_written(self):
        # the term list said "drums" while every candidate wrote
        # "a kind of frame drum". That is a gloss fragment, not a rendering a
        # faithful text must contain; a plural disagreement must not fail the pool.
        self.cand_file("a", "The rumbling of a kind of frame drum.\n")
        self.cand_file("b", "A kind of frame drum rumbled.\n")
        self.gate_yes("a"); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="drums\n")
        self.assertIn("| a | PASS |", sheet)
        self.assertIn("| b | PASS |", sheet)
        self.assertIn("(+1 suspect)", sheet)
        self.assertIn("`drums`", sheet)

    def test_divergent_renderings_are_advisory_on_the_sheet(self):
        # both candidates contain the pinned term, so neither fails the gate;
        # a's "drummed" next to "drum" is a rendering disagreement, listed
        # admissively in the sheet and never failing anyone
        self.cand_file("a", "the drummed and the drum rumbled.\n")
        self.cand_file("b", "the drum rumbled.\n")
        self.gate_yes("a"); self.gate_yes("b")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", terms="drum\n")
        self.assertIn("| a | PASS |", sheet)
        self.assertIn("1/1 (+1 divergent)", sheet)
        self.assertIn("## Term consistency (advisory)", sheet)
        self.assertIn("| a | drum | drum x1, drummed x1 | 2 |", sheet)
        self.assertNotIn("| b | drum |", sheet)

    def test_consistent_renderings_produce_no_consistency_section(self):
        self.cand_file("a", "the drum and the drums rumbled.\n")
        self.cand_file("b", "the drum rumbled.\n")
        self.gate_yes("a"); self.gate_yes("b")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", terms="drum\n")
        self.assertNotIn("Term consistency", sheet)
        self.assertNotIn("divergent", sheet)

    def test_position_biased_panel_escalates(self):
        # both judges vote WINNER|A in both A/B orders: order-consistency is
        # 0, the ranking is position noise, and the sheet refuses to select
        self.cand_file("a"); self.cand_file("b")
        self.gate_yes("a"); self.gate_yes("b")
        for j in ("mm", "mimo"):
            self.pair("a", "b", j, "A"); self.pair("b", "a", j, "A")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("**ESCALATE**", sheet)
        self.assertIn("judges not reliable", sheet)
        self.assertIn("order-consistency 0%", sheet)

    def test_escalation_ranking_flags_cleanest_gate_record(self):
        # Position-biased panel -> ESCALATE. The escalation still gets one stable
        # advisory recommendation: the candidate with the cleanest gate record,
        # regardless of the noisy pairwise ordering.
        self.cand_file("a"); self.cand_file("b")
        self.gate_yes("b")
        tmpfile(self.gate, "a--mm.md", "Q01|No|first read bad\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        for j in ("mm", "mimo"):
            tmpfile(self.gate, f"a--{j}-r2.md", "Q01|Yes|cleared\nQ02|Yes|\n")
        for j in ("mm", "mimo"):
            self.pair("a", "b", j, "A"); self.pair("b", "a", j, "A")
        r, sheet = self.pick("a", "b", out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("**ESCALATE**", sheet)
        self.assertNotIn("AUTO-SELECT", sheet)
        self.assertIn("## Escalation ranking (gate health, advisory)", sheet)
        self.assertIn("Recommended operator choice (gate health, advisory): b", sheet)
        self.assertRegex(sheet, r"\| 1 \| b \| PASS \|[^\n]*RECOMMENDED \|")
        s = self.read_summary()
        er = s["decision"]["escalation_ranking"]
        self.assertEqual([x["alias"] for x in er], ["b", "a"])
        self.assertTrue(er[0]["recommended"])

    def test_escalation_ranking_ties_break_on_pairwise_strength(self):
        # Same gate record: the pairwise strength decides the advisory order.
        for a in ("a", "b", "c"):
            self.cand_file(a); self.gate_yes(a)
        # a beats b, b beats c, a beats c consistently; then force ESCALATE.
        for j in ("mm", "mimo"):
            self.unanimous("a", "b", judges=(j,))
            self.unanimous("b", "c", judges=(j,))
            self.unanimous("a", "c", judges=(j,))
        r, sheet = self.pick("a", "b", "c", force=True, out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("forced escalation", sheet)
        s = self.read_summary()
        er = s["decision"]["escalation_ranking"]
        self.assertEqual([x["alias"] for x in er], ["a", "b", "c"])

    def test_pinned_loanword_stays_hard_when_a_different_word_is_used(self):
        # The counterpart: "crotales" is the glossary's required loanword, and
        # "hand cymbals" is a different word, not an inflection. It must still
        # fail every candidate (and the fix list must name it).
        self.cand_file("a", "the clatter of her hand cymbals\n")
        self.cand_file("b", "the clatter of her cymbals\n")
        self.gate_yes("a"); self.gate_yes("b")
        r, sheet = self.pick("a", "b", terms="crotales\n")
        self.assertIn("| a | FAIL |", sheet)
        self.assertIn("| b | FAIL |", sheet)
        self.assertNotIn("suspect", sheet)

    def test_escalate_writes_shortlist_without_baselines(self):
        for a in ("a", "b", "x-Z"):
            self.cand_file(a); self.gate_yes(a)
        # a and b split; both beat the baseline
        for j, v in (("mm", "A"), ("qwen", "B")):
            self.pair("a", "b", j, v); self.pair("b", "a", j, "B" if v == "A" else "A")
        self.unanimous("a", "x-Z", judges=("mm", "qwen"))
        self.unanimous("b", "x-Z", judges=("mm", "qwen"))
        r, sheet = self.pick("a", "b", "x-Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ESCALATE", sheet)
        self.assertIn("x-Z (baseline)", sheet)
        self.assertTrue(os.path.exists(os.path.join(self.bws, "01-READ.md")))
        self.assertTrue(os.path.exists(os.path.join(self.bws, "02-READ.md")))
        self.assertFalse(os.path.exists(os.path.join(self.bws, "03-READ.md")))
        self.assertIn("Tie-break read", sheet)

    def test_baseline_winning_escalates(self):
        for a in ("a", "x-Z"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("x-Z", "a")
        r, sheet = self.pick("a", "x-Z")
        self.assertIn("ESCALATE", sheet)
        self.assertIn("adds no value", sheet)

    def test_persistent_dissent_excludes_the_candidate_not_the_run(self):
        # mm says No on Q01 in run 1 AND run 2; mimo says Yes both times. The
        # rerun already happened, so the dissent is final: the candidate is
        # unshippable and excluded, and the clean candidate still wins.
        for a in ("a", "b"):
            self.cand_file(a)
        self.gate_yes("b")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mimo-r2.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mm.md", "Q01|No|x\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mm-r2.md", "Q01|No|x\nQ02|Yes|\n")
        self.unanimous("b", "a")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("gate rerun needed", r.stdout)
        self.assertIn("AUTO-SELECT: b", sheet)
        self.assertIn("excluded as unshippable: a", sheet)

    def contested(self, alias, *runs):
        """Seed a CONTESTED, already-rerun candidate: mm says No, mimo Yes."""
        for run in runs:
            suf = "" if run == 1 else f"-r{run}"
            tmpfile(self.gate, f"{alias}--mm{suf}.md", "Q01|No|x\nQ02|Yes|\n")
            tmpfile(self.gate, f"{alias}--mimo{suf}.md", "Q01|Yes|\nQ02|Yes|\n")

    def test_contested_only_ships_the_least_faulted(self):
        # nothing passes the gate, but a is contested on one question and b on
        # two, both settled by a rerun: ship a rather than escalate to a human.
        self.cand_file("a"); self.cand_file("b")
        self.contested("a", 1, 2)
        tmpfile(self.gate, "b--mm.md", "Q01|No|x\nQ02|No|y\n")
        tmpfile(self.gate, "b--mm-r2.md", "Q01|No|x\nQ02|No|y\n")
        tmpfile(self.gate, "b--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.gate, "b--mimo-r2.md", "Q01|Yes|\nQ02|Yes|\n")
        r, sheet = self.pick("a", "b")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("AUTO-SELECT (fallback): a", sheet)
        self.assertIn("| a | 0 | 0 | 1 |", sheet)

    def test_contested_tie_escalates(self):
        # identical ledgers: the machine has no basis to choose, so it stops
        self.cand_file("a"); self.cand_file("b")
        self.contested("a", 1, 2)
        self.contested("b", 1, 2)
        r, sheet = self.pick("a", "b")
        self.assertIn("ESCALATE", sheet)
        self.assertIn("machine tie", sheet)
        self.assertNotIn("AUTO-SELECT", sheet)

    def test_confirmed_failure_is_never_shipped(self):
        self.cand_file("a"); self.cand_file("b")
        self.contested("a", 1, 2)
        tmpfile(self.gate, "b--mm.md", "Q01|No|x\nQ02|No|y\n")
        tmpfile(self.gate, "b--mm-r2.md", "Q01|No|x\nQ02|No|y\n")
        tmpfile(self.gate, "b--mimo.md", "Q01|No|x\nQ02|No|y\n")
        tmpfile(self.gate, "b--mimo-r2.md", "Q01|No|x\nQ02|No|y\n")
        r, sheet = self.pick("a", "b")
        self.assertIn("AUTO-SELECT (fallback): a", sheet)
        self.assertIn("confirmed fail", sheet)

    def test_all_confirmed_failures_escalate(self):
        self.cand_file("a"); self.cand_file("b")
        for al in ("a", "b"):
            tmpfile(self.gate, f"{al}--mm.md", "Q01|No|x\nQ02|No|y\n")
            tmpfile(self.gate, f"{al}--mimo.md", "Q01|No|x\nQ02|No|y\n")
        r, sheet = self.pick("a", "b")
        self.assertIn("ESCALATE", sheet)
        self.assertNotIn("AUTO-SELECT", sheet)

    def test_a_single_coverage_judge_is_not_clean_coverage(self):
        # One align verdict cannot reach the two-judge majority, so a missing
        # sentence could hide in the gap. That is a fault, not a pass.
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        al = os.path.join(self.d, "align"); os.makedirs(al, exist_ok=True)
        tmpfile(al, "a--j1.md", "S1|OK|\nS2|OK|\nS3|OK|\n")
        tmpfile(al, "b--j1.md", "S1|OK|\nS2|OK|\nS3|OK|\n")
        r, sheet = self.pick("a", "b", align=al)
        self.assertIn("partial", sheet)
        self.assertNotIn("| a | PASS |", sheet)

    def test_no_gate_files_blocks(self):
        self.cand_file("a")
        r, sheet = self.pick("a")
        self.assertIn("| a | NO-GATE |", sheet)
        self.assertIn("ESCALATE", sheet)

    def test_alignment_miss_fails_candidate(self):
        # a sentence dropped by a majority of align judges overrides a clean gate
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        ad = os.path.join(self.d, "align"); os.makedirs(ad)
        tmpfile(ad, "b--mm.md", "S1|MISSING|dropped clause\n")
        tmpfile(ad, "b--mimo.md", "S1|MISSING|dropped clause\n")
        tmpfile(ad, "b--gem.md", "S1|OK|\n")
        args = ["pick", "--align", ad, "--gate", self.gate, "--pairs", self.pairs,
                "--factqa", self.fq, "--cand", self.cand, "--questions", self.q,
                "--out-sheet", self.sheet, "a", "b"]
        r = run_scores(*args)
        sheet = open(self.sheet, encoding="utf-8").read()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("| b | FAIL |", sheet)
        self.assertIn("S1x2", sheet)
        self.assertIn("AUTO-SELECT: a", sheet)

    # ---- verdict-summary sidecar (--out-summary) ----

    def read_summary(self, path=None):
        with open(path or self.summary, encoding="utf-8") as f:
            return json.load(f)

    def test_summary_not_written_unless_requested(self):
        # additive-only: a plain pick never creates the sidecar
        self.cand_file("a"); self.gate_yes("a")
        r, sheet = self.pick("a")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.summary))

    def test_summary_records_decision_and_evidence(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.read_summary()
        self.assertEqual(s["schema"], "verdict-summary-v1")
        self.assertEqual(s["mode"], "panel")
        self.assertEqual(s["decision"]["winner"], "a")
        self.assertTrue(s["decision"]["reason"])
        # ranking carries every candidate, leader first
        self.assertEqual([r["alias"] for r in s["ranking"]], ["a", "b"])
        # the reliability-floor inputs are recorded
        self.assertEqual(s["agreement"]["order_consistency"], 1.0)
        self.assertIn("reliability_floor", s["agreement"])
        # pair verdicts are normalized to the winning alias
        winners = {(p["x"], p["y"]): p["winner"] for p in s["pairs"]}
        self.assertEqual(winners[("a", "b")], "a")
        self.assertEqual(winners[("b", "a")], "a")
        # per-judge gate verdicts are captured verbatim
        self.assertEqual(s["candidates"]["a"]["status"], "PASS")
        self.assertIn("mm", s["candidates"]["a"]["gate_verdicts"])
        self.assertIn("mimo", s["candidates"]["a"]["gate_verdicts"])

    def test_summary_records_gate_flips_and_reruns(self):
        # mm's No on Q01 flips to Yes on the rerun: residual risk, and the sidecar
        # must keep both runs so the flip stays auditable
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        tmpfile(self.gate, "a--mm.md", "Q01|No|first read worried\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mm-r2.md", "Q01|Yes|cleared on re-check\nQ02|Yes|\n")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.read_summary()
        self.assertEqual(s["candidates"]["a"]["flips"], {"1": ["mm"]})
        self.assertIn("mm", s["candidates"]["a"]["gate_verdicts"])
        self.assertIn("mm-r2", s["candidates"]["a"]["gate_verdicts"])

    def test_summary_single_mode_is_recorded(self):
        self.cand_file("a"); self.gate_yes("a")
        self.cand_file("b"); self.gate_yes("b")
        self.unanimous("a", "b")
        r, sheet = self.pick("a", "b", out_summary=self.summary, mode="single")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_summary()["mode"], "single")

    def test_summary_is_deterministic_except_generated(self):
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        self.unanimous("a", "b")
        s1 = os.path.join(self.d, "s1.json"); s2 = os.path.join(self.d, "s2.json")
        self.pick("a", "b", out_summary=s1)
        self.pick("a", "b", out_summary=s2)
        a = self.read_summary(s1); b = self.read_summary(s2)
        a.pop("generated"); b.pop("generated")
        self.assertEqual(a, b)

    def test_summary_written_on_need_pairs_path(self):
        # consistent with the decision sheet: the sidecar is written even when
        # pick stops asking for pairs (exit 3)
        for a in ("a", "b"):
            self.cand_file(a); self.gate_yes(a)
        r, sheet = self.pick("a", "b", out_summary=self.summary)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        s = self.read_summary()
        self.assertIsNone(s["decision"]["winner"])
        self.assertEqual(sorted(s["decision"]["need_pairs"]), ["a", "b"])

    def test_summary_no_clean_candidate_has_no_winner_and_empty_fallback(self):
        # a confirmed majority FAIL is not shippable at any price: no winner, no
        # fallback, but the FAIL status is still recorded
        for a in ("a", "b"):
            self.cand_file(a)
            for j in ("mm", "mimo"):
                tmpfile(self.gate, f"{a}--{j}.md", "Q01|No|dropped clause\nQ02|Yes|\n")
        r, sheet = self.pick("a", "b", out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.read_summary()
        self.assertIsNone(s["decision"]["winner"])
        self.assertEqual(s["decision"]["fallback"], [])
        self.assertEqual(s["candidates"]["a"]["status"], "FAIL")

    def test_summary_fallback_lists_least_faulted_contested(self):
        # nothing passes the gate, but a contested candidate (already rerun, so no
        # rerun is demanded) is shipped as the least-faulted fallback; the sidecar
        # records the fault ledger that justifies it
        self.cand_file("a")
        tmpfile(self.gate, "a--mm-r2.md", "Q01|No|still no on recheck\nQ02|Yes|\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        r, sheet = self.pick("a", out_summary=self.summary)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.read_summary()
        self.assertEqual(s["decision"]["winner"], "a")
        self.assertEqual(len(s["decision"]["fallback"]), 1)
        self.assertEqual(s["decision"]["fallback"][0]["alias"], "a")


class TestFlagsSubprocess(unittest.TestCase):
    """Unit tests for scores.py flags subcommand (fix-gate B1)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.gate = os.path.join(self.d, "gate"); os.makedirs(self.gate)
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\n")
        self.out = os.path.join(self.d, "out"); os.makedirs(self.out)

    def _flags(self, alias, expect_rc=0, *extra):
        r = run_scores("flags", "--gate", self.gate, "--questions", self.q,
                       "--out-dir", self.out, *extra, alias)
        self.assertEqual(r.returncode, expect_rc, r.stderr + r.stdout)
        fp = os.path.join(self.out, f"{alias}.flags.md")
        return r, open(fp, encoding="utf-8").read() if os.path.exists(fp) else ""

    def test_no_votes_writes_message(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        _, txt = self._flags("a")
        self.assertIn("No confirmed gate votes.", txt)

    def test_non_yes_vote_flagged(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|No|dropped clause\n")
        _, txt = self._flags("a")
        self.assertIn("## Q02 (QG)", txt)
        self.assertIn("mm: no - dropped clause", txt)

    def test_rerun_majority_resolves(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|No|dropped clause\n")
        tmpfile(self.gate, "a--mm-r2.md", "Q01|Yes|ok\nQ02|Yes|\n")
        _, txt = self._flags("a")
        # flipped Yes surfaces residual risk: Q02 still listed with flip annotation
        self.assertIn("## Q02 (QG)", txt)
        self.assertIn("flipped to Yes on rerun", txt)

    def test_flip_marked_in_flags(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|No|dropped clause\n")
        tmpfile(self.gate, "a--mm-r2.md", "Q01|Yes|ok\nQ02|Yes|\n")
        _, txt = self._flags("a")
        self.assertIn("mm: no - dropped clause (flipped to Yes on rerun)", txt)

    def test_only_one_judge_flagged(self):
        # a lone No (1 of 2 judges) is CONTESTED, not FAIL: rank re-gates it, the
        # fix loop does not fire on it by default
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|ok\nQ02|No|dropped\n")
        _, txt = self._flags("a")
        self.assertNotIn("## Q02", txt)
        r = run_scores("flags", "--gate", self.gate, "--questions", self.q,
                       "--out-dir", self.out, "--min-severity", "any", "a")
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(os.path.join(self.out, "a.flags.md"), encoding="utf-8").read()
        self.assertIn("## Q02 (QG)", txt)
        self.assertIn("mimo: no - dropped", txt)
        self.assertNotIn("mm: no", txt)

    def test_majority_no_is_confirmed(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|No|dropped\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|ok\nQ02|No|dropped\n")
        tmpfile(self.gate, "a--gem.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        _, txt = self._flags("a")
        self.assertIn("## Q02 (QG)", txt)

    def test_lone_maybe_not_confirmed_by_default(self):
        # a lone non-No "maybe" is a note, not a confirmed flag
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|Maybe|unsure\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        tmpfile(self.gate, "a--gem.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        _, txt = self._flags("a")
        self.assertIn("No confirmed gate votes.", txt)
        self.assertNotIn("## Q02", txt)

    def test_lone_maybe_flagged_with_min_severity_any(self):
        tmpfile(self.gate, "a--mm.md", "Q01|Yes|ok\nQ02|Maybe|unsure\n")
        tmpfile(self.gate, "a--mimo.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        tmpfile(self.gate, "a--gem.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        _, txt = self._flags("a", 0, "--min-severity", "any")
        self.assertIn("## Q02 (QG)", txt)
        self.assertIn("mm: maybe - unsure", txt)

    def test_out_dir_created(self):
        out2 = os.path.join(self.d, "sub", "deep")
        r = run_scores("flags", "--gate", self.gate, "--questions", self.q,
                       "--out-dir", out2, "a")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isdir(out2))


class TestFlagsCoverageTerms(unittest.TestCase):
    """flags now also surfaces coverage misses and missing binding terms so the
    fixer can repair a failure the gate questions alone do not describe."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.gate = os.path.join(self.d, "gate"); os.makedirs(self.gate)
        self.align = os.path.join(self.d, "align"); os.makedirs(self.align)
        self.cand = os.path.join(self.d, "cand"); os.makedirs(self.cand)
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\n")
        self.sent = tmpfile(self.d, "sent.md", "S1: The old miller ate.\nS2: He laughed.\n")
        self.terms = tmpfile(self.d, "terms.txt", "miller\nOdile\n")
        self.out = os.path.join(self.d, "out"); os.makedirs(self.out)
        for j in ("mm", "mimo"):
            tmpfile(self.gate, f"a--{j}.md", "Q01|Yes|ok\nQ02|Yes|ok\n")

    def flags(self, alias="a", binding=None):
        extra = ["--binding", binding] if binding else []
        r = run_scores("flags", "--gate", self.gate, "--questions", self.q,
                       "--out-dir", self.out, "--align", self.align, "--sentences", self.sent,
                       "--terms", self.terms, "--cand", self.cand, *extra, alias)
        self.assertEqual(r.returncode, 0, r.stderr)
        return open(os.path.join(self.out, f"{alias}.flags.md"), encoding="utf-8").read()

    def test_coverage_miss_listed_with_source_sentence(self):
        tmpfile(self.align, "a--mm.md", "S1|OK|\nS2|MISSING|\n")
        tmpfile(self.align, "a--mimo.md", "S1|OK|\nS2|MISSING|\n")
        tmpfile(self.cand, "a.md", "The old miller ate. Odile\n")
        txt = self.flags()
        self.assertIn("## S02 (COVERAGE): He laughed.", txt)
        self.assertIn("mimo,mm", txt)

    def test_missing_term_listed(self):
        tmpfile(self.cand, "a.md", "The old miller ate.\n")
        txt = self.flags()
        self.assertIn("## TERM: Odile", txt)

    def test_clean_candidate_says_no_votes(self):
        tmpfile(self.cand, "a.md", "The old miller met Odile.\n")
        txt = self.flags()
        self.assertIn("No confirmed gate votes.", txt)
        self.assertNotIn("## TERM", txt)

    def test_missing_binding_name_listed(self):
        binding = tmpfile(self.d, "binding.md", "1. **la Blanchotte** - keep.\n")
        tmpfile(self.cand, "a.md", "The old miller met Odile.\n")
        txt = self.flags(binding=binding)
        self.assertIn("## NAME: la Blanchotte", txt)
        self.assertIn("binding name or pinned invention", txt)

    def test_only_judged_producers_count_towards_term_consensus(self):
        # every producer wrote "frame drum" while the -Z baseline
        # said "drums". Counting the baseline as a producer made the term look used
        # and flags demanded it from every candidate; pick, which uses producers
        # only, had already demoted it. The decision sheet in the same directory
        # quoted both contested terms in its notes, with the same effect. Only the
        # aliases the gate actually judged can attest a term.
        terms = tmpfile(self.d, "terms2.txt", "miller\ndrums\n")
        tmpfile(self.cand, "a.md", "The old miller ate, a frame drum sounding.\n")
        tmpfile(self.cand, "b.md", "The old miller met Odile, a frame drum.\n")
        tmpfile(self.cand, "c-Z.md", "The old miller met Odile, drums.\n")
        tmpfile(self.cand, "decision-sheet.md",
                "Term-list notes: `drums`, `fifteen years at most`.\n")
        for j in ("mm", "mimo"):
            tmpfile(self.gate, f"b--{j}.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
            tmpfile(self.gate, f"c-Z--{j}.md", "Q01|Yes|ok\nQ02|Yes|ok\n")
        r = run_scores("flags", "--gate", self.gate, "--questions", self.q,
                       "--out-dir", self.out, "--terms", terms,
                       "--cand", self.cand, "a")
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(os.path.join(self.out, "a.flags.md"), encoding="utf-8").read()
        self.assertNotIn("## TERM: drums", txt)
        # A term another producer really carries stays hard for this one.
        tmpfile(self.cand, "a.md", "The old miller ate.\n")
        txt = self.flags()
        self.assertIn("## TERM: Odile", txt)


class TestCheckFixlog(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.crit = tmpfile(self.d, "critique.md",
                            "P1|TOO LITERAL|a\nP2|FLAT IDIOM|b\nP3|RHYTHM|d\n")
        self.out = os.path.join(self.d, "text.md")

    def run_it(self, output, *extra):
        src = tmpfile(self.d, "model.md", output)
        return run_scores("check-fixlog", src, self.crit, "--out", self.out, *extra)

    def test_splits_and_strips_trailing_blanks(self):
        r = self.run_it('The text.\n\nFIXLOG\nP1 - x\nP2 - y\nP3 - z\n\n\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.out, encoding="utf-8").read(), "The text.\n")
        self.assertIn("fixlog OK", r.stdout)

    def test_tolerant_header_markdown(self):
        r = self.run_it('Text.\n\n## FIXLOG\nP1 - a\nP2 - b\nP3 - c\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.out, encoding="utf-8").read(), "Text.\n")

    def test_p_line_leak_fails(self):
        r = self.run_it('Text.\nP1|TOO LITERAL|leaked\nFIXLOG\nP1 - a\nP2 - b\nP3 - c\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("leaked", r.stdout)
        self.assertFalse(os.path.exists(self.out))

    def test_missing_entry_fails(self):
        r = self.run_it('Text.\nFIXLOG\nP1 - a\nP3 - c\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("P2", r.stdout)
        self.assertIn("no entry", r.stdout)

    def test_duplicate_entry_fails(self):
        # the command's contract is exactly one entry per critique P-number
        r = self.run_it('Text.\nFIXLOG\nP1 - x\nP1 - x again\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than one entry", r.stdout)
        self.assertIn("P1", r.stdout)

    def test_reference_to_another_p_inside_an_entry_is_not_a_duplicate(self):
        # only entry lines count; a mention of P2 inside P1's text is not a second entry
        r = self.run_it('Text.\nFIXLOG\nP1 - x (same issue as P2)\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("fixlog OK", r.stdout)

    def test_missing_log_is_warning_without_require(self):
        # no critique given (the fix-gate path): a missing log is only a warning
        src = tmpfile(self.d, "model2.md", "Just text, no log.\n")
        out2 = os.path.join(self.d, "text2.md")
        r = run_scores("check-fixlog", src, "--out", out2)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warning: no FIXLOG", r.stderr)
        r2 = run_scores("check-fixlog", src, "--out", out2, "--require-log")
        self.assertEqual(r2.returncode, 1)

    def test_nofix_reported(self):
        r = self.run_it('Text.\nFIXLOG\nP1 - NO-FIX: already fine\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("NO-FIX: P1", r.stdout)

    def test_strips_leading_meta_header(self):
        # the auto-repair path sometimes prefixes "**Full corrected translation**"
        r = self.run_it('**Full corrected translation**\n\nThe text.\nFIXLOG\nP1 - x\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.out, encoding="utf-8").read(), "The text.\n")
        self.assertIn("stripped meta-header", r.stdout)

    def test_strips_markdown_fence_rules(self):
        # an earlier run: the auto-repair output came fenced ("---" rules top and bottom); the
        # rules were staged into the -P until the strip learned to drop them.
        r = self.run_it('Full corrected translation:\n\n---\n\nThe text.\n---\n\n'
                        'FIXLOG\nP1 - x\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.out, encoding="utf-8").read(), "The text.\n")
        self.assertIn("stripped meta-header", r.stdout)

    def test_strips_markdown_heading_variant(self):
        r = self.run_it('# Translation\n\nText.\nFIXLOG\nP1 - x\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(self.out, encoding="utf-8").read(), "Text.\n")

    def test_nofix_commentary_heading_leaked_into_text_fails(self):
        # Ribemont 2026-12-21: a fix-gate repair wrote "## NO-FIX — Flag 1"
        # and its explanation (quoting the binding term) into the text before
        # FIXLOG; staged, it put commentary in the -P and made the deterministic
        # term check pass on the quote inside the note.
        r = self.run_it('Text.\n\n## NO-FIX — Flag 1\n\nFlag 1: "term" — already present.\n\n'
                        'FIXLOG\nP1 - x\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("leaked into the text", r.stdout)
        self.assertFalse(os.path.exists(self.out))

    def test_nofix_note_without_a_heading_is_rejected_too(self):
        r = self.run_it('Text.\nNO-FIX: the passage already says it.\n'
                        'FIXLOG\nP1 - NO-FIX: already fine\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("NO-FIX commentary leaked", r.stdout)

    def test_keeps_prose_that_starts_with_bold(self):
        # a bold lead-in that is not the output naming itself must survive
        r = self.run_it('**Odile** stepped down.\nFIXLOG\nP1 - x\nP2 - y\nP3 - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("**Odile** stepped down.", open(self.out, encoding="utf-8").read())


class TestCheckCritique(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cand = tmpfile(self.d, "cand.md", "The old miller ate baked chestnuts.")

    def run_it(self, crit):
        p = tmpfile(self.d, "critique.md", crit)
        return run_scores("check-critique", p, self.cand)

    def test_valid_passes(self):
        r = self.run_it('P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x; direction: y\n'
                        'P2|FLAT IDIOM|"baked chestnuts" vs \u00ab châtaignes \u00bb - z; direction: w\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("critique OK", r.stdout)

    def test_hallucinated_quote_fails(self):
        r = self.run_it('P1|TOO LITERAL|"text not in the candidate" vs \u00ab le texte \u00bb - x\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found in the candidate", r.stdout)

    def test_quote_matches_across_markdown_emphasis(self):
        # The critic quoted "her crotales, hand cymbals" from a line that
        # italicises *crotales* at first use (a brief rule). Comparing markup
        # read the asterisks as a different string and called a true quote
        # hallucinated, which costs a whole critique re-run to rediscover.
        cand = tmpfile(self.d, "cand-em.md",
                       "stunning him with the clatter of her *crotales*, hand cymbals.")
        p = tmpfile(self.d, "crit-em.md",
                    'P1|RHYTHM / REGISTER|"her crotales, hand cymbals" vs \u00ab ses crotales \u00bb - x\n')
        r = run_scores("check-critique", p, cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("critique OK", r.stdout)

    def test_wrong_quote_still_fails_with_emphasis_folding(self):
        cand = tmpfile(self.d, "cand-em2.md",
                       "stunning him with the clatter of her *crotales*, hand cymbals.")
        p = tmpfile(self.d, "crit-em2.md",
                    'P1|RHYTHM / REGISTER|"her crotales and her hand cymbals" vs \u00ab x \u00bb - y\n')
        r = run_scores("check-critique", p, cand)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found in the candidate", r.stdout)

    def test_non_consecutive_fails(self):
        r = self.run_it('P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x\n'
                        'P3|FLAT IDIOM|"baked chestnuts" vs \u00ab châtaignes \u00bb - z\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("not consecutive", r.stdout)

    def test_missing_french_citation_fails(self):
        r = self.run_it('P1|TOO LITERAL|"The old miller ate" - x\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("cite the French", r.stdout)

    def test_over_cap_entries_fails(self):
        rows = "".join(f'P{i}|TOO LITERAL|"The old miller ate" vs \u00ab x \u00bb - d\n'
                       for i in range(1, 12))
        r = self.run_it(rows)
        self.assertEqual(r.returncode, 1)
        self.assertIn("11 entries (max 10)", r.stdout)

    def test_unknown_category_fails(self):
        r = self.run_it('P1|IDIOMATICITY|"The old miller ate" vs \u00ab le vieux \u00bb - x\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown CATEGORY", r.stdout)

    def test_missing_category_fails(self):
        r = self.run_it('P1|"The old miller ate" vs \u00ab le vieux \u00bb - x\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("no CATEGORY field", r.stdout)

    def test_new_categories_accepted(self):
        r = self.run_it('P1|UNIDIOMATIC COLLOCATION|"The old miller ate" vs \u00ab le vieux \u00bb - x\n'
                        'P2|LITERAL TRAP|"baked chestnuts" vs \u00ab mangeait \u00bb - y\n'
                        'P3|DROPPED MARKED FEATURE|"old miller" vs \u00ab la boucherie \u00bb - z\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_category_spelling_variants_accepted(self):
        # separators and case may drift; the category must still be recognised
        r = self.run_it('P1|rhythm/register|"The old miller ate" vs \u00ab le vieux \u00bb - x\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_max_override_allows_union(self):
        rows = "".join(f'P{i}|TOO LITERAL|"The old miller ate" vs \u00ab x \u00bb - d\n'
                       for i in range(1, 13))
        p = tmpfile(self.d, "critique.md", rows)
        r = run_scores("check-critique", p, self.cand, "--max", "12")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_entry_that_removes_a_qg_pin_fails(self):
        # the critic proposed "versed in" -> "acquainted with",
        # but approved Q22 pins "versed in". The critic never saw the question
        # set, so the conflict reached polish and turned a passing QG contested.
        cand = tmpfile(self.d, "cand-qg.md",
                       "Ivan Ogareff, versed in Tartar customs, understood.")
        q = tmpfile(self.d, "q-qg.md",
                    'Q22|QG|"au courant des m\u0153urs tartares" is "versed in", '
                    'not "up to date with".\n')
        p = tmpfile(self.d, "crit-qg.md",
                    'P1|OVER-PARTICULARISING|"versed in Tartar customs" vs '
                    '\u00ab au courant des m\u0153urs tartares \u00bb - x\n')
        r = run_scores("check-critique", p, cand, "--questions", q)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("pinned by Q22", r.stdout)
        self.assertIn("versed in", r.stdout)

    def test_entry_removing_a_forbidden_form_is_not_blocked(self):
        # Q22 quotes "up to date with" as the fault; a critique fixing that fault
        # must pass, so the pin scan cannot treat every quote in a QG as binding.
        cand = tmpfile(self.d, "cand-qg2.md",
                       "Ivan Ogareff, up to date with Tartar customs, understood.")
        q = tmpfile(self.d, "q-qg2.md",
                    'Q22|QG|"au courant des m\u0153urs tartares" is "versed in", '
                    'not "up to date with".\n')
        p = tmpfile(self.d, "crit-qg2.md",
                    'P1|LITERAL TRAP|"up to date with Tartar customs" vs '
                    '\u00ab au courant des m\u0153urs tartares \u00bb - x\n')
        r = run_scores("check-critique", p, cand, "--questions", q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_common_word_pins_do_not_block_unrelated_entries(self):
        # Q24 pins pronoun style ("one"/"you"); those common words occur inside
        # ordinary quotes (and inside words: "young", "mentioned"), so they must
        # not flag an entry that fixes a different span. Observed in the
        # Ribemont run: five audit entries failed check-critique on Q24.
        cand = tmpfile(self.d, "cand-common.md",
                       "One doesn't mention the little young man's maps.")
        q = tmpfile(self.d, "q-common.md",
                    'Q24|QG|`on` rendered as impersonal "one"/"you" rather than "we".\n')
        p = tmpfile(self.d, "crit-common.md",
                    'P1|UNIDIOMATIC COLLOCATION|"One doesn\'t mention" vs '
                    '\u00ab on ne mentionne pas \u00bb - x; direction: y\n'
                    'P2|UNIDIOMATIC COLLOCATION|"the little young man" vs '
                    '\u00ab le petit jeune homme \u00bb - x; direction: y\n')
        r = run_scores("check-critique", p, cand, "--questions", q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_pin_conflict_matches_whole_words_only(self):
        # "versed in" is a real pin; it must not match inside "conversed in".
        cand = tmpfile(self.d, "cand-conv.md",
                       "He was conversed in Tartar customs.")
        q = tmpfile(self.d, "q-conv.md",
                    'Q22|QG|"au courant des m\u0153urs tartares" is "versed in", '
                    'not "up to date with".\n')
        p = tmpfile(self.d, "crit-conv.md",
                    'P1|OVER-PARTICULARISING|"conversed in Tartar customs" vs '
                    '\u00ab au courant des m\u0153urs tartares \u00bb - x\n')
        r = run_scores("check-critique", p, cand, "--questions", q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_drop_critique_removes_an_entry_that_removes_a_brief_pin_and_renumbers(self):
        # A brief ruling is as authoritative as a QG. The audit called the
        # crowning image a calque, but the change review said the plain verb
        # loses it; the brief pins the image, so the conflicting entry must go
        # before polish sees it.
        cand = tmpfile(self.d, "cand-briefpin.md",
                       "The faint vapour that crowned them came from the coals. "
                       "The old miller ate.")
        q = tmpfile(self.d, "q-briefpin.md", "")
        brief = tmpfile(self.d, "brief-briefpin.md",
                        '- [R32] Keep "that crowned them" for the coals.\n')
        p = tmpfile(self.d, "crit-briefpin.md",
                    'P1|UNIDIOMATIC COLLOCATION|"that crowned them" vs '
                    '\u00ab qui les couronnait \u00bb - x\n'
                    'P2|FLAT IDIOM|"the old miller" vs \u00ab le vieux \u00bb - y\n')
        r = run_scores("drop-critique", p, "--questions", q, "--brief", brief,
                       "--candidate", cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dropped P1", r.stdout)
        self.assertIn("R32", r.stdout)
        body = open(p, encoding="utf-8").read()
        self.assertNotIn("crowned", body)
        self.assertIn('P1|FLAT IDIOM|"the old miller"', body)

    def test_drop_critique_keeps_an_entry_when_the_brief_quote_is_forbidden(self):
        # "Never use X; write Y" forbids X. Only the positive rendering is a pin.
        cand = tmpfile(self.d, "cand-briefneg.md",
                       "The faint vapour that crowned them came from the coals.")
        q = tmpfile(self.d, "q-briefneg.md", "")
        brief = tmpfile(self.d, "brief-briefneg.md",
                        '- [R1] Never use "that crowned them"; write "a vapour above them".\n')
        p = tmpfile(self.d, "crit-briefneg.md",
                    'P1|LITERAL TRAP|"that crowned them" vs '
                    '\u00ab qui les couronnait \u00bb - x\n')
        r = run_scores("drop-critique", p, "--questions", q, "--brief", brief,
                       "--candidate", cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to drop", r.stdout)
        self.assertIn("crowned", open(p, encoding="utf-8").read())

    def test_drop_critique_keeps_an_entry_when_the_brief_pin_is_not_in_the_candidate(self):
        # The pin protects a rendering the candidate still carries. Once the
        # rendering is gone, an entry about that span is not a conflict.
        cand = tmpfile(self.d, "cand-briefgone.md",
                       "The faint vapour that hung above them came from the coals.")
        q = tmpfile(self.d, "q-briefgone.md", "")
        brief = tmpfile(self.d, "brief-briefgone.md",
                        '- [R32] Keep "that crowned them" for the coals.\n')
        p = tmpfile(self.d, "crit-briefgone.md",
                    'P1|LITERAL TRAP|"that hung above them" vs '
                    '\u00ab qui les couronnait \u00bb - x\n')
        r = run_scores("drop-critique", p, "--questions", q, "--brief", brief,
                       "--candidate", cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to drop", r.stdout)
        self.assertIn("hung above", open(p, encoding="utf-8").read())

    def test_drop_critique_removes_the_conflict_and_renumbers(self):
        cand = tmpfile(self.d, "cand-drop.md",
                       "Ivan Ogareff, versed in Tartar customs, understood the old miller.")
        q = tmpfile(self.d, "q-drop.md",
                    'Q22|QG|"au courant des m\u0153urs tartares" is "versed in", '
                    'not "up to date with".\n')
        p = tmpfile(self.d, "crit-drop.md",
                    'P1|OVER-PARTICULARISING|"versed in Tartar customs" vs '
                    '\u00ab au courant \u00bb - x\n'
                    'P2|FLAT IDIOM|"the old miller" vs \u00ab le vieux \u00bb - y\n')
        r = run_scores("drop-critique", p, "--questions", q, "--candidate", cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dropped P1", r.stdout)
        body = open(p, encoding="utf-8").read()
        self.assertNotIn("versed in Tartar customs", body)
        self.assertIn("P1|FLAT IDIOM|\"the old miller\"", body)
        r2 = run_scores("check-critique", p, cand, "--questions", q)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)


class TestCheckForeword(unittest.TestCase):
    """A foreword may quote the translation, so a quoted English phrase must be
    the the translation's wording. A first draft quoted "Tartar manners" while
    the text reads "Tartar customs" (Q22's pin)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.text = tmpfile(self.d, "text.md",
                            "Ivan Ogareff, versed in Tartar customs, understood; "
                            "among the *houris* of Mahomet's heaven.")

    def run_it(self, fw):
        f = tmpfile(self.d, "foreword.md", fw)
        return run_scores("check-foreword", f, self.text)

    def test_quote_present_passes(self):
        r = self.run_it('Readers meet "versed in Tartar customs" here.\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("foreword OK", r.stdout)

    def test_made_up_quote_fails(self):
        r = self.run_it('Readers meet "versed in Tartar manners" here.\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not found in the translation", r.stdout)
        self.assertIn("Tartar manners", r.stdout)

    def test_emphasis_is_presentation_not_wording(self):
        r = self.run_it('The text names "houris of Mahomet\'s heaven".\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_french_guillemets_are_not_a_translation_quote(self):
        r = self.run_it('The period phrase \u00ab m\u0153urs tartares \u00bb is flagged.\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 quoted phrase", r.stdout)

    def test_unbalanced_quotes_fail(self):
        r = self.run_it('Readers meet "Tartar customs here.\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("unbalanced", r.stdout + r.stderr)

    def test_em_dash_fails(self):
        r = self.run_it('The text says "Tartar customs" \u2014 and more.\n')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("em dash", r.stdout + r.stderr)

    def test_empty_foreword_fails(self):
        r = self.run_it("\n\n")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("empty", r.stdout + r.stderr)


class TestVerifySubprocess(unittest.TestCase):
    """verify is the polish regression gate: exit 0 clean, 3 contested, 2 fail."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.q = tmpfile(self.d, "q.md", "Q01|QG|a\nQ02|QG|b\n")
        self.gate = os.path.join(self.d, "gate"); os.makedirs(self.gate)
        self.align = os.path.join(self.d, "align"); os.makedirs(self.align)
        self.cand = os.path.join(self.d, "cand"); os.makedirs(self.cand)
        self.fq = os.path.join(self.d, "factqa"); os.makedirs(self.fq)
        self.adj = os.path.join(self.d, "adj")

    def gate_yes(self, alias="p", judges=("mm", "mimo", "gem")):
        for j in judges:
            tmpfile(self.gate, f"{alias}--{j}.md", "Q01|Yes|\nQ02|Yes|\n")

    def align_ok(self, alias="p", judges=("mm", "mimo", "gem")):
        for j in judges:
            tmpfile(self.align, f"{alias}--{j}.md", "S1|OK|\n")

    def verify(self, alias="p", *extra):
        return run_scores("verify", "--gate", self.gate, "--questions", self.q,
                          "--align", self.align, "--cand", self.cand,
                          "--factqa", self.fq, "--adjudicate", self.adj, *extra, alias)

    def test_clean_exit_0(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "clean text\n")
        r = self.verify()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "VERIFY PASS")

    def test_polish_losing_a_term_exits_2(self):
        self.gate_yes("p-P"); self.align_ok("p-P")
        tmpfile(self.cand, "p.md", "The miller ate.\n")
        tmpfile(self.cand, "p-P.md", "The shoemaker ate.\n")
        terms = tmpfile(self.d, "terms.txt", "miller\n")
        r = self.verify("p-P", "--terms", terms)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("terms: 0/1 missing=['miller']", r.stdout)

    def test_polish_keeps_a_suspect_term_advisory(self):
        # a term absent from the unpolished candidate too is not a polish loss
        self.gate_yes("p-P"); self.align_ok("p-P")
        tmpfile(self.cand, "p.md", "The shoemaker ate.\n")
        tmpfile(self.cand, "p-P.md", "The shoemaker ate well.\n")
        terms = tmpfile(self.d, "terms.txt", "kept winking shrewdly\n")
        r = self.verify("p-P", "--terms", terms)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(+1 suspect)", r.stdout)

    def test_polish_keeps_an_inflection_term_advisory(self):
        # the term list said "drums", every producer wrote "a kind of
        # frame drum". flags and pick demoted the singular/plural fragment, but
        # verify only demoted multi-word terms, so a correct -P failed the
        # regression on a term pick had already called advisory.
        for al in ("a", "b", "p-P"):
            self.gate_yes(al)
        tmpfile(self.cand, "a.md", "the rumbling of a kind of frame drum\n")
        tmpfile(self.cand, "b.md", "a kind of frame drum rumbled\n")
        tmpfile(self.cand, "p-P.md", "the rumbling of a kind of frame drum\n")
        self.align_ok("p-P")
        terms = tmpfile(self.d, "terms.txt", "drums\n")
        r = self.verify("p-P", "--terms", terms)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(+1 suspect)", r.stdout)
        self.assertNotIn("missing=", r.stdout)

    def test_dropped_binding_article_exits_2(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "the son of Blanchotte\n")
        binding = tmpfile(self.d, "binding.md", "1. **la Blanchotte** - keep.\n")
        r = self.verify("p", "--binding", binding)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("names: missing=la Blanchotte", r.stdout)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "VERIFY FAIL")

    def test_majority_no_exit_2(self):
        for j in ("mm", "mimo", "gem"):
            tmpfile(self.gate, f"p--{j}.md", "Q01|No|x\nQ02|Yes|\n")
        self.align_ok(); tmpfile(self.cand, "p.md", "t\n")
        r = self.verify()
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "VERIFY FAIL")

    def test_lone_no_exit_3(self):
        tmpfile(self.gate, "p--mm.md", "Q01|No|x\nQ02|Yes|\n")
        tmpfile(self.gate, "p--mimo.md", "Q01|Yes|\nQ02|Yes|\n")
        tmpfile(self.gate, "p--gem.md", "Q01|Yes|\nQ02|Yes|\n")
        self.align_ok(); tmpfile(self.cand, "p.md", "t\n")
        r = self.verify()
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "VERIFY CONTESTED")

    def test_coverage_miss_exit_2(self):
        self.gate_yes()
        tmpfile(self.align, "p--mm.md", "S1|MISSING|d\n")
        tmpfile(self.align, "p--mimo.md", "S1|MISSING|d\n")
        tmpfile(self.align, "p--gem.md", "S1|OK|\n")
        tmpfile(self.cand, "p.md", "t\n")
        r = self.verify()
        self.assertEqual(r.returncode, 2, r.stdout)

    def test_partial_coverage_exit_3(self):
        self.gate_yes()
        tmpfile(self.align, "p--mm.md", "S1|OK|\n")   # only one align judge
        tmpfile(self.cand, "p.md", "t\n")
        r = self.verify()
        self.assertEqual(r.returncode, 3, r.stdout)

    def test_missing_term_exit_2(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "no gloss here\n")
        terms = tmpfile(self.d, "terms.txt", "miller\n")
        r = self.verify("p", "--terms", terms)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("miller", r.stdout)

    def test_factqa_miss_writes_adj_and_is_contested(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "t\n")
        tmpfile(self.fq, "questions.md", "Q1: How many?\n")
        tmpfile(self.fq, "answers-source.md", "Q1: three\n")
        tmpfile(self.fq, "p.cmp.md", "Q1|DIFF|A: x / B: y\n")
        r = self.verify("p", "--write-adj")
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.fq, "p.adj.md")))
        self.assertIn("[1] (unadjudicated)", r.stdout)

    def test_factqa_adjudication_majority_clears(self):
        # 2 Yes of 3 is a decision, not a tie: the gate asks whether the
        # candidate can ship, and a source-visible majority says the miss is
        # not real. Only a no-majority split escalates.
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "t\n")
        tmpfile(self.fq, "questions.md", "Q1: How many?\n")
        tmpfile(self.fq, "answers-source.md", "Q1: three\n")
        tmpfile(self.fq, "p.cmp.md", "Q1|DIFF|A: x / B: y\n")
        tmpfile(self.fq, "p.adj.md", "Q01|QG|fact check\n")
        os.makedirs(self.adj)
        tmpfile(self.adj, "p--mm.md", "Q01|Yes|ok\n")
        tmpfile(self.adj, "p--mimo.md", "Q01|No|bad\n")
        tmpfile(self.adj, "p--gem.md", "Q01|Yes|ok\n")
        r = self.verify("p")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_factqa_no_majority_split_still_exits_3(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "t\n")
        tmpfile(self.fq, "questions.md", "Q1: How many?\n")
        tmpfile(self.fq, "answers-source.md", "Q1: three\n")
        tmpfile(self.fq, "p.cmp.md", "Q1|DIFF|A: x / B: y\n")
        tmpfile(self.fq, "p.adj.md", "Q01|QG|fact check\n")
        os.makedirs(self.adj)
        tmpfile(self.adj, "p--mm.md", "Q01|Yes|ok\n")
        tmpfile(self.adj, "p--mimo.md", "Q01|No|bad\n")
        tmpfile(self.adj, "p--gem.md", "Q01|Maybe|unsure\n")
        r = self.verify("p")
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("CONTESTED", r.stdout)

    def test_factqa_confirmed_miss_exit_2(self):
        self.gate_yes(); self.align_ok()
        tmpfile(self.cand, "p.md", "t\n")
        tmpfile(self.fq, "questions.md", "Q1: How many?\n")
        tmpfile(self.fq, "answers-source.md", "Q1: three\n")
        tmpfile(self.fq, "p.cmp.md", "Q1|DIFF|A: x / B: y\n")
        tmpfile(self.fq, "p.adj.md", "Q01|QG|fact check\n")
        os.makedirs(self.adj)
        for j in ("mm", "mimo"):
            tmpfile(self.adj, f"p--{j}.md", "Q01|No|four\n")
        r = self.verify("p")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("FAIL", r.stdout)


class TestDropUnlocated(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cand = tmpfile(self.d, "cand.md", "The old miller ate baked chestnuts.")

    def crit(self, name, text):
        return tmpfile(self.d, name, text)

    def run_it(self, crit_path):
        return run_scores("drop-unlocated", crit_path, self.cand)

    def test_phantom_dropped_with_reason_real_kept_and_renumbered(self):
        p = self.crit("c1.md",
                      'P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x\n'
                      'P2|FLAT IDIOM|"a phantom passage" vs \u00ab le vide \u00bb - y\n'
                      'P3|RHYTHM|"baked chestnuts" vs \u00ab ch\u00e2taignes \u00bb - z\n')
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dropped P2 (quoted English not found in the candidate: 'a phantom passage')",
                      r.stdout)
        self.assertIn("kept 2 of 3 entries", r.stdout)
        kept = open(p, encoding="utf-8").read()
        self.assertIn('P1|TOO LITERAL|"The old miller ate"', kept)
        self.assertIn('P2|RHYTHM|"baked chestnuts"', kept)
        self.assertNotIn("phantom", kept)

    def test_entry_without_english_quote_is_dropped(self):
        p = self.crit("c2.md", 'P1|TOO LITERAL|vs \u00ab le vieux \u00bb - x; direction: y\n')
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dropped P1 (does not quote an English span in double quotes)", r.stdout)
        self.assertIn("kept 0 of 1 entries", r.stdout)
        self.assertEqual(open(p, encoding="utf-8").read().strip(), "")

    def test_ellipsis_span_missing_segment_drops(self):
        p = self.crit("c3.md",
                      'P1|TOO LITERAL|"The old miller...ate chestnuts twice" vs \u00ab x \u00bb - y\n')
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dropped P1", r.stdout)
        # every segment locatable: kept untouched
        p2 = self.crit("c3b.md",
                       'P1|TOO LITERAL|"The old miller...baked chestnuts" vs \u00ab x \u00bb - y\n')
        r2 = self.run_it(p2)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("nothing to drop", r2.stdout)

    def test_short_segments_are_not_required_to_match(self):
        # check-critique skips quoted fragments under 4 normalized characters;
        # the drop boundary must skip them identically.
        p = self.crit("c4.md", 'P1|TOO LITERAL|"his...her" vs \u00ab x \u00bb - y\n')
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to drop", r.stdout)

    def test_emphasis_folding_matches_check_critique(self):
        cand = tmpfile(self.d, "cand-em.md",
                       "stunning him with the clatter of her *crotales*, hand cymbals.")
        p = self.crit("c5.md",
                      'P1|RHYTHM / REGISTER|"her crotales, hand cymbals" vs \u00ab ses crotales \u00bb - x\n')
        r = run_scores("drop-unlocated", p, cand)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to drop", r.stdout)

    def test_non_entry_lines_pass_through_untouched(self):
        p = self.crit("c6.md",
                      "# Polish list\n\nspecificity scan: none\nRR<<1>>|ENTRY|\n"
                      'P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x\n'
                      'P2|FLAT IDIOM|"ghost words" vs \u00ab rien \u00bb - y\n')
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kept = open(p, encoding="utf-8").read()
        self.assertIn("# Polish list", kept)
        self.assertIn("RR<<1>>|ENTRY|", kept)
        self.assertIn('P1|TOO LITERAL|"The old miller ate"', kept)
        self.assertNotIn("ghost words", kept)

    def test_missing_inputs_exit_2_without_touching_files(self):
        p = self.crit("c7.md", 'P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x\n')
        before = open(p, encoding="utf-8").read()
        r = run_scores("drop-unlocated", os.path.join(self.d, "nope.md"), self.cand)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("cannot read", r.stderr)
        r2 = run_scores("drop-unlocated", p, os.path.join(self.d, "nope2.md"))
        self.assertEqual(r2.returncode, 2, r2.stdout + r2.stderr)
        self.assertEqual(open(p, encoding="utf-8").read(), before)

    def test_clean_list_is_left_byte_identical(self):
        p = self.crit("c8.md", 'P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x\n')
        before = open(p, encoding="utf-8").read()
        r = self.run_it(p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to drop (1 entries)", r.stdout)
        self.assertEqual(open(p, encoding="utf-8").read(), before)

    def test_drop_boundary_agrees_with_check_critique(self):
        """The invariant that makes the seam safe: an entry check-critique flags
        for a quote problem is exactly the entry drop-unlocated drops - the
        shared helper (_quote_presence_problems) is what guarantees it."""
        cases = [
            ('P1|TOO LITERAL|"The old miller ate" vs \u00ab le vieux \u00bb - x', False),
            ('P1|FLAT IDIOM|"ghost words" vs \u00ab rien \u00bb - y', True),
            ('P1|TOO LITERAL|vs \u00ab le vieux \u00bb - x', True),
            ('P1|TOO LITERAL|"his...her" vs \u00ab x \u00bb - y', False),
            ('P1|RHYTHM|"The old miller...baked chestnuts" vs \u00ab x \u00bb - y', False),
            ('P1|TOO LITERAL|"The old miller...ghost words" vs \u00ab x \u00bb - y', True),
            # a missing French citation is not a quote problem: the entry stays
            ('P1|TOO LITERAL|"The old miller ate" - x', False),
        ]
        for i, (line, expect_dropped) in enumerate(cases):
            d = tempfile.mkdtemp()
            cp = tmpfile(d, f"c{i}.md", line + "\n")
            cr = run_scores("check-critique", cp, self.cand)
            flagged = ("not found in the candidate" in cr.stdout
                       or "does not quote an English span" in cr.stdout)
            dr = run_scores("drop-unlocated", cp, self.cand)
            dropped = "dropped P1" in dr.stdout
            self.assertEqual(flagged, dropped,
                             f"boundary disagreement on {line!r}: "
                             f"check-critique={flagged}, drop={dropped}")
            self.assertEqual(dropped, expect_dropped, f"unexpected verdict for {line!r}")


class TestMergeCritique(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def run_it(self, cap=None, *files):
        out = os.path.join(self.d, "merged.md")
        args = ["merge-critique"]
        if cap is not None:
            args += ["--cap", str(cap)]
        args += [out, *files]
        r = run_scores(*args)
        return r, (open(out, encoding="utf-8").read() if os.path.exists(out) else "")

    def w(self, name, text):
        return tmpfile(self.d, name, text)

    def test_dedup_keeps_one_and_counts_runs(self):
        a = self.w("a.md", 'P1|OVER-PARTICULARISING|"peeled the glove" vs « déganta » - slow\n')
        b = self.w("b.md", 'P1|OVER-PARTICULARISING|"peeled the glove" vs « déganta » - sensuous\n')
        r, txt = self.run_it(None, a, b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(txt.count("peeled the glove"), 1)
        self.assertIn("P1 first raised by run 1,2", txt)
        self.assertIn("merged 1 entry", r.stdout)

    def test_union_renumbers_and_accumulates(self):
        a = self.w("a.md", 'P1|TOO LITERAL|"a" vs « x » - d\nP2|RHYTHM|"days days" vs « alors » - d\n')
        b = self.w("b.md", 'P1|OVER-GENERALISING|"burst out laughing" vs « bruyant » - d\n')
        r, txt = self.run_it(None, a, b)
        lines = [l for l in txt.splitlines() if l.startswith("P")]
        self.assertEqual([l.split("|")[0] for l in lines], ["P1", "P2", "P3"])
        self.assertIn("burst out laughing", lines[2])

    def test_cap_drops_later_entries(self):
        a = self.w("a.md", "".join(f'P{i}|CAT|"span {i}" vs « fr {i} » - d\n' for i in range(1, 6)))
        b = self.w("b.md", "".join(f'P{i}|CAT|"span {i+5}" vs « fr {i+5} » - d\n' for i in range(1, 5)))
        r, txt = self.run_it(6, a, b)
        self.assertIn("beyond the cap of 6", r.stdout)
        self.assertEqual(sum(1 for l in txt.splitlines() if l.startswith("P")), 6)

    def test_carry_entries_do_not_count_against_the_cap(self):
        # A reopen carries an approved list. Those entries are already live in the
        # text; the cap bounds only what the fresh runs add, so a long approved
        # list cannot starve a fresh finding (the first live reopen did exactly that).
        prev = self.w("prev.md", "".join(
            f'P{i}|RHYTHM|"old {i}" vs « ancien {i} » - d\n' for i in range(1, 6)))
        fresh = self.w("fresh.md", "".join(
            f'P{i}|FLAT IDIOM|"new {i}" vs « neuf {i} » - d\n' for i in range(1, 7)))
        out = os.path.join(self.d, "merged.md")
        r = run_scores("merge-critique", "--cap", "3", "--carry", prev, out, fresh)
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(out, encoding="utf-8").read()
        lines = [l for l in txt.splitlines() if l.startswith("P")]
        self.assertEqual(len(lines), 8)          # 5 carried + 3 fresh
        self.assertIn('"old 5"', txt)
        self.assertIn('"new 3"', txt)
        self.assertNotIn('"new 4"', txt)

    def test_single_run_passthrough_has_footer(self):
        a = self.w("a.md", 'P1|TOO LITERAL|"a" vs « x » - d\n')
        r, txt = self.run_it(None, a)
        self.assertIn("P1|", txt)
        self.assertIn("merged from 1 run", txt)

    def test_category_conflict_noted(self):
        a = self.w("a.md", 'P1|TOO LITERAL|"span" vs « fr » - d\n')
        b = self.w("b.md", 'P1|FLAT IDIOM|"span" vs « fr » - d\n')
        r, txt = self.run_it(None, a, b)
        self.assertEqual(txt.count('"span" vs « fr »'), 1)
        self.assertIn("categorised as TOO LITERAL and FLAT IDIOM", txt)

    def test_output_equals_input_rejected(self):
        a = self.w("a.md", 'P1|X|"a" vs « b » - d\n')
        r = run_scores("merge-critique", a, a)
        self.assertEqual(r.returncode, 1)

    def test_carry_seeds_first_and_wins(self):
        prev = self.w("prev.md", 'P1|RHYTHM|"old span" vs « ancien » - d\n')
        fresh = self.w("fresh.md", 'P1|TOO LITERAL|"new span" vs « neuf » - d\n'
                                   'P2|RHYTHM|"old span" vs « ancien » - reworded\n')
        out = os.path.join(self.d, "merged.md")
        r = run_scores("merge-critique", "--carry", prev, out, fresh)
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(out, encoding="utf-8").read()
        lines = [l for l in txt.splitlines() if l.startswith("P")]
        # carried entry keeps its words and comes first; the fresh reword is deduped
        self.assertIn("old span", lines[0])
        self.assertEqual(txt.count("old span"), 1)
        self.assertIn("carried from the previous list", txt)

    def test_carry_drops_entry_already_applied(self):
        prev = self.w("prev.md", 'P1|RHYTHM|"applied span" vs « ancien » - d\n'
                                 'P2|TOO LITERAL|"live span" vs « neuf » - d\n')
        applied = self.w("cand.md", "The live span is still here, but the weak phrase was rewritten.\n")
        fresh = self.w("fresh.md", 'P1|FLAT IDIOM|"another span" vs « x » - d\n')
        out = os.path.join(self.d, "merged.md")
        r = run_scores("merge-critique", "--carry", prev, "--carry-text", applied, out, fresh)
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(out, encoding="utf-8").read()
        self.assertIn("live span", txt)
        self.assertNotIn("applied span", txt)
        self.assertIn("carried: 1", r.stdout)


class TestCalibOmittedMutant(unittest.TestCase):
    """A KEY row marked 'omitted' is not a planted mutant: its verdict files may
    exist, but calib must not require the gate to catch it (an earlier report claimed
    8/8 while M6 was a licensed change nobody should catch)."""

    def test_omitted_mutant_is_ignored(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "Q01|QG|polarity kept.\n")
        cal = os.path.join(d, "calib"); os.makedirs(cal)
        parent = {"parent--mm.md": "Q01|Yes|ok\n"}
        for n, txt in parent.items():
            open(os.path.join(cal, n), "w").write(txt)
        # m1: a real fault, caught by the only judge (majority 1 of 1)
        open(os.path.join(cal, "m1--mm.md"), "w").write("Q01|No|x\n")
        # m2: an omitted row, verdicts present and all-Yes (must be ignored)
        open(os.path.join(cal, "m2--mm.md"), "w").write("Q01|Yes|ok\n")
        key = tmpfile(d, "KEY.md",
                      "M1|polarity inverted|expects: Q01\n"
                      "M2|omitted: a licensed change, not planted|\n")
        r = subprocess.run([sys.executable, str(SCORES), "calib", q, cal, key],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CALIB PASS", r.stdout)
        self.assertNotIn("<-- MISSED", r.stdout)


class TestReportDispositions(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def w(self, name, text):
        return tmpfile(self.d, name, text)

    def run_it(self, rep, *runs, carry=None):
        out = os.path.join(self.d, "disp.md")
        args = ["report-dispositions"]
        if carry:
            args += ["--carry", carry]
        args += [rep, out, *runs]
        r = run_scores(*args)
        return r, (open(out, encoding="utf-8").read() if os.path.exists(out) else "")

    def test_every_item_gets_a_line_and_missing_fails(self):
        rep = self.w("report.md", "one <<1>> two <<2>> three <<3>>\n")
        run = self.w("run.md", "RR<<1>>|ENTRY|\nRR<<2>>|HANDLED|now satisfied\n")
        r, txt = self.run_it(rep, run)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("<<3>>", r.stdout)          # the missing item is listed
        self.assertIn("RR<<1>>|ENTRY|", txt)
        self.assertIn("RR<<2>>|HANDLED|now satisfied", txt)
        self.assertNotIn("<<3>>", txt)            # never fabricated

    def test_complete_table_passes(self):
        rep = self.w("report.md", "one <<1>> two <<2>>\n")
        run = self.w("run.md", "RR<<1>>|ENTRY|\nRR<<2>>|HANDLED|carried by context\n")
        r, txt = self.run_it(rep, run)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("every report item has a disposition (2 item(s))", r.stdout)

    def test_entry_wins_over_handled_across_runs(self):
        rep = self.w("report.md", "one <<1>>\n")
        a = self.w("a.md", "RR<<1>>|HANDLED|fine\n")
        b = self.w("b.md", "RR<<1>>|ENTRY|\n")
        r, txt = self.run_it(rep, a, b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RR<<1>>|ENTRY|", txt)

    def test_carry_keeps_a_manual_addition(self):
        rep = self.w("report.md", "one <<1>> two <<2>>\n")
        prev = self.w("prev.md", "RR<<2>>|HANDLED|manually recorded\n")
        run = self.w("run.md", "RR<<1>>|ENTRY|\n")
        r, txt = self.run_it(rep, run, carry=prev)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RR<<2>>|HANDLED|manually recorded", txt)


class TestFilterNewEntries(unittest.TestCase):
    """The capped polish loop's stop/no-rework rule: keep an entry only if it is
    not already in the previous list (new) and its span is still in the text
    (unsatisfied). Mechanical - no model judgement."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def w(self, name, text):
        return tmpfile(self.d, name, text)

    def filt(self, cur, prev, text):
        out = os.path.join(self.d, "out.md")
        r = run_scores("filter-new-entries", cur, prev, text, out)
        return r, (open(out, encoding="utf-8").read() if os.path.exists(out) else "")

    def test_keeps_only_new_and_still_present(self):
        cur = self.w("cur.md",
                     'P1|RHYTHM|"still weak" vs « a » - d\n'
                     'P2|FLAT IDIOM|"already fixed" vs « b » - d\n'
                     'P3|TOO LITERAL|"seen before" vs « c » - d\n')
        prev = self.w("prev.md", 'P1|TOO LITERAL|"seen before" vs « c » - d\n')
        text = self.w("t.md", "The still weak phrase and the seen before phrase remain.\n")
        r, out = self.filt(cur, prev, text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("still weak", out)
        self.assertNotIn("already fixed", out)   # span absent -> satisfied
        self.assertNotIn("seen before", out)      # key already in prev -> no rework

    def test_all_satisfied_is_empty(self):
        cur = self.w("cur.md", 'P1|RHYTHM|"gone" vs « a » - d\n')
        prev = self.w("prev.md", 'P1|X|"other" vs « b » - d\n')
        text = self.w("t.md", "nothing matches here\n")
        r, out = self.filt(cur, prev, text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([l for l in out.splitlines() if l.startswith("P")], [])

    def test_renumbered_consecutively(self):
        cur = self.w("cur.md",
                     'P1|A|"alpha here" vs « a » - d\n'
                     'P2|B|"beta here" vs « b » - d\n'
                     'P3|C|"gamma here" vs « c » - d\n')
        prev = self.w("prev.md", "")
        text = self.w("t.md", "alpha here beta here gamma here\n")
        _, out = self.filt(cur, prev, text)
        nums = [l.split("|")[0] for l in out.splitlines() if l.startswith("P")]
        self.assertEqual(nums, ["P1", "P2", "P3"])


class TestContradictoryVerdicts(unittest.TestCase):
    """A No/Maybe whose rationale concludes the text passes (label/reason mismatch)
    must be detectable so the pipeline can re-ask; it is a guard, not a gate."""

    QS = [(1, "QG", "no omissions/additions"), (2, "QG", "numbers kept"), (4, "QQ", "style")]

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def seed(self, judge, text):
        tmpfile(self.d, f"c--{judge}.md", text)
        return (judge, 1, os.path.join(self.d, f"c--{judge}.md"))

    def test_no_with_pass_reason_is_flagged(self):
        f = self.seed("mm", "Q01|No|no clause-level additions or omissions - pass\nQ02|Yes|ok\n")
        bad = scores.contradictory_verdicts(self.QS, [f])
        self.assertEqual([(j, n, v) for j, n, v, _ in bad], [("mm", 1, "no")])

    def test_no_with_real_fault_is_not_flagged(self):
        f = self.seed("mm", "Q01|No|\"three chestnuts\" vs « deux châtaignes » - count changed\nQ02|Yes|ok\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])

    def test_quoted_passed_is_not_a_pass_conclusion(self):
        # A cited translation containing the word "passed" is evidence, not the
        # judge saying the text passes: m3's first-person fault quotes "a cloud
        # of gauze passed", which used to trip the guard, re-ask, then abstain.
        f = self.seed("mm", "Q01|No|\"and I would have said that a cloud of gauze passed\" vs « on eût dit qu'un nuage de gaze passait » - first-person shift\nQ02|Yes|ok\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])

    def test_quoted_passed_curly_and_guillemets_not_flagged(self):
        f = self.seed("mm", "Q01|No|“a cloud of gauze passed” vs « passé » - first-person shift\nQ02|Yes|ok\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])

    def test_scoped_pass_on_other_pins_is_not_flagged(self):
        # qwen's correct No on calibration mutant m8 (2026-12-16) ended
        # "…; other pins (loins, counts, order) pass." — the pass belongs to
        # the subset, not the whole text.
        f = self.seed("qw", 'Q01|No|Required quotation missing: "hold a Bourse" instead of pinned "a few officials hold a stock exchange."; other pins (loins, blow, panes, counts, order) pass.\nQ02|Yes|ok\n')
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])
        f2 = self.seed("qw2", "Q01|No|one clause dropped; the rest passes.\nQ02|Yes|ok\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f2]), [])
        # but an unqualified pass conclusion is still a contradiction
        f3 = self.seed("qw3", "Q01|No|no clause-level additions or omissions - pass\nQ02|Yes|ok\n")
        self.assertEqual(len(scores.contradictory_verdicts(self.QS, [f3])), 1)

    def test_maybe_with_pass_reason_is_flagged(self):
        f = self.seed("gem", "Q01|Maybe|no violation, satisfies the question\n")
        self.assertEqual(len(scores.contradictory_verdicts(self.QS, [f])), 1)

    def test_yes_is_never_flagged(self):
        f = self.seed("mimo", "Q01|Yes|nothing added or omitted\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])

    def test_qq_not_checked(self):
        f = self.seed("mm", "Q04|No|pass\n")
        self.assertEqual(scores.contradictory_verdicts(self.QS, [f]), [])

    def test_check_verdicts_subprocess_exit(self):
        good = tmpfile(self.d, "g.md", "Q01|Yes|ok\n")
        bad = tmpfile(self.d, "b.md", "Q01|No|nothing added or omitted - pass\n")
        q = tmpfile(self.d, "q.md", "Q01|QG|a\n")
        self.assertEqual(run_scores("check-verdicts", good, q).returncode, 0)
        r = run_scores("check-verdicts", bad, q)
        self.assertEqual(r.returncode, 1)
        self.assertIn("reads as a pass", r.stdout)
        quoted = tmpfile(self.d, "qp.md", "Q01|No|\"a cloud of gauze passed\" vs « on eût dit » - first-person shift\n")
        self.assertEqual(run_scores("check-verdicts", quoted, q).returncode, 0)

    def test_duplicate_verdicts_helper(self):
        p = tmpfile(self.d, "dup.md", "Q01|Yes|a\nQ02|Yes|b\nQ01|No|c\n")
        self.assertEqual(scores.duplicate_verdicts(p, {1, 2}), [1])
        self.assertEqual(scores.duplicate_verdicts(p, {2}), [])
        self.assertEqual(scores.duplicate_verdicts(os.path.join(self.d, "nope"), {1}), [])

    def test_check_verdicts_flags_a_repeated_answer(self):
        # a judge that revises (first Yes, later No) must be re-asked, not silently
        # parsed as its first answer (this discarded a correct catch on m5)
        dup = tmpfile(self.d, "r.md", "Q01|Yes|no clause omitted\nQ01|No|the line is omitted\n")
        q = tmpfile(self.d, "q.md", "Q01|QG|a\n")
        r = run_scores("check-verdicts", dup, q)
        self.assertEqual(r.returncode, 1)
        self.assertIn("repeated verdict", r.stdout)

    def test_identical_repeat_is_still_flagged(self):
        dup = tmpfile(self.d, "r2.md", "Q01|Yes|ok\nQ01|Yes|ok\n")
        q = tmpfile(self.d, "q2.md", "Q01|QG|a\n")
        self.assertEqual(run_scores("check-verdicts", dup, q).returncode, 1)

    def test_missing_gate_question_is_flagged(self):
        # a judge that answers a QQ question but drops a QG one still reaches the
        # line count; check-verdicts must flag the missing gate question
        q = tmpfile(self.d, "qm.md", "Q01|QG|a\nQ02|QG|b\nQ03|QQ|c\n")
        v = tmpfile(self.d, "vm.md", "Q01|Yes|ok\nQ03|Yes|answered a QQ one\n")
        r = run_scores("check-verdicts", v, q)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Q02", r.stdout)
        self.assertIn("no verdict line", r.stdout)

    def test_extra_question_id_is_flagged(self):
        # a judge continued numbering past the end of the list, so the gate
        # accepted a file that check-ids then refused on reuse, stranding rank
        q = tmpfile(self.d, "qx.md", "Q01|QG|a\nQ02|QG|b\n")
        v = tmpfile(self.d, "vx.md", "Q01|Yes|ok\nQ02|Yes|ok\nQ03|Yes|invented\n")
        r = run_scores("check-verdicts", v, q)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Q03", r.stdout)
        self.assertIn("not a question", r.stdout)

    def test_parse_judge_keeps_first_duplicate(self):
        p = tmpfile(self.d, "dup.md", "Q01|No|first\nQ01|Yes|second\n")
        self.assertEqual(scores.parse_judge(p)[1], ("no", "first"))


class TestDepStamps(unittest.TestCase):
    """The dependency-staleness guard: a derived artefact records its inputs so a
    consumer can tell when they changed (the bug where a stale terms.txt silently
    judged candidates against an old glossary)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_roundtrip_then_change(self):
        a = tmpfile(self.d, "a.md", "one\n")
        b = tmpfile(self.d, "b.md", "two\n")
        stamp = os.path.join(self.d, "s.json")
        self.assertEqual(run_scores("dep-write", stamp, a, b).returncode, 0)
        self.assertEqual(run_scores("dep-check", stamp, a, b).returncode, 0)
        with open(b, "w", encoding="utf-8") as fh:
            fh.write("changed\n")
        r = run_scores("dep-check", stamp, a, b)
        self.assertEqual(r.returncode, 1)
        self.assertIn("changed", r.stdout)

    def test_no_stamp_is_current(self):
        a = tmpfile(self.d, "a.md", "x\n")
        self.assertEqual(
            run_scores("dep-check", os.path.join(self.d, "nope.json"), a).returncode, 0)

    def test_unrecorded_paths_are_ignored(self):
        a = tmpfile(self.d, "a.md", "x\n")
        b = tmpfile(self.d, "b.md", "y\n")
        stamp = os.path.join(self.d, "s.json")
        run_scores("dep-write", stamp, a)
        self.assertEqual(run_scores("dep-check", stamp, a, b).returncode, 0)

    def test_missing_input_reads_as_changed(self):
        a = tmpfile(self.d, "a.md", "x\n")
        stamp = os.path.join(self.d, "s.json")
        run_scores("dep-write", stamp, a)
        os.unlink(a)
        r = run_scores("dep-check", stamp, a)
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing", r.stdout)

    def test_exact_refuses_an_input_the_stamp_never_saw(self):
        # A shadow drafted before the glossary existed has a stamp without it;
        # a plain dep-check would call that current and launder the stale draft.
        a = tmpfile(self.d, "a.md", "x\n")
        b = tmpfile(self.d, "b.md", "y\n")
        stamp = os.path.join(self.d, "s.json")
        run_scores("dep-write", stamp, a)
        self.assertEqual(run_scores("dep-check", stamp, a, b).returncode, 0)
        r = run_scores("dep-check", stamp, a, b, "--exact")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unstamped", r.stdout)
        self.assertIn(b, r.stdout)


class TestChangedSpans(unittest.TestCase):
    def test_sentence_diff_pairs_change(self):
        ch = scores.split_changes("The cat sat. It was old.", "The cat sat. It was ancient.")
        self.assertEqual(len(ch), 1)
        n, o, nw = ch[0]
        self.assertIn("old", o)
        self.assertIn("ancient", nw)

    def test_identical_has_no_changes(self):
        self.assertEqual(scores.split_changes("Same text.", "Same text."), [])

    def test_added_clause_is_a_change(self):
        ch = scores.split_changes("He laughed.", "He laughed, loud and brash.")
        self.assertEqual(len(ch), 1)
        self.assertIn("brash", ch[0][2])

    def test_parse_changes(self):
        d = tempfile.mkdtemp()
        p = tmpfile(d, "c.md", "C01|OLD: a || NEW: b\nnoise\n")
        self.assertEqual(scores.parse_changes(p), {1: ("OLD: a", "NEW: b")})


class TestReviewStatus(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.changes = {1: ("old1", "new1"), 2: ("old2", "new2")}

    def seed(self, judge, text):
        tmpfile(self.d, f"p--{judge}.md", text)

    def test_majority_added_is_fail(self):
        self.seed("mm", "C01|ADDED|brash\nC02|OK|\n")
        self.seed("mimo", "C01|ADDED|brash\nC02|OK|\n")
        self.seed("gem", "C01|OK|\nC02|OK|\n")
        status, fails, contested, detail = scores.review_status(
            self.changes, scores.gate_files(self.d, "p"))
        self.assertEqual((status, fails), ("FAIL", [1]))
        self.assertEqual(detail[1][0][1], "added")

    def test_lone_dissent_is_contested(self):
        self.seed("mm", "C01|OVERCORRECTED|tugged\nC02|OK|\n")
        self.seed("mimo", "C01|OK|\nC02|OK|\n")
        self.seed("gem", "C01|OK|\nC02|OK|\n")
        status, _, contested, _ = scores.review_status(self.changes, scores.gate_files(self.d, "p"))
        self.assertEqual((status, contested), ("CONTESTED", [1]))

    def test_all_ok_passes(self):
        for j in ("mm", "mimo", "gem"):
            self.seed(j, "C01|OK|\nC02|OK|\n")
        self.assertEqual(scores.review_status(self.changes, scores.gate_files(self.d, "p"))[0], "PASS")

    def test_unanswered_counts_non_ok(self):
        self.seed("mm", "C01|OK|\n")   # C02 unanswered by every judge
        self.seed("mimo", "C01|OK|\n")
        self.seed("gem", "C01|OK|\n")
        status, fails, _contested, _ = scores.review_status(self.changes, scores.gate_files(self.d, "p"))
        self.assertEqual((status, fails), ("FAIL", [2]))

    def test_parse_review(self):
        d = tempfile.mkdtemp()
        p = tmpfile(d, "r.md", "C01|ADDED|colour not in source\nC02|ok|\nC03|LOST|dropped 'even'\n")
        self.assertEqual(scores.parse_review(p),
                         {1: ("added", "colour not in source"), 2: ("ok", ""),
                          3: ("lost", "dropped 'even'")})

    def test_parse_review_tolerates_a_non_pipe_separator(self):
        # A judge that writes "C01|OK — reason" (em dash instead of the second
        # pipe) still delivered a verdict; the validator accepted it, so the
        # aggregator must parse it rather than score every span as unanswered.
        d = tempfile.mkdtemp()
        p = tmpfile(d, "r.md", "C01|OK — matches the source\nC02|ADDED - extra image\nC03|LOST\n")
        self.assertEqual(scores.parse_review(p),
                         {1: ("ok", "matches the source"),
                          2: ("added", "extra image"), 3: ("lost", "")})


class TestPolishReviewSubprocess(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ch = tmpfile(self.d, "changes.md", "C01|OLD: a || NEW: b\nC02|OLD: c || NEW: d\n")
        self.rd = os.path.join(self.d, "review"); os.makedirs(self.rd)
        self.flags = os.path.join(self.d, "flags.md")

    def run_it(self):
        return run_scores("polish-review", "--changes", self.ch, "--dir", self.rd,
                          "--alias", "p", "--out-flags", self.flags)

    def seed(self, judge, text):
        tmpfile(self.rd, f"p--{judge}.md", text)

    def test_majority_added_exit_2_and_flags(self):
        self.seed("mm", "C01|ADDED|brash\nC02|OK|\n")
        self.seed("mimo", "C01|ADDED|brash\nC02|OK|\n")
        self.seed("gem", "C01|OK|\nC02|OK|\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("CHANGE-REVIEW FAIL", r.stdout)
        self.assertIn("## C01 (change review)", open(self.flags, encoding="utf-8").read())

    def test_all_ok_exit_0(self):
        for j in ("mm", "mimo", "gem"):
            self.seed(j, "C01|OK|\nC02|OK|\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_changed_spans_subprocess(self):
        o = tmpfile(self.d, "o.txt", "He peeled the glove off.")
        n = tmpfile(self.d, "n.txt", "He tugged the glove off.")
        out = os.path.join(self.d, "ch.md")
        r = run_scores("changed-spans", o, n, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("C01|OLD:", open(out, encoding="utf-8").read())


class TestTypeset(unittest.TestCase):
    """typeset is the deterministic presentation pass (#3, #0, #8): quotes,
    blank runs, paragraph convention - idempotent and content-preserving."""

    def alnum(self, s):
        return re.sub(r"[^0-9A-Za-z\u00c0-\u024f]", "", s)

    def test_smarten_dialogue_quotes(self):
        out = scores.typeset_text('"What\'s this?" she said.\n', indent=0)
        self.assertEqual(out, '\u201cWhat\u2019s this?\u201d she said.\n')

    def test_smarten_nested_single_quotes(self):
        out = scores.typeset_text("who calls you 'madame' even\n", indent=0)
        self.assertIn("\u2018madame\u2019", out)

    def test_smarten_nested_single_quotes_outer(self):
        # 'He said 'hello' to her': the span scan paired the outer opening with
        # the inner *opening* quote and fell through to the elision branch, so
        # the outer opening rendered as U+2019. A quote that opens a word can
        # never close a span; the close must open with U+2018 and the inner
        # quote must render as its own opening/closing pair.
        out = scores.typeset_text("'He said 'hello' to her'\n", indent=0)
        self.assertEqual(out, "\u2018He said \u2018hello\u2019 to her\u2019\n")
        out = scores.typeset_text("'outer 'inner' tail'\n", indent=0)
        self.assertEqual(out, "\u2018outer \u2018inner\u2019 tail\u2019\n")
        # a word-internal apostrophe inside the nested span stays an apostrophe
        out = scores.typeset_text("'outer 'Here's the point' tail'\n", indent=0)
        self.assertEqual(
            out, "\u2018outer \u2018Here\u2019s the point\u2019 tail\u2019\n")
        self.assertEqual(scores.typeset_text(out, indent=0), out)          # idempotent

    def test_elision_apostrophes(self):
        out = scores.typeset_text("'erbert and don't\n", indent=0)
        self.assertIn("\u2019erbert", out)
        self.assertIn("don\u2019t", out)

    def test_quoted_span_with_inner_apostrophe(self):
        # 'Here's the ballet,' opened with U+2019 where U+2018 belongs: the
        # scan found the apostrophe in Here's first and read the opening quote
        # as an elision. A word-internal apostrophe is not the closing quote:
        # the span must open with U+2018 and keep the apostrophe.
        out = scores.typeset_text("'Here's the ballet,' he said.\n", indent=0)
        self.assertEqual(out, "\u2018Here\u2019s the ballet,\u2019 he said.\n")
        out = scores.typeset_text("'They're the gypsies!'\n", indent=0)
        self.assertEqual(out, "\u2018They\u2019re the gypsies!\u2019\n")
        self.assertEqual(scores.typeset_text(out, indent=0), out)          # idempotent

    def test_code_spans_untouched(self):
        out = scores.typeset_text('run `echo "x"` now\n', indent=0)
        self.assertIn('`echo "x"`', out)

    def test_blank_runs_collapsed_and_one_final_newline(self):
        out = scores.typeset_text("One.\n\n\n\nTwo.\n\n\n", indent=0)
        self.assertEqual(out, "One.\n\nTwo.\n")

    def test_paragraph_convention(self):
        src = "# Title\n\nFirst.\n\nSecond.\n\n\"Dialogue.\"\n\nThird.\n"
        out = scores.typeset_text(src, indent=2)
        lines = out.split("\n")
        self.assertEqual(lines[2], "First.")
        self.assertEqual(lines[4], "  Second.")
        self.assertEqual(lines[6], "  \u201cDialogue.\u201d")
        self.assertEqual(lines[8], "  Third.")

    def test_heading_restarts_the_convention(self):
        src = "First.\n\nSecond.\n\n# New\n\nThird.\n\nFourth.\n"
        out = scores.typeset_text(src, indent=2)
        self.assertEqual(out.split("\n")[6], "Third.")
        self.assertEqual(out.split("\n")[8], "  Fourth.")

    def test_idempotent(self):
        src = '"What\'s this?" she said.\n\n\nSecond para.\n'
        once = scores.typeset_text(src, indent=2)
        self.assertEqual(scores.typeset_text(once, indent=2), once)

    def test_no_alphanumeric_content_change(self):
        src = 'He said "don\'t", then \'madame\' and \u00ab rien \u00bb.\n\n\nNext.\n'
        self.assertEqual(self.alnum(scores.typeset_text(src, indent=2)), self.alnum(src))

    def test_subprocess_check_and_write(self):
        d = tempfile.mkdtemp()
        p = tmpfile(d, "t.md", 'He said "hello".\n')
        r = run_scores("typeset", p, "--check")
        self.assertEqual(r.returncode, 1)
        r = run_scores("typeset", p)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(p, encoding="utf-8") as f:
            self.assertIn("\u201chello\u201d", f.read())
        r = run_scores("typeset", p, "--check")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_invented_target_survives_typeset(self):
        p = REPO / "tests" / "fixtures" / "invented-text" / "09_final" / "target.md"
        if not p.exists():
            raise AssertionError("tracked invented target is missing: tests/fixtures/invented-text/09_final/target.md")
        src = p.read_text(encoding="utf-8")
        out = scores.typeset_text(src, indent=2)
        self.assertEqual(scores.typeset_text(out, indent=2), out)          # idempotent
        self.assertEqual(self.alnum(out), self.alnum(src))                  # no loss
        self.assertNotIn('"', out)                                          # curly now


class TestReaderGaps(unittest.TestCase):
    """reader-gaps scores the advisory monolingual probe: unanswered (NOT TOLD /
    no basis) and possible misreads (no KEY overlap - a lexical heuristic)."""

    def test_parse_questions_and_answers(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "RQ1|Q: what is the carriage?|MUST SAY: a light carriage|KEY: carriage, landau\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: a carriage|BASIS: in her landau\n")
        self.assertEqual(scores.parse_reader_questions(q),
                         {1: ("what is the carriage?", "a light carriage", ["carriage", "landau"])})
        self.assertEqual(scores.parse_reader_answers(a), {1: ("a carriage", "in her landau")})

    def test_not_told_is_unanswered(self):
        rows, un, mis = scores.reader_gaps({1: ("q", "f", ["x"])}, {1: ("NOT TOLD", "none")})
        self.assertEqual((un, mis), ([1], []))
        self.assertEqual(rows[0][1], "unanswered")

    def test_missing_answer_is_unanswered(self):
        _, un, mis = scores.reader_gaps({1: ("q", "f", ["x"])}, {})
        self.assertEqual((un, mis), ([1], []))

    def test_no_key_overlap_is_possible_misread(self):
        _, un, mis = scores.reader_gaps({1: ("q", "the greengrocer is a woman", ["woman"])},
                                        {1: ("an old man", "he")})
        self.assertEqual((un, mis), ([], [1]))

    def test_key_overlap_is_told(self):
        rows, un, mis = scores.reader_gaps({1: ("q", "f", ["woman"])}, {1: ("a woman", "she")})
        self.assertEqual((un, mis), ([], []))
        self.assertEqual(rows[0][1], "told")

    def test_subprocess_writes_report(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "RQ1|Q: who?|MUST SAY: the mother|KEY: mother\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: NOT TOLD|BASIS: none\n")
        out = os.path.join(d, "gaps.md")
        r = run_scores("reader-gaps", q, a, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 unanswered", r.stdout)
        with open(out, encoding="utf-8") as f:
            self.assertIn("# Reader-gap report", f.read())

    def test_subprocess_malformed_exit_2(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "garbage\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: x|BASIS: y\n")
        r = run_scores("reader-gaps", q, a, os.path.join(d, "o.md"))
        self.assertEqual(r.returncode, 2)

    def test_gate_blocks_on_unanswered(self):
        """--gate makes the probe a publish blocker: a source fact the English
        never conveys is a fidelity failure, not a style note."""
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "RQ1|Q: where?|MUST SAY: in a hangar|KEY: hangar\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: NOT TOLD|BASIS: none\n")
        out = os.path.join(d, "gaps.md")
        r = run_scores("reader-gaps", q, a, out, "--gate")
        self.assertEqual(r.returncode, 3)
        with open(out, encoding="utf-8") as f:
            self.assertIn("(GATE)", f.read())

    def test_gate_passes_when_every_question_is_answered(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "RQ1|Q: where?|MUST SAY: in a hangar|KEY: hangar\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: in a hangar|BASIS: the hangar\n")
        r = run_scores("reader-gaps", q, a, os.path.join(d, "o.md"), "--gate")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_gate_refuses_an_empty_question_set(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "garbage\n")
        a = tmpfile(d, "a.md", "RQ1|ANSWER: x|BASIS: y\n")
        r = run_scores("reader-gaps", q, a, os.path.join(d, "o.md"), "--gate")
        self.assertEqual(r.returncode, 3)
        self.assertIn("no RQ lines", r.stderr)


class TestDropWaivedQuestions(unittest.TestCase):
    """A reader question must not demand a gloss the brief's MARK row waived
    ("no gloss"): the brief forbids the translation conveying it, so the
    question is unanswerable by design and blocks publish (Ribemont 2026-12-21,
    "rue du Dome")."""

    BRIEF = ("# Brief\n\n## Appendix A - reader-bridge decisions\n\n"
             "| FR item | DECISION | NOTE | INFER |\n"
             "|---|---|---|---|\n"
             "| `la rue du Dôme` | MARK | Keep; no gloss | a real street with outdoor steps |\n"
             "| `caro, carissimo` | MARK | Keep Italian; no gloss | Italian endearments |\n"
             "| `verjus` | MARK | keep; no gloss | a spade |\n"
             "| doutare | MARK | apposition carries it | a lute |\n")

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.brief = tmpfile(self.d, "brief.md", self.BRIEF)
        self.q = tmpfile(self.d, "q.md",
                         "RQ1|Q: Is the rue du Dôme a street?|MUST SAY: rue is a street with steps|KEY: street, steps\n"
                         "RQ2|Q: What does the descent down the rue du Dôme change?|MUST SAY: from the vanilla zone to the onion zone|KEY: vanilla, onion\n"
                         "RQ3|Q: What is a doutare?|MUST SAY: it is a lute|KEY: lute\n"
                         "RQ4|Q: What are caro, carissimo?|MUST SAY: Italian words of endearment|KEY: Italian, endearment\n"
                         "RQ5|Q: What is the verjus?|MUST SAY: it is a spade|KEY: spade\n")

    def test_flags_only_waived_gloss_demands(self):
        bad = scores.waived_gloss_reader_questions(self.q, self.brief)
        # RQ3 (doutare, "apposition carries it") is a deferred row: the decision
        # entrusts the sense to the apposition, so a definitional demand on the
        # kept word is flagged too - with a distinct reason.
        self.assertEqual([n for n, _ in bad], [1, 3, 4, 5])
        self.assertIn("waives", bad[0][1])
        rq3 = next(why for n, why in bad if n == 3)
        self.assertIn("defers to context", rq3)

    def test_mention_alone_is_not_a_waived_gloss_demand(self):
        # RQ2 names the waived literal but asks an answerable fact (the zones),
        # not the word's meaning: it must survive.
        bad = scores.waived_gloss_reader_questions(self.q, self.brief)
        self.assertNotIn(2, [n for n, _ in bad])

    def setUp_verne(self):
        self.verne_brief = tmpfile(self.d, "verne-brief.md",
                                   "# Brief\n\n## Appendix A - reader-bridge "
                                   "decisions\n\n| FR item | DECISION | NOTE | INFER |\n"
                                   "|---|---|---|---|\n"
                                   "| « les houris du ciel de Mahomet » | MARK | Italicise "
                                   "houris at first use; the paradise context carries it. | "
                                   "Beautiful maidens of Mahomet's paradise, a simile for "
                                   "graceful ascent. |\n")

    def test_verne_houris_regression_is_dropped(self):
        # The exact shape that refused publication on Verne 2026-12-22: a deferred
        # MARK row ("the paradise context carries it") and a question demanding
        # the kept word's definition from the translation alone.
        self.setUp_verne()
        q = tmpfile(self.d, "verne-q.md",
                    "RQ1|Q: Who are the houris they would be joining?|"
                    "MUST SAY: the beautiful maidens of Mahomet's paradise|"
                    "KEY: maiden, paradise, leap, ascent\n")
        bad = scores.waived_gloss_reader_questions(q, self.verne_brief)
        self.assertEqual([n for n, _ in bad], [1])
        self.assertIn("defers to context", bad[0][1])

    def test_deferred_row_still_asks_scene_facts(self):
        # Curation is not suppression: questions about what the scene establishes
        # around the kept word - phrased without the definitional copula - survive
        # even when they touch the term or its sense.
        self.setUp_verne()
        q = tmpfile(self.d, "verne-q2.md",
                    "RQ1|Q: What do the houris remind the narrator of?|"
                    "MUST SAY: heavenly beauties of Mahomet's heaven|"
                    "KEY: heavenly, beauties\n"
                    "RQ2|Q: Which dancers did Michel Strogoff recognise at once?|"
                    "MUST SAY: another group of a very different race|"
                    "KEY: recognised, race\n")
        bad = scores.waived_gloss_reader_questions(q, self.verne_brief)
        self.assertEqual(bad, [])

    def test_command_drops_and_renumbers(self):
        r = run_scores("drop-waived-questions", self.q, "--brief", self.brief)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dropped RQ1", r.stdout)
        self.assertIn("dropped RQ3", r.stdout)
        self.assertIn("dropped RQ4", r.stdout)
        self.assertIn("dropped RQ5", r.stdout)
        # the operator-facing reasons distinguish the two families
        self.assertIn("MARK decision waives", r.stdout)
        self.assertIn("defers to context", r.stdout)
        after = scores.parse_reader_questions(self.q)
        self.assertEqual(sorted(after), [1])
        self.assertIn("vanilla zone", after[1][1])
        r2 = run_scores("drop-waived-questions", self.q, "--brief", self.brief)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("dropped", r2.stdout)

    def test_unparseable_question_file_is_exit_2(self):
        q = tmpfile(self.d, "bad.md", "garbage\n")
        r = run_scores("drop-waived-questions", q, "--brief", self.brief)
        self.assertEqual(r.returncode, 2)


class TestShadowDiff(unittest.TestCase):
    """shadow-diff compares the target's own fact answers to an independent
    shadow the target's: agreement is consensus, DIFF needs a disposition."""

    def test_agree_and_diff_rows(self):
        rows = scores.shadow_rows(
            {1: "the narrator", 2: "ten years", 3: "the Sioux"},
            {1: "the narrator", 2: "10 years", 4: "the Apaches"})
        status = {n: s for n, s, _, _ in rows}
        self.assertEqual(status[1], "AGREE")                  # identical
        self.assertEqual(status[2], "AGREE")                  # paraphrase
        self.assertEqual(status[3], "DIFF")                   # missing from shadow
        self.assertEqual(status[4], "DIFF")                   # missing from target

    def test_disagreement_report(self):
        d = tempfile.mkdtemp()
        t = tmpfile(d, "t.md", "Q1: in a US Air Force hangar\nQ2: the Vietnamese\n")
        s = tmpfile(d, "s.md", "Q1: on a French airfield\nQ2: the Vietnamese\n")
        out = os.path.join(d, "sd.md")
        r = run_scores("shadow-diff", t, s, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 disagreement(s)", r.stdout)
        with open(out, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("| 1 | DIFF |", body)
        self.assertIn("| 2 | AGREE |", body)

    def test_check_requires_a_disposition_per_diff(self):
        d = tempfile.mkdtemp()
        t = tmpfile(d, "t.md", "Q1: the narrator\nQ2: the Sioux\n")
        s = tmpfile(d, "s.md", "Q1: Laura\nQ2: Apaches\n")
        disp = tmpfile(d, "d.txt",
                       "Q1|KEEP TARGET|the source says the narrator\n"
                       "Q2|KEEP TARGET|the source names the Sioux\n")
        r = run_scores("shadow-diff", t, s, os.path.join(d, "o.md"),
                       "--check", disp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispositioned", r.stdout)

        disp2 = tmpfile(d, "d2.txt", "Q1|KEEP TARGET|the source says the narrator\n")
        r2 = run_scores("shadow-diff", t, s, os.path.join(d, "o2.md"),
                        "--check", disp2)
        self.assertEqual(r2.returncode, 3)
        self.assertIn("Q2", r2.stderr)

    def test_check_refuses_a_missing_disposition_file(self):
        d = tempfile.mkdtemp()
        t = tmpfile(d, "t.md", "Q1: the narrator\n")
        s = tmpfile(d, "s.md", "Q1: Laura\n")
        r = run_scores("shadow-diff", t, s, os.path.join(d, "o.md"),
                       "--check", os.path.join(d, "absent.md"))
        self.assertEqual(r.returncode, 3)
        self.assertIn("no disposition file", r.stderr)

    def test_citations_do_not_make_answers_differ(self):
        """factqa-answer now appends a shortest-span citation; the bracket span is
        evidence, not part of the answer, so two citations of the same words agree."""
        rows = scores.shadow_rows(
            {1: "in the hangar [they were in the hangar]"},
            {1: "in the hangar [in the hangar]"},
        )
        self.assertEqual(rows[0][1], "AGREE")

    def test_malformed_exit_2(self):
        d = tempfile.mkdtemp()
        t = tmpfile(d, "t.md", "garbage\n")
        s = tmpfile(d, "s.md", "Q1: x\n")
        r = run_scores("shadow-diff", t, s, os.path.join(d, "o.md"))
        self.assertEqual(r.returncode, 2)

    def test_questions_require_both_answer_sets_to_be_complete(self):
        d = tempfile.mkdtemp()
        q = tmpfile(d, "q.md", "1. What colour?\n2. Who laughed?\n")
        t = tmpfile(d, "t.md", "Q1: red\n")
        s = tmpfile(d, "s.md", "Q1: red\nQ2: Hubert\n")
        r = run_scores("shadow-diff", t, s, os.path.join(d, "o.md"),
                       "--questions", q)
        self.assertEqual(r.returncode, 2)
        self.assertIn("target answers do not cover", r.stderr)


class TestTokensDiff(unittest.TestCase):
    """tokens-diff catches the mechanical regressions a prose rewrite can hide:
    a protected term silently replaced, an italic span flattened, a number lost."""

    def _files(self, d, old, new, terms="Ted Porker\n"):
        return (tmpfile(d, "old.md", old),
                tmpfile(d, "new.md", new),
                tmpfile(d, "terms.txt", terms),
                os.path.join(d, "diff.md"))

    def test_lost_protected_term_blocks(self):
        d = tempfile.mkdtemp()
        old, new, terms, out = self._files(
            d, "In Ted Porker's pool.\n", "In Wayne Kerr's pool.\n")
        r = run_scores("tokens-diff", old, new, terms, out)
        self.assertEqual(r.returncode, 3)
        self.assertIn("LOST term", r.stdout)

    def test_allowed_loss_does_not_block(self):
        d = tempfile.mkdtemp()
        old, new, terms, out = self._files(
            d, "In Ted Porker's pool.\n", "In Wayne Kerr's pool.\n")
        allow = tmpfile(d, "allow.txt", "ted porker\n")
        r = run_scores("tokens-diff", old, new, terms, out, "--allow", allow)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            self.assertIn("ALLOWED", f.read())

    def test_lost_italic_and_number_block(self):
        d = tempfile.mkdtemp()
        old, new, terms, out = self._files(
            d, "Twenty aircraft, *calumets* everywhere.\n",
            "Twenty aircraft, peace pipes everywhere.\n")
        r = run_scores("tokens-diff", old, new, terms, out)
        self.assertEqual(r.returncode, 3)
        self.assertIn("LOST italic", r.stdout)

        old2, new2, terms2, out2 = self._files(
            d, "20 aircraft.\n", "Aircraft.\n", terms="")
        r2 = run_scores("tokens-diff", old2, new2, terms2, out2)
        self.assertEqual(r2.returncode, 3)
        self.assertIn("LOST number", r2.stdout)

    def test_addition_is_reported_but_not_fatal(self):
        d = tempfile.mkdtemp()
        old, new, terms, out = self._files(
            d, "In Ted Porker's pool.\n", "In Ted Porker's pool, 2 aircraft.\n")
        r = run_scores("tokens-diff", old, new, terms, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            self.assertIn("ADDED", f.read())

    def test_missing_input_exit_2(self):
        d = tempfile.mkdtemp()
        new = tmpfile(d, "new.md", "x\n")
        terms = tmpfile(d, "terms.txt", "")
        r = run_scores("tokens-diff", os.path.join(d, "nope.md"),
                       new, terms, os.path.join(d, "o.md"))
        self.assertEqual(r.returncode, 2)


class TestCoverageBackstop(unittest.TestCase):
    """The mechanical coverage backstop (docs/similar-projects-review.md,
    candidate 2): structural signals that do not depend on judges being
    attentive - paragraph parity, a length-ratio band and repeated-block
    detection. Advisory by contract: findings inform, the exit code never
    gates; only unusable inputs are errors."""

    # ---- pure function ----

    def test_parity_counts_and_ratio(self):
        src = "Un premier paragraphe.\n\nUn deuxi\u00e8me paragraphe.\n"
        tgt = "A first paragraph.\n\nA second paragraph.\n"
        res = scores.coverage_parity(src, tgt)
        self.assertEqual(res["source_paragraphs"], 2)
        self.assertEqual(res["target_paragraphs"], 2)
        self.assertFalse(res["ratio_flag"])
        self.assertAlmostEqual(res["ratio"], len(tgt) / len(src), places=6)
        self.assertEqual(res["repeats"], [])

    def test_ratio_band_is_tolmachs(self):
        # Band edges measured in Tolmach: outside 0.55-1.6 is flagged.
        src = "x" * 100
        inside_hi = scores.coverage_parity(src, "y" * 155)   # 1.55
        self.assertFalse(inside_hi["ratio_flag"])
        above_hi = scores.coverage_parity(src, "y" * 170)    # 1.70
        self.assertTrue(above_hi["ratio_flag"])
        below_lo = scores.coverage_parity(src, "y" * 40)     # 0.40
        self.assertTrue(below_lo["ratio_flag"])

    def test_empty_target_flags_not_crashes(self):
        res = scores.coverage_parity("Le texte source.", "")
        self.assertTrue(res["ratio_flag"])
        self.assertEqual(res["ratio"], 0.0)
        self.assertEqual(res["target_paragraphs"], 0)

    def test_consecutive_duplicate_blocks_detected(self):
        tgt = "Un paragraphe.\n\nLe m\u00eame paragraphe.\n\nLe m\u00eame  paragraphe.\n"
        res = scores.coverage_parity("Source.", tgt)
        # The third block differs from the second only in whitespace, so the
        # normalised comparison catches it; the second itself has no predecessor.
        self.assertEqual(res["repeats"], [2])

    def test_non_adjacent_duplicates_are_left_to_the_judges(self):
        # Only consecutive repeats are this check's business: a paragraph that
        # recurs across the text may be a deliberate refrain, which is taste.
        tgt = "Rappel.\n\nAutre chose.\n\nRappel.\n"
        res = scores.coverage_parity("Source.", tgt)
        self.assertEqual(res["repeats"], [])

    # ---- command ----

    def test_clean_pair_exits_zero_with_summary(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "Un paragraphe.\n\nUn deuxi\u00e8me.\n")
        tgt = tmpfile(d, "tgt.txt", "A paragraph.\n\nA second.\n")
        r = run_scores("coverage-backstop", src, tgt)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 warning(s)", r.stdout)
        self.assertIn("advisory", r.stdout)

    def test_flagged_findings_inform_but_do_not_gate(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "a" * 200 + "\n")
        tgt = tmpfile(d, "tgt.txt", "b\n\nc\n\nd\n")
        r = run_scores("coverage-backstop", src, tgt)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # advisory: never gates
        self.assertIn("paragraph counts differ", r.stdout)
        self.assertIn("outside band", r.stdout)
        self.assertIn("2 warning(s)", r.stdout)

    def test_repeat_warning_lists_block_number(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "Source.\n")
        tgt = tmpfile(d, "tgt.txt", "M\u00eame bloc.\n\nM\u00eame bloc.\n")
        r = run_scores("coverage-backstop", src, tgt)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("repeats the previous one verbatim", r.stdout)

    def test_missing_input_exit_2(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "Source.\n")
        r = run_scores("coverage-backstop", os.path.join(d, "nope.txt"), src)
        self.assertEqual(r.returncode, 2)

    def test_empty_source_refuses_rather_than_falsely_passing(self):
        d = tempfile.mkdtemp()
        src = tmpfile(d, "src.txt", "  \n\n")
        tgt = tmpfile(d, "tgt.txt", "Anything.\n")
        r = run_scores("coverage-backstop", src, tgt)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no content", r.stderr)


class TestIdiomSpike(unittest.TestCase):
    """The advisory idiomaticity spike: extract the critique's UNIDIOMATIC
    COLLOCATION spans and join a native-ear judge's verdicts to them."""

    def test_candidates_extract_only_the_category(self):
        d = tempfile.mkdtemp()
        crit = tmpfile(d, "c.md",
                       'P1|TOO LITERAL|"the old miller" vs \u00ab le vieux \u00bb - x\n'
                       'P2|UNIDIOMATIC COLLOCATION|"more than one blast of heat" vs \u00ab x \u00bb - y\n'
                       'P3|UNIDIOMATIC COLLOCATION|"dish out smacks" vs \u00ab x \u00bb - z\n')
        out = os.path.join(d, "cand.md")
        r = run_scores("idiom-candidates", crit, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("IDIOM01|more than one blast of heat", body)
        self.assertIn("IDIOM02|dish out smacks", body)
        self.assertNotIn("miller", body)

    def test_candidates_empty_is_clean(self):
        d = tempfile.mkdtemp()
        crit = tmpfile(d, "c.md", 'P1|TOO LITERAL|"x" vs \u00ab y \u00bb - z\n')
        out = os.path.join(d, "cand.md")
        r = run_scores("idiom-candidates", crit, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 idiomaticity candidate(s)", r.stdout)

    def test_report_joins_verdicts(self):
        d = tempfile.mkdtemp()
        cand = tmpfile(d, "cand.md", "IDIOM01|more than one blast of heat\nIDIOM02|dish out smacks\n")
        verd = tmpfile(d, "v.md", "IDIOM01|CALQUE|no writer would\nIDIOM02|STIFF|possible but odd\n")
        out = os.path.join(d, "report.md")
        r = run_scores("idiom-report", verd, cand, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 natural, 1 stiff, 1 calque", r.stdout)
        with open(out, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("| 01 | more than one blast of heat | CALQUE |", body)

    def test_report_missing_verdict_counts_missing(self):
        d = tempfile.mkdtemp()
        cand = tmpfile(d, "cand.md", "IDIOM01|a phrase\n")
        verd = tmpfile(d, "v.md", "IDIOM02|NATURAL|x\n")
        out = os.path.join(d, "report.md")
        r = run_scores("idiom-report", verd, cand, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 missing", r.stdout)

    def test_report_malformed_exit_2(self):
        d = tempfile.mkdtemp()
        cand = tmpfile(d, "cand.md", "garbage\n")
        verd = tmpfile(d, "v.md", "IDIOM01|NATURAL|x\n")
        r = run_scores("idiom-report", verd, cand, os.path.join(d, "o.md"))
        self.assertEqual(r.returncode, 2)


class TestDepKeysArePathCanonicalised(unittest.TestCase):
    """A stamp must be compared by file identity, not by spelling.

    On Windows one file has many legal spellings (8.3 short names such as
    ``RUNNER~1``, backslashes, drive-letter case). A stamp written under one and
    checked under another read as "unstamped" for every input, so every verdict
    looked stale — the CI failure that painted 34 orchestration tests red.
    """

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.a = tmpfile(self.d, "a.md", "one\n")
        self.stamp = os.path.join(self.d, "s.json")

    def test_a_dotdot_spelling_matches_the_recorded_path(self):
        run_scores("dep-write", self.stamp, self.a)
        spelled = os.path.join(self.d, "sub", "..", "a.md")
        os.makedirs(os.path.join(self.d, "sub"))
        self.assertEqual(run_scores("dep-check", self.stamp, spelled).returncode, 0)

    def test_a_trailing_slash_free_spelling_matches(self):
        run_scores("dep-write", self.stamp, self.a)
        spelled = os.path.join(self.d, ".", "a.md")
        self.assertEqual(run_scores("dep-check", self.stamp, spelled).returncode, 0)

    def test_a_symlink_spelling_matches_its_target(self):
        link = os.path.join(self.d, "link.md")
        try:
            os.symlink(self.a, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        run_scores("dep-write", self.stamp, self.a)
        self.assertEqual(run_scores("dep-check", self.stamp, link).returncode, 0)

    def test_exact_still_reports_an_absent_input(self):
        b = tmpfile(self.d, "b.md", "two\n")
        run_scores("dep-write", self.stamp, self.a)
        r = run_scores("dep-check", self.stamp, self.a, b, "--exact")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unstamped", r.stdout)


class TestDepKeyAgreesAcrossModules(unittest.TestCase):
    """scores.py and deps.py each canonicalise stamp keys.

    scores.py is standalone (it is copied into bin/ and run as a script), so it
    cannot import the package; the mirror is therefore unavoidable. This pins
    the two implementations to the same answer, so a future edit to one cannot
    silently desynchronise stamp writing from stamp checking.
    """

    def test_the_two_canonicalisers_agree(self):
        sys.path.insert(0, str(REPO))
        from literary_translation import deps
        d = tempfile.mkdtemp()
        a = tmpfile(d, "a.md", "x\n")
        os.makedirs(os.path.join(d, "sub"))
        for spelled in (a,
                        os.path.join(d, "sub", "..", "a.md"),
                        os.path.join(d, ".", "a.md")):
            self.assertEqual(scores._dep_key(spelled), deps.dep_key(spelled))


class TestObjectionKeys(unittest.TestCase):
    """Recurring-objection detection (docs/similar-projects-review.md, candidate 1).
    Identity is the finding's quoted English span; the P-number, CATEGORY, French
    citation and note are scaffolding that repeats across findings about the same
    source sentence and must not create or mask matches."""

    def test_identity_is_the_quoted_span_not_the_scaffolding(self):
        # Same passage critiqued under different numbers/categories/notes:
        # the quoted English span is the identity; the scaffolding is not.
        a = scores.objection_key('P1|RHYTHM / REGISTER|"rewritten here" vs « le texte » - stilted')
        b = scores.objection_key('P7|TOO LITERAL|"rewritten here" vs « autre chose » - flat wording')
        self.assertIsNotNone(a)
        self.assertEqual(a, b)

    def test_different_spans_are_not_the_same_objection(self):
        # The round-cap fixture pair: same category and French citation,
        # different English passages -> must NOT read as a recurrence.
        a = scores.objection_key('P1|RHYTHM / REGISTER|"rewritten here" vs « le texte » - stilted')
        b = scores.objection_key('P1|RHYTHM / REGISTER|"reworked again" vs « le texte » - stilted')
        self.assertNotEqual(a, b)
        self.assertFalse(scores.objections_overlap(a, b))

    def test_repeated_finding_overlaps_itself(self):
        # The deadlock case: the same passage survives a rework under a new
        # number and note -> substantial overlap with its earlier self.
        a = scores.objection_key('P1|RHYTHM / REGISTER|"rewritten here" vs « le texte » - stilted')
        b = scores.objection_key('P2|RHYTHM / REGISTER|"rewritten here" vs « le texte » - still flat')
        self.assertTrue(scores.objections_overlap(a, b))

    def test_curly_quotes_count_like_straight_ones(self):
        # check-critique's quote class admits straight and curly doubles; so does
        # the identity key. "the rewritten here" shares both tokens of "rewritten
        # here" -> overlap 2/min(2,3) = 1.0 >= 0.4.
        a = scores.objection_key('P1|X|\u201crewritten here\u201d vs \u00ab le texte \u00bb')
        b = scores.objection_key('P1|Y|"the rewritten here" etc')
        self.assertTrue(scores.objections_overlap(a, b))

    def test_no_quoted_span_no_identity(self):
        # An entry with no locatable quoted span gets no identity at all: the
        # scaffolding words alone would land unrelated findings on the 0.4 floor
        # ("the"+"note" measured), so they are excluded from recurrence tracking
        # rather than compared. Fail-open toward continuing, never a guessed match.
        self.assertIsNone(scores.objection_key('P1|NOTE - the pacing sags badly here'))
        self.assertIsNone(scores.objection_key('P2|NOTE - the dialogue crackles instead'))

    def test_no_letters_no_key(self):
        self.assertIsNone(scores.objection_key(""))
        self.assertIsNone(scores.objection_key("   "))
        self.assertIsNone(scores.objection_key("P1||"))

    def test_overlap_floor_and_none_safety(self):
        big = ("alpha", "beta", "gamma", "delta")
        # 2 shared of min 4 = 0.5 >= 0.4
        self.assertTrue(scores.objections_overlap(big, ("alpha", "beta", "eps", "zeta")))
        # 1 shared of min 4 = 0.25 < 0.4
        self.assertFalse(scores.objections_overlap(big, ("alpha", "one", "two", "three")))
        # Nothing locatable to compare -> never a guessed match.
        self.assertFalse(scores.objections_overlap(None, big))
        self.assertFalse(scores.objections_overlap(big, ()))
        self.assertFalse(scores.objections_overlap((), ()))


# ---------- advisory pinned-rendering presence check (eval-record candidate) ----------

class TestPinsPresent(unittest.TestCase):
    """The pins-present advisory: every rendering the approved questions or
    brief rulings pin must still occur in the text. Failure class recorded in
    docs/eval-2026-12-12-verne-opencodego.md: m8's finger-cymbals omission was
    seen by one judge in three, and Verne B published castanets where its
    binding demanded crotales. Never refuses: exit 0 with findings, exit 2 only
    on unreadable inputs."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.text = tmpfile(self.d, "text.md",
                            "The old miller ate baked chestnuts by the river.")

    def run_it(self, text=None, questions=None, brief=None):
        args = [text or self.text, "--questions",
                questions or tmpfile(self.d, "q.md", "")]
        if brief:
            args += ["--brief", brief]
        return run_scores("pins-present", *args)

    def q(self, name, text):
        return tmpfile(self.d, name, text)

    def test_present_and_missing_pins_reported_never_refuses(self):
        q = self.q("q1.md",
                   'Q01|QG|keep "baked chestnuts" exactly.\n'
                   'Q02|QG|use "finger-cymbals" here.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('MISSING Q02: "finger-cymbals"', r.stdout)
        self.assertIn("1 of 2 pinned rendering(s) present", r.stdout)
        self.assertNotIn("MISSING Q01", r.stdout)

    def test_all_present_summarises_clean(self):
        q = self.q("q2.md",
                   'Q01|QG|keep "baked chestnuts" exactly.\n'
                   'Q02|QG|keep "by the river" exactly.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("all 2 pinned rendering(s) present", r.stdout)
        self.assertNotIn("MISSING", r.stdout)

    def test_avoided_forms_are_not_pins(self):
        # Polarity lives upstream in qg_pinned_literals: a quoted form marked
        # "not" is the fault to avoid, never a required rendering.
        q = self.q("q3.md", 'Q01|QG|not "boiled chestnuts" - render plainly.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to check", r.stdout)

    def test_brief_pins_carry_r_labels_and_waivers_skip(self):
        b = self.q("b.md",
                   "- [R01] Render \u00ab ses crotales \u00bb as \"baked chestnuts\".\n"
                   "- [R02] waived: use \"free renderings\" anywhere.\n")
        r = self.run_it(questions=self.q("q4.md", ""), brief=b)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("all 1 pinned rendering(s) present", r.stdout)
        # the ruled rendering absent from the text is reported under its R label
        r2 = self.run_it(text=tmpfile(self.d, "t2.md", "nothing relevant here."),
                         questions=self.q("q5.md", ""), brief=b)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn('MISSING R1: "baked chestnuts"', r2.stdout)

    def test_short_literals_prove_nothing_and_are_skipped(self):
        q = self.q("q6.md", 'Q01|QG|keep "oh" and "we" exactly.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to check", r.stdout)

    def test_ellipsis_segments_all_required(self):
        q = self.q("q7.md",
                   'Q01|QG|keep "baked chestnuts...by the river" exactly.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("all 1 pinned rendering(s) present", r.stdout)
        # one missing segment fails the whole pin, like check-critique's rule
        r2 = self.run_it(text=tmpfile(self.d, "t3.md",
                                       "The old miller ate baked chestnuts."),
                         questions=q)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn('MISSING Q01', r2.stdout)

    def test_markup_case_and_trailing_punctuation_fold(self):
        # Typography is presentation: italics, case, curly quotes and a
        # trailing comma inside the quotation marks do not change the words.
        t = tmpfile(self.d, "t4.md", "He heard the *crotales*, then silence.\n")
        q = self.q("q8.md", 'Q01|QG|render as "crotales,"\n')
        r = self.run_it(text=t, questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("all 1 pinned rendering(s) present", r.stdout)

    def test_same_literal_under_two_questions_reports_each(self):
        q = self.q("q9.md",
                   'Q01|QG|keep "baked chestnuts" exactly.\n'
                   'Q02|QG|also keep "baked chestnuts" exactly.\n')
        r = self.run_it(text=tmpfile(self.d, "t5.md", "an empty stage."), questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # the summary line mentions MISSING too; count only the findings
        self.assertEqual(r.stdout.count("pins-present: MISSING"), 2, r.stdout)
        self.assertIn("0 of 2 pinned rendering(s) present", r.stdout)

    def test_non_qg_question_lines_pin_nothing(self):
        q = self.q("q10.md", "# Questions\nSome prose mention of \"baked chestnuts\".\n")
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to check", r.stdout)

    def test_template_pins_with_placeholder_x_are_not_checked(self):
        # "It was X who ..." is a grammatical pattern, not a rendering present
        # in the text (Ribemont Q06). Requiring it warns at every publish.
        q = self.q("q-tpl.md",
                   'Q06|QG|In a cleft construction ("It was X who ...", '
                   '"the X who ..."), the subject matches the French.\n'
                   'Q01|QG|keep "baked chestnuts" exactly.\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("MISSING Q06", r.stdout)
        self.assertIn("all 1 pinned rendering(s) present", r.stdout)

    def test_common_word_pins_are_not_required_literals(self):
        # Pronoun-style QG decisions ("one"/"you", Ribemont Q24) are not
        # literal renderings to require or protect by substring search.
        q = self.q("q-words.md",
                   'Q24|QG|`on` rendered as impersonal "one"/"you" rather than "we".\n')
        r = self.run_it(questions=q)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to check", r.stdout)

    def test_unreadable_inputs_exit_2(self):
        nope = os.path.join(self.d, "nope.md")
        for args in ([nope, "--questions", self.q("q11.md", 'Q01|QG|keep "x y z w".\n')],
                     [self.text, "--questions", nope],
                     [self.text, "--questions", self.q("q12.md", ""), "--brief", nope]):
            r = run_scores("pins-present", *args)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("cannot read", r.stderr)


# ---------- edit-guards on fixer-staged replacements (candidate 3) ----------

class TestEditGuards(unittest.TestCase):
    """Deterministic quality guards on what a fixer actually wrote.

    The guards judge the DELTA between the text being replaced and the staged
    replacement, against the source it translates: silent deletion, verbatim
    source leakage and a French function-word skeleton in the new words all
    refuse the stage. See the section comment above cmd_edit_guards in
    scores.py for why only delta tokens are judged."""

    SRC = ("Le vieux jardinier marchait le long du fleuve chaque soir "
           "quand la brune montait.\n")

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def _run(self, before, after, source=None):
        b = tmpfile(self.d, "before.txt", before)
        a = tmpfile(self.d, "after.txt", after)
        s = tmpfile(self.d, "source.txt", self.SRC if source is None else source)
        return run_scores("edit-guards", b, a, s)

    def test_clean_rewrite_passes(self):
        r = self._run("The old gardener tended the banks every evening when the river rose.",
                      "Each night the aged gardener walked the riverbank as the water climbed.")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok", r.stdout)

    def test_silent_deletion_rejected(self):
        r = self._run("word " * 20, "gone")
        self.assertEqual(r.returncode, 1)
        self.assertIn("shrink", r.stdout)

    def test_verbatim_source_leak_rejected(self):
        r = self._run("The old gardener walked the bank.",
                      "The old gardener walked the bank while le vieux jardinier "
                      "marchait le long du fleuve chaque soir.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("leak", r.stdout)
        self.assertIn("le vieux jardinier marchait le long", r.stdout)

    def test_insertion_only_leak_is_caught(self):
        # Regression: difflib reports an insert with an EMPTY before-range; the
        # delta must be taken from the after-range or pure additions slip past
        # every rule. This is the shape a fixer produces when it appends a
        # copied source passage without touching the rest.
        base = "The old gardener walked the bank."
        r = self._run(base, base + " Le vieux jardinier marchait le long du fleuve.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("leak", r.stdout)

    def test_leak_already_in_previous_text_is_exempt(self):
        # A run the fixer did not newly write - it was already in the previous
        # text - is not new leakage: re-emphasising existing prose is allowed.
        run = "le vieux jardinier marchait le long du fleuve"
        before = f"The garden thrived. {run} every single evening."
        after = f"The garden thrived greatly. {run} every single evening."
        r = self._run(before, after)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_french_function_word_skeleton_rejected(self):
        r = self._run("The garden was quiet.",
                      "dans le jardin les oiseaux chantaient et la eau brillait sous le soleil")
        self.assertEqual(r.returncode, 1)
        self.assertIn("filler", r.stdout)

    def test_small_delta_is_not_judged_for_filler(self):
        # Below GUARD_FILLER_MIN_TOKENS the filler share is noise, not evidence:
        # three French words appended to an English sentence do not reject.
        r = self._run("The cat slept.", "The cat slept le chat dort")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_input_exits_2(self):
        r = run_scores("edit-guards", os.path.join(self.d, "nope"),
                       os.path.join(self.d, "nope2"), os.path.join(self.d, "nope3"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing", r.stderr)

    def test_empty_source_exits_2(self):
        a = tmpfile(self.d, "a.txt", "anything at all here")
        b = tmpfile(self.d, "b.txt", "something else here")
        s = tmpfile(self.d, "s.txt", "   \n")
        r = run_scores("edit-guards", b, a, s)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no content", r.stderr)

    def test_non_french_profile_skips_filler_guard(self):
        # In-process: the active profile is module state, so this cannot go
        # through the subprocess helper. The leak rule still applies under a
        # non-French profile; only the filler judgement is skipped, loudly.
        import contextlib
        import io
        from types import SimpleNamespace
        spanish = SimpleNamespace(article_regex=r"(el|la)", stop_words=frozenset({"el", "la"}),
                                  source_name="Spanish")
        scores.set_profile(spanish)
        try:
            b = tmpfile(self.d, "nb.txt", "The garden was quiet.")
            a = tmpfile(self.d, "na.txt", "dans le jardin les oiseaux chantaient et la eau brillait")
            s = tmpfile(self.d, "ns.txt", self.SRC)
            buf = io.StringIO()
            code = 0
            with contextlib.redirect_stdout(buf):
                try:
                    scores.cmd_edit_guards([b, a, s])
                except SystemExit as e:
                    code = e.code
            out = buf.getvalue()
            self.assertEqual(code, 0, out)
            self.assertIn("filler guard skipped", out)
            self.assertNotIn("filler:", out)
        finally:
            scores.set_profile(None)

    def test_guard_tokens_fold_accents_and_split_apostrophes(self):
        toks = scores._guard_tokens("École de l'arbre! ÇA va?")
        for expected in ("ecole", "de", "l", "arbre", "ca", "va"):
            self.assertIn(expected, toks)

    def test_guard_delta_returns_after_ranges(self):
        # The opcodes carry both sides; the guards judge only what was WRITTEN,
        # so the returned ranges index the AFTER list. An insert has an empty
        # before-range - judging that instead would miss pure additions.
        self.assertEqual(scores._guard_delta(["a", "b", "c"], ["a", "x", "y", "z"]), [(1, 4)])
        self.assertEqual(scores._guard_delta(["a"], ["a", "b", "c"]), [(1, 3)])
        self.assertEqual(scores._guard_delta(["a", "b"], ["a", "b"]), [])

    def test_guard_french_words_pinned_to_language_data(self):
        # GUARD_FRENCH_WORDS is derived from languages.py's French data minus
        # the English-collision words, plus two documented additions. Pin the
        # derivation so neither side can drift silently.
        import unicodedata
        sys.path.insert(0, str(REPO))
        from literary_translation import languages as L

        def fold(t):
            t = unicodedata.normalize("NFD", t)
            return re.sub(r"[\u0300-\u036f]", "", t).casefold()

        excluded = {"a", "car", "son", "ton", "as", "plus", "non", "oui", "encore",
                    "fait", "dit", "vers"}
        additions = {"ma", "nos"}  # absent from the frequency table, no collision
        src_data = {fold(w) for w in set(L._FRENCH_FREQ) | set(L._FRENCH_STOP)}
        self.assertEqual(scores.GUARD_FRENCH_WORDS, (src_data - excluded) | additions)
        # Members are stored accent-folded; a member whose folded form differs
        # could never match a tokenised text.
        self.assertEqual([w for w in sorted(scores.GUARD_FRENCH_WORDS) if fold(w) != w], [])


if __name__ == "__main__":
    unittest.main()
