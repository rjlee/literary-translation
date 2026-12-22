# The translation pipeline: approach and process

A literary-translation pipeline, written in Python (the `literary_translation` package). Given a
literary text in a source language (French today), it produces a published English
translation. It does not write the translation in one step: it builds the translation in
stages. Every stage is gated by a person, every judgment is computed by deterministic
checks (not asked of a model), and nothing reaches the final file, `09_final/target.md`,
without passing a battery of checks and independent cross-model verdicts — a **verdict**
is a written Yes/No/Maybe judgment about a candidate, recorded to a file.

This document describes the approach and the process. It is the orientation document;
for the day-to-day operational order see [`new-text-runbook.md`](new-text-runbook.md),
and for the artefact-level reference see the README.

## Contents

- [The words you need first](#the-words-you-need-first)
- [Part 1 — The approach in one page](#part-1--the-approach-in-one-page)
- [Part 2 — The shape of a run](#part-2--the-shape-of-a-run)
- [Part 3 — The cast](#part-3--the-cast)
- [Part 4 — The pipeline in order](#part-4--the-pipeline-in-order)
- [Part 5 — The verification spine](#part-5--the-verification-spine)
- [Part 6 — Two modes](#part-6--two-modes)
- [Part 7 — The source language](#part-7--the-source-language)
- [Part 8 — What a run costs](#part-8--what-a-run-costs)

## The words you need first

A few terms appear throughout this document and the project. Each is defined once,
here, in plain English.

| Term | Plain meaning |
|---|---|
| **phase** | An individual step of the pipeline (e.g. `digest`, `brief`, `gate`). Phases are invoked one at a time or via a wrapper (`prep`, `rank`, `publish`) that runs the rest. |
| **artefact** | A file the pipeline writes, either generated or edited by a person (e.g. `brief.md`, `questions-quality.md`, a candidate translation). Every file in an `texts/<slug>/` tree is an artefact. |
| **checkpoint / approve** | A stage boundary where a person reviews an artefact and signs off (`literary-translation <slug> approve <file>`). Sign-off is recorded in `APPROVALS.tsv`, content-addressed (a hash of the file's bytes): if the file is edited after approval, the approval lapses and downstream phases refuse. |
| **candidate** | A finished translation a producer model drafted (in `05_pass2/`). Besides the plain file (`<alias>.md`), the pipeline stages and holds three suffixed variants: **-F** (gate-repaired), **-P** (polished, final candidate) and **-Z** (zero-shot baseline — a reference, never selectable). |
| **alias** | The short name of a candidate or family: `<engine>-<letter>`, e.g. `deepseek_v4_1_flash-A` — which producer model drafted it, and which of its two variants (A or B). |
| **judge** | A model that never writes translations. Judges score candidates — the gate, calibration and alignment coverage — and each judge is supposed to be independent. |
| **family** | The model vendor/architecture lineage (e.g. MiniMax, Qwen, xAI, z-ai). The family-independence rules say producers, judges, critics and the shadow must come from different families. |
| **verdict** | A written judgment (usually Yes/No/Maybe) about a candidate or mutant, cached to a file so it can be reused. Verdicts are judged, then *recorded*; the pipeline checks them mechanically. |
| **the gate** | The fidelity check over the whole candidate pool: every judge scores every candidate against every question. Any candidate with a No votes is repaired (→ `-F`) or dropped. |
| **deterministic check** | A check in `scores.py` — a self-contained Python suite that computes verdicts mechanically (contradiction sweeps, term presence, coverage, protected tokens, reader gaps). Models draft; the machine judges. |
| **the roster** | The panel of models: producers, judges, critic, utility, shadow, reader, fact-QA, etc. Defined in the text's `.env` file, with a resolution order (local `.env`, `roster.env`, then code defaults). |
| **ruling** | A numbered `[Rn]` decision in `02_brief/brief.md` — one per contested choice the translator must settle (e.g. "keep the irony", "do not strengthen the metaphor"). The gate questions must cite them. |
| **the shadow** | An independent model (and unrelated family) that re-translates the source — the cross-model consensus check at publish. |
| **the reader** | A model (never a producer) that answers the source's fact questions from the English target alone — the reader probe. |
| **single-model mode** | `LT_SINGLE=1`: a one-voice panel that proves the plumbing end to end. Not a certification; publish is refused. `LT_SINGLE_PROFILE=lean` (default) skips only savings that cannot change a verdict and refuses the knobs that can; `full` is the pre-profile pipeline. |
| **call** | One model invocation — one prompt, one output file, one row in `RUNLOG.tsv`. "Calls" is the unit cost (Part 8). |
| **the regression** | The polish-time verification battery over the staged candidate: gate + coverage + terms + fact-QA. Runs at polish, and again at publish. |
| **provenance** | Where a pinned value came from: `pinned` (the user pinned it on the CLI or in the env file), `detected` (guessed from the source text), or `default` (the package default). Printed on every slug-bearing phase. |

---

## Part 1 — The approach in one page

The pipeline never asks a model to *certify* anything. It asks models to **draft**, and
then computes the verdicts itself.

Every phase is built around four commitments:

1. **Fail closed.** A phase refuses — exits non-zero with a message — when its inputs
   are missing, stale or contradicted. "Fail closed" means the safe answer is to stop:
   an unfinished run is better than a wrong one. A stale dependency stamp (see Part 5),
   an unapproved artefact, a broken roster, a contradiction in the check suite: all
   stop the run.
2. **People gate the artefacts.** The pipeline stops at human checkpoints and records
   sign-off in `APPROVALS.tsv` (one row per approval, last row wins). Approvals are
   **content-addressed**: the recorded hash binds the file's exact bytes, so editing an
   approved file lapses the approval — and every downstream phase refuses to use it.
3. **Deterministic verdicts.** The checks — contradiction sweeps, the gate verdicts,
   coverage, missing binding terms, calibration, reader-probe status, fact-QA
   agreement, protected-token diffs — are computed by `scores.py`, a self-contained
   Python check suite that reads the artefacts and computes the verdicts itself. Models
   draft; the machine judges. "Deterministic" means the same file always gives the same
   verdict, with no model in the loop.
4. **Independent voices.** Producers, judges, critics, the shadow and the reader are
   drawn from different model families — "family" means the model's vendor/architecture
   lineage (MiniMax vs. Qwen vs. xAI vs. z-ai, etc.). The shadow is a cross-model
   independent re-translation; the reader is a non-producing model answering from the
   English target alone. Family independence is what makes the verdicts meaningful: a
   model cannot honestly certify its own work.

The pipeline also keeps a simple project rule: a **human approves every checkpoint**
before the next stage runs, and the artefact tree under `texts/<slug>/` is an audit
trail — every file in it is evidence for a decision someone made.

The source language is a property of the run, not of the package: it is resolved once
per run (flag, then env, then detection, then a loud refusal) and printed on every
slug-bearing phase as `source: <language> (<provenance>)`. Only `fr` is profiled
today; other recognised languages (e.g. `es`) are detected and honestly refused.

---

## Part 2 — The shape of a run

An end-to-end run, one text, one person. Read it top to bottom: each boxed
section is a stage of the run, the lines inside it are what that stage does, and
every line marked `gate:` is a point where a person signs off on an artefact.
Nothing past a gate runs until a person has approved the line above it. (The
`prep`, `rank` and `publish` wrappers actually resume where the run stopped —
re-running one of them skips the steps that are already approved.)

The most common words in the diagram: **candidate** (a finished translation a
producer model drafted — see the glossary above), **gate** (the fidelity check
over every candidate), **digest**/**brief** (the source analysis and the contract
the rest of the run is checked against), **sweep**/**canary** (sharpness tests),
**produce**/**rank**/**publish** (the main stages), and the suffixed files noted
below the diagram.

```
                        texts/<slug>/00_source/source.txt
                                        |
                                        v
   ======================= AUTHORING =======================
   prep  =  digest -> brief -> glossary -> terms -> invent -> voice -> qlist -> rulings
         brief ──────────────────── gate: approve 02_brief/brief.md
         binding ───────────────── gate: approve 03_glossary/binding.md
         terms ─────────────────── gate: approve 06_qa/terms.txt
         inventions (if the brief invents names)
         voice-card ────────────── gate: approve 03_glossary/voice-card.md
         questions-quality ─────── gate: approve 06_qa/questions-quality.md
                                        |
                                        v
                                    sweep     (deterministic contradiction checks; exit 2 = contradiction)
                                        |
                                        v
                                    canary    (one first draft + gate + planted faults)
                                        |
                                        v
   ======================= PRODUCTION =======================
   produce  =  pass1 + pass2 A/B per producer + baseline (zero-shot reference)
                                        |
                                        v
                          mutate + calib    (final candidate, when not covered by canary)
                                        |
                                        v
   ======================= RANK & PICK =======================
   rank  =  gate -> factqa-all -> pick  (loops: pairs / factqa-adjudicate / repair contested)
            (gate auto-repairs flagged candidates into <alias>-F; pick uses the -F)
                                        |
                                        v
   ======================= AFTER =======================
   shadow -> read   (the independent checks on the final target: an independent
                     re-translation + a reader probe; backtranslate/fact-QA evidence
                     is already cached from the rank half)
                                        |
                                        v
   ======================= FINALISE =======================
   idiom-audit (calibrated) ──> critique ──> polish (regression, 1 auto-repair)
                                            ──> publish (4 gates)
                                        |
                                        v
                              09_final/target.md
```

The produced artefacts live under `texts/<slug>/`:

```
texts/<slug>/
  00_source/source.txt        the source (never edited by the pipeline)
  00_source/README.md         edition, translator, licence, rulings (audit trail)
  00_source/audience.md       optional: pinned reader expectation (attached to the brief)
  01_digest/                  two digests of the source (digest-1/digest-2)
  02_brief/                   brief.md + ucp-list.md (creative potential units)
  03_glossary/                binding.md (10-20 binding items) + inventions.md + voice-card.md
  04_pass1/                   pass1 drafts (one per producer)
  05_pass2/                   candidates <alias>.md (+ -F, -P, -Z suffixes) + _jury/ (gate, align, calib)
  06_qa/                      questions-quality.md, rulings-uncited.md, terms.txt,
                              source-sentences.md, factqa/, mutants/, backtranslation.md,
                              rulings-publish.md (waived rulings)
  07_fixes/                   critique.md, _hot/ (gate repair state),
                              idiom/ (audit.md, dispositions.md, calib.md)
  08_shadow/                  independent.md (shadow's re-translation), model.txt,
                              shadow-diff.md + dispositions.md (the consensus diffs, and the person's sign-off per diff)
  09_final/                   target.md (published), target-unpolished.md, foreword.md, tokens-allow.txt
  .deps/                      dependency stamps (.json) — the freshness evidence
  APPROVALS.tsv               content-addressed human sign-offs (last row wins)
```

`RUNLOG.tsv` lives at the repo root (not per text) and appends one row per model call. The first six columns are the legacy contract (timestamp, model, prompt, outfile, tokens, cost); newer rows append typed columns: `run=<invocation-id> phase=<canonical-phase> purpose=<call|retry|repair|polish|rework> in= out= reasoning= cache_read= cache_write= status=ok|failed err=`. Appended values are rendered TSV-safe (tabs/newlines flattened to spaces), so one row is always one line even when an engine error message carries a multi-line dump; failed calls log the token parts they spent before dying. `cost-report` writes `09_final/cost-report.md` and `.json` (phase totals, token breakdown, per-invocation totals and repeated-output paths); publish refreshes it automatically after a successful publish.

The suffixed files in `05_pass2/` carry the pipeline's history in their names:

| Suffixes | Meaning |
|---|---|
| `<alias>.md` (plain, no suffix) | The candidate as drafted (A or B). |
| `<alias>-F.md` | The gate-repaired candidate: a model answered the gate's flag list, and this file is the repaired text. `-F` means "fixed". |
| `<alias>-P.md` | The polished candidate: the text the person signs off, after critique + polish. This is the text publish adopts. `-P` means "polished". |
| `<alias>-Z.md` | The zero-shot baseline: the model translated with no brief or glossary at all. A reference for the pick — never selectable. `-Z` means "zero-shot". |

The naming convention is `<producer-name>-<letter>`, where the letter says which
producer produced it (`deepseek_v4_1_flash-A` = the deepseek producer's first,
`...-B` the second variant). A seeded correction has no producer prefix.

One more directory to know: `05_pass2/_jury/` — the verdict evidence. It holds the
gate verdicts (one file per candidate per judge, plus the-r2 rerun versions), the
alignment coverage verdicts, the calibration verdicts and the pairwise verdicts.
These are the files `pick` reads to decide the winner; they are always re-checked
against the candidate that was judged before they are trusted.

The phase order above is the operational order. The usage line groups the phases,
which is how the toolchain is laid out; the group boundaries are
not hard gates — phases may be run individually, and `prep`/`rank`/`publish` are
the choreography wrappers that resume where a run stopped.

---

## Part 3 — The cast

The pipeline never runs a single model. It runs a panel — a set of models, each with a
role — and this panel is called the **roster**. The "most independent" voices in the
roster are used to check the weakest: the same model that writes a draft never judges
it. The roster is configured per text, in an env file, and each phase prints which
roster it used (`roster <file>`), so the panel that ran is never implicit.

Resolution order, first match wins:

| Order | Source | Use |
|---|---|---|
| 1 | `$LT_ENV` | point at any env file by path |
| 2 | `texts/<slug>/.env` | the normal case, pinned per text |
| 3 | `texts/<slug>/roster.env` | legacy per-text file |
| 4 | code defaults | the shipped default panel |

A shell variable always wins over the file. The resolved roster is printed by every
phase as `roster <file>` (or `CODE DEFAULTS`), and the per-phase panel is recorded in
`.deps/engines-<phase>.txt`, so the panel that ran is never implicit.

| Role | Who it is | What it does |
|---|---|---|
| **Producers** (`PRODUCERS`) | 1-3 models (e.g. `deepseek_v4_1_flash`) | Draft the translation (pass1 → pass2 A/B candidates) |
| **Judges** (`JUDGES`) | ≥2 models, never producers | Gate verdicts, align coverage, calib, pick — the scoring panel |
| **Judge fallback** (`JUDGE_FALLBACK_MODEL`) | independent model, distinct from producer, judge, shadow and critic families | One substitute call when a judge is refused by the provider (content filter or repeated unexpected end of response); recorded in the verdict header |
| **Critics** (`CRITICS`) | separate family from producers | Critique the winner, in the fixed judge format |
| **Utility** (`UTILITY`) | one model | Mechanical drafting: digest, brief, glossary, qlist, terms, rulings |
| **Shadow** (`SHADOW_MODEL`) | one model outside the producer/judge families | Independent re-translation for the shadow consensus |
| **Reader** (`READ_QM` / `READ_PROBE`) | a question drafter and a probe, never a producer | Drafts the reader questions from the source + brief; the probe answers them from the English target alone |
| **Fixer** (candidate's producer model) | the producer model of the candidate being repaired (no separate env name) | Repairs flagged passages (gate's auto-fix, polish's auto-repair) |
| **Fact-QA** (`FACTQA_MODEL`) | separate family | Answers fact questions from the source/target |
| **Question drafting** (`FACTQA_Q_MODEL`, `READ_QM`) | separate family | Drafts fact-QA/reader questions |

The judges may never produce, the critics may not be producers, the shadow may not
share a producer or judge family, and the question-drafting models may not be producers.
These are enforced at roster-resolution time — a family conflict is a refusal, before
any model call. The shadow is explicit: it is required, and it is never silently
defaulted to some other voice.

**Single-model mode** (`LT_SINGLE=1`) is a deliberately broken panel: one voice for
producers and judges, family rules waived, publish refused. It exists to prove the
plumbing end to end. It is not a certification. See Part 6.

---

## Part 4 — The pipeline in order

The phases, grouped the way the usage line groups them. Phases may be run
individually; `prep`, `rank`, `publish` and `run` are choreography wrappers that
resume where the run stopped. Each entry notes the phase's purpose, what it
actually does, and the important parts.

### 4.0 Orchestrate

**`run`** — the one-command, end-to-end pipeline: prep → sweep → canary → produce
→ gate/mutate → rank → idiom-audit → critique → polish, then shadow → publish.
The default is full-auto: it publishes at the end through publish's own gates and
waives the judgment stops — a contested polish, a pending `tokens-allow.txt` and
shadow dispositions (KEEP TARGET per DIFF), each recorded with a distinct
`auto (e2e, ...)` note.
Human sign-offs are auto-approved through the real content-addressed machinery
(`APPROVALS.tsv`, note `auto (e2e)`, lapsing on edit), while every deterministic
gate — contradiction checks, calibration, gate/pick, critique, polish and
publish's own gates — still runs; any failure stops the run with the exact command
to unblock it. When `pick` ESCALATEs because the pairwise judges are not
order-consistent, full-auto adopts the advisory gate-health recommendation from
the decision sheet; other ESCALATE reasons (missing pairs, contested evidence,
calibration failure, baseline lead) still stop.
`--gated` restores the approval stops (a contested polish, shadow dispositions and
a pending tokens-allow need a human, an ESCALATE is never auto-resolved, and the
run hands off the publish command).
`--winner <alias>` asserts the winner when the decision sheet ESCALATES (honoured
only for a gate-PASS candidate, and refused when the sheet's AUTO-SELECT names a
different candidate).
`--no-foreword` opts out of the translator's note even when the brief carries a
§10 context note; the flag travels with the hand-off publish command.

### 4.1 Preflight

**`health`** — the pre-flight check, run deliberately, before anything that costs tokens.
It pings every model in the roster (producers, judges, shadow) to confirm the panel is
actually answering — a real model call, so it costs tokens — and verifies the tools on
PATH (`opencode`, `python3`), the opencode agents, the prompt templates
and the working tree.

### 4.2 Authoring (the brief half)

The authoring half turns a source into an approved, checkable plan of attack: a digest
of what the text is, a brief that records every contested decision the translator must
settle, a binding glossary, the questions the gate will ask, and the rulings tail. It is
driven by **`prep`**, a wrapper that runs the steps below in order and stops at the
first artefact that needs a person.

**`digest`** — two digests of the source, each written by a different utility model
(the "architecture" and the "deepseek" slots). A digest is the source analysis: what the
text is, and the two inventories the rest of the pipeline draws on — the reader-gap list
(the places the English reader will be left to understand without the original) and the
marked-feature inventory (gender, honorifics, accent spelling, anything the brief must
say must survive), and Appendix C, the idiom inventory: one row per idiom, fixed
collocation or unit of wordplay, with the word-for-word rendering and the calque to
avoid. The digest is the only place these live; the qlist's coverage rule reads it. The
brief chains off digest automatically.

**`brief`** — drafts `02_brief/brief.md`. This is the contract: 20-35 numbered `[Rn]`
decisions, one per contested choice the translator must settle (the ruling list);
reader-bridge MARK rows (the places the English reader is left to infer — each row
carries an `INFER:` what the reader must still understand); and a tabled-or-none
inventory of licensed departures (the deliberate non-faithful choices, each with a why).
The brief also carries an `## Idiom decisions` table: one decision per Appendix C row,
marked PIN (this exact rendering), FREE (any natural rendering, provided the calque is
avoided) or LICENSE (a deliberate departure, with its reason). `check-brief --idiom-inventory`
fails when a digest row has no decision, and a PIN joins the binding term list so every
candidate is held to it. The brief model reads only the source and the two digests. A
present `00_source/audience.md` (the pinned reader expectation) is attached and must be
pinned by a numbered Audience decision — `check-audience` enforces it at prep time.

**`glossary`** — drafts `03_glossary/binding.md`: 10-20 binding items, each traceable
to a ruling. "Binding" means the French term and its pinned English rendering have to
appear verbatim in every candidate; the "not binding" tail leaves ordinary words alone.

**`terms`** — drafts `06_qa/terms.txt` from the approved binding + brief. One term per
line, exactly the spellings the binding pins, and no line a faithful candidate could
not contain. This is the hard-check input for pick and gate.

**`invent`** — pins licensed English names. With an approved inventory, every row must
carry a sound and a joke accounting (`inventions-check` decides publishability). If a
name is invented, the row is checked against the phonology of the source.

**`voice`** — derives `03_glossary/voice-card.md`: one rule per voice ruling (register,
tense, rhythm), nothing the brief does not carry. This is the input to voice-diagnose.

**`qlist`** — drafts `06_qa/questions-quality.md`: the gate questions — a fixed core
(`judge-core.md`, rendered and attached so the model does not re-ask what the core
already covers) plus 4-10 text-specific questions, each a **QG** (a hard requirement — "do-not-drift": a source fact, a binding term or
a brief-pinned rendering must survive exactly) or a **QQ** (a quality point: reader
bridge, register, rhythm — informs the ranking, never disqualifies). The draft draws on the brief
and the two digests (whose inventories carry the reader-gap and marked-feature lists),
and a question that demands a homophone the approved inventions table marks free is
refused before the model is asked. The dep recording keeps the raw template path so a
template edit still stales the stamp.

**`ucp`** — drafts `02_brief/ucp-list.md`: the creative potential units (UCPs) — the
places a plain faithful translation would fail (wordplay, idioms, cultural references,
formal constraints). One utility call; the list is attached to the `qlist` draft so the
coverage rule draws on the same inventory the brief records. It is **not** itself
approved — it rides along with the brief.

**`rulings`** — the last prep step. Runs `rulings-check` to find every brief decision
no question cites; for each gap it writes one question (or, if the model judges the
ruling waived for publish, it records the waiver in `06_qa/rulings-publish.md` — a
waived ruling must be waived there too, or publish would refuse). The rulings are the
tail of the question set: without them, a decision the brief pins would be untested.

**`voice-diagnose`** — span-level voice faults: per-span register faults checked against
the voice card, written into `07_fixes/_hot/`. This is a diagnostic, not a gate.

### 4.3 Sweep and canary

**`sweep`** — the deterministic contradiction check over the approved authoring
artefacts: brief numbered, questions well-formed, every ruling cited, voice card
fresh against the brief, inventions publishable, names not contradicting the question
set. Exit 2 means a real contradiction; fix the artefact and re-approve, never edit a
verdict file.

**`canary`** — the sharpness test: does the question set discriminate, or is it empty?
One producer drafts one first translation and the gate runs on it:
- If 60%+ of the questions fail one first draft, the question set is probably
  impossible — stop.
- If nothing fails (the expected shape), the phase plants 4 faults (`MUTANTS_MAX`)
  and requires calibration to catch every one — the only evidence that separates a
  sharp question set from an empty one. A clean draft plus a sharp set means every
  planted fault was caught and the parent candidate was not flagged.
- Otherwise, the flags are specific — the set discriminates.

A bad calibration is a stop, not a warning. A clean canary is evidence the set is
sharp enough to use on real candidates; rank's `gate` re-runs the same path.

### 4.4 Production

**`produce`** — the one-step produce half: pass1 + pass2 A/B per producer plus a
zero-shot baseline (Z suffix, a reference, never selectable). Stepwise phases
`pass1`/`pass2`/`baseline` exist for individual control.

**`pass1`** — the first translation pass, one producer, one model call. Reads the
brief + binding; writes `04_pass1/draft-<engine>.md`.

**`pass2`** — turns a pass1 draft into a candidate the gate reads
(`05_pass2/<alias>.md`), one label A or B. Alias convention: `<engine>-A` / `<engine>-B`.

**`baseline`** — the zero-shot baseline: no brief, no binding, one model call per
producer; the `-Z` candidates. A reference for the pick, never a candidate.

### 4.5 Controls

**`mutate`** — builds a mutant set from a chosen parent candidate. A mutant is a
deliberately-fault-injected copy of the parent (word swaps, mistranslations, name
errors); `KEY.md` records what fault was planted in each. The caller chooses the
parent: the candidate must be clean or contested-with-repair — mutating a
known-defective parent wastes calls and produces a failed calibration that is not a
question-set defect. `mutate` auto-chains `calib` on the fresh set.

**`calib`** — calibrates the judges against the mutants: does each judge catch every
planted fault in the mutant set? It also re-runs the alignment coverage on the
mutants. A fault is caught only on an explicit majority of No votes — "abstaining"
means a judge could not emit a complete verdict set and is not counted. Two of three
judges abstaining returns CONTESTED, never PASS. The calib verdict is what `rank`
checks before it will trust the gate.

**`polish-calib`** — diagnostic only: does the change review catch planted
faults? It is never a gate; its verdicts are not reproducible enough to gate on.
(The change review lists added/overcorrected/lost wording in the polish diff,
and receives the approved polish list: a change implementing an approved entry
is expected, and only wording that goes beyond the source and that entry is
flagged.
A FAIL is blocking: publish refuses a -P whose change-review flags say FAIL until
the spans are fixed and `polish --recheck` passes; PASS/CONTESTED remain notes.)

### 4.6 Rank and pick

**`rank`** — the expensive stretch. The choreography:

1. **gate** — the source-visible fidelity gate over the candidate pool: every judge
   scores every candidate against every question (yes/no), and the verdicts stay in
   `05_pass2/_jury/gate/`.
   - The gate **auto-repairs** flagged candidates: a `flags` pass runs the same hard
     checks `pick` applies (judge votes, coverage — the alignment verdicts that say
     whether the English carries the source's sentences — missing binding terms,
     names, inventions), stages `<alias>-F` (the repaired candidate) and records both
     the list sha and the staged text sha.
   - An existing `-F` is reused only while the pins, the list sha and the text sha
     still match — otherwise it is rebuilt and re-judged.
2. **factqa-all** — the fact-QA evidence set, per candidate, per judge: a question
   set drafted from the source + brief, per-judge answers from each candidate, a
   compare against the source and a source-agree check (does the candidate agree
   with the source on what it says). The evidence is written under `06_qa/factqa/`
   (one file per candidate); it is cached per candidate and re-checked by pick.
3. **pick** — selects the winner from the gate verdicts, the pairwise evidence and the
   fact-QA record: the candidate with the highest Bradley-Terry strength (a
   strength ranking derived from the pairwise verdicts — read as "the best-ranked
   candidate") that is also clean per the hard checks. Before selecting, it checks the panel:
   a ranking is trusted only when the judges' order-consistency and agreement both
   meet the reliability floor (0.5 — chance level for the two-judge minimum panel);
   below the floor, pick refuses with a 'judges not reliable' reason and escalates,
   because a ranking computed from position noise cannot certify, and the sheet
   still prints the statistics above the ranking so the operator sees why it fired.
   An escalated sheet also carries an advisory gate-health ranking (gate-PASS
   candidates ordered by recorded hard checks, pairwise strength only as a
   tie-break) with one flagged `Recommended operator choice`; `pick` does not
   auto-select, but a full-auto `run` adopts that recommendation only for the
   judges-not-reliable escalation.
   It writes the decision sheet
   (`05_pass2/decision-sheet.md`) — AUTO-SELECT (a winner) or ESCALATE (a human decides)
   — and is told when to escalate (missing pairs, contested adjudication), which the
   rank loop resolves by running `pairs` and `factqa-adjudicate` (with one repair pass
   per candidate per run) before re-running. Beside the sheet it writes a
   machine-readable verdict summary (`05_pass2/_jury/summary.json`): the same
   evidence as JSON, regenerated every run and never read back — the sheet and
   the verdict files stay the source of truth. The sheet also carries a
   'Term consistency (advisory)' table (each pinned term, the distinct renderings
   seen and their counts), and the gate table's terms column flags a term rendered
   two or more distinct ways with `(+N divergent)`; advisory only, it never fails a
   gate — the term-presence check is what fails a candidate.

The loop runs gate → factqa-all → pick per round (up to 12 rounds or a call budget). Evidence is scoped to the rank run: a candidate repaired in a previous rank invocation can be re-repaired now, and the "already repaired this run" message stays true. A contested repair drops the previous generation's gate, align and fact-QA verdicts so the next gate judges the new prose. When pick asks to re-gate a candidate this invocation already gave its one repair pass, that is a recurring objection — further rounds would spend gate + fact-QA calls to learn the same thing — so the loop stops for human review instead (`rank: deadlock: ...`).

Stepwise phases exist for individual control: `gate`, `pick`, `fix-gate`, `pairs`,
`factqa-all`, `factqa-adjudicate`.

**`gate`** (stepwise) — judges each candidate on every question. Each candidate gets a
per-candidate record; verdicts are judged fresh per candidate and re-checked at pick
time. Freshness is per candidate, not wholesale.

**`pairs`** — pairwise verdicts: for two candidates, which one is better, per judge. These are the evidence `pick` uses to rank the strong candidates above the rest. With three or more candidates it first buys one probe pair in both display orders; if order-consistency on that probe is below the 50% floor, it stops buying more pairs and records `_panel-unreliable.json` so `pick` escalates from the gate-health ranking instead of spending the full slate on position noise.

**`fix-gate`** — re-gate a flagged candidate: stages the repair as `-F` and records the repair's provenance. A contested repair drops the old verdicts (gate, align, fact-QA) so the next gate judges the new prose.

**`factqa-all`** — the per-candidate fact-QA evidence set under `06_qa/factqa/`: a question set drafted from the source + brief, per-judge answers from each candidate, a compare against the source, and a source-agree check. Evidence is cached per candidate and re-checked by pick and polish.

**`factqa-adjudicate`** — adjudicates the fact-QA misses against the source: does the source agree with the candidate on that fact (the fact-QA miss was a wrong question), or does it really fail (the miss is a real defect)?

### 4.7 After

**`backtranslate`** — back-translates a target (pass1 or a candidate path); the back-translation feeds the fact-QA chain (questions, answers, compare).

**`factqa`** — fact-QA a final target: questions from the source, answers from the target, compared. This is the fact-QA evidence that `pick`/`polish` check at publish time.

**`shadow`** — the independent re-translation, drafted with `SHADOW_MODEL` (never a producer/judge family — an explicit setting, never silently defaulted). The shadow answers the source fact questions from its own independent text and from the candidate target, and the two answer sets are diffed (`shadow-diff.md`); every DIFF — each question the two answer sets disagree on — is then dispositioned in `08_shadow/dispositions.md` by a person, or as `KEEP TARGET` with an `auto (e2e, shadow-dispositions)` approval when publish is called from full-auto `run` (`--auto-dispositions`). Publish re-runs this against the published text.

**`read`** — the reader test: source + brief → reader questions (drafted by the question drafter); a non-producing model answers the questions from the English target alone (it must not see the source). A question that demands a gloss the brief's MARK decision waives ("no gloss") is unanswerable by design and would fail the gate at publish; `drop-waived-questions` removes it loudly and renumbers the survivors before the probe runs (the probe stamp includes the questions file, so the probe re-answers the surviving set). The same screen covers rows whose note defers the sense to context ("the paradise context carries it", Verne 2026-12-22): such a decision does not oblige the text to convey the word's definition, so definitional interrogatives on the kept word are dropped there too, while scene-grounded questions survive. The obligations handed to the drafter mark those rows "(context-borne)" so its questions are drafted from what the English establishes around the kept word, never from what the word itself means. `read --gate` turns an unanswered question into a hard failure (exit 3) — publish uses this. Reader annotations can be dropped at `07_fixes/reader-report.md` and are a first-class input for critique and polish.

### 4.8 Finalise

**`idiom-audit`**: the calibrated idiomaticity gate, run on the winner before
`critique`. Each independent judge (panel models, never the critic; at least two are
required) first audits two fixtures with planted faults and must find them without
inventing findings. A judge that cannot demonstrate recall and precision is dropped
rather than trusted. The surviving judges then audit the candidate text for places where
the English is stiff or a calque of the source, and their findings are unioned into
`07_fixes/idiom/audit.md` (a judge that finds nothing must say `NO-ISSUES`; a truncated
judge is refused). `critique` turns every surviving finding into a numbered polish entry
tagged with its audit id; publish refuses while any finding is OPEN. The audit is
advisory in direction only: it never rewrites prose, it feeds the normal critique →
polish path.

**`critique`** — drafts the winner's critique: voice, flow, rhythm and content, missed source conventions and the UCP inventory, into `07_fixes/critique.md`. Entries whose quoted English is not locatable in the candidate are dropped at intake with their reason printed (`drop-unlocated`), so the fixer is never sent after text that is not there; an appended idiom-audit finding whose span is missing is dropped too, its finding stays OPEN, and the closure check refuses the list. The critique is approved before polish runs; polish reads the approved critique and re-drafts the staged `-P`.

**`polish`** — re-verifies the staged candidate (`05_pass2/<alias>-P.md`): the
regression (gate + coverage + terms + fact-QA), then, on a FAIL, one auto-repair pass
(a model re-drafts the flagged passages); unlike the change-review repair, it may
restore a span an approved polish entry removed when a QG/brief pin or binding term
requires it. A passing regression whose change review
FAILs gets one automatic `fix-review` repair pass on the flagged spans; the repair
is given the approved polish list and must reword, not revert, any span an approved
entry requires gone, and a repair that reintroduces such a span is refused with the
pre-repair `-P` restored. Both repair seams check the repaired text against the
deterministic binding gates (terms, binding names, pinned inventions) and the
text-level idiom gate before
clearing cached verdicts; a repair that still leaves one missing is rejected and
gets one targeted `fix-gate` re-ask naming the exact string to include. The
result is staged under the edit-guards and regression + change review are re-run, and the
ordinary refusal (exit 1) applies if the review still FAILs. Exit 0 clean, 3 contested (you decide at
approval), 2 failed (publish refuses), 1 refused before adoption (see below).
- `--reuse` re-stages the existing fixer output (regression only, no new prose).
- `--recheck` verifies the -P exactly as it exists on disk — no fixer call, no re-staging, so a hand-edited -P is verified in place and its stamp re-bound.
- The regression prints (and records) the verdict; the change review lists added/overcorrected/lost wording. A FAIL triggers the one `fix-review` repair pass first; if it still FAILs, it blocks publish (the -P must be fixed and `polish --recheck` run), so `polish` refuses with exit 1 and the remedy instead of printing the adopt hint — a `-P` publish will refuse never gets steered toward an approval. A lone dissent (CONTESTED) gets the same bounded targeted repair pass, but it is not a refusal: the review is re-bought on the repaired text, and a surviving dissent is surfaced for the operator's decision (or the full-auto waiver) rather than dropped or silently cured. The polish stamp stays bound, so publish keeps refusing with its own precise reason rather than a stale-stamp error.
- The refinement loop (`POLISH_MAX_ROUNDS`, default 1 = the single cycle above) re-critiques the -P and, while new findings remain and the `POLISH_MAX_CALLS` budget holds, reworks it (regression re-checked each round); an approved -P is never reworked. A recurring objection stops the loop early: when a re-critique repeats a finding from an earlier round (same quoted passage), further rounds cannot settle what the rework could not, so the loop keeps the last clean -P for human review instead of spending the round/call budget (`deadlock: ...` stop reason). A rework that trips the edit-guards at staging — silent deletion, verbatim source leakage, or a French function-word skeleton in the newly written words — is rolled back like any failed round (`edit-guards rejected the rework - kept last clean -P`). A reworked -P whose change review FAILs is not kept: the loop restores the previous -P and stops (`change review FAIL - kept last clean -P`), since publish would refuse it. Per-round history (findings + diff) lands in the report's cycles section.

**`foreword`** — drafts `09_final/foreword.md`, the translator's note, published with the target. The check requires every quote in the foreword to be present in the published text. The note is optional by explicit operator choice: `run --no-foreword` skips drafting it and `publish <alias> --no-foreword` waives the publish gate, and the flag travels into the hand-off command for `--gated` runs. It is per-invocation — never assumed from an earlier run — printed wherever it takes effect, and recorded in the run's closing waivers; without it the gate refuses a missing or unapproved note exactly as before.

**`publish`** — the final gate. Re-runs the fact-QA regression, then four
publication gates — all four must pass:
1. the **protected-token diff** vs the previous target: does this target lose any
   protected term, number or italic emphasis? (Deliberate losses go in
   `09_final/tokens-allow.txt`, which must be approved.)
2. the **reader probe** (`read --gate` — every source fact question is answered
   from the target alone; a missing answer fails publish),
3. the **shadow consensus** (every DIFF dispositioned in
   `08_shadow/dispositions.md`; full-auto may auto-accept them as KEEP TARGET),
4. the **idiom gate** (every calibrated audit finding is closed by a polish entry or
   ruled by an approved pin; a missing, stale or OPEN audit refuses).

A refusal leaves the previous target in place. A foreword approved before a late -P edit cannot send the reader after a phrase that is no longer there; the foreword is re-checked against the text being published. `publish --no-foreword` is the operator's explicit per-invocation opt-out of that requirement (see **`foreword`** above); it announces itself and is never assumed from an earlier run.

**`idiom-check`**: superseded by `idiom-audit`; kept only as an advisory second opinion. It re-rates the critique's UNIDIOMATIC COLLOCATION phrases with a native-ear judge and never gates.

### 4.9 Utility

**`approve`** — records sign-off on a checkpoint (`<relpath> --note "..."`). Content-addressed; the approval binds the file's bytes.

**`restamp`** — re-stamps a deliberately edited artefact after the operator has re-read it (after editing a glossary or terms list by hand). Never a way to make a stamp look current.

**`seed`** — registers an already-approved text as the polish artefact: the polish phase adopts the existing text (`<alias>-P.md`) instead of drafting one. Used for seeded corrections.

**`reset`** — deletes generated artefacts, keeping `00_source/`. It is a destructive utility for redoing a run.

**`check`** — the before-rank gate: read-only readiness report. Never runs a model call, never writes to the text directory. Reports static setup, approvals matching their files, stamps matching their inputs, rulings coverage, gate/calibration evidence, and the state-driven next step.

**`review`** — shows checkpoint status; `review --next` adds the state-driven next-step hint.

**`doctor`** — read-only audit: every stamp, missing gate evidence, every checkpoint's status.

`sweep` and `health` are documented above; everything else here is a review-group utility phase.

---

## Part 5 — The verification spine

Four mechanisms, none of them optional, keep a run honest:

1. **Approvals** — `APPROVALS.tsv`, one row per approval, last row wins. Each row binds a file path to the sha of its bytes. Editing an approved file lapses the approval; `require_approved` refuses with the exact shell message.
2. **Dependency stamps** — `.deps/*.json` record what a phase consumed (inputs) and a hash of the artefact it produced. A stale stamp — an input changed since the phase ran — refuses the phase that reads it (or re-runs the phase that wrote it). The `dep-check` check is what `check`, `gate`, `pick` and `publish` all run. In plain terms: stamps say "this verdict was computed from these exact inputs", so a stale verdict can never masquerade as fresh.
3. **Deterministic checks** — `scores.py` is the in-process deterministic check suite, wired through `checks.py`. The important ones: `check-brief` (with `--idiom-inventory`), `check-audience`, `check-questions`, `check-foreword`, `shadow-diff`, `rulings-check`, `inventions-check`, `policy-check`, `gate-status`, `calib-gate-failed`, `ruling-quoted`, `voice-consistency`, `tokens-diff`, `coverage-backstop`, `edit-guards`, `drop-unlocated`, `drop-waived-questions`, `pins-present`, `reader-gaps`, `idiom-calib`, `idiom-merge`, `idiom-link`, `idiom-gate`, `verify`, `pick`, `flags`, `typeset` — all exit codes and outputs byte-pinned by `tests/test_scores.py`. `coverage-backstop` is advisory by contract (paragraph parity, length-ratio band, repeated blocks beside the judge-marked alignment): it informs, never gates — see `docs/similar-projects-review.md`, candidate 2. `edit-guards` judges what a fixer actually wrote on a staged replacement — the diff against the previous text, measured against the source: silent deletion, verbatim source runs and French function-word skeletons in the new words refuse the stage; every fixer path stages through it — see `docs/similar-projects-review.md`, candidate 3. `drop-unlocated` validates every polish-list entry's quoted English against the candidate at intake, using `check-critique`'s own rule through a shared helper so the two cannot disagree: phantoms are dropped with their reason printed, and an appended audit finding whose span is missing stays OPEN so the closure check refuses — see `docs/similar-projects-review.md`, candidate 4. `pins-present` closes the mirror-image hole at publish: every rendering the approved questions or brief rulings pin must still occur in the polished text, each absent pin printed with its authority label; advisory like `coverage-backstop` (warns, never gates), because judges reading for fluency have demonstrably missed absent mandated renderings while a string-presence check cannot be charmed — see `docs/eval-2026-12-12-verne-opencodego.md`, sections 8 and Decision.
4. **The run log** — `RUNLOG.tsv` (repo root) appends one row per model call: timestamp, model, prompt, output file, tokens, cost plus invocation id, canonical phase, purpose, input/output/reasoning/cache token parts and ok/failed status. `09_final/cost-report.md` (and `.json`) summarises spend by phase and invocation and flags repeated output paths. It is the cost and audit trail for the whole run.

`check` is the compiled-in-one-command summary of all of this readiness evidence — the runbook's three shell one-liners — and is the required verification before `rank`.

---

## Part 6 — Two modes

**Real mode** is the certification path: producers, judges, critics, the shadow and the reader are distinct families; the full gate and the four publication gates run; publish is only possible on a clean run.

**Single-model mode** (`LT_SINGLE=1`) is one voice for producers and judges, family rules waived, publish refused. The point of single-model mode is to prove the plumbing end to end — from prep to polish — on a single voice. Everything: health, prep, sweep, canary, produce, rank, polish run; publish refuses unconditionally; every artefact, log line and stamp carries the single-model marker. **Nothing the pipeline produces under `LT_SINGLE=1` is a reviewed translation.** Do not treat it as one.

`LT_SINGLE_PROFILE` picks the cost profile of that plumbing run. `lean` (the default under `LT_SINGLE=1`) skips work no verdict can consume: `produce` does not generate the reference-only `-Z` baseline (the standalone `baseline` phase still works), `SKIP_BASELINES=1` applies to every phase, incomplete fact-QA/judge sheets are re-asked only for their missing IDs, and the second fact-QA comparison asks only about the DIFF lines. `lean` refuses the knobs whose smaller value changes the evidence — `LT_QA_REASONING_EFFORT` below `medium`, `MUTANTS_MAX` below 4, `RANK_MAX_CALLS` below 400, `REPAIR_CONTESTED` other than `1` — with exit 2 naming the offending knob. `full` is the pre-profile pipeline: `-Z` is generated and every knob is allowed. The profile is part of the roster stamp (`single_profile=lean` under lean; full stamps stay byte-identical), so verdicts never cross profiles; `lean` is only valid together with `LT_SINGLE=1`.

---

## Part 7 — The source language

The pipeline translates a source language into English. The source language is resolved once per run:

- `--language <code>` (or `--lang`) on the command line (also `--language=<code>` forms), or
- `SOURCE_LANG=<code>` in `texts/<slug>/.env` (or via `roster.env` / `LT_ENV`), or
- detected from the source text (`00_source/source.txt`), or
- a loud refusal with the pin escapes — never a silent French default.

Detection is a heuristic (word-frequency plus diacritic marks on a minimum text length), deliberately independent of profiles: a language can be **detected** before it is **profiled**. Only `fr` is profiled today. A text that is too short, unreadable or ambiguous is refused with the pin escapes; a detected language with no profile (e.g. `es`) is refused with the honest missing-profile message — never mis-labelled French.

Provenance is printed on every slug-bearing phase: `source: French (pinned)` / `(detected)` / `(default)`. The French render of the prompts is pinned byte-for-byte by `tests/test_languages.py`, so French runs are unaffected by the plumbing.

---

## Part 8 — What a run costs

Measured, not estimated (calls, not dollars; on the opencode-go block the marginal cost is zero and the RUNLOG records the list price for the audit):

| Run | Calls |
|---|---|
| 206-word text, full run (public-domain fixture) | 187 |
| ~1,000-word text, full run | 444 |
| the same text after ruling changes | 664 |
| seeded correction, no translation | 138 |
| authoring half only, 206 words (prep + sweep + canary) | 76 |

Rank is the bulk of every full run: it pays for fact-QA, the gate, alignment coverage and adjudication. The authoring half is small by comparison.
