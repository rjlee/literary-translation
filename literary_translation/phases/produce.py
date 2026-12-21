"""Determinism-heavy phases: mutate, calib, polish-calib, factqa-all,
factqa-adjudicate, gate, pairs, fix-gate.

Port of the matching blocks in bin/pipeline.sh, line-by-line. Kept byte-for-byte
where observable: echo messages, stderr streams, exit codes, file writes,
dep_record/dep_clear_if_stale/dep_guard calls.
"""
from __future__ import annotations

import fnmatch
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

from .. import approvals, checks, deps, helpers, call, scores
from ._registry import register


# ---------------------------------------------------------------------------
# small local utilities (the shell keeps these inline; shared helpers do not
# cover them)
# ---------------------------------------------------------------------------

def _glob_paths(pattern):
    """Bash-glob expansion for a single-component pattern: the matching files
    (sorted). When nothing matches, return nothing — the literal pattern is NOT
    recorded as an input (a literal pattern is a glob expression, not a path, and
    hashing it records a null sha that passes dep-check forever)."""
    p = Path(pattern)
    try:
        matches = sorted(f for f in p.parent.glob(p.name) if f.is_file())
    except OSError:
        matches = []
    return [str(f) for f in matches]


def _fd_paths(t, pattern):
    """Bash-glob expansion for a single-component pattern under ctx.t: matching
    files (sorted), or nothing when nothing matches."""
    return _glob_paths(str(t / pattern))


def _silence_out(sub, argv):
    """`scores.py ... >/dev/null` — stdout silenced, stderr passes through."""
    old = sys.stdout
    sys.stdout = io.StringIO()
    try:
        return checks.run_scores(sub, argv)
    finally:
        sys.stdout = old


def _quiet_all(sub, argv):
    """`scores.py ... >/dev/null 2>&1` — both streams silenced."""
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        return checks.run_scores(sub, argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err


def _capture_out(sub, argv, silence_stderr=False):
    """`out="$(scores.py ...)"` — stdout captured, stderr passes through
    unless silenced. Returns the captured text (exit code ignored)."""
    old_out, old_err = sys.stdout, sys.stderr
    buf = io.StringIO()
    sys.stdout = buf
    if silence_stderr:
        sys.stderr = io.StringIO()
    try:
        checks.run_scores(sub, argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return buf.getvalue()


def _capture_out_rc(sub, argv, silence_stderr=False):
    """Capture stdout and return (rc, text) — used by polish-review in
    polish-calib (which must not abort on a non-zero rc)."""
    old_out, old_err = sys.stdout, sys.stderr
    buf = io.StringIO()
    sys.stdout = buf
    if silence_stderr:
        sys.stderr = io.StringIO()
    try:
        rc = checks.run_scores(sub, argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return rc, buf.getvalue()


def _count_sent(sent_path):
    try:
        with open(sent_path, encoding="utf-8") as fh:
            return sum(1 for line in fh if re.match(r"^S[0-9]+:", line))
    except Exception:
        return 0


def _has_section(path):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("## "):
                    return True
    except Exception:
        return False
    return False


def _count_sections(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return sum(1 for line in fh if line.startswith("## "))
    except Exception:
        return 0


def _has_v_section(path):
    """A line starting ## V in the voice flags (grep -q '^## V')."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("## V"):
                    return True
    except Exception:
        return False
    return False


def _quarantine_offpanel(dir_path, suffix, label, judges):
    """quarantine_offpanel <dir> <suffix> <label> — park verdicts whose judge
    is not on the panel that is running now (bash keeps them in .stale/)."""
    dir_path = Path(dir_path)
    names = " " + " ".join(judges) + " "
    n = 0
    for f in sorted(dir_path.glob(f"*--*{suffix}.md")):
        if not f.is_file():
            continue
        base = f.name
        marker = f"{suffix}.md"
        if base.endswith(marker):
            base = base[:-len(marker)]
        j = base.rsplit("--", 1)[-1]
        if f" {j} " in names:
            continue
        # The run marker lives in the file name (A--mm-r2.md) but is not part of
        # the judge's identity: rank's round-2 gate runs without a marker and would
        # otherwise read every run-2 verdict as a judge called "mm-r2" and park it.
        if re.search(r"-r[0-9]", j):
            idx = j.rfind("-r")
            if idx >= 0 and f" {j[:idx]} " in names:
                continue
        stale = dir_path / ".stale"
        stale.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(stale / f.name))
        n += 1
    if n:
        print(f"{label}: parked {n} verdict(s) from off-panel models in {dir_path}/.stale")


def _roster_quiet(ctx, name):
    """engine_roster <name> >/dev/null 2>&1 || true — swallow failures like the shell."""
    old = sys.stderr
    sys.stderr = io.StringIO()
    try:
        deps.engine_roster(ctx, name)
    except SystemExit:
        pass
    finally:
        sys.stderr = old



def _fail_out(msg, rc=1):
    """Echo to stdout and exit with rc (the shell's `echo ...; exit 1` guards)."""
    print(msg)
    raise SystemExit(rc)


# ---------------------------------------------------------------------------
# mutate (3127-3156)
# ---------------------------------------------------------------------------

@register("mutate")
def mutate(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    parent = args[0] if args else ""
    if not Path(parent).is_file():
        _fail_out("mutate needs a good candidate path as 3rd arg")
    brief = t / "02_brief" / "brief.md"
    qfile = t / "06_qa" / "questions-quality.md"
    glos = t / "03_glossary" / "binding.md"
    if not (brief.is_file() and qfile.is_file() and glos.is_file()):
        _fail_out("mutate needs the approved brief, questions and glossary (run qlist)")
    mut_dir = t / "06_qa" / "mutants"
    mut_dir.mkdir(parents=True, exist_ok=True)
    raw = mut_dir / "_raw.md"
    prompt = ctx.root / "prompts" / "mutate.md"
    # Resume, don't re-sample - the same reason `produce` resumes. A new sample
    # rewrites every m*.md, which is the input `calib` stamps against, so a
    # restart that re-ran mutate threw away every calibration verdict bought so
    # far. MUTANTS_MAX is deliberately excluded: a trimmed canary set is not the
    # full set the real rank needs, so that path always regenerates.
    stamp = t / ".deps" / "mutate.json"
    existing = sorted(f for f in mut_dir.glob("m*.md") if f.is_file())
    sampled = False
    # A gate repair during rank can change the candidate that was used as the
    # mutate parent. The mutant set and its calibration still describe the
    # parent copy in 06_qa/mutants/parent.md; re-sampling on the next run would
    # throw away ~600k tokens of calibration (measured on the Verne B run).
    # Reuse when the stamp names THIS parent path (even if its bytes changed)
    # and every other input is current; a different parent path or --force
    # still re-samples.
    parent_recorded = False
    if stamp.is_file():
        try:
            recorded = json.loads(stamp.read_text(encoding="utf-8"))
            parent_key = deps.dep_key(str(parent))
            parent_recorded = (isinstance(recorded, dict)
                               and any(isinstance(k, str) and deps.dep_key(k) == parent_key
                                       for k in recorded))
        except Exception:
            parent_recorded = False
    if ("--force" not in args
            and os.environ.get("MUTANTS_MAX") is None
            and stamp.is_file() and len(existing) >= 5
            and (mut_dir / "KEY.md").is_file() and (mut_dir / "parent.md").is_file()
            and parent_recorded
            and not deps.dep_stale(ctx, "mutate", str(src), str(brief),
                                   str(qfile), str(glos), str(prompt))):
        print("mutate: the mutant set is current against the source, parent, brief, "
              "questions and glossary - skipping the sampler (--force re-samples)")
        rc = 0
    else:
        sampled = True
        rc = helpers.model_call(ctx, ctx.roster.utility, "mutate", str(raw),
                                str(src), str(parent), str(brief), str(qfile), str(glos))
    if rc:
        raise SystemExit(rc)
    if sampled:
        # MUTANTS_MAX trims the set for a cheap canary; the pre-rank mutate on the
        # final candidate keeps the full set. The prompt still asks for 8, so the
        # 5-8 validity check runs on what the model produced, not what is kept.
        maxarg = []
        mutants_max = os.environ.get("MUTANTS_MAX")
        if mutants_max:
            maxarg = ["--max", mutants_max]
        rc = checks.run_scores("split-mutants", [str(raw), str(mut_dir), *maxarg])
        if rc:
            raise SystemExit(rc)
        shutil.copy(str(parent), str(mut_dir / "parent.md"))
        # The mutants just changed, so every calibration verdict describes prose
        # that no longer exists. Clear it here, where the rewrite happens: calib
        # can only invalidate verdicts against its own stamp, and an interrupted
        # calib has none yet - so a re-sample would adopt verdicts about the
        # previous mutant set. Same ownership rule as fix-gate and a rebuilt -F.
        for name in ("calib", "calib-align"):
            d = t / "05_pass2" / "_jury" / name
            if d.is_dir():
                for stale in d.glob("*.md"):
                    stale.unlink()
            (t / ".deps" / f"{name}.json").unlink(missing_ok=True)
        deps.dep_record_required(ctx, "mutate", str(src), str(parent), str(brief),
                                 str(qfile), str(glos), str(prompt),
                                 str(mut_dir / "KEY.md"),
                                 *_glob_paths(str(mut_dir / "m*.md")))
    kept = sum(1 for f in mut_dir.glob("m*.md") if f.is_file())
    print(f"mutants in {mut_dir}/ ({kept} of the generated set, KEY.md cut to match) - KEY.md stays for the operator to eyeball")
    # Auto-chain calibration: judges run on parent + mutants and must catch every
    # mutant. KEY.md is still on disk if the operator wants to eyeball what was planted.
    if qfile.is_file():
        from . import run_nested
        rc = run_nested(ctx, "calib", [])
        if rc:
            raise SystemExit(rc)
    else:
        print("note: no questions-quality.md yet - run qlist, then calib")
    return 0


# ---------------------------------------------------------------------------
# calib (3157-3232)
# ---------------------------------------------------------------------------

@register("calib")
def calib(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    qfile = t / "06_qa" / "questions-quality.md"
    mut = t / "06_qa" / "mutants"
    if ctx.roster.single_mode:
        # Calibration verdicts are plumbing evidence here, never a certification:
        # the one voice that writes and reads them cannot certify a panel.
        print("calibration: not a certification (single-model mode) - mechanical check only")
    if not qfile.is_file():
        _fail_out(f"missing {qfile} - run qlist first")
    helpers.qg_count_or_exit(ctx, str(qfile))
    if not (mut / "KEY.md").is_file():
        _fail_out(f"missing {mut}/KEY.md - run mutate first")
    cal_dir = t / "05_pass2" / "_jury" / "calib"
    _quarantine_offpanel(cal_dir, "", "calib", ctx.roster.judges)
    # The coverage verdicts are keyed by S-numbers; generate the sentence file
    # before the stale check so a changed numbering clears the old coverage.
    sent = t / "06_qa" / "source-sentences.md"
    if not sent.is_file():
        rc = _silence_out("number-sentences", [str(src), str(sent)])
        if rc:
            raise SystemExit(rc)
    # Verdicts judged against different mutants/questions/glossary are never reused.
    deps.dep_clear_if_stale(
        ctx, "calib", str(cal_dir),
        str(qfile), str(brief), str(glos),
        str(ctx.root / "prompts" / "judge-fidelity.md"), str(src),
        str(mut / "parent.md"), *_glob_paths(str(mut / "m*.md")), str(mut / "KEY.md"),
        *_glob_paths(str(cal_dir / "*.md")))
    cal_align = t / "05_pass2" / "_jury" / "calib-align"
    deps.dep_clear_if_stale(
        ctx, "calib-align", str(cal_align),
        str(glos), str(ctx.root / "prompts" / "align.md"), str(brief), str(src), str(sent),
        str(mut / "parent.md"), *_glob_paths(str(mut / "m*.md")), str(mut / "KEY.md"),
        *_glob_paths(str(cal_align / "*.md")))
    cal_dir.mkdir(parents=True, exist_ok=True)
    parent_md = mut / "parent.md"
    mutant_files = sorted(f for f in mut.glob("m*.md") if f.is_file())
    for f in [parent_md, *mutant_files]:
        if not f.is_file():
            continue
        b = f.name[:-3]
        for j in ctx.roster.judges:
            out = cal_dir / f"{b}--{j}.md"
            if out.is_file() and helpers.fidelity_cache_ok(ctx, str(out), str(qfile)):
                continue
            if out.is_file():
                print(f"calib: cached verdict {out} is incomplete or malformed - re-judging", file=sys.stderr)
                out.unlink()
            # Calibration is the planted-fault sensitivity gate: full thinking.
            helpers.judge_fidelity_checked(ctx, j, str(out), str(f), str(src), str(qfile), str(brief), str(glos),
                                           reasoning_effort=False)
    # Coverage check on the same mutants: proves the align step catches the
    # planted omission/substitution, and lets coverage rescue a gate miss.
    cal_align.mkdir(parents=True, exist_ok=True)
    for f in [parent_md, *mutant_files]:
        if not f.is_file():
            continue
        b = f.name[:-3]
        # Coverage is the rescue path for a fault the gate misses. For a mutant the
        # gate already failed, judging every source sentence just re-confirms a
        # recorded failure: on a small fixture run that was 24 of 59 calls.
        if b != "parent" and _quiet_all("calib-gate-failed", [str(qfile), str(cal_dir), b]) == 0:
            continue
        n_sent = _count_sent(sent)
        for j in ctx.roster.judges:
            out = cal_align / f"{b}--{j}.md"
            if out.is_file() and helpers.align_cache_ok(ctx, str(out), str(sent)):
                continue
            if out.is_file():
                print(f"calib-align: cached verdict {out} is incomplete or malformed - re-judging", file=sys.stderr)
                out.unlink()
            # Calibration coverage is the same sensitivity gate: full thinking.
            helpers.judge_verdict(ctx, j, "align", str(out), helpers.RX_ALIGN, n_sent,
                                  str(sent), str(f), str(glos), str(brief),
                                  verdict_ids=f"sentence:{sent}",
                                  reasoning_effort=False)
    # Record the inputs BEFORE the pass/fail check. A failing calib must still leave
    # a stamp, or its (partial) verdicts are never invalidated and a later run with
    # changed mutants/questions silently reuses them (the stale-verdict bug that made
    # a re-run report the previous mutant set's results).
    deps.dep_record_required(
        ctx, "calib", str(qfile), str(brief), str(glos),
        str(ctx.root / "prompts" / "judge-fidelity.md"), str(src),
        str(mut / "parent.md"), *_glob_paths(str(mut / "m*.md")), str(mut / "KEY.md"),
        *_glob_paths(str(cal_dir / "*.md")))
    deps.dep_record_required(
        ctx, "calib-align", str(glos), str(ctx.root / "prompts" / "align.md"), str(brief), str(src), str(sent),
        str(mut / "parent.md"), *_glob_paths(str(mut / "m*.md")), str(mut / "KEY.md"),
        *_glob_paths(str(cal_align / "*.md")))
    if ctx.roster.single_mode:
        # Do not print or return a certification; the verdicts exist as evidence.
        return 0
    rc = checks.run_scores("calib", [str(qfile), str(cal_dir), str(mut / "KEY.md"), str(cal_align),
                                     "--binding", str(glos), "--cand", str(mut)])
    return rc


# ---------------------------------------------------------------------------
# polish-calib (3233-3279)
# ---------------------------------------------------------------------------

@register("polish-calib")
def polish_calib(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    mut = t / "06_qa" / "polish-mutants"
    base = mut / "base.txt"
    if not (mut / "KEY.md").is_file():
        _fail_out(f"missing {mut}/KEY.md - add a polish-mutant set")
    if not base.is_file():
        _fail_out(f"missing {base} (the unpolished base text)")
    cd = t / "05_pass2" / "_jury" / "polish-calib"
    chd = t / "07_fixes" / "_polish-calib"
    cd.mkdir(parents=True, exist_ok=True)
    chd.mkdir(parents=True, exist_ok=True)
    rc_total = 0
    key_md = mut / "KEY.md"
    for f in [mut / "parent.md", *sorted(f for f in mut.glob("m*.md") if f.is_file())]:
        if not f.is_file():
            continue
        n_name = f.name[:-3]
        ch = chd / f"{n_name}.changes.md"
        rc = _silence_out("changed-spans", [str(base), str(f), str(ch)])
        if rc:
            raise SystemExit(rc)
        for j in ctx.roster.judges:
            out = cd / f"{n_name}--{j}.md"
            if out.is_file():
                continue
            n_changes = sum(1 for line in ch.read_text(encoding="utf-8").splitlines()
                           if re.match(r"^C[0-9]+", line))
            helpers.judge_verdict(ctx, j, "polish-review", str(out), helpers.RX_REVIEW, n_changes,
                                  str(src), str(base), str(f), str(ch), str(brief),
                                  verdict_ids=f"change:{ch}",
                                  reasoning_effort=helpers.qa_reasoning_effort())
        rc, outtxt = _capture_out_rc("polish-review", ["--changes", str(ch), "--dir", str(cd), "--alias", n_name])
        (t / "07_fixes" / "_hot" / f"{n_name}.review-flags.md").unlink(missing_ok=True)
        st = None
        for line in outtxt.splitlines():
            hits = re.findall(r"change-review: (PASS|CONTESTED|FAIL)", line)
            if hits:
                st = hits[-1]
                break
        if n_name == "parent":
            # the clean parent must PASS (a lone dissent on it is still a false positive)
            if rc == 0:
                print(f"  parent: {st or '?'}  ok")
            else:
                print(f"  parent: {st or '?'}  FALSE POSITIVE")
                rc_total = 1
        else:
            # a planted fault must be flagged, by majority (FAIL) or lone dissent (CONTESTED)
            if rc != 0:
                matched = []
                try:
                    # `grep -E "^$N[|]" KEY.md | cut -d'|' -f2-` — one line per
                    # field, not a pipe-joined blob (the shell prints them as-is).
                    for line in key_md.read_text(encoding="utf-8").splitlines():
                        if re.match(rf"^{re.escape(n_name)}\|", line):
                            matched.extend(line.split("|")[1:])
                    key_text = "\n".join(matched)
                except Exception:
                    key_text = ""
                print(f"  {n_name}: {st or '?'}  caught | {key_text}")
            else:
                print(f"  {n_name}: {st or '?'}  MISSED")
                rc_total = 1
    if rc_total == 0:
        print("POLISH CALIB PASS: change review catches every planted addition/overcorrection and passes the clean parent")
    else:
        print("POLISH CALIB FAIL: the change review is not trusted")
    return rc_total


# ---------------------------------------------------------------------------
# factqa-all (3280-3433)
# ---------------------------------------------------------------------------

@register("factqa-all")
def factqa_all(ctx, args):
    t = ctx.t
    # --shared-only builds just the chain every consumer needs (questions, the
    # two source-answer passes, the agreement filter and its stamps) and skips
    # the per-candidate chains. polish --recheck only consumes the shared chain
    # plus the polished candidate's own files (which polish_regression builds),
    # so a re-verification of an already-picked text does not need the pool.
    shared_only = "--shared-only" in args
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    fq = t / "06_qa" / "factqa"
    brief = t / "02_brief" / "brief.md"
    c = ctx.roster.family_conflicts(ctx.roster.factqa_model)
    if c:
        if ctx.roster.single_mode:
            print(f"factqa: [SINGLE MODE] waived: FACTQA_MODEL '{ctx.roster.factqa_model}' is the same family as producer {c}", file=sys.stderr)
        else:
            print(f"factqa: FACTQA_MODEL '{ctx.roster.factqa_model}' is the same family as producer {c}; set FACTQA_MODEL to an independent model", file=sys.stderr)
            raise SystemExit(1)
    if helpers.factqa_agree_guard(ctx):
        raise SystemExit(1)
    # Never reuse a fact-QA chain whose inputs have changed. The shared chain
    # (questions, source answers, agreement filter) hangs off the source, the
    # brief, the fact-QA prompts and the roster; a candidate's own chain hangs
    # off that candidate's text. Clearing the whole directory on any candidate
    # change re-bought the shared source chain and every untouched candidate's
    # chain on each gate repair (a measured waste in the Verne run), while the
    # per-candidate inputs are tracked separately below and the adjudication
    # verdicts by factqa-adjudicate. The fact-QA evidence files under
    # 06_qa/factqa are OUTPUTS of this phase. If they are listed as inputs, every
    # run that creates one makes the next run look stale and the chain clears
    # itself in a loop. Their integrity is covered by pick/verify, which stamp
    # the evidence they actually consume.
    if deps.dep_stale(
        ctx, "factqa", str(src), str(brief),
        str(ctx.root / "prompts" / "factqa-questions.md"),
        str(ctx.root / "prompts" / "factqa-answer.md"),
        str(ctx.root / "prompts" / "factqa-compare.md"),
        str(ctx.root / "prompts" / "backtranslate.md"),
        str(ctx.root / "prompts" / "factqa-source-agree.md")):
        print(f"guard: fact-QA inputs changed - clearing {fq} and the adjudication verdicts", file=sys.stderr)
        shutil.rmtree(str(fq), ignore_errors=True)
        shutil.rmtree(str(t / "05_pass2" / "_jury" / "factqa"), ignore_errors=True)
        # Per-candidate stamps belong to the shared chain they were built on.
        for st in (t / ".deps").glob("factqa-cand-*.json"):
            st.unlink(missing_ok=True)
    fq.mkdir(parents=True, exist_ok=True)
    # QA evidence calls: pinned to the documented effort when the knob is set
    qa = helpers.qa_reasoning_effort()
    fq_q_model = ctx.roster.factqa_q_model or ctx.roster.factqa_model
    q_path = fq / "questions.md"
    ans1 = fq / "answers-source.md"
    ans2 = fq / "answers-source2.md"
    agree_agree = fq / "answers-source.agree.md"
    unverified = fq / "answers-source.unverified"
    # A malformed question list wedges every later run: the answer and compare
    # validators demand the exact ID set that the bad list implies, so the chain can
    # never complete. Generate until the list numbers 1..N once, then keep it.
    if q_path.is_file() and _quiet_all("check-questions", [str(q_path)]) != 0:
        print("factqa-all: cached question list is malformed - regenerating", file=sys.stderr)
        q_path.unlink(missing_ok=True)
        ans1.unlink(missing_ok=True)
        ans2.unlink(missing_ok=True)
        agree_agree.unlink(missing_ok=True)
        unverified.unlink(missing_ok=True)
        for pat in ("*.ans.md", "*.ans2.md", "*.cmp.md", "*.cmp2.md", "*.adj.md"):
            for f in fq.glob(pat):
                f.unlink(missing_ok=True)
    if not q_path.is_file():
        for try_ in (1, 2, 3):
            helpers.model_call(ctx, fq_q_model, "factqa-questions", str(q_path), str(src), str(brief),
                               reasoning_effort=qa, purpose="retry" if try_ > 1 else None)
            if q_path.is_file() and _quiet_all("check-questions", [str(q_path)]) == 0:
                break
            print(f"factqa-all: question output malformed (attempt {try_}); re-asking", file=sys.stderr)
            q_path.unlink(missing_ok=True)
        if not q_path.is_file():
            print("factqa-all: could not obtain a valid question list; nothing scored", file=sys.stderr)
            raise SystemExit(1)
    # Source answers are a separate cache entry: questions may exist while the
    # answers were deleted, and the old combined condition never regenerated them.
    if ans1.is_file() and not helpers.factqa_cache_ok(ctx, str(ans1), "answer", str(q_path)):
        print("factqa-all: cached source answers are incomplete - regenerating", file=sys.stderr)
        ans1.unlink(missing_ok=True)
        unverified.unlink(missing_ok=True)
    if not ans1.is_file():
        rc = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(ans1), "answer",
                                     str(q_path), str(q_path), str(src), reasoning_effort=qa)
        if rc:
            print("factqa-all: source answers incomplete; nothing scored", file=sys.stderr)
            raise SystemExit(helpers.factqa_exit_code(rc))
    # Second, independent source-answer pass from a different model family. Where the
    # two runs disagree the source answer is not trustworthy, so a candidate DIFF on
    # that question is excluded from the misses (the Q14/Q64 class: a wrong source
    # answer - "no tribe named" when the French says « chef sioux » - failed correct
    # translations and blocked the gate).
    if ans2.is_file() and not helpers.factqa_cache_ok(ctx, str(ans2), "answer", str(q_path)):
        print("factqa-all: cached second source answers are incomplete - regenerating", file=sys.stderr)
        ans2.unlink(missing_ok=True)
        unverified.unlink(missing_ok=True)
    if not ans2.is_file():
        rc = helpers.factqa_checked(ctx, ctx.roster.alt_model, "factqa-answer", str(ans2), "answer",
                                     str(q_path), str(q_path), str(src), reasoning_effort=qa)
        if rc:
            print("factqa-all: second source answers incomplete; nothing scored", file=sys.stderr)
            raise SystemExit(helpers.factqa_exit_code(rc))
    # Agreement check: an independent judge compares the two answer sets
    # (paraphrase-aware); fall back to the token-overlap heuristic if the call fails
    # or returns nothing. The judge is not the model that authored either answer set.
    agree_inputs = (str(ans1), str(ans2), str(ctx.root / "prompts" / "factqa-source-agree.md"))
    agree_stamp = t / ".deps" / "factqa-agree.json"
    agree_current = (agree_agree.is_file() and unverified.is_file()
                     and agree_stamp.is_file()
                     and not deps.dep_stale(ctx, "factqa-agree", *agree_inputs))
    if not agree_current:
        ok = helpers.model_call(ctx, ctx.roster.factqa_agree_model, "factqa-source-agree", str(agree_agree),
                                str(ans1), str(ans2), reasoning_effort=qa) == 0
        if ok:
            ok = checks.run_scores("factqa-source-agree-filter", [str(agree_agree), str(unverified),
                                                                  "--answers", str(ans1),
                                                                  "--answers2", str(ans2)]) == 0
        if not ok:
            checks.run_scores("factqa-source-check", [str(ans1), str(ans2), str(unverified)])
        deps.dep_record_required(ctx, "factqa-agree", *agree_inputs)
    # The unverified list depends on the two answer runs AND on whichever judge
    # filtered it. Stamping it separately means a judge swap costs one call here,
    # not a rebuild of every candidate's answers. The unverified list is the
    # file the regression consumes, so it is stamped too.
    if checks.run_scores("factqa-share-check", [str(ans1), str(unverified)]):
        raise SystemExit(1)
    deps.dep_record_required(ctx, "factqa-share", str(ans1), str(ans2),
                            str(ctx.root / "prompts" / "factqa-source-agree.md"),
                            str(unverified))
    if shared_only:
        candidates = []
        print("factqa-all: --shared-only - building the shared chain only (no per-candidate chains)", file=sys.stderr)
    else:
        # A zero-shot baseline can never be selected (pick refuses it as a
        # leader), so a full fact-QA chain for it is evidence nobody consumes.
        # rank sets SKIP_BASELINES; the gate already honours the same flag.
        candidates = helpers.factqa_candidates(t)
    shared_stamped = (t / ".deps" / "factqa.json").is_file()
    for f in candidates:
        a = f.name[:-3]
        cst_name = f"factqa-cand-{a}"
        cst = t / ".deps" / f"{cst_name}.json"
        # A candidate's backtranslation, answers and comparisons describe THAT
        # candidate text. When its text changes (a gate repair), clear only its
        # chain and leave the shared source chain and untouched candidates alone.
        # A missing per-candidate stamp on a legacy/unstamped chain stays
        # fail-open, matching the shared chain's own old-run policy.
        if ((shared_stamped and not cst.is_file())
                or deps.dep_stale(ctx, cst_name, str(f), str(q_path), str(ans1))):
            had = any(True for _ in fq.glob(f"{a}.*.md")) or bool(
                list((t / "05_pass2" / "_jury" / "factqa").glob(f"{a}--*.md")))
            if had:
                print(f"factqa-all: inputs changed for {a} - clearing its chain", file=sys.stderr)
            for stale in fq.glob(f"{a}.*.md"):
                stale.unlink(missing_ok=True)
            for stale in (t / "05_pass2" / "_jury" / "factqa").glob(f"{a}--*.md"):
                stale.unlink(missing_ok=True)
        bt = fq / f"{a}.bt.md"
        if not (bt.is_file() and bt.stat().st_size > 0):
            rc = helpers.model_call(ctx, ctx.roster.factqa_model, "backtranslate", str(bt), str(f), reasoning_effort=qa)
            if rc:
                raise SystemExit(1)
        ans_f = fq / f"{a}.ans.md"
        cmp_f = fq / f"{a}.cmp.md"
        ans2_f = fq / f"{a}.ans2.md"
        cmp2_f = fq / f"{a}.cmp2.md"
        if ans_f.is_file() and not helpers.factqa_cache_ok(ctx, str(ans_f), "answer", str(q_path)):
            print(f"factqa-all: cached {a} answers are incomplete - regenerating", file=sys.stderr)
            ans_f.unlink(missing_ok=True)
            cmp_f.unlink(missing_ok=True)
            ans2_f.unlink(missing_ok=True)
            cmp2_f.unlink(missing_ok=True)
        if not ans_f.is_file():
            rc = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(ans_f), "answer",
                                         str(q_path), str(q_path), str(bt), reasoning_effort=qa)
            if rc:
                print(f"factqa-all: {a} answers incomplete; nothing scored", file=sys.stderr)
                raise SystemExit(helpers.factqa_exit_code(rc))
        if cmp_f.is_file() and not helpers.factqa_cache_ok(ctx, str(cmp_f), "compare", str(q_path)):
            print(f"factqa-all: cached {a} comparison is incomplete - regenerating", file=sys.stderr)
            cmp_f.unlink(missing_ok=True)
            cmp2_f.unlink(missing_ok=True)
        if not cmp_f.is_file():
            rc = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-compare", str(cmp_f), "compare",
                                         str(q_path), str(ans1), str(ans_f), reasoning_effort=qa)
            if rc:
                print(f"factqa-all: {a} comparison incomplete; nothing scored", file=sys.stderr)
                raise SystemExit(helpers.factqa_exit_code(rc))
        if "|DIFF|" in cmp_f.read_text(encoding="utf-8"):
            # Only the questions the first comparison marked DIFF need a second
            # reading. Re-answering and re-comparing the whole sheet buys the
            # same verdict for every SAME line already settled by run one.
            # An unparseable DIFF marker falls back to the full chain.
            recheck_ids = helpers.factqa_recheck_ids(cmp_f)

            def _recheck_ok(path, kind):
                return helpers.factqa_recheck_cached(ctx, str(path), kind, q_path, recheck_ids)

            if ans2_f.is_file() and not _recheck_ok(ans2_f, "answer"):
                print(f"factqa-all: cached {a} recheck answers are incomplete - regenerating", file=sys.stderr)
                ans2_f.unlink(missing_ok=True)
                cmp2_f.unlink(missing_ok=True)
            if not ans2_f.is_file():
                rc = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(ans2_f), "answer",
                                             str(q_path), str(q_path), str(bt), reasoning_effort=qa,
                                             ids=recheck_ids)
                if rc:
                    print(f"factqa-all: {a} recheck answers incomplete; nothing scored", file=sys.stderr)
                    raise SystemExit(helpers.factqa_exit_code(rc))
            if cmp2_f.is_file() and not _recheck_ok(cmp2_f, "compare"):
                print(f"factqa-all: cached {a} recheck comparison is incomplete - regenerating", file=sys.stderr)
                cmp2_f.unlink(missing_ok=True)
            if not cmp2_f.is_file():
                rc = helpers.factqa_checked(ctx, ctx.roster.factqa_model, "factqa-compare", str(cmp2_f), "compare",
                                             str(q_path), str(ans1), str(ans2_f), reasoning_effort=qa,
                                             ids=recheck_ids)
                if rc:
                    print(f"factqa-all: {a} recheck comparison incomplete; nothing scored", file=sys.stderr)
                    raise SystemExit(helpers.factqa_exit_code(rc))
        deps.dep_record_required(ctx, cst_name, str(f), str(q_path), str(ans1))
    print(f"fact-QA in {fq}/ (a question counts as a miss only if DIFF in both runs)")
    fqev = helpers.factqa_evidence(ctx, *candidates)
    # Shared-input stamp only: candidate changes are tracked per candidate above
    # and adjudication by factqa-adjudicate, matching helpers.factqa_guard.
    deps.dep_record_required(
        ctx, "factqa", str(src), str(brief),
        str(ctx.root / "prompts" / "factqa-questions.md"),
        str(ctx.root / "prompts" / "factqa-answer.md"),
        str(ctx.root / "prompts" / "factqa-compare.md"),
        str(ctx.root / "prompts" / "backtranslate.md"),
        str(ctx.root / "prompts" / "factqa-source-agree.md"))
    # Consumers (pick/verify) additionally need the evidence itself stamped, so a
    # hand-edited comparison is refused. That is a separate stamp from the one used
    # to decide whether the chain predates its inputs.
    #
    # --shared-only must NOT write this stamp: its evidence list is empty, and a
    # stamp that claims exactly the input set pick expects would let pick believe
    # the pool had been checked. Leaving it absent means pick either refuses
    # (verdicts exist but carry no stamp) or, on a text with no pool verdicts,
    # falls back to the pre-existing fail-open path - never a false "clean".
    if shared_only:
        return 0
    fqev = helpers.factqa_evidence(ctx, *candidates)
    deps.dep_record_required(
        ctx, "factqa-evidence", str(src), str(brief),
        str(ctx.root / "prompts" / "factqa-questions.md"),
        str(ctx.root / "prompts" / "factqa-answer.md"),
        str(ctx.root / "prompts" / "factqa-compare.md"),
        str(ctx.root / "prompts" / "backtranslate.md"),
        str(ctx.root / "prompts" / "factqa-source-agree.md"),
        *[str(f) for f in candidates], *fqev)
    return 0


# ---------------------------------------------------------------------------
# factqa-adjudicate (3434-3494)
# ---------------------------------------------------------------------------

@register("factqa-adjudicate")
def factqa_adjudicate(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    ad = t / "05_pass2" / "_jury" / "factqa"
    run = args[0] if args else "1"
    targets = args[1:] if len(args) >= 2 else []
    suf = "" if run == "1" else f"-r{run}"
    # Adjudication verdicts are judge-fidelity verdicts: clear them when the judge
    # prompt, brief or glossary changes (a judge-prompt fix must not reuse old
    # verdicts). Per-alias question/candidate changes clear only that alias's
    # verdicts below, so repairing one candidate does not re-buy the whole panel.
    # Run 2 must not clear - it adds a second sample on top of the first.
    if run == "1" and deps.dep_stale(
            ctx, "factqa-adj",
            str(ctx.root / "prompts" / "judge-fidelity.md"), str(brief), str(glos)):
        print(f"guard: inputs changed since the factqa-adj verdicts were judged - clearing {ad}", file=sys.stderr)
        shutil.rmtree(str(ad), ignore_errors=True)
        for st in (t / ".deps").glob("factqa-adj-*.json"):
            st.unlink(missing_ok=True)
    ad.mkdir(parents=True, exist_ok=True)
    qfile = t / "06_qa" / "questions-quality.md"
    n = 0
    for q in sorted(t.glob("06_qa/factqa/*.adj.md")):
        if not q.is_file():
            continue
        a = q.name[:-len(".adj.md")]
        if targets and a not in targets:
            continue
        cand_f = t / "05_pass2" / f"{a}.md"
        ast_name = f"factqa-adj-{a}"
        ast = t / ".deps" / f"{ast_name}.json"
        # Missing per-alias stamp: fail-open for legacy/unstamped verdicts;
        # a stamp that no longer matches the candidate or its question file
        # invalidates only this alias.
        if run == "1" and ast.is_file() and deps.dep_stale(ctx, ast_name, str(cand_f), str(q)):
            had = bool(list(ad.glob(f"{a}--*.md")))
            if had:
                print(f"factqa-adjudicate: inputs changed for {a} - clearing its verdicts", file=sys.stderr)
            for stale in ad.glob(f"{a}--*.md"):
                stale.unlink(missing_ok=True)
        # A gate-FAIL alias is out of the pool: pick cannot select it, so adjudicating
        # its fact-QA questions cannot change any decision.
        if run == "1" and cand_f.is_file():
            status_out = _capture_out("gate-status",
                                       [str(t / "05_pass2" / "_jury" / "gate"), str(qfile), a],
                                       silence_stderr=True)
            if status_out.strip().endswith(" FAIL"):
                print(f"adjudicate: {a} already failed the gate - skipped")
                continue
        for j in ctx.roster.judges:
            out = ad / f"{a}--{j}{suf}.md"
            if out.is_file() and helpers.fidelity_cache_ok(ctx, str(out), str(q)):
                continue
            if out.is_file():
                print(f"factqa-adjudicate: cached verdict {out} is incomplete or malformed - re-judging", file=sys.stderr)
                out.unlink()
            helpers.judge_fidelity_checked(ctx, j, str(out), str(cand_f), str(q), str(q), str(brief), str(glos),
                                          reasoning_effort=helpers.qa_reasoning_effort())
            n += 1
        if run == "1":
            deps.dep_record_required(ctx, ast_name, str(cand_f), str(q))
    print(f"adjudicated {n} verdicts in {ad}/ (run pick to see them)")
    if run == "1":
        deps.dep_record_required(
            ctx, "factqa-adj",
            str(ctx.root / "prompts" / "judge-fidelity.md"), str(brief), str(glos))
    # Adjudication adds verdict files under _jury/factqa; refresh the evidence stamp
    # so pick does not see its own new evidence as unstamped.
    candidates = helpers.factqa_candidates(t)
    fqev = helpers.factqa_evidence(ctx, *candidates)
    deps.dep_record_required(
        ctx, "factqa-evidence", str(src), str(brief),
        str(ctx.root / "prompts" / "factqa-questions.md"),
        str(ctx.root / "prompts" / "factqa-answer.md"),
        str(ctx.root / "prompts" / "factqa-compare.md"),
        str(ctx.root / "prompts" / "backtranslate.md"),
        str(ctx.root / "prompts" / "factqa-source-agree.md"),
        *[str(f) for f in candidates], *fqev)
    return 0


# ---------------------------------------------------------------------------
# gate (3495-3634)
# ---------------------------------------------------------------------------

@register("gate")
def gate(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        _fail_out(f"missing {qfile} - run qlist first")
    helpers.qg_count_or_exit(ctx, str(qfile))
    run = args[0] if args else "1"
    targets = args[1:] if len(args) >= 2 else []
    suf = "" if run == "1" else f"-r{run}"
    gate_dir = t / "05_pass2" / "_jury" / "gate"
    _quarantine_offpanel(gate_dir, suf, "gate", ctx.roster.judges)
    # Never reuse verdicts that were judged against inputs which have since changed.
    # Freshness is per candidate (see gate_judge_one). Nothing is cleared wholesale:
    # a new or repaired candidate must not invalidate verdicts about other texts.
    gate_dir.mkdir(parents=True, exist_ok=True)
    # The roster is an input of every verdict, so it must exist before a sidecar is
    # compared against it; otherwise every alias looks stale on a fresh checkout.
    _roster_quiet(ctx, "gate")
    if deps.dep_stale(ctx, "gate", str(qfile), str(brief), str(glos),
                      str(ctx.root / "prompts" / "judge-fidelity.md"), str(src)):
        for old in sorted(gate_dir.glob("*.md")):
            if not old.is_file():
                continue
            # Run-2 verdicts carry a "-r2" suffix; the per-candidate record is
            # suffixed the same way ("<alias>-r2.json"). Derive the candidate
            # and suffix from the filename so run-1 and run-2 verdicts are
            # validated against their own record.
            name = old.name[:-3]  # drop .md
            suffix = "-r2" if name.endswith("-r2") else ""
            base = name[:-3] if suffix else name
            oa = base.split("--", 1)[0]
            if (gate_dir / ".stamp" / f"{oa}{suffix}.json").is_file():
                continue
            old.unlink()
        print("gate: inputs changed - dropped verdicts with no per-candidate record")
    staged_f = []
    hot = t / "07_fixes" / "_hot"
    inventions = t / "03_glossary" / "inventions.md"
    terms = t / "06_qa" / "terms.txt"
    for f in sorted(t.glob("05_pass2/*-[ABFZ].md")):
        if not f.is_file():
            continue
        # A zero-shot baseline is a reference, never a candidate: it cannot be
        # selected, so judging it only spends calls. rank sets SKIP_BASELINES.
        if f.name.endswith("-Z.md") and os.environ.get("SKIP_BASELINES") == "1":
            continue
        helpers.gate_judge_one(ctx, str(f), str(src), str(qfile), str(brief), str(glos),
                               targets=targets, suffix=suf)
    print(f"gate verdicts in {gate_dir}/")
    # Auto fix-gate: flag any non-Yes gate vote, re-translate flagged passages, stage -F.
    # A repair is current only if it was built from the current flag list: a term or
    # name miss found after the repair is a new instruction, not a reason to keep the
    # old -F (A-F was staged before the term check ran, so all four
    # candidates dropped the binding term "crotales" and pick had nothing to ship).
    hot.mkdir(parents=True, exist_ok=True)
    for f in sorted(t.glob("05_pass2/*-[AB].md")):
        if not f.is_file():
            continue
        a = f.name[:-3]
        flags = hot / f"{a}.flags.md"
        fixsha = hot / f"{a}.fixed.sha"
        fixtext = hot / f"{a}.fixed-text.sha"
        # The flag list must see the same hard checks pick does, or the fixer repairs
        # only what a judge happened to challenge and pick then fails the repair on a
        # term, name or coverage miss nobody asked it to fix.
        rc = _silence_out("flags", ["--gate", str(gate_dir),
                               "--questions", str(qfile),
                               "--out-dir", str(hot),
                               "--min-severity", os.environ.get("FIX_SEVERITY") or "confirmed",
                               "--cand", str(t / "05_pass2"),
                               "--terms", str(terms),
                               "--binding", str(glos),
                               "--align", str(t / "05_pass2" / "_jury" / "align"),
                               "--sentences", str(t / "06_qa" / "source-sentences.md"),
                               "--inventions", str(inventions), a])
        if rc:
            raise SystemExit(rc)
        try:
            flags_sha = approvals.sha256_of(flags)
        except Exception:
            # The shell aborts under set -e when the flags file is missing:
            # `FLAGS_SHA="$(sha256_of "$FLAGS")"` fails the assignment.
            raise SystemExit(1)
        a_f = t / "05_pass2" / f"{a}-F.md"
        if a_f.is_file():
            # A repair is only current if it carries the names pinned now, was built
            # from this flag list, and is still the text the fixer produced. The flags
            # sha alone cannot see a rewrite: a contested repair answers a superset
            # of the same base flags, so the list is unchanged while the prose is new.
            # An A-F was rewritten and the next gate would have called that
            # unjudged generation "already fixed".
            pins_ok = helpers.pins_present(ctx, str(a_f))
            sha_ok = fixsha.is_file() and fixsha.read_text(encoding="utf-8").strip() == flags_sha
            text_ok = fixtext.is_file() and fixtext.read_text(encoding="utf-8").strip() == approvals.sha256_of(a_f)
            if pins_ok and sha_ok and text_ok:
                print(f"auto fix-gate: {a} already fixed ({a}-F)")
                continue
            a_f.unlink()
            fixsha.unlink(missing_ok=True)
            fixtext.unlink(missing_ok=True)
            # A rebuilt repair has no valid judgments. Drop the old files with it:
            # gate_judge_one keeps a structurally valid verdict even under force, so a
            # leftover Yes about the previous text would be adopted by the new one.
            # The align loop has the same fallback; the per-candidate fact-QA chain
            # answers questions about prose that no longer exists. A rerun stamp
            # (-r2) describes the same superseded text, so every run suffix goes too:
            # leaving one behind makes pick refuse evidence whose files are gone.
            # NB: these cleanup loops must not reuse the outer loop's `f` --
            # the fixer call below attaches `f` (the candidate), and an inner
            # loop rebinding it to a deleted file makes opencode fail with
            # "File not found" for a path that was just unlinked.
            for stale in gate_dir.glob(f"{a}-F--*.md"):
                stale.unlink()
            (gate_dir / ".stamp" / f"{a}-F.json").unlink(missing_ok=True)
            for stale in (gate_dir / ".stamp").glob(f"{a}-F-r*.json"):
                stale.unlink()
            align_dir = t / "05_pass2" / "_jury" / "align"
            for stale in align_dir.glob(f"{a}-F--*.md"):
                stale.unlink()
            (align_dir / ".stamp" / f"{a}-F.json").unlink(missing_ok=True)
            for stale in (align_dir / ".stamp").glob(f"{a}-F-r*.json"):
                stale.unlink()
            fq = t / "06_qa" / "factqa"
            for stale in fq.glob(f"{a}-F.*.md"):
                stale.unlink()
            for stale in (t / "05_pass2" / "_jury" / "factqa").glob(f"{a}-F--*.md"):
                stale.unlink()
            print(f"auto fix-gate: {a}-F is stale against the current flags - rebuilding it")
        if _has_section(flags):
            nf = _count_sections(flags)
            print(f"auto fix-gate: {a} has {nf} flagged passage(s)")
            eng = a.split("-", 1)[0]
            model = ctx.roster.engine_model(eng)  # prints "unknown engine ..." and exits 1
            out = t / "07_fixes" / f"{a}.fixed.md"
            try:
                call.run(ctx, model, "fix-gate", str(out), str(src), str(f), str(flags),
                       str(brief), str(glos), str(terms), purpose="repair")
            except SystemExit as e:
                # Preserve the exact exit code (timeouts propagate as 124/137) but
                # make the failure legible: the previous behaviour exited silently
                # here with no indication of WHICH candidate's fix failed.
                code = e.code if isinstance(e.code, int) else 1
                print(f"auto fix-gate: fixer call for {a} failed (exit {code}); "
                      f"{a}-F not staged - the gate cannot rebuild this repair; "
                      "check the fixer output/prompt and re-run gate", file=sys.stderr)
                raise
            rc_stage = helpers.stage_text(ctx, str(out), "", str(a_f))
            if rc_stage == 0:
                fixsha.write_text(f"{flags_sha}\n", encoding="utf-8")
                fixtext.write_text(f"{approvals.sha256_of(a_f)}\n", encoding="utf-8")
                staged_f.append(f"{a}-F")
                print(f"fixed candidate staged: {a_f}")
            elif rc_stage == 4:
                print(f"auto fix-gate: {a} rework rejected by edit-guards; -F not staged",
                      file=sys.stderr)
            else:
                print(f"auto fix-gate: {a} fixer output malformed; -F not staged", file=sys.stderr)
        else:
            print(f"auto fix-gate: {a} clean")
    # The freshly staged -F candidates must be judged in the same run, or pick
    # sees them as NO-GATE and drops the fix. Judge only what this run staged:
    # forcing every -F on every gate re-judged unchanged repairs three calls each
    # time, and their per-candidate stamps already prove what was judged.
    for a in staged_f:
        helpers.gate_judge_one(ctx, str(t / "05_pass2" / f"{a}.md"), str(src), str(qfile), str(brief), str(glos),
                               force=True, targets=targets, suffix=suf)
    # Mechanical coverage check: number the source sentences once, then each judge
    # maps every sentence to the candidate (MISSING/CHANGED caught by majority).
    ad = t / "05_pass2" / "_jury" / "align"
    ad.mkdir(parents=True, exist_ok=True)
    _quarantine_offpanel(ad, "", "align", ctx.roster.judges)
    _roster_quiet(ctx, "align")
    if deps.dep_stale(ctx, "align", str(glos), str(ctx.root / "prompts" / "align.md"), str(brief), str(src),
                      str(t / "06_qa" / "source-sentences.md")):
        for old in sorted(ad.glob("*.md")):
            if not old.is_file():
                continue
            name = old.name[:-3]  # drop .md
            suffix = "-r2" if name.endswith("-r2") else ""
            base = name[:-3] if suffix else name
            oa = base.split("--", 1)[0]
            if (ad / ".stamp" / f"{oa}{suffix}.json").is_file():
                continue
            old.unlink()
        print("align: inputs changed - dropped verdicts with no per-candidate record")
    sent = t / "06_qa" / "source-sentences.md"
    if not sent.is_file():
        rc = _silence_out("number-sentences", [str(src), str(sent)])
        if rc:
            raise SystemExit(rc)
    for f in sorted(t.glob("05_pass2/*-[ABFZ].md")):
        if not f.is_file():
            continue
        # The baseline is reference-only (pick never selects it), so a coverage
        # verdict for it cannot change a decision. rank sets SKIP_BASELINES.
        if f.name.endswith("-Z.md") and os.environ.get("SKIP_BASELINES") == "1":
            continue
        a = f.name[:-3]
        a_stamp = ad / ".stamp" / f"{a}.json"
        shared = [str(f), str(sent), str(glos), str(ctx.root / "prompts" / "align.md"), str(brief), str(src)]
        seen = sorted(p for p in ad.glob(f"{a}--*.md") if p.is_file())
        record_stale = a_stamp.is_file() and not deps.cand_fresh(ctx, str(a_stamp))
        if len(seen) >= len(ctx.roster.judges) and not record_stale:
            if a_stamp.is_file():
                continue
            ok = True
            for k in seen:
                if not helpers.align_cache_ok(ctx, str(k), str(sent)):
                    ok = False
            if ok:
                # No per-candidate record: the verdicts predate byte tracking (a
                # pre-stamp run) or their record was removed by hand. Adopting them
                # is the documented fail-open for old runs, but it must be visible:
                # the stamp written below says "judged against these bytes" and
                # nothing in the files can prove that claim.
                print(f"align: adopting {len(seen)} verdict(s) for {a} with no "
                      f"per-candidate record - they predate byte tracking", file=sys.stderr)
                deps.cand_stamp(ctx, str(a_stamp), *shared, *(str(k) for k in seen))
                continue
        if record_stale:
            # The recorded inputs changed (candidate re-staged, brief/glossary/
            # sentences rewritten): the existing verdicts were proven against
            # older inputs and must not be adopted. Drop them and re-judge.
            for old in sorted(ad.glob(f"{a}--*.md")):
                old.unlink()
        n_sent = _count_sent(sent)
        for j in ctx.roster.judges:
            out = ad / f"{a}--{j}.md"
            if out.is_file():
                continue
            # A judge whose provider keeps failing is one voice short, not a reason to
            # throw away hours of judging. Coverage needs two real verdicts to reach a
            # majority, and pick treats "partial" as a fault, so skipping is visible.
            # (In the shell the `if !` guard around this call is dead code:
            # judge_verdict exits the process on failure.)
            helpers.judge_verdict(ctx, j, "align", str(out), helpers.RX_ALIGN, n_sent,
                                  str(sent), str(f), str(glos), str(brief),
                                  verdict_ids=f"sentence:{sent}",
                                  reasoning_effort=helpers.qa_reasoning_effort())
        all_seen = sorted(p for p in ad.glob(f"{a}--*.md") if p.is_file())
        deps.cand_stamp(ctx, str(a_stamp), *shared, *(str(k) for k in all_seen))
    print(f"coverage verdicts in {ad}/")
    # Record on every run, including gate 2: the stamp must cover the -r2 verdicts
    # and any *-F candidate the rerun staged, or pick would see them as unstamped.
    _roster_quiet(ctx, "gate")
    _roster_quiet(ctx, "align")
    deps.dep_record_required(ctx, "gate", str(qfile), str(brief), str(glos),
                    str(ctx.root / "prompts" / "judge-fidelity.md"), str(src))
    deps.dep_record_required(ctx, "align", str(glos), str(ctx.root / "prompts" / "align.md"), str(brief), str(src),
                    str(t / "06_qa" / "source-sentences.md"))
    return 0


# ---------------------------------------------------------------------------
# pairs (3635-3676)
# ---------------------------------------------------------------------------

@register("pairs")
def pairs(ctx, args):
    t = ctx.t
    if len(args) < 2:
        print("pairs needs >= 2 aliases")
        raise SystemExit(1)
    if len(set(args)) != len(args):
        # A duplicated alias buys self-comparison calls (the same text under
        # both display orders), pollutes the pairs evidence with verdicts that
        # mean nothing, and can trip the reliability probe with a meaningless
        # order-consistency figure. Refuse before any stamp is cleared or bought.
        print("pairs: duplicate alias - pass each candidate exactly once")
        raise SystemExit(1)
    brief = t / "02_brief" / "brief.md"
    qfile = t / "06_qa" / "questions-quality.md"
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    if not qfile.is_file():
        _fail_out(f"missing {qfile} - run qlist first")
    helpers.qg_count_or_exit(ctx, str(qfile))
    pd = t / "05_pass2" / "_jury" / "pairs"
    # Staleness is about inputs only. The verdict files are outputs; listing them
    # here made the stamp self-satisfying, so a moved candidate pool never cleared
    # the pairs and pick refused its own evidence instead.
    deps.dep_clear_if_stale(
        ctx, "pairs", str(pd),
        str(brief), str(qfile), str(src),
        *_fd_paths(t, "05_pass2/*-[ABFZ].md"))
    (pd / "_in").mkdir(parents=True, exist_ok=True)
    marker = pd / "_panel-unreliable.json"
    als = args
    probed = False
    for i in range(len(als)):
        if marker.is_file():
            break
        for j in range(i + 1, len(als)):
            if marker.is_file():
                break
            for order in ("ab", "ba"):
                if order == "ab":
                    x, y = als[i], als[j]
                else:
                    x, y = als[j], als[i]
                in_file = pd / "_in" / f"{x}__{y}.md"
                try:
                    cat_x = (t / "05_pass2" / f"{x}.md").read_text(encoding="utf-8")
                    cat_y = (t / "05_pass2" / f"{y}.md").read_text(encoding="utf-8")
                except Exception:
                    # The shell's `cat ...` aborts under set -e with the cat error.
                    missing = str(t / "05_pass2" / f"{x}.md") if not (t / "05_pass2" / f"{x}.md").is_file() else str(t / "05_pass2" / f"{y}.md")
                    print(f"cat: {missing}: No such file or directory", file=sys.stderr)
                    raise SystemExit(1)
                content = ("TRANSLATION A\n\n"
                           + cat_x
                           + "\n\n"
                           + "TRANSLATION B\n\n"
                           + cat_y
                           + "\n")
                in_file.write_text(content, encoding="utf-8")
                for judge in ctx.roster.judges:
                    out = pd / f"{x}__{y}--{judge}.md"
                    if out.is_file() and helpers.pair_cache_ok(ctx, str(out)):
                        continue
                    if out.is_file():
                        print(f"pairs: cached verdict {out} is malformed - re-judging", file=sys.stderr)
                        out.unlink()
                    # Pairwise comparison is the pick decision: full thinking.
                    # judge-pair says "only the QQ lines apply; ignore QG lines",
                    # so attach the QQ-only list rather than the full one.
                    helpers.judge_verdict(ctx, judge, "judge-pair", str(out), helpers.RX_PAIR, 1,
                                          str(brief), helpers.qq_only_questions(qfile), str(in_file),
                                          reasoning_effort=False)
            if not probed and len(als) > 2:
                # Buy one unordered pair in both display orders first. If the
                # panel's order-consistency on that probe is already below the
                # decision floor (0.5), more pairs are position noise: stop
                # buying and let pick escalate from the gate-health ranking.
                # With only two candidates the probe is the whole slate; no
                # calls can be skipped, so no marker is needed.
                probed = True
                pfiles = scores.pair_files(str(pd))
                stats = scores.agreement_stats(pfiles)
                oc = stats.get("order_consistency")
                if oc is not None and oc < 0.5:
                    marker.write_text(json.dumps({
                        "reason": "panel order-consistency below floor on probe",
                        "order_consistency": oc,
                        "position_a_rate": stats.get("position_a_rate"),
                        "judge_agreement": stats.get("judge_agreement"),
                        "probe_pair": [als[i], als[j]],
                    }, indent=1, sort_keys=True) + "\n", encoding="utf-8")
                    print(f"pairs: panel order-consistency {oc:.0%} below the 50% floor on "
                          f"{als[i]} vs {als[j]} - skipping remaining pairwise calls")
                    break
    print(f"pairwise verdicts in {pd}/")
    deps.dep_record_required(
        ctx, "pairs",
        str(brief), str(qfile), str(src),
        *_fd_paths(t, "05_pass2/*-[ABFZ].md"),
        *_glob_paths(str(pd / "*.md")),
        *([str(marker)] if marker.is_file() else []))
    return 0


# ---------------------------------------------------------------------------
# fix-gate (3677-3789)
# ---------------------------------------------------------------------------

@register("fix-gate")
def fix_gate(ctx, args):
    t = ctx.t
    if len(args) < 1:
        print("fix-gate needs >= 1 alias (gate-clean or flagged)")
        raise SystemExit(1)
    src = ctx.src_file()
    if src is None:
        _fail_out(f"no source in {t}/00_source/")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        _fail_out(f"missing {qfile} - run qlist first")
    helpers.qg_count_or_exit(ctx, str(qfile))
    hot = t / "07_fixes" / "_hot"
    hot.mkdir(parents=True, exist_ok=True)
    inventions = t / "03_glossary" / "inventions.md"
    terms = t / "06_qa" / "terms.txt"
    align_dir = t / "05_pass2" / "_jury" / "align"
    sent = t / "06_qa" / "source-sentences.md"
    for a in args:
        # A seeded candidate (registered by `seed`) has no engine slot. Repairs still
        # need a model, so fall back to the first producer instead of refusing: the
        # alternative is editing published prose by hand.
        eng = a.split("-", 1)[0]
        model = ctx.roster.model_by_name.get(eng)
        if not model:
            eng = ctx.roster.producers[0]
            model = ctx.roster.model_by_name.get(eng)
            if not model:
                print(f"fix-gate: no engine slot for {a} and no producer configured", file=sys.stderr)
                raise SystemExit(1)
            print(f"fix-gate: {a} has no engine slot; repairing with producer {eng}", file=sys.stderr)
        flags = hot / f"{a}.flags.md"
        # The same hard checks pick applies. A repair that only answers the judge
        # votes can still ship a term omission or a coverage drop, and the next pick
        # then rejects the repair for a fault the fixer was never told about (the
        # fix list missed the pinned term "crotales").
        flagargs = ["--gate", str(t / "05_pass2" / "_jury" / "gate"),
                    "--questions", str(qfile),
                    "--out-dir", str(hot),
                    "--min-severity", os.environ.get("FIX_SEVERITY") or "confirmed",
                    "--cand", str(t / "05_pass2"),
                    "--inventions", str(inventions)]
        if terms.is_file():
            flagargs += ["--terms", str(terms)]
        if glos.is_file():
            flagargs += ["--binding", str(glos)]
        if align_dir.is_dir():
            flagargs += ["--align", str(align_dir)]
        if sent.is_file():
            flagargs += ["--sentences", str(sent)]
        rc = _silence_out("flags", [*flagargs, a])
        if rc:
            raise SystemExit(rc)
        # Voice faults ride the same repair path. Kept in one file so the fixer sees
        # every fault it must answer; the heading tells it these are register, not
        # facts, so it must not re-solve meaning it agrees with.
        voicef = hot / f"{a}.voice.md"
        if voicef.is_file() and _has_v_section(voicef):
            with open(flags, "a", encoding="utf-8") as fh:
                fh.write("\n## VOICE FAULTS (register, not facts)\n")
                fh.write(voicef.read_text(encoding="utf-8"))
        if _has_section(flags):
            n_sections = _count_sections(flags)
            print(f"fixing {a}: {n_sections} flagged passage(s)")
            out = t / "07_fixes" / f"{a}.fixed.md"
            inv = []
            if inventions.is_file():
                approvals.require_approved(ctx, "03_glossary/inventions.md")
                inv = [str(inventions)]
            call.run(ctx, model, "fix-gate", str(out), str(src), str(t / "05_pass2" / f"{a}.md"),
                   str(flags), str(brief), str(glos), str(terms), *inv, purpose="repair")
            # A repair must not rename a pinned invention back to whatever it prefers.
            # a pilot run: the fixer replaced "Don Key" with "Brock Head", so the repair failed
            # Q01 and the run lost the only gate-PASS candidate.
            pinlost = ""
            out_text = out.read_text(encoding="utf-8")
            for line in _capture_out("pinned-names", [str(inventions)], silence_stderr=True).splitlines():
                p = line
                if not p:
                    continue
                if p not in out_text:
                    pinlost = pinlost + ", " + p
            voicebad = 0
            if not pinlost and voicef.is_file() and _has_v_section(voicef):
                # A repair that still contradicts a card tag has not answered the voice
                # fault, and staging it would launder the fault into a "repaired" alias.
                vch = hot / f"{a}.voice-cons.md"
                if _quiet_all("voice-consistency", [str(t / "03_glossary" / "voice-card.md"), str(out), str(vch)]) != 0:
                    voicebad = 1
                # The flagged wording itself must be gone. The consistency sweep alone
                # passes a repair that swaps one flat tag for another, which is how an earlier run
                # lost its register while every check stayed green.
                rc_spans, spans = _capture_out_rc("voice-spans", [str(voicef)], silence_stderr=True)
                # The shell's `SPANS="$(voice-spans ...)"` aborts under set -e on
                # failure (voice-spans exits 1 when no spans are found); mirror that.
                if rc_spans:
                    raise SystemExit(rc_spans)
                if spans:
                    for sp in spans.splitlines():
                        if not sp:
                            continue
                        # A fault on a pinned name cannot be repaired: the name must not
                        # change. Report it and let the repair through, or the whole
                        # fidelity fix is refused for a fault the fixer is forbidden to touch.
                        pinned = 0
                        if inventions.is_file():
                            for pn in _capture_out("pinned-names", [str(inventions)]).splitlines():
                                if not pn:
                                    continue
                                if fnmatch.fnmatchcase(sp, f"*{pn}*"):
                                    pinned = 1
                        if pinned:
                            print(f"{a}: voice fault sits on a pinned name, which must not change: {sp}", file=sys.stderr)
                            continue
                        if sp in out_text:
                            print(f"{a}: repair still contains the flagged wording: {sp}", file=sys.stderr)
                            voicebad = 1
                    if voicebad == 1:
                        print(f"{a}: voice fault survives the repair - -F not staged", file=sys.stderr)
            if pinlost:
                print(f"{a}: fixer dropped pinned invention(s):{pinlost.lstrip(', ')}; -F not staged", file=sys.stderr)
            elif voicebad == 1:
                pass  # already reported above; do not stage
            else:
                # Repairing an already-repaired candidate overwrites it. Staging -F-F
                # would fall outside the [ABFZ] candidate pool and vanish from rank.
                stage = t / "05_pass2" / f"{a}-F.md"
                if a.endswith("-F"):
                    stage = t / "05_pass2" / f"{a}.md"
                rc_stage = helpers.stage_text(ctx, str(out), "", str(stage))
                if rc_stage == 0:
                    sa = stage.name[:-3]
                    # The staged text is new prose: every verdict about the previous
                    # generation is stale. gate_judge_one keeps a structurally valid
                    # verdict even when its stamp no longer matches, and this path
                    # (rank's contested repair) overwrites an existing -F without the
                    # gate's rebuild cleanup. Drop them here or the rewrite ships signed
                    # off by a Yes about the old text.
                    for f in (t / "05_pass2" / "_jury" / "gate").glob(f"{sa}--*.md"):
                        f.unlink()
                    (t / "05_pass2" / "_jury" / "gate" / ".stamp" / f"{sa}.json").unlink(missing_ok=True)
                    for f in (t / "05_pass2" / "_jury" / "gate" / ".stamp").glob(f"{sa}-r*.json"):
                        f.unlink()
                    for f in (t / "05_pass2" / "_jury" / "align").glob(f"{sa}--*.md"):
                        f.unlink()
                    (t / "05_pass2" / "_jury" / "align" / ".stamp" / f"{sa}.json").unlink(missing_ok=True)
                    for f in (t / "05_pass2" / "_jury" / "align" / ".stamp").glob(f"{sa}-r*.json"):
                        f.unlink()
                    for f in (t / "06_qa" / "factqa").glob(f"{sa}.*.md"):
                        f.unlink()
                    for f in (t / "05_pass2" / "_jury" / "factqa").glob(f"{sa}--*.md"):
                        f.unlink()
                    # Rebuild the base's gate record from the same confirmed list the
                    # next gate will compute. The repair itself may answer a superset
                    # (`any`, lone dissents included), so its own flag sha cannot stand
                    # in for the base record. If the list cannot be rebuilt, leave no
                    # record: the next gate rebuilds the repair from the base (fail closed).
                    base = a[:-2] if a.endswith("-F") else a
                    cfd = hot / ".confirmed"
                    cbargs = ["--gate", str(t / "05_pass2" / "_jury" / "gate"),
                              "--questions", str(qfile),
                              "--out-dir", str(cfd),
                              "--min-severity", "confirmed",
                              "--cand", str(t / "05_pass2"),
                              "--inventions", str(inventions)]
                    if terms.is_file():
                        cbargs += ["--terms", str(terms)]
                    if glos.is_file():
                        cbargs += ["--binding", str(glos)]
                    if align_dir.is_dir():
                        cbargs += ["--align", str(align_dir)]
                    if sent.is_file():
                        cbargs += ["--sentences", str(sent)]
                    cfd.mkdir(parents=True, exist_ok=True)
                    rc = _quiet_all("flags", [*cbargs, base])
                    cfd_flags = cfd / f"{base}.flags.md"
                    if rc == 0 and cfd_flags.is_file():
                        (hot / f"{base}.fixed.sha").write_text(approvals.sha256_of(cfd_flags) + "\n", encoding="utf-8")
                        (hot / f"{base}.fixed-text.sha").write_text(approvals.sha256_of(stage) + "\n", encoding="utf-8")
                    else:
                        (hot / f"{base}.fixed.sha").unlink(missing_ok=True)
                        (hot / f"{base}.fixed-text.sha").unlink(missing_ok=True)
                    shutil.rmtree(cfd, ignore_errors=True)
                    print(f"fixed candidate staged: {stage} (re-gate: literary-translation {ctx.textslug} gate; re-pick)")
                elif rc_stage == 4:
                    print(f"{a}: rework rejected by edit-guards; not staged", file=sys.stderr)
                else:
                    print(f"{a}: fixer output malformed; not staged", file=sys.stderr)
        else:
            print(f"{a}: no flagged passages")
    return 0

