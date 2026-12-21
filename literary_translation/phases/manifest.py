"""The phase manifest: one declarative entry per registered phase.

The registry (``._registry``) owns the callables (where a phase lives and how it
runs); this module owns the orchestration metadata that used to be hand-rolled and
scattered: which group a phase belongs to, its summary flag, its "next:" hint,
its expected-calls budget, and the artefacts it is responsible for.

Everything that used to be a hard-coded list or if-chain now derives from these
entries — the run summary's ``next:`` line, the ``budget`` line, the
``summary_on`` gate, the usage phase-list section, and the review/doctor triage
columns. The shell's per-phase arithmetic (gate/align/calib/factqa-all/
factqa-adjudicate/pairs/critique/polish/shadow/read) is kept verbatim in the
per-phase callables below.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Phase:
    """One registered phase.

    name        registry key (same as the @register key)
    group       orchestrate | preflight | authoring | review | produce | controls | pick | after | finalise
    args        short signature shown in the usage phase-list ("", "<alias>", ...)
    help_text   one-line description shown in the usage phase-list ("" for none)
    summary     printed run-summary for this phase
    checkpoints artefacts this phase drafts/owns (used by review/doctor triage)
    next_hint   the summary's "next:" line; returns "" for none
    budget      expected-calls string; returns "" for none
    """
    name: str
    group: str
    args: str = ""
    help_text: str = ""
    summary: bool = True
    checkpoints: tuple = ()
    next_hint: object = None
    budget: object = None


# ---------------------------------------------------------------------------
# helpers shared by the budget callables (kept verbatim from phase_budget)
# ---------------------------------------------------------------------------

def _candidate_files(ctx):
    """The candidate pool (05_pass2/*-[ABFZ].md) with SKIP_BASELINES applied."""
    t = ctx.t
    judges = len(ctx.roster.judges) or 1
    skf = os.environ.get("SKIP_BASELINES") == "1"
    al = []
    if t is not None and (t / "05_pass2").is_dir():
        for f in sorted((t / "05_pass2").glob("*-[ABFZ].md")):
            if f.is_file():
                if f.name.endswith("-Z.md") and skf:
                    continue
                al.append(f)
    n_alias = len(al)
    n_cand = sum(1 for f in al if not f.name.endswith("-Z.md"))
    return n_alias, n_cand, judges


def _n_mut(ctx):
    t = ctx.t
    key = t / "06_qa" / "mutants" / "KEY.md" if t is not None else None
    n = 0
    if key is not None and key.is_file():
        for line in key.read_text(encoding="utf-8", errors="replace").splitlines():
            if re.match(r"^M[0-9]+\|", line):
                n += 1
    return n


def _n_fq_questions(ctx):
    t = ctx.t
    q = 0
    fq = t / "06_qa" / "factqa" / "questions.md" if t is not None else None
    if fq is not None and fq.is_file():
        for line in fq.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Q") and ":" in line:
                head = line.split(":", 1)[0]
                if head.startswith("Q") and head[1:].isdigit():
                    q += 1
    return q


# --- budget callables (verbatim arithmetic from the shell's phase_budget) ----

def _budget_gate(ctx):
    n_alias, _, judges = _candidate_files(ctx)
    return str(n_alias * judges * 2) if n_alias > 0 else ""


def _budget_calib(ctx):
    judges = len(ctx.roster.judges) or 1
    n_mut = _n_mut(ctx)
    return str((n_mut + 1) * judges) if n_mut > 0 else ""


def _budget_factqa_all(ctx):
    _, n_cand, _ = _candidate_files(ctx)
    return str(4 + n_cand * 5) if n_cand > 0 else ""


def _budget_factqa_adjudicate(ctx):
    judges = len(ctx.roster.judges) or 1
    q = _n_fq_questions(ctx)
    return str(4 * judges) if q > 0 else ""


def _budget_pairs(ctx):
    return str(2 * (len(ctx.roster.judges) or 1))


def _budget_critique(ctx):
    return str((ctx.roster.critique_runs or 1) + 1)


def _budget_idiom_audit(ctx):
    # two calibrated fixtures + one target read per judge
    return str(3 * (len(ctx.roster.judges) or 1))


def _budget_polish(ctx):
    return "10"


def _budget_shadow(ctx):
    return "3"


def _budget_read(ctx):
    return "3"


# --- next-hint callables (verbatim from the shell's summary_next) -----------

def _hint_digest(ctx):
    return f"review 01_digest/ + 02_brief/brief.md, then: literary-translation {ctx.textslug} approve 02_brief/brief.md"


def _hint_glossary(ctx):
    return "review 03_glossary/binding.md, then approve it"


def _hint_terms(ctx):
    return "review 06_qa/terms.txt, then approve it"


def _hint_qlist(ctx):
    return "review 06_qa/questions-quality.md, then approve it"


def _hint_produce(ctx):
    return f"run: literary-translation {ctx.textslug} mutate <good-candidate>"


def _hint_mutate(ctx):
    return f"calib must pass; then: literary-translation {ctx.textslug} rank"


def _hint_rank(ctx):
    return "review 05_pass2/decision-sheet.md; BWS read 05_pass2/_bws/ if escalated"


def _hint_shadow(ctx):
    return "assemble the final target + audit"


def _hint_critique(ctx):
    return "review 07_fixes/critique.md, then approve it"


def _hint_idiom_audit(ctx):
    return f"review 07_fixes/idiom/audit.md, then run: literary-translation {ctx.textslug} critique <alias>"


def _hint_foreword(ctx):
    return "review 09_final/foreword.md, then approve it"


def _hint_polish(ctx):
    return "review 09_final/polish-report.md (cycles + diff); if clean: approve 05_pass2/<alias>-P.md then publish <alias>"


def _hint_publish(ctx):
    return "review 09_final/target.md + audit.md"


# ---------------------------------------------------------------------------
# The manifest. Order is pipeline order; the usage phase-list and the checkpoints
# union both follow this order, so checkpoint artefacts keep their canonical
# order (02_brief/brief.md, 03_glossary/binding.md, ..., 09_final/foreword.md).
# ---------------------------------------------------------------------------

PHASES = (
    # -- orchestrate -------------------------------------------------------
    Phase("run", "orchestrate",
          "[--gated] [--no-canary] [--no-foreword] [--winner <alias>]",
          help_text="run the pipeline end-to-end, auto-approving human sign-offs (including shadow dispositions in full-auto) and publishing at the end; a judges-not-reliable ESCALATE adopts the gate-health recommendation (--gated restores the approval stops and hands off the publish command)",
          summary=False),
    # -- preflight -----------------------------------------------------------
    Phase("health", "preflight",
          help_text="ping every engine + verify tooling/prompts/agents + judge-format probe (run first)",
          summary=False),
    # -- authoring -----------------------------------------------------------
    Phase("prep", "authoring",
          help_text="run the whole half, pausing at each artefact a person must approve"),
    Phase("sweep", "authoring",
          help_text="deterministic contradiction checks over the approved artefacts"),
    Phase("canary", "authoring", "<producer>",
          help_text="gate one first draft; plants faults when it is clean"),
    Phase("digest", "authoring",
          help_text="digest + crosscheck, then drafts brief and pauses",
          next_hint=_hint_digest),
    Phase("brief", "authoring",
          help_text="draft 02_brief/brief.md from the digests (chained by digest)",
          checkpoints=("02_brief/brief.md",)),
    Phase("glossary", "authoring",
          help_text="candidates + drafts binding.md and pauses",
          next_hint=_hint_glossary,
          checkpoints=("03_glossary/binding.md",)),
    Phase("invent", "authoring", "[source]",
          help_text="pin licensed English names; with a source, redraft just that row",
          checkpoints=("03_glossary/inventions.md",)),
    Phase("voice", "authoring", "<text>",
          help_text="derive the pinned voice card from the brief's numbered decisions",
          checkpoints=("03_glossary/voice-card.md",)),
    Phase("voice-diagnose", "authoring", "<text> <alias>",
          help_text="span-level voice faults, checked against the card"),
    Phase("qlist", "authoring",
          help_text="qlist drafts questions-quality.md and pauses",
          next_hint=_hint_qlist,
          checkpoints=("06_qa/questions-quality.md",)),
    Phase("terms", "authoring",
          help_text="drafts terms.txt from the approved binding",
          next_hint=_hint_terms,
          checkpoints=("06_qa/terms.txt",)),
    Phase("ucp", "authoring",
          help_text="drafts 02_brief/ucp-list.md (UCPs fold into the brief)"),
    Phase("rulings", "authoring",
          help_text="write one question per brief decision no question cites"),
    # -- review --------------------------------------------------------------
    Phase("check", "review",
          help_text="read-only readiness report: setup, stale approvals, stamps, coverage, next step",
          summary=False),
    Phase("review", "review",
          help_text="show checkpoint status; approve <relpath> records sign-off (--next adds the next-step hint)",
          summary=False),
    Phase("doctor", "review",
          help_text="read-only audit: every stamp + missing gate evidence",
          summary=False),
    Phase("seed", "review", "<alias>",
          help_text="register an already-approved text as the polish artefact",
          summary=False),
    Phase("approve", "review", "<relpath> [--note \"...\"]",
          help_text="record sign-off on a checkpoint (or a -P text)",
          summary=False),
    Phase("reset", "review", "--yes",
          help_text="delete generated artefacts (keeps 00_source/)",
          summary=False),
    Phase("restamp", "review", "<glossary|terms>",
          help_text="re-stamp a deliberately edited, re-approved artefact",
          summary=False),
    # -- produce -------------------------------------------------------------
    Phase("produce", "produce",
          help_text="ONE step: per producer pass1 + pass2 A/B + baseline "
                    "(lean profile skips the baseline; needs binding+brief)",
          next_hint=_hint_produce),
    Phase("pass1", "produce", "<ENGINE>",
          help_text="stepwise: one producer pass1 draft"),
    Phase("pass2", "produce", "<ENGINE> <A|B>",
          help_text="stepwise: one producer pass2 candidate"),
    Phase("baseline", "produce",
          help_text="stepwise: zero-shot baselines (reference-only; never selectable)"),
    # -- controls ------------------------------------------------------------
    Phase("mutate", "controls", "<good-candidate>",
          help_text="mutants over a good candidate, then calib",
          next_hint=_hint_mutate),
    Phase("calib", "controls",
          help_text="calibrate the mutants against the judges",
          budget=_budget_calib),
    Phase("polish-calib", "controls",
          help_text="DIAGNOSTIC: does the advisory change review catch planted faults?"),
    # -- pick ----------------------------------------------------------------
    Phase("rank", "pick",
          help_text="ONE step: gate (auto-fix) -> factqa-all -> pick loop -> decide",
          next_hint=_hint_rank),
    Phase("factqa-all", "pick", "[--shared-only]",
          help_text="stepwise: fact-QA questions/answers/compare for the pool "
                    "(--shared-only: shared chain only, no per-candidate chains)",
          budget=_budget_factqa_all),
    Phase("gate", "pick",
          help_text="source-visible fidelity gate over the candidate pool (auto-fixes *-F)",
          budget=_budget_gate),
    Phase("pick", "pick",
          help_text="stepwise: pick winners from gate verdicts"),
    Phase("factqa-adjudicate", "pick", "[2]",
          help_text="stepwise: adjudicate fact-QA misses against the source",
          budget=_budget_factqa_adjudicate),
    Phase("fix-gate", "pick", "<alias>...",
          help_text="stepwise: re-gate a flagged candidate (stages *-F)"),
    Phase("pairs", "pick", "<alias>...",
          help_text="stepwise: pairwise gate verdicts",
          budget=_budget_pairs),
    # -- after ---------------------------------------------------------------
    Phase("backtranslate", "after", "<path>",
          help_text="backtranslate a final target; answers the check questions from it"),
    Phase("factqa", "after", "<path>",
          help_text="fact-QA a final target"),
    Phase("shadow", "after", "[target]",
          help_text="draft the independent translation with SHADOW_MODEL and answer the source fact questions from it",
          next_hint=_hint_shadow,
          budget=_budget_shadow),
    Phase("read", "after", "<path> [--gate]",
          help_text="reader test: source+brief -> questions; a non-producing model answers them",
          budget=_budget_read),
    Phase("cost-report", "after", "",
          help_text="write 09_final/cost-report.md/.json from RUNLOG (no model calls)"),
    # -- finalise ------------------------------------------------------------
    Phase("idiom-audit", "finalise", "<alias>",
          help_text="calibrated two-judge whole-text audit for stiff English and calques; "
                    "writes 07_fixes/idiom/audit.md (publish requires it)",
          next_hint=_hint_idiom_audit,
          budget=_budget_idiom_audit),
    Phase("critique", "finalise", "<alias>",
          help_text="self-driven winner polish (critique)",
          next_hint=_hint_critique,
          budget=_budget_critique,
          checkpoints=("07_fixes/critique.md",)),
    Phase("polish", "finalise", "<alias> [--reuse|--recheck]",
          help_text="self-driven winner polish",
          next_hint=_hint_polish,
          budget=_budget_polish),
    Phase("publish", "finalise", "<alias> [--auto-dispositions]",
          help_text="re-run the regression and four publication gates (--auto-dispositions accepts shadow DIFFs as KEEP TARGET)",
          next_hint=_hint_publish),
    Phase("idiom-check", "finalise", "<alias>",
          help_text="SUPERSEDED by idiom-audit: advisory re-rating of the critique's UNIDIOMATIC COLLOCATION phrases; never gates (kept for a second opinion)"),
    Phase("foreword", "finalise",
          help_text="drafts 09_final/foreword.md (the translator's note, published with the target)",
          next_hint=_hint_foreword,
          checkpoints=("09_final/foreword.md",)),
)


_BY_NAME = {p.name: p for p in PHASES}


def phase(name):
    """The manifest entry for a phase, or None for an unknown name."""
    return _BY_NAME.get(name)


def summary_on(name):
    """Whether the run summary is printed for this phase.

    An unknown phase behaves like a normal phase (the summary still prints) —
    the long-standing "not a summary-less phase" default.
    """
    ph = _BY_NAME.get(name)
    return ph.summary if ph is not None else True


def next_hint_for(ctx, name):
    """The run summary's "next:" line for a phase ("" for none)."""
    ph = _BY_NAME.get(name)
    if ph is None or ph.next_hint is None:
        return ""
    return ph.next_hint(ctx)


def budget_for(ctx, name):
    """The expected-calls estimate for a phase ("" for none)."""
    ph = _BY_NAME.get(name)
    if ph is None or ph.budget is None:
        return ""
    return ph.budget(ctx)


def checkpoints():
    """The ordered union of per-phase checkpoints (artefact identity).

    approvals.py remains the source of truth for the approval machinery; this
    accessor exists so review/doctor triage iterates the manifest instead of a
    hand-coded list. A test asserts it equals approvals.CHECKPOINTS.
    """
    out = []
    seen = set()
    for ph in PHASES:
        for c in ph.checkpoints:
            if c not in seen:
                seen.add(c)
                out.append(c)
    return tuple(out)


# ---------------------------------------------------------------------------
# usage phase-list rendering (generated from the manifest; W2)
# ---------------------------------------------------------------------------

def phases_by_group():
    """PHASES grouped by group, in manifest order: [(group, [Phase, ...]), ...].

    Pipeline order is preserved within and across groups; the usage phase-list
    and any consumer of the manifest iterates this, so a phase's position is
    decided once — here — and never duplicated.
    """
    out = []
    seen = {}
    for ph in PHASES:
        if ph.group not in seen:
            seen[ph.group] = []
            out.append((ph.group, seen[ph.group]))
        seen[ph.group].append(ph)
    return out


# ---------------------------------------------------------------------------
# next_step: the state-driven "which step next" policy (W4)
# ---------------------------------------------------------------------------

def _phase_for_checkpoint(rel):
    """The manifest phase that owns this checkpoint artefact (or None)."""
    for ph in PHASES:
        if rel in ph.checkpoints:
            return ph.name
    return None


def _checkpoint_for_phase(phase_name):
    """The first checkpoint artefact owned by a phase (or None)."""
    ph = phase(phase_name)
    if ph is None or not ph.checkpoints:
        return None
    return ph.checkpoints[0]


def _invent_none(t):
    """True when the invent phase recorded no-op and the glossary marks nothing."""
    from .. import helpers
    marker = t / ".deps" / "invent-none"
    if not marker.is_file():
        return False
    glos = t / "03_glossary" / "binding.md"
    text = glos.read_text(encoding="utf-8") if glos.is_file() else ""
    return not helpers.glossary_marks_invent(text)


def next_step(ctx):
    """The single suggested next phase for the text at ``ctx.t``, given on-disk state.

    A read-only policy: no model calls, no writes, no exit codes, nothing
    appended to RUNSUMMARY — it is a suggestion, never a command. The ladder
    is ordered over the pipeline; the first unsatisfied rung wins:

      no source            → None (stop)
      brief/authoring pending → "prep" (several stages) or the phase that builds it
      no candidates        → "produce"
      no mutants           → "mutate"
      no gate verdicts     → "rank"
      critique unapproved  → "critique"
      no polished -P       → "polish"
      -P unapproved/missing publish → "publish"
      everything done      → None

    The approval machinery (approvals.py) is the source of truth for which
    artefacts exist and are approved — this function reads approvals from it,
    it never re-lists. The manifest's per-phase checkpoints supply the
    artefact→phase mapping, so the authoring rungs follow the same data that
    the usage phase-list and the review/doctor triage read.
    """
    from .. import approvals
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        return None

    # Authoring half — the first unsatisfied stage wins the half.
    # A missing inventions.md is satisfied by a recorded "nothing to pin"
    # no-op (the invent phase's marker): a glossary that marks no bold item
    # invent never produces the artefact, and next_step must not keep nagging
    # "invent" for it. A stale marker beside a glossary that does mark an item
    # invent falls through and is pending again.
    pending = []
    for rel in approvals.AUTHORING_CHECKPOINTS:
        p = t / rel
        if not p.is_file():
            if rel == "03_glossary/inventions.md" and _invent_none(t):
                continue
            pending.append(rel)
            continue
        if not approvals.is_approved(ctx, rel):
            pending.append(rel)
    if pending:
        if len(pending) > 1:
            return "prep"
        rel = pending[0]
        if rel == "02_brief/brief.md":
            # The brief is only ever built by digest (it chains brief).
            return "digest"
        return _phase_for_checkpoint(rel) or "prep"

    # Candidate production.
    if not sorted(t.glob("05_pass2/*-[ABFZ].md")):
        return "produce"

    # Mutants + calibration must exist before rank (rank gates the pool).
    if not (t / "06_qa" / "mutants" / "KEY.md").is_file():
        return "mutate"

    # Gate verdicts are the evidence rank consumes.
    gate = t / "05_pass2" / "_jury" / "gate"
    if not gate.is_dir() or not any(gate.glob("*.md")):
        return "rank"

    # Finalisation: the winning candidate is critiqued, polished, approved.
    critique_rel = _checkpoint_for_phase("critique")
    if critique_rel is None or not approvals.is_approved(ctx, critique_rel):
        return "critique"
    pfiles = sorted(t.glob("05_pass2/*-P.md"))
    if not pfiles:
        return "polish"
    unapproved = [p for p in pfiles
                  if not approvals.is_approved(ctx, str(p.relative_to(t)))]
    if unapproved:
        # The winner is polished but not signed off — publish enforces the
        # sign-off (and its refusal names the approve command). There is no
        # phase that produces the approval, so the honest suggestion is the
        # terminal gate that enforces it.
        return "publish"
    target = t / "09_final" / "target.md"
    if not target.is_file():
        return "publish"
    return None
