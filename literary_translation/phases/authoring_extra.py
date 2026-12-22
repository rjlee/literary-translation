"""Authoring-extra phases: terms, ucp, pass1, pass2, baseline, produce, seed,
canary, qlist, rulings (port of bin/translation).

Port of the corresponding blocks in bin/pipeline.sh (line ranges of the
working-tree shell):
  canary (1774-1817)  terms (2244-2251)  ucp (2252-2257)
  pass1 (2258-2275)  pass2 (2276-2302)  seed (2822-2877)
  baseline (3149-3156)  produce (3159-3186)  rulings (3943-4001)  qlist (4021-4056)

Kept byte-for-byte where observable: echo messages, stderr streams, exit
codes, file writes, dep_record / require_approved / src_file semantics.

Notes:
  * qlist: the shell's policy-check branch references an unset QFILE
    (the shell aborts on it under `set -u` whenever inventions.md exists).
    This port defines the same path the sweep and rulings phases use
    (06_qa/questions-quality.md), which is what the check is meant to read.
  * rulings: the shell inserts the gap line into the prompt with sed
    (`s|<line>|$LINE|`); a '&', '|' or '\' in the line would be reinterpreted
    by sed. The port substitutes literally, which is the sane reading.
"""
from __future__ import annotations

import glob as globmod
import io
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from .. import approvals, checks, deps, helpers, call
from ..languages import DEFAULT_PROFILE
from ..call import render_prompt
from ._registry import register


def _silence_both_rc(sub, argv):
    """`scores.py ... >/dev/null 2>&1` — both streams silenced, rc returned."""
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        return checks.run_scores(sub, argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err


def _capture_both_to_file(sub, argv, dest):
    """`scores.py ... > <file> 2>&1 || true` — merged stdout+stderr to a file.

    Never raises and never blocks the phase: the shell's redirect and the `|| true`
    both swallow failures (including a missing parent directory on a fresh fixture).
    """
    old_out, old_err = sys.stdout, sys.stderr
    buf = io.StringIO()
    sys.stdout = buf
    sys.stderr = buf
    try:
        checks.run_scores(sub, argv)
    except Exception:
        pass
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    try:
        dest_path = Path(dest)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(buf.getvalue(), encoding="utf-8")
    except Exception:
        pass


def _suppressed_call_run(ctx, model, prompt, out, *attachments):
    """`call <model> <prompt> <out> ... >/dev/null 2>&1 || true` — never raises."""
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        call.run(ctx, model, prompt, out, *attachments)
    except SystemExit:
        pass
    finally:
        sys.stdout, sys.stderr = old_out, old_err


def _engine_name(ctx):
    return f"(producers: {' '.join(ctx.roster.producers)})"


def _producer_names(ctx):
    return list(ctx.roster.producers)


def _engine_ok(ctx, engine):
    engines = _producer_names(ctx)
    return f" {engine} " in f" {' '.join(engines)} "


def _src_or_exit(ctx):
    """SRC="$(src_file)" || { echo "no source in $T/00_source/"; exit 1; }"""
    src = ctx.src_file()
    if src is None:
        print(f"no source in {ctx.t}/00_source/")
        raise SystemExit(1)
    return src


def _inventions(ctx):
    """The inventions attachment list (approved), or [] if absent."""
    t = ctx.t
    inv = t / "03_glossary" / "inventions.md"
    if not inv.is_file():
        return []
    approvals.require_approved(ctx, "03_glossary/inventions.md")
    return [str(inv)]


# ---------------------------------------------------------------------- terms / ucp


@register("terms")
def terms(ctx, args):
    t = ctx.t
    _src_or_exit(ctx)
    glos = t / "03_glossary" / "binding.md"
    brief = t / "02_brief" / "brief.md"
    approvals.require_approved(ctx, "03_glossary/binding.md")
    out = t / "06_qa" / "terms.txt"
    call.run(ctx, ctx.roster.utility, "terms", str(out), str(glos), str(brief))
    # A PIN in the brief's idiom table is a fixed rendering. Append it to the
    # term list mechanically: the model's term draft may skip a phrase, and a
    # PIN nothing enforces is not a decision.
    checks.run_scores("terms-add-pins", [str(brief), str(out)])
    deps.dep_record_required(ctx, "terms", str(glos), str(brief),
                            str(ctx.root / "prompts" / "terms.md"))
    print(f"terms draft in {t}/06_qa/terms.txt - review, then approve")


@register("ucp")
def ucp(ctx, args):
    t = ctx.t
    src = _src_or_exit(ctx)
    call.run(ctx, ctx.roster.utility, "ucp", str(t / "02_brief" / "ucp-list.md"),
           str(src))
    print(f"UCP list in {t}/02_brief/ucp-list.md - fold into the brief")


# ---------------------------------------------------------------------- pass1 / pass2


def _pass1_inputs(ctx, src, brief, glos, inv):
    return ([str(src), str(brief), str(glos)] + list(inv)
            + [str(ctx.root / "prompts" / "pass1.md")])


def _pass2_inputs(ctx, draft, brief, glos, inv):
    return ([str(draft), str(brief), str(glos)] + list(inv)
            + [str(ctx.root / "prompts" / "passtwo.md")])


def _baseline_inputs(ctx, src):
    return [str(src), str(ctx.root / "prompts" / "baseline.md")]


def _record_pass_part(ctx, name, out, inputs):
    deps.dep_record_required(ctx, name, str(out), *inputs)


def _pass_part_current(ctx, name, out, inputs):
    """True when an existing draft/candidate was produced from these inputs.

    Canary writes the first pass1/pass2-A pair before produce; the old produce
    ignored them and paid for the same draft twice. The stamp proves the bytes
    came from the current source/brief/binding/prompt, not a stale run.
    """
    out = Path(out)
    stamp = ctx.t / ".deps" / f"{name}.json"
    if not (out.is_file() and stamp.is_file()):
        return False
    return not deps.dep_stale(ctx, name, str(out), *inputs)


@register("pass1")
def pass1(ctx, args):
    t = ctx.t
    engines = _producer_names(ctx)
    engine = args[0] if args and args[0] else (engines[0] if engines else "")
    if not _engine_ok(ctx, engine):
        print(f"pass1 ENGINE must be {_engine_name(ctx)}")
        raise SystemExit(1)
    src = _src_or_exit(ctx)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    if not brief.is_file():
        print(f"missing {brief}")
        raise SystemExit(1)
    if not glos.is_file():
        print(f"missing {glos} - run glossary and mark bindings")
        raise SystemExit(1)
    model = ctx.roster.engine_model(engine)
    inv = _inventions(ctx)
    out = t / "04_pass1" / f"draft-{engine}.md"
    call.run(ctx, model, "pass1", str(out), str(src), str(brief), str(glos), *inv)
    _record_pass_part(ctx, f"pass1-{engine}", out, _pass1_inputs(ctx, src, brief, glos, inv))
    print(f"Pass 1 ({engine}) draft in {t}/04_pass1/draft-{engine}.md")


@register("pass2")
def pass2(ctx, args):
    t = ctx.t
    engine = args[0] if args else ""
    which = args[1] if len(args) >= 2 else ""
    if not _engine_ok(ctx, engine):
        print(f"pass2 needs ENGINE {_engine_name(ctx)}")
        raise SystemExit(1)
    if which not in ("A", "B"):
        print(f"pass2 needs candidate label: literary-translation {ctx.textslug} pass2 {engine} A|B")
        raise SystemExit(1)
    n = which
    draft = t / "04_pass1" / f"draft-{engine}.md"
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    if not draft.is_file():
        print(f"missing {draft}")
        raise SystemExit(1)
    model = ctx.roster.engine_model(engine)
    inv = _inventions(ctx)
    base = t / "05_pass2" / f"{engine}-{n}.md"
    if base.is_file() and not helpers.pins_present(ctx, str(base)):
        base.unlink()
        print(f"rebuilt {base.name}: it predates the current pinned names")
    call.run(ctx, model, "passtwo", str(base), str(draft), str(brief), str(glos), *inv)
    _record_pass_part(ctx, f"pass2-{engine}-{n}", base,
                      _pass2_inputs(ctx, draft, brief, glos, inv))
    print(f"stylization candidate ({engine}, {n}) in {t}/05_pass2/{engine}-{n}.md")
    # A fresh translation invalidates anything derived from the old one. A stale
    # -F left in the pool makes fact-QA and gate judge a repair of a base that no
    # longer exists.
    for d in (t / "05_pass2" / f"{engine}-{n}-F.md",
              t / "05_pass2" / f"{engine}-{n}-P.md"):
        if d.exists():
            d.unlink()
            print(f"cleared stale {d.name}")
    # Explicit 0: a pass2 that cleared nothing must not return 1 (the canary used
    # to abort silently on that).
    return 0


# ---------------------------------------------------------------------- baseline / produce


@register("baseline")
def baseline(ctx, args):
    t = ctx.t
    src = _src_or_exit(ctx)
    if getattr(ctx.roster, "single_profile", "full") == "lean":
        # Explicitly asking for the phase is honoured, but lean otherwise never
        # generates -Z and the phase runner ignores it: say so rather than let
        # the call look like evidence the run will use.
        print("baseline: [lean] -Z is reference-only; it is not judged or selectable")
    for en in _producer_names(ctx):
        model = ctx.roster.engine_model(en)
        call.run(ctx, model, "baseline", str(t / "05_pass2" / f"{en}-Z.md"), str(src))
    print(f"zero-shot baselines in {t}/05_pass2/*-Z.md")


def _produce_inputs(ctx, src, brief, glos, inv, lean):
    """Everything a candidate is a function of: the source, the approved brief and
    binding, the inventions attachment, and the three prompts that shape the draft."""
    prompts = ["pass1.md", "passtwo.md"] + ([] if lean else ["baseline.md"])
    return ([str(src), str(brief), str(glos)] + list(inv)
            + [str(ctx.root / "prompts" / p) for p in prompts])


def _produce_outputs(ctx, lean):
    """The files one produce run leaves behind, per producer."""
    out = []
    for en in _producer_names(ctx):
        out.append(ctx.t / "04_pass1" / f"draft-{en}.md")
        out.append(ctx.t / "05_pass2" / f"{en}-A.md")
        out.append(ctx.t / "05_pass2" / f"{en}-B.md")
        if not lean:
            out.append(ctx.t / "05_pass2" / f"{en}-Z.md")
    return out


@register("produce")
def produce(ctx, args):
    t = ctx.t
    src = _src_or_exit(ctx)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md")
    inv = _inventions(ctx)
    n_producers = len(_producer_names(ctx))
    lean = getattr(ctx.roster, "single_profile", "full") == "lean"
    # Resume, don't re-sample: a candidate is expensive, and re-producing it on every
    # restart silently rewrites the text (anchors included), which invalidates every
    # align/gate/pair verdict bought so far. Same inputs and all outputs present
    # therefore means "already produced"; --force buys a fresh sample deliberately.
    ins = _produce_inputs(ctx, src, brief, glos, inv, lean)
    stamp = t / ".deps" / "produce.json"
    outs = _produce_outputs(ctx, lean)
    if ("--force" not in args and stamp.is_file()
            and all(p.is_file() for p in outs) and not deps.dep_stale(ctx, "produce", *ins)):
        print(f"produce: candidates are current against the source, brief, binding, "
              f"inventions and prompts - skipping (--force re-produces)")
        return 0
    force = "--force" in args
    for en in _producer_names(ctx):
        model = ctx.roster.engine_model(en)
        draft = t / "04_pass1" / f"draft-{en}.md"
        p1_in = _pass1_inputs(ctx, src, brief, glos, inv)
        ok = True
        if not force and _pass_part_current(ctx, f"pass1-{en}", draft, p1_in):
            print(f"produce: reusing current draft {draft.name} (no pass1 call)")
        else:
            ok = helpers.model_call(ctx, model, "pass1", str(draft), str(src),
                                    str(brief), str(glos), *inv) == 0
            if ok:
                _record_pass_part(ctx, f"pass1-{en}", draft, p1_in)
        for label in ("A", "B"):
            if not ok:
                break
            out = t / "05_pass2" / f"{en}-{label}.md"
            p2_in = _pass2_inputs(ctx, draft, brief, glos, inv)
            if not force and _pass_part_current(ctx, f"pass2-{en}-{label}", out, p2_in):
                print(f"produce: reusing current candidate {out.name} (no pass2 call)")
            else:
                ok = helpers.model_call(
                    ctx, model, "passtwo", str(out), str(draft), str(brief),
                    str(glos), *inv) == 0
                if ok:
                    _record_pass_part(ctx, f"pass2-{en}-{label}", out, p2_in)
        if ok and not lean:
            zout = t / "05_pass2" / f"{en}-Z.md"
            z_in = _baseline_inputs(ctx, src)
            if not force and _pass_part_current(ctx, f"baseline-{en}", zout, z_in):
                print(f"produce: reusing current baseline {zout.name} (no baseline call)")
            else:
                ok = helpers.model_call(ctx, model, "baseline", str(zout), str(src)) == 0
                if ok:
                    _record_pass_part(ctx, f"baseline-{en}", zout, z_in)
        if not ok:
            keep = []
            for x in _producer_names(ctx):
                if x != en:
                    keep.append(f"{x}:{ctx.roster.engine_model(x)}")
            print(f"produce: producer '{en}' failed after a retry. If its model is down, re-run excluding it, e.g.", file=sys.stderr)
            print(f"         PRODUCERS='{' '.join(keep)}' literary-translation {ctx.textslug} produce", file=sys.stderr)
            raise SystemExit(1)
    if lean:
        print(f"produced pass1 x{n_producers}, pass2 A/B x{n_producers}, zero-shot baseline skipped (lean) in {t}/04_pass1/ + {t}/05_pass2/")
    else:
        print(f"produced pass1 x{n_producers}, pass2 A/B x{n_producers}, zero-shot baselines x{n_producers} in {t}/04_pass1/ + {t}/05_pass2/")
    deps.dep_record_required(ctx, "produce", *ins)


# ---------------------------------------------------------------------- seed


@register("seed")
def seed(ctx, args):
    t = ctx.t
    alias = args[0] if args else ""
    if not alias:
        print(f"seed needs the alias: literary-translation {ctx.textslug} seed <alias>")
        raise SystemExit(1)
    src = _src_or_exit(ctx)
    cand = t / "05_pass2" / f"{alias}.md"
    outp = t / "05_pass2" / f"{alias}-P.md"
    if not cand.is_file():
        print(f"missing candidate {cand}")
        raise SystemExit(1)
    if not outp.is_file():
        print(f"missing {outp} - stage the approved text there first")
        raise SystemExit(1)
    if approvals.sha256_of(str(cand)) != approvals.sha256_of(str(outp)):
        print(f"seed refused: {outp} differs from {cand}; seed only registers an unchanged approved text (a change is a polish, and needs the polish pass)")
        raise SystemExit(1)
    approvals.require_approved(ctx, f"05_pass2/{alias}-P.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    qfile = t / "06_qa" / "questions-quality.md"
    # Same guard as polish/publish: a stale or unstamped fact-QA chain must not
    # register an approved text as the polish artefact.
    if helpers.factqa_guard(ctx, str(src), str(brief)) != 0:
        raise SystemExit(1)
    # Evidence follows the text, not the name. The -P is byte-identical to the
    # candidate (checked above), so every verdict already judged on the candidate
    # applies to it verbatim. Copy them under the -P names rather than re-judging:
    # same bytes cannot deserve a different verdict, and a re-judge would only add
    # sampling noise to a text that has already passed.
    factqa_dir = t / "06_qa" / "factqa"
    for f in factqa_dir.glob(f"{alias}.*.md"):
        if not f.is_file():
            continue
        suffix = f.name[len(f"{alias}."):]
        shutil.copyfile(str(f), str(factqa_dir / f"{alias}-P.{suffix}"))
    for d in ("gate", "align", "factqa"):
        jury_dir = t / "05_pass2" / "_jury" / d
        for f in jury_dir.glob(f"{alias}--*.md"):
            if not f.is_file():
                continue
            suffix = f.name[len(f"{alias}--"):]
            shutil.copyfile(str(f), str(jury_dir / f"{alias}-P--{suffix}"))
    try:
        rc = helpers.polish_regression(ctx, f"{alias}-P", str(cand), str(src), str(qfile),
                                       str(brief), str(glos))
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
    if helpers._is_provider_refusal(rc):
        print(f"seed refused: a judge was refused ({helpers._refusal_why(rc)}); no stamp written")
        raise SystemExit(rc)
    if rc == 2:
        print("seed refused: the seeded text fails the regression (see 09_final/polish-report.md)")
        raise SystemExit(2)
    if rc not in (0, 3):
        # Not a verdict: the regression check itself could not complete (an
        # infrastructure failure such as the changed-spans computation). An
        # unjudged text must never be registered as the approved artefact.
        print(f"seed refused: the regression check did not complete (rc={rc}); "
              "the seed is not approved - see the error above for the failing step")
        raise SystemExit(rc)
    pdsts = helpers.polish_dep_paths(ctx, f"{alias}-P", str(cand), str(src),
                                     str(brief), str(glos))
    try:
        pd = deps.dep_paths(ctx, "polish", *pdsts)
    except OSError as e:
        print(f"seed refused: cannot record the polish stamp (roster file unwritable: {e})", file=sys.stderr)
        raise SystemExit(1)
    rc = checks.run_scores("dep-write", [str(t / ".deps" / "polish.json")] + pd)
    if rc != 0:
        print("seed refused: could not record the polish stamp", file=sys.stderr)
        raise SystemExit(rc)
    final_dir = t / "09_final"
    final_dir.mkdir(parents=True, exist_ok=True)
    # The report is a statement about what ran on THIS run — replace it, so a
    # stale polish/seed report cannot linger above a seeded registration.
    with open(final_dir / "polish-report.md", "w", encoding="utf-8") as fh:
        fh.write("# seeded\n\n")
        fh.write(f"- {alias}-P registered as an already-approved text: no model polish ran on this run.\n")
    print(f"seeded: {alias}-P is the approved polish artefact (no model polish); stamp written")


# ---------------------------------------------------------------------- canary


@register("canary")
def canary(ctx, args):
    t = ctx.t
    if ctx.roster.single_mode:
        print("[SINGLE MODE] canary is plumbing evidence, not a certification")
    engines = _producer_names(ctx)
    eng = args[0] if args and args[0] else (engines[0] if engines else "")
    if not _engine_ok(ctx, eng):
        print(f"canary needs a producer: {_engine_name(ctx)}")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md",
                               "06_qa/questions-quality.md", "06_qa/terms.txt")
    src = _src_or_exit(ctx)
    alias = f"{eng}-A"
    print(f"canary: {eng} -> {alias}")
    # pass1 writes the draft (04_pass1/draft-<engine>.md); pass2 turns it into the
    # candidate the gate reads (05_pass2/<engine>-A.md). Running only pass1 left
    # the gate with nothing to judge.
    from . import run_nested
    if not (t / "04_pass1" / f"draft-{eng}.md").is_file():
        if run_nested(ctx, "pass1", [eng]) != 0:
            raise SystemExit(1)
    if not (t / "05_pass2" / f"{alias}.md").is_file():
        if run_nested(ctx, "pass2", [eng, "A"]) != 0:
            raise SystemExit(1)
    # The gate builds TARGETS from its own arguments and ignores an inherited one,
    # so the alias has to be passed: `gate 1 <alias>`.
    if run_nested(ctx, "gate", ["1", alias]) != 0:
        print(f"canary: the gate could not judge {alias} - fix that before reading the flag shape", file=sys.stderr)
        raise SystemExit(1)
    qfile = t / "06_qa" / "questions-quality.md"
    nq = 0
    if qfile.is_file():
        nq = sum(1 for line in qfile.read_text(encoding="utf-8").splitlines()
                 if re.match(r"^Q[0-9]+\|QG\|", line))
    gate_dir = t / "05_pass2" / "_jury" / "gate"
    no_files = sorted(m for m in globmod.glob(str(gate_dir / f"{alias}--*.md"))
                      if Path(m).is_file())
    no_lines = []
    for f in no_files:
        for line in Path(f).read_text(encoding="utf-8", errors="replace").splitlines():
            if re.match(r"^Q[0-9]+\|[\s]*No[\s]*\|", line):
                no_lines.append(line)
    distinct_q = set()
    for line in no_lines:
        m = re.match(r"^(Q[0-9]+)", line)
        if m:
            distinct_q.add(m.group(1))
    no = len(distinct_q)
    no_votes = len(no_lines)
    nj = len(ctx.roster.judges)
    if nj < 1:
        nj = 1
    pct = 0
    if nq > 0:
        pct = no * 100 // nq
    print("")
    print(f"canary: {no} question(s) failed of {nq} ({pct}%), {no_votes} No vote(s) of {nq * nj} possible")
    rc = 0
    if pct >= 60:
        print("canary: WARNING - most questions fail one first draft; the question set may be impossible")
        rc = 3
    elif no == 0:
        # A clean draft is the expected shape, not evidence of a soft set. Plant
        # faults in it and require every one to be caught: that is the only
        # observation that separates a sharp question set from an empty one.
        print("canary: nothing tripped on a clean first draft, which is the expected shape;")
        print(f"        planting faults in it to test the set (mutate -> calib, {os.environ.get('MUTANTS_MAX') or '4'} faults)")
        cand = t / "05_pass2" / f"{alias}.md"
        saved_mutants = os.environ.get("MUTANTS_MAX")
        os.environ["MUTANTS_MAX"] = saved_mutants or "4"
        try:
            m_rc = run_nested(ctx, "mutate", [str(cand)])
        finally:
            if saved_mutants is None:
                os.environ.pop("MUTANTS_MAX", None)
            else:
                os.environ["MUTANTS_MAX"] = saved_mutants
        if m_rc == 0:
            print("canary: PASS - every planted fault was caught and the clean draft was not flagged")
            print("        (the mutant set is built from this first draft; run mutate on the final candidate before rank)")
        else:
            print("canary: FAIL - the question set did not catch every planted fault; tune questions or binding before produce", file=sys.stderr)
            rc = 3
    else:
        print("canary: flags are specific - the question set discriminates on this text")
    print(f"next: literary-translation {ctx.textslug} sweep; then produce")
    raise SystemExit(rc)


# ---------------------------------------------------------------------- qlist


@register("qlist")
def qlist(ctx, args):
    t = ctx.t
    approvals.require_approved(ctx, "02_brief/brief.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    ucp = t / "02_brief" / "ucp-list.md"
    qfile = t / "06_qa" / "questions-quality.md"
    qargs = []
    if brief.is_file():
        qargs.append(str(brief))
    if glos.is_file():
        qargs.append(str(glos))
    if ucp.is_file():
        qargs.append(str(ucp))
    # Attach the fixed core so the model does not re-ask what it already covers
    # (a pilot run: without it the qlist re-generated the core's glossary/quantity questions,
    # nearly tripling the gate's question count). The core is a tokenised
    # template, so it is rendered to a temp file for both the model call and the
    # merge; the dep recording keeps the raw template path so a template edit
    # still stales the stamp.
    core_path = ctx.root / "prompts" / "judge-core.md"
    core_text = render_prompt(core_path.read_text(encoding="utf-8"),
                              getattr(ctx, "profile", None) or DEFAULT_PROFILE)
    qargs.append(str(core_path))
    # The digest carries the reader-gap and marked-feature inventories the qlist's
    # per-class coverage rule draws on (literal traps live only there).
    digest_dir = t / "01_digest"
    for d in sorted(digest_dir.glob("*.md")):
        if d.is_file():
            qargs.append(str(d))
    # A question that demands a homophone the approved table waives is
    # unanswerable: a judge voting literally must say No. Refuse before the model
    # is asked, or the candidate is contested forever (a pilot run: Q37 vs the pinned
    # license-pun row).
    inventions = t / "03_glossary" / "inventions.md"
    if inventions.is_file():
        if _silence_both_rc("policy-check", [str(qfile), str(inventions)]) != 0:
            args_out = [str(qfile), str(inventions)]
            old_out, old_err = sys.stdout, sys.stderr
            sys.stdout = sys.stderr
            try:
                checks.run_scores("policy-check", args_out)
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            print("rank refused: fix the question or the pinned policy above", file=sys.stderr)
            raise SystemExit(2)
    # Uncited brief decisions are named to the qlist model so it writes a question
    # for each one. Without this the generator samples the brief and some rulings
    # never get a question at all.
    gaps = t / "06_qa" / "rulings-uncited.md"
    rc_args = []
    if glos.is_file():
        rc_args += ["--binding", str(glos)]
    terms_txt = t / "06_qa" / "terms.txt"
    if terms_txt.is_file():
        rc_args += ["--terms", str(terms_txt)]
    if inventions.is_file():
        rc_args += ["--inventions", str(inventions)]
    pl = t / "06_qa" / "rulings-publish.md"
    pl_args = ["--publish-list", str(pl)] if pl.is_file() else []
    idiom_disp = t / "07_fixes" / "idiom" / "dispositions.md"
    if idiom_disp.is_file():
        rc_args += ["--idiom-dispositions", str(idiom_disp)]
    _capture_both_to_file("rulings-check",
                          [str(brief), str(qfile)] + pl_args + rc_args,
                          str(gaps))
    with tempfile.TemporaryDirectory() as td:
        rendered_core = Path(td) / "judge-core.md"
        rendered_core.write_text(core_text, encoding="utf-8")
        qmodel = [str(rendered_core) if p == str(core_path) else p for p in qargs] + [str(gaps)]
        suggestions = t / "06_qa" / "questions-suggestions.md"
        call.run(ctx, ctx.roster.utility, "qlist", str(suggestions), *qmodel)
        # Monotonic merge: carry the previously approved questions so a re-run can only
        # add (qlist generation is a lottery run to run; a dropped question must not
        # silently vanish from the gate).
        carry = ["--carry", str(qfile)] if qfile.is_file() else []
        rc = checks.run_scores("merge",
                              [str(rendered_core), str(suggestions), str(qfile)] + carry)
        if rc != 0:
            raise SystemExit(rc)
    deps.dep_record_required(ctx, "qlist", *qargs, str(ctx.root / "prompts" / "qlist.md"))
    print(f"quality questions in {t}/06_qa/questions-quality.md - review, then approve")


# ---------------------------------------------------------------------- rulings


@register("rulings")
def rulings(ctx, args):
    t = ctx.t
    approvals.require_approved(ctx, "02_brief/brief.md")
    _src_or_exit(ctx)
    brief = t / "02_brief" / "brief.md"
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        print(f"missing {qfile} - run qlist first")
        raise SystemExit(1)
    glos = t / "03_glossary" / "binding.md"
    terms_txt = t / "06_qa" / "terms.txt"
    inventions = t / "03_glossary" / "inventions.md"
    rc_args = []
    if glos.is_file():
        rc_args += ["--binding", str(glos)]
    if terms_txt.is_file():
        rc_args += ["--terms", str(terms_txt)]
    if inventions.is_file():
        rc_args += ["--inventions", str(inventions)]
    gaps = t / "06_qa" / "rulings-uncited.md"
    pl = t / "06_qa" / "rulings-publish.md"
    pl_args = ["--publish-list", str(pl)] if pl.is_file() else []
    idiom_disp = t / "07_fixes" / "idiom" / "dispositions.md"
    if idiom_disp.is_file():
        rc_args += ["--idiom-dispositions", str(idiom_disp)]
    _capture_both_to_file("rulings-check",
                          [str(brief), str(qfile)] + rc_args + pl_args,
                          str(gaps))
    gaps_text = gaps.read_text(encoding="utf-8", errors="replace")
    ngap = sum(1 for line in gaps_text.splitlines()
               if re.match(r"^  R[0-9]*:", line))
    if ngap == 0:
        print("rulings: every brief decision already has a check")
        raise SystemExit(0)
    print(f"rulings: {ngap} decision(s) with no check; writing one question each")
    nrows = sum(1 for line in qfile.read_text(encoding="utf-8").splitlines()
                if re.match(r"^Q[0-9]*\|", line))
    added = 0
    failed = 0
    rids = re.findall(r"^  R([0-9]+):", gaps_text, flags=re.M)
    for rid in rids:
        # grep -m1 "^  R${RID}:" + sed "s/^  R${RID}: //"
        line_match = re.search(rf"^  R{rid}:.*$", gaps_text, flags=re.M)
        if not line_match:
            continue
        full_line = line_match.group(0)
        prefix = f"  R{rid}: "
        line_content = full_line[len(prefix):] if full_line.startswith(prefix) else full_line
        nrows += 1
        nq = nrows
        out = t / "06_qa" / f"_ruling-{rid}.md"
        prompt_file = t / "06_qa" / f"_ruling-{rid}.prompt.md"
        _write_ruling_prompt(ctx, rid, line_content, prompt_file)
        ok = 0
        for _try in (1, 2):
            _suppressed_call_run(ctx, ctx.roster.utility, str(prompt_file), str(out),
                               str(brief))
            if not out.is_file():
                continue
            out_text = out.read_text(encoding="utf-8", errors="replace")
            # Accept only a single QG line that carries this ruling's citation.
            if any(line == "SKIP|publish" for line in out_text.splitlines()):
                ok = 2
                break
            if (any(re.search(rf"\(R{rid}\)[ \t\v\f\r]*$|\(R{rid}[,)]", line)
                    for line in out_text.splitlines())
                    and re.search(r"^Q[0-9]+\|QG\|", out_text, flags=re.M)):
                # A citation alone does not test a ruling. When the ruling pins an English
                # rendering, the question must name it: "Is Laura's address formal? (R33)"
                # cites R33 and would pass a text that says "Monsieur".
                if _silence_both_rc("ruling-quoted", [str(out), rid, str(brief)]) != 0:
                    print(f"  R{rid}: generated question cites the ruling but does not quote its pinned rendering", file=sys.stderr)
                    continue
                ok = 1
                break
        nq_id = f"{nq:02d}"
        if ok == 2:
            # The model waived this ruling for publish: record it in the
            # publish list so the waive is durable, not just a transcript
            # note. The publish list is consumed by rulings-check, pick and the
            # sweep — a waived ruling must be waived there too.
            if not pl.is_file():
                pl.parent.mkdir(parents=True, exist_ok=True)
                pl.write_text("", encoding="utf-8")
            existing = pl.read_text(encoding="utf-8").splitlines()
            if f"R{rid}" not in existing:
                with open(pl, "a", encoding="utf-8") as fh:
                    fh.write(f"R{rid}\n")
            print(f"  R{rid} -> waived for publish (recorded in {pl.name})")
            nrows -= 1
        elif ok == 1:
            # Renumber to the next free id so the set stays consecutive.
            out_text = out.read_text(encoding="utf-8", errors="replace")
            lines = out_text.splitlines(keepends=True)
            renumbered = []
            for line in lines:
                renumbered.append(re.sub(r"^Q[0-9]+\|[ \t\v\f\r]*", f"Q{nq_id}|", line))
            with open(qfile, "a", encoding="utf-8") as fh:
                fh.writelines(renumbered)
            added += 1
            print(f"  R{rid} -> Q{nq_id}")
        else:
            failed += 1
            print(f"  R{rid}: no usable question after 2 attempts", file=sys.stderr)
            nrows -= 1
        try:
            out.unlink()
        except Exception:
            pass
        try:
            prompt_file.unlink()
        except Exception:
            pass
    if _silence_both_rc("check-questions", [str(qfile)]) != 0:
        print("rulings: FAIL - the merged question set is malformed", file=sys.stderr)
        raise SystemExit(2)
    if failed > 0:
        print(f"rulings: {added} written, {failed} failed - re-run rulings, or mark those lines 'waived: <reason>'", file=sys.stderr)
        raise SystemExit(2)
    print(f"rulings: {added} question(s) written to {qfile} - review, then approve")


def _write_ruling_prompt(ctx, rid, line_content, prompt_file):
    """`sed -e "s|<n>|$RID|g" -e "s|<line>|$LINE|" prompts/ruling-question.md > PROMPT`"""
    src = (ctx.root / "prompts" / "ruling-question.md").read_text(encoding="utf-8")
    lines = src.splitlines(keepends=True)
    out_lines = []
    for line in lines:
        line = line.replace("<n>", rid)
        line = line.replace("<line>", line_content, 1)
        out_lines.append(line)
    Path(prompt_file).write_text("".join(out_lines), encoding="utf-8")
