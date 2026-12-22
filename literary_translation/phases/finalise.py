"""critique / polish / publish — winner finalisation (ported from bin/translation).

Byte-for-byte ports of the three phases in the shell pipeline:
  - critique: independent critic runs merged into an approved polish list
  - polish:   re-translate the approved list passages, regress, auto-repair once
              (regression or change-review FAIL)
  - publish:  regression + four gates (protected tokens, reader probe, shadow
              consensus, calibrated idiom audit) and the audit.md finale

Everything is faithful to the shell pipeline: scores.py is this repository's
own deterministic check suite, so every subcommand the shell uses is available
(drop-critique, check-foreword, gate-status, ...).
"""
from __future__ import annotations

import contextlib
import difflib
import io
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import approvals, checks, deps, helpers, call, scores
from .. import roster as roster_mod
from ._registry import register

RX_P_ENTRY = r"^P[0-9]+\|"


def _stderr(msg):
    print(msg, file=sys.stderr)


def _stamp_has_paths(stamp, paths):
    """True when every path is recorded in the stamp (not just unchanged)."""
    try:
        data = json.loads(Path(stamp).read_text(encoding="utf-8"))
        keys = {deps.dep_key(str(k)) for k in data} if isinstance(data, dict) else set()
    except Exception:
        return False
    return all(deps.dep_key(str(p)) in keys for p in paths)


# --------------------------------------------------------------------------
# idiom-audit <alias>
# --------------------------------------------------------------------------

def _idiom_fixture_dir():
    return Path(__file__).resolve().parent.parent / "data" / "idiom"


def _idiom_safe(model):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", model) or "model"


def _idiom_judges(ctx):
    """The audit's independent judges: panel models, never the critic.

    Two voices are the point: the defect this gate exists for is one reader's
    blind spot. A judge from a producer's family is judging work its own family
    may have produced, so it is excluded unless single-model mode waives the
    independence guards (loudly, and publish is refused there anyway).
    """
    critic_models = {m for m in (ctx.roster.critic, ctx.roster.critic2) if m}
    judges = []
    for name in ctx.roster.judges:
        model = ctx.roster.engine_model(name)
        if not ctx.roster.single_mode:
            if model in critic_models:
                continue
            if ctx.roster.family_conflicts(model):
                continue
        if model not in judges:
            judges.append(model)
    return judges


def _idiom_hash(path):
    return approvals.sha256_of(Path(path))


@register("idiom-audit")
def idiom_audit(ctx, args):
    """Calibrated, two-judge audit of the whole candidate for stiff English and
    calques. Writes 07_fixes/idiom/audit.md, the gate publish reads."""
    t = ctx.t
    alias = args[0] if args else ""
    if not alias:
        print(f"idiom-audit needs the winner alias: literary-translation {ctx.textslug} idiom-audit <alias>")
        raise SystemExit(1)
    src = ctx.src_file()
    if not src:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    cand = t / "05_pass2" / f"{alias}.md"
    if not cand.is_file():
        print(f"missing {cand}")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"

    judges = _idiom_judges(ctx)
    minimum = 1 if ctx.roster.single_mode else 2
    if len(judges) < minimum:
        print("idiom-audit refused: the roster supplies "
              f"{len(judges)} independent judge(s); {minimum} required", file=sys.stderr)
        print("  judges must be panel models and must not be the critic; "
              "add a judge to JUDGES", file=sys.stderr)
        raise SystemExit(2)
    if ctx.roster.single_mode:
        print("idiom-audit: [SINGLE MODE] one judge; the audit is not a certification "
              "(publish is refused)", file=sys.stderr)

    prompt = "prompts/idiom-audit.md"
    prompt_path = Path(ctx.root) / prompt
    if not prompt_path.is_file():
        print(f"idiom-audit refused: missing {prompt}", file=sys.stderr)
        raise SystemExit(1)
    fx = _idiom_fixture_dir()
    fixtures = {
        "calib": (fx / "calib.src.md", fx / "calib.md", fx / "calib.key"),
        "regression": (fx / "regression.src.md", fx / "regression.md", fx / "regression.key"),
    }
    for name, (fsrc, ftgt, fkey) in fixtures.items():
        for p in (fsrc, ftgt, fkey):
            if not p.is_file():
                print(f"idiom-audit refused: missing calibration fixture {p}", file=sys.stderr)
                raise SystemExit(1)

    idiom_dir = t / "07_fixes" / "idiom"
    idiom_dir.mkdir(parents=True, exist_ok=True)
    audit = idiom_dir / "audit.md"
    # A failed re-run must not leave the previous audit able to publish a new
    # candidate; the header would be stale, but deleting it is unambiguous.
    try:
        audit.unlink()
    except FileNotFoundError:
        pass

    calib_dir = idiom_dir / "calib"
    calib_dir.mkdir(parents=True, exist_ok=True)
    calib_lines = ["# Idiom calibration", "",
                   f"prompt-sha: {_idiom_hash(prompt_path)}"]
    for key, fname in (("calib-sha", "calib.md"), ("calib-key-sha", "calib.key"),
                       ("regression-sha", "regression.md"),
                       ("regression-key-sha", "regression.key")):
        calib_lines.append(f"{key}: {_idiom_hash(fx / fname)}")
    for j in judges:
        calib_lines.append(f"judge: {j}")
    regen = os.environ.get("IDIOM_AUDIT_REGEN", "0") == "1"
    calib_inputs = [str(prompt_path)]
    calib_files = []
    for fixture, (fsrc, ftgt, fkey) in fixtures.items():
        calib_inputs += [str(fsrc), str(ftgt), str(fkey)]
        for j in judges:
            calib_files.append(str(calib_dir / f"{fixture}-{_idiom_safe(j)}.md"))
    calib_stamp = t / ".deps" / "idiom-calib.json"
    reuse_calib = False
    if (not regen and calib_stamp.is_file()
            and all(Path(p).is_file() for p in calib_files)
            and _stamp_has_paths(calib_stamp, [*calib_inputs, *calib_files])
            and not deps.dep_stale(ctx, "idiom-calib", *calib_inputs, *calib_files)):
        reuse_calib = True
        for fixture, (fsrc, ftgt, fkey) in fixtures.items():
            for j in judges:
                out = calib_dir / f"{fixture}-{_idiom_safe(j)}.md"
                rc = checks.run_scores("idiom-calib", [str(out), str(fkey), str(ftgt),
                                                       "--label", f"{fixture} {j}"])
                if rc != 0:
                    reuse_calib = False
                    break
            if not reuse_calib:
                break
    if reuse_calib:
        print("idiom-audit: reusing current calibration verdicts (no model call)")
        for fixture in fixtures:
            for j in judges:
                calib_lines.append(f"{fixture}: {j} PASS")
        failed = False
    else:
        calib_stamp.unlink(missing_ok=True)
        failed = False
        for fixture, (fsrc, ftgt, fkey) in fixtures.items():
            for j in judges:
                out = calib_dir / f"{fixture}-{_idiom_safe(j)}.md"
                # A judge is a sampling process, not a function: the same model on
                # the same fixture can pass 8/8 on one draw and miss one item on the
                # next (Qwen did exactly that, minutes apart, on an unchanged file).
                # A single-sample all-or-nothing gate therefore fails a competent
                # judge at random - at 90% per-item recall, P(all 8) is only ~0.43.
                # Give a failing draw a second sample before judging the judge; the
                # recording is the LAST draw, so the header describes the file that
                # survives and a judge cannot pass on a discarded attempt's text.
                rc = 0
                for _attempt in (1, 2):
                    call.run(ctx, j, prompt, str(out), str(fsrc), str(ftgt),
                             purpose="retry" if _attempt > 1 else None)
                    rc = checks.run_scores("idiom-calib", [str(out), str(fkey), str(ftgt),
                                                           "--label", f"{fixture} {j}"])
                    if rc == 0:
                        break
                    if _attempt == 1:
                        print(f"idiom-calib: {fixture} {j} missed on the first sample; "
                              f"taking a second, as the panel does for a contested verdict")
                calib_lines.append(f"{fixture}: {j} {'PASS' if rc == 0 else 'FAIL'}")
                if rc != 0:
                    failed = True
        if failed:
            (idiom_dir / "calib.md").write_text("\n".join(calib_lines) + "\n", encoding="utf-8")
            print("idiom-audit refused: calibration failed; no gating audit was written", file=sys.stderr)
            print(f"  see {idiom_dir / 'calib.md'} and the per-run outputs in {calib_dir}", file=sys.stderr)
            raise SystemExit(1)
        deps.dep_record_required(ctx, "idiom-calib", *calib_inputs, *calib_files)
    (idiom_dir / "calib.md").write_text("\n".join(calib_lines) + "\n", encoding="utf-8")
    print(f"idiom-audit: calibration PASS for {len(judges)} judge(s)")

    runs = []
    runs_dir = idiom_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_files = [str(runs_dir / f"{_idiom_safe(j)}.md") for j in judges]
    run_inputs = [str(prompt_path), str(src), str(cand), str(brief)]
    runs_stamp = t / ".deps" / "idiom-runs.json"
    reuse_runs = False
    if (not regen and runs_stamp.is_file()
            and all(Path(p).is_file() for p in run_files)
            and _stamp_has_paths(runs_stamp, [*run_inputs, *run_files])
            and not deps.dep_stale(ctx, "idiom-runs", *run_inputs, *run_files)):
        tmp_body = idiom_dir / "audit.body.tmp.md"
        with contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            rc = checks.run_scores("idiom-merge", [str(cand), str(tmp_body), *run_files])
        tmp_body.unlink(missing_ok=True)
        if rc == 0:
            reuse_runs = True
    if reuse_runs:
        runs = list(run_files)
        print(f"idiom-audit: reusing {len(runs)} cached audit run(s) for unchanged target (no model call)")
    else:
        runs_stamp.unlink(missing_ok=True)
        for j in judges:
            out = runs_dir / f"{_idiom_safe(j)}.md"
            call.run(ctx, j, prompt, str(out), str(src), str(cand), str(brief))
            runs.append(str(out))
        deps.dep_record_required(ctx, "idiom-runs", *run_inputs, *run_files)
    body = idiom_dir / "audit.body.md"
    checks.run_scores_or_exit("idiom-merge", [str(cand), str(body)] + runs)

    head = [
        "# Idiom audit",
        f"target: 05_pass2/{alias}.md",
        f"target-sha: {_idiom_hash(cand)}",
        f"prompt-sha: {_idiom_hash(prompt_path)}",
        f"calib-sha: {_idiom_hash(fx / 'calib.md')}",
        f"calib-key-sha: {_idiom_hash(fx / 'calib.key')}",
        f"regression-sha: {_idiom_hash(fx / 'regression.md')}",
        f"regression-key-sha: {_idiom_hash(fx / 'regression.key')}",
    ]
    for j in judges:
        head.append(f"judge: {j}")
        head.append(f"calib: {j} PASS")
        head.append(f"regression: {j} PASS")
    head.append("---")
    body_text = body.read_text(encoding="utf-8") if body.is_file() else ""
    audit.write_text("\n".join(head) + "\n" + body_text, encoding="utf-8")
    body.unlink(missing_ok=True)
    n = sum(1 for line in body_text.splitlines() if line.startswith("IDIOM"))
    print(f"idiom-audit: {n} finding(s) from {len(judges)} judge(s) -> {audit}")

    critique = t / "07_fixes" / "critique.md"
    disp = idiom_dir / "dispositions.md"
    if critique.is_file():
        qfile = t / "06_qa" / "questions-quality.md"
        link_args = [str(audit), str(critique), str(brief), "--out", str(disp)]
        if qfile.is_file():
            link_args += ["--questions", str(qfile)]
        checks.run_scores("idiom-link", link_args)
    return 0


# --------------------------------------------------------------------------
# critique <alias> [--no-carry]
# --------------------------------------------------------------------------

@register("critique")
def critique(ctx, args):
    t = ctx.t
    alias = args[0] if args else ""
    if not alias:
        print(f"critique needs the winner alias: literary-translation {ctx.textslug} critique <alias> [--no-carry] [--reuse]")
        raise SystemExit(1)
    flags = set(args[1:])
    carry = "" if "--no-carry" in flags else "1"
    reuse = "--reuse" in flags
    src = ctx.src_file()
    if not src:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    cand = t / "05_pass2" / f"{alias}.md"
    if not cand.is_file():
        print(f"missing {cand}")
        raise SystemExit(1)
    qfile = t / "06_qa" / "questions-quality.md"
    critique_dir = t / "07_fixes" / "_critique"
    critique_dir.mkdir(parents=True, exist_ok=True)
    critique_md = t / "07_fixes" / "critique.md"
    critique_sha = t / "07_fixes" / "critique.sha"
    # Monotonic union: carry the previously approved list forward when it was
    # drafted against THIS candidate (sha match) and is still the approved artefact.
    carry_args = []
    carried_n = 0
    if carry and critique_md.is_file() and critique_sha.is_file() \
       and critique_sha.read_text(encoding="utf-8").strip() == approvals.sha256_of(cand) \
       and approvals.is_approved(ctx, "07_fixes/critique.md"):
        carry_args = ["--carry", str(critique_md)]
        carried_n = sum(1 for line in critique_md.read_text(encoding="utf-8").splitlines()
                        if re.match(RX_P_ENTRY, line))
        print("critique: carrying the previously approved list forward")
    elif carry and critique_md.is_file():
        print(f"critique: note - not carrying the previous list (unapproved or drafted against a different {alias})")
    car_args = [str(src), str(cand), str(brief), str(glos)]
    ucp = t / "02_brief" / "ucp-list.md"
    if ucp.is_file():
        car_args.append(str(ucp))
    # The approved question set is binding: a QG question may pin an English
    # rendering, and a critique that rewrites it turns a passing question contested.
    if qfile.is_file():
        car_args.append(str(qfile))
    # An external reader's report (annotated-target style) is a first-class critic
    # input: the report's items are evidence to place in the scans.
    rr = t / "07_fixes" / "reader-report.md"
    if rr.is_file():
        car_args.append(str(rr))
        print(f"critique: reader's report attached ({rr})")
    runs = []
    critique_inputs = [*car_args, str(ctx.root / "prompts" / "critique.md")]
    # The idiom audit's findings are appended to the merged list below, so the
    # audit is an input of this phase like any other: recorded in the stamp, a
    # late edit stales it and the resume re-merges instead of approving a list
    # the audit has moved past. Only paths that exist are recorded (the same
    # rule as the polish stamp): a pre-audit list stays checkable, and a run
    # that never audited is refused at publish by the idiom gate itself.
    audit_md = t / "07_fixes" / "idiom" / "audit.md"
    if audit_md.is_file():
        critique_inputs.append(str(audit_md))
    critique_stamp = t / ".deps" / "critique.json"
    if reuse:
        # Re-merge stored samples without a model call. The merge is deterministic;
        # a fix to the merge must not need a fresh (paid) sample, and a stored run
        # that no longer matches the candidate is refused rather than half-used.
        for i in range(1, ctx.roster.critique_runs + 1):
            out = critique_dir / f"run-{i}.md"
            if not out.is_file():
                print(f"critique --reuse: missing {out}; run critique without --reuse to take a sample")
                raise SystemExit(1)
            runs.append(str(out))
        if ctx.roster.critic2:
            out = critique_dir / "run-extra.md"
            if out.is_file():
                runs.append(str(out))
        print(f"critique: reusing {len(runs)} existing run(s); no model call")
    else:
        expected = [critique_dir / f"run-{i}.md"
                    for i in range(1, ctx.roster.critique_runs + 1)]
        if ctx.roster.critic2:
            extra = critique_dir / "run-extra.md"
            if extra.is_file():
                expected.append(extra)
        auto_reuse = False
        if (expected and os.environ.get("CRITIQUE_REGEN", "0") != "1"
                and all(p.is_file() for p in expected)
                and critique_stamp.is_file()
                and _stamp_has_paths(critique_stamp,
                                     [*critique_inputs, *[str(p) for p in expected]])
                and not deps.dep_stale(ctx, "critique", *critique_inputs,
                                       *[str(p) for p in expected])):
            auto_reuse = True
            for p in expected:
                with contextlib.redirect_stdout(io.StringIO()), \
                     contextlib.redirect_stderr(io.StringIO()):
                    rc = checks.run_scores("check-critique", [str(p), str(cand)])
                if rc != 0:
                    auto_reuse = False
                    break
        if auto_reuse:
            runs = [str(p) for p in expected]
            print(f"critique: reusing {len(runs)} cached run(s) for unchanged inputs; no model call")
        else:
            for i in range(1, ctx.roster.critique_runs + 1):
                out = critique_dir / f"run-{i}.md"
                rc = helpers.model_call(ctx, ctx.roster.critic, "critique", str(out), *car_args)
                if rc != 0:
                    # The primary critic is unguarded in the shell (set -e kills the run
                    # with the model_call rc, so a timeout keeps its own code).
                    raise SystemExit(rc)
                runs.append(str(out))
            if ctx.roster.critic2:
                out = critique_dir / "run-extra.md"
                if helpers.model_call(ctx, ctx.roster.critic2, "critique", str(out), *car_args) != 0:
                    _stderr(f"critique: WARNING - secondary critic {ctx.roster.critic2} failed; union continues without it")
                    try:
                        out.unlink()
                    except Exception:
                        pass
                if out.is_file():
                    runs.append(str(out))
            if runs:
                deps.dep_record_required(ctx, "critique", *critique_inputs, *runs)
    if len(runs) < 1:
        if ctx.roster.critique_runs < 1 and not ctx.roster.critic2:
            # CRITIC_RUNS=0 with no secondary critic is a configuration gap,
            # not a provider failure: name it instead of blaming the engine.
            _stderr("critique: CRITIC_RUNS=0 and no secondary critic configured "
                    "(CRITIC2) - no critic ran at all; set CRITIC_RUNS>=1 or "
                    "configure CRITIC2")
        else:
            _stderr("critique: every critic run failed (provider/content filter?)")
        raise SystemExit(1)
    # Shape check per run (quote must exist in the candidate, French cited, P1..Pn).
    for r in runs:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = checks.run_scores("check-critique", [r, str(cand)])
        if rc != 0:
            if reuse:
                _stderr(f"critique --reuse: {Path(r).name} does not match the candidate "
                        "(its quotes are not all present); refusing a stale sample")
                raise SystemExit(2)
            _stderr(f"critique: WARNING - {Path(r).name} failed format checks")
    if len(runs) > 1 or carry_args:
        # Merge into a temp file and move the result over critique.md. The
        # merge must not carry itself as an input, so the output is a distinct
        # path; the prior approved list is the --carry seed.
        merged = critique_dir / "merged.tmp.md"
        checks.run_scores_or_exit("merge-critique", [*carry_args, str(merged)] + runs)
        merged.replace(critique_md)
    else:
        lines = []
        for line in Path(runs[0]).read_text(encoding="utf-8").splitlines():
            if not line.startswith("RR<<"):
                lines.append(line)
        critique_md.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    # Phantom findings never reach the fixer: every entry must quote an English
    # span locatable in the candidate (docs/similar-projects-review.md,
    # candidate 4). Each drop prints with its reason; the list stays approvable
    # either way - this tightens what the polish list may ask for, never what
    # it may refuse. An rc!=0 here means the inputs could not be read: the list
    # is left exactly as generated and check-critique below still warns.
    if checks.run_scores("drop-unlocated", [str(critique_md), str(cand)]) != 0:
        _stderr("critique: WARNING - quote validation could not run; the list "
                "is unvalidated (check-critique below still warns)")
    # Reader-report dispositions: every report item must be accounted for.
    if rr.is_file():
        disp = t / "07_fixes" / "report-dispositions.md"
        if disp.is_file():
            rc = checks.run_scores("report-dispositions", ["--carry", str(disp), str(rr), str(disp)] + runs)
        else:
            rc = checks.run_scores("report-dispositions", [str(rr), str(disp)] + runs)
        if rc != 0:
            _stderr("critique: report items without a disposition - re-run critique for fresh samples, or add the missing RR<<n>> lines to 07_fixes/report-dispositions.md and re-run")
            raise SystemExit(1)
        print(f"report dispositions in {disp}")
    # Shape check on the merged list (warns only). A QG or brief pin outranks an
    # editorial entry, so drop conflicts first (recording each drop) instead of
    # presenting a list that polish cannot apply without breaking an approved pin.
    qg_args = []
    if qfile.is_file():
        drop_args = [str(critique_md), "--questions", str(qfile), "--candidate", str(cand)]
        if brief.is_file():
            drop_args += ["--brief", str(brief)]
        checks.run_scores("drop-critique", drop_args)
        qg_args = ["--questions", str(qfile)]
    # The idiom audit is a separate reader's findings. Every finding that is not
    # ruled by an approved pin must become a real polish entry, appended by
    # machine: a critic cannot silently drop another reader's finding, and an
    # operator approving the list is approving every one of them.
    audit = t / "07_fixes" / "idiom" / "audit.md"
    disp = t / "07_fixes" / "idiom" / "dispositions.md"
    audit_args = []
    audit_count = 0
    if audit.is_file():
        link_args = [str(audit), str(critique_md), str(brief), "--out", str(disp)]
        if qfile.is_file():
            link_args += ["--questions", str(qfile)]
        if checks.run_scores("idiom-link", link_args) != 0:
            _stderr("critique: the idiom audit could not be linked; refusing to approve a list "
                    "that may drop a finding")
            raise SystemExit(2)
        scores = checks.load_scores()
        arows, aerrs = scores.parse_idiom_audit(str(audit))
        if aerrs:
            for e in aerrs:
                _stderr("critique: " + e)
            raise SystemExit(2)
        drows, derrs = scores.parse_idiom_dispositions(str(disp))
        if derrs:
            for e in derrs:
                _stderr("critique: " + e)
            raise SystemExit(2)
        open_ids = {n for n, status, _target in drows if status == "OPEN"}
        by_id = {n: (span, source, verdict, reason, direction)
                 for n, span, source, verdict, reason, direction in arows}
        if open_ids:
            text = critique_md.read_text(encoding="utf-8")
            lines = text.splitlines()
            last = max((i for i, line in enumerate(lines) if re.match(RX_P_ENTRY, line)),
                       default=len(lines))
            added = []
            for n in sorted(open_ids):
                span, source, verdict, reason, direction = by_id[n]
                body = (f'"{span}" vs {source} - {reason}; direction: {direction} '
                        f"[audit: IDIOM{n:02d}]")
                added.append(f"P0|UNIDIOMATIC COLLOCATION|{body}")
            # Number after the last existing entry, not from the count of open ids.
            existing = [int(re.match(r"^P(\d+)", line).group(1))
                        for line in lines if re.match(RX_P_ENTRY, line)]
            start = max(existing, default=0)
            fixed = []
            for i, line in enumerate(added, 1):
                fixed.append(re.sub(r"^P0", f"P{start + i}", line, count=1))
            lines[last + 1:last + 1] = fixed
            critique_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
            audit_count = len(fixed)
            print(f"critique: appended {audit_count} idiom finding(s) from the audit")
            # An appended entry is only as real as its quote: if the audit's own
            # span is not locatable in the candidate, the entry is dropped here
            # and the finding stays OPEN - the closure check below then refuses
            # the list instead of presenting a phantom instruction. Note the
            # closure check alone would NOT catch a surviving phantom: a present
            # entry carries the span in its body, so it reads as FIXED whatever
            # the candidate says. rc != 0 means validation could not run: warn
            # as at the intake seam above - the list still faces check-critique.
            if checks.run_scores("drop-unlocated", [str(critique_md), str(cand)]) != 0:
                _stderr("critique: WARNING - quote validation could not run on the "
                        "appended entries; the list is unvalidated (check-critique "
                        "below still warns)")
        # Update dispositions now that the entries exist.
        if checks.run_scores("idiom-link", link_args) != 0:
            _stderr("critique: could not record the idiom dispositions after appending")
            raise SystemExit(2)
        audit_args = ["--idiom-audit", str(audit)]
    # The merge caps only fresh entries (12 per union); the carried list is kept
    # whole, so the list length can legitimately be carried + 12 + appended.
    audit_cap = 12 + carried_n + (audit_count if audit_count else 0)
    # Format problems have always warned here (the operator reviews the list);
    # an unclosed audit finding is different: it is fatal, because the list is
    # the only path from finding to fix.
    rc = checks.run_scores("check-critique", [str(critique_md), str(cand), "--max", str(audit_cap)]
                           + qg_args)
    check_fail = t / ".deps" / "critique-check-fail"
    if rc != 0:
        _stderr("critique: WARNING - the merged polish list failed format checks; fix or regenerate before approving")
        # `run` auto-approves this list (human sign-off waived) only after a
        # passing check: the warning is an operator stop in full-auto, not a
        # sign-off. The marker is the deterministic handoff; cleared below on
        # a passing check so a stale failure cannot block a later approval.
        try:
            check_fail.parent.mkdir(parents=True, exist_ok=True)
            check_fail.write_text("check-critique FAIL\n", encoding="utf-8")
        except OSError:
            pass
    else:
        try:
            check_fail.unlink(missing_ok=True)
        except OSError:
            pass
    if audit_args:
        closure_args = [str(audit), str(critique_md), str(brief)]
        if qfile.is_file():
            closure_args += ["--questions", str(qfile)]
        if checks.run_scores("idiom-closure", closure_args) != 0:
            _stderr("critique: the merged list does not close every idiom finding; refusing "
                    "to present a list that would publish with an OPEN finding")
            raise SystemExit(2)
    sha = approvals.sha256_of(cand)
    critique_sha.write_text(sha + "\n", encoding="utf-8")
    print(f"polish list in {critique_md} (union of {len(runs)} run(s); bound to {cand} @ {sha[:12]})")
    print(f"review it, then: literary-translation {ctx.textslug} approve 07_fixes/critique.md")
    return 0


# --------------------------------------------------------------------------
# polish <alias> [--reuse|--recheck]
# --------------------------------------------------------------------------

def _count_p_entries(path):
    try:
        return sum(1 for line in Path(path).read_text(encoding="utf-8").splitlines()
                   if re.match(RX_P_ENTRY, line))
    except Exception:
        return 0


def _critique_keys(path):
    """Normalized identity keys of the P-entry lines in a re-critique file, for
    the refinement loop's recurring-objection detection (docs/similar-projects-
    review.md, candidate 1). An unreadable file yields no keys: the loop then
    sees no findings this round, exactly as before - never a guessed match."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except Exception:
        return []
    return [scores.objection_key(line) for line in lines if re.match(RX_P_ENTRY, line)]


def _carried_sections(old_text):
    """Extract operator-written report sections (hand-edits, final verification)
    from a previous report. Regeneration (e.g. by --recheck) must never silently
    drop an operator's provenance notes."""
    if not old_text:
        return ""
    try:
        parts = re.split(r"\n(?=## )", old_text)
    except Exception:
        return ""
    carried = []
    for part in parts:
        first = part.strip().splitlines()[0] if part.strip() else ""
        if first.startswith("## hand-edits") or first.startswith("## final verification"):
            carried.append(part.strip())
    return "\n\n".join(carried)


def _carried_sections_of(path):
    """Same as _carried_sections, with the read guarded: an unreadable (or
    unreadable-in-this-run) previous report must not crash the re-verification."""
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return ""
    return _carried_sections(text)


def _polish_report_text(ctx, alias, p, vout, repaired, advisory_ran, rc_adv, advisory, report_path,
                        loop_info=None, review_repaired=0):
    """Build the polish-report text. ``report_path`` carries the previous report:
    any operator-written sections (hand-edits / final verification) are carried
    forward verbatim. ``loop_info`` (the refinement loop's per-round history)
    replaces the single-cycle "cycles" wording when the loop ran; when it is
    None the wording is byte-identical to the single-cycle report."""
    t = ctx.t
    cand = t / "05_pass2" / f"{alias}.md"
    p_file = t / "05_pass2" / f"{p}.md"
    diff_text = _diff_text(cand, p_file)
    hunks = sum(1 for line in diff_text.splitlines() if line.startswith("@@"))
    buf = io.StringIO()

    def echo_out(line=""):
        buf.write(line + "\n")

    echo_out(f"# Polish report: {alias}")
    echo_out()
    echo_out("## regression")
    buf.write(vout)
    buf.write("\n")
    echo_out("## change-review flags")
    review_flags = t / "07_fixes" / "_hot" / f"{p}.review-flags.md"
    if review_flags.is_file() and review_flags.stat().st_size > 0:
        buf.write(review_flags.read_text(encoding="utf-8"))
    else:
        echo_out("(no change-review flags recorded)")
    echo_out()
    echo_out("## FIXLOG")
    fixlog = t / "07_fixes" / f"{alias}.fixlog.md"
    if fixlog.is_file():
        buf.write(fixlog.read_text(encoding="utf-8"))
    repair_file = t / "07_fixes" / f"{p}.repair.md"
    if repair_file.is_file():
        echo_out()
        echo_out("## auto-repair FIXLOG (one pass after a failed regression)")
        rx_fix = re.compile(r"^[#>*_ ]*FIXLOG")
        started = False
        for line in repair_file.read_text(encoding="utf-8").splitlines():
            if not started and rx_fix.search(line):
                started = True
            if started:
                buf.write(line + "\n")
    review_repair_file = t / "07_fixes" / f"{p}.review-repair.md"
    if review_repaired == 1 and review_repair_file.is_file():
        echo_out()
        echo_out("## change-review auto-repair FIXLOG (one targeted pass after a "
                 "FAIL or CONTESTED change review)")
        rx_fix = re.compile(r"^[#>*_ ]*FIXLOG")
        started = False
        for line in review_repair_file.read_text(encoding="utf-8").splitlines():
            if not started and rx_fix.search(line):
                started = True
            if started:
                buf.write(line + "\n")
    echo_out()
    echo_out("## cycles")
    if loop_info is None:
        echo_out("cycles: 1 (single-cycle cap; -P is never auto-reworked a second time)")
        new_file = t / "07_fixes" / f"{p}.recrit-new.md"
        if not advisory_ran:
            echo_out("advisory re-critique: skipped (regression unclean, --reuse, POLISH_ADVISORY=0, or --recheck)")
        elif rc_adv == 0 and new_file.is_file() and any(re.match(RX_P_ENTRY, line) for line in new_file.read_text(encoding="utf-8").splitlines()):
            echo_out(f"advisory re-critique: {_count_p_entries(new_file)} new, unsatisfied finding(s), NOT applied:")
            buf.write(new_file.read_text(encoding="utf-8"))
        elif rc_adv == 1:
            echo_out("advisory re-critique: none (clean)")
        else:
            echo_out("advisory re-critique: incomplete (see stderr above) - not applied")
    else:
        # Refinement loop (plan item 1): per-round history — findings and diff
        # per round — so nothing is silently dropped. The stop reason is stated
        # on the cycles line so the operator sees why the loop ended.
        li = loop_info
        echo_out(f"cycles: {len(li['history'])} (POLISH_MAX_ROUNDS={li['max_rounds']}; "
                 f"{li['rounds_applied']} rework(s) applied; stop: {li['stop']})")
        for e in li["history"]:
            if e["rc_adv"] == 1:
                echo_out(f"round {e['round']}: re-critique clean (no new findings)")
            elif e["rc_adv"] == 2:
                echo_out(f"round {e['round']}: re-critique incomplete - not treated as clean")
            elif e["applied"]:
                echo_out(f"round {e['round']}: {e['findings']} new, unsatisfied finding(s); "
                         f"rework applied (regression rc {e['rc_reg']})")
                if e["diff"]:
                    echo_out(f"round {e['round']} diff (previous -P -> reworked -P):")
                    echo_out(e["diff"])
            elif e.get("review_fail"):
                echo_out(f"round {e['round']}: {e['findings']} new, unsatisfied finding(s); "
                         f"rework change review FAILED - kept last clean -P")
            elif e["rc_reg"] is not None:
                echo_out(f"round {e['round']}: {e['findings']} new, unsatisfied finding(s); "
                         f"rework regression unclean (rc {e['rc_reg']}) - kept last clean -P")
            elif e.get("deadlock"):
                echo_out(f"round {e['round']}: {e['findings']} new, unsatisfied finding(s); "
                         f"DEADLOCK - repeats round {e['deadlock']['matches_round']}'s finding "
                         f"(\"{e['deadlock']['preview']}\") - kept last clean -P for human review")
            else:
                echo_out(f"round {e['round']}: {e['findings']} new, unsatisfied finding(s); not reworked")
    echo_out()
    echo_out("## diff (unpolished -> polished)")
    buf.write(diff_text)
    echo_out()
    n_ent = _count_p_entries(t / "07_fixes" / "critique.md")
    extra = ""
    if repaired == 1:
        extra = " (one auto-repair pass ran)"
    if review_repaired == 1:
        extra = f"{extra} (one change-review auto-repair pass ran)"
    if advisory > 0:
        extra = f"{extra} ({advisory} advisory finding(s), not applied)"
    if loop_info is None:
        echo_out(f"changed hunks: {hunks}; polish-list entries: {n_ent}; cycles: 1 (single-cap){extra}")
    else:
        echo_out(f"changed hunks: {hunks}; polish-list entries: {n_ent}; "
                 f"cycles: {len(loop_info['history'])} ({loop_info['rounds_applied']} reworked, "
                 f"cap {loop_info['max_rounds']}){extra}")
    if report_path.is_file():
        carried = _carried_sections_of(report_path)
        if carried:
            buf.write("\n" + carried + "\n")
    return buf.getvalue()


def _diff_text(cand, p_file):
    """Unified diff of the candidate against the polished version.

    difflib, not the `diff` binary — the polish report is a portable artefact
    (no external tool is required to produce it).
    """
    try:
        old = Path(cand).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        new = Path(p_file).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        return ""
    return "".join(difflib.unified_diff(old, new, fromfile=str(cand), tofile=str(p_file), lineterm="\n"))


def _refuse_change_review(t, p):
    """The shared change-review FAIL refusal: say what happened, what to fix
    and how to re-verify. Returns exit code 1. The stamp stays bound to this
    -P on purpose: publish then refuses with its own precise reason (the FAIL
    flags), not with a misleading stale-stamp error."""
    _stderr("polish refused: the change review FAILED - the -P introduces a flagged "
            "addition, overcorrection or loss (see 07_fixes/_hot/" + p +
            ".review-flags.md). Fix the flagged spans in 05_pass2/" + p +
            ".md, then re-run 'polish --recheck' to re-verify and re-bind the stamp.")
    return 1


def _polish_recheck(ctx, alias, p, src, qfile, brief, glos):
    """Verify an already-staged -P as it exists on disk.

    No fixer call, no re-staging, no auto-repair: the operator's hand-edits are
    exactly what the re-run is for. Mirrors the stamp/report/exit semantics of
    the normal polish flow, so the resulting artefact and refusal reasons are
    identical either way.
    """
    t = ctx.t
    report_path = t / "09_final" / "polish-report.md"
    cand = t / "05_pass2" / f"{alias}.md"
    p_file = t / "05_pass2" / f"{p}.md"
    (t / "07_fixes" / f"{p}.review-repair.md").unlink(missing_ok=True)
    helpers.clear_polished_verdicts(ctx, p)
    for d in ["05_pass2/_jury/gate", "05_pass2/_jury/align", "06_qa/factqa", "09_final"]:
        (t / d).mkdir(parents=True, exist_ok=True)
    print("polish --recheck: verifying the existing -P (no fixer call, no re-staging)")
    rc = 0
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = helpers.polish_regression(ctx, p, str(cand), str(src), str(qfile), str(brief), str(glos))
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
    vout = buf.getvalue().rstrip("\n")
    if helpers._is_provider_refusal(rc):
        _stderr(f"polish --recheck: a judge was refused ({helpers._refusal_why(rc)}); this "
                "is not a regression verdict. Configure an independent JUDGE_FALLBACK_MODEL "
                "(or resolve the refused input), then re-run.")
        return rc
    # Bind the regression to this exact -P (same rule as the normal flow).
    if rc == 0 or rc == 3:
        pdst = helpers.polish_dep_paths(ctx, p, str(cand), str(src), str(brief), str(glos))
        try:
            pd = deps.dep_paths(ctx, "polish", *pdst)
        except OSError as e:
            _stderr(f"polish: cannot record the polish stamp (roster file unwritable: {e}); publish will refuse")
            raise SystemExit(1)
        if checks.run_scores("dep-write", [str(t / ".deps" / "polish.json")] + pd) != 0:
            _stderr("polish: could not record the polish stamp; publish will refuse")
            raise SystemExit(1)
    else:
        try:
            (t / ".deps" / "polish.json").unlink()
        except Exception:
            pass
    report_text = _polish_report_text(ctx, alias, p, vout, 0, False, 0, 0, report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8")
    print(vout)
    print(f"polish report: {report_path}")
    if rc in (0, 3) and helpers.change_review_failed(t, p):
        return _refuse_change_review(t, p)
    if rc == 0:
        if helpers.change_review_contested(t, p):
            print("note: the change review still records a lone dissent - see the "
                  "report before adopting")
        print(f"review the diff; to adopt: approve 05_pass2/{p}.md  then  publish {alias}")
    elif rc == 3:
        print("CONTESTED: a lone dissent or split fact-QA remains (see the report).")
        print(f"the operator decides at approval: approve 05_pass2/{p}.md  then  publish {alias}")
    elif rc == 2:
        _stderr("polish: regression FAILED - publish will refuse. Fix the flagged "
                "passages, then re-run 'polish --recheck' (it verifies the -P as-is).")
    else:
        _stderr(f"polish --recheck: the regression check did not complete (rc={rc}); "
                "publish will refuse - see the error above for the failing step")
    return rc


# --------------------------------------------------------------------------
# refinement loop (item 1 of docs/quality-improvements-plan.md)
# --------------------------------------------------------------------------

def _polish_loop_knobs():
    """The refinement-loop knobs. POLISH_MAX_ROUNDS caps the re-critique/rework
    cycles (default 1 = the single-cycle cap; 2-3 as an opt-in). POLISH_MAX_CALLS
    caps the phase's model calls, mirroring RANK_MAX_CALLS (default 400). An
    invalid value is refused loudly rather than silently ignored: a typo'd cost
    knob must not turn into an unbounded loop or an unexpectedly cheap one."""
    rounds = 1
    raw = os.environ.get("POLISH_MAX_ROUNDS", "").strip()
    if raw:
        if not raw.isdigit() or int(raw) < 1:
            _stderr(f"polish: POLISH_MAX_ROUNDS must be a whole number >= 1 (got {raw!r})")
            raise SystemExit(1)
        rounds = int(raw)
    max_calls = roster_mod.RANK_MAX_CALLS_DEFAULT
    raw = os.environ.get("POLISH_MAX_CALLS", "").strip()
    if raw:
        if not raw.isdigit() or int(raw) < 1:
            # Same rule as POLISH_MAX_ROUNDS: a zero budget is either a typo or
            # a loop that may not rework at all - refuse loudly, never silently
            # spend nothing and report a cap that was never meant.
            _stderr(f"polish: POLISH_MAX_CALLS must be a whole number >= 1 (got {raw!r})")
            raise SystemExit(1)
        max_calls = int(raw)
    return rounds, max_calls


def _polish_calls_since(ctx, start):
    """Count this invocation's model calls (RUNLOG rows) made at or after
    ``start``. Mirrors pick.py's rank_calls(): both go through
    runlog.count_rows_since(), which filters by the writing process's run id so
    a concurrent run on another text — or an earlier resume attempt — cannot
    spend this phase's budget."""
    from .. import call, runlog
    return runlog.count_rows_since(ctx.root, start, call.process_run_id())


def _bind_polish_stamp(ctx, t, p, cand, src, brief, glos):
    """Bind the polish stamp to the current -P. A missing stamp makes publish
    refuse, so a failure to record it is a hard refusal, not a warning."""
    pdst = helpers.polish_dep_paths(ctx, p, str(cand), str(src), str(brief), str(glos))
    try:
        pd = deps.dep_paths(ctx, "polish", *pdst)
    except OSError as e:
        _stderr(f"polish: cannot record the polish stamp (roster file unwritable: {e}); publish will refuse")
        raise SystemExit(1)
    if checks.run_scores("dep-write", [str(t / ".deps" / "polish.json")] + pd) != 0:
        _stderr("polish: could not record the polish stamp; publish will refuse")
        raise SystemExit(1)


def _diff_text_str(old_text, new_path):
    """Unified diff of an in-memory previous -P against the on-disk new one.
    Same shape as _diff_text, but the left side is a string (the -P as it stood
    before the round's rework) so the per-round history shows what each round
    changed without writing a temp file."""
    try:
        old = old_text.splitlines(keepends=True)
        new = Path(new_path).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        return ""
    return "".join(difflib.unified_diff(old, new, fromfile="(previous -P)",
                                        tofile=str(new_path), lineterm="\n"))


def _polish_refine_loop(ctx, alias, p, src, qfile, brief, glos, cand, model,
                        rounds, max_calls, polish_start, rc_init, vout_init):
    """The bounded refinement loop. Re-critique the -P, and if the re-critique
    finds new, unsatisfied findings and the round/call budget remains, run the
    fixer on the -P (regression re-checked), then re-critique again; repeat.
    Stop conditions: a clean re-critique (rc 1), a recurring objection (a finding
    that survived its rework - further rounds cannot settle it, so a human decides),
    the round cap (POLISH_MAX_ROUNDS),
    the call budget (POLISH_MAX_CALLS), an unclean regression or change-review
    FAIL (keep the last clean -P), a failed fixer (keep the last clean -P), or
    an incomplete re-critique (never treated as clean). Returns (loop_info, rc, vout): the
    per-round history for the report, plus the FINAL regression's exit code and
    output (what the report's regression section and the stamp bind to).
    ``rc_init``/``vout_init`` are the initial regression's code/output: when the
    loop stops before any rework (clean re-critique, round cap, call budget),
    those stay the reported regression, because no reworked -P ever existed."""
    t = ctx.t
    p_file = t / "05_pass2" / f"{p}.md"
    recrit_new = t / "07_fixes" / f"{p}.recrit-new.md"
    history = []
    rounds_applied = 0
    past_keys = []  # (round, objection key) pairs from clean re-critiques; deadlock fuel
    rounds_cap = rounds - 1  # the initial cycle is round 1; reworks are rounds 2+
    stop = "clean re-critique"
    rc = rc_init
    vout = vout_init
    while True:
        # Re-critique the current -P (the advisory pass, now load-bearing).
        rc_adv = helpers.polish_readvise(ctx, alias, p, str(src), str(qfile), str(brief), str(glos))
        findings = _count_p_entries(recrit_new) if rc_adv == 0 else 0
        entry = {"round": len(history) + 1, "rc_adv": rc_adv, "findings": findings,
                 "applied": False, "rc_reg": None, "diff": None, "review_fail": False}
        history.append(entry)
        if rc_adv == 1:
            stop = "clean re-critique"
            break
        if rc_adv == 2:
            stop = "re-critique incomplete - not treated as clean"
            break
        # Non-negotiable 5: never rework an approved -P. A rework would lapse the
        # approval (content-addressed) without the operator asking, so the loop
        # stops and the -P stays as approved; the operator re-approves through the
        # normal machinery after reviewing the re-critique.
        if approvals.is_approved(ctx, f"05_pass2/{p}.md"):
            stop = "the -P is approved - the loop will not rework it (non-negotiable 5)"
            break
        # Recurring-objection deadlock (docs/similar-projects-review.md, candidate
        # 1): a rework that failed leaves this re-critique repeating an earlier
        # round's finding; further rounds cannot settle what rework could not, so
        # stop and hand it to a human instead of spending the round/call budget on
        # it. Only clean re-critiques (rc 0) contribute keys - an incomplete one
        # is "not treated as clean", so its findings are not evidence either.
        cur_keys = [k for k in _critique_keys(recrit_new) if k] if rc_adv == 0 else []
        recur = None
        for r_no, old_key in past_keys:
            hit = next((k for k in cur_keys if scores.objections_overlap(k, old_key)), None)
            if hit is not None:
                recur = (r_no, hit)
                break
        if recur is not None:
            entry["deadlock"] = {"matches_round": recur[0], "preview": " ".join(recur[1][:8])}
            stop = (f"deadlock: round {entry['round']} repeats round {recur[0]}'s finding "
                    f"(\"{' '.join(recur[1][:8])}\") - further rework cannot settle a recurring "
                    f"objection; kept last clean -P for human review")
            break
        past_keys.extend((entry["round"], k) for k in cur_keys)
        # Findings exist: check the round cap and the call budget before reworking.
        if rounds_applied >= rounds_cap:
            stop = f"round cap reached (POLISH_MAX_ROUNDS={rounds})"
            break
        n_calls = _polish_calls_since(ctx, polish_start)
        if n_calls >= max_calls:
            stop = f"call budget spent ({n_calls}/{max_calls})"
            break
        # Rework: the fixer re-solves this round's findings against the -P.
        before = p_file.read_text(encoding="utf-8") if p_file.is_file() else None
        out_round = t / "07_fixes" / f"{alias}.polished-round{entry['round']}.md"
        try:
            call.run(ctx, model, "fix-polish", str(out_round), str(src), str(p_file),
                     str(recrit_new), str(brief), str(glos), str(qfile), purpose="rework")
        except SystemExit as e:
            if e.code in (call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT,
                          call.PROVIDER_INVALID_OUTPUT_EXIT):
                raise
            stop = "fixer output malformed - kept last clean -P"
            break
        rc_stage = helpers.stage_text(ctx, str(out_round), str(recrit_new), str(p_file),
                                      require_log=True,
                                      fixlog_out=str(t / "07_fixes" / f"{alias}.fixlog-round{entry['round']}.md"))
        if rc_stage != 0:
            if before is not None:
                p_file.write_text(before, encoding="utf-8")
            stop = ("edit-guards rejected the rework - kept last clean -P" if rc_stage == 4
                    else "fixer output malformed - kept last clean -P")
            break
        # Regression re-check on the reworked -P.
        helpers.clear_polished_verdicts(ctx, p)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = helpers.polish_regression(ctx, p, str(cand), str(src), str(qfile), str(brief), str(glos))
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
        if helpers._is_provider_refusal(rc):
            raise SystemExit(rc)
        vout = buf.getvalue().rstrip("\n")
        review_failed = rc in (0, 3) and helpers.change_review_failed(t, p)
        if (rc == 0 or rc == 3) and not review_failed:
            rounds_applied += 1
            entry["applied"] = True
            entry["rc_reg"] = rc
            entry["diff"] = _diff_text_str(before, p_file) if before is not None else ""
            continue
        # Unclean round: record the rework's unclean regression first, then restore
        # the last clean -P and re-run its regression so the verdicts, stamp and
        # report all bind to the kept text. A change-review FAIL is unclean too:
        # publish refuses such a -P, so it must not become the kept "clean" text.
        entry["rc_reg"] = rc
        entry["review_fail"] = review_failed
        if before is not None:
            p_file.write_text(before, encoding="utf-8")
        helpers.clear_polished_verdicts(ctx, p)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = helpers.polish_regression(ctx, p, str(cand), str(src), str(qfile), str(brief), str(glos))
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
        if helpers._is_provider_refusal(rc):
            raise SystemExit(rc)
        vout = buf.getvalue().rstrip("\n")
        stop = ("change review FAIL - kept last clean -P" if review_failed
                else "regression unclean - kept last clean -P")
        break
    return {"max_rounds": rounds, "rounds_applied": rounds_applied,
            "stop": stop, "history": history}, rc, vout


@register("polish")
def polish(ctx, args):
    t = ctx.t
    if ctx.roster.single_mode:
        print("[SINGLE MODE] polish regression is single-voice - not a certification")
    alias = args[0] if args else ""
    if not alias:
        print(f"polish needs the winner alias: literary-translation {ctx.textslug} polish <alias> [--reuse|--recheck]")
        raise SystemExit(1)
    reuse = ""
    recheck = False
    if len(args) >= 2 and args[1] == "--reuse":
        reuse = "1"
    elif len(args) >= 2 and args[1] == "--recheck":
        recheck = True
    if reuse and "--recheck" in args[2:]:
        print("polish: --reuse and --recheck are mutually exclusive")
        raise SystemExit(1)
    if recheck and "--reuse" in args[2:]:
        print("polish: --reuse and --recheck are mutually exclusive")
        raise SystemExit(1)
    src = ctx.src_file()
    if not src:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md",
                               "06_qa/terms.txt", "07_fixes/critique.md")
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        print(f"missing {qfile} - run qlist")
        raise SystemExit(1)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    if helpers.factqa_guard(ctx, str(src), str(brief)) != 0:
        raise SystemExit(1)
    cand = t / "05_pass2" / f"{alias}.md"
    if not cand.is_file():
        print(f"missing {cand}")
        raise SystemExit(1)
    # The approved list must belong to THIS candidate.
    sha_file = t / "07_fixes" / "critique.sha"
    if sha_file.is_file():
        if sha_file.read_text(encoding="utf-8").strip() != approvals.sha256_of(cand):
            _stderr(f"polish: the approved critique was drafted against a different {alias} (sha mismatch); re-run critique")
            raise SystemExit(1)
    else:
        _stderr("polish: note - no candidate binding for the critique (older list); proceeding")
    # --recheck: verify the -P exactly as it exists on disk. No fixer call and
    # no re-staging — hand-edits are exactly what the operator wants to keep.
    if recheck:
        p = f"{alias}-P"
        p_file = t / "05_pass2" / f"{p}.md"
        if not p_file.is_file():
            _stderr(f"polish --recheck: no {p_file} to re-verify")
            raise SystemExit(1)
        return _polish_recheck(ctx, alias, p, src, qfile, brief, glos)
    # Refinement-loop knobs are read (and a malformed value refused) before any
    # model call, so a typo'd cost knob cannot spend calls or stage a -P first.
    rounds, max_calls = _polish_loop_knobs()
    # A seeded candidate has no engine prefix: fall back to the first producer.
    eng = alias.split("-", 1)[0]
    model = ctx.roster.model_by_name.get(eng, "")
    if not model:
        eng = ctx.roster.producers[0]
        model = ctx.roster.model_by_name.get(eng, "")
        if not model:
            _stderr(f"fix-gate: no engine slot for {alias} and no producer configured")
            raise SystemExit(1)
        _stderr(f"fix-gate: {alias} has no engine slot; repairing with producer {eng}")
    # The refinement loop's call budget counts RUNLOG rows from here (the phase
    # start), mirroring pick.py's RANK_MAX_CALLS; the initial fixer call is the
    # first model call the budget sees.
    polish_start = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = f"{alias}-P"
    out = t / "07_fixes" / f"{alias}.polished.md"
    (t / "07_fixes" / f"{p}.review-repair.md").unlink(missing_ok=True)
    if reuse:
        if not out.is_file():
            _stderr(f"polish --reuse: no {out} to reuse")
            raise SystemExit(1)
        print(f"polish: reusing {out} (no fix-polish call)")
    else:
        rr = t / "07_fixes" / "reader-report.md"
        call.run(ctx, model, "fix-polish", str(out), str(src), str(cand),
              str(t / "07_fixes" / "critique.md"), str(brief), str(glos), str(qfile),
              *([str(rr)] if rr.is_file() else []), purpose="polish")
    # Strict split: one FIXLOG entry per listed P-number, no FIXLOG/P-line leak.
    # Staged through helpers.stage_text so the meta-note pre-strip applies here
    # too — the raw fixer output is otherwise handed to the check-fixlog splitter
    # as-is, and a "Here is the full corrected translation..." opener lands in
    # the -P.
    p_file = t / "05_pass2" / f"{p}.md"
    old_p = p_file.read_text(encoding="utf-8") if p_file.is_file() else None
    rc = helpers.stage_text(ctx, str(out), str(t / "07_fixes" / "critique.md"), str(p_file),
                           require_log=True,
                           fixlog_out=str(t / "07_fixes" / f"{alias}.fixlog.md"))
    if rc != 0:
        if rc == 4:
            _stderr("polish: edit-guards rejected the staged text - nothing staged "
                    "(the violations above name the fault; fix the text or re-run polish)")
        else:
            _stderr("polish: fixer output malformed - nothing staged (fix the model output or re-run polish)")
        raise SystemExit(1)
    if reuse and old_p is not None:
        new_p = p_file.read_text(encoding="utf-8") if p_file.is_file() else None
        if new_p != old_p:
            _stderr(f"polish --reuse: re-staged {p_file} from the cached fixer output - "
                    "any hand-edits in the previous -P were overwritten. "
                    "Use 'polish --recheck' to verify the -P as it exists on disk.")
    print(f"polished text staged: {p_file}")
    helpers.clear_polished_verdicts(ctx, p)
    for d in ["05_pass2/_jury/gate", "05_pass2/_jury/align", "06_qa/factqa", "09_final"]:
        (t / d).mkdir(parents=True, exist_ok=True)
    repaired = 0
    review_repaired = 0
    rc = 0
    vout = ""
    for _attempt in (1, 2, 3, 4):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = helpers.polish_regression(ctx, p, str(cand), str(src), str(qfile), str(brief), str(glos))
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 1
        vout = buf.getvalue().rstrip("\n")
        if helpers._is_provider_refusal(rc):
            _stderr(f"polish: a judge was refused ({helpers._refusal_why(rc)}); this is not "
                    "a translation failure and no auto-repair is attempted. Configure an "
                    "independent JUDGE_FALLBACK_MODEL (or resolve the refused input), then "
                    "re-run polish.")
            raise SystemExit(rc)
        if rc == 0 or rc == 3:
            if not reuse and review_repaired == 0 and helpers.change_review_failed(t, p):
                print("polish: change review FAIL - one auto-repair pass")
                try:
                    rc_rep = helpers.repair_change_review(ctx, p, str(src), str(qfile), str(brief), str(glos))
                    if rc_rep == 0:
                        review_repaired = 1
                        continue
                except SystemExit as e:
                    if e.code in (call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT,
                                  call.PROVIDER_INVALID_OUTPUT_EXIT):
                        raise
                _stderr("polish: change-review auto-repair did not apply (flag missing, "
                        "no-op or malformed fixer output, would undo an approved polish "
                        "fix, deterministic flags still unresolved, or the edit-guards "
                        "rejected the repair)")
            elif not reuse and review_repaired == 0 and helpers.change_review_contested(t, p):
                # A lone dissent is not a refusal, but it is not silent either:
                # one targeted fix-review pass gets the flagged span a second
                # look before the contested state falls back to the operator
                # (or the full-auto waiver). The repaired -P stands either way,
                # but a surviving dissent keeps its place in the report and the
                # stdout note; nothing is silently adopted.
                print("polish: change review CONTESTED - one targeted repair pass")
                try:
                    rc_rep = helpers.repair_change_review(
                        ctx, p, str(src), str(qfile), str(brief), str(glos),
                        contested=True)
                    if rc_rep == 0:
                        review_repaired = 1
                        continue
                except SystemExit as e:
                    if e.code in (call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT,
                                  call.PROVIDER_INVALID_OUTPUT_EXIT):
                        raise
                _stderr("polish: contested change-review repair did not apply (flag "
                        "missing, no-op or malformed fixer output, would undo an "
                        "approved polish fix, deterministic flags still unresolved, "
                        "or the edit-guards rejected the repair); the dissent stands")
            break
        if rc not in (0, 2, 3):
            # Not a verdict: the regression check itself could not complete (an
            # infrastructure failure such as the changed-spans computation). A
            # repair pass has nothing flagged to fix and would spend a call on
            # a phantom failure; refuse instead and leave the stamp unbound.
            _stderr(f"polish: the regression check did not complete (rc={rc}); "
                    "publish will refuse - see the error above for the failing step")
            break
        if repaired == 0:
            print("polish: regression FAIL - one auto-repair pass")
            try:
                rc_rep = helpers.repair_polished(ctx, p, str(src), str(qfile), str(brief), str(glos))
                if rc_rep == 0:
                    repaired = 1
                    continue
            except SystemExit as e:
                if e.code in (call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT,
                              call.PROVIDER_INVALID_OUTPUT_EXIT):
                    raise
            _stderr("polish: auto-repair did not apply (nothing flagged, malformed "
                    "fixer output, deterministic flags still unresolved, a no-op, "
                    "or the edit-guards rejected the repair)")
        break
    # Bind the regression to this exact -P. A missing stamp makes publish refuse,
    # so this is not optional — refuse loudly rather than report a clean -P.
    if rc == 0 or rc == 3:
        _bind_polish_stamp(ctx, t, p, cand, src, brief, glos)
    else:
        try:
            (t / ".deps" / "polish.json").unlink()
        except Exception:
            pass
    # Refinement loop (item 1 of docs/quality-improvements-plan.md): POLISH_MAX_ROUNDS
    # >= 2 opts in; the default (1) keeps the single-cycle behaviour and wording.
    # The loop re-critiques the -P and, while findings remain and the round/call
    # budget holds, reworks the -P (regression re-checked each round). An unclean
    # round keeps the last clean -P; the stamp is re-bound to whichever -P survives.
    loop_info = None
    if not reuse and rc in (0, 3) and rounds > 1:
        loop_info, rc, vout = _polish_refine_loop(ctx, alias, p, str(src), str(qfile),
                                                  str(brief), str(glos), str(cand), model,
                                                  rounds, max_calls, polish_start, rc, vout)
        if rc == 0 or rc == 3:
            _bind_polish_stamp(ctx, t, p, cand, src, brief, glos)
        else:
            try:
                (t / ".deps" / "polish.json").unlink()
            except Exception:
                pass
    # Advisory re-critique (single-cycle cap). The refinement loop subsumes it:
    # its re-critiques are load-bearing, so the advisory pass only runs when the
    # loop did not.
    advisory = 0
    advisory_ran = False
    rc_adv = 0
    if loop_info is None and not reuse and (rc == 0 or rc == 3) and os.environ.get("POLISH_ADVISORY", "0") == "1":
        advisory_ran = True
        rc_adv = helpers.polish_readvise(ctx, alias, p, str(src), str(qfile), str(brief), str(glos))
        if rc_adv == 0:
            advisory = _count_p_entries(t / "07_fixes" / f"{p}.recrit-new.md")
    # Report (verify output + FIXLOG + repair + diff); -P is excluded from pick globs
    report_path = t / "09_final" / "polish-report.md"
    report_text = _polish_report_text(ctx, alias, p, vout, repaired, advisory_ran,
                                     rc_adv, advisory, report_path, loop_info,
                                     review_repaired=review_repaired)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8")
    print(vout)
    print(f"polish report: {report_path}")
    # A change-review FAIL is a gate, not a note: publish refuses such a -P, so
    # do not steer toward an approval that would be turned down downstream —
    # and stop the run wrapper before it buys foreword/shadow work against it.
    if rc in (0, 3) and helpers.change_review_failed(t, p):
        return _refuse_change_review(t, p)
    if rc == 0:
        if helpers.change_review_contested(t, p):
            print("note: the change review still records a lone dissent - see the "
                  "report before adopting")
        print(f"review the diff; to adopt: approve 05_pass2/{p}.md  then  publish {alias}")
    elif rc == 3:
        print("CONTESTED: a lone dissent or split fact-QA remains (see the report).")
        print(f"the operator decides at approval: approve 05_pass2/{p}.md  then  publish {alias}")
    elif rc == 2:
        _stderr("polish: regression FAILED - publish will refuse. Fix the flagged passages and re-run polish.")
    else:
        _stderr(f"polish: the regression check did not complete (rc={rc}); "
                "publish will refuse - see the error above for the failing step")
    return rc


# --------------------------------------------------------------------------
# publish <alias>
# --------------------------------------------------------------------------

@register("publish")
def publish(ctx, args):
    t = ctx.t
    if ctx.roster.single_mode:
        _stderr("publish refused: LT_SINGLE=1 - a one-voice panel cannot certify a translation")
        _stderr("  the polished text stays unpublished; re-run with a real panel to publish")
        raise SystemExit(2)
    alias = ""
    auto_dispositions = False
    no_foreword = False
    for a in args:
        if a == "--auto-dispositions":
            auto_dispositions = True
        elif a == "--no-foreword":
            no_foreword = True
        elif a.startswith("--"):
            print(f"publish: unknown option '{a}'", file=sys.stderr)
            raise SystemExit(1)
        elif not alias:
            alias = a
        else:
            print(f"publish: unexpected argument '{a}'", file=sys.stderr)
            raise SystemExit(1)
    if not alias:
        print(f"publish needs the winner alias: literary-translation {ctx.textslug} publish <alias>")
        raise SystemExit(1)
    src = ctx.src_file()
    if not src:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    rel = f"05_pass2/{alias}-P.md"
    approvals.require_approved(ctx, rel)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    cand = t / "05_pass2" / f"{alias}.md"
    p = f"{alias}-P"
    stamp = t / ".deps" / "polish.json"
    # The regression verdicts belong to the text polish judged.
    if not stamp.is_file():
        _stderr(f"publish refused: {rel} has no polish stamp; re-run polish (or polish --reuse) so its regression is bound to this text")
        raise SystemExit(2)
    pdst = helpers.polish_dep_paths(ctx, p, str(cand), str(src), str(brief), str(glos))
    pd = deps.dep_check_paths(ctx, "polish", *pdst)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc = checks.run_scores("dep-check", [str(stamp)] + pd + ["--exact"])
    roster_ok = deps._roster_ok(stamp, ctx, "polish")
    if rc != 0 or not roster_ok:
        _stderr("publish refused: the polish stamp is stale (the -P text, candidate, critique, inputs, verdicts or roster changed); re-run polish")
        if rc != 0:
            out = checks.run_scores_quiet("dep-check", [str(stamp)] + pd + ["--exact"])
            for line in out.splitlines():
                _stderr(f"  {line}")
        if not roster_ok:
            _stderr("  roster does not match the live roster")
        raise SystemExit(2)
    # A change-review FAIL means the polish fixer introduced a flagged
    # addition/overcorrection/loss. It is a regression gate, not a note: the
    # Verne B run published crotales->castanets this way because the review was
    # advisory only. Refuse until the -P is fixed (polish --recheck re-runs the
    # review and re-binds the stamp). Unreadable flags count as FAIL (the same
    # fail-closed rule the polish refusal and the refinement loop use).
    if helpers.change_review_failed(t, p):
        review_flags = t / "07_fixes" / "_hot" / f"{p}.review-flags.md"
        _stderr("publish refused: the polish change review FAILED (see "
                + str(review_flags.relative_to(t)) + "); fix the flagged spans in "
                + rel + " and re-run polish --recheck")
        raise SystemExit(2)
    # The idiom audit is hard-blocking: a text whose stiff English or calques
    # nothing measured is not publishable. Publish refuses when the audit is
    # missing, stale, uncalibrated, OPEN, or a FIXED span survived.
    idiom_dir = t / "07_fixes" / "idiom"
    audit = idiom_dir / "audit.md"
    disp = idiom_dir / "dispositions.md"
    fixlog = t / "07_fixes" / f"{alias}.fixlog.md"
    missing = [str(p.relative_to(t)) for p in (audit, disp, fixlog) if not p.is_file()]
    if missing:
        _stderr("publish refused: missing " + ", ".join(missing)
                + " (the idiom audit is required; run idiom-audit <alias> before critique)")
        raise SystemExit(2)
    questions = t / "06_qa" / "questions-quality.md"
    g_rc = checks.run_scores("idiom-gate", [
        "--audit", str(audit),
        "--dispositions", str(disp),
        "--critique", str(t / "07_fixes" / "critique.md"),
        "--brief", str(brief),
        "--questions", str(questions),
        "--candidate", str(cand),
        "--polished", str(t / rel),
        "--fixlog", str(fixlog),
    ])
    if g_rc != 0:
        _stderr("publish refused: the idiom gate failed; close every finding and re-run polish")
        raise SystemExit(2)
    # The brief's §10 context note requires the foreword to be published too.
    # The approval binds the draft, not the text it quotes: re-check against the
    # text being published, so a foreword approved before a late -P edit cannot
    # send the reader after a phrase that is no longer there. --no-foreword is
    # the operator's explicit per-invocation opt-out: loud here, never silent,
    # and it must be re-given on every publish (a resumed run without it meets
    # the gate again).
    if no_foreword:
        print("publish: --no-foreword - the operator opted out of the "
              "translator's note; publishing without one")
    elif brief.is_file() and re.search("context note", brief.read_text(encoding="utf-8", errors="replace"), re.I):
        approvals.require_approved(ctx, "09_final/foreword.md")
        rc = checks.run_scores("check-foreword", [str(t / "09_final" / "foreword.md"), str(t / rel)])
        if rc != 0:
            _stderr(f"publish refused: the foreword quotes a phrase that is not in {rel}")
            raise SystemExit(2)
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        _stderr("publish refused: missing 06_qa/questions-quality.md; run qlist and approve it (the regression needs the question set)")
        raise SystemExit(2)
    if not any(re.match(r"^Q[0-9]+\|QG\|", line)
               for line in qfile.read_text(encoding="utf-8").splitlines()):
        _stderr("publish refused: 06_qa/questions-quality.md has no QG question; the regression would pass vacuously")
        raise SystemExit(2)
    approvals.require_approved(ctx, "06_qa/questions-quality.md")
    # Advisory: every rendering the approved questions (and brief rulings) pin
    # must still be present in the polished text - a fixer obeying a different
    # critique entry can delete one without any other check seeing it (Verne B
    # shipped "castanets" where its binding demanded crotales; a planted
    # finger-cymbals omission was seen by one judge in three). Warns only,
    # never refuses: the operator judges the finding, exactly like
    # coverage-backstop.
    pin_args = [str(t / rel), "--questions", str(qfile)]
    if brief.is_file():
        pin_args += ["--brief", str(brief)]
    if checks.run_scores("pins-present", pin_args) != 0:
        _stderr("publish: WARNING - the pinned-rendering check could not run; "
                "review the question pins by hand before trusting this text")
    if helpers.factqa_guard(ctx, str(src), str(brief)) != 0:
        raise SystemExit(2)
    # The regression is only a check if its inputs exist.
    for f in [t / "06_qa" / "terms.txt", t / "06_qa" / "factqa" / f"{p}.cmp.md"]:
        if not f.is_file():
            _stderr(f"publish refused: missing {f.relative_to(t)} (the regression would skip that check); re-run polish or restore it")
            raise SystemExit(2)
    buf = io.StringIO()
    vrc = 0
    try:
        with contextlib.redirect_stdout(buf):
            vrc = helpers.verify_polished(ctx, p, str(qfile))
    except SystemExit as e:
        vrc = e.code if isinstance(e.code, int) else 1
    vout = buf.getvalue().rstrip("\n")
    print(vout)
    if vrc == 2:
        _stderr("publish refused: the polished text fails the regression (VERIFY FAIL)")
        raise SystemExit(2)
    if helpers._is_provider_refusal(vrc):
        _stderr(f"publish refused: a judge was refused ({helpers._refusal_why(vrc)}) during "
                "verification; no verdict - configure an independent JUDGE_FALLBACK_MODEL "
                "(or resolve the refused input), then re-run polish")
        raise SystemExit(vrc)
    if vrc == 3:
        print("publish: note - regression CONTESTED; adopting on the recorded human approval")
    # verify_polished can write <P>.adj.md; re-check after verification.
    pdst = helpers.polish_dep_paths(ctx, p, str(cand), str(src), str(brief), str(glos))
    pd = deps.dep_check_paths(ctx, "polish", *pdst)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc = checks.run_scores("dep-check", [str(stamp)] + pd + ["--exact"])
    roster_ok = deps._roster_ok(stamp, ctx, "polish")
    if rc != 0 or not roster_ok:
        _stderr("publish refused: the polish stamp changed during verification (a new fact-QA adjudication question or verdict); re-run polish")
        if rc != 0:
            out = checks.run_scores_quiet("dep-check", [str(stamp)] + pd + ["--exact"])
            for line in out.splitlines():
                _stderr(f"  {line}")
        if not roster_ok:
            _stderr("  roster does not match the live roster")
        raise SystemExit(2)
    final_dir = t / "09_final"
    final_dir.mkdir(parents=True, exist_ok=True)
    tgt = final_dir / "target.md"
    next_file = final_dir / "target.next.md"
    shutil.copy(t / rel, next_file)  # cp $T/$REL $NEXT
    # Deterministic presentation pass (no model, idempotent).
    checks.run_scores("typeset", [str(next_file)])

    # GATE 1 - protected tokens.
    tokens_note = ""
    if tgt.is_file():
        shutil.copy(tgt, final_dir / "target-prev.md")
        terms = t / "06_qa" / "terms.txt"
        allow = final_dir / "tokens-allow.txt"
        targets = []
        if allow.is_file():
            if not approvals.is_approved(ctx, "09_final/tokens-allow.txt"):
                next_file.unlink(missing_ok=True)
                _stderr(f"publish refused: 09_final/tokens-allow.txt needs approval - review it, then run: literary-translation {ctx.textslug} approve 09_final/tokens-allow.txt")
                raise SystemExit(2)
            targets = ["--allow", str(allow)]
        # tokens-diff requires a terms file to exist; an absent one means
        # "no terms" — an empty temp file, never a platform path.
        terms_tmp = None
        if terms.is_file():
            terms_arg = str(terms)
        else:
            import tempfile
            fd, terms_tmp = tempfile.mkstemp(prefix=".terms-empty.", suffix=".txt")
            os.close(fd)
            terms_arg = terms_tmp
        try:
            trc = checks.run_scores("tokens-diff", [str(tgt), str(next_file), str(terms_arg), str(final_dir / "tokens-diff.md")] + targets)
        finally:
            if terms_tmp is not None:
                try:
                    os.unlink(terms_tmp)
                except Exception:
                    pass
        if trc == 3:
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: the new target loses protected terms, italics or numbers (see 09_final/tokens-diff.md)")
            _stderr("  if a loss is deliberate, list the lost item in 09_final/tokens-allow.txt and re-run")
            raise SystemExit(2)
        elif trc != 0:
            next_file.unlink(missing_ok=True)
            _stderr(f"publish refused: could not run the protected-token diff (exit {trc})")
            raise SystemExit(2)
        tokens_note = "protected-token diff vs previous target: clean"

    # GATE 2 - the monolingual reader probe.
    from . import run_nested
    rrc = run_nested(ctx, "read", [str(next_file), "--gate"])
    if rrc == 3:
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: the reader probe did not find every source fact in the new target")
        raise SystemExit(3)
    elif rrc != 0:
        next_file.unlink(missing_ok=True)
        _stderr(f"publish refused: the reader probe could not run (exit {rrc})")
        raise SystemExit(2)

    # GATE 3 - cross-model shadow consensus.
    sh = t / "08_shadow" / "independent.md"
    qsrc = t / "06_qa" / "questions-source.md"
    if not qsrc.is_file():
        qsrc = t / "06_qa" / "factqa" / "questions.md"
    if not (sh.is_file() and sh.stat().st_size > 0) or not qsrc.is_file():
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: no cross-model shadow consensus check (need 08_shadow/independent.md and a source question set)")
        _stderr(f"  run: literary-translation {ctx.textslug} shadow   (rank's factqa-all writes the questions)")
        raise SystemExit(2)
    sm_file = t / "08_shadow" / "model.txt"
    dep_args = [str(src), str(brief)]
    if (t / "03_glossary" / "binding.md").is_file():
        dep_args.append(str(t / "03_glossary" / "binding.md"))
    dep_args.append(str(ctx.root / "prompts" / "shadow.md"))
    dep_args.append(str(sm_file))
    dep_args.append(str(sh))
    if not (t / "08_shadow" / "dep.json").is_file():
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: the shadow has no dependency stamp, so it cannot be shown current; re-run it")
        _stderr(f"  run: SHADOW_REGEN=1 literary-translation {ctx.textslug} shadow")
        raise SystemExit(2)
    if not sm_file.is_file():
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: the shadow has no recorded model, so its independence cannot be shown; re-run it")
        raise SystemExit(2)
    sm = sm_file.read_text(encoding="utf-8").strip()
    if sm != ctx.roster.shadow_model:
        next_file.unlink(missing_ok=True)
        _stderr(f"publish refused: the shadow was drafted by '{sm}', not the current SHADOW_MODEL '{ctx.roster.shadow_model}'; re-run it")
        raise SystemExit(2)
    c = ctx.roster.family_conflicts(sm)
    if c:
        next_file.unlink(missing_ok=True)
        _stderr(f"publish refused: the shadow model '{sm}' shares a producer's family ({c}); re-run with an independent SHADOW_MODEL")
        raise SystemExit(2)
    rc = checks.run_scores("dep-check", [str(t / "08_shadow" / "dep.json")] + dep_args + ["--exact"])
    if rc != 0:
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: the shadow translation predates the current brief, glossary, prompt, model or text; re-run shadow")
        raise SystemExit(2)
    alt_model = ctx.roster.alt_model
    c = ctx.roster.family_conflicts(alt_model)
    if c:
        next_file.unlink(missing_ok=True)
        _stderr(f"publish refused: ALT_MODEL '{alt_model}' shares a producer's family ({c}); the shadow answers need an independent reader")
        raise SystemExit(2)
    # The target answers and the consensus diff are model output; reuse them when unchanged.
    sd_stamp = t / ".deps" / "shadowdiff.json"
    answers_target = t / "08_shadow" / "answers-target.md"
    answers_shadow = t / "08_shadow" / "answers-shadow.md"
    shadow_diff = t / "08_shadow" / "shadow-diff.md"
    reuse_diff = False
    if sd_stamp.is_file():
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = checks.run_scores("dep-check", [str(sd_stamp), str(t / "05_pass2" / f"{p}.md"), str(sh), str(qsrc), str(answers_target), str(answers_shadow), str(shadow_diff), "--exact"])
        if rc == 0:
            reuse_diff = True
    if not reuse_diff:
        try:
            sd_stamp.unlink()
        except Exception:
            pass
        rc_tgt = helpers.factqa_checked(ctx, alt_model, "factqa-answer", str(answers_target), "answer",
                                        str(qsrc), str(qsrc), str(next_file))
        if rc_tgt != 0:
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: target fact answers incomplete; shadow consensus cannot be scored")
            raise SystemExit(rc_tgt if rc_tgt in (
                call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT, call.PROVIDER_INVALID_OUTPUT_EXIT) else 2)
        rc_shd = helpers.factqa_checked(ctx, alt_model, "factqa-answer", str(answers_shadow), "answer",
                                        str(qsrc), str(qsrc), str(sh))
        if rc_shd != 0:
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: shadow fact answers incomplete; consensus cannot be scored")
            raise SystemExit(rc_shd if rc_shd in (
                call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT, call.PROVIDER_INVALID_OUTPUT_EXIT) else 2)
        sdc = checks.run_scores("shadow-diff", [str(answers_target), str(answers_shadow), str(shadow_diff), "--questions", str(qsrc)])
        if sdc != 0:
            next_file.unlink(missing_ok=True)
            _stderr(f"publish refused: could not run the shadow consensus check (exit {sdc})")
            raise SystemExit(2)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            checks.run_scores("dep-write", [str(sd_stamp), str(t / "05_pass2" / f"{p}.md"), str(sh), str(qsrc), str(answers_target), str(answers_shadow), str(shadow_diff)])
    disp = t / "08_shadow" / "dispositions.md"
    has_diff = shadow_diff.is_file() and any("| DIFF |" in line
                                             for line in shadow_diff.read_text(encoding="utf-8").splitlines())
    auto_disp_used = False
    if has_diff and auto_dispositions:
        # Full-auto accepts the target on every shadow disagreement. Existing
        # human dispositions are preserved; any KEEP SHADOW / BOTH WRONG line
        # still refuses below. Missing DIFF rows get an explicit KEEP TARGET
        # line, and the resulting file is recorded as an auto approval.
        diff_ids = []
        for line in shadow_diff.read_text(encoding="utf-8").splitlines():
            mm = re.match(r"^\|\s*(\d+)\s*\|\s*DIFF\s*\|", line)
            if mm:
                diff_ids.append(int(mm.group(1)))
        existing_text = disp.read_text(encoding="utf-8", errors="replace") if disp.is_file() else ""
        existing_ids = {int(mm.group(1)) for mm in re.finditer(
            r"(?m)^Q(\d+)\s*\|\s*(?:KEEP TARGET|KEEP SHADOW|BOTH WRONG)\s*\|", existing_text, re.I)}
        bad = re.search(r"(?im)^Q\d+\s*\|\s*(?:KEEP SHADOW|BOTH WRONG)\s*\|", existing_text)
        if not bad:
            missing_ids = [n for n in diff_ids if n not in existing_ids]
            changed = False
            if not disp.is_file() or missing_ids:
                if not disp.is_file():
                    existing_text = ""
                add = "".join(
                    f"Q{n}|KEEP TARGET|auto (e2e): full-auto accepts the target on shadow disagreement\n"
                    for n in missing_ids)
                if existing_text and not existing_text.endswith("\n"):
                    existing_text += "\n"
                disp.parent.mkdir(parents=True, exist_ok=True)
                disp.write_text(existing_text + add, encoding="utf-8")
                changed = True
            if changed or not approvals.is_approved(ctx, "08_shadow/dispositions.md"):
                approvals.approve(ctx, "08_shadow/dispositions.md", note="auto (e2e, shadow-dispositions)")
                deps.dep_record_required(ctx, "dispositions", shadow_diff, disp)
                auto_disp_used = True
                print("publish: auto-accepted shadow dispositions (KEEP TARGET; full-auto)")
    if has_diff and not disp.is_file():
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: disposition every shadow disagreement in 08_shadow/dispositions.md:")
        _stderr("  Q<n>|KEEP TARGET|<reason>   Q<n>|KEEP SHADOW|<reason>   Q<n>|BOTH WRONG|<reason>")
        raise SystemExit(3)
    if has_diff and disp.is_file():
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            dchk = checks.run_scores("shadow-diff", [str(answers_target), str(answers_shadow), str(shadow_diff), "--questions", str(qsrc), "--check", str(disp)])
        if dchk == 3:
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: a shadow DIFF has no disposition, or one is KEEP SHADOW / BOTH WRONG")
            _stderr("  fix 08_shadow/dispositions.md (one Q<n>|KEEP TARGET|<reason> per DIFF), approve it, then publish")
            raise SystemExit(3)
        elif dchk != 0:
            next_file.unlink(missing_ok=True)
            _stderr(f"publish refused: dispositions could not be checked (exit {dchk})")
            raise SystemExit(2)
        if not approvals.is_approved(ctx, "08_shadow/dispositions.md"):
            next_file.unlink(missing_ok=True)
            _stderr(f"publish refused: 08_shadow/dispositions.md needs approval - review it, then run: literary-translation {ctx.textslug} approve 08_shadow/dispositions.md")
            raise SystemExit(2)
        disp_stamp = t / ".deps" / "dispositions.json"
        if not disp_stamp.is_file():
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: the dispositions are not bound to this shadow diff; re-approve 08_shadow/dispositions.md after reviewing the current diff")
            raise SystemExit(2)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = checks.run_scores("dep-check", [str(disp_stamp), str(shadow_diff), str(disp), "--exact"])
        if rc != 0:
            next_file.unlink(missing_ok=True)
            _stderr("publish refused: the dispositions are not bound to this shadow diff; re-approve 08_shadow/dispositions.md after reviewing the current diff")
            raise SystemExit(2)
    if has_diff and disp.is_file() and any(
            re.match(r"^Q[0-9]+\s*\|\s*(KEEP SHADOW|BOTH WRONG)\s*\|", line, re.I)
            for line in disp.read_text(encoding="utf-8").splitlines()):
        next_file.unlink(missing_ok=True)
        _stderr("publish refused: a shadow disagreement is dispositioned against the target;")
        _stderr("  fix the target (or the disposition) and run polish/publish again")
        raise SystemExit(2)

    # All gates passed: adopt the staged text and keep the predecessor for audit.
    # Refresh the backup on every publish: keeping only the first copy would make
    # the audit line claim a stale predecessor is kept. A first publish has no
    # predecessor, so no backup is made and the audit must not claim one. The
    # wording is gated the same way: a first publish writes a target, it does
    # not replace one, and the audit must say so truthfully.
    kept_predecessor = tgt.is_file()
    if kept_predecessor:
        shutil.copy(tgt, final_dir / "target-unpolished.md")
    shutil.move(str(next_file), str(tgt))
    audit_lines = []
    audit_lines.append("")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    audit_lines.append(f"## published {now}")
    if kept_predecessor:
        audit_lines.append(f"- final target replaced by the approved polish of {alias} ({rel})")
    else:
        audit_lines.append(f"- final target written from the approved polish of {alias} ({rel})")
    audit_lines.append("- presentation normalised (typeset: curly quotes, paragraph convention)")
    if kept_predecessor:
        audit_lines.append("- unpolished winner kept as 09_final/target-unpolished.md")
    if tokens_note:
        audit_lines.append(f"- {tokens_note} (09_final/tokens-diff.md)")
    audit_lines.append("- reader probe GATE passed (06_qa/reader-gaps.md)")
    audit_lines.append("- shadow consensus GATE passed (08_shadow/shadow-diff.md)")
    if auto_disp_used:
        audit_lines.append("- shadow dispositions auto-accepted in full-auto (08_shadow/dispositions.md)")
    if (final_dir / "foreword.md").is_file():
        audit_lines.append("- translator's foreword published with the target (09_final/foreword.md)")
    with open(final_dir / "audit.md", "a", encoding="utf-8") as fh:
        fh.write("\n".join(audit_lines) + "\n")
    from .. import runlog
    try:
        runlog.write_report(ctx)
    except Exception as e:
        print(f"publish: could not write cost report ({e})", file=sys.stderr)
    print(f"published polished {alias} -> {tgt}")
    return 0
