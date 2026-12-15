# AGENTS.md

Orientation for any agent (or human) opening this repository fresh. It covers
what the project is, the non-negotiables, how to run and change it, and where the
deeper documentation lives. Keep it durable: operational detail belongs in the
files it links, not here.

If you are an OpenCode session **driving a translation run**, the operating
contract is `.opencode/skills/literary-translation/SKILL.md`; it loads
automatically and this file does not replace it.

## What this is

`literary-translation` is a Python CLI that turns a literary source text (French
today) into a reviewed English translation through staged, human-approved steps:

```
authoring (prep) → sweep → canary → produce → mutate (+ calib) → rank
     (gate → factqa-all → pick) → [fix-gate] → critique → polish
     → foreword → shadow → publish
```

The design principle: **the pipeline does not translate in one shot.** It builds
the translation in stages, gates each stage on explicit approval, computes every
judgement it can deterministically (never asks a model to count or hash), and
finishes with independent cross-model evidence. Nothing reaches
`09_final/target.md` without passing all of it.

- Status: 1.0.0. The offline suite is green (fully mocked). No live
  text run is certified by CI; that is always a manual, human-reviewed step.
- Python ≥ 3.11, standard library only — no third-party runtime dependencies.
- All model calls go through the `opencode` CLI, via two project-local runner
  agents (`.opencode/agents/headless.md`, `headless-strict.md`). The pipeline
  never calls a model API directly.
- The canonical repository is `github.com/rjlee/literary-translation`. Commits are
  made locally; push only when asked, and never push `texts/`, `RUNLOG.tsv`,
  `00_health/` or any credentials.

## Non-negotiables

1. **Never fabricate** a verdict, an approval, an evidence file, or a model call.
   Every judgement is computed by `scores.py`, produced by a real call through
   the pipeline, or recorded by the user's explicit approval — nothing else.
2. **Never approve on the user's behalf.** Human checkpoints are the user's
   decision; run the phase, show the artefact, ask. The one exception is the
   `run` wrapper, which the user invokes explicitly for the end-to-end path:
   it records machine sign-offs (note "auto (e2e)"), and by default waives the
   judgment stops (contested polish, pending tokens-allow, shadow dispositions
   auto-accepted as KEEP TARGET) and auto-publishes. In full-auto, an ESCALATE
   caused by unreliable/position-biased pairwise judges adopts the advisory
   gate-health recommendation from the decision sheet; every other ESCALATE
   (missing pairs, unresolved contested evidence, calibration failure, baseline
   lead) still stops. `--gated` restores the approval stops and never resolves
   an ESCALATE automatically.
3. **Never bypass a refusal.** A refusal is a gate. Fix what it names or stop and
   ask. Do not edit the artefact underneath a gate to get past it.
4. **Never edit an approved or stamped artefact** (approvals are
   content-addressed and lapse on edit). Re-run the producing phase; for a
   deliberate hand edit, re-approve and `restamp` (`glossary`/`terms` only).
5. **Never overwrite an approved `-P` with hand edits.** The approval covers the
   text as it stands: use `polish --recheck`, which verifies the file in place
   (no fixer call, no re-staging) and re-binds the polish stamp. `--reuse` is the
   opposite tool: it re-stages from cached fixer output and overwrites the `-P`.
6. **Don't disturb a live run.** If a phase is running for a text
   (`pgrep -af literary_translation`), do not start another phase on the same
   text, edit its files, or run `reset`.
7. **Never commit private artefacts.** `texts/`, `RUNLOG.tsv`, `00_health/`,
   `.env.local` (including `texts/*/.env.local`) and `MAPPING.keep-private` are
   gitignored and must stay out of history and out of chat.
8. **Before publishing, read the artefacts.** The publication gates check
   evidence, not taste: read the winner, the critique/polish report and
   `RUNSUMMARY.md`, and report what they actually say.

## Quick start

```bash
pip install -e .                     # console script: literary-translation
python3 -m unittest discover -s tests   # the whole suite, fully mocked
literary-translation --help          # CLI contract + every phase
```

Running against a real text (costs tokens):

```bash
# texts/<slug>/00_source/source.txt + README.md (edition, translator, licence)
# texts/<slug>/.env (roster; see README "Configuration")
literary-translation health            # pings every engine — deliberate, not a smoke test
literary-translation <slug> prep       # stops at the first human checkpoint
literary-translation <slug> approve <relpath> [--note "..."]
literary-translation <slug> prep       # re-run to resume after each approval
literary-translation <slug> sweep
literary-translation <slug> canary <producer>
literary-translation <slug> check      # read-only readiness report
literary-translation <slug> produce
literary-translation <slug> mutate <good-candidate>   # mutants + calibration
literary-translation <slug> rank       # gate (auto-fix) → factqa-all → pick
# the finalise chain is gated on approvals, not just on the previous phase:
literary-translation <slug> critique <alias>
literary-translation <slug> approve 07_fixes/critique.md
literary-translation <slug> polish <alias>
literary-translation <slug> approve 05_pass2/<alias>-P.md
literary-translation <slug> foreword   # quotes the approved -P
literary-translation <slug> approve 09_final/foreword.md
literary-translation <slug> shadow
literary-translation <slug> publish <alias>
```

`polish` refuses without an approved `07_fixes/critique.md`; `foreword` needs an
approved `-P`; `publish` needs the `-P` and `09_final/foreword.md` approved, plus
current `08_shadow/` consensus. `literary-translation <slug> run` does this
chain (and the approvals) for you, publishing at the end by default; `--gated`
keeps the approval stops and hands off the publish command instead.

`mutate` takes the good candidate's path (normally an approved `-A`/`-B`) and
auto-chains `calib`. Both are optional when the canary's calibration still
matches the current questions (the canary line says when to re-derive). `rank`
refuses when calibration is missing and re-runs it when stale; it prints
`NOT A CERTIFICATION` in single-model mode. If it stops asking for `pairs`, run
`literary-translation <slug> pairs <alias>...` and re-run `rank`.

`health` is repo-global and takes no slug: for a per-text roster, run it as
`LT_ENV=texts/<slug>/.env literary-translation health`. Two ready-made rosters
ship in the repo — `.env.opencode-go` (reference panel) and `.env.commandcode`
(gateway) — plus `.env.local-model`, a single-model roster that is opt-in via
`LT_SINGLE=1` and is plumbing only.

Input/output locations: `--source <file>` (alias `--in`) derives the run
directory from the file name; `--out <dir>` overrides where artifacts live;
`--in <dir>` reads from an existing run directory (`--out` then writes to a
separate directory seeded from it). `literary-translation --help` is the
authoritative flag contract; README covers the primary `--source`/`--out` forms.

## Code map

| Path | Responsibility |
|---|---|
| `literary_translation/cli.py` | entry point: input flags, `<slug> <phase> [args]`, usage, `call` subcommand |
| `literary_translation/call.py` | model-call wrapper: `opencode` invocation, in-process timeout, best-effort working-tree guard |
| `literary_translation/roster.py` | role resolution and family-independence guards |
| `literary_translation/envload.py` | env-file loading (`LT_ENV` > `.env` > `roster.env` > defaults) + `ENV_ALLOWLIST` |
| `literary_translation/context.py` | the resolved `Context` (`root`, `textslug`, `t`, roster) |
| `literary_translation/deps.py` | `.deps/*.json` dependency stamps |
| `literary_translation/approvals.py` | content-addressed checkpoints (`APPROVALS.tsv`) |
| `literary_translation/checks.py` | in-process dispatch into `scores.py` |
| `literary_translation/scores.py` | the deterministic check suite (hashes, ID checks, stamps, byte-identical artefacts) |
| `literary_translation/helpers.py` | model/judge helpers, caches, verdict guards, regression staging |
| `literary_translation/languages.py` | source-language profiles + detection |
| `literary_translation/runlog.py` | `RUNLOG.tsv` rows and the run-summary block |
| `literary_translation/phases/` | one module per phase group; `_registry.py` holds the callables, `manifest.py` the metadata |
| `prompts/` | prompt templates, tokenised for the source language (`{{SOURCE_LANG}}`) |
| `tests/` | the mocked test suite, invented fixtures under `tests/fixtures/` |
| `docs/` | `new-text-runbook.md` (operations), `pipeline-overview.md` (design), review prompt |
| `.opencode/` | runner agents, the `literary-translation` skill, project config |
| `bin/` | `judge-stress.sh` (live stress test, never automated), `stampcheck.py` (byte-identical artefacts) |

Phase wiring: a phase is a function registered with `@register("<name>")` in a
`phases/*.py` module **and** an entry in `phases/manifest.py`. The two must
agree (`tests/test_manifest.py` enforces it); the manifest supplies the usage
line, summary flag, `next:` hint and expected-call budget.

## Artefacts and state (do not change these formats)

| Path | Contents |
|---|---|
| `RUNLOG.tsv` (repo root) | one row per model call: timestamp, model, prompt name, output path, `tokens=`, `cost=`, `single_mode=1` on plumbing runs (`profile=lean` under the lean profile) |
| `APPROVALS.tsv` (per text) | `<relpath>\t<sha256>\t<timestamp>\t<note>` — editing the file lapses the approval |
| `.deps/*.json` | dependency stamps: `{path: sha256}` + roster; a stale stamp refuses the phase that reads it |
| `05_pass2/<alias>{,-A,-B,-F,-P,-Z}.md` | candidates (`-Z` baseline, `-F` gate repair, `-P` polished) |
| `05_pass2/_jury/<check>/<alias>--<judge>.md` | per-candidate, per-judge verdicts (`Q01|Yes|reason` lines) |
| `06_qa/factqa/*` | fact-QA questions, answers, comparisons, adjudications |
| `texts/<slug>/` | the full tree: `00_source/` … `09_final/` |

Staleness is the normal failure mode: if you change an input, the stamp goes
stale and the dependent phase refuses. The fix is to re-run the *producing*
phase, not to delete the stamp or hand-write a new one (`restamp` is only for a
deliberate, re-approved hand edit).

## Two modes

- **Panel (default):** producers, ≥2 independent judges, critics, shadow, reader
  and fact-QA are separate models; family-independence conflicts refuse before
  any call. This is the only mode that can certify work.
- **`LT_SINGLE=1` (plumbing):** one model for every role. Independence guards
  are waived **loudly** (`[SINGLE MODE] waived:`), calibration reports `not a
  certification`, and `publish` refuses unconditionally. It proves the plumbing;
  it never produces a reviewed translation. `LT_SINGLE_PROFILE=lean` (the
  default) skips only savings that cannot change a verdict and refuses the knobs
  that can; `full` is the pre-profile pipeline.

## Development rules

**The loop:** read the phase module, its `manifest.py` entry and its tests
before changing behaviour → make the smallest coherent change → add or update
tests → run the targeted module → run the full suite → update `CHANGELOG.md`
(and `README.md`/`docs/` if the CLI surface moved) → report. Do not run `health`
or a live phase "just to check" — the mocked suite is the check.

- **Tests are the gate and they are fully mocked.** Zero network, zero tokens,
  zero real engines: the CLI runs in a sandbox (`tests/cli_harness.py`) with
  `tests/fixtures/fake_opencode.py` behind `LT_OPENCODE_CMD`. Never add a test
  that calls a real model or touches `texts/`.
- **Deterministic checks belong to this repo.** `scores.py` is part of this
  project, not a dependency: change it together with its golden tests in the same
  commit, and keep `bin/stampcheck.py`'s byte-identical contract intact (the
  shell pipeline it replaced used the same artefacts).
- **Prompts are a shared interface.** `prompts/*.md` are tokenised for the source
  language (`{{SOURCE_LANG}}`; French renders exactly as the pre-token files
  did). Changing a prompt changes phase behaviour everywhere it is used — the
  contract tests (`tests/test_contracts.py`) and the corpus fixtures pin prompt
  structure and the outputs the model actually wrote.
- **New env knob ⇒ add it to `ENV_ALLOWLIST`** in `envload.py`. Unknown keys are
  fatal by design; shipped roster files are pinned by `tests/test_scenario_files.py`.
- **Portability:** the pipeline shells out only to `opencode` (and `git`,
  best-effort). Do not introduce `jq`, `timeout`, POSIX-only shell, or a
  third-party dependency; budget enforcement is in-process so Windows works.
  POSIX-only tests skip themselves on Windows.
- **Style:** match the surrounding code — stdlib only, explicit guards with
  actionable messages, comments that explain *why*, no bare `except`.
- **Changelog:** add user-visible changes under `## [Unreleased]` in
  `CHANGELOG.md` (Keep a Changelog format). Update `README.md`/`docs/` when the
  CLI surface or workflow changes.
- **Commits:** one coherent change per commit. Do not commit `texts/`, logs,
  or credentials. Commits are local until the user asks for a push.

## Debugging a run

- `literary-translation <slug> check` — read-only readiness report (setup,
  stale approvals, stamps, coverage, the suggested next step). Start here.
- `literary-translation <slug> doctor` — read-only audit: every stamp and any
  missing gate evidence.
- `literary-translation <slug> review` — checkpoint status; `--next` adds the
  hint.
- `literary-translation <slug> approve <relpath> [--note "..."]` — records a
  sign-off on a checkpoint (or a `-P` text).
- `literary-translation <slug> restamp <glossary|terms>` — re-stamp a
  deliberately edited, re-approved artefact.
- `literary-translation <slug> reset --yes` — deletes generated artefacts and
  `APPROVALS.tsv` (keeps `00_source/` only); destructive, only with explicit
  intent.
- Failure triage usually means: a stamp is stale (re-run the producer), an
  approval lapsed (review and re-approve), or a gate genuinely failed (fix the
  text or the prompt, not the gate). The per-text `RUNSUMMARY.md` and repo-root
  `RUNLOG.tsv` show what ran and what it cost.

## Where to read next

- `README.md` — setup, harness-first usage, roster configuration, single-model mode
- `.opencode/skills/literary-translation/SKILL.md` — the operating contract for driving a run
- `docs/new-text-runbook.md` — the operational order for a new text, house rules, real costs
- `docs/pipeline-overview.md` — the phases, the cast, the verification spine
- `CHANGELOG.md` — what changed and why, newest first
