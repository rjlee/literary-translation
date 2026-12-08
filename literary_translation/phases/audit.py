"""Preflight/audit phases: health, doctor, prep, sweep, review, approve, restamp, reset, canary."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import approvals, checks, deps, helpers, runlog
from . import manifest
from ._registry import register


def _slug(ctx):
    return ctx.textslug


def _brief_check_args(t):
    """check-brief argv including every digest that exists, so the idiom
    inventory is cross-checked when the digest prompt carries Appendix C."""
    args = [str(t / "02_brief" / "brief.md")]
    for name in ("digest-1.md", "digest-2.md", "big-pickle.md", "deepseek.md"):
        p = t / "01_digest" / name
        if p.is_file():
            args += ["--idiom-inventory", str(p)]
    return args


PREP_STEPS = (
    # The authoring choreography: (phase, artefact it must leave behind).
    # "rulings" is the last step and has no artefact. An existing artefact
    # short-circuits the step (the digest step also re-verifies the brief).
    ("digest", "02_brief/brief.md"),
    ("glossary", "03_glossary/binding.md"),
    ("terms", "06_qa/terms.txt"),
    ("invent", "03_glossary/inventions.md"),
    ("voice", "03_glossary/voice-card.md"),
    ("qlist", "06_qa/questions-quality.md"),
    ("rulings", ""),
)


# Prompt templates every phase relies on. Shared by health and the check phase
# so the list cannot drift between the two.
REQUIRED_PROMPTS = (
    "digest crosscheck brief binding terms glossary ucp pass1 passtwo baseline "
    "qlist judge-fidelity judge-pair judge-core align mutate factqa-questions "
    "factqa-answer factqa-compare factqa-source-agree backtranslate shadow ping "
    "fix-gate critique fix-polish polish-review reader-questions reader-probe "
    "idiom-check idiom-audit foreword"
)


def _glob_literal(pattern):
    """Bash-glob semantics: expand a pattern to the matching files, or pass the
    literal pattern through when nothing matches. The shell passes the literal
    glob into dep-check (which reports it missing), so callers can see the
    verdict dir vanish; dropping the entry would hide a missing pool."""
    p = Path(pattern)
    try:
        matches = sorted(f for f in p.parent.glob(p.name) if f.is_file())
    except OSError:
        matches = []
    if matches:
        return [str(f) for f in matches]
    return [pattern]


def _agent_present(ctx, agent):
    """Where the runner agent is installed: the global config first, then the
    project-local copy (.opencode/agents/) that ships in this repo."""
    global_file = Path.home() / ".config" / "opencode" / "agent" / f"{agent}.md"
    if global_file.is_file():
        return True
    project_file = ctx.root / ".opencode" / "agents" / f"{agent}.md"
    if project_file.is_file():
        return True
    return False


@register("health")
def health(ctx, args):
    print(f"roster {ctx.roster_pinned or 'CODE DEFAULTS (no env file)'}")
    from ..roster import single_mode_banner
    banner = single_mode_banner(ctx.roster)
    if banner:
        print(banner)
    from ..languages import language_line
    line = language_line(ctx)
    if line:
        print(line)
    failed = 0
    engine = "opencode"
    try:
        from .. import call as call_mod
        engine = call_mod.engine_display_name()
    except Exception:
        pass
    for tool in [engine, "python3"]:
        try:
            loc = shutil.which(tool)
            if loc:
                print(f"  [ok]  {tool}: {loc}")
            else:
                print(f"  [FAIL] {tool} not on PATH (needed by the call wrapper)")
                failed = 1
        except Exception:
            print(f"  [FAIL] {tool} not on PATH (needed by the call wrapper)")
            failed = 1
    for f in ["literary_translation/call.py", "literary_translation/scores.py"]:
        p = ctx.root / f
        if not p.is_file():
            print(f"  [FAIL] missing {f}")
            failed = 1
    for a in ["headless", "headless-strict"]:
        if _agent_present(ctx, a):
            print(f"  [ok]  agent {a} present")
        else:
            print(f"  [FAIL] agent {a}.md missing (~/.config/opencode/agent/ or .opencode/agents/)")
            failed = 1
    if os.access(ctx.root, os.W_OK):
        print("  [ok]  repo writable (RUNLOG will be appended)")
    else:
        print(f"  [FAIL] {ctx.root} not writable (RUNLOG can't be appended)")
        failed = 1
    missing_prompts = False
    missing_names = []
    for p in REQUIRED_PROMPTS.split():
        if not (ctx.root / "prompts" / f"{p}.md").is_file():
            print(f"  [FAIL] prompts/{p}.md missing")
            failed = 1
            missing_prompts = True
            missing_names.append(p)
    if not missing_prompts:
        print(f"  [ok]  prompts/ complete ({len(REQUIRED_PROMPTS.split())} files)")
    else:
        print(f"  [FAIL] prompts/ incomplete ({len(missing_names)} missing: {' '.join(missing_names)})")
    hp = ctx.root / "00_health"
    hp.mkdir(parents=True, exist_ok=True)
    from .. import call as call_mod
    for e in list(ctx.roster.producers) + list(ctx.roster.judges):
        m = ctx.roster.engine_model(e)
        ping_tmo = int(os.environ.get("LT_TIMEOUT_PING") or "90")
        if m.startswith("local/"):
            ping_tmo = int(os.environ.get("LT_TIMEOUT_SLOW") or os.environ.get("LT_TIMEOUT_QWEN") or "900")
        elif m.endswith("-free"):
            ping_tmo = int(os.environ.get("LT_TIMEOUT_FREE") or "420")
        reasoning_list = (os.environ.get("LT_REASONING_OFF") or call_mod.LT_REASONING_OFF_DEFAULT).split()
        if m in reasoning_list:
            ping_tmo = int(os.environ.get("LT_TIMEOUT_THINKING") or os.environ.get("LT_TIMEOUT_PING") or "240")
        out = hp / f"{e}-ping.md"
        err = hp / f"{e}.err"
        try:
            call_mod.run(ctx, m, "ping", str(out), timeout=ping_tmo)
            print(f"  [ok]  {e} ({m}) answered")
            try:
                err.unlink()
            except Exception:
                pass
        except SystemExit:
            err_text = err.read_text(encoding="utf-8", errors="replace") if err.is_file() else ""
            print(f"  [FAIL] {e} ({m}): {err_text}")
            failed = 1
    shadow_covered = False
    for e in list(ctx.roster.producers) + list(ctx.roster.judges):
        if ctx.roster.engine_model(e) == ctx.roster.shadow_model:
            shadow_covered = True
    if not shadow_covered and ctx.roster.shadow_model:
        ping_tmo = int(os.environ.get("LT_TIMEOUT_PING") or "90")
        sm = ctx.roster.shadow_model
        if sm.startswith("local/"):
            ping_tmo = int(os.environ.get("LT_TIMEOUT_SLOW") or os.environ.get("LT_TIMEOUT_QWEN") or "900")
        elif sm.endswith("-free"):
            ping_tmo = int(os.environ.get("LT_TIMEOUT_FREE") or "420")
        reasoning_list = (os.environ.get("LT_REASONING_OFF") or call_mod.LT_REASONING_OFF_DEFAULT).split()
        if sm in reasoning_list:
            ping_tmo = int(os.environ.get("LT_TIMEOUT_THINKING") or os.environ.get("LT_TIMEOUT_PING") or "240")
        out = hp / "shadow-ping.md"
        err = hp / "shadow.err"
        try:
            call_mod.run(ctx, sm, "ping", str(out), timeout=ping_tmo)
            print(f"  [ok]  shadow ({sm}) answered")
            try:
                err.unlink()
            except Exception:
                pass
        except SystemExit:
            err_text = err.read_text(encoding="utf-8", errors="replace") if err.is_file() else ""
            print(f"  [FAIL] shadow ({sm}): {err_text}")
            failed = 1
    # Judge format probe
    fmt = hp / "format"
    fmt.mkdir(parents=True, exist_ok=True)
    (fmt / "q.md").write_text("Q01|QG|the candidate names the object in the source.\nQ02|QG|no count is changed.\n", encoding="utf-8")
    (fmt / "src.md").write_text("Deux lignes courtes.\n", encoding="utf-8")
    (fmt / "cand.md").write_text("Two short lines.\n", encoding="utf-8")
    (fmt / "sent.md").write_text("S1: Une ligne.\nS2: Une autre ligne.\n", encoding="utf-8")
    if os.environ.get("HEALTH_FORMAT", "1") != "0":
        for j in ctx.roster.judges:
            m = ctx.roster.engine_model(j)
            tmo = int(os.environ.get("LT_TIMEOUT_PING") or "90")
            if m.startswith("local/"):
                tmo = int(os.environ.get("LT_TIMEOUT_SLOW") or os.environ.get("LT_TIMEOUT_QWEN") or "900")
            elif m.endswith("-free"):
                tmo = int(os.environ.get("LT_TIMEOUT_FREE") or "420")
            reasoning_list = (os.environ.get("LT_REASONING_OFF") or call_mod.LT_REASONING_OFF_DEFAULT).split()
            if m in reasoning_list:
                tmo = int(os.environ.get("LT_TIMEOUT_THINKING") or os.environ.get("LT_TIMEOUT_PING") or "240")
            import io, contextlib
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    call_mod.run(ctx, m, "judge-fidelity", str(fmt / f"fid--{j}.md"),
                               str(fmt / "src.md"), str(fmt / "cand.md"), str(fmt / "q.md"), timeout=tmo)
            except SystemExit:
                print(f"  [FAIL] {j} format: judge-fidelity call failed (see 00_health/format/{j}.err)")
                failed = 1
                continue
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    call_mod.run(ctx, m, "align", str(fmt / f"align--{j}.md"),
                               str(fmt / "sent.md"), str(fmt / "cand.md"), timeout=tmo)
            except SystemExit:
                print(f"  [FAIL] {j} format: align call failed")
                failed = 1
                continue
            nq = sum(1 for line in (fmt / f"fid--{j}.md").read_text(encoding="utf-8").splitlines() if re.match(r"^Q[0-9]+\s*\|\s*(Yes|No|Maybe)", line))
            ns = sum(1 for line in (fmt / f"align--{j}.md").read_text(encoding="utf-8").splitlines() if re.match(r"^S[0-9]+\s*\|\s*(OK|MISSING|CHANGED)", line))
            if nq >= 2 and ns >= 2:
                print(f"  [ok]  {j} format: {nq} verdicts, {ns} coverage lines")
            else:
                print(f"  [FAIL] {j} format: {nq}/2 verdicts, {ns}/2 coverage lines (see 00_health/format/{j}.err)")
                failed = 1
    # baseline hygiene (warn, not fail)
    try:
        proc = subprocess.run(["git", "-C", str(ctx.root), "status", "--porcelain"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        if proc.returncode == 0:
            if proc.stdout.strip():
                print("  [warn] working tree has uncommitted changes (audit baseline not clean)")
            else:
                print("  [ok]  working tree clean")
    except Exception:
        pass
    if failed == 0:
        print("health OK - all engines responding and judge formats valid, ready to run")
        return 0
    print("health FAILED - fix the items above before starting a translating run")
    return 1


@register("doctor")
def doctor(ctx, args):
    from .. import approvals as appr
    src = ctx.src_file()
    t = ctx.t
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    qfile = t / "06_qa" / "questions-quality.md"
    print(f"doctor: {ctx.textslug}")
    print()
    print("## approvals")
    for c in manifest.checkpoints():
        if not (t / c).is_file():
            st = "MISSING"
        elif appr.is_approved(ctx, c):
            st = "approved"
        else:
            st = "NEEDS APPROVAL"
        print(f"  {c:<30} {st}")
    for f in sorted(t.glob("05_pass2/*-P.md")):
        rel = str(f.relative_to(t))
        if appr.is_approved(ctx, rel):
            st = "approved"
        else:
            st = "NEEDS APPROVAL"
        print(f"  {rel:<30} {st}")
    for rel in ["03_glossary/inventions.md", "08_shadow/dispositions.md", "09_final/tokens-allow.txt"]:
        if not (t / rel).is_file():
            continue
        if appr.is_approved(ctx, rel):
            st = "approved"
        else:
            st = "NEEDS APPROVAL"
        print(f"  {rel:<30} {st}")
    if not (t / ".deps" / "polish.json").is_file():
        for f in sorted(t.glob("05_pass2/*-P.md")):
            rel = str(f.relative_to(t))
            if appr.is_approved(ctx, rel):
                print(f"  {('warn: ' + rel):<30} approved but has no polish stamp; publish will refuse until polish --reuse")
    print()
    print("## stamps")
    if src:
        deps.stamp_state(ctx, "glossary", "03_glossary/binding.md", src, brief)
    deps.stamp_state(ctx, "terms", "06_qa/terms.txt", glos, brief, ctx.root / "prompts" / "terms.md")
    deps.stamp_state(ctx, "inventions", "03_glossary/inventions.md", brief, glos, ctx.root / "prompts" / "invent.md")
    qdeps = [brief, ctx.root / "prompts" / "judge-core.md", ctx.root / "prompts" / "qlist.md"]
    if glos.is_file():
        qdeps.append(glos)
    ucp = t / "02_brief" / "ucp-list.md"
    if ucp.is_file():
        qdeps.append(ucp)
    for d in sorted((t / "01_digest").glob("*.md")):
        qdeps.append(d)
    deps.stamp_state(ctx, "qlist", "06_qa/questions-quality.md", *qdeps)
    deps.stamp_state(ctx, "gate", "05_pass2/_jury/gate", qfile, brief, glos,
                     ctx.root / "prompts" / "judge-fidelity.md", str(src) if src else "",
                     *_glob_literal(str(t / "05_pass2" / "*-[ABFZ].md")),
                     *_glob_literal(str(t / "05_pass2" / "_jury" / "gate" / "*.md")))
    deps.stamp_state(ctx, "align", "05_pass2/_jury/align", glos, ctx.root / "prompts" / "align.md",
                     brief, str(src) if src else "", t / "06_qa" / "source-sentences.md",
                     *_glob_literal(str(t / "05_pass2" / "*-[ABFZ].md")),
                     *_glob_literal(str(t / "05_pass2" / "_jury" / "align" / "*.md")))
    deps.stamp_state(ctx, "calib", "05_pass2/_jury/calib", qfile, brief, glos,
                     ctx.root / "prompts" / "judge-fidelity.md", str(src) if src else "",
                     t / "06_qa" / "mutants" / "parent.md", *_glob_literal(str(t / "06_qa" / "mutants" / "m*.md")),
                     t / "06_qa" / "mutants" / "KEY.md",
                     *_glob_literal(str(t / "05_pass2" / "_jury" / "calib" / "*.md")))
    deps.stamp_state(ctx, "calib-align", "05_pass2/_jury/calib-align", glos, ctx.root / "prompts" / "align.md",
                     brief, str(src) if src else "", t / "06_qa" / "source-sentences.md",
                     t / "06_qa" / "mutants" / "parent.md", *_glob_literal(str(t / "06_qa" / "mutants" / "m*.md")),
                     t / "06_qa" / "mutants" / "KEY.md",
                     *_glob_literal(str(t / "05_pass2" / "_jury" / "calib-align" / "*.md")))
    fqev = helpers.factqa_evidence(ctx, *list(t.glob("05_pass2/*-[ABFZ].md")))
    deps.stamp_state(ctx, "factqa", "06_qa/factqa", str(src) if src else "", brief,
                     ctx.root / "prompts" / "factqa-questions.md",
                     ctx.root / "prompts" / "factqa-answer.md",
                     ctx.root / "prompts" / "factqa-compare.md",
                     ctx.root / "prompts" / "backtranslate.md",
                     ctx.root / "prompts" / "factqa-source-agree.md",
                     *_glob_literal(str(t / "05_pass2" / "*-[ABFZ].md")), *fqev)
    deps.stamp_state(ctx, "factqa-adj", "factqa adjudication", ctx.root / "prompts" / "judge-fidelity.md",
                     brief, glos, *_glob_literal(str(t / "06_qa" / "factqa" / "*.adj.md")))
    deps.stamp_state(ctx, "pairs", "05_pass2/_jury/pairs", brief, qfile, str(src) if src else "",
                     *_glob_literal(str(t / "05_pass2" / "*-[ABFZ].md")),
                     *_glob_literal(str(t / "05_pass2" / "_jury" / "pairs" / "*.md")))
    deps.stamp_state(ctx, "reader-questions", "06_qa/reader-questions.md",
                     src, brief, ctx.root / "prompts" / "reader-questions.md")
    for f in sorted(t.glob("05_pass2/*-P.md")):
        p = f.name[:-3]
        cand = t / "05_pass2" / f"{p[:-2]}.md"
        pd = helpers.polish_dep_paths(ctx, p, str(cand), src, brief, glos)
        deps.stamp_state(ctx, "polish", f"polish {p}", *pd)
    sh = t / "08_shadow" / "independent.md"
    sm = t / "08_shadow" / "model.txt"
    shdeps = [src, brief] if src else [brief]
    if glos.is_file():
        shdeps.append(glos)
    shdeps += [ctx.root / "prompts" / "shadow.md", sm, sh]
    deps.stamp_state(ctx, "shadow", "08_shadow", *shdeps)
    if (t / "08_shadow" / "shadow-diff.md").is_file() and (t / "08_shadow" / "dispositions.md").is_file():
        deps.stamp_state(ctx, "dispositions", "08_shadow/dispositions.md",
                         t / "08_shadow" / "shadow-diff.md", t / "08_shadow" / "dispositions.md")
    print()
    print("## evidence")
    deps.evidence_state(ctx, "00_source source", str(src) if src else None)
    deps.evidence_state(ctx, "02_brief/brief.md", str(brief))
    deps.evidence_state(ctx, "03_glossary/binding.md", str(glos))
    deps.evidence_state(ctx, "06_qa/questions-quality.md", str(qfile))
    deps.evidence_state(ctx, "06_qa/terms.txt", str(t / "06_qa" / "terms.txt"))
    deps.evidence_state(ctx, "06_qa/factqa/questions.md", str(t / "06_qa" / "factqa" / "questions.md"))
    deps.evidence_state(ctx, "06_qa/factqa/answers-source.md", str(t / "06_qa" / "factqa" / "answers-source.md"))
    deps.evidence_state(ctx, "06_qa/factqa/answers-source.unverified", str(t / "06_qa" / "factqa" / "answers-source.unverified"))
    deps.evidence_state(ctx, "03_glossary/inventions.md", str(t / "03_glossary" / "inventions.md"))
    deps.evidence_state(ctx, "06_qa/reader-questions.md", str(t / "06_qa" / "reader-questions.md"))
    deps.evidence_state(ctx, "06_qa/reader-answers.md", str(t / "06_qa" / "reader-answers.md"))
    deps.evidence_state(ctx, "08_shadow/independent.md", str(t / "08_shadow" / "independent.md"))
    deps.evidence_state(ctx, "08_shadow/model.txt", str(t / "08_shadow" / "model.txt"))
    deps.evidence_state(ctx, "08_shadow/dep.json", str(t / "08_shadow" / "dep.json"))
    deps.evidence_state(ctx, "08_shadow/shadow-diff.md", str(t / "08_shadow" / "shadow-diff.md"))
    deps.evidence_state(ctx, "08_shadow/dispositions.md", str(t / "08_shadow" / "dispositions.md"))
    deps.evidence_state(ctx, "09_final/target.md", str(t / "09_final" / "target.md"))
    deps.evidence_state(ctx, "09_final/tokens-allow.txt", str(t / "09_final" / "tokens-allow.txt"))
    print(f"  gate verdicts: {helpers.count_md(t / '05_pass2' / '_jury' / 'gate')}")
    print(f"  align verdicts: {helpers.count_md(t / '05_pass2' / '_jury' / 'align')}")
    print(f"  pair verdicts: {helpers.count_md(t / '05_pass2' / '_jury' / 'pairs')}")
    print(f"  fact-QA comparisons: {helpers.count_md(t / '06_qa' / 'factqa')}")
    return 0


@register("check")
def check(ctx, args):
    """Read-only readiness report: static setup, stale approvals, stale stamps,
    rulings coverage, gate evidence, and the state-driven next step.

    This is the runbook's pre-long-run verification compiled into one command:
    it never runs a model call and never writes to the text directory.
    """
    import hashlib
    import json

    from . import manifest

    t = ctx.t
    tslug = ctx.textslug
    failed = False

    def fail(msg):
        nonlocal failed
        print(f"  [FAIL] {msg}")
        failed = True

    def ok(msg):
        print(f"  [ok]  {msg}")

    # ---- setup (static; the roster itself is resolved by the CLI before
    # dispatch — a malformed roster never reaches this function) ----
    print("setup:")
    engine = "opencode"
    try:
        from .. import call as call_mod
        engine = call_mod.engine_display_name()
    except Exception:
        pass
    for tool in ["git", engine, "python3"]:
        if shutil.which(tool):
            ok(f"{tool} on PATH")
        else:
            fail(f"{tool} not on PATH")
    for a in ["headless", "headless-strict"]:
        if _agent_present(ctx, a):
            ok(f"agent {a} present")
        else:
            fail(f"agent {a}.md missing (~/.config/opencode/agent/ or .opencode/agents/)")
    missing_prompts = [p for p in REQUIRED_PROMPTS.split()
                       if not (ctx.root / "prompts" / f"{p}.md").is_file()]
    if missing_prompts:
        fail(f"prompts/ missing: {', '.join(missing_prompts)}")
    else:
        ok(f"prompts/ ({len(REQUIRED_PROMPTS.split())} files)")
    if os.access(ctx.root, os.W_OK):
        ok("repo writable (RUNLOG will be appended)")
    else:
        fail(f"{ctx.root} not writable (RUNLOG cannot be appended)")

    # ---- approvals (hash-check every row; last row wins, same rule as
    # approvals.is_approved) ----
    print("approvals:")
    tsv = t / "APPROVALS.tsv"
    if not tsv.is_file():
        print("  [--]  no APPROVALS.tsv")
    else:
        last = {}
        for line in tsv.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if parts and parts[0]:
                last[parts[0]] = parts[1] if len(parts) > 1 else ""
        bad = []
        for rel, h in last.items():
            p = t / rel
            if not p.is_file():
                bad.append((rel, "missing"))
                continue
            if approvals.sha256_of(p) != h:
                bad.append((rel, "stale"))
        if bad:
            for rel, why in bad:
                print(f"  [FAIL] {rel}: {why}")
            failed = True
        else:
            ok(f"{len(last)} approvals current")

    # ---- stamps (in-process mirror of bin/stampcheck.py's report) ----
    print("stamps:")
    deps_dir = t / ".deps"
    if not deps_dir.is_dir():
        print("  [--]  no .deps directory")
    else:
        for f in sorted(deps_dir.glob("*.json")):
            try:
                recorded = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                fail(f"{f.name}: unreadable stamp")
                continue
            if not isinstance(recorded, dict):
                fail(f"{f.name}: malformed (not a JSON object)")
                continue
            bad = []
            for path, want in recorded.items():
                if not isinstance(path, str) or not isinstance(want, str):
                    bad.append("malformed entry")
                    continue
                p = Path(path)
                if not p.exists():
                    bad.append(f"missing: {p.name}")
                    continue
                h = hashlib.sha256()
                h.update(p.read_bytes())
                if h.hexdigest() != want:
                    bad.append(f"changed: {p.name}")
            if bad:
                failed = True
                print(f"  [FAIL] {f.name}: {'; '.join(bad)}")
            else:
                ok(f.name)

    # ---- coverage: every brief decision is cited or explicitly waived ----
    print("coverage:")
    brief = t / "02_brief" / "brief.md"
    qfile = t / "06_qa" / "questions-quality.md"
    if not brief.is_file() or not qfile.is_file():
        print("  [--]  brief/questions missing; coverage check skipped")
    else:
        glos = t / "03_glossary" / "binding.md"
        terms = t / "06_qa" / "terms.txt"
        inventions = t / "03_glossary" / "inventions.md"
        rulings_publish = t / "06_qa" / "rulings-publish.md"
        rcargs = []
        if glos.is_file():
            rcargs += ["--binding", str(glos)]
        if terms.is_file():
            rcargs += ["--terms", str(terms)]
        if inventions.is_file():
            rcargs += ["--inventions", str(inventions)]
        if rulings_publish.is_file():
            rcargs += ["--publish-list", str(rulings_publish)]
        # A keep-pin ruling has no question to answer: its check is the idiom
        # gate, which reads the audit's RULED|Rn disposition. Passing the
        # evidence keeps coverage honest instead of asking for a waiver.
        idiom_disp = t / "07_fixes" / "idiom" / "dispositions.md"
        if idiom_disp.is_file():
            rcargs += ["--idiom-dispositions", str(idiom_disp)]
        if checks.run_scores("rulings-check", [str(brief), str(qfile), *rcargs]) != 0:
            fail("rulings-check: uncited brief decisions (see output above)")
        else:
            ok("rulings-check")

    # ---- gate evidence (compact; the full stamp listing is doctor's job) ----
    print("evidence:")
    gate_dir = t / "05_pass2" / "_jury" / "gate"
    if not gate_dir.is_dir() or not any(gate_dir.glob("*.md")):
        print("  [--]  gate: no verdicts yet (rank not run)")
    else:
        ok(f"gate: {helpers.count_md(gate_dir)} verdicts")
    calib = t / "05_pass2" / "_jury" / "calib"
    if calib.is_dir() and any(calib.glob("*.md")):
        ok("calibration: verdicts present (rank verifies the full check)")
    elif not ctx.roster.single_mode:
        print("  [--]  calibration: not run yet (rank needs: literary-translation %s mutate <candidate>)" % tslug)

    # ---- the state-driven next step (read-only suggestion, never a command) ----
    nxt = manifest.next_step(ctx)
    if nxt:
        print(f"next: literary-translation {tslug} {nxt}")
    else:
        print("next: (nothing to do - the pipeline is done or needs sign-off)")

    if failed:
        print("check: FAIL")
        return 1
    print("check: OK")
    return 0



@register("review")
def review(ctx, args):
    # --next is an opt-in flag (the default output is unchanged): print the
    # state-driven "which step next" suggestion at the end of the review.
    show_next = "--next" in args
    args = [a for a in args if a != "--next"]
    t = ctx.t
    print(f"checkpoints for {ctx.textslug}:")
    for c in manifest.checkpoints():
        if not (t / c).is_file():
            st = "MISSING (draft it)"
        elif approvals.is_approved(ctx, c):
            st = "approved"
        else:
            st = "NEEDS APPROVAL"
        print(f"  {c:<30} {st}")
    print(f"approve: literary-translation {ctx.textslug} approve <relpath> [--note \"...\"]")
    cal = t / "05_pass2" / "_jury" / "calib"
    key = t / "06_qa" / "mutants" / "KEY.md"
    if key.is_file() and any(cal.glob("*.md")):
        calalign = t / "05_pass2" / "_jury" / "calib-align"
        calalign = str(calalign) if calalign.is_dir() else ""
        qfile = t / "06_qa" / "questions-quality.md"
        argv = [str(qfile), str(cal), str(key)]
        if calalign:
            argv.append(calalign)
        argv += ["--binding", str(t / "03_glossary" / "binding.md"), "--cand", str(t / "06_qa" / "mutants")]
        rc = checks.run_scores("calib", argv)
        if rc == 0:
            print("calibration: PASS (rank allowed)")
        else:
            print("calibration: FAIL (rank blocked - tune questions/binding, re-run mutate)")
    else:
        print("calibration: not run yet (rank needs: literary-translation {0} mutate <candidate>)".format(ctx.textslug))
    stale = ""
    src = ctx.src_file()
    if deps.dep_stale(ctx, "terms", t / "03_glossary" / "binding.md", t / "02_brief" / "brief.md", ctx.root / "prompts" / "terms.md"):
        stale += " 06_qa/terms.txt"
    if deps.dep_stale(ctx, "glossary", src, t / "02_brief" / "brief.md"):
        stale += " 03_glossary/binding.md"
    if deps.dep_stale(ctx, "gate", t / "06_qa" / "questions-quality.md", t / "02_brief" / "brief.md",
                     t / "03_glossary" / "binding.md", ctx.root / "prompts" / "judge-fidelity.md",
                     src, *[f for f in t.glob("05_pass2/*-[ABFZ].md")]):
        stale += " 05_pass2/_jury/gate"
    if stale:
        print(f"STALE (re-run the phase that builds it):{stale}")
        for s in stale.split():
            if s.endswith("05_pass2/_jury/gate"):
                qfile = t / "06_qa" / "questions-quality.md"
                brief = t / "02_brief" / "brief.md"
                glos = t / "03_glossary" / "binding.md"
                out = checks.run_scores_quiet("dep-check", [str(t / ".deps" / "gate.json"), str(qfile), str(brief), str(glos),
                                                            str(ctx.root / "prompts" / "judge-fidelity.md"),
                                                            str(src), *[str(f) for f in t.glob("05_pass2/*-[ABFZ].md")]])
                if out:
                    print("\n".join(f"  {line}" for line in out.splitlines()))
                pub = [f for f in t.glob("05_pass2/_jury/gate/*-P--*.md") if f.is_file()]
                if pub:
                    print("  note: the published target's own verdicts are cached separately")
                    print("        (polish re-judges them); this stamp covers the candidate pool.")
    if show_next:
        nxt = manifest.next_step(ctx)
        if nxt:
            print(f"next: literary-translation {ctx.textslug} {nxt}")
        else:
            print("next: (nothing to do - the pipeline is done or needs sign-off)")
    return 0


@register("approve")
def approve(ctx, args):
    art = args[0] if args else ""
    note = ""
    if len(args) >= 2:
        if args[1] != "--note":
            print(f"approve: unknown argument '{args[1]}' (usage: literary-translation <text> approve <artefact> [--note \"...\"])", file=sys.stderr)
            raise SystemExit(1)
        if len(args) == 2:
            print("approve: --note requires a value", file=sys.stderr)
            raise SystemExit(1)
        note = args[2]
        if len(args) > 3:
            print(f"approve: unknown argument(s): {' '.join(args[3:])}", file=sys.stderr)
            raise SystemExit(1)
    checkpoint_names = approvals.CHECKPOINTS
    allowed = set(checkpoint_names)
    allowed.add("03_glossary/inventions.md")
    allowed.add("08_shadow/dispositions.md")
    allowed.add("09_final/tokens-allow.txt")

    if art not in allowed:
        if not re.fullmatch(r"05_pass2/[A-Za-z0-9_.-]+-P\.md", art or ""):
            print(f"unknown checkpoint: '{art}' (one of: {' '.join(checkpoint_names)}, 05_pass2/<alias>-P.md, 08_shadow/dispositions.md, 09_final/tokens-allow.txt)", file=sys.stderr)
            raise SystemExit(1)
    t = ctx.t
    abs_path = t / art
    if not abs_path.is_file():
        print(f"cannot approve missing {abs_path}", file=sys.stderr)
        raise SystemExit(1)
    if art == "08_shadow/dispositions.md" and not (t / "08_shadow" / "shadow-diff.md").is_file():
        print("cannot approve dispositions before a shadow diff exists; run shadow/publish to produce 08_shadow/shadow-diff.md", file=sys.stderr)
        raise SystemExit(1)
    # Note: approving a -P does NOT prove the regression was re-run for that
    # text. Publish is the gate that checks the polish stamp, so a stale or
    # unstamped -P cannot reach a published target even when the approval is
    # recorded. The approval is the human sign-off; publish is the refusal.
    # Make the missing-evidence case visible at approval time too: the ledger
    # would otherwise look like sign-off on a regression-free -P. The legacy
    # approve flow still records (publish refuses); the warning is not a
    # refusal.
    if re.fullmatch(r"05_pass2/[A-Za-z0-9_.-]+-P\.md", art or ""):
        stamp = t / ".deps" / "polish.json"
        if not stamp.is_file():
            print(f"warning: {art} has no polish stamp - this approval proves nothing about the regression; publish will refuse. Re-run polish first if the regression has not been re-run.", file=sys.stderr)
    # Notes are TSV row content: refuse newlines/tabs rather than let a note
    # silently inject or corrupt a row (same rule as approvals.approve).
    note = approvals.sanitize_note(note)
    h = approvals.sha256_of(abs_path)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(t / "APPROVALS.tsv", "a", encoding="utf-8") as fh:
        fh.write(f"{art}\t{h}\t{ts}\t{note}\n")
    if art == "08_shadow/dispositions.md":
        deps.dep_record_required(ctx, "dispositions", t / "08_shadow" / "shadow-diff.md", t / art)
    print(f"approved: {art}")
    return 0


@register("restamp")
def restamp(ctx, args):
    what = args[0] if args else ""
    t = ctx.t
    src = ctx.src_file()
    if what == "glossary":
        art = "03_glossary/binding.md"
        dps = [p for p in [src, t / "02_brief" / "brief.md"] if p is not None]
    elif what == "terms":
        art = "06_qa/terms.txt"
        dps = [t / "03_glossary" / "binding.md", t / "02_brief" / "brief.md", ctx.root / "prompts" / "terms.md"]
    else:
        print(f"restamp: unknown artefact '{what}' (glossary|terms)", file=sys.stderr)
        raise SystemExit(1)
    if not (t / art).is_file():
        print(f"restamp: {art} does not exist", file=sys.stderr)
        raise SystemExit(1)
    approvals.require_approved(ctx, art)
    deps.dep_record_required(ctx, what, *dps)
    print(f"restamped {art} against its current inputs (approval verified)")
    return 0


@register("reset")
def reset(ctx, args):
    if not args or args[0] != "--yes":
        print(f"reset deletes all generated artefacts for {ctx.textslug} (keeps 00_source/).")
        print(f"re-run with: literary-translation {ctx.textslug} reset --yes")
        raise SystemExit(1)
    t = ctx.t
    published = t / "09_final" / "target.md"
    if published.is_file():
        print(f"reset: WARNING - 09_final/target.md (the published target) is deleted by reset", file=sys.stderr)
    for d in ["01_digest", "02_brief", "03_glossary", "04_pass1", "05_pass2", "06_qa", "07_fixes", "08_shadow", "09_final", ".deps"]:
        shutil.rmtree(t / d, ignore_errors=True)
    try:
        (t / "APPROVALS.tsv").unlink()
    except FileNotFoundError:
        pass
    print(f"reset {ctx.textslug}: kept 00_source/ only; run digest to start over")
    return 0


@register("prep")
def prep(ctx, args):
    from . import run_nested
    t = ctx.t
    src = ctx.src_file()
    if not src:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    words = len(src.read_text(encoding="utf-8").split())
    print(f"prep: {ctx.textslug} ({words} words, {len(ctx.roster.producers)} producer(s), {len(ctx.roster.judges)} judge(s))")
    print(f"prep: judges {' '.join(ctx.roster.judges)} | critic {ctx.roster.critic or 'none'} | shadow {ctx.roster.shadow_model or 'none'}")
    aud = t / "00_source" / "audience.md"
    if aud.is_file() and (t / "02_brief" / "brief.md").is_file():
        rc = checks.run_scores("check-audience", [str(t / "02_brief" / "brief.md"), str(aud)])
        if rc != 0:
            print("prep: 00_source/audience.md is present but 02_brief/brief.md does not pin it", file=sys.stderr)
            print("  edit the brief to add a numbered Audience decision, then approve it", file=sys.stderr)
            raise SystemExit(1)
    for step_spec in PREP_STEPS:
        step, out_rel = step_spec
        out = t / out_rel if out_rel else None
        if out is not None and out.is_file():
            if step == "digest":
                if checks.run_scores("check-brief", _brief_check_args(t)) != 0:
                    print("prep: existing 02_brief/brief.md fails check-brief; fix it, then re-run prep", file=sys.stderr)
                    raise SystemExit(1)
            print(f"prep: {step} done ({out.name})")
        elif step == "invent" and (t / ".deps" / "invent-none").is_file() and not helpers.glossary_marks_invent((t / "03_glossary" / "binding.md").read_text(encoding="utf-8") if (t / "03_glossary" / "binding.md").is_file() else ""):
            print(f"prep: {step} done (nothing to pin)")
        else:
            print(f"prep: {step}")
            rc = run_nested(ctx, step)
            if rc != 0:
                raise SystemExit(rc)
        pend = approvals.pending_reviews(ctx)
        if pend:
            print()
            print("prep stopped: review and approve before prose is produced")
            for one in pend:
                print(f"  {one}")
            print()
            print(f"  literary-translation {ctx.textslug} approve <relpath> [--note \"...\"]")
            print(f"  then re-run: literary-translation {ctx.textslug} prep")
            raise SystemExit(3)
    print()
    for c in ["02_brief/brief.md", "03_glossary/binding.md", "06_qa/questions-quality.md", "06_qa/terms.txt"]:
        if not approvals.is_approved(ctx, c):
            print(f"prep: {c} is not approved", file=sys.stderr)
            raise SystemExit(3)
    print("prep complete: every authoring artefact is approved")
    print(f"next: literary-translation {ctx.textslug} sweep   (contradiction checks, no model calls)")
    return 0


@register("sweep")
def sweep(ctx, args):
    import tempfile
    t = ctx.t
    failed = 0

    def run_check(label, *argv_check):
        nonlocal failed
        out_dir = Path(tempfile.mkdtemp(prefix=".sweep."))
        out_file = out_dir / "out.txt"
        try:
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = checks.run_scores(*argv_check)
        except SystemExit as e:
            # Do not discard the buffer: the captured output is the only evidence
            # for what failed, and re-creating buf would drop it.
            rc = e.code if isinstance(e.code, int) else 1
        if rc == 0:
            print(f"  [ok]   {label}")
        else:
            print(f"  [FAIL] {label}")
            print("\n".join(f"         {line}" for line in buf.getvalue().splitlines()[:12]))
            failed = 1
        shutil.rmtree(out_dir, ignore_errors=True)

    print(f"sweep: {ctx.textslug}")
    if (t / "09_final" / "target.md").is_file():
        print("sweep: note - this text is archived (09_final/target.md); checks added after it shipped are not retroactive defects")
    checked = 0
    brief = t / "02_brief" / "brief.md"
    if brief.is_file():
        checked += 1
        run_check("brief decisions are numbered", "check-brief", _brief_check_args(t))
        aud = t / "00_source" / "audience.md"
        if aud.is_file():
            checked += 1
            run_check("brief pins the audience note", "check-audience", [str(brief), str(aud)])
    qfile = t / "06_qa" / "questions-quality.md"
    if qfile.is_file():
        checked += 1
        run_check("questions well-formed", "check-questions", [str(qfile)])
        rargs = ["--publish-list", str(t / "06_qa" / "rulings-publish.md")]
        glos = t / "03_glossary" / "binding.md"
        if glos.is_file():
            rargs += ["--binding", str(glos)]
        terms = t / "06_qa" / "terms.txt"
        if terms.is_file():
            rargs += ["--terms", str(terms)]
        inv = t / "03_glossary" / "inventions.md"
        if inv.is_file():
            rargs += ["--inventions", str(inv)]
        idiom_disp = t / "07_fixes" / "idiom" / "dispositions.md"
        if idiom_disp.is_file():
            rargs += ["--idiom-dispositions", str(idiom_disp)]
        run_check("every brief decision has a check", "rulings-check", [str(brief), str(qfile)] + rargs)
    else:
        print("  [--]   no question set yet")
    voice_stamp = t / ".deps" / "voice-card.json"
    if voice_stamp.is_file():
        checked += 1
        run_check("voice card matches the brief it was written against", "dep-check", [str(voice_stamp), "--self"])
    inv = t / "03_glossary" / "inventions.md"
    if inv.is_file():
        checked += 1
        hear_dir = t / "03_glossary" / "hear" / "verdicts"
        hear_args = ["--hear", str(hear_dir)] if hear_dir.is_dir() else []
        run_check("inventions table is publishable", "inventions-check",
                  [str(inv), str(t / "03_glossary" / "binding.md"), "--brief", str(brief)] + hear_args)
        if qfile.is_file():
            checked += 1
            run_check("names do not contradict the question set", "policy-check", [str(qfile), str(inv)])
    print()
    if failed == 1:
        print("sweep FAILED: fix the contradictions above before producing prose", file=sys.stderr)
        raise SystemExit(2)
    if checked == 0:
        print("sweep: nothing to check yet - run prep and approve the artefacts", file=sys.stderr)
        raise SystemExit(3)
    print("sweep PASSED: the artefacts agree with each other")
    return 0
