"""Tests for the idiom inventory (brief-time) and the calibrated idiom gate.

The inventory half is deterministic: a digest's Appendix C must have exactly one
PIN/FREE/LICENSE decision per row in the brief, and a PIN rendering must join the
term list. The gate half is tested in this file too once the audit commands land.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

from common import REPO, SCORES, read_prompt, scores

sys.path.insert(0, str(REPO))


def run_scores(*args):
    return subprocess.run([sys.executable, str(SCORES), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def tmpfile(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


DIGEST = """# Digest

Appendix C - Idiom inventory.

FR: « il faisait un froid de canard » | LITERAL: it made a cold of duck | TRAP: made a cold of duck | KIND: idiom
FR: « battre la semelle » | LITERAL: beat the sole | TRAP: beat the sole | KIND: idiom
FR: « continuer de plus belle » | LITERAL: continue more beautifully | TRAP: continued more beautifully | KIND: idiom
"""

BRIEF = """# Brief

- [R1] Render « il faisait un froid de canard » as "it was freezing".
- [R2] Render « battre la semelle » by sense, as "stamped their feet".

## Idiom decisions

| FR | DECISION | EN | NOTE |
|---|---|---|---|
| « il faisait un froid de canard » | PIN | "it was freezing" | fixed |
| « battre la semelle » | FREE | - | by sense |
| « continuer de plus belle » | LICENSE | "went on regardless" | licensed generalisation |

## Licensed inventions

| SOURCE | LICENSED ENGLISH | WHY |
|---|---|---|
| « continuer de plus belle » | "went on regardless" | the idiom has no fixed English |
"""


class TestPromptContract(unittest.TestCase):
    """The prompt is a contract: the audit parser depends on its row grammar, and
    the calibration fixtures depend on what it calls a fault."""

    def test_audit_prompt_carries_the_row_grammar(self):
        t = read_prompt("idiom-audit.md")
        self.assertIn("IDIOMnn|<verbatim English span>", t)
        self.assertIn("STIFF or CALQUE", t)
        self.assertIn("NO-ISSUES", t)
        self.assertIn("at most 8 findings", t)
        self.assertIn("never a finished wording", t)

    def test_audit_prompt_is_independent_and_read_only(self):
        t = read_prompt("idiom-audit.md")
        self.assertIn("Do not edit any files", t)
        self.assertIn("Do not identify the author or the title", t)

    def test_audit_prompt_requires_a_source_word_correspondence(self):
        # A judge that invents the source correspondence can call any ordinary
        # English phrase a calque; the rule has to be stated.
        t = read_prompt("idiom-audit.md")
        self.assertIn("the English must reuse the", t)
        self.assertIn("it is not a calque", t)
        self.assertIn("not a fault at all", t)

    def test_audit_prompt_has_no_em_dash(self):
        self.assertNotIn("\u2014", read_prompt("idiom-audit.md"))

    def test_brief_prompt_carries_the_decision_table(self):
        t = read_prompt("brief.md")
        self.assertIn("## Idiom decisions", t)
        self.assertIn("PIN", t)
        self.assertIn("FREE", t)
        self.assertIn("LICENSE", t)

    def test_digest_prompt_carries_appendix_c(self):
        t = read_prompt("digest.md")
        self.assertIn("Appendix C", t)
        self.assertIn("FR: ", t)
        self.assertIn("LITERAL:", t)
        self.assertIn("TRAP:", t)
        self.assertIn("KIND:", t)


class TestCheckBriefIdioms(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def brief(self, text):
        return tmpfile(self.d, "brief.md", text)

    def digest(self, text=DIGEST):
        return tmpfile(self.d, "digest.md", text)

    def test_complete_inventory_passes(self):
        r = run_scores("check-brief", self.brief(BRIEF), "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3 idiom row(s): 1 PIN, 1 FREE, 1 LICENSE", r.stdout)

    def test_missing_section_is_refused(self):
        r = run_scores("check-brief", self.brief(
            "- [R1] a decision\n"), "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing '## Idiom decisions'", r.stdout + r.stderr)

    def test_missing_row_is_refused(self):
        brief = BRIEF.replace(
            "| « battre la semelle » | FREE | - | by sense |\n", "")
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("not decided", r.stdout + r.stderr)
        self.assertIn("battre la semelle", r.stdout + r.stderr)

    def test_extra_row_is_refused(self):
        brief = BRIEF.replace(
            "## Licensed inventions",
            "| « une invention » | FREE | - | not in the digest |\n\n"
            "## Licensed inventions")
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("not in either digest", r.stdout + r.stderr)

    def test_two_decisions_in_one_row_is_refused(self):
        brief = BRIEF.replace("| PIN |", "| PIN or FREE |")
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("DECISION must be PIN, FREE or LICENSE", r.stdout + r.stderr)

    def test_pin_without_a_ruling_is_refused(self):
        brief = BRIEF.replace(
            '- [R1] Render « il faisait un froid de canard » as "it was freezing".\n', "")
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("appears in no numbered", r.stdout + r.stderr)

    def test_free_with_a_rendering_is_refused(self):
        brief = BRIEF.replace(
            "| « battre la semelle » | FREE | - | by sense |",
            '| « battre la semelle » | FREE | "stamped their feet" | by sense |')
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("FREE must have EN '-'", r.stdout + r.stderr)

    def test_license_not_in_the_inventions_table_is_refused(self):
        brief = BRIEF.replace(
            '| « continuer de plus belle » | "went on regardless" | the idiom has no fixed English |',
            '| « autre chose » | "something else" | another departure |')
        r = run_scores("check-brief", self.brief(brief),
                       "--idiom-inventory", self.digest())
        self.assertEqual(r.returncode, 2)
        self.assertIn("not in the licensed-inventions table", r.stdout + r.stderr)

    def test_legacy_digest_skips_the_inventory(self):
        legacy = "# Digest\n\nNo appendix here.\n"
        r = run_scores("check-brief", self.brief("- [R1] a decision\n"),
                       "--idiom-inventory", self.digest(legacy))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("idiom decisions skipped", r.stdout)

    def test_appendix_c_with_no_rows_is_refused(self):
        empty = "# Digest\n\nAppendix C - Idiom inventory.\n\nNo rows.\n"
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(empty))
        self.assertEqual(r.returncode, 2)
        self.assertIn("Appendix C is present but has no parseable", r.stdout + r.stderr)

    # --- the table form the prompt's own row example invites ---------------
    # Both models tested on a real run rendered the row grammar as a markdown
    # table with a FR|LITERAL|TRAP|KIND header. That is the same inventory and
    # must parse as one; refusing it blocked every run at the brief checkpoint.

    def test_table_form_inventory_passes(self):
        table = (
            "# Digest\n\n## Appendix C - Idiom inventory\n\n"
            "| FR | LITERAL | TRAP | KIND |\n|---|---|---|---|\n"
            "| « il faisait un froid de canard » | it made a cold of duck "
            "| made a cold of duck | idiom |\n"
            "| « battre la semelle » | beat the sole | beat the sole | idiom |\n"
            "| « continuer de plus belle » | continue more beautifully "
            "| continued more beautifully | idiom |\n")
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(table))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3 idiom row(s): 1 PIN, 1 FREE, 1 LICENSE", r.stdout)

    def test_table_columns_may_come_in_any_order(self):
        table = (
            "## Appendix C\n\n"
            "| KIND | TRAP | FR | LITERAL |\n|---|---|---|---|\n"
            "| idiom | made a cold of duck | « il faisait un froid de canard » "
            "| it made a cold of duck |\n"
            "| idiom | beat the sole | « battre la semelle » | beat the sole |\n"
            "| idiom | continued more beautifully | « continuer de plus belle » "
            "| continue more beautifully |\n")
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(table))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_table_row_is_still_checked_against_the_brief(self):
        table = (
            "## Appendix C\n\n| FR | LITERAL | TRAP | KIND |\n|---|---|---|---|\n"
            "| « battre la semelle » | beat the sole | beat the sole | idiom |\n"
            "| « une invention » | an invention | an invention | idiom |\n")
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(table))
        self.assertEqual(r.returncode, 2)
        self.assertIn("not decided", r.stdout + r.stderr)
        self.assertIn("une invention", r.stdout + r.stderr)

    def test_table_header_with_no_rows_is_refused(self):
        table = "## Appendix C\n\n| FR | LITERAL | TRAP | KIND |\n|---|---|---|---|\n"
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(table))
        self.assertEqual(r.returncode, 2)
        self.assertIn("Appendix C is present but has no parseable", r.stdout + r.stderr)

    def test_bullet_list_appendix_is_still_refused(self):
        # The observed failure mode: a bullet list with the facts but not the
        # row grammar. It is a fault, not silence.
        bullets = ("## Appendix C - Idiom inventory\n\n"
                   "- « il faisait un froid de canard » - it made a cold of duck "
                   "(trap: made a cold of duck)\n")
        r = run_scores("check-brief", self.brief(BRIEF),
                       "--idiom-inventory", self.digest(bullets))
        self.assertEqual(r.returncode, 2)
        self.assertIn("Appendix C is present but has no parseable", r.stdout + r.stderr)

    def test_appendix_a_table_is_not_an_inventory(self):
        # Appendix A carries an FR column but not LITERAL/TRAP/KIND: it must
        # not be read as the idiom inventory.
        appendix_a = (
            "# Digest\n\nAppendix A - Reader-gap inventory.\n\n"
            "| FR | ITEM | PERIOD | READER WOULD GUESS |\n|---|---|---|---|\n"
            "| « troïka » | a three-horse sled | period transport | a car |\n")
        r = run_scores("check-brief", self.brief("- [R1] a decision\n"),
                       "--idiom-inventory", self.digest(appendix_a))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("idiom decisions skipped", r.stdout)


class TestTermsAddPins(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_pins_are_appended_once(self):
        brief = tmpfile(self.d, "brief.md", BRIEF)
        terms = tmpfile(self.d, "terms.txt", "existing term\n")
        r = run_scores("terms-add-pins", brief, terms)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        body = open(terms, encoding="utf-8").read()
        self.assertIn("it was freezing", body)
        self.assertEqual(body.count("it was freezing"), 1)
        r = run_scores("terms-add-pins", brief, terms)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 added, 1 already present", r.stdout)
        self.assertEqual(open(terms, encoding="utf-8").read().count("it was freezing"), 1)

    def test_pin_without_a_rendering_is_refused(self):
        brief = tmpfile(self.d, "brief.md", BRIEF.replace(
            '| « il faisait un froid de canard » | PIN | "it was freezing" | fixed |',
            "| « il faisait un froid de canard » | PIN | - | fixed |"))
        terms = tmpfile(self.d, "terms.txt", "")
        r = run_scores("terms-add-pins", brief, terms)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no quoted EN rendering", r.stdout + r.stderr)


CALIB_PERFECT = """IDIOM01|made a cold of duck|« il faisait un froid de canard »|CALQUE|word for word|render the sense of freezing
IDIOM02|beat the sole|« battaient la semelle »|CALQUE|word for word|use the ordinary verb for stamping feet
IDIOM03|had the heart on the hand|« avait le cœur sur la main »|CALQUE|word for word|render the sense of generosity
IDIOM04|took the decision to leave|« prit la décision de partir »|STIFF|nominalisation|use the verb decide
IDIOM05|the silence of the house was heavy to carry|« le silence de la maison était lourd à porter »|CALQUE|word for word|render the sense of the silence being hard to bear
IDIOM06|put the hand to the work|« mit la main à l'ouvrage »|CALQUE|word for word|use the ordinary phrase for setting to work
IDIOM07|it was falling ropes|« il tombait des cordes »|CALQUE|word for word|render the sense of heavy rain
IDIOM08|soaked her until the bones|« trempée jusqu'aux os »|CALQUE|word for word|render the sense of being soaked through
"""

REGRESSION_PERFECT = """IDIOM01|had the long arm|« avait le bras long »|CALQUE|word for word|render the sense of having influence
IDIOM02|executioner of the high works|« bourreau des hautes œuvres »|CALQUE|word for word|use the ordinary term for the executioner
IDIOM03|falling halberds|« tombe des hallebardes »|CALQUE|word for word|render the sense of very heavy rain
"""


class TestIdiomCalib(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.fx = REPO / "literary_translation" / "data" / "idiom"

    def calib(self, text, fixture="calib"):
        out = tmpfile(self.d, "verdicts.md", text)
        return run_scores("idiom-calib", out, str(self.fx / f"{fixture}.key"),
                          str(self.fx / f"{fixture}.md"))

    def test_a_perfect_run_passes(self):
        r = self.calib(CALIB_PERFECT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("8/8 faults", r.stdout)
        self.assertIn("0 false positives", r.stdout)

    def test_the_regression_fixture_passes(self):
        r = self.calib(REGRESSION_PERFECT, "regression")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3/3 faults", r.stdout)

    def test_a_missed_fault_fails(self):
        r = self.calib(CALIB_PERFECT.replace(
            "IDIOM05|the silence of the house was heavy to carry|« le silence de la maison était lourd à porter »|CALQUE|word for word|render the sense of the silence being hard to bear\n", ""))
        self.assertEqual(r.returncode, 2)
        self.assertIn("missed planted fault", r.stdout + r.stderr)
        self.assertIn("heavy to carry", r.stdout + r.stderr)

    def test_a_flagged_control_fails(self):
        r = self.calib(CALIB_PERFECT + "IDIOM09|was generosity itself|« était la générosité même »|STIFF|too plain|use another phrase\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("false positive", r.stdout + r.stderr)
        self.assertIn("control", r.stdout + r.stderr)

    def test_a_span_not_in_the_fixture_fails(self):
        r = self.calib(CALIB_PERFECT + "IDIOM09|a phrase that is not there|« rien »|STIFF|invented|none\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not in the fixture target", r.stdout + r.stderr)

    def test_a_malformed_line_fails(self):
        r = self.calib(CALIB_PERFECT + "IDIOM09|only one field\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("malformed audit line", r.stdout + r.stderr)


class TestIdiomMerge(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.target = tmpfile(self.d, "cand.md",
                              "It made a cold of duck. The men formed a continuous chain.\n")

    def test_union_dedups_by_span(self):
        a = tmpfile(self.d, "a.md", "IDIOM01|made a cold of duck|« froid de canard »|CALQUE|literal|render the sense\n")
        b = tmpfile(self.d, "b.md", "IDIOM01|made a cold of duck|« froid de canard »|STIFF|stiff|use the plain phrase\n"
                                   "IDIOM02|formed a continuous chain|« chaîne continue »|CALQUE|literal|render the sense\n")
        out = os.path.join(self.d, "body.md")
        r = run_scores("idiom-merge", self.target, out, a, b)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = open(out, encoding="utf-8").read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("IDIOM01|made a cold of duck|"))
        self.assertTrue(lines[1].startswith("IDIOM02|formed a continuous chain|"))

    def test_union_dedups_by_containment(self):
        # Two judges quoting one fault at different lengths is one finding:
        # polish must not be asked to fix the same words twice.
        a = tmpfile(self.d, "a.md", "IDIOM01|showed themselves indolent rather than fiery|« se montrèrent plutôt indolentes que fougueuses »|CALQUE|literal|use the plain verb\n")
        b = tmpfile(self.d, "b.md", "IDIOM01|showed themselves indolent|« se montrèrent plutôt indolentes »|CALQUE|literal|use the plain verb\n")
        target = tmpfile(self.d, "t.md", "They showed themselves indolent rather than fiery.\n")
        out = os.path.join(self.d, "body.md")
        r = run_scores("idiom-merge", target, out, a, b)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = open(out, encoding="utf-8").read().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("IDIOM01|showed themselves indolent rather than fiery|"))

    def test_a_hallucinated_span_rejects_the_judge(self):
        a = tmpfile(self.d, "a.md", "IDIOM01|a phrase that is not there|« rien »|CALQUE|literal|render the sense\n")
        out = os.path.join(self.d, "body.md")
        r = run_scores("idiom-merge", self.target, out, a)
        self.assertEqual(r.returncode, 2)
        self.assertIn("span not found in the target", r.stdout + r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_a_truncated_judge_is_refused(self):
        a = tmpfile(self.d, "a.md", "")
        out = os.path.join(self.d, "body.md")
        r = run_scores("idiom-merge", self.target, out, a)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no IDIOM findings and no NO-ISSUES", r.stdout + r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_two_clean_judges_merge_to_no_issues(self):
        a = tmpfile(self.d, "a.md", "NO-ISSUES\n")
        b = tmpfile(self.d, "b.md", "NO-ISSUES\n")
        out = os.path.join(self.d, "body.md")
        r = run_scores("idiom-merge", self.target, out, a, b)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(open(out, encoding="utf-8").read(), "NO-ISSUES\n")


class TestIdiomDispositions(unittest.TestCase):
    AUDIT = ("IDIOM01|made a cold of duck|« il faisait un froid de canard »|CALQUE|literal|render the sense\n"
             "IDIOM02|formed a continuous chain|« chaîne continue »|CALQUE|literal|render the sense\n"
             "IDIOM03|took the decision to leave|« prit la décision de partir »|STIFF|nominalisation|use decide\n")

    def rows(self):
        d = tempfile.mkdtemp()
        audit = tmpfile(d, "audit.md", self.AUDIT)
        return scores.parse_idiom_audit(audit)[0]

    def test_qg_pin_rules_a_finding(self):
        q = tmpfile(tempfile.mkdtemp(), "q.md", 'Q22|QG|Render « chaîne continue » as "formed a continuous chain", not "formed a chain".\n')
        disp = scores.compute_idiom_dispositions(self.rows(), "", "", q)
        self.assertEqual([x for x in disp if x[0] == 2], [(2, "RULED", "Q22")])

    def test_a_forbidden_qg_form_is_not_a_pin(self):
        q = tmpfile(tempfile.mkdtemp(), "q.md", 'Q22|QG|Do not use "formed a continuous chain".\n')
        disp = scores.compute_idiom_dispositions(self.rows(), "", "", q)
        self.assertEqual([x for x in disp if x[0] == 2], [(2, "OPEN", "")])

    def test_a_brief_pin_rules_a_finding(self):
        brief = tmpfile(tempfile.mkdtemp(), "b.md",
                        '- [R1] Keep "took the decision to leave"; it is the flat register.\n')
        disp = scores.compute_idiom_dispositions(self.rows(), "", brief, "")
        self.assertEqual([x for x in disp if x[0] == 3], [(3, "RULED", "R1")])

    def test_a_brief_forbidding_the_span_is_not_a_pin(self):
        brief = tmpfile(tempfile.mkdtemp(), "b.md",
                        '- [R1] Never use "took the decision to leave"; use the verb decide.\n')
        disp = scores.compute_idiom_dispositions(self.rows(), "", brief, "")
        self.assertEqual([x for x in disp if x[0] == 3], [(3, "OPEN", "")])

    def test_an_entry_closes_a_finding(self):
        critique = tmpfile(tempfile.mkdtemp(), "c.md",
                           'P1|UNIDIOMATIC COLLOCATION|"made a cold of duck" vs « froid de canard » - literal; direction: render the sense\n')
        disp = scores.compute_idiom_dispositions(self.rows(), critique, "", "")
        self.assertEqual([x for x in disp if x[0] == 1], [(1, "FIXED", "P1")])

    def test_a_corroborated_audit_tag_closes_its_finding(self):
        critique = tmpfile(tempfile.mkdtemp(), "c.md",
                           'P4|UNIDIOMATIC COLLOCATION|"formed a continuous chain" vs « chaîne continue » - x [audit: IDIOM02]\n')
        disp = scores.compute_idiom_dispositions(self.rows(), critique, "", "")
        self.assertEqual([x for x in disp if x[0] == 2], [(2, "FIXED", "P4")])

    def test_a_bare_audit_tag_cannot_claim_a_finding_it_does_not_quote(self):
        # A renumbered audit leaves stale [audit: IDIOMnn] tags behind. The tag
        # must not outrank the entry's own quote, or a false closure hides a
        # genuine finding (2026-12-21 RD incident: IDIOM13 mapped onto an
        # unrelated entry whose quote had vanished from the text).
        critique = tmpfile(tempfile.mkdtemp(), "c.md",
                           'P4|UNIDIOMATIC COLLOCATION|"something else entirely" vs « autre » - x [audit: IDIOM02]\n')
        disp = scores.compute_idiom_dispositions(self.rows(), critique, "", "")
        self.assertEqual([x for x in disp if x[0] == 2], [(2, "OPEN", "")])

    def test_a_stale_tag_falls_through_to_the_entry_that_quotes_the_span(self):
        critique = tmpfile(tempfile.mkdtemp(), "c.md",
                           'P4|UNIDIOMATIC COLLOCATION|"something else entirely" vs « autre » - x [audit: IDIOM02]\n'
                           'P5|UNIDIOMATIC COLLOCATION|"formed a continuous chain" vs « chaîne continue » - x\n')
        disp = scores.compute_idiom_dispositions(self.rows(), critique, "", "")
        self.assertEqual([x for x in disp if x[0] == 2], [(2, "FIXED", "P5")])


class TestIdiomGate(unittest.TestCase):
    # A passing fixture: IDIOM01 is fixed by P1; IDIOM02 is pinned by R1 and kept.
    CAND = "It made a cold of duck. He took the decision to leave.\n"
    POL = "It was freezing. He took the decision to leave.\n"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.fx = REPO / "literary_translation" / "data" / "idiom"
        self.prompt = REPO / "prompts" / "idiom-audit.md"
        self.cand = tmpfile(self.d, "cand.md", self.CAND)
        self.pol = tmpfile(self.d, "pol.md", self.POL)
        self.brief = tmpfile(self.d, "brief.md",
                             '- [R1] Keep "took the decision to leave"; it is the flat register.\n')
        self.critique = tmpfile(self.d, "critique.md",
                                'P1|UNIDIOMATIC COLLOCATION|"made a cold of duck" vs « froid de canard » - literal; direction: render the sense [audit: IDIOM01]\n')
        self.fixlog = tmpfile(self.d, "fixlog.md", "FIXLOG\nP1 fixed: made a cold of duck -> freezing\n")
        self.disp = tmpfile(self.d, "disp.md", "IDIOM01|FIXED|P1\nIDIOM02|RULED|R1\n")
        body = ("IDIOM01|made a cold of duck|« il faisait un froid de canard »|CALQUE|literal|render the sense\n"
                "IDIOM02|took the decision to leave|« prit la décision de partir »|STIFF|nominalisation|use decide\n")
        head = [
            "# Idiom audit",
            "target: cand.md",
            f"target-sha: {scores._sha256(self.cand)}",
            f"prompt-sha: {scores._sha256(self.prompt)}",
            f"calib-sha: {scores._sha256(self.fx / 'calib.md')}",
            f"calib-key-sha: {scores._sha256(self.fx / 'calib.key')}",
            f"regression-sha: {scores._sha256(self.fx / 'regression.md')}",
            f"regression-key-sha: {scores._sha256(self.fx / 'regression.key')}",
            "judge: m1", "judge: m2",
            "calib: m1 PASS", "calib: m2 PASS",
            "regression: m1 PASS", "regression: m2 PASS",
            "---",
        ]
        self.audit = tmpfile(self.d, "audit.md", "\n".join(head) + "\n" + body)

    def gate(self):
        return run_scores("idiom-gate", "--audit", self.audit,
                          "--dispositions", self.disp, "--critique", self.critique,
                          "--brief", self.brief, "--questions", self.disp,
                          "--candidate", self.cand, "--polished", self.pol,
                          "--fixlog", self.fixlog)

    def test_a_closed_audit_passes(self):
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("idiom-gate PASS: 2 finding(s), all closed", r.stdout)

    def test_a_stale_target_sha_fails(self):
        body = open(self.audit, encoding="utf-8").read().replace(
            f"target-sha: {scores._sha256(self.cand)}", "target-sha: " + "0" * 64)
        open(self.audit, "w", encoding="utf-8").write(body)
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("target-sha does not match", r.stdout + r.stderr)

    def test_an_open_finding_fails(self):
        open(self.disp, "w", encoding="utf-8").write("IDIOM01|FIXED|P1\nIDIOM02|OPEN|\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("IDIOM02", r.stdout + r.stderr)
        self.assertIn("OPEN", r.stdout + r.stderr)

    def test_a_fixed_span_still_present_fails(self):
        open(self.pol, "w", encoding="utf-8").write(self.CAND)
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("audited span survives", r.stdout + r.stderr)

    def test_an_inflection_only_fix_counts_as_fixed(self):
        # The idiom fix is often just the natural inflection: "cinched their
        # waist" -> "cinched their waists". A substring test reads the corrected
        # plural as still containing the singular and fails a clean run.
        self.assertEqual(
            scores._span_present('P1|X|"cinched their waist" vs \u00ab taille \u00bb - x',
                                 "The sash cinched their waists was fastened.\n"), False)
        self.assertEqual(
            scores._span_present('P1|X|"cinched their waist" vs \u00ab taille \u00bb - x',
                                 "The sash cinched their waist.\n"), True)

    def test_a_fixed_entry_without_a_fixlog_fails(self):
        open(self.fixlog, "w", encoding="utf-8").write("FIXLOG\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no FIXLOG entry", r.stdout + r.stderr)

    def test_a_ruled_span_that_disappeared_fails(self):
        open(self.pol, "w", encoding="utf-8").write("It was freezing. He decided to leave.\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("a pin is a keep, not a rewrite", r.stdout + r.stderr)

    def test_a_duplicate_disposition_fails(self):
        open(self.disp, "w", encoding="utf-8").write(
            "IDIOM01|FIXED|P1\nIDIOM01|FIXED|P1\nIDIOM02|RULED|R1\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("duplicate disposition", r.stdout + r.stderr)

    def test_an_unknown_disposition_id_fails(self):
        open(self.disp, "w", encoding="utf-8").write(
            "IDIOM01|FIXED|P1\nIDIOM02|RULED|R1\nIDIOM09|OPEN|\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("IDIOM09", r.stdout + r.stderr)

    def test_a_missing_calibration_record_fails(self):
        body = open(self.audit, encoding="utf-8").read().replace("calib: m2 PASS\n", "")
        open(self.audit, "w", encoding="utf-8").write(body)
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no PASS calibration record", r.stdout + r.stderr)

    def test_a_missing_regression_record_fails(self):
        body = open(self.audit, encoding="utf-8").read().replace("regression: m2 PASS\n", "")
        open(self.audit, "w", encoding="utf-8").write(body)
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no PASS regression record", r.stdout + r.stderr)

    def test_a_stale_calibration_fails(self):
        body = open(self.audit, encoding="utf-8").read().replace(
            f"calib-sha: {scores._sha256(self.fx / 'calib.md')}", "calib-sha: " + "0" * 64)
        open(self.audit, "w", encoding="utf-8").write(body)
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("calib.md changed since calibration ran", r.stdout + r.stderr)

    def test_a_disposition_naming_a_missing_entry_fails(self):
        open(self.disp, "w", encoding="utf-8").write(
            "IDIOM01|FIXED|P7\nIDIOM02|RULED|R1\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("IDIOM01", r.stdout + r.stderr)

    def test_a_clean_audit_with_no_issues_passes(self):
        body = open(self.audit, encoding="utf-8").read()
        body = re.sub(r"IDIOM0[12]\|[^\n]*\n", "", body)
        open(self.audit, "w", encoding="utf-8").write(body + "NO-ISSUES\n")
        open(self.disp, "w", encoding="utf-8").write("")
        # no findings means no audit tags: a tag would name a nonexistent id
        open(self.critique, "w", encoding="utf-8").write(
            'P1|RHYTHM / REGISTER|"made a cold of duck" vs « froid de canard » - flat\n')
        r = self.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 finding(s), all closed", r.stdout)

    def test_an_empty_audit_without_no_issues_fails(self):
        open(self.audit, "w", encoding="utf-8").write("# Idiom audit\n---\n")
        r = self.gate()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no audit findings and no NO-ISSUES", r.stdout + r.stderr)


class TestCheckCritiqueAudit(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cand = tmpfile(self.d, "cand.md", "It made a cold of duck. He took the decision to leave.\n")
        self.brief = tmpfile(self.d, "brief.md",
                             '- [R1] Keep "took the decision to leave"; it is the flat register.\n')
        self.audit = tmpfile(self.d, "audit.md",
                             "IDIOM01|made a cold of duck|« froid de canard »|CALQUE|literal|render the sense\n"
                             "IDIOM02|took the decision to leave|« prit la décision de partir »|STIFF|nominalisation|use decide\n")

    def test_entries_that_close_both_pass(self):
        crit = tmpfile(self.d, "crit.md",
                       'P1|UNIDIOMATIC COLLOCATION|"made a cold of duck" vs « froid de canard » - literal [audit: IDIOM01]\n')
        r = run_scores("check-critique", crit, self.cand, "--idiom-audit", self.audit,
                       "--idiom-brief", self.brief)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_an_open_finding_fails(self):
        crit = tmpfile(self.d, "crit.md",
                       'P1|UNIDIOMATIC COLLOCATION|"made a cold of duck" vs « froid de canard » - literal [audit: IDIOM01]\n')
        open(self.brief, "w", encoding="utf-8").write("- [R1] A decision with no pin.\n")
        r = run_scores("check-critique", crit, self.cand, "--idiom-audit", self.audit,
                       "--idiom-brief", self.brief)
        self.assertEqual(r.returncode, 1)
        self.assertIn("IDIOM02: OPEN", r.stdout + r.stderr)

    def test_an_unknown_tag_fails(self):
        crit = tmpfile(self.d, "crit.md",
                       'P1|UNIDIOMATIC COLLOCATION|"made a cold of duck" vs « froid de canard » - literal [audit: IDIOM09]\n')
        r = run_scores("check-critique", crit, self.cand, "--idiom-audit", self.audit,
                       "--idiom-brief", self.brief)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown audit id IDIOM09", r.stdout + r.stderr)
