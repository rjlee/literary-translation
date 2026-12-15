# Quality improvement plan

Planning document — written 2026-12-08 after the full-auto `run` work
(commit `8bb2a4a`), before any of these levers had shipped. Five levers
for translation quality, ordered by leverage × feasibility. Each item is
independently shippable; the suggested sequencing is at the end.

Status: items 1, 2(a) and 3 have since shipped (`f82af1b`, `f1bf0e7`,
`8a4258a`). The 2026-12-12 Verne pair (scored 2026-12-15 in
`docs/eval-2026-12-12-verne-opencodego.md`) justified **item 4**
(adversarial fidelity pass) with a real post-polish gate miss; item 2(b) was
not triggered (only one fixed-span divergence; pairwise slate escalated on
the reliability floor), and item 5 remains parked. `POLISH_MAX_ROUNDS` stays 1.

## Ground rules (apply to every item)

- Development loop per `AGENTS.md`: read the phase module, its
  `manifest.py` entry and its tests → smallest coherent change → tests →
  targeted module → full suite → `CHANGELOG.md` (and `README.md`/`docs/`
  if the CLI surface moved) → report.
- New env knobs go into `ENV_ALLOWLIST` (`envload.py`); shipped roster
  files are pinned by `tests/test_scenario_files.py`.
- Deterministic checks belong to `scores.py` and ship with their golden
  tests in the same commit.
- No item may weaken an existing gate or waive a refusal
  (AGENTS.md non-negotiables 1–3).
- The Verne target and `translation-challenge/` stay frozen.

## 1. Bounded polish refinement loop

**Problem.** Polish is deliberately single-cycle — the report says it
out loud (`finalise.py`: "cycles: 1 (single-cycle cap; -P is never
auto-reworked a second time)"). The advisory re-critique already runs on
the polished `-P` and reports "N new, unsatisfied finding(s), NOT
applied". The detection works; the fix is
withheld on purpose. Residual findings surface in the report and never
get addressed.

**Proposal.** A bounded refinement loop inside `polish`:

- Round structure: re-critique `-P` (the advisory pass already exists) →
  if new findings exist and the round budget remains → run the fixer on
  `-P` (regression re-checked) → re-critique → repeat.
- Stop conditions: clean re-critique (rc 1), budget spent, or the
  regression turns unclean (stop and keep the last clean `-P`).
- Budget: a new `POLISH_MAX_ROUNDS` knob (default 1 = today's behavior;
  2–3 as an opt-in) plus a call budget mirroring `RANK_MAX_CALLS`
  (`roster.py`, default 400).
- Default stays single-cycle until real-run evidence justifies more;
  `run`'s full-auto path can pass the knob through.

**Guardrails.**

- Each round must keep the regression clean (the check already exists);
  an unclean round stops the loop and keeps the last clean `-P`.
- `-P` approval is content-addressed: any rework invalidates it and must
  re-approve through the normal machinery — never silently overwrite an
  approved `-P` (AGENTS.md non-negotiable 5).
- The report keeps per-round history (findings + diff per round), so
  nothing is silently dropped.

**Tests.** A fake fixer that produces findings in round 1 and is clean
in round 2 (reuse the `FAKE_*` fixture-knob pattern); a budget-exceeded
case; an unclean-regression stop case. Pure tests for the stop
conditions; e2e through `run --gated` and full-auto.

**Effort / risk.** Medium. Risks: loop churn (fixer oscillation —
mitigated by the cap and the regression-clean requirement) and cost
growth (mitigated by the call budget).

## 2. Judge-reliability weighting in the ranking decision

**Problem.** `agreement_stats` (`scores.py`) computes
`order_consistency`, `position_a_rate` and `judge_agreement`, and the
decision sheet prints them — but `decide()` never consumes them. A judge that
flips its verdict when A/B order swaps carries the same weight as a stable
one.

**Proposal.** Two options, in increasing risk order:

- **(a) Threshold (cheaper):** if global agreement is below a floor
  (e.g. order-consistency < 0.5, or judge agreement at chance), `decide()`
  returns None with a "judges not reliable" refusal → ESCALATE. Pure
  addition; no existing verdict changes.
- **(b) Weighting:** down-weight or drop votes from judges whose
  order-consistency falls below a per-judge floor, then recompute BT
  strength. Changes existing verdicts, so it needs golden-test updates
  and a loud changelog note.

Recommend (a) first; (b) only if real runs show noisy judges are the
binding constraint.

**Guardrails.** The stats are already computed — no new model calls. Any
threshold must be stated in the decision sheet so the operator sees why
a refusal fired.

**Tests.** Pure `decide()` tests with synthetic stats (low-agreement
cases refuse; high-agreement unchanged). E2E: the mock roster's
`WINNER|A` position-split already yields low order-consistency, so the
existing ESCALATE tests exercise a related path.

**Effort / risk.** Low for (a), medium for (b). Risk of (b): weighting
changes outcomes on previously certified runs — must be loud (sheet note
+ changelog).

## 3. Deterministic term-consistency check

**Problem.** Term checking is presence-based: `term_present` asks whether
the term appears *somewhere*, and `missing_terms` lists absent terms.
Nothing checks that a pinned term is rendered the *same way* at every
occurrence — three different renderings of one term would all pass.

**Proposal.** A deterministic consistency pass in `scores.py`:

- For each active pinned term, find every occurrence (reusing the existing
  `_term_variants` inflection handling and the markup/case folding),
  collect the renderings, and flag any term rendered two or more distinct
  ways.
- Output: a consistency table in the decision sheet (term → renderings
  seen → count) plus a flag column; advisory first (like `suspect_terms`),
  promoted to hard only with evidence.
- Wire into the existing gate/sheet machinery (the `terms` column already
  exists on the decision sheet).

**Guardrails.** Inflection is legitimate (`_term_variants`); the check
compares canonical forms, not raw strings. A term whose variants are all
legitimate inflections of the pinned form is consistent.

**Tests.** Unit: same-term-different-rendering flagged; inflection
variants pass; markup/case folding handled. E2E: a fixture candidate with
a divergent rendering.

**Effort / risk.** Low–medium, self-contained. Risk: false positives from
legitimate morphological variation — mitigated by reusing the existing
variant logic.

## 4. Adversarial fidelity pass

**Problem.** The fidelity gate answers a fixed question list (QG) plus
fact-QA; the canary validates the gate against *planted* mutants. A
subtle divergence no question targets slips through — the gate is only as
good as its question set.

**Proposal (spike first, not a commitment).** A hunter pass: a judge
given source + translation, asked "where does this translation diverge
from the source, in either direction?" with an explicit "no divergence
found" escape hatch, so a clean bill is a real signal rather than a
vacuous one. Findings feed the existing gate/contested machinery rather
than a new one.

- Cheaper variant: generate questions from both the source *and* the
  candidate and diff the two question sets — divergences show up as
  questions only one side could ask.
- This is the most expensive item in model calls; spike it on one real
  text before committing to a phase.

**Guardrails.** It must not become a new gate that can block a correct
translation: findings start advisory and join the contested flow (QG
contested already exists as a sheet column).

**Tests.** Fixture for the hunter prompt (the `FAKE_JUDGE_CONTESTED_PATH`
pattern); the "no divergence" escape hatch must produce a clean report,
not a failure.

**Effort / risk.** High cost, medium complexity. Risk: the hunter
hallucinates divergences → noise; mitigated by the escape hatch and by
keeping it advisory.

## 5. Register-contrast check

**Problem.** The brief names register contrasts, but nothing
deterministic checks the translation honours them; style currently rides
on pairwise preference and critique. Stylometrics already exist as
"signals only, never deciding" (`scores.py`) — the sheet's `stylo`
column is exactly that stance.

**Proposal.** A structured register pass: extract the brief's named
register contrasts as a checklist ("the brief says X is formal, Y is
casual"); a judge checks the translation preserves each named contrast;
output feeds the sheet as a flags column (alongside `stylo`), advisory.

- Deterministic part: checklist extraction from the brief (bounded,
  testable).
- Judgement part: the contrast check (one call for the whole list).

**Guardrails.** Keep the "signals only" stance of stylometrics: advisory,
never a refusal. The checklist must come from the brief (an approved
artefact), not from the judge's taste.

**Tests.** Unit for checklist extraction (brief fixture → contrast
list); e2e with a fixture judge that flags a broken contrast.

**Effort / risk.** Medium. Risk: register is subjective — the checklist
scope must stay narrow (only contrasts the brief explicitly names), or
it becomes noise.

## Suggested sequencing

1. **Item 3 (term consistency)** — cheapest, self-contained,
   deterministic; ship first as a quick win.
2. **Item 2a (agreement threshold)** — cheap, pure addition; ship next.
3. **Item 1 (bounded polish loop)** — the biggest quality win; needs the
   most test scaffolding; do it after 2a so ranking stats are already
   trustworthy.
4. **Item 2b (weighting)** — only if 2a's threshold proves insufficient
   on real runs.
5. **Items 4 and 5** — spikes; run them on a real text (not the frozen
   Verne target) before committing to phases.

Items 3, 2a and 1 shipped 2026-12-09 (`8a4258a`, `f1bf0e7`, `f82af1b`). For
how a real run is executed and measured, see `docs/real-run-evidence-plan.md`.

## What this plan deliberately does not touch

- The deterministic gates and their refusals (non-negotiables 1–3).
- The frozen Verne target and `translation-challenge/`.
- The approval machinery: every rework path must re-approve through
  `APPROVALS.tsv`.
- The single-mode plumbing guarantees (publish refusal stays
  unconditional).