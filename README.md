# literary-translation

[![CI](https://github.com/rjlee/literary-translation/actions/workflows/ci.yml/badge.svg)](https://github.com/rjlee/literary-translation/actions/workflows/ci.yml)

A literary-translation pipeline: digest → brief → glossary → draft → calibrate →
rank → polish → publish.

Given a literary text in a source language (French today), it produces a published,
hand-reviewed English translation. The pipeline does not write the translation in
one step: it builds the translation in stages, gates each stage on a human
approval, computes every judgment with deterministic checks (never asked of a
model), and finishes with independent cross-model verdicts — the shadow's
independent re-translation and a reader probe answering from the English target
alone. Nothing reaches `09_final/target.md` without passing all of it.

It is the Python implementation of an earlier shell pipeline — same artefacts,
same prompts, same CLI contract — now the active implementation, grown past
that port while staying compatible with it.

> **Status: 1.0.0 — the offline suite is green; two live full-auto evidence
> runs are recorded in
> [docs/eval-2026-12-12-verne-opencodego.md](docs/eval-2026-12-12-verne-opencodego.md).**
> The unittest suite exercises every phase and the deterministic checks
> (`python3 -m unittest discover -s tests`). The tests make no network calls —
> every engine is mocked. A live run against a real source is a manual step,
> not a CI gate; the recorded Verne pair was full-auto and scored post hoc, not
> a gated certification.

## Setup

- **Python ≥ 3.11**
- **opencode** CLI, with the `headless` and `headless-strict` agents — every
  model call goes through it. The agents ship project-locally
  (`.opencode/agents/`), so the pipeline is self-contained; a global install
  under `~/.config/opencode/agent/` is still picked up, and the two can be
  combined freely
- **No `jq`/`timeout` on PATH** — the model-call wrapper parses events in-process and enforces the budget in-process (TERM, then a 15s grace, then KILL), so the pipeline runs on Windows
- An LLM panel reachable via opencode (see [Configuration](#configuration)) —
  producers, judges, critics, utility, shadow, reader, fact-QA — described by a
  roster env file. Health checks every configured engine (a real model call;
  it consumes tokens)
- The tests (below) need none of this — they are fully mocked

```bash
# from the repository root: editable install (dev mode)
pip install -e .
```

This installs the `literary-translation` console script (`literary_translation.cli:main`).
The same commands also work without an install via the equivalent invocation —
`python3 -m literary_translation ...`.

```bash
literary-translation --version   # 1.0.0
literary-translation --help      # the CLI contract + full phase list
```

**Ubuntu / macOS / Windows.** The pipeline shells out only to `opencode` (which
supports Windows) and `git` (best-effort); the model-call budget is enforced
in-process, so no `timeout` or `jq` binary is needed and nothing POSIX-only is
required to run the pipeline. The mocked suite is platform-neutral — CI runs it
on Ubuntu and Windows for Python 3.11–3.13; the tests that exercise a POSIX-only
primitive — a symlink escape test and the live bash `judge-stress.sh` tool —
skip themselves on Windows.

Windows support was earned in CI, not assumed: getting the Windows jobs green
surfaced several host-portability defects, now fixed — stamp keys are
canonicalised for 8.3 vs long paths, the roster stamp is written
newline-untranslated so its bytes match its recorded hash, approval keys use
forward slashes, and subprocess output is decoded as UTF-8 rather than the
console codepage. Those paths are covered by the Windows jobs, so a regression
fails CI rather than a Windows run.

## How to use — via the harness (primary)

**The primary way to use the pipeline: open this repository in OpenCode** —
Desktop or the TUI — and let an agent drive it (or `opencode run` it from the
terminal: the same context, the same skill). The `.opencode/` context loads
with the session: the two runner agents
(`.opencode/agents/headless*.md`), the **`literary-translation` skill**
(`.opencode/skills/literary-translation/SKILL.md`) and the project config
(`.opencode/opencode.jsonc`). The skill is the operating contract the harness
agent loads — it tells the agent what the pipeline is, what it must never do,
what the first commands to run are (`health`, then `prep`), and how the
human-checkpoint discipline works.

A typical session looks like:

```
# in OpenCode Desktop or the TUI, against this repository:
"run the pipeline for texts/<slug>"
```

The agent reads the skill, checks the text exists and the roster is configured,
runs `literary-translation health` (deliberate — it pings every engine and
spends tokens), then drives the phases. Every checkpoint is a human decision:
the agent stops at each one and asks you to review the artefact — it never
approves on its own. Approval goes through the real content-addressed machinery
(`APPROVALS.tsv`), and a file edited after approval lapses the approval.

The desktop app adds no automation to the pipeline — every model call still goes
through the pipeline's own engine choice (`opencode run --agent headless|headless-strict
-m <model>`, per model: the tool-enabled `headless` for the Zen free tier whose agents
reject tool-restriction, the tool-denied `headless-strict` otherwise), via the CLI the
agent drives. The harness gives you an agent session over this
repo; the skill tells that agent how. OpenCode Desktop and the TUI share the
same background service, so a pipeline run started in either takes the same
agents and the same skill.

## How to use — via the CLI (secondary)

The pipeline is also a plain CLI, for scripting and for driving phases
yourself. The full operational order is in
[docs/new-text-runbook.md](docs/new-text-runbook.md); the approach and
phase-by-phase reference is [docs/pipeline-overview.md](docs/pipeline-overview.md).
The short version:

```bash
# 0. Create texts/<slug>/00_source/source.txt and a 00_source/README.md
#    (edition, translator, licence basis, rulings). Optionally audience.md.

# 1. Give the run a roster (texts/<slug>/.env) — see Configuration.

# 2. Pre-flight: ping the panel + verify tooling (costs tokens; run deliberately)
literary-translation health

# 3. Authoring: prep runs digest → glossary → terms → invent → voice →
#    qlist → rulings, pausing at each artefact for approval.
literary-translation <slug> prep
literary-translation <slug> approve 02_brief/brief.md --note "checked: decisions + INFER rows"
literary-translation <slug> prep                          # resumes where it stopped

# 4. Deterministic contradiction check over the approved authoring artefacts
literary-translation <slug> sweep

# 5. Sharpness test on the question set (one first draft + planted faults)
literary-translation <slug> canary <producer>

# 6. Before the expensive half: readiness report (no model calls, no writes)
literary-translation <slug> check

# 7. Production + ranking (the expensive stretch)
literary-translation <slug> produce                       # pass1 + pass2 A/B + baseline
literary-translation <slug> rank                          # gate → factqa-all → pick

# 8. Finalise the winner
literary-translation <slug> idiom-audit <alias>            # calibrated idiomaticity audit (before critique)
literary-translation <slug> critique <alias>
literary-translation <slug> polish <alias>                 # polish + full regression (see --recheck)
literary-translation <slug> publish <alias>               # publication gates; refuses unverified
literary-translation <slug> cost-report                    # per-phase/invocation token + repeat report
```

Every human-gated stage prints the exact command to resume and stops until you
approve it. `prep`, `rank` and `publish` are the choreography wrappers; phases
may also be run individually.

**Polish and verification gates.** `idiom-audit` is a calibrated hard gate:
its findings must be closed by the polish list or an approved pin, and publish
refuses a missing, stale or open audit. `polish` runs the full regression for
the staged `-P` and records a change review of the diff; a change-review FAIL
triggers one automatic `fix-review` repair pass (it receives the approved
polish list and must reword, not revert, a span an approved polish entry
requires gone; a repair that reintroduces such a span is refused and the
pre-repair `-P` restored; staged through the same
edit-guards, then regression and change review re-run; skipped under `--reuse`
and `--recheck`); both repair seams check the repair against the deterministic
binding gates (terms, binding names, pinned inventions) before clearing cached
verdicts — a repair that still leaves a required string missing is rejected,
and one targeted `fix-gate` re-ask states the exact string to include; if the
review still
fails, `polish` itself refuses (exit 1 with the remedy) and the `-P` cannot
publish — fix the flagged spans, then run `polish --recheck`, which verifies
the `-P` as it exists on disk without a fixer call. The bounded
refinement loop (`POLISH_MAX_ROUNDS`, default 1) re-critiques and reworks the
`-P` while findings remain; a rework whose regression is unclean **or** whose
change review FAILs is rolled back to the previous `-P`, so a failed round
cannot become the kept text; a rework that deletes most of the previous text
or copies the source verbatim is refused at staging by the edit-guards; and a
re-critique that repeats an earlier round's finding stops the loop for human
review (further rounds cannot settle what the rework could not). `--reuse` re-stages from cached fixer output;
`--recheck` verifies hand-edits in place. `publish` refreshes the cost report
(`09_final/cost-report.md/.json`) from `RUNLOG.tsv`; `cost-report` writes it
without model calls.

**Or drive it end-to-end.** `run` walks the same chain, auto-approving the human
sign-offs through the real content-addressed machinery (recorded in
`APPROVALS.tsv` with the note `auto (e2e)`, lapsing on edit like any other
approval). The default is full-auto: it also waives the judgment stops — a
contested polish, a pending `09_final/tokens-allow.txt` and shadow dispositions
(KEEP TARGET per disagreement), each noted distinctly — and publishes at the end
through publish's own gates. On an ESCALATE caused by unreliable pairwise judges,
full-auto adopts the decision sheet's advisory gate-health recommendation; other
ESCALATE reasons still stop. With three or more gate-PASS candidates, pairwise
judging probes one pair in both display orders first and stops buying the
remaining slate when the panel's order-consistency is below 50%, so position
noise is not purchased twice.
Deterministic gates are never waived — contradiction checks, calibration,
gate/pick, critique, polish and publish's own gates all run, and any failure
stops the run. A resumed `run` reuses current produce/gate/rank/idiom-audit/
critique/polish evidence instead of re-buying it; canary is skipped once produce
is current, and the reader question/probe caches are keyed to the target and
question set.

Stale evidence gets an explicit remedy, never a waiver: the reader question set
is stamped against the source and brief and redrafted automatically when either
changes (`READ_REGEN=1` forces a fresh draft), while a shadow that is stale or
was drafted under a different model is refused at publish until it is redrafted
with `SHADOW_REGEN=1`. Both knobs buy a fresh draft; neither opens a gate.

```bash
literary-translation <slug> run                # full-auto: publish at the end (judgment stops waived, noted)
literary-translation <slug> run --gated        # keep the approval stops and hand off the publish command
literary-translation --source path/to/text.txt run --no-canary
```

`--source <path>` (alias `--in <path>`) runs straight from a text file: the run
directory is derived as `texts/<stem>/` (the file is copied to
`00_source/source.txt`; the original is never modified), with `--out <dir>` as
the escape hatch for a non-default location. The derived slug is printed in the
`input:` line and the phase banner; the run never repurposes a directory that
already carries pipeline state (refuses with the `--out` / explicit-slug
alternative).

The same flags also work on an existing run tree. `--in <dir>` reads and writes
that directory in place (`--in <dir> <phase>` takes the slug from the directory
name; `--in <dir> <slug> <phase>` overrides it), and `--in <dir> --out <dir2>`
seeds a fresh `<dir2>` from it and writes only there; `<dir2>` must be empty or
already carry pipeline state, otherwise the run refuses to mix the two trees.
`--out <dir> <slug> <phase>` runs the ordinary slug flow with artifacts in
`<dir>` instead of `texts/<slug>/`. `health` is repo-global and refuses all of
these flags.

`run` accepts `--gated` (keeps the approval stops — a contested polish, shadow
dispositions and a pending `09_final/tokens-allow.txt` need a human, and the run
hands off `literary-translation <slug> publish <alias>` instead of running it),
`--no-canary` (skip the sharpness test, for a text already known to be a good
match), `--winner <alias>` (assert the winner when the decision sheet
ESCALATES — see the note in `run`'s own help text; the hint is honoured only
when the alias is a gate-PASS candidate in the sheet, and refused when the
sheet's AUTO-SELECT names a different candidate) and `--no-foreword` (opt out
of the translator's note for this run, even when the brief carries a §10
context note; the flag travels with the hand-off publish command and must be
re-given on any manual publish). `--publish` stays accepted
but is now the default. Outside the `run` wrapper, no approval is ever made on
the user's behalf.

## Configuration

The pipeline runs a **panel of models**, each with a role. The panel is called
the **roster**; it is never implicitly defaulted.

### Roster resolution

First match wins:

| Order | Source | Use |
|---|---|---|
| 1 | `$LT_ENV` | point at any env file by path |
| 2 | `texts/<slug>/.env` | the normal case, pinned per text |
| 3 | `texts/<slug>/roster.env` | legacy per-text file |
| 4 | code defaults | the shipped default panel |

A shell variable always wins over the file. The resolved roster is printed by
every slug-bearing phase (`roster <file>`, or `CODE DEFAULTS (no env file)`), and the
per-phase panel is recorded in `.deps/engines-<phase>.txt`, so the panel that ran is
never implicit. Two example rosters ship in the repo — `.env.opencode-go` (the default, reference panel)
and `.env.commandcode` (the funded gateway) — and the local one
(`.env.local-model`) is opt-in via `LT_SINGLE=1`.

| Role | Configured by | Notes |
|---|---|---|
| Producers | `PRODUCERS` | 1-3 models; draft the candidates (pass1 → pass2 A/B) |
| Judges | `JUDGES` | ≥2 models, never producers; the scoring panel |
| Judge fallback | `JUDGE_FALLBACK_MODEL` | optional independent substitute used only when a judge is refused by the provider (content filter or repeated unexpected end of response) |
| Critics | `CRITICS` | separate family from producers; critique the winner |
| Utility | `UTILITY` | one model; mechanical drafting (digest, brief, glossary, …) |
| Shadow | `SHADOW_MODEL` | one model outside the producer/judge families; independent re-translation |
| Reader | `READ_QM` / `READ_PROBE` | never a producer; reader questions + probe |
| Fact-QA | `FACTQA_MODEL` | separate family; fact-QA answers |
| Fixer | the candidate's producer model | no separate env name; repairs flagged passages |

Family-independence rules (judges never produce, critics never produce, the
shadow never shares a producer or judge family, question-drafting never
produces) are enforced at roster resolution — a conflict is a refusal, before
any model call.

### Source language

The pipeline translates a source language into English. Resolution, first match wins:

1. `--language <code>` (or `--lang`) on the command line,
2. `SOURCE_LANG=<code>` in `texts/<slug>/.env` (or `roster.env` / `LT_ENV`),
3. detection from `00_source/source.txt` (only for long, clear texts),
4. a loud refusal — never a silent French default.

Only `fr` is profiled today. Detection is separate from profiling: it also
recognises `es`, so a Spanish text is detected and **refused** (never mis-labelled
French). Every slug-bearing phase prints the provenance — e.g. `source: French
(pinned)` — so the language that ran is never implicit. See
[docs/pipeline-overview.md](docs/pipeline-overview.md#part-7--the-source-language)
for the full story.

### Polish loop and cost instrumentation

| Knob | Default | Meaning |
|---|---|---|
| `POLISH_MAX_ROUNDS` | `1` | re-critique/rework cycles in `polish`; `2` or more opts into the bounded refinement loop. An invalid value is refused before any model call. |
| `POLISH_MAX_CALLS` | `400` | model-call budget for a `polish` invocation (counted from the phase start in `RUNLOG.tsv`, this invocation's own calls only). Values below 1 are refused. |
| `POLISH_ADVISORY` | `0` | in single-cycle mode, run the advisory re-critique after the cycle (`1` enables; the refinement loop subsumes it). |

`RUNLOG.tsv` keeps its legacy first six columns and appends per-call
instrumentation to new rows: `run=<invocation-id>`, canonical `phase=`,
`purpose=` (`call|retry|repair|polish|rework`), separate token channels
(`in= out= reasoning= cache_read= cache_write=`) and `status=ok|failed`.
Failed calls are logged too, token spend included. `09_final/cost-report.md` / `.json` (written by
`cost-report` and refreshed at publish) summarises tokens by phase and
invocation and lists repeated output paths, exposing resume re-buys. The
pre-registered real-run evidence protocol and the first scored record are in
[docs/real-run-evidence-plan.md](docs/real-run-evidence-plan.md) and
[docs/eval-2026-12-12-verne-opencodego.md](docs/eval-2026-12-12-verne-opencodego.md).

### Single-model mode

`LT_SINGLE=1` is a deliberate one-voice panel (for example
`.env.local-model`) that proves the plumbing end to end: the panel-independence
guards are waived loudly, every phase prints the banner, and **publish is refused
unconditionally**. It is not a certification — nothing the pipeline produces under
single-model mode is a reviewed translation.

`LT_SINGLE_PROFILE` selects how much of the cost-saving work that run does:

| Value | Behaviour |
|---|---|
| `lean` (default under `LT_SINGLE=1`) | `produce` generates no `-Z` baseline (the standalone `baseline` phase still works when asked, and says the file is reference-only), and drops the other savings that cannot change a verdict (missing-ID-only retries, DIFF-only second fact-QA pass). It **refuses** the opt-in savings that can weaken a check: `LT_QA_REASONING_EFFORT` below `medium`, `MUTANTS_MAX` below 4, `RANK_MAX_CALLS` below 400, and `REPAIR_CONTESTED` other than `1`. |
| `full` | Exactly the pre-profile pipeline: every phase, `-Z` baseline included, and the knobs above are allowed. |

The profile is part of the roster stamp (`single_profile=lean` under lean; full
stamps are unchanged), so switching profiles invalidates verdicts computed under
the other one. `lean` is only valid with `LT_SINGLE=1`; an explicit
`LT_SINGLE_PROFILE=lean` without it exits 2 rather than silently doing nothing.
See [docs/pipeline-overview.md](docs/pipeline-overview.md#part-6--two-modes).

## Development

### Tests

```bash
python3 -m unittest discover -s tests            # full suite (fully mocked)
python3 -m unittest discover -s tests -p 'test_scores.py' -v
```

The suite is fully mocked: zero network, zero tokens, zero real engines. It runs
against invented fixtures shipped under `tests/fixtures/` — an original French
source, its annotated and clean translations, its 25 annotated footnotes, and a
small self-consistent licensed-invention corpus — so a clean clone runs the
whole suite without any live `texts/`. Tests that need the live artefacts are
not run; the fixture-driven tests above are the CI gate.

### Layout

```
literary_translation/            the Python package
  cli.py               entry point: <slug> <phase> [args...] (+ call, usage, --help)
  call.py              the model-call wrapper + working-tree guard
  roster.py            role resolution: env files, family independence
  envload.py           env-file loading (LT_ENV > .env > roster.env > defaults)
  languages.py         source-language profiles + the detection heuristic
  deps.py              .deps/*.json dependency stamps
  checks.py            in-process dispatch to the deterministic checks (scores.py)
  approvals.py         content-addressed checkpoint approvals (APPROVALS.tsv)
  runlog.py            RUNLOG.tsv append (legacy columns + instrumentation details) + run summary
  context.py           a resolved Context (src, brief, qfile, roster, t)
  helpers.py           model/judge calls, caches, regression, verdict guards
  scores.py            the deterministic check suite in this repository
  phases/              one module per phase group; registry + run_nested
prompts/               prompt templates (tokenised for the source language;
                       French renders byte-identical to the pre-token files)
.opencode/             the pipeline's OpenCode context: the two runner agents,
                       the literary-translation skill, and a project config
                       (opened by the TUI, `opencode run` and OpenCode Desktop)
bin/                   judge-stress.sh (live stress test), stampcheck.py (byte-identical)
docs/                  runbook, design overview, software-review prompt
texts/                 not shipped (gitignored) — private per-text artefacts; never commit
```

### Compatibility (unchanged)

- **Artefacts**: `RUNLOG.tsv`, `APPROVALS.tsv`, `.deps/*.json`, `_jury/*.md`
  filenames, `-F/-P/-Z` suffixes and `MAPPING.keep-private` — compatible with
  the shell pipeline. `RUNLOG.tsv` keeps its first six columns for legacy
  readers and appends key=value instrumentation to new rows (invocation,
  phase, purpose, token channels, status).
- **Checkpoint approvals**: content-addressed; editing an approved file lapses
  the approval.
- **Dependency stamps**: a stale stamp refuses the phase that reads it (or
  triggers the phase that wrote it, per each phase's rule).
- **Nested phases**: `digest` → `brief`, `canary` → `pass1/pass2/gate/mutate`,
  `rank` → `gate`/`factqa-all`/`pick`, `publish` → `read --gate`;
  `run` → `prep`/`sweep`/`canary`/`produce`/`gate`/`mutate`/`rank`/
  `idiom-audit`/`critique`/`polish`/`foreword`/`shadow`/`publish`.

`scores.py` is part of this repository and not a read-only import: changes to the
deterministic check suite land with their golden tests updated in the same
commit, and are reviewed like any other part of the port.

## Documentation

- [docs/pipeline-overview.md](docs/pipeline-overview.md) — the approach and process,
  the phases, the cast, the verification spine
- [docs/new-text-runbook.md](docs/new-text-runbook.md) — the operational order for a new text
- [docs/software-review-prompt.md](docs/software-review-prompt.md) — the review prompt to hand a
  fresh reviewer
- [docs/real-run-evidence-plan.md](docs/real-run-evidence-plan.md) — pre-registered rubric and decision rules for real-text evidence runs
- [docs/eval-2026-12-12-verne-opencodego.md](docs/eval-2026-12-12-verne-opencodego.md) — the first scored real A/B run (Verne, opencode-go)
- [docs/quality-improvements-plan.md](docs/quality-improvements-plan.md) — quality levers and their status

## Status

Only `fr` is profiled; detection recognises `fr` and `es` (Spanish refused
honestly). The pipeline is the active implementation — the shell pipeline it
replaced is retired and untouched.

Not shipped: `MAPPING.keep-private`, `.env.local` and any live `texts/`
artefacts. The test suite runs entirely on the fixtures it ships — invented
French prose, translations, annotations and a small licensed-invention corpus
under `tests/fixtures/` — so a public clone needs nothing but the repository.
One fixture is built on a public-domain 206-word Maupassant excerpt (see
License).

## License

[MIT](LICENSE). The licence covers the whole repository: the Python package,
the prompts under `prompts/`, the test suite, the invented fixtures under
`tests/fixtures/`, the documentation and the bin/ helpers — the same terms
apply to every file. All upstream sources are used without redistribution: no
live `texts/` artefacts are shipped, and the only bundled source is the
public-domain 206-word excerpt from Maupassant's *Le Papa de Simon* (1879).
