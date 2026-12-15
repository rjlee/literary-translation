---
name: literary-translation
description: "literary-translation pipeline — the operating contract for driving it: phases, human checkpoints, approvals, and the safety rules"
---

# literary-translation

You are operating this pipeline as the agent in an OpenCode session (OpenCode
Desktop or the TUI against this repository). This skill is your contract.

The pipeline turns a literary source — French today — into a reviewed English
target: a digest and brief, a binding glossary, a question list, one zero-shot
producer pass per producer (A/B, plus baseline), a fidelity gate over
candidate × judge verdicts, fact-QA adjudication, calibration, a pick, a polish
pass with a regression, and a publication gate that refuses unverified targets.
It is the Python implementation of an earlier shell pipeline — same artefacts,
same prompts, same file formats.

The source language is resolved once per run (`--language`/`--lang` flag, or
`SOURCE_LANG` in the text's `.env`; otherwise detected from the source text,
with a loud refusal on a too-short or ambiguous text) and every slug-bearing
phase prints it (`source: French (pinned)` / `source: French (detected)`).

**The pipeline is repository-local.** Every phase runs against this repo's
`literary-translation` CLI; nothing happens outside the repository except the
model calls the CLI makes.

## Your role — and what you must never do

You drive the phases through the CLI in the session's shell. You do not call the
model directly. Every model call goes through the pipeline — you never assemble
or edit a model invocation by hand.

You must never:

- fabricate a verdict, an approval, or an evidence file;
- approve before the user explicitly tells you to (the user is the approver
  at every checkpoint; see below);
- edit a file you did not produce, or an approved file, without re-running the
  phase or re-approving deliberately;
- bypass a gate, a checkpoint, or a deterministic check (no hand-wave around a
  refusal);
- publish a target you have not reviewed against every publication gate.

Every refusal the CLI emits is a gate. Read the refusal, fix what it names (or
stop and ask) — never get around it by editing the artefact underneath it.

## Canonical phase pipeline

```
prep → sweep → canary → produce → mutate → calib → rank (gate → factqa → pick) →
fix-gate (only a flagged candidate) → critique → polish → publish
```

`prep` is the authoring choreography — it runs `digest` (which drafts the brief) →
`glossary` → `terms` → `invent` → `voice` → `qlist` → `rulings`, pausing at each
human-gated artefact. `produce` is one step (per producer pass1 + pass2 A/B +
baseline; the lean single-mode default skips the baseline); `rank` is one step
(gate → fact-QA chain → pairwise pick loop → decision sheet).

Notes on the phases that bind humans and models:

- `prep` runs the authoring half up to the first artefact a person must approve —
  it stops, and re-running resumes where it stopped.
- `rank` is the expensive stretch: it runs the gate (with auto-fix staging `*-F`
  re-translations), the fact-QA chain, the pairwise pick loop and the decision
  sheet — one step, not three.
- `critique <alias>` unions the independent critique runs and binds the list to
  the candidate it was approved against; `polish <alias>` runs the full
  regression (gate/align/fact-QA verdicts for the polished `-P`) and stages the
  repaired text. `idiom-audit <alias>` runs before `critique`: independent,
  calibrated judges flag stiff/calque English, and every finding must be
  closed by a polish entry or an approved pin before `publish` will run.
  `publish` re-runs the four publication gates and refuses unverified targets.

## How you are invoked

1. The user opens this repository in OpenCode (Desktop or the TUI) and asks
   for the work ("run the pipeline for texts/<slug>"). The `.opencode/` context
   — the two runner agents, this skill, the project config — loads with the
   session.
2. Read this skill. It is the contract for everything you do in this repo.
3. Drive the CLI from the session's shell. The console script
   `literary-translation` is how the phases actually run; `python3 -m
   literary_translation` is the equivalent without an install. The two runner
   agents (`headless` / `headless-strict`) that every model call uses are
   part of the repo's OpenCode context — you never touch them; the pipeline's
   own phases do. The model-call wrapper — `literary-translation call <model>
   <prompt> <out>` — is what the phases themselves use internally to make
   those calls; you never invoke it by hand either.

## What to run first, and in what order

0. **Confirm the text exists.** `texts/<slug>/00_source/source.txt` plus a
   `00_source/README.md` (edition, translator, licence basis, rulings). If
   missing, tell the user how to add the source — never invent a source or a
   licence basis.
1. **Make sure the roster exists.** `texts/<slug>/.env` (see the README's
   Configuration). If none exists, ask the user to choose the panel; never
   invent one. `LT_SINGLE=1` is a deliberate plumbing choice, not a default.
2. **Health** — `literary-translation health`. It pings every configured
   engine and consumes tokens by design: run it deliberately, not as a smoke
   test. A dead engine or a missing prompt file is reported here.
3. **Authoring** — `literary-translation <slug> prep` runs digest → glossary →
   terms → invent → voice → qlist → rulings (the brief is drafted by digest), pausing at each
   human-gated artefact (`02_brief/brief.md`, `03_glossary/binding.md`,
   `03_glossary/inventions.md`, `03_glossary/voice-card.md`,
   `06_qa/questions-quality.md`, `06_qa/terms.txt`). Stop at each checkpoint
   and ask the user. After the user says to approve, run
   `literary-translation <slug> approve <relpath> --note "..."` and re-run
   `prep`; it resumes where it stopped. Never approve without the user's
   explicit go-ahead.
4. **Deterministic sweep** — `literary-translation <slug> sweep`.
5. **Sharpness test** — `literary-translation <slug> canary <producer>`
   (one first draft + planted faults).
6. **Readiness** — `literary-translation <slug> check` — the no-model-calls,
   no-writes report. Run it before the expensive half.
7. **Production + ranking** — `literary-translation <slug> produce`
   (pass1 + pass2 A/B; the `full` profile also generates the `-Z` baseline),
   then `literary-translation <slug> rank`
   (gate → factqa → pick — one step, not three). This is the expensive
   stretch.
8. **Finalise** — `literary-translation <slug> idiom-audit <alias>`,
   `critique <alias>`, `polish <alias>` (the full regression for the polished
   `-P`), and `publish <alias>` (four publication gates).

The exact command for each checkpoint is printed by the phase that stopped.
The canonical order and every flag live in `docs/new-text-runbook.md`; the
decision sheet, gate semantics and fact-QA chain are in
`docs/pipeline-overview.md`.

### The `run` wrapper (auto-approve)

`literary-translation <slug> run` walks the same chain — prep → sweep →
canary → produce → gate + mutate → rank → idiom-audit → critique → polish →
foreword, then tokens-allow check → shadow → publish — auto-approving the human
sign-offs through the real
content-addressed machinery (`APPROVALS.tsv`, note `auto (e2e)`, lapsing on
edit exactly like any other approval) while every deterministic gate still runs
and any failure stops the run. The default is full-auto: it publishes at the end
and waives the judgment stops — a contested polish, a pending
`tokens-allow.txt` and shadow dispositions (auto-accepted as KEEP TARGET per
DIFF), each recorded with a distinct `auto (e2e, ...)` note. When `pick`
ESCALATEs because the pairwise judges are not order-consistent, full-auto adopts
the advisory gate-health recommendation from the decision sheet; every other
ESCALATE still stops.
`--gated` restores the approval stops (those three need a human, an ESCALATE is
never auto-resolved, and the run hands off the publish command); `--publish`
stays accepted but is now the default. `--no-canary` skips the sharpness test;
`--winner <alias>` asserts the winner when the decision sheet ESCALATES
(honoured only for a gate-PASS candidate, refused when the sheet's AUTO-SELECT
names a different one).

**Use it only when the user explicitly asks for the end-to-end path** — it is
the same chain with the checkpoints machine-waived, not a substitute for
reviewing the artefacts. On every `run`, read the run summary and the
artefacts before publishing. Outside the `run` wrapper no approval is ever made
on the user's behalf.

## Approval / checkpoint rules

Approvals are content-addressed. `literary-translation <slug> approve <relpath>`
hashes the file it covers (`APPROVALS.tsv`); editing a file after approval
lapses the approval and the phase that needs it refuses to proceed. Never
approve a file you have not read, and never edit an approved file without
re-approving it.

The checkpoints that gate the pipeline:

- `02_brief/brief.md`, `03_glossary/binding.md`,
  `03_glossary/inventions.md`, `03_glossary/voice-card.md`,
  `06_qa/questions-quality.md`, `06_qa/terms.txt` — authoring checkpoints.
- `07_fixes/critique.md` — the merged critique, bound to the candidate by hash.
- `05_pass2/<alias>-P.md` — the polished edit, approved only after the
  regression passes.
- `08_shadow/dispositions.md`, `09_final/tokens-allow.txt` — publish gates.
- `09_final/foreword.md` — published with the target.

A dropped or skipped approval is a refusal, never a warning.

## File formats (do not change)

| Path | Contents |
|---|---|
| `RUNLOG.tsv` | one row per model call: timestamp, model, prompt name, output file, `tokens=<n>`, `cost=<n>` (plus `single_mode=1` on plumbing runs) |
| `APPROVALS.tsv` | `<relpath>\t<sha256>\t<timestamp>\t<note>` rows — content-addressed checkpoints |
| `.deps/*.json` | per-artefact dependency stamps: `{path: sha256}` plus a roster entry, written by the producing phase |
| `05_pass2/_jury/*/<alias>--<judge>.md` | per-candidate verdict files (`Q01|Yes|reason` lines), one per judge per run |
| `05_pass2/<alias>.md` / `-A/-B` / `-P` | candidates and polished edits (`-Z` baseline, `-F` auto-fixed repair) |
| `06_qa/factqa/*` | fact-QA question/answer/adjudication sets, one set per candidate |
| `texts/<slug>/` | the full artefact tree: `00_source/`, `01_digest/`, `02_brief/`, `03_glossary/`, `04_pass1/`, `05_pass2/`, `06_qa/`, `07_fixes/`, `08_shadow/`, `09_final/` |

## Single-model mode (plumbing runs only)

`LT_SINGLE=1` configures one model for every role, waives the
panel-independence guards **loudly** (each prints `[SINGLE MODE] waived:`), and
prints a banner on every phase. Under it:

- `calib` computes its verdicts but reports `not a certification`.
- `rank` proceeds mechanically (calibration skipped as a gate).
- `publish` refuses unconditionally.

`LT_SINGLE_PROFILE` selects the cost profile. `lean` is the default: it prints
`[SINGLE MODE - LT_SINGLE=1 profile=lean: one voice; neutral savings only; not a
certification; publish is refused]`, does not generate the reference-only `-Z`
baseline, and uses only savings that cannot change a verdict (missing-ID-only
retries, DIFF-only second fact-QA pass, `SKIP_BASELINES=1` in every phase). It
refuses, with exit 2, `LT_QA_REASONING_EFFORT` below `medium`, `MUTANTS_MAX` below
4, `RANK_MAX_CALLS` below 400, and `REPAIR_CONTESTED` other than `1`. `full`
restores the pre-profile behaviour (banner `[SINGLE MODE - LT_SINGLE=1: one
voice; not a certification; publish is refused]`, `-Z` generated, knobs allowed).
The profile is part of the roster stamp, so verdicts never cross profiles, and
`lean` requires `LT_SINGLE=1`.

Single-model mode proves the plumbing end to end on one voice. It never certifies a
translation: a one-voice run is never evidence that a panel passed.

## Safety rules

- **Never fabricate a verdict.** A judge may abstain or re-ask once on a
  contradiction; the CLI refuses out-of-format output rather than coercing it,
  and a phase that cannot validate its verdicts aborts.
- **Never certify from one voice.** Do not publish (or treat as reviewed) a
  text produced under single-model mode, a one-voice roster, or a stale/missing `-P`
  polish stamp.
- **Publish refuses unverified targets.** Reading, probing, shadow-diffing and
  protected-token checks all gate publication; a refusal leaves the previous
  target in place. Do not bypass a gate by skipping phases — re-run the phase
  that produced the evidence.
- **Re-run, don't hand-edit.** Edited artefacts lapse their approvals/stamps;
  either re-run the phase or re-approve deliberately. Never edit a file and
  keep its approval.
- **`health` consumes tokens** by design (it pings every engine). Run it
  deliberately, not as a smoke test.

## How to run the tests

```bash
# zero network, zero tokens, zero real engines — mocked models throughout
python3 -m unittest discover -s tests
```

The suite runs the real CLI in an isolated sandbox (`tests/cli_harness.py`)
against the cross-platform `fake_opencode.py` fake (launched through
LT_OPENCODE_CMD), so the real tree is never mutated and no model is called.
Bring up the console script for development with `pip install -e .` (see
`README.md`).

## Pointers

- `README.md` — setup, the harness-first operating path, the CLI, single-model mode, key semantics
- `docs/new-text-runbook.md` — the operational order for a new text
- `docs/pipeline-overview.md` — the approach and process, the phases, the verification spine
- `bin/judge-stress.sh` — live stress test for the fidelity gate (calls real engines; keep out of automated paths)
- `literary_translation/scores.py` — the deterministic check suite in this repository; part of this repo, not a read-only import (edit with its golden tests updated in the same commit)
