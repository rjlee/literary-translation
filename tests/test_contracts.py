import os
import pathlib
import re
import tempfile
import unittest
import sys

from common import REPO, PROMPTS, load_scores, read_prompt

scores = load_scores()

TEXTS = REPO / "tests" / "fixtures" / "invented-text"
TEXT_DIR = TEXTS

# The pipeline implementation lives in the `translation` package (the shell
# shim at bin/pipeline.sh is a 5-line exec); contract tests assert against the
# real Python sources, the same way the old tests asserted against pipeline.sh.
CALL_PY = REPO / "literary_translation" / "call.py"
ROSTER_PY = REPO / "literary_translation" / "roster.py"
HELPERS_PY = REPO / "literary_translation" / "helpers.py"
PHASES = REPO / "literary_translation" / "phases"
PRODUCER_PY = PHASES / "produce.py"
AUTHORING_PY = PHASES / "authoring.py"
AUTHORING_EXTRA_PY = PHASES / "authoring_extra.py"
AFTER_PY = PHASES / "after.py"
FINALISE_PY = PHASES / "finalise.py"
PICK_PY = PHASES / "pick.py"
AUDIT_PY = PHASES / "audit.py"


def pkg_source(path):
    return path.read_text(encoding="utf-8")


class TestJudgeCoreContract(unittest.TestCase):
    """judge-core.md must stay parseable by parse_questions reverse format."""

    def test_every_line_is_tiered(self):
        headerless = []
        for i, line in enumerate(
                read_prompt("judge-core.md").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            headerless.append(line)
            self.assertRegex(
                line, r"^(QG|QQ)\|",
                f"line {i} lacks QG|/QQ| prefix: {line[:60]!r}")
        self.assertGreaterEqual(len(headerless), 8,
                                "judge-core.md must keep a real core (>= 8 questions)")

    def test_gate_quality_balance(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        gate = sum(1 for l in lines if l.startswith("QG|"))
        qual = sum(1 for l in lines if l.startswith("QQ|"))
        self.assertGreaterEqual(gate, 4)
        self.assertGreaterEqual(qual, 3)

    def test_core_is_generic(self):
        """The core must not name anything from a specific text (post-mortem #6)."""
        core = read_prompt("judge-core.md")
        tp = TEXT_DIR / "06_qa" / "terms.txt"
        if not tp.exists():
            raise AssertionError("tracked invented terms.txt is missing: tests/fixtures/invented-text/06_qa/terms.txt")
        for t in scores.load_terms(tp):
            self.assertNotIn(t.lower(), core.lower(),
                             f"judge-core.md mentions text-specific term {t!r}")

    def test_core_lines_parse_via_merge(self):
        # merge turns "QG|text" into "Q01|QG|text"; confirm no tier is lost
        with tempfile.TemporaryDirectory() as d:
            core = str(PROMPTS / "judge-core.md")
            sugg = os.path.join(d, "sugg.md")
            with open(sugg, "w", encoding="utf-8") as f:
                f.write("QG|s\nQQ|s\n")
            out = os.path.join(d, "merged.md")
            r = merge_subprocess(core, sugg, out)
            self.assertEqual(r.returncode, 0, r.stderr)
            qs = scores.parse_questions(out)
            clines = pathlib.Path(core).read_text(encoding="utf-8").splitlines()
            ncore = len([l for l in clines if l.strip()])
            gcore = len([l for l in clines if l.startswith("QG|")])
            self.assertEqual(len(qs), ncore + 2)
            self.assertEqual(sum(1 for _, t, _ in qs if t == "QG"), gcore + 1)


def merge_subprocess(core, sugg, out):
    import subprocess
    return subprocess.run([sys.executable, str(scores_path()), "merge", core, sugg, out],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def scores_path():
    from common import SCORES
    return SCORES


class TestJudgePromptContracts(unittest.TestCase):
    def test_fidelity_prompt_documents_verdict_format_and_source(self):
        text = read_prompt("judge-fidelity.md")
        self.assertIn("Q01|Yes|", text)
        self.assertIn("exactly Yes, No, or Maybe", text)
        self.assertIn("SOURCE", text)           # source-visible gate (post-mortem #1)
        self.assertIn("Ignore QQ", text)        # gate answers QG only
        sample = "Q01|Yes|short justification\nQ03|No|\"phrase\" vs \u00ab fr \u00bb - what changed\n"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as f:
            f.write(sample)
        try:
            v = scores.parse_judge(f.name)
            self.assertEqual(v[1][0], "yes")
            self.assertEqual(v[3][0], "no")
        finally:
            os.unlink(f.name)

    def test_fidelity_prompt_requires_a_universal_scan(self):
        """calibration: two judges passed Q04 by checking one impersonal subject
        and ignoring a second that had been flipped. A universal question must fail
        on a single violation, so the prompt must say to check every occurrence."""
        text = read_prompt("judge-fidelity.md")
        self.assertIn("SINGLE violation", text)
        self.assertIn("EVERY occurrence", text)

    def test_fidelity_prompt_requires_literal_quoted_renderings(self):
        """calibration: glm and qwen passed Q21 while the required
        'finger-cymbals' help-in was stripped from the candidate. A question that
        marks quoted English strings as required renderings must have each one
        checked literally, and an omitted one must fail."""
        text = read_prompt("judge-fidelity.md")
        self.assertIn("Required renderings are checked literally", text)
        self.assertIn("required quotation", text)
        self.assertIn("omitted or reworded", text)

    def test_pair_prompt_is_source_hidden_and_parseable(self):
        from common import read_prompt
        text = read_prompt("judge-pair")
        self.assertIn("do not have the French source", text)
        self.assertIn("WINNER|A", text)
        self.assertIn("WINNER|TIE", text)
        self.assertIn("longer", text)           # anti-length-bias instruction
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as f:
            f.write("WINNER|B\nWHY|tighter rhythm\n")
        try:
            self.assertEqual(scores.parse_pair(f.name), "b")
        finally:
            os.unlink(f.name)

    def test_compare_prompt_format(self):
        text = read_prompt("factqa-compare.md")
        self.assertIn("Q2|DIFF|", text)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as f:
            f.write("Q1|SAME|\nQ2|DIFF|A: x / B: y\n")
        try:
            self.assertEqual(scores.parse_compare(f.name), {2})
        finally:
            os.unlink(f.name)

    def test_mutate_prompt_markers(self):
        text = read_prompt("mutate.md")
        for m in ("=== M1 ===", "=== M8 ===", "=== KEY ==="):
            self.assertIn(m, text)
        # the calibration set now plants the reader's classes too: marked-feature drop,
        # literal trap, reader-bridge strip (Item 6)
        for cls in ("M5 - OMISSION", "M6 - MARKED FEATURE", "M7 - LITERAL TRAP",
                    "M8 - READER BRIDGE"):
            self.assertIn(cls, text)
        self.assertIn("omit this variant", text)

    def test_mutate_m3_voice_fault_is_salient(self):
        """v5: a single buried person-flip (impersonal 'on' -> 'I') was caught by
        only 1/3 judges, across runs, so the M3 mutant is a weak instrument.
        The voice fault must span a whole sentence/speech-unit and read as flattened
        without diffing against the source."""
        text = read_prompt("mutate.md")
        self.assertIn("whole sentence or speech-unit", text)
        self.assertIn("rather than changing a single buried occurrence", text)
        self.assertIn("without diffing against the source", text)

    def test_mutate_faults_must_be_definite(self):
        """calibration: a scope-shaded M1 ('not until noon' -> 'by noon') drew
        No/Maybe/Yes from the three judges - a near-miss, not a catchable fault. A
        mutant a careful judge can call a near-miss is a useless calibration
        instrument, so each fault must be definite."""
        text = read_prompt("mutate.md")
        self.assertIn("Each fault must be DEFINITE", text)
        self.assertIn("near-miss", text)

    def test_critique_prompt_requires_all_seven_scans(self):
        """The critique must always examine the reader's named blind-spot classes: role/
        epithet particularising, restrictive-construction loss, unidiomatic strings,
        literal-is-mistranslation traps, marked features English flattens, and
        inventions at the brief's licensed seam."""
        text = read_prompt("critique.md")
        for scan in ("MANDATORY SPECIFICITY SCAN",
                     "MANDATORY EPITHET AND ROLE SCAN",
                     "MANDATORY RESTRICTIVE-CONSTRUCTION SCAN",
                     "MANDATORY IDIOMATICITY SCAN",
                     "MANDATORY LITERAL-TRAP SCAN",
                     "MANDATORY MARKED-FEATURE SCAN",
                     "MANDATORY LICENSED-INVENTIONS SCAN"):
            self.assertIn(scan, text)
        self.assertIn("particularising", text)
        self.assertIn("ne…que", text)                 # the ne...que class is named
        self.assertIn("SOFTENED CONSTRAINT", text)
        # The reader's three new failure classes get their own entry categories
        for cat in ("UNIDIOMATIC COLLOCATION", "LITERAL TRAP", "DROPPED MARKED FEATURE",
                    "INVENTED OR DRIFTED DETAIL"):
            self.assertIn(cat, text)
            self.assertIn(cat, scores.CRITIQUE_CATEGORIES)
        self.assertIn("print all seven scans", text)   # scans are unconditional
        # the anti-seeding guard from the fix-polish hardening must survive
        self.assertIn("Never propose a specific replacement word", text)

    def test_licensed_invention_contract_is_cross_channel(self):
        """The brief licenses departures; fact-QA skips them; so the critique is the
        only channel that can catch an unlicensed invention or a licensed one that
        drifts. The brief, binding and critique must agree on the table's name."""
        brief = read_prompt("brief.md")
        binding = read_prompt("binding.md")
        critique = read_prompt("critique.md")
        for text in (brief, binding, critique):
            self.assertIn("licensed-invention", text.lower())
        self.assertIn("SOURCE | LICENSED ENGLISH | WHY", brief)
        self.assertIn("Licensed inventions: none", brief)
        self.assertIn("do-not-drift by definition", binding)
        self.assertIn("drifted", critique)
        self.assertIn("INVENTED OR DRIFTED DETAIL", critique)

    def test_factqa_answers_must_cite_or_refuse_to_infer(self):
        """An answer that fills an antecedent gap from outside the sentence makes a
        target and its shadow look alike when only one carries the fact (an earlier run: the
        inferred 'US Air Force hangar'). Require a shortest-span citation, and
        NOT COVERED whenever the text only implies the answer."""
        text = read_prompt("factqa-answer.md")
        self.assertIn("[they were in the hangar]", text)
        self.assertIn("SHORTEST verbatim span", text)
        self.assertIn("NOT COVERED", text)
        self.assertIn("do NOT fill the gap", text)
        self.assertIn("inferred answer is worse than an uncovered one", text)

    def test_factqa_questions_ask_for_referents(self):
        text = read_prompt("factqa-questions.md")
        self.assertIn("referent", text)
        self.assertIn("pronoun", text)
        self.assertIn("never \"someone\"", text)

    def test_critique_cap_matches_the_category_check(self):
        """The prompt's entry cap and check-critique's default --max must agree, or a
        full-but-legal run trips the shape check."""
        text = read_prompt("critique.md")
        m = re.search(r"list at most (\d+) entries", text)
        self.assertIsNotNone(m, "critique.md no longer states an entry cap")
        self.assertEqual(int(m.group(1)), scores.DEFAULT_CRITIQUE_MAX,
                         "critique.md cap != check-critique default --max")


    def test_polish_review_prompt_distinguishes_added_and_overcorrected(self):
        text = read_prompt("polish-review.md")
        for v in ("C<number>|OK|", "C<number>|ADDED|", "C<number>|OVERCORRECTED|", "C<number>|LOST|"):
            self.assertIn(v, text)
        self.assertIn("APPROVED POLISH LIST", text)
        self.assertIn("do NOT flag the entry's direction itself", text)
        # An approved entry licenses the change, never the content: the review
        # must flag an addition even where a polish entry directed it (the
        # Ribemont run: "sorry cacophony" rode an approved direction into the
        # published text).
        self.assertIn("never licenses meaning the French does not carry", text)

    def test_fix_review_prompt_asks_for_full_text_and_fixlog(self):
        text = read_prompt("fix-review.md")
        self.assertIn("CHANGE-REVIEW FLAG LIST", text)
        self.assertIn("approved POLISH LIST", text)
        self.assertIn("do NOT revert to that OLD wording", text)
        self.assertIn("FULL corrected translation", text)
        self.assertIn("FIXLOG", text)
        self.assertIn("Do not edit any files", text)
        # The repair is bound by the source in both directions and must return
        # grammatical English (a contested repair may not trade one fidelity
        # fault for another, and a grammar slip once passed every gate).
        self.assertIn("bound by the French in both directions", text)
        self.assertIn("grammatical English throughout", text)

    def test_fixer_prompts_keep_the_source_invariant_and_grammar(self):
        """The fix-polish and idiom-audit halves of the same contract: a
        direction names the quality the source carries and the invariant to
        keep; it never licenses dropping source content, a shape change the
        entry did not ask for, or ungrammatical English."""
        audit = read_prompt("idiom-audit.md")
        self.assertIn("name the quality the French words actually carry", audit)
        self.assertIn("the invariant the English must keep", audit)
        self.assertIn("never ask for a sense, an image, an intensity or a judgement "
                      "the French does not carry", audit)
        fix = read_prompt("fix-polish.md")
        self.assertIn("A direction never licenses dropping or weakening "
                      "French content", fix)
        self.assertIn("keep the part of speech and the syntactic role the "
                      "French carries", fix)
        self.assertIn("Proofread the full corrected translation as published "
                      "English before returning it", fix)
        self.assertIn("A direction never licenses ungrammatical English", fix)

    def spec(self, sh, name):
        m = re.search(rf'^{name}\s*=\s*"([^"]*)"', sh, re.M)
        self.assertIsNotNone(m, f"{name} default not found in literary_translation/roster.py")
        return m.group(1).split()

    def test_pipeline_roles_are_disjoint(self):
        """Role specs: three judges by default, and the judge models never
        overlap the producer models (self-preference)."""
        sh = pkg_source(ROSTER_PY)
        prod = self.spec(sh, "DEFAULT_PRODUCERS")
        judg = self.spec(sh, "DEFAULT_JUDGES")
        crit = self.spec(sh, "DEFAULT_CRITICS")
        self.assertGreaterEqual(len(prod), 1)
        self.assertEqual(len(judg), 3, "expected exactly three judges by default")
        self.assertGreaterEqual(len(crit), 1)
        # entries are bare model ids or "name:model"; compare the models
        pm = {e.split(":", 1)[-1] for e in prod}
        jm = {e.split(":", 1)[-1] for e in judg}
        self.assertFalse(pm & jm, "a judge model is also a producer model")
        self.assertNotIn("local/example-model", jm,
                         "the local producer model must never judge")

    def test_judge_models_are_not_producer_models(self):
        """A role entry must be a model id or label=model; a bare word that is
        not a model id is refused, so no name can mean two different models.
        There is no alias table (a short name used to mean one model while the
        roster read as another)."""
        sh = pkg_source(ROSTER_PY)
        self.assertNotIn("_legacy_model", sh,
                         "the legacy alias table is back; a name must not map to a model")
        self.assertIn("is not a model id", sh,
                      "a bare non-model role entry must be refused with a clear error")
        self.assertIn("label=provider/family/model", sh,
                      "the refusal must show the two accepted forms")


    def test_thinking_judge_gets_a_wide_timeout(self):
        """A thinking-model judge must not inherit the 600s default: one full
        fidelity judgment runs 20-30k output tokens (about 8 minutes measured),
        so the 600s cap killed the call and burned four retries.
        The health-probe knob stays short, and must not be reused here.

        The budget is a property of the model, applied where every call passes
        through (call.py). It lived in judge_call, so critique/factqa/shadow/foreword
        silently used the runner default: the critic was killed three times at
        600s while its roster budget was 1500s."""
        call = pkg_source(CALL_PY)
        self.assertIn("LT_TIMEOUT_JUDGE_THINKING", call,
                      "call.py must widen the timeout for thinking models")
        m = re.search(r'LT_TIMEOUT_JUDGE_THINKING", None, (\d+)\)', call)
        self.assertIsNotNone(m, "no numeric default for the thinking-model timeout")
        self.assertGreaterEqual(int(m.group(1)), 900,
                                "the thinking-model default must clear the measured ~8 min")
        h = re.search(r"LT_TIMEOUT_JUDGE_HEAVY_S\", None, (\d{3,})", call)
        self.assertIsNotNone(h, "no numeric default for the heavy-model timeout")
        self.assertGreaterEqual(int(h.group(1)), 1500,
                                "the heavy-model default must clear a slow critic")
        self.assertNotIn("LT_TIMEOUT_THINKING", call,
                         "call.py must not reuse the 240s health-probe knob")
        # The probe (audit.py) still owns LT_TIMEOUT_THINKING (default 240), so the knobs differ.
        probe = pkg_source(AUDIT_PY)
        self.assertIn("LT_TIMEOUT_THINKING", probe)
        # One source: a judgment call site must not compute its own budget.
        # Three copies of the policy is how one of them (model_call) came to have none.
        helpers = pkg_source(HELPERS_PY)
        for name, func in (("judge_call", "judge_call"), ("model_call", "model_call")):
            block = helpers.split(f"def {func}", 1)[1].split("\ndef ", 1)[0]
            self.assertNotIn("LT_TIMEOUT=", block,
                             f"{name} must leave the budget to call.py")
            self.assertNotIn("timeout=", block,
                             f"{name} must not pass an explicit timeout to call.run")

    def test_pipeline_defaults_the_reasoning_effort_list(self):
        """the shell's generic runner defaults the reasoning list, but the pipeline's timeout policy is
        evaluated in pipeline.sh - where the variable was undefined, so every
        thinking-model branch was dead code (a thinking-model judge kept the
        600s cap and timed out mid-run)."""
        ms = pkg_source(ROSTER_PY)
        call = pkg_source(CALL_PY)

        def default_ids(source):
            block = re.search(r'LT_REASONING_OFF_DEFAULT\s*=\s*\(([^)]+)\)', source, re.M)
            self.assertIsNotNone(block, "LT_REASONING_OFF_DEFAULT lost")
            # any quoted literals, concatenated, are the default list
            return "".join(re.findall(r'"([^"]*)"', block.group(1))).split()

        ids = default_ids(ms)
        self.assertIn("opencode-go/qwen3.8-flash", ids)
        self.assertIn("commandcode/xai/grok-4.7", ids)
        mtm = default_ids(call)
        self.assertEqual(set(ids), set(mtm),
                         "the two defaults drifted apart")


class TestReaderProbeContracts(unittest.TestCase):
    """The reader test (the reader's core complaint) must be a real phase: source+brief
    questions, a source-hidden monolingual probe, and an advisory gap report."""

    def test_reader_questions_prompt_format(self):
        text = read_prompt("reader-questions.md")
        self.assertIn("RQ1|Q:", text)
        self.assertIn("MUST SAY:", text)
        self.assertIn("KEY:", text)
        # questions must not require plot facts imported from outside the passage
        self.assertIn("THIS source passage alone", text)
        self.assertIn("Do not use prior knowledge of the work", text)
        # a MARK row marked "no gloss" waives the obligation: no question may
        # demand what the brief forbids the translation from explaining
        self.assertIn("no gloss", text)
        self.assertIn("must NOT explain", text)

    def test_reader_probe_prompt_is_monolingual_and_can_say_not_told(self):
        text = read_prompt("reader-probe.md")
        self.assertIn("RQ1|ANSWER:", text)
        self.assertIn("NOT TOLD", text)
        self.assertIn("ONLY the attached English text", text)

    def test_pipeline_has_the_read_phase_and_report_input(self):
        after = (PHASES / "after.py").read_text(encoding="utf-8")
        finalise = (PHASES / "finalise.py").read_text(encoding="utf-8")
        self.assertIn("reader-gaps", after)
        self.assertIn("reader-report.md", after if "reader-report.md" in after else finalise)
        # the report reaches both the critic and the polisher
        critique = finalise.split("def critique", 1)[1].split("def polish", 1)[0]
        self.assertIn("reader-report.md", critique)
        polish = finalise.split("def polish", 1)[1].split("def publish", 1)[0]
        self.assertIn("reader-report.md", polish)

    def test_critique_and_fix_prompts_accept_the_report(self):
        self.assertIn("READER'S REPORT", read_prompt("critique.md"))
        self.assertIn("reader's report", read_prompt("fix-polish.md"))


class TestProducerHouseRules(unittest.TestCase):
    """Wave 3 Item 7: the producer prompts carry the English house rules the reader flagged
    (sentence boundaries, list-of-three, paragraphing, marking policy)."""

    def test_pass1_house_rules(self):
        text = read_prompt("pass1.md")
        self.assertIn("sentence boundary", text)
        self.assertIn("list of three", text)
        self.assertIn("permission, not a mandate", text)
        self.assertIn("never domesticate a proper name", text)

    def test_passtwo_house_rules(self):
        text = read_prompt("passtwo.md")
        self.assertIn("Re-break sentences", text)
        self.assertIn("list of three", text)
        self.assertIn("never domesticated", text)
        self.assertIn("Permission, not a mandate", text)

    def test_2026_10_10_house_rules(self):
        """The reader's annotations: English dialogue uses quotation marks, not
        the French dash; contractions; de-nominalisation; no elegant variation."""
        for name in ("pass1.md", "passtwo.md"):
            text = read_prompt(name)
            self.assertIn("quotation marks", text)
            self.assertIn("contractions", text)
            self.assertIn("nominalisation", text)
            self.assertIn("elegant variation", text)
        brief = read_prompt("brief.md")
        self.assertIn("quotation marks", brief)


class TestIdiomSpikeContract(unittest.TestCase):
    def test_idiom_prompt_format(self):
        text = read_prompt("idiom-check.md")
        self.assertIn("IDIOM01|NATURAL|", text)
        self.assertIn("CALQUE", text)
        self.assertIn("STIFF", text)

    def test_pipeline_has_the_advisory_phase(self):
        after = (PHASES / "after.py").read_text(encoding="utf-8")
        self.assertIn("idiom-candidates", after)
        self.assertIn("idiom-report", after)


class TestQlistPromptContract(unittest.TestCase):
    def test_output_format_constrained(self):
        text = read_prompt("qlist.md")
        self.assertIn('"QG|question text"', text)
        self.assertIn('"QQ|question text"', text)
        self.assertIn("must NOT be used", text)

    def test_class_coverage_required(self):
        """The qlist must grow questions from the reader's failure classes, capped per class."""
        text = read_prompt("qlist.md")
        for cls in ("Reader bridge", "Literal trap", "Dropped marked feature",
                    "Formal convention"):
            self.assertIn(cls, text)
        self.assertIn("at least one question", text)
        self.assertIn("no more than three per class", text)
        self.assertNotIn("Fix the hardest units", text)   # stale brief section ref

    def test_qlist_gets_the_digest_inventories(self):
        qlist = (PHASES / "authoring_extra.py").read_text(encoding="utf-8")
        qlist = qlist.split("def qlist", 1)[1].split("def ", 1)[0]
        self.assertIn("01_digest", qlist,
                      "qlist phase no longer attaches the digest inventories")

    def test_qlist_attaches_the_core(self):
        """The qlist must see the fixed core, or it re-asks what the core covers
        (an earlier run: it regenerated the core's glossary/quantity questions)."""
        qlist = (PHASES / "authoring_extra.py").read_text(encoding="utf-8")
        qlist = qlist.split("def qlist", 1)[1].split("def ", 1)[0]
        self.assertIn("judge-core.md", qlist)

    def test_brief_pinned_rendering_class_required(self):
        """an earlier run: the brief pinned how the impersonal 'on' must be rendered, but the
        qlist asked no question about it, so the gate had no hook and missed a valid
        mutant. The class list must include brief-pinned renderings."""
        text = read_prompt("qlist.md")
        self.assertIn("Brief-pinned rendering", text)
        self.assertIn("the brief states exactly how a construction must be rendered", text)


class TestReaderBridgePromptContracts(unittest.TestCase):
    """The reader's reader-bridge and marked-feature classes must be inventoried at analysis
    time and decided in the brief, not left to the translator's taste."""

    def test_digest_requires_reader_gap_and_marked_feature_inventories(self):
        text = read_prompt("digest.md")
        self.assertIn("Reader-gap inventory", text)
        self.assertIn("Marked-feature inventory", text)
        self.assertIn("READER WOULD GUESS", text)
        self.assertIn("WEIGHT: none | low | plot", text)
        self.assertIn("capped at 10 rows each", text)

    def test_brief_decides_reader_bridge_and_gender_register(self):
        text = read_prompt("brief.md")
        for decision in ("HELP-IN", "MARK", "GENERALISE", "OMIT"):
            self.assertIn(decision, text)
        self.assertIn("House default: MARK", text)
        self.assertIn("Never domesticate a proper name", text)
        self.assertIn("Gender and agreement register", text)
        self.assertIn("**plot** or **colour**", text)

    def test_brief_encodes_annotation_rulings(self):
        """The reader: case-by-case exegesis with a licensed omission (the
        red-ribbon rule), period English argot with no glossing, and a translator's
        foreword for loaded material."""
        text = read_prompt("brief.md")
        self.assertIn("OMIT (drop the detail entirely", text)
        self.assertIn("hollow", text)
        self.assertIn("licensed, not accidental", text)
        self.assertIn("period English equivalents", text)
        self.assertIn("never modernised", text)
        self.assertIn("translator's foreword", text)

    def test_judge_core_licenses_a_brief_omission(self):
        core = read_prompt("judge-core.md")
        self.assertIn("licenses omitting", core)

    def test_brief_carries_a_reading_the_digests_split_on(self):
        """an earlier run: the brief tagged the `en la cravachant` two-way reading HIGH and
        committed, though the two digests split on it and the house rule is to
        carry the ambiguity. A split reading must be LOW/preserve, never a commit."""
        text = read_prompt("brief.md")
        self.assertIn("if the two digests disagree on the favoured reading", text)
        self.assertIn("must not be tagged high", text)

    def test_gloss_economy_is_locked(self):
        """Over-exegesis was the worst regression in an earlier run: the brief/producers must cap
        glosses and keep them out of dialogue, and the critic must flag overload."""
        brief = read_prompt("brief.md")
        self.assertIn("Gloss economy", brief)
        self.assertIn("never inside a character's quoted speech", brief)
        self.assertIn("AT MOST ONE short clarification", brief)
        pass1 = read_prompt("pass1.md")
        self.assertIn("Gloss economy", pass1)
        self.assertIn("NEVER inside a character's quoted speech", pass1)
        passtwo = read_prompt("passtwo.md")
        self.assertIn("Gloss economy", passtwo)
        crit = read_prompt("critique.md")
        self.assertIn("GLOSS ECONOMY", crit)
        self.assertIn("not an annotated edition", crit)


class TestCallNoPureFlag(unittest.TestCase):
    def test_call_sh_does_not_pass_pure(self):
        call = pkg_source(CALL_PY)
        self.assertNotIn("--pure", call,
                         "--pure strips plugins; the gateway provider "
                         "breaks without them (a wide-plan regression)")

    def test_call_selects_agent_by_model(self):
        """the shell's generic runner runs big-pickle under the tool-enabled headless agent, every
        other model under headless-strict, with LT_AGENT as the override."""
        call = pkg_source(CALL_PY)
        self.assertIn('"headless"', call)
        self.assertIn('"headless-strict"', call)
        self.assertIn("LT_AGENT", call)
        self.assertIn('"--agent", agent', call)

    def test_call_uses_the_tool_enabled_agent_for_the_zen_free_tier(self):
        """The Zen free tier 403s under a tool-restricted agent (big-pickle and
        opencode/*-free both do), so those must select the headless agent."""
        call = pkg_source(CALL_PY)
        self.assertRegex(call, r'model == "opencode/big-pickle"\s+or\s+\(model\.startswith\("opencode/"\)\s+and\s+model\.endswith\("-free"\)')


class TestLiveDataContracts(unittest.TestCase):
    """Pin the real knowledge-base artifacts to their parsers."""

    @classmethod
    def setUpClass(cls):
        cls.qa = TEXT_DIR / "06_qa"
        cls.jury = TEXT_DIR / "05_pass2" / "_jury"
        if not (cls.qa / "questions-quality.md").exists():
            raise AssertionError("tracked invented fixture missing: tests/fixtures/invented-text/06_qa/questions-quality.md")

    def test_merged_questions_parse(self):
        p = self.qa / "questions-quality.md"
        qs = scores.parse_questions(p)
        self.assertEqual(len(qs), 18)
        self.assertEqual(sum(1 for _, t, _ in qs if t == "QG"), 11)
        self.assertEqual(sum(1 for _, t, _ in qs if t == "QQ"), 7)

    def test_every_live_gate_output_parses(self):
        gd = self.jury / "gate"
        if not gd.exists():
            raise AssertionError("tracked invented fixture missing: tests/fixtures/invented-text/05_pass2/_jury/gate")
        files = [f for f in os.listdir(gd) if f.endswith(".md")]
        for f in sorted(files):
            v = scores.parse_judge(gd / f)
            self.assertGreater(len(v), 0, f"{f} parsed to zero verdicts")

    def test_every_live_pair_output_parses(self):
        pd = self.jury / "pairs"
        if not pd.exists():
            raise AssertionError("tracked invented fixture missing: tests/fixtures/invented-text/05_pass2/_jury/pairs")
        for f in sorted(os.listdir(pd)):
            if f.endswith(".md"):
                self.assertIsNotNone(scores.parse_pair(pd / f), f"{f} has no WINNER line")

    def test_terms_file_loads(self):
        terms = scores.load_terms(self.qa / "terms.txt")
        self.assertEqual(len(terms), 17, "the invented terms file must keep its own pin")


class TestAmbiguityChecksAreGateTier(unittest.TestCase):
    """Feedback fix: introduced-ambiguity + brief-commitment must be QG questions
    so the source-visible fidelity gate actually answers them (a QQ would only be
    seen by the source-hidden pairwise judge, which cannot judge accuracy)."""

    def test_ambiguity_is_a_gate_question(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        qg = [l for l in lines if l.startswith("QG|")]
        self.assertTrue(any("ambiguity" in l.lower() for l in qg),
                        "no QG question covers introduced ambiguity")
        self.assertTrue(any("commits to" in l.lower() for l in qg),
                        "no QG question covers committing to the brief's decided reading")


class TestSubjectPersonIsAGateCheck(unittest.TestCase):
    """calibration exposed a hole: a mutant flattening impersonal 'on' to 'I'
    was caught by nobody. Grammatical person must be a QG check, and the qlist
    taxonomy must be able to generate per-text questions for the class."""

    def test_subject_person_is_a_gate_question(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        qg = [l for l in lines if l.startswith("QG|")]
        self.assertTrue(any("impersonal" in l.lower() and "person" in l.lower() for l in qg),
                        "no QG question covers impersonal subject / grammatical person")

    def test_impersonal_forms_is_not_filed_as_quality_only(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        qq = [l for l in lines if l.startswith("QQ|")]
        self.assertFalse(any("impersonal" in l.lower() for l in qq),
                         "impersonal forms must not be a QQ-only (advisory) item")

    def test_qlist_taxonomy_has_a_subject_person_class(self):
        text = read_prompt("qlist.md")
        self.assertIn("Subject person", text)


class TestCleftRoleShiftIsAGateCheck(unittest.TestCase):
    """The role-shift stress test: a judge read a fluent cleft that
    swapped the young woman and the old man and still answered the general
    who-does-what question Yes. The core needs a narrow, generic question for the
    construction, not another text-specific example."""

    def test_cleft_role_assignment_is_a_gate_question(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        qg = [l for l in lines if l.startswith("QG|")]
        self.assertTrue(
            any("cleft or relative construction" in l.lower() for l in qg),
            "no QG question names cleft or relative constructions")
        self.assertTrue(
            any("promoted from object to subject" in l.lower() for l in qg),
            "the cleft question does not name the role promotion it must catch")

    def test_cleft_role_assignment_is_not_advisory(self):
        lines = [l for l in read_prompt("judge-core.md").splitlines() if l.strip()]
        qq = [l for l in lines if l.startswith("QQ|")]
        self.assertFalse(any("cleft or relative construction" in l.lower() for l in qq),
                         "cleft role assignment must be a QG gate check, not QQ")


class TestAudienceNoteContract(unittest.TestCase):
    """An audience note is an input to the brief, not a suggestion. The brief
    prompt must tell the model to turn it into a numbered decision, and the
    pipeline must attach it and refuse a brief that ignores it."""

    def test_brief_turns_the_note_into_a_numbered_decision(self):
        text = read_prompt("brief.md")
        self.assertIn("audience note", text.lower())
        self.assertIn("Audience:", text)
        self.assertIn("first numbered decision", text)
        self.assertIn("no footnotes", text)

    def test_pipeline_attaches_it_and_checks_the_brief(self):
        authoring = (PHASES / "authoring.py").read_text(encoding="utf-8")
        brief = authoring.split("def brief", 1)[1]
        self.assertIn("audience.md", brief)
        self.assertIn("check-audience", brief)


class TestAlignRespectsPinnedRenderings(unittest.TestCase):
    """The coverage judge must receive the binding glossary, or it re-litigates a
    brief/glossary-pinned rendering and manufactures false positives (an earlier run: the clean
    parent was flagged CHANGED for using the glossary's own 'red lace hair net')."""

    def test_align_prompt_carries_the_glossary_rule(self):
        text = read_prompt("align.md")
        self.assertIn("binding glossary", text)
        self.assertIn("pinned", text.lower())
        self.assertIn("OK, never CHANGED", text)

    def test_align_prompt_licenses_brief_changes(self):
        """The coverage judge must honour the brief's licensed changes, or every
        approved adaptation (fiesta -> "Ay, caramba!", a mandated joke name) is
        flagged CHANGED/MISSING and the auto-repair reverts it (a 2-of-3 tie)."""
        text = read_prompt("align.md")
        self.assertIn("brief is authoritative over the source", text)
        self.assertIn("Licensed fact changes", text)
        self.assertIn("OK, never MISSING or CHANGED", text)

    def test_gate_judge_has_no_rulings_bookkeeping(self):
        # A rulings block was once pasted into gate_judge_one by mistake: it
        # referenced $RID/$NROWS (unbound there) and would have aborted the gate
        # the first time its branch was taken. Keep the two phases apart.
        sh = pkg_source(HELPERS_PY)
        start = sh.index("def gate_judge_one")
        end = sh.index("def polish_change_review", start)
        body = sh[start:end]
        for token in ("rulings-publish.md", "NROWS", "$RID"):
            self.assertNotIn(token, body,
                             f"gate_judge_one must not carry rulings bookkeeping ({token})")

    def test_all_align_call_sites_pass_the_glossary_and_brief(self):
        produce = (PHASES / "produce.py").read_text(encoding="utf-8")
        helpers = (REPO / "literary_translation" / "helpers.py").read_text(encoding="utf-8")
        # join line continuations so a wrapped call is treated as one logical line
        # collapse all whitespace so a multi-line call becomes one chunk
        import re as _re
        logical = _re.sub(r"\s+", " ", produce + "\n" + helpers)
        # split on a line break marker we deliberately preserved... instead:
        # collect chunks around each align call site
        align_calls = []
        for m in _re.finditer(r"judge_verdict\(ctx, j, \"align\"", logical):
            align_calls.append(logical[m.start():m.start() + 260])
        self.assertGreaterEqual(len(align_calls), 3, "expected at least three align call sites")
        for c in align_calls:
            self.assertIn("glos", c.lower(),
                          "an align call site does not pass the binding glossary")
            self.assertIn("brief", c.lower(),
                          "an align call site does not pass the brief (licensed changes)")


class TestLicensedChangesCrossChannel(unittest.TestCase):
    """A brief-licensed change must be compliant in every channel that judges a
    candidate against the source. an earlier run's tie ("Ay, caramba!") was honoured by the
    gate prompt but flagged by align, and the auto-repair reverted it; the fact-QA
    questions kept asking licensed facts for the same reason."""

    def test_gate_prompt_licenses_brief_changes(self):
        text = read_prompt("judge-fidelity.md")
        self.assertIn("brief is authoritative over the source", text)
        self.assertIn("Licensed fact changes", text)

    def test_align_prompt_licenses_brief_changes(self):
        text = read_prompt("align.md")
        self.assertIn("brief is authoritative over the source", text)

    def test_factqa_questions_skip_licensed_facts(self):
        text = read_prompt("factqa-questions.md")
        self.assertIn("licensed to change", text)


class TestForewordContract(unittest.TestCase):
    """The brief's §10 context note requires a translator's foreword published with
    the target (<<11>>): the phase drafts it, approval gates it, and publish
    refuses without it - unless the operator explicitly opts out per invocation
    with --no-foreword on run or publish."""

    def test_prompt_exists_and_states_the_job(self):
        text = read_prompt("foreword.md")
        self.assertIn("three to six sentences", text)
        self.assertIn("without excusing or smoothing", text)
        self.assertIn("flag it plainly", text)
        # A quoted English phrase is a claim about the the translation's wording.
        self.assertIn("double quotation marks", text)
        self.assertIn("word for word", text)
        self.assertIn("em dash", text)
        # One typographic convention for source terms: italics, never guillemets.
        # The published target sets them in *italics*; the foreword must match.
        self.assertIn("*italics*", text)
        self.assertNotIn("\u00ab", text)

    def test_phase_exists_and_is_a_checkpoint(self):
        authoring = (PHASES / "authoring.py").read_text(encoding="utf-8")
        self.assertIn("foreword", authoring)
        self.assertIn("09_final/foreword.md", authoring)
        self.assertIn("context note", authoring)
        # The draft must see and be checked against the approved text; a foreword
        # drafted from source+brief alone invented "Tartar manners".
        self.assertIn("check-foreword", authoring)

    def test_publish_requires_the_approved_foreword(self):
        finalise = (PHASES / "finalise.py").read_text(encoding="utf-8")
        publish = finalise.split("def publish", 1)[1]
        self.assertIn("require_approved", publish)
        self.assertIn("09_final/foreword.md", publish)
        self.assertIn("check-foreword", publish)
        # The opt-out is an explicit per-invocation flag that must parse and be
        # announced - never a silent waiver of the gate.
        self.assertIn('a == "--no-foreword"', publish)

    def test_run_parse_accepts_no_foreword(self):
        run_py = (PHASES / "run.py").read_text(encoding="utf-8")
        self.assertIn('a == "--no-foreword"', run_py)
        # the hand-off command and the auto-publish call both carry the flag
        self.assertIn('publish_cmd += " --no-foreword"', run_py)
        self.assertIn('pub_args.append("--no-foreword")', run_py)


class TestVarietyHouseRules(unittest.TestCase):
    """an earlier run: a UK-target text acquired American markers ("ain't") when a register
    drop was requested without naming the variety. Producers, polisher, and
    critic must all hold the brief's variety."""

    def test_producers_hold_the_variety(self):
        for name in ("pass1.md", "passtwo.md"):
            t = read_prompt(name)
            self.assertIn("variety the brief", t)
            self.assertIn("ain't", t)

    def test_polisher_holds_the_variety(self):
        t = read_prompt("fix-polish.md")
        self.assertIn("variety the brief sets", t)
        self.assertIn("ain't", t)

    def test_critic_names_the_variety_in_a_register_direction(self):
        t = read_prompt("critique.md")
        self.assertIn("name the English variety", t)
        self.assertIn("ain't", t)


class TestNoPilotLeakage(unittest.TestCase):
    """Shared prompts must not embed the invented fixture's specifics (prompt
    leakage would confound a re-run and bias future texts)."""

    FORBIDDEN = ["brumaire", "plumes", "berger", "léonie", "leonie",
                 "horloger", "aveugle", "clocher"]

    def test_prompts_do_not_name_pilot_specifics(self):
        for name in ("digest.md", "crosscheck.md", "judge-core.md", "brief.md"):
            text = read_prompt(name).lower()
            for f in self.FORBIDDEN:
                self.assertNotIn(f, text, f"{name} mentions fixture-specific {f!r}")

    def test_checkpoint_prompts_exist(self):
        for name in ("binding.md", "terms.md"):
            self.assertTrue((PROMPTS / name).exists(), f"missing prompts/{name}")


class TestPolishReviewFreshness(unittest.TestCase):
    """The change-review verdict must never be reused while the changes file it
    judges has moved on. A stale verdict silently passed an already-revised -P
    as verified (the polish --reuse run reused a 7-line verdict whose spans no
    longer matched the staged -P); the verdict is now checked against the current
    changes before the phase reuses it, and the phase clears review verdicts the
    same way it clears the gate/align/fact-QA verdicts."""

    def test_cached_verdict_is_checked_against_the_current_changes(self):
        helpers = pkg_source(HELPERS_PY)
        body = helpers.split("def polish_change_review", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("review_cache_ok", body,
                      "polish_change_review must not reuse a cached verdict file without checking it against the current changes")
        self.assertLess(body.index("review_cache_ok"), body.index("continue"),
                        "the cache-ok check must guard the reuse, not follow it")

    def test_clear_polished_verdicts_clears_review_verdicts(self):
        helpers = pkg_source(HELPERS_PY)
        body = helpers.split("def clear_polished_verdicts", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("_jury/review/", body,
                      "clear_polished_verdicts must clear the review verdicts too - otherwise a -P edit keeps a stale review")

    def test_review_cache_ok_validates_against_the_changes_file(self):
        helpers = pkg_source(HELPERS_PY)
        body = helpers.split("def review_cache_ok", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("change:", body,
                      "review_cache_ok must check the verdict against the current changes file")
        self.assertIn("--status", body,
                      "review_cache_ok must require a recognised status, not just IDs")


if __name__ == "__main__":
    unittest.main()
