"""The end-to-end `run` phase: drive the pipeline with the human sign-offs waived.

A dedicated phase rather than an --auto flag on `prep`, because the choreography
runs well past the authoring half. Human sign-offs are recorded by the real
approval machinery — the same content-addressed rows in APPROVALS.tsv, the same
lapse-on-edit semantics — with the note "auto (e2e)" so an operator can tell
machine-recorded sign-offs from human ones. Deterministic gates are never
waived: contradiction checks, calibration, gate/pick, critique, polish and
publish's own gates all run, and any failure stops the run with the exact
command that unblocks the pipeline.

By default `run` is full-auto: it also waives the judgment stops — a contested
polish, a pending tokens-allow list and shadow dispositions (KEEP TARGET for
each disagreement) are auto-approved with a distinct "auto (e2e, ...)" note, a
closing waiver summary reports them, and the run publishes at the end through
publish's own gates. When pairwise judging escalates because the judges are not
order-consistent, full-auto adopts the advisory gate-health recommendation from
the decision sheet; every other ESCALATE (missing pairs, unresolved contested
evidence, calibration failure, a baseline lead) still stops the run.
`--gated` restores the step-by-step approval path: authoring sign-offs are still
auto-approved, but a contested polish, shadow dispositions and a pending
tokens-allow list stop the run for a human, an ESCALATE winner is never
resolved automatically, and the run hands the publish command to the operator
instead of running it.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from .. import approvals, call, deps
from ._registry import register


def _parse_args(args):
    gated = False
    publish_explicit = False
    no_canary = False
    no_foreword = False
    winner_hint = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--publish":
            publish_explicit = True
            i += 1
        elif a == "--gated":
            gated = True
            i += 1
        elif a == "--no-canary":
            no_canary = True
            i += 1
        elif a == "--no-foreword":
            no_foreword = True
            i += 1
        elif a == "--winner":
            if i + 1 >= len(args):
                print("run: --winner needs an alias (e.g. --winner bp-A)", file=sys.stderr)
                raise SystemExit(1)
            winner_hint = args[i + 1]
            i += 2
        elif a.startswith("--winner="):
            winner_hint = a.split("=", 1)[1]
            i += 1
        else:
            print(f"run: unknown argument '{a}' (usage: literary-translation <slug> run [--gated] [--no-canary] [--no-foreword] [--winner <alias>])",
                  file=sys.stderr)
            raise SystemExit(1)
    if winner_hint is not None and not re.fullmatch(r"[A-Za-z0-9_.-]+", winner_hint):
        print(f"run: --winner: invalid alias '{winner_hint}' (expected a candidate alias like bp-A)", file=sys.stderr)
        raise SystemExit(1)
    # Full-auto is the default: publish unless --gated restores the gated path.
    # --publish stays accepted (now implicit) so existing invocations keep working.
    publish = publish_explicit or not gated
    return publish, gated, no_canary, winner_hint, no_foreword


def _has_section(path):
    """A line starting "## " — the same rule the gate's flag list uses."""
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("## "):
                return True
    except Exception:
        return False
    return False


def _gate_pass_aliases(text):
    """The gate-PASS aliases from a decision sheet's fidelity table."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^\|\s*([A-Za-z0-9_.-]+)\s*\|\s*PASS\s*\|", line)
        if m:
            out.append(m.group(1))
    return out


def _escalation_recommendation_from_sheet(t):
    """The gate-health recommendation when the sheet escalated on judge reliability.

    Only the unreliable-pairwise-judges escalation is eligible for full-auto:
    the gate-health ranking was added for exactly that case, where the
    pairwise ordering is position noise rather than judgment. Other ESCALATE
    reasons (missing pairs, contested evidence, calibration failure, a baseline
    lead) remain human decisions.
    """
    sheet = t / "05_pass2" / "decision-sheet.md"
    try:
        text = sheet.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if "**ESCALATE**" not in text:
        return None
    reason = re.search(r"\*\*ESCALATE\*\*[^\n]*\n\s*Reason:\s*([^\n]+)", text)
    if not reason or not reason.group(1).strip().lower().startswith("judges not reliable:"):
        return None
    m = re.search(r"^Recommended operator choice \(gate health, advisory\):\s*([A-Za-z0-9_.-]+)\s*$",
                  text, re.M)
    return m.group(1) if m else None


def _approval_note(ctx, rel):
    """The latest recorded note for an approval row, or ''."""
    tsv = ctx.t / "APPROVALS.tsv"
    note = ""
    try:
        for line in tsv.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) >= 4 and parts[0] == rel:
                note = parts[3]
    except OSError:
        pass
    return note


def _winner_from_sheet(t):
    """(winner|None, reason, gate_pass_aliases) for the decision sheet.

    A gate-PASS alias list is needed to validate a --winner hint when the
    sheet ESCALATES."""
    sheet = t / "05_pass2" / "decision-sheet.md"
    try:
        text = sheet.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, "the decision sheet is missing (05_pass2/decision-sheet.md)", []
    m = re.search(r"\*\*AUTO-SELECT(?: \(fallback\))?: (\S+)\*\*", text)
    if m:
        return m.group(1), None, _gate_pass_aliases(text)
    if re.search(r"\*\*ESCALATE\*\*", text):
        return None, ("the decision sheet says ESCALATE - the operator decides "
                      "(review 05_pass2/decision-sheet.md, then run the publish command)"), \
            _gate_pass_aliases(text)
    return None, "the decision sheet carries no verdict (see 05_pass2/decision-sheet.md)", \
        _gate_pass_aliases(text)


def _resolve_winner(sheet_winner, winner_hint, gate_pass, why):
    """(effective_winner, note, stop_msg, stop_rc) for the decision sheet.

    winner is honoured only for gate-PASS candidates; a hint that conflicts with the
    sheet's own AUTO-SELECT is a refusal, not a silent override. note is printed
    when a hint was honoured; stop_msg/stop_rc carry the reason the run stops.
    """
    if sheet_winner is not None and winner_hint is not None and winner_hint != sheet_winner:
        # The hint is the operator's assertion of the winner; letting it silently
        # override the gates' own verdict would hide a decision made by the pipeline.
        return None, None, (f"--winner {winner_hint} conflicts with the decision sheet's AUTO-SELECT "
                           f"({sheet_winner}) - review 05_pass2/decision-sheet.md and drop the hint, or "
                           f"re-run rank"), 3
    if sheet_winner is not None:
        return sheet_winner, None, None, 0
    if winner_hint is not None:
        # The one human decision an end-to-end run cannot make: the operator
        # asserts the winner. The hint is only honoured when the candidate is a
        # gate-PASS row in the sheet; anything else stops the run.
        if winner_hint in gate_pass:
            return winner_hint, (f"the decision sheet ESCALATES; using the hinted winner {winner_hint} "
                                 f"(the sheet's gate table confirms it is a gate-PASS candidate)"), None, 0
        return None, None, (f"--winner {winner_hint} is not a gate-PASS candidate in "
                           f"05_pass2/decision-sheet.md (gate-PASS: {', '.join(gate_pass) or 'none'})"), 3
    return None, None, why, 3


def _produce_current(ctx):
    """True when produce already left current candidates (so canary already ran)."""
    try:
        from . import authoring_extra as ae
        t = ctx.t
        if not (t / ".deps" / "produce.json").is_file():
            return False
        src = ctx.src_file()
        if src is None:
            return False
        brief = t / "02_brief" / "brief.md"
        glos = t / "03_glossary" / "binding.md"
        inv = ae._inventions(ctx)
        lean = getattr(ctx.roster, "single_profile", "full") == "lean"
        outs = ae._produce_outputs(ctx, lean)
        if not all(p.is_file() for p in outs):
            return False
        ins = ae._produce_inputs(ctx, src, brief, glos, inv, lean)
        return not deps.dep_stale(ctx, "produce", *ins)
    except Exception:
        return False


def _critique_current(ctx, winner):
    """True when the approved critique list and its stamp are current.

    Re-running critique on a resume reuses cached critic runs (no model call)
    but still re-merges the carried list over the same runs, which can change
    critique.md's bytes and stale an otherwise-current polish stamp. When the
    approved list's stamp already matches these inputs, leave it untouched.
    """
    try:
        from .. import checks
        t = ctx.t
        cand = t / "05_pass2" / f"{winner}.md"
        critique_md = t / "07_fixes" / "critique.md"
        critique_sha = t / "07_fixes" / "critique.sha"
        stamp = t / ".deps" / "critique.json"
        if not (cand.is_file() and critique_md.is_file() and critique_sha.is_file()
                and stamp.is_file()):
            return False
        if not approvals.is_approved(ctx, "07_fixes/critique.md"):
            return False
        if critique_sha.read_text(encoding="utf-8").strip() != approvals.sha256_of(cand):
            return False
        src = ctx.src_file()
        if src is None:
            return False
        brief = t / "02_brief" / "brief.md"
        glos = t / "03_glossary" / "binding.md"
        qfile = t / "06_qa" / "questions-quality.md"
        inputs = [src, cand, brief, glos]
        ucp = t / "02_brief" / "ucp-list.md"
        if ucp.is_file():
            inputs.append(ucp)
        if qfile.is_file():
            inputs.append(qfile)
        rr = t / "07_fixes" / "reader-report.md"
        if rr.is_file():
            inputs.append(rr)
        inputs.append(ctx.root / "prompts" / "critique.md")
        # Symmetric with the phase's own stamp inputs: the idiom audit shapes
        # the merged list, so a changed audit must break the skip. Recorded
        # only when it exists there, checked only when it exists here.
        audit_md = t / "07_fixes" / "idiom" / "audit.md"
        if audit_md.is_file():
            inputs.append(audit_md)
        cdir = t / "07_fixes" / "_critique"
        expected = [cdir / f"run-{i}.md" for i in range(1, ctx.roster.critique_runs + 1)]
        # Mirror the phase's own reuse gate: the secondary critic's run is
        # evidence only when it exists (a failed critic2 warns and the union
        # continues without it), so requiring the file here would make the
        # skip unreachable forever on exactly those runs.
        extra = cdir / "run-extra.md"
        if ctx.roster.critic2 and extra.is_file():
            expected.append(extra)
        if not expected or not all(p.is_file() for p in expected):
            return False
        paths = [str(x) for x in inputs] + [str(p) for p in expected]
        pd = deps.dep_check_paths(ctx, "critique", *paths)
        rc = checks.run_scores("dep-check", [str(stamp)] + pd + ["--exact"])
        return rc == 0 and deps._roster_ok(stamp, ctx, "critique")
    except Exception:
        return False


def _polish_current(ctx, winner):
    """True when the winner's -P is present and its polish stamp is current.

    On a resume after publish refused downstream (reader probe, shadow), the
    polish phase would otherwise re-run fix-polish, the regression and the
    re-critique from scratch - paid work whose evidence is already stamped for
    these exact inputs. The stamp is the same exact dependency check publish
    uses; a stale stamp or missing -P still re-enters polish.
    """
    try:
        from .. import checks, helpers
        t = ctx.t
        p = f"{winner}-P"
        p_file = t / "05_pass2" / f"{p}.md"
        cand = t / "05_pass2" / f"{winner}.md"
        stamp = t / ".deps" / "polish.json"
        report = t / "09_final" / "polish-report.md"
        if not p_file.is_file() or not cand.is_file() or not stamp.is_file() or not report.is_file():
            return False
        src = ctx.src_file()
        if src is None:
            return False
        brief = t / "02_brief" / "brief.md"
        glos = t / "03_glossary" / "binding.md"
        pdst = helpers.polish_dep_paths(ctx, p, str(cand), str(src), str(brief), str(glos))
        pd = deps.dep_check_paths(ctx, "polish", *pdst)
        rc = checks.run_scores("dep-check", [str(stamp)] + pd + ["--exact"])
        if rc != 0 or not deps._roster_ok(stamp, ctx, "polish"):
            return False
        # A change-review FAIL binds no skip: a -P publish will refuse must
        # re-enter polish, not sail through resume into foreword/shadow spend.
        return not helpers.change_review_failed(t, p)
    except Exception:
        return False


def _polish_report_contested(ctx, winner):
    """True when the current polish report's final regression is CONTESTED."""
    try:
        text = (ctx.t / "09_final" / "polish-report.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    last = ""
    for line in text.splitlines():
        if line.startswith("VERIFY "):
            last = line.strip()
    return last == "VERIFY CONTESTED"


def _auto_approve(ctx, rel, note="auto (e2e)"):
    p = ctx.t / rel
    if p.is_file() and not approvals.is_approved(ctx, rel):
        print(f"run: auto-approving {rel}")
        approvals.approve(ctx, rel, note=note)


@register("run")
def run(ctx, args):
    # Imported here, not at module level: phases/__init__.py defines run_nested
    # after the submodules are imported, so a top-level import would be circular.
    from . import run_nested

    publish, gated, no_canary, winner_hint, no_foreword = _parse_args(args)
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/", file=sys.stderr)
        raise SystemExit(1)

    print("[AUTO RUN] human sign-offs waived; deterministic gates still run")
    if gated:
        print("run: --gated - a contested polish and a pending tokens-allow list still "
              "need a human; the run will not auto-publish")
    else:
        print("run: full-auto - a contested polish and a pending tokens-allow list are "
              "waived (noted), and the run publishes at the end")
    waivers = []
    print(f"run: {ctx.textslug}")

    def stop(msg, rc=1):
        if rc == call.QUOTA_EXIT:
            print("run: STOPPED - the provider quota is exhausted; this is not a phase "
                  "failure and no finished work was lost. Resume when the window resets: "
                  "the phases skip what is already current.", file=sys.stderr)
        if rc == call.CONTENT_FILTER_EXIT:
            print("run: STOPPED - a judge was refused by the provider content filter; this is "
                  "not a translation failure and no finished work was lost. Configure an "
                  "independent JUDGE_FALLBACK_MODEL (or resolve the refused input), then "
                  "resume: the phases skip what is already current.", file=sys.stderr)
        if rc == call.PROVIDER_INVALID_OUTPUT_EXIT:
            print("run: STOPPED - the provider repeatedly ended a response unexpectedly; this "
                  "is not a translation failure and no finished work was lost. The engine's "
                  "in-session retry loop was cut short. Configure an independent "
                  "JUDGE_FALLBACK_MODEL (or resolve the refused input), then resume: the "
                  "phases skip what is already current.", file=sys.stderr)
        print(f"run: STOPPED - {msg}", file=sys.stderr)
        raise SystemExit(rc)

    # -- authoring half: prep, auto-approving each checkpoint as it lands -----
    for _ in range(50):
        rc = run_nested(ctx, "prep")
        if rc == 0:
            break
        if rc != 3:
            stop(f"prep failed (rc={rc})", rc)
        pend = approvals.pending_reviews(ctx)
        if not pend:
            stop("prep raised the approval gate with nothing pending (unexpected state)", 3)
        for rel in pend:
            _auto_approve(ctx, rel)
    else:
        stop("prep kept requesting approval after auto-approval (unexpected state)", 3)

    # -- contradiction checks (deterministic) ---------------------------------
    rc = run_nested(ctx, "sweep")
    if rc != 0:
        stop("sweep failed (contradiction checks on the approved artefacts)", rc)

    # -- sharpness test --------------------------------------------------------
    if not no_canary:
        # On a resume, re-entering canary can re-classify an already-gated first
        # draft (its gate verdicts are now cached as clean) and plant a fresh set
        # of faults - a paid mutate call for an answer already given before
        # produce. Current candidates mean canary already passed; if produce is
        # stale (source/brief/binding/prompts changed), canary still runs.
        if _produce_current(ctx):
            print("run: skipping canary - produce already completed for the current inputs")
        else:
            rc = run_nested(ctx, "canary")
            if rc != 0:
                stop("canary failed - either the gate could not judge the first draft, or the "
                     "question set missed planted faults (see the canary output above)", rc)

    # -- candidates ------------------------------------------------------------
    rc = run_nested(ctx, "produce")
    if rc != 0:
        stop("produce failed (see the producer output above)", rc)

    # -- mutants: the one step with a human choice — a candidate to plant faults
    # around. The first producer's -A is re-gated (the gate's own auto-fix stages
    # a -F repair for a flagged candidate). The parent is the repaired -F when the
    # gate staged one; otherwise the -A itself, and never a candidate the gate
    # flags that the fixer did not repair.
    producers = ctx.roster.producers
    if not producers:
        stop("the roster has no producers", 1)
    first = producers[0]
    parent = t / "05_pass2" / f"{first}-A.md"
    if not parent.is_file():
        stop(f"no {first}-A.md candidate - produce did not leave one for the first producer", 1)
    rc = run_nested(ctx, "gate", ["1", f"{first}-A"])
    if rc != 0:
        stop(f"the gate could not judge {first}-A (rc={rc}) - re-run gate, fix the candidate with fix-gate, then re-run mutate", rc)
    flags = t / "07_fixes" / "_hot" / f"{first}-A.flags.md"
    if flags.is_file() and _has_section(flags):
        repaired = t / "05_pass2" / f"{first}-A-F.md"
        if repaired.is_file():
            parent = repaired
            print(f"run: {first}-A was flagged by the gate; using the gate's repaired {first}-A-F as the mutate parent")
        else:
            stop(f"the gate flags {first}-A and the fixer did not stage a {first}-A-F - "
                 f"re-run fix-gate (or gate), then re-run mutate", 2)
    rc = run_nested(ctx, "mutate", [str(parent)])
    if rc != 0:
        stop("mutate failed (calibration did not pass - tune the questions/binding, then re-run mutate)", rc)

    # -- pick -------------------------------------------------------------------
    rc = run_nested(ctx, "rank")
    if rc != 0:
        stop("rank failed (see the rank output above and 05_pass2/decision-sheet.md)", rc)
    sheet_winner, why, gate_pass = _winner_from_sheet(t)
    winner, note, stop_msg, stop_rc = _resolve_winner(sheet_winner, winner_hint, gate_pass, why)
    auto_pick = False
    if winner is None and not gated and winner_hint is None and sheet_winner is None:
        rec = _escalation_recommendation_from_sheet(t)
        if rec is not None and rec in gate_pass:
            winner = rec
            auto_pick = True
            note = (f"the decision sheet ESCALATES on unreliable pairwise judges; full-auto picked "
                    f"the gate-health recommendation {rec} (the sheet's gate table confirms it is "
                    "gate-PASS)")
    if winner is None:
        stop(stop_msg, stop_rc)
    if auto_pick:
        waivers.append(f"escalation pick {winner} (gate-health ranking)")
    if note:
        print(f"run: {note}")

    # -- idiom audit -----------------------------------------------------------
    # Before the critic list: every finding becomes an entry the critic cannot
    # drop, and publish refuses until each is closed or pinned.
    rc = run_nested(ctx, "idiom-audit", [winner])
    if rc != 0:
        stop(f"idiom-audit failed for {winner}", rc)

    # -- critique --------------------------------------------------------------
    if _critique_current(ctx, winner):
        print(f"run: skipping critique - 07_fixes/critique.md is approved and current")
    else:
        rc = run_nested(ctx, "critique", [winner])
        if rc != 0:
            stop(f"critique failed for {winner}", rc)
        # check-critique is advisory in the manual phase (the operator reviews
        # the list), but `run` is the operator here and waives that review only
        # to auto-approve: a failing format check must stop rather than be
        # signed off. The critique phase drops this marker on a passing check.
        if (t / ".deps" / "critique-check-fail").is_file():
            stop(f"the polish list failed check-critique (see the check-critique FAIL above) - "
                 f"fix or regenerate 07_fixes/critique.md, then: literary-translation "
                 f"{ctx.textslug} approve 07_fixes/critique.md (or re-run the critique phase) "
                 f"and re-run", 2)
    _auto_approve(ctx, "07_fixes/critique.md")

    # -- polish -----------------------------------------------------------------
    rel = f"05_pass2/{winner}-P.md"
    if _polish_current(ctx, winner):
        print(f"run: skipping polish - {rel} is current and verified (polish stamp matches)")
        if _polish_report_contested(ctx, winner):
            if not gated:
                _auto_approve(ctx, rel, note="auto (e2e, contested)")
                waivers.append(f"contested polish for {winner}")
            elif not approvals.is_approved(ctx, rel):
                stop(f"polish is contested for {winner} - review 05_pass2/{winner}-P.md and approve it, or run fix-gate; then publish", 3)
        else:
            _auto_approve(ctx, rel)
        rc = 0
    else:
        rc = run_nested(ctx, "polish", [winner])
        if rc == 0:
            _auto_approve(ctx, rel)
        elif rc == 3 and not gated:
            # Full-auto waives the contested-polish stop: the staged -P is approved
            # with a distinct note and the run continues. publish's own gates still
            # run, so an objectively bad -P is still refused downstream.
            _auto_approve(ctx, rel, note="auto (e2e, contested)")
            waivers.append(f"contested polish for {winner}")
        elif rc == 3:
            stop(f"polish is contested for {winner} - review 05_pass2/{winner}-P.md and approve it, or run fix-gate; then publish", 3)
        else:
            stop(f"polish failed for {winner} (rc={rc})", rc)

    # -- foreword (only a brief with a context note requires it) -----------------
    brief = t / "02_brief" / "brief.md"
    foreword_needed = brief.is_file() and re.search("context note", brief.read_text(encoding="utf-8", errors="replace"), re.I)
    if foreword_needed and no_foreword:
        # The operator declined the translator's note for this run. Loud, not
        # silent: recorded in the closing waivers, and carried into both the
        # auto-publish call and the hand-off command for --gated runs.
        print("run: --no-foreword - skipping the translator's note (the brief "
              "carries a context note; the operator opted out)")
        waivers.append("foreword skipped (--no-foreword)")
    elif foreword_needed:
        # The foreword is written for the polished winner, so the -P is the
        # reference text the phase quotes - passed explicitly so the phase does
        # not have to discover it from the pool (and refuses on ambiguity).
        rc = run_nested(ctx, "foreword", [str(t / "05_pass2" / f"{winner}-P.md")])
        if rc != 0:
            stop("foreword failed (see the foreword output above)", rc)
        _auto_approve(ctx, "09_final/foreword.md")

    # -- publish, or hand the command to the operator --------------------------
    publish_cmd = f"literary-translation {ctx.textslug} publish {winner}"
    if no_foreword:
        # The opt-out must survive the hand-off: a --gated run prints this
        # command for the operator, who would otherwise meet the foreword gate
        # with no way through except re-running the flag by hand.
        publish_cmd += " --no-foreword"
    if not publish:
        print()
        print(f"next: {publish_cmd}   (review the polished text first)")
        return 0

    tokens_rel = "09_final/tokens-allow.txt"
    tokens = t / tokens_rel
    if tokens.is_file() and not approvals.is_approved(ctx, tokens_rel):
        if gated:
            print(f"run: 09_final/tokens-allow.txt needs approval - review it, then run:", file=sys.stderr)
            print(f"  literary-translation {ctx.textslug} approve {tokens_rel}", file=sys.stderr)
            print(f"  then: {publish_cmd}", file=sys.stderr)
            raise SystemExit(2)
        # Full-auto: the allow-list is approved with a distinct auto note (so the
        # waiver is identifiable in APPROVALS.tsv, not just in the closing
        # summary) and the run continues.
        _auto_approve(ctx, tokens_rel, note="auto (e2e, tokens-allow)")
        waivers.append("tokens-allow.txt")

    # The cross-model shadow consensus check runs at publish; the shadow must be
    # drafted and stamped first (publish refuses an unstamped shadow).
    rc = run_nested(ctx, "shadow")
    if rc != 0:
        stop("shadow failed (see the shadow output above)", rc)

    pub_args = [winner]
    if no_foreword:
        pub_args.append("--no-foreword")
    if not gated:
        pub_args.append("--auto-dispositions")
    rc = run_nested(ctx, "publish", pub_args)
    if rc != 0:
        stop(f"publish refused the run (see the output above) - fix the refusal, then run: {publish_cmd}", rc)
    if not gated and _approval_note(ctx, "08_shadow/dispositions.md").startswith("auto (e2e"):
        if "shadow dispositions" not in waivers:
            waivers.append("shadow dispositions")
    if waivers:
        print("run: waivers used: " + "; ".join(waivers))
    return 0
