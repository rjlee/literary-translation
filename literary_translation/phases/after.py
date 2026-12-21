"""After phases: shadow (independent translation + consensus), read (reader test),
idiom-check (advisory idiomaticity spike).

Ported from bin/pipeline.sh (shadow, read, idiom-check). Byte-for-byte faithful:
identical echo messages, identical exit codes, identical file writes.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import sys
from pathlib import Path

from .. import checks, deps, helpers, call
from ._registry import register


def _quiet(sub, argv):
    """Run a scores subcommand with stdout/stderr captured; returns (stdout, rc)."""
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = checks.run_scores(sub, argv)
    return buf.getvalue(), rc


def _rq_lines_present(qfile):
    try:
        text = Path(qfile).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return re.search(r"^RQ[0-9]+\|", text, re.MULTILINE) is not None


@register("shadow")
def shadow(ctx, args):
    SRC = ctx.src_file()
    if ctx.roster.single_mode:
        from ..roster import single_mode_banner
        print(single_mode_banner(ctx.roster), file=sys.stderr)
    if SRC is None:
        print(f"no source in {ctx.t / '00_source'}/")
        raise SystemExit(1)
    BRIEF = ctx.t / "02_brief" / "brief.md"
    GLOS = ctx.t / "03_glossary" / "binding.md"
    if not GLOS.is_file():
        GLOS = None

    SHADOW_EXPLICIT = ctx.roster.shadow_explicit
    SHADOW_MODEL = ctx.roster.shadow_model

    if not SHADOW_EXPLICIT:
        print(f"shadow: SHADOW_MODEL is not set. The shadow must be a model outside the producer and judge families; defaulting to '{SHADOW_MODEL}' would duplicate a voice the panel already has. Set SHADOW_MODEL in the text's .env.", file=sys.stderr)
        raise SystemExit(1)
    C = ctx.roster.family_conflicts(SHADOW_MODEL)
    if C:
        if ctx.roster.single_mode:
            print(f"shadow: [SINGLE MODE] waived: SHADOW_MODEL '{SHADOW_MODEL}' is the same family as producer {C}", file=sys.stderr)
        else:
            print(f"shadow: SHADOW_MODEL '{SHADOW_MODEL}' is the same family as producer {C}; set SHADOW_MODEL to an independent model", file=sys.stderr)
            raise SystemExit(1)
    C = ctx.roster.panel_conflicts(SHADOW_MODEL)
    if C:
        if ctx.roster.single_mode:
            print(f"shadow: [SINGLE MODE] waived: SHADOW_MODEL '{SHADOW_MODEL}' is the same family as judge {C}", file=sys.stderr)
        else:
            print(f"shadow: SHADOW_MODEL '{SHADOW_MODEL}' is the same family as judge {C}; set SHADOW_MODEL to a family outside the panel", file=sys.stderr)
            raise SystemExit(1)

    SH_ARGS = [str(SRC), str(BRIEF)]
    if GLOS is not None:
        SH_ARGS.append(str(GLOS))
    SH = ctx.t / "08_shadow" / "independent.md"
    SM_FILE = ctx.t / "08_shadow" / "model.txt"
    DEP_ARGS = SH_ARGS + [str(ctx.root / "prompts" / "shadow.md"), str(SM_FILE), str(SH)]

    if not (SH.is_file() and SH.stat().st_size > 0) or os.environ.get("SHADOW_REGEN", "0") == "1":
        call.run(ctx, SHADOW_MODEL, "shadow", str(SH), *SH_ARGS)
        SM_FILE.write_text(SHADOW_MODEL + "\n", encoding="utf-8")
        # Stamp the inputs at DRAFT time so publish can refuse a shadow drafted
        # against an older brief, glossary, prompt or model. A reused shadow keeps
        # its old stamp; re-stamping on reuse would launder a stale draft as current.
        deps.dep_record_required(ctx, "shadow", *DEP_ARGS)
        # The publish gate checks 08_shadow/dep.json (the shell's stamp); write it too.
        rc = checks.run_scores("dep-write", [str(ctx.t / "08_shadow" / "dep.json")] + DEP_ARGS)
        if rc != 0:
            raise SystemExit(rc)
        print(f"shadow translation in {SH} ({SHADOW_MODEL}; SHADOW_REGEN=1 to redraft)")
    else:
        print(f"shadow: reusing {SH} (SHADOW_REGEN=1 to redraft)")
        OLD_SM = ""
        try:
            OLD_SM = SM_FILE.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            OLD_SM = ""
        if not OLD_SM or OLD_SM != SHADOW_MODEL:
            print(f"shadow: existing shadow was drafted by '{OLD_SM if OLD_SM else 'unknown'}', not '{SHADOW_MODEL}'; set SHADOW_REGEN=1 to redraft", file=sys.stderr)
            raise SystemExit(1)
        stamp = ctx.t / "08_shadow" / "dep.json"
        if not stamp.is_file():
            print("shadow: WARNING - no dependency stamp; publish will refuse this shadow (SHADOW_REGEN=1 to redraft)", file=sys.stderr)
        else:
            _, rc = _quiet("dep-check", [str(stamp)] + DEP_ARGS + ["--exact"])
            if rc != 0:
                print("shadow: WARNING - inputs changed since this shadow was drafted; publish will refuse it (SHADOW_REGEN=1 to redraft)", file=sys.stderr)

    # The consensus check needs the source fact questions. rank's factqa-all writes
    # 06_qa/factqa/questions.md; the legacy factqa phase writes questions-source.md.
    Q = ctx.t / "06_qa" / "questions-source.md"
    if not Q.is_file():
        Q = ctx.t / "06_qa" / "factqa" / "questions.md"
    if not Q.is_file():
        print("shadow: no source fact questions yet - the consensus diff runs at publish (run rank or factqa first)")
        print(f"shadow translation in {SH}")
        return 0

    ALT_MODEL = ctx.roster.alt_model
    C = ctx.roster.family_conflicts(ALT_MODEL)
    if C:
        if ctx.roster.single_mode:
            print(f"shadow: [SINGLE MODE] waived: ALT_MODEL '{ALT_MODEL}' is the same family as producer {C}", file=sys.stderr)
        else:
            print(f"shadow: ALT_MODEL '{ALT_MODEL}' is the same family as producer {C}; the shadow answers must be read by an independent model", file=sys.stderr)
            raise SystemExit(1)

    answers_shadow = ctx.t / "08_shadow" / "answers-shadow.md"
    rc_sh = helpers.factqa_checked(ctx, ALT_MODEL, "factqa-answer", str(answers_shadow), "answer",
                                   str(Q), str(Q), str(SH), reasoning_effort=helpers.qa_reasoning_effort())
    if rc_sh != 0:
        print("shadow: shadow answers incomplete; consensus cannot be scored", file=sys.stderr)
        raise SystemExit(helpers.factqa_exit_code(rc_sh))

    # Optional immediate diff against a supplied target (default: the published
    # target when there is one). Publish always re-runs this against the final
    # text, so a stale diff here cannot open the gate.
    TGT = args[0] if args else ""
    if not TGT:
        candidate = ctx.t / "09_final" / "target.md"
        if candidate.is_file():
            TGT = str(candidate)
    if TGT and Path(TGT).is_file():
        answers_target = ctx.t / "08_shadow" / "answers-target.md"
        rc_tg = helpers.factqa_checked(ctx, ALT_MODEL, "factqa-answer", str(answers_target), "answer",
                                       str(Q), str(Q), str(TGT), reasoning_effort=helpers.qa_reasoning_effort())
        if rc_tg != 0:
            print("shadow: target answers incomplete; consensus cannot be scored", file=sys.stderr)
            raise SystemExit(helpers.factqa_exit_code(rc_tg))
        rc = checks.run_scores("shadow-diff", [
            str(answers_target), str(answers_shadow),
            str(ctx.t / "08_shadow" / "shadow-diff.md"), "--questions", str(Q)])
        if rc != 0:
            raise SystemExit(rc)
        print(f"shadow consensus report in {ctx.t / '08_shadow' / 'shadow-diff.md'} (disposition DIFFs at publish)")

    print(f"shadow translation in {SH}")
    return 0


@register("read")
def read(ctx, args):
    if ctx.roster.single_mode:
        from ..roster import single_mode_banner
        print(single_mode_banner(ctx.roster), file=sys.stderr)
    SRC = ctx.src_file()
    if SRC is None:
        print(f"no source in {ctx.t / '00_source'}/")
        raise SystemExit(1)
    BRIEF = ctx.t / "02_brief" / "brief.md"
    if not BRIEF.is_file():
        print(f"missing {BRIEF}")
        raise SystemExit(1)

    READ_TARGET = args[0] if args else ""
    READ_GATE = 0
    if READ_TARGET == "--gate":
        READ_TARGET = ""
        READ_GATE = 1
    elif READ_TARGET == "pass1":
        f = helpers.pass1_draft(ctx)
        READ_TARGET = str(f) if f else ""
        if not READ_TARGET:
            print(f"missing pass1 draft (no 04_pass1/draft-*.md found)")
            raise SystemExit(1)
    if len(args) >= 2 and args[1] == "--gate":
        READ_GATE = 1
    if READ_TARGET == "":
        TARGET = str(ctx.t / "09_final" / "target.md")
    else:
        TARGET = READ_TARGET
    if not Path(TARGET).is_file():
        print(f"missing target {TARGET} (run publish first, or pass a path)")
        raise SystemExit(1)

    qa_dir = ctx.t / "06_qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    Q = qa_dir / "reader-questions.md"
    RQM = ctx.roster.read_qm
    RPROBE = ctx.roster.read_probe

    C = ctx.roster.family_conflicts(RPROBE)
    if C:
        if ctx.roster.single_mode:
            print(f"read: [SINGLE MODE] waived: READ_PROBE '{RPROBE}' is the same family as producer {C}", file=sys.stderr)
        else:
            print(f"read: READ_PROBE '{RPROBE}' is the same family as producer {C}; the reader must not share a producer's family", file=sys.stderr)
            raise SystemExit(1)

    # The question set is derived from source+brief. A brief edit after drafting
    # used to leave publish testing the old facts. Stamp it and redraft when stale.
    redraft = (not Q.is_file()
               or os.environ.get("READ_REGEN", "0") == "1"
               or not (ctx.t / ".deps" / "reader-questions.json").is_file()
               or deps.dep_stale(ctx, "reader-questions", SRC, BRIEF,
                                 ctx.root / "prompts" / "reader-questions.md"))
    if redraft:
        if Q.is_file() and os.environ.get("READ_REGEN", "0") != "1":
            print("read: reader questions predate the current source/brief - redrafting", file=sys.stderr)
        # MARK decisions carry an INFER obligation: what the English reader must
        # still understand without a translation. Attach them so the probe asks about
        # the inference, not only about the facts the source states.
        OBL = qa_dir / "reader-obligations.md"
        obl_text, _ = _quiet("reader-obligations", [str(BRIEF)])
        OBL.write_text(obl_text, encoding="utf-8")
        if OBL.stat().st_size > 0:
            call.run(ctx, RQM, "reader-questions", str(Q), str(SRC), str(BRIEF), str(OBL))
        else:
            call.run(ctx, RQM, "reader-questions", str(Q), str(SRC), str(BRIEF))
        if not _rq_lines_present(Q):
            print("read: reader-question output is empty or malformed; refusing to run a vacuous gate", file=sys.stderr)
            Q.unlink(missing_ok=True)
            raise SystemExit(2)
        deps.dep_record_required(ctx, "reader-questions", SRC, BRIEF,
                                 ctx.root / "prompts" / "reader-questions.md")
        print(f"reader questions drafted: {Q} (READ_REGEN=1 to redraft)")

    if not _rq_lines_present(Q):
        print("read: reader question set is empty or malformed; refusing to run a vacuous gate", file=sys.stderr)
        raise SystemExit(2)

    # A generated question must not demand a gloss the brief's MARK decision
    # waives ("no gloss"): the translation is forbidden to convey it, so the
    # question is unanswerable by design and would fail this gate at publish
    # (Ribemont 2026-12-21: a question demanded that "rue du Dome" be a street).
    # Drop such questions loudly before the probe runs; IDs renumber and the
    # probe stamp includes the questions file, so the probe answers them anew.
    rrc_w = checks.run_scores("drop-waived-questions", [str(Q), "--brief", str(BRIEF)])
    if rrc_w != 0:
        print("read: could not screen the reader questions against the brief's waived glosses",
              file=sys.stderr)
        raise SystemExit(rrc_w)
    if not _rq_lines_present(Q):
        print("read: every reader question demanded a waived gloss and was dropped; "
              "refusing to run a vacuous gate", file=sys.stderr)
        raise SystemExit(2)

    ANS = qa_dir / "reader-answers.md"
    # Publish re-runs the reader gate on every attempt (e.g. after human
    # approval of shadow dispositions). The probe is a model call whose answer
    # is a function of the target, the questions and the probe model; reuse it
    # when all of those are unchanged instead of buying the same prose twice.
    probe_stamp = ctx.t / ".deps" / "reader-probe.json"
    probe_inputs = [TARGET, str(Q), str(ctx.root / "prompts" / "reader-probe.md")]
    reuse_answers = False
    if (ANS.is_file() and probe_stamp.is_file()
            and os.environ.get("READ_PROBE_REGEN", "0") != "1"
            and not deps.dep_stale(ctx, "reader-probe", *probe_inputs, str(ANS))):
        _, rc = _quiet("check-ids", [str(ANS), f"reader:{Q}"])
        reuse_answers = (rc == 0)
    if reuse_answers:
        print(f"read: reusing reader answers for the unchanged target and questions ({ANS})")
    else:
        ANS.unlink(missing_ok=True)
        RTRY = 0
        while True:
            try:
                call.run(ctx, RPROBE, "reader-probe", str(ANS), TARGET, str(Q))
            except SystemExit:
                raise SystemExit(1)
            _quiet("split-embedded", [str(ANS), r"RQ[0-9]+\|"])
            _, rc = _quiet("check-ids", [str(ANS), f"reader:{Q}"])
            if rc == 0:
                break
            RTRY += 1
            if RTRY >= 2:
                print("read: reader-probe output does not name every question (two attempts)", file=sys.stderr)
                raise SystemExit(1)
            print("read: reader-probe output incomplete; asking once more", file=sys.stderr)
            ANS.unlink(missing_ok=True)
        deps.dep_record_required(ctx, "reader-probe", *probe_inputs, str(ANS))

    gap_args = [str(Q), str(ANS), str(qa_dir / "reader-gaps.md")]
    if READ_GATE == 1:
        gap_args.append("--gate")
    RG = checks.run_scores("reader-gaps", gap_args)
    if RG == 3:
        # reader-gaps exits 3 both when the question set cannot be parsed at
        # all (a setup failure - the gate must never pass vacuously) and when
        # a question is left unanswered (a coverage failure). Split the two
        # before they collapse into one "did not find every source fact".
        scores = checks.load_scores()
        parsed = {}
        try:
            parsed = scores.parse_reader_questions(str(Q))
        except Exception:
            parsed = {}
        if not parsed:
            print("read: reader question set is empty or malformed; refusing to run the gate", file=sys.stderr)
            raise SystemExit(2)
        print("read: GATE FAILED - the target does not tell the reader a source fact", file=sys.stderr)
        raise SystemExit(3)
    elif RG != 0:
        print("read: WARNING - could not score the probe (malformed questions or answers)", file=sys.stderr)
        raise SystemExit(1)

    if READ_GATE == 1:
        print(f"reader-gap report in {qa_dir / 'reader-gaps.md'} (GATE passed)")
    else:
        print(f"reader-gap report in {qa_dir / 'reader-gaps.md'} (advisory; feeds critique/polish)")
    return 0


@register("idiom-check")
def idiom_check(ctx, args):
    ALIAS = args[0] if args else ""
    if not ALIAS:
        print(f"idiom-check needs the alias: literary-translation {ctx.textslug} idiom-check <alias>")
        raise SystemExit(1)
    CAND = ctx.t / "05_pass2" / f"{ALIAS}.md"
    if not CAND.is_file():
        print(f"missing {CAND}")
        raise SystemExit(1)
    CRIT = ctx.t / "07_fixes" / "critique.md"
    if not CRIT.is_file():
        print(f"missing {CRIT} - run critique first")
        raise SystemExit(1)

    idiom_dir = ctx.t / "07_fixes" / "_idiom"
    idiom_dir.mkdir(parents=True, exist_ok=True)
    CD = idiom_dir / "candidates.md"

    rc = checks.run_scores("idiom-candidates", [str(CRIT), str(CD)])
    if rc != 0:
        raise SystemExit(rc)

    cd_text = CD.read_text(encoding="utf-8", errors="replace") if CD.is_file() else ""
    if not any(line.startswith("IDIOM") for line in cd_text.splitlines()):
        print("idiom-check: no idiomaticity entries in the critique; nothing to check")
        return 0

    model = ctx.roster.idiom_model or ctx.roster.probe_model
    verdicts = idiom_dir / "verdicts.md"
    call.run(ctx, model, "idiom-check", str(verdicts), str(CAND), str(CD))

    rc = checks.run_scores("idiom-report", [str(verdicts), str(CD), str(ctx.t / "07_fixes" / "idiom-check.md")])
    if rc != 0:
        print("idiom-check: WARNING - could not parse the judge output", file=sys.stderr)
        raise SystemExit(1)

    print(f"idiom-check report in {ctx.t / '07_fixes' / 'idiom-check.md'} (advisory)")
    return 0


@register("factqa")
def factqa(ctx, args):
    """Legacy standalone fact-QA chain.

    Port of the shell's `factqa` block (bin/pipeline.sh): questions the SOURCE
    (not a candidate), gets answers-source + answers-source2 from two models,
    runs the agreement check -> unverified -> factqa-share-check, then answers
    the backtranslated text with the same question list. Writes:
      06_qa/questions-source.md, answers-source.md, answers-source2.md,
      answers-source.agree.md, answers-source.unverified, answers-backtranslated.md
    """
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)

    if C := ctx.roster.family_conflicts(ctx.roster.factqa_model):
        if ctx.roster.single_mode:
            print(f"factqa: [SINGLE MODE] waived: FACTQA_MODEL '{ctx.roster.factqa_model}' is the same family as producer {C}", file=sys.stderr)
        else:
            print(f"factqa: FACTQA_MODEL '{ctx.roster.factqa_model}' is the same family as producer {C}; set FACTQA_MODEL to an independent model", file=sys.stderr)
            raise SystemExit(1)
    if helpers.factqa_agree_guard(ctx):
        raise SystemExit(1)

    tgt = args[0] if args else ""
    if tgt == "pass1":
        f = helpers.pass1_draft(ctx)
        if f is None:
            print(f"missing pass1 draft (no 04_pass1/draft-*.md found)")
            raise SystemExit(1)
        f = str(f)
    elif "candidate" in tgt or "draft-" in tgt:
        f = tgt
    else:
        print("factqa needs the target file as 3rd arg")
        raise SystemExit(1)
    if not Path(f).is_file():
        print(f"missing {f}")
        raise SystemExit(1)

    bt = t / "06_qa" / "backtranslation.md"
    if not bt.is_file():
        print("missing " + str(bt) + " - run backtranslate first")
        raise SystemExit(1)

    qsrc = t / "06_qa" / "questions-source.md"
    # FactQA_Q_MODEL defaults to FACTQA_MODEL (mirrors ${FACTQA_Q_MODEL:-$FACTQA_MODEL}).
    call.run(ctx, ctx.roster.factqa_q_model, "factqa-questions", str(qsrc), str(src),
             reasoning_effort=helpers.qa_reasoning_effort())
    if checks.run_scores("check-questions", [str(qsrc)]) != 0:
        print("factqa: question output malformed; nothing scored", file=sys.stderr)
        raise SystemExit(1)

    answers_source = t / "06_qa" / "answers-source.md"
    answers_source2 = t / "06_qa" / "answers-source2.md"
    agree_out = t / "06_qa" / "answers-source.agree.md"
    unverified = t / "06_qa" / "answers-source.unverified"
    answers_backtranslated = t / "06_qa" / "answers-backtranslated.md"

    rc_s1 = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(answers_source), "answer",
                                   str(qsrc), str(qsrc), str(src), reasoning_effort=helpers.qa_reasoning_effort())
    if rc_s1 != 0:
        print("factqa: source answers incomplete; nothing scored", file=sys.stderr)
        raise SystemExit(helpers.factqa_exit_code(rc_s1))
    rc_s2 = helpers.factqa_checked(ctx, ctx.roster.alt_model, "factqa-answer", str(answers_source2), "answer",
                                   str(qsrc), str(qsrc), str(src), reasoning_effort=helpers.qa_reasoning_effort())
    if rc_s2 != 0:
        print("factqa: second source answers incomplete; nothing scored", file=sys.stderr)
        raise SystemExit(helpers.factqa_exit_code(rc_s2))

    # An independent judge compares the two answer sets (paraphrase-aware); on failure
    # or nothing parseable, fall back to the token-overlap check.
    ok = helpers.model_call(ctx, ctx.roster.factqa_agree_model, "factqa-source-agree", str(agree_out),
                            str(answers_source), str(answers_source2), reasoning_effort=helpers.qa_reasoning_effort()) == 0
    if ok:
        ok = checks.run_scores("factqa-source-agree-filter", [str(agree_out), str(unverified),
                                                              "--answers", str(answers_source),
                                                              "--answers2", str(answers_source2)]) == 0
    if not ok:
        checks.run_scores("factqa-source-check", [str(answers_source), str(answers_source2), str(unverified)])

    if checks.run_scores("factqa-share-check", [str(answers_source), str(unverified)]) != 0:
        raise SystemExit(1)
    # The unverified list is the file the regression consumes, so the share chain
    # is stamped the same way factqa-all records it: a hand-edited answers-source
    # or a stale agreement model refuses downstream.
    deps.dep_record_required(ctx, "factqa-share", str(answers_source), str(answers_source2),
                             str(ctx.root / "prompts" / "factqa-source-agree.md"),
                             str(unverified))

    rc_bt = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(answers_backtranslated), "answer",
                                   str(qsrc), str(qsrc), str(bt), reasoning_effort=helpers.qa_reasoning_effort())
    if rc_bt != 0:
        print("factqa: backtranslated answers incomplete; nothing scored", file=sys.stderr)
        raise SystemExit(helpers.factqa_exit_code(rc_bt))

    print(f"fact-QA answers in {t}/06_qa/ - diff answers-source vs answers-backtranslated")
    return 0


@register("cost-report")
def cost_report(ctx, args):
    """Write 09_final/cost-report.md + .json from RUNLOG for this text.

    Reads only recorded call rows; makes no model calls. The JSON is the
    machine-readable companion (per-phase and per-invocation totals, token
    breakdown, repeated output paths).
    """
    from .. import runlog
    summary, md, js = runlog.write_report(ctx)
    print(f"cost report: {md} ({summary['calls']} calls, {summary['tokens']} tokens)")
    print(f"cost report json: {js}")
    return 0
