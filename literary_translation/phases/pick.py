"""pick + rank phases (port of bin/translation pick/rank)."""
from __future__ import annotations

import contextlib
import glob as globmod
import io
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import approvals, checks, deps, helpers, roster as roster_mod
from ._registry import register


def _glob(pattern):
    """Bash-style glob expansion: sorted matches, or the literal pattern when
    nothing matches (bash leaves the pattern in place)."""
    matches = sorted(globmod.glob(str(pattern)))
    return matches if matches else [str(pattern)]


def _glob_files(pattern):
    return sorted(m for m in globmod.glob(str(pattern)) if Path(m).is_file())


def _strip_r_suffix(sa):
    """Bash ${SA%-r*}: remove the shortest suffix matching '-r*'."""
    idx = max((i for i in range(len(sa)) if sa.startswith("-r", i)), default=None)
    if idx is None:
        return sa
    return sa[:idx]


def _dep_check_self_to_stderr(stamp, ctx=None):
    """Print what a failed stamp actually sees (in-process, no on-disk roster)."""
    for line in deps.stamp_problems(ctx, stamp):
        print(f"  {line}", file=sys.stderr)


def _suppress_stdout(sub, argv):
    """scores.py check with stdout fully suppressed (stderr passes through)."""
    with contextlib.redirect_stdout(io.StringIO()):
        return checks.run_scores(sub, argv)


def _suppress_output(sub, argv):
    """scores.py check with stdout+stderr fully suppressed."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return checks.run_scores(sub, argv)


def _require_shared_stamp(ctx, t, name, what, phase):
    """Refuse when verdict-bearing evidence exists but its shared stamp is missing.

    The shell's fail-open cache policy (a missing stamp does not wedge an old run)
    is kept for the record side; the consuming side refuses, because unprovenanced
    verdicts must not be silently aggregated. Mirrors publish's polish-stamp refusal.
    """
    stamp = t / ".deps" / f"{name}.json"
    if not stamp.is_file():
        print(f"pick: {what} exist but .deps/{name}.json is missing — the evidence was never recorded (or was wiped); "
              f"re-run the phase that produced them (literary-translation {ctx.textslug} {phase}) or delete the verdicts",
              file=sys.stderr)
        raise SystemExit(1)


@register("pick")
def pick(ctx, args):
    t = ctx.t
    qfile = t / "06_qa" / "questions-quality.md"
    if not qfile.is_file():
        print(f"missing {qfile} - run qlist first")
        raise SystemExit(1)
    helpers.qg_count_or_exit(ctx, str(qfile))
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    # terms.txt is derived from the glossary+brief; refuse if it predates them, or
    # the hard term check silently judges candidates against a stale term list.
    if deps.dep_guard(ctx, "terms", "06_qa/terms.txt", glos, brief,
                      ctx.root / "prompts" / "terms.md") != 0:
        raise SystemExit(1)
    if not (t / "06_qa" / "terms.txt").is_file():
        print("pick: missing 06_qa/terms.txt; the hard term check would be skipped (run terms and approve it)", file=sys.stderr)
        raise SystemExit(1)
    candidates = sorted(m for m in globmod.glob(str(t / "05_pass2" / "*-[ABFZ].md"))
                       if Path(m).is_file())
    factqa_candidates = [str(f) for f in helpers.factqa_candidates(t)]
    if helpers.factqa_guard(ctx, src, brief, *factqa_candidates) != 0:
        raise SystemExit(1)
    fqev = helpers.factqa_evidence(ctx, *factqa_candidates)
    if fqev:
        _require_shared_stamp(ctx, t, "factqa-evidence", "fact-QA evidence", "factqa-all")
    if deps.evidence_current(ctx, "factqa-evidence", "fact-QA", src, brief,
                            ctx.root / "prompts" / "factqa-questions.md",
                            ctx.root / "prompts" / "factqa-answer.md",
                            ctx.root / "prompts" / "factqa-compare.md",
                            ctx.root / "prompts" / "backtranslate.md",
                            ctx.root / "prompts" / "factqa-source-agree.md",
                            *factqa_candidates, *fqev) != 0:
        raise SystemExit(1)
    aliases = [Path(f).name[:-3] for f in candidates]
    if not aliases:
        print("no candidates (05_pass2/*-[ABFZ].md) found", file=sys.stderr)
        raise SystemExit(1)
    # pick is a cache consumer too: a malformed cached gate/align/pair file must not
    # be aggregated as if it were a verdict. Re-run the phase that owns it.
    sent = t / "06_qa" / "source-sentences.md"
    if not sent.is_file():
        _suppress_stdout("number-sentences", [str(src), str(sent)])
    gate_dir = t / "05_pass2" / "_jury" / "gate"
    gate_files = _glob_files(gate_dir / "*.md")
    if gate_files:
        _require_shared_stamp(ctx, t, "gate", "gate verdicts", "gate")
        if deps.evidence_current(ctx, "gate", "gate verdict", qfile, brief, glos,
                                ctx.root / "prompts" / "judge-fidelity.md", src) != 0:
            raise SystemExit(1)
        # Each alias carries its own record of what was judged. A verdict edited after
        # the fact fails that alias, and only that alias.
        for stamp in sorted((gate_dir / ".stamp").glob("*.json")):
            if not stamp.is_file():
                continue
            sa = stamp.name[:-5]  # strip ".json"
            sa = _strip_r_suffix(sa)
            if not (t / "05_pass2" / f"{sa}.md").is_file():
                stamp.unlink(missing_ok=True)
                for verdict in globmod.glob(str(gate_dir / f"{sa}--*.md")):
                    if Path(verdict).is_file():
                        Path(verdict).unlink()
                continue
            if os.environ.get("SKIP_BASELINES") == "1" and sa.endswith("-Z"):
                # rank does not judge the reference-only baseline, so an older
                # stamp (or a baseline regenerated since) is not evidence any
                # decision here consumes. Do not let it block the candidates.
                continue
            if not deps.cand_fresh(ctx, str(stamp)):
                print(f"pick: gate evidence no longer matches what was judged: {stamp}", file=sys.stderr)
                _dep_check_self_to_stderr(stamp, ctx)
                print(f"  re-run: literary-translation {ctx.textslug} gate", file=sys.stderr)
                raise SystemExit(1)
    align_dir = t / "05_pass2" / "_jury" / "align"
    if _glob_files(align_dir / "*.md"):
        _require_shared_stamp(ctx, t, "align", "align verdicts", "gate")
        if deps.evidence_current(ctx, "align", "align verdict", glos,
                                ctx.root / "prompts" / "align.md", brief, src, sent) != 0:
            raise SystemExit(1)
        for stamp in sorted((align_dir / ".stamp").glob("*.json")):
            if not stamp.is_file():
                continue
            sa = stamp.name[:-5]  # strip ".json"
            sa = _strip_r_suffix(sa)
            if not (t / "05_pass2" / f"{sa}.md").is_file():
                stamp.unlink(missing_ok=True)
                for verdict in globmod.glob(str(align_dir / f"{sa}--*.md")):
                    if Path(verdict).is_file():
                        Path(verdict).unlink()
                continue
            if os.environ.get("SKIP_BASELINES") == "1" and sa.endswith("-Z"):
                # Same rule as the gate stamps above: the baseline's coverage
                # is reference material while rank explicitly skips it.
                continue
            if not deps.cand_fresh(ctx, str(stamp)):
                print(f"pick: coverage evidence no longer matches what was judged: {stamp}", file=sys.stderr)
                _dep_check_self_to_stderr(stamp, ctx)
                print(f"  re-run: literary-translation {ctx.textslug} gate", file=sys.stderr)
                raise SystemExit(1)
    pairs_dir = t / "05_pass2" / "_jury" / "pairs"
    pair_marker = pairs_dir / "_panel-unreliable.json"
    if _glob_files(pairs_dir / "*.md"):
        _require_shared_stamp(ctx, t, "pairs", "pairwise verdicts", "pairs")
        pair_evidence = list(_glob_files(pairs_dir / "*.md"))
        if pair_marker.is_file():
            pair_evidence.append(str(pair_marker))
        if deps.evidence_current(ctx, "pairs", "pairwise verdict", brief, qfile, src,
                                *candidates, *pair_evidence) != 0:
            raise SystemExit(1)
    for a in aliases:
        skip_baseline = os.environ.get("SKIP_BASELINES") == "1" and a.endswith("-Z")
        if not skip_baseline:
            for f in globmod.glob(str(gate_dir / f"{a}--*.md")):
                if not Path(f).is_file():
                    continue
                if not helpers.fidelity_cache_ok(ctx, f, str(qfile)):
                    print(f"pick: cached gate verdict is incomplete or malformed: {f} (re-run gate)", file=sys.stderr)
                    raise SystemExit(1)
            for f in globmod.glob(str(align_dir / f"{a}--*.md")):
                if not Path(f).is_file():
                    continue
                if not helpers.align_cache_ok(ctx, f, str(sent)):
                    print(f"pick: cached align verdict is incomplete or malformed: {f} (re-run gate)", file=sys.stderr)
                    raise SystemExit(1)
    for f in globmod.glob(str(pairs_dir / "*.md")):
        if not Path(f).is_file():
            continue
        if not helpers.pair_cache_ok(ctx, f):
            print(f"pick: cached pair verdict is malformed: {f} (re-run pairs)", file=sys.stderr)
            raise SystemExit(1)
    map_path = t / "05_pass2" / "MAPPING.keep-private"
    if not map_path.is_file():
        lines = []
        for a in aliases:
            e = a.split("-", 1)[0]
            if a.endswith("-Z"):
                lines.append(f"{a} -> {e} baseline")
            else:
                lines.append(f"{a} -> {e}")
        map_path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        print(f"wrote {map_path}")
    if (t / "03_glossary" / "inventions.md").is_file():
        approvals.require_approved(ctx, "03_glossary/inventions.md")
    terms = t / "06_qa" / "terms.txt"
    term_args = ["--terms", str(terms)]
    # Calibration must pass before auto-select is trusted (README): if the gate
    # missed a mutant, force ESCALATE so the operator decides instead of an auto-winner.
    calib_args = []
    cal = t / "05_pass2" / "_jury" / "calib"
    key = t / "06_qa" / "mutants" / "KEY.md"
    if key.is_file() and _glob_files(cal / "*.md"):
        calalign_dir = t / "05_pass2" / "_jury" / "calib-align"
        calalign = str(calalign_dir) if calalign_dir.is_dir() else ""
        argv = [str(qfile), str(cal), str(key)]
        if calalign:
            argv.append(calalign)
        argv += ["--binding", str(glos),
                 "--cand", str(t / "06_qa" / "mutants")]
        if _suppress_output("calib", argv) != 0:
            print("calibration FAILED - gate not trusted, forcing escalation")
            calib_args = ["--force-escalate"]
    # pick prints the gate-clean aliases it still needs pairs for (exit 3) so the
    # caller can run `pairs` and re-run pick; with pairs present it writes the sheet.
    argv = [
        "--mapping", str(map_path),
        "--gate", str(gate_dir),
        "--pairs", str(pairs_dir),
        *(["--panel-unreliable"] if pair_marker.is_file() else []),
        "--judges", " ".join(ctx.roster.judges),
        "--factqa", str(t / "06_qa" / "factqa"),
        "--require-factqa",
        "--adjudicate", str(t / "05_pass2" / "_jury" / "factqa"),
        "--align", str(align_dir),
        "--cand", str(t / "05_pass2"),
        "--binding", str(glos),
        "--inventions", str(t / "03_glossary" / "inventions.md"),
        "--source", str(src),
        "--questions", str(qfile),
        "--out-sheet", str(t / "05_pass2" / "decision-sheet.md"),
        "--out-shortlist-dir", str(t / "05_pass2" / "_bws"),
        # Machine-readable companion to the decision sheet: the verdict evidence
        # pick consumed, so an evidence run can be audited without scraping the
        # markdown verdict files. Derived data only; the sheet and verdicts stay
        # the source of truth.
        "--out-summary", str(t / "05_pass2" / "_jury" / "summary.json"),
        "--mode", "single" if ctx.roster.single_mode else "panel",
        *calib_args,
        *term_args,
        *aliases,
    ]
    return checks.run_scores("pick", argv)


def _pass_sig(t):
    """3-leg signature: passes:pairs:evidence.

    passes  - sorted, space-stripped aliases on PASS lines, joined with commas
    pairs   - number of verdict files in _jury/pairs/
    evidence - sha256 (first 16 hex chars) of concatenated cat output over
               candidates + gate + align + factqa + pairs + 06_qa/factqa,
               in that order (bash glob expansion order).
    """
    import hashlib

    sheet = t / "05_pass2" / "decision-sheet.md"
    try:
        text = sheet.read_text(encoding="utf-8", errors="replace")
    except Exception:
        text = ""
    passes_list = []
    for line in text.splitlines():
        m = re.search(r"^\| ([^|]+) \| PASS \|", line)
        if m:
            passes_list.append(m.group(1).replace(" ", ""))
    passes_list.sort()
    passes = ",".join(passes_list) + ("," if passes_list else "")

    pairs_dir = t / "05_pass2" / "_jury" / "pairs"
    try:
        pairs = len(globmod.glob(str(pairs_dir / "*.md")))
    except Exception:
        pairs = 0

    evidence_files = (
        sorted(globmod.glob(str(t / "05_pass2" / "*-[ABFZ].md")))
        + sorted(globmod.glob(str(t / "05_pass2" / "_jury" / "gate" / "*.md")))
        + sorted(globmod.glob(str(t / "05_pass2" / "_jury" / "align" / "*.md")))
        + sorted(globmod.glob(str(t / "05_pass2" / "_jury" / "factqa" / "*.md")))
        + sorted(globmod.glob(str(t / "05_pass2" / "_jury" / "pairs" / "*.md")))
        + sorted(globmod.glob(str(t / "06_qa" / "factqa" / "*.md")))
    )
    h = hashlib.sha256()
    for f in evidence_files:
        try:
            h.update(Path(f).read_bytes())
        except Exception:
            pass
    evidence = h.hexdigest()[:16]

    return f"{passes}:{pairs}:{evidence}"


def _parse_flag(out, prefix):
    """Replicates `sed -n 's/^<prefix>//p' | tr ' ' '\\n' | sort -u | tr '\\n' ' '`."""
    stream = ""
    for line in out.splitlines():
        if line.startswith(prefix):
            stream += line[len(prefix):] + "\n"
    # tr ' ' '\n': every space becomes a newline
    stream = stream.replace(" ", "\n")
    # sort -u: sorted unique lines (empty lines kept)
    if not stream.strip("\n"):
        return ""
    lines = sorted(set(stream.splitlines()))
    # tr '\n' ' ': newlines become spaces
    return "".join(l + " " for l in lines)


def _first_match_line(path, pattern):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    for line in text.splitlines():
        if re.search(pattern, line):
            return line
    return ""


def _in_done(done_rep, al):
    try:
        for line in Path(done_rep).read_text(encoding="utf-8").splitlines():
            if line == al:
                return True
    except Exception:
        pass
    return False


@register("rank")
def rank(ctx, args):
    from . import run_nested
    t = ctx.t
    # The repair ledger is scoped to THIS rank run: clear it so a candidate
    # repaired in an earlier rank invocation can be re-repaired now (and the
    # "already repaired this run" message stays true). The file is only ever
    # used within the rank loop.
    _ledger = t / ".deps" / "rank-repaired.txt"
    try:
        _ledger.unlink()
    except Exception:
        pass
    qfile = t / "06_qa" / "questions-quality.md"
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md",
                              "06_qa/questions-quality.md", "06_qa/terms.txt")
    if not qfile.is_file():
        print(f"missing {qfile} - run qlist first")
        raise SystemExit(1)
    helpers.qg_count_or_exit(ctx, str(qfile))
    candidates = sorted(m for m in globmod.glob(str(t / "05_pass2" / "*-[ABFZ].md")))
    if not candidates:
        print("no candidates - run produce phases first")
        raise SystemExit(1)
    cal = t / "05_pass2" / "_jury" / "calib"
    key = t / "06_qa" / "mutants" / "KEY.md"
    calalign_dir = t / "05_pass2" / "_jury" / "calib-align"
    calalign = str(calalign_dir) if calalign_dir.is_dir() else ""
    calib_files_now = sorted(globmod.glob(str(cal / "*.md"))) if cal.is_dir() else []
    # In single-model mode the calibration gate degenerates to a labeled plumbing
    # check: one voice cannot certify a panel, so rank never refuses on it.
    # The artefacts are kept as evidence and the roster stamp records the mode.
    if ctx.roster.single_mode:
        print("== rank: calibration NOT A CERTIFICATION (single-model mode) ==")
        calibration_present = key.is_file() and calib_files_now
    else:
        if not key.is_file() or not calib_files_now:
            print(f"rank: no calibration yet - run: literary-translation {ctx.textslug} mutate <good-candidate>")
            raise SystemExit(1)
        calibration_present = True
    # PIPELINE_NESTED=1 (settings quiet) has no export in Python; run_nested is the equivalent.
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    # Coverage gate: a brief decision that no question cites is a silent gap. A pilot run's
    # hangar ruling had none, and all three judges passed the catch-all Q11 without
    # ever looking at it. Refuse here, before any model call is spent.
    rcargs2 = []
    if glos.is_file():
        rcargs2 += ["--binding", str(glos)]
    terms = t / "06_qa" / "terms.txt"
    if terms.is_file():
        rcargs2 += ["--terms", str(terms)]
    inventions = t / "03_glossary" / "inventions.md"
    if inventions.is_file():
        rcargs2 += ["--inventions", str(inventions)]
    rulings_publish = t / "06_qa" / "rulings-publish.md"
    if rulings_publish.is_file():
        rcargs2 += ["--publish-list", str(rulings_publish)]
    idiom_disp = t / "07_fixes" / "idiom" / "dispositions.md"
    if idiom_disp.is_file():
        rcargs2 += ["--idiom-dispositions", str(idiom_disp)]
    if checks.run_scores("rulings-check", [str(brief), str(qfile), *rcargs2]) != 0:
        print("rank refused: uncited brief decisions (see rulings-check output)", file=sys.stderr)
        print("  generate a question for each (qlist), or mark the line 'waived: <reason>'", file=sys.stderr)
        raise SystemExit(2)
    # A stale calibration is re-judged before it is trusted.
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    if calibration_present:
        # A calibration verdict file exists, so its shared stamp must too — the
        # same fact-QA-style honesty as pick's verdict-bearing gates. A draft
        # calibration recorded by hand or wiped between rounds is refused, not
        # trusted.
        if calib_files_now:
            _require_shared_stamp(ctx, t, "calib", "calibration verdicts", "calib")
            if calalign:
                _require_shared_stamp(ctx, t, "calib-align", "calibration coverage verdicts", "calib")
        mutants = t / "06_qa" / "mutants"
        judge_fidelity = ctx.root / "prompts" / "judge-fidelity.md"
        align_prompt = ctx.root / "prompts" / "align.md"
        calib_stale = deps.dep_stale(ctx, "calib", str(qfile), str(brief), str(glos),
                                    str(judge_fidelity), str(src),
                                    str(mutants / "parent.md"),
                                    *_glob(mutants / "m*.md"),
                                    str(key),
                                    *_glob_files(cal / "*.md"))
        if not calib_stale:
            align_paths = [str(glos), str(align_prompt), str(brief), str(src),
                           str(t / "06_qa" / "source-sentences.md"),
                           str(mutants / "parent.md")]
            align_paths += _glob(mutants / "m*.md")
            align_paths += [str(key)]
            if calalign:
                align_paths += _glob(calalign_dir / "*.md")
            calib_stale = deps.dep_stale(ctx, "calib-align", *align_paths)
        if calib_stale:
            print("== rank: calibration stale - re-judging ==")
            run_nested(ctx, "calib")
        # A hash match is not enough: a truncated or hand-edited verdict can carry the
        # right mtime and still be malformed. Validate the cached calibration before
        # scores.py calib reads it; re-run calib to regenerate, do not rank on it.
        for f in _glob_files(cal / "*.md"):
            if not helpers.fidelity_cache_ok(ctx, str(f), str(qfile)):
                print(f"rank: cached calibration verdict is incomplete or malformed: {f} (re-run calib)", file=sys.stderr)
                raise SystemExit(1)
        if calalign:
            sent = t / "06_qa" / "source-sentences.md"
            if not sent.is_file():
                _suppress_stdout("number-sentences", [str(src), str(sent)])
            for f in globmod.glob(str(calalign_dir / "*.md")):
                if not Path(f).is_file():
                    continue
                if not helpers.align_cache_ok(ctx, f, str(sent)):
                    print(f"rank: cached calibration coverage verdict is incomplete or malformed: {f} (re-run calib)", file=sys.stderr)
                    raise SystemExit(1)
        if not ctx.roster.single_mode:
            print("== rank: calibration check ==")
            calib_argv = [str(qfile), str(cal), str(key)]
            if calalign:
                calib_argv.append(calalign)
            calib_argv += ["--binding", str(glos), "--cand", str(mutants)]
            if checks.run_scores("calib", calib_argv) != 0:
                print("rank: calibration FAILED - gate not trusted. Tune the question list / binding,")
                print("      regenerate mutants (mutate) and re-run calib; rank is blocked until it passes.")
                raise SystemExit(1)
        else:
            print("== rank: calibration NOT A CERTIFICATION (single-model mode) - continuing mechanically ==")
    else:
        if ctx.roster.single_mode:
            print("== rank: calibration NOT A CERTIFICATION (single-model mode) - no mutants/verdicts present; plumbing only ==")
    # Fail on a bad fact-QA roster before the gate spends calls. The chain itself
    # runs after the gate, so a repair is scored against the text that ships.
    r = ctx.roster
    if r.factqa_model:
        conflicts = r.family_conflicts(r.factqa_model)
        if conflicts:
            if r.single_mode:
                print(f"factqa: [SINGLE MODE] waived: FACTQA_MODEL '{r.factqa_model}' is the same family as producer {conflicts}", file=sys.stderr)
            else:
                print(f"factqa: FACTQA_MODEL '{r.factqa_model}' is the same family as producer {conflicts}; set FACTQA_MODEL to an independent model", file=sys.stderr)
                raise SystemExit(1)
    if helpers.factqa_agree_guard(ctx) != 0:
        raise SystemExit(1)
    # A round only counts as progress when the shippable set changes. Counting
    # verdict files made a re-judged or flipped verdict look like work, so a
    # contested pool could loop for hours without moving.
    SIG = _pass_sig(t)
    rank_max_calls = int(os.environ.get("RANK_MAX_CALLS", str(roster_mod.RANK_MAX_CALLS_DEFAULT)))
    rank_start = os.environ.get("RANK_START") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Aliases this invocation has already given its one contested-repair pass.
    # Pick asking to re-gate one again means the rework did not settle the
    # dissent, and another round would spend gate + fact-QA calls to learn the
    # same thing - so the loop escalates instead (docs/similar-projects-review.md,
    # candidate 1). Invocation-local by design: the persistent rank-repaired.txt
    # ledger keeps its documented cross-run "one repair per candidate" semantics.
    repaired_this_run = set()

    def rank_calls():
        # This invocation's spend only: rows from a concurrent run on another
        # text, or an earlier resume attempt, must not exhaust this round's
        # budget (runlog.count_rows_since filters by the writing process's
        # run id; an unreadable log is a loud error, never a silent zero).
        from .. import call, runlog
        return runlog.count_rows_since(ctx.root, rank_start, call.process_run_id())

    old_skip = os.environ.get("SKIP_BASELINES")
    os.environ["SKIP_BASELINES"] = "1"
    try:
        rnd = 1
        # A round that made progress (a repair, a rerun, fresh verdicts) can
        # legitimately need another pass: the Verne B run spent rounds 1-4 on
        # adjudication, two contested repairs and the pairwise slate, so the
        # pairs bought in round 4 were never aggregated. The progress guard
        # below still stops a spinning loop; this ceiling plus RANK_MAX_CALLS
        # bounds the cost. Keep it generous enough to finish after a late pair.
        for rnd in range(1, 13):
            if rnd > 1 and rank_calls() >= rank_max_calls:
                print(f"rank: call budget spent ({rank_calls()}/{rank_max_calls}) - stopping on the last decision sheet")
                raise SystemExit(1)
            # Gate first. It is the only phase that can repair a malformed cached verdict
            # and the only one that stages a fresh -F candidate, and either changes the
            # candidate pool that fact-QA is stamped against. Running it after fact-QA
            # left pick holding a chain that no longer matched the pool.
            print(f"== rank: gate (round {rnd}) ==")
            if run_nested(ctx, "gate") != 0:
                print("gate failed")
                raise SystemExit(1)
            print(f"== rank: factqa-all (round {rnd}) ==")
            if run_nested(ctx, "factqa-all") != 0:
                print("factqa-all failed")
                raise SystemExit(1)
            # Pairwise verdicts are evidence about specific candidate text. When the pool
            # or the brief moves, they describe something that no longer exists, and pick
            # refuses them. Clearing them lets pick ask for the pairs it needs.
            fresh = sorted(m for m in globmod.glob(str(t / "05_pass2" / "*-[ABFZ].md")))
            if deps.dep_stale(ctx, "pairs", str(brief), str(qfile), str(src), *fresh):
                print("rank: pairwise evidence is stale - clearing it")
                pairs_dir = t / "05_pass2" / "_jury" / "pairs"
                for f in pairs_dir.glob("*.md"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                (pairs_dir / "_panel-unreliable.json").unlink(missing_ok=True)
                (t / ".deps" / "pairs.json").unlink(missing_ok=True)
            print(f"== rank: pick (round {rnd}) ==")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = run_nested(ctx, "pick")
            OUT = buf.getvalue().rstrip("\n")
            if rc == 0:
                verdict = _first_match_line(t / "05_pass2" / "decision-sheet.md", "AUTO-SELECT|ESCALATE")
                print(f"rank: decided -> {verdict} (review 05_pass2/decision-sheet.md)")
                return 0
            if rc == 3:
                need = _parse_flag(OUT, "need pairs: ")
                if not need:
                    print("pick wants pairs but printed none:")
                    print(OUT)
                    raise SystemExit(1)
                print(f"== rank: pairs for {need} ==")
                if run_nested(ctx, "pairs", need.split()) != 0:
                    print("pairs failed")
                    raise SystemExit(1)
            elif rc == 4:
                print("== rank: factqa-adjudicate ==")
                if run_nested(ctx, "factqa-adjudicate") != 0:
                    print("factqa-adjudicate failed")
                    raise SystemExit(1)
                rerun = _parse_flag(OUT, "gate rerun needed: ")
                # Recurring-objection deadlock on the repair path: pick wants to
                # re-gate a candidate this run already gave its one repair pass.
                # The rework did not settle the dissent; another full round would
                # spend gate + fact-QA calls to learn the same thing.
                stuck = [al for al in (rerun.split() if rerun else []) if al in repaired_this_run]
                if stuck:
                    print(f"rank: deadlock: {', '.join(stuck)} still contested after this run's "
                          "repair pass - stopping for human review (decision-sheet.md records the "
                          "contested verdicts)")
                    raise SystemExit(1)
                if rerun:
                    print(f"== rank: gate 2 for {rerun} ==")
                    if run_nested(ctx, "gate", ["2"] + rerun.split()) != 0:
                        print("gate 2 failed")
                        raise SystemExit(1)
                    # A repair is the default, not a manual rescue: a candidate still
                    # contested by a single judge after its rerun gets one fixer pass,
                    # then the next round re-gates it. Set REPAIR_CONTESTED=0 to escalate.
                    if os.environ.get("REPAIR_CONTESTED", "1") == "1":
                        # One repair per candidate per rank run. A repair rewrites prose
                        # around the dissent, and the rewrite can raise fresh dissent, so
                        # repairing the repair turns one contested candidate into an
                        # unbounded loop. The ledger in the decision sheet decides the rest.
                        done_rep = t / ".deps" / "rank-repaired.txt"
                        to_fix = ""
                        for al in rerun.split():
                            if not _in_done(done_rep, al):
                                to_fix = f"{to_fix} {al}"
                        if to_fix.replace(" ", ""):
                            print(f"== rank: repair contested{to_fix} ==")
                            old_severity = os.environ.get("FIX_SEVERITY")
                            os.environ["FIX_SEVERITY"] = "any"
                            try:
                                if run_nested(ctx, "fix-gate", to_fix.split()) != 0:
                                    print("rank: repair pass failed; keep the contested verdicts", file=sys.stderr)
                            finally:
                                if old_severity is None:
                                    os.environ.pop("FIX_SEVERITY", None)
                                else:
                                    os.environ["FIX_SEVERITY"] = old_severity
                            (t / ".deps").mkdir(parents=True, exist_ok=True)
                            with open(done_rep, "a", encoding="utf-8") as fh:
                                for al in to_fix.split():
                                    fh.write(f"{al}\n")
                            repaired_this_run.update(to_fix.split())
                        else:
                            print("== rank: repair contested - already repaired this run; leaving them contested ==")
                fqa_rerun = _parse_flag(OUT, "fqa rerun needed: ")
                if fqa_rerun:
                    print(f"== rank: factqa-adjudicate 2 for {fqa_rerun} ==")
                    if run_nested(ctx, "factqa-adjudicate", ["2"] + fqa_rerun.split()) != 0:
                        print("factqa-adjudicate 2 failed")
                        raise SystemExit(1)
            else:
                print(f"pick failed (rc={rc}):")
                print(OUT)
                raise SystemExit(rc)
            # If a round produced no new adjudication/gate/pair verdicts, looping again
            # cannot resolve it (e.g. a split adjudication). Stop instead of spinning.
            new_sig = _pass_sig(t)
            if new_sig == SIG:
                print(f"rank: no progress (pick rc={rc}; no candidate text, verdict or shippable-set change this round) - unresolved, see decision-sheet.md")
                raise SystemExit(1)
            SIG = new_sig
        print(f"rank: still unresolved after {rnd} rounds - see decision-sheet.md notes")
        raise SystemExit(1)
    finally:
        if old_skip is None:
            os.environ.pop("SKIP_BASELINES", None)
        else:
            os.environ["SKIP_BASELINES"] = old_skip
