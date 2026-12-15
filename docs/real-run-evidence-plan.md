# Real-run evidence plan

Planning document — no code changes yet, written 2026-12-09 after the three
shipped quality-plan items (commits `8a4258a`, `f1bf0e7`, `f82af1b`). Those
three are honesty-and-verification improvements: they make the pipeline tell
the truth about what it cannot prove, but none of them improves prose by
itself. Whether they do — and whether the remaining levers (prompt iteration,
model selection, quality-plan items 4 and 5) help — is currently unmeasurable,
because there is no certified real run and no pre-registered definition of
"better".

This plan closes that gap: one real, non-frozen text run end to end, scored
against a rubric written down before the run. The rubric and the decision
rules are the durable artefact; the run is the first measurement.

## Ground rules (inherited from AGENTS.md and the quality plan)

- `texts/`, `RUNLOG.tsv` and `00_health/` are never committed. Only the plan
  and the eval record go into `docs/`.
- The frozen targets stay frozen: the Verne texts (`texts/verne-michel-strogoff-*`)
  and `translation-challenge/`. This run uses a different text.
- No gate is weakened and no refusal waived (non-negotiables 1–3); approvals
  stay human (non-negotiable 2). The recommended path below keeps every
  checkpoint human; the full-auto `run` wrapper's waived judgment stops would
  undercut an evidence run.
- **Pre-registration.** The rubric and the decision rules are committed before
  the run and are not amended during it. A correction happens as a new dated
  entry, never as an edit of a committed record.
- **Scorer separation.** No model that produced a variant scores that variant.
  Panel mode already enforces family independence between producers and
  judges; the human scorer sits outside the panel entirely.
- **Panel mode only.** `LT_SINGLE=1` is plumbing; it cannot certify (publish
  refuses unconditionally), so it cannot produce evidence.

## Step 0 — Preconditions (user decisions, not code)

1. **The text.** Non-Verne sources already on disk: `coppee-les-pommes-cuites`
   (source.txt ~2.3 KB) and `san-antonio-mange-et-tais-toi` (source.txt
   ~3.0 KB) — roughly 400–550 words each, between the runbook's two measured
   cost points (187 calls at 206 words, 444 at ~1,000), so a full run is
   estimated at ~250–350 calls. The existing slugs are in partial or seeded
   states (one carries no source at all; one is a seeded target) and would
   inherit unknown stamps and approvals — the clean evidence run is a **fresh
   slug** seeded from one of those source files.
2. **Licence basis.** None of the existing non-Verne texts carries a
   `00_source/README.md`; the runbook refuses to start a text whose licence
   basis is unclear. Before the run, record edition, translator (if any) and
   licence basis in the new slug's `00_source/README.md`. This is a hard
   prerequisite, not a formality.
3. **Roster.** Copy `.env.opencode-go` (the reference panel) into
   `texts/<slug>/.env`, or pin a different panel. The runbook's measurement
   rules apply before the first run: `health`, `bin/judge-stress.sh $JUDGES`,
   and the ten-second `judge-fidelity` timing bar for every candidate judge.

## Step 1 — The rubric (pre-registered, committed)

Five dimensions, each derived from an approved artefact rather than from
taste:

| # | Dimension | Scored against | Method |
|---|---|---|---|
| 1 | Voice / register | `03_glossary/voice-card.md` rules | Per rule: honoured? (yes/no + note) |
| 2 | Term consistency | The decision sheet's term-consistency table (quality-plan item 3) | Human adjudication of each deterministic flag: is the flagged rendering actually wrong, or a legitimate inflection? |
| 3 | Idiomaticity | `07_fixes/idiom/audit.md` findings | Per finding: did critique/polish address it, and is the fix good? |
| 4 | Fidelity | Source vs. translation, N pre-registered spans | Human spot-check: meaning preserved, nothing added or dropped, no invented fact. Spans are sampled deterministically (a fixed rule, fixed seed) so the sample cannot be cherry-picked after the fact. |
| 5 | Blind preference | Variant A vs. variant B | Labels randomised; the scorer is shown no indication of which knob produced which. Human scorer, or a judge model outside the producing panel. |

Scale: 0/1/2 per item (0 = absent or wrong, 1 = partial, 2 = honoured), plus
a free-text note per item. The scale and the span-sampling rule are fixed in
this document before the run (proposed: 10 spans, every k-th paragraph, k
chosen when the text is chosen).

Dimensions 1–4 apply to a single run; dimension 5 requires the two-variant
design of Step 2. A clean result on 1–4 is itself a result: it says the gates
and the artefacts agree with human judgment on this text, and the remaining
gap is elsewhere.

## Step 2 — The runs

Recommended: **two runs of the same source, same roster**, so the refinement
loop's value is measured rather than assumed:

- **Variant A**: current defaults (`POLISH_MAX_ROUNDS` unset = single-cycle).
- **Variant B**: `POLISH_MAX_ROUNDS=2` (the opt-in shipped in quality-plan
  item 1; the knob is in `ENV_ALLOWLIST`, set in the run's `.env` file, and
  the `run` wrapper passes it through).

Both follow `docs/new-text-runbook.md` exactly: `health` → `prep` (human
approval at each checkpoint) → `sweep` → `canary` → `produce` → `rank` →
`idiom-audit` → `critique` → `polish` → `foreword` → `shadow` → `publish`.
Use `run --gated` (which restores the approval stops) or walk the phases
manually.

Cheaper fallback (one run): if the two-run cost is unacceptable, run variant
B only and use the loop's own per-round report (item 1 keeps findings + diff
per round) as the signal. That measures the loop's bookkeeping, not prose
quality — weaker, and dimension 5 becomes unavailable. Prefer the two-run
design.

**Amendment 2026-12-15 — controlled variant protocol.** The first Verne A/B
pair (2026-12-12/15) regenerated prep, brief and binding for variant B, so the
two runs were not a controlled comparison of `POLISH_MAX_ROUNDS` alone. A
usable B-loop measurement must hold everything except the knob fixed:

- one approved brief, glossary/binding, question set and source (no re-prep);
- one candidate generation (one producer pass1/pass2) and one gate/rank outcome;
- branch from the same unpolished winner (or the same `-P` baseline, using
  `polish --recheck`/`seed` as appropriate), with only `POLISH_MAX_ROUNDS`
  differing;
- record each invocation's `run=<id>` from `RUNLOG.tsv` and the resulting
  `09_final/cost-report.json`, so the loop's incremental calls/tokens and the
  surviving text are attributable to the loop.

Cost and time, from runbook §8: on the opencode-go block the marginal cost is
zero; time is the constraint. A 206-word canary alone took 70 minutes; a
1,000-word text 2–3 hours. Two ~400–550-word runs are plausibly a full day of
wall-clock.

## Step 3 — Decision rules (pre-registered)

Each outcome maps to a next lever, so the evidence is actionable either way:

- **The loop helps** (B ≥ A on ≥ 2 of the 5 dimensions, no dimension
  regressed) → raise the `POLISH_MAX_ROUNDS` default to 2; otherwise the
  default stays 1 and the record says why.
- **Gates pass but the fidelity spot-check finds real divergences** → the gate
  is only as good as its question set: quality-plan item 4 (adversarial
  hunter) is justified.
- **The human rubric disagrees with the judge majority on ≥ 2 spans** → the
  reliability floor is miscalibrated: quality-plan item 2b (weighting) is
  justified.
- **Everything clean** → gates, loop and judges agree with human judgment on
  this text; the remaining gap is prose quality itself, and the next lever is
  prompt iteration / model A-B — now measurable against this baseline.
- **The rubric finds problems the gates missed anywhere** → record which
  dimension failed and why. That is the input to the next plan item, not a
  reason to tune the rubric after the fact.

What this cannot decide: broad "is the translation good". One text, one pair
of variants, a small span set is a baseline, not a verdict. The record says
so.

## Step 4 — Recording

- **Committed:** `docs/eval-<date>-<slug>.md` — the rubric as registered, the
  scores, the decision, and a pointer to the local artefacts. The record names
  the roster file and the resolved panel (every phase prints `roster <file>`).
  Quote the source only as far as the licence allows; otherwise reference
  spans by line number.
- **Not committed:** `texts/<slug>/`, `RUNLOG.tsv` rows, `00_health/`, the raw
  verdict files. The eval record is the committed summary; the run directory
  stays local.

## Effort / risk

- **Effort.** The rubric is the intellectual work (about half a day to write,
  pre-registered). The runs are the cost: two runs at ~250–350 calls each,
  plus human approvals at every checkpoint.
- **Risks.** Scorer bias (mitigated: blinding, separation, pre-registration).
  Small n (mitigated: honest framing — a baseline, not a verdict). Licence
  uncertainty (mitigated: the Step 0 prerequisite — the run does not start
  until the licence basis is recorded). Rubric drift (mitigated: committed
  before the run; amendments only as new dated entries). The plan is not
  biased toward finding problems: a clean result is a result, and the record
  says so.

## What this plan deliberately does not touch

- The frozen Verne target and `translation-challenge/`.
- The gates, the refusals, the approval machinery (non-negotiables 1–3, 5).
- Code, prompts, knobs: no phase, prompt or default changes until the evidence
  says so. The only knob this plan exercises is `POLISH_MAX_ROUNDS`, which
  already exists and is already opt-in.