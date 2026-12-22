# Starting a new text

Written 2026-11-17, after the first real run of the authoring half. This is the
operational order. The method behind it is README "The loop, end to end"; the
phase reference is the CLI with no arguments (`literary-translation`).

**One command instead of the whole order.** `literary-translation <slug> run`
walks the same chain — prep → sweep → canary → produce → gate/mutate → rank →
idiom-audit → critique → polish, then shadow → publish — auto-approving each
human sign-off through the real approval machinery (recorded in `APPROVALS.tsv`
with the note `auto (e2e)`, lapsing on edit) while every deterministic gate still
runs. The default is full-auto: it publishes at the end and waives the judgment
stops (a contested polish and a pending `tokens-allow.txt`, each noted
distinctly); `--gated` restores the approval stops and hands off the publish
command. `--winner <alias>` asserts the winner when the
decision sheet ESCALATES (honoured only for a gate-PASS candidate). It is not a
substitute for reviewing the artefacts — it is the same chain with the
checkpoints machine-waived, so read the run summary and the artefacts before
publishing. `literary-translation --source path/to/text.txt <phase>` runs any
phase straight from a text file: the run directory is derived as `texts/<stem>/`
(or `--out <dir>`), the file is copied to `00_source/source.txt`, and the run
refuses a directory that already carries pipeline state.

## 0. Before the text exists

- **Slug**: `texts/<author>-<title>-v1/`, plain directory name. A `v1` is a new
  text or a fresh attempt; a correction of a delivered text is seeded, not
  translated again (see "A seeded text beats a fresh polish" in the README).
- **Source**: `00_source/source.txt`, plus a `00_source/README.md` naming the
  edition, the translator of the French if there is one, and the licence basis
  (public domain, permission, or the holder's terms). The pipeline never fetches
  the source, and a text whose licence is unclear is not started.
- **Rulings**: if anyone has ruled on this text, record them in
  `00_source/README.md` for the audit trail, then check them into the brief at
  its gate. The brief model reads only the source and the two digests, so a
  ruling that is not written into the brief as an `[Rn]` decision is not
  inherited. `prep` never redrafts an existing brief: edit it, then re-run
  `prep`. Never run the `brief` phase to "refresh" an edited brief; it
  redrafts over the edit, and `prep` refuses to skip a brief that fails
  `check-brief`.
- **Audience** (optional): `00_source/audience.md`. When present, it is attached
  to the brief call and the brief must carry a numbered `Audience:` decision.
  `brief`, `prep` and `sweep` refuse a brief that ignores it. Keep the note to
  the target reader and the consequences, not a plot summary, and do not name
  the author or title: the brief model stays blind to them.

  ```markdown
  # Audience

  Contemporary readers of classical literature and scholars who know the period.
  They want a readable narrative, not an academic edition: no footnotes, no fake
  archaism, no modernisation of period terms, and keep the narrator's period voice.
  ```

```bash
mkdir -p texts/<slug>/00_source
cp /path/to/source.txt texts/<slug>/00_source/source.txt
$EDITOR texts/<slug>/00_source/README.md   # edition, translator, licence, rulings
```

### Choosing the source language

The pipeline translates a source language into English; the source language is
resolved once per run, by the same kind of explicit-or-detected rule the roster
uses:

| Order | Source | Example |
|---|---|---|
| 1 | `--language <code>` / `--lang <code>` flag | `literary-translation <slug> check --language fr` |
| 2 | `SOURCE_LANG=<code>` in `texts/<slug>/.env` (or `roster.env`) | `SOURCE_LANG=fr` in the text's .env |
| 3 | detected from `00_source/source.txt` | the default path, for long, clear texts |

Detection is a heuristic, not a guarantee. A text too short (under ~80
words), unreadable, or ambiguous is **refused** — the run never silently
defaults to French, and the refusal names the two escapes. (A missing source
file is not refused here — that is the phase's own error to report.) Detection is done
on the whole source file; a leading ALL-CAPS title line is excluded so an
English title cannot drag the guess.

Every slug-bearing phase prints the resolved source and its provenance before
the work starts:

```
source: French (pinned)
source: French (detected)
```

* **pinned** — the flag or the .env decided it
* **detected** — the heuristic decided it
* no line at all — nothing to report (e.g. the repo-global health phase)

Only `fr` (French, the default) is profiled today. Detection is a
separate registry (`DETECTION` in `literary_translation/languages.py`) and
recognises both `fr` and `es`: a Spanish text is detected as Spanish and
refused — never mis-labelled as French — with a message naming what is
missing ("no profile for it yet"). Recognised-but-unprofiled language never
runs; adding a language means one `DETECTION` signal table (so the detector
identifies it) plus one `PROFILES` entry (display name, pronoun pair, article
regex, stop-word set) and a test set. Detectors are deliberately independent of profiles, so a
language can be detected before it is profiled. A text that is too short,
unreadable or ambiguous is still refused with the pin escapes; a language
that is detected but unprofiled is refused with the honest missing-profile
message. French renders byte-for-byte as before (pinned by
`tests/test_languages.py`); the deterministic checks read the same profile
via `checks.set_profile()`.

## 1. Roster for the run: an env file, never a shell export


Every run is configured by **one env file**. Copy a scenario file from the repo
root into the text and edit only what this text needs:

```bash
cp .env.opencode-go texts/<slug>/.env
$EDITOR texts/<slug>/.env
```

The pipeline reads it itself, before it parses the roles, so the panel in the
file is the panel that runs. Resolution order, first match wins:

| Order | File | Use |
|---|---|---|
| 1 | `$LT_ENV` | point at any env file by path (missing file = error) |
| 2 | `texts/<slug>/.env` | the normal case, pinned per text |
| 3 | `texts/<slug>/roster.env` | legacy name, still read |
| 4 | code defaults | no env file at all |

An explicit environment variable still beats the file, so a one-off override
needs no edit. Do not export a roster in your shell: that is how the 2026-12-01 run
calibrated and gated on MiniMax/glm/qwen while the runbook said
glm/qwen/grok with a Gemini shadow. Each phase now prints the roster it resolved:

```
prep: judges glm_5_3_flash qwen3_8_flash grok_4_7 | critic ... | shadow ...
```

**Available scenarios**

| File | When |
|---|---|
| `.env.opencode-go` | the default panel: one producer, three judge families, a shadow outside both |
| `.env.commandcode` | the funded-gateway panel: one producer, three judge families, one critic, a shadow outside both |
| `.env.local-model` | one local model, for plumbing smoke tests only; it cannot supply an independent panel |

There is **no alias table**: a role entry is a model id
(`provider/family/model`) or an explicit `label=model` binding, and a bare name
is refused rather than guessed. The old table mapped `fable` to `grok-4.5`,
`mimo` to `glm`, `gem` to Qwen and `qwen` to a local model, so a roster could
read as one panel and bill another.

The cast convention, unchanged: one producer (two samples A/B), three judges
from three families, one critic (from the judge panel by default; a roster may
place it outside, and `.env.opencode-go` does), a shadow outside both the
producer and judge families, and fact-QA outside the producer family. The
pipeline refuses a shadow or a fact-QA model that shares a family it must not.
An optional `JUDGE_FALLBACK_MODEL` (a distinct family from producer, judges,
shadow and critic) answers a judge call once if the provider refuses the
configured judge — content filter (exit 76) or a repeated unexpected end of
response (exit 77, where the budget loop also cuts opencode's in-session retry
loop short); without one the phase stops with that distinct code and a clear
message (never retried, never treated as a translation verdict).

`.env.opencode-go` is the default panel, one model id per role. The judges are
glm, Qwen and `gemini-4-argon` — the panel that published the Verne translation
on 2026-12-08 — with `grok-4.7` as the critic outside that panel. Argon was
refused with `MODEL_NOT_IN_PLAN` on 2026-12-01 and unavailable on either tier on
2026-12-06, which is why `grok-4.7` held the third judge slot until 2026-12-14;
it answers again, verified with a live call. The shadow is
`opencode-go/minimax-m3` — a family outside the whole panel. If the panel on this
gateway refuses one of the listed models (a plan limit, a missing credit line,
an unavailable id), pick the closest different family for that slot — never
repeat a judge's family in the shadow. The artefact name comes from the id, so a text run on this block has
filenames that name the model, not the role. Do not mix blocks within a run: the
name is part of every artefact name and stamp, so a switch mid-run reads as
changed models and invalidates the cached verdicts.

`JUDGES` must be three distinct families (calibration certifies exactly the panel
it is given, so a changed panel means a stale calibration). Fact-QA and the
reader probe default to a judge, never to a producer.

## 2. Pre-flight

```bash
literary-translation health
```

It checks the tools, the runner agents, that all 31 prompt files exist, pings
every engine in the roster and runs the judge-format probe. A dead model or a
prompt file that a phase names but nobody wrote fails here, not mid-run. Expect
about a minute and a handful of pings.

If the panel is new, run the role-shift stress test before the first text:

```bash
bash bin/judge-stress.sh $JUDGES   # POSIX-only (bash); skipped on Windows
```

It sends one French cleft and two English renditions to each judge. Every judge
must pass the faithful target and fail the one that swaps the young woman and
the old man. A judge that passes the swap cannot see role inversion, which is a
fidelity failure the general who-does-what question missed on 2026-12-01. The
narrow cleft question is now in `judge-core.md`; this test proves the panel
actually applies it.

## 3. Authoring: `prep`, one checkpoint at a time

```bash
literary-translation <slug> prep
```

`prep` runs digest -> crosscheck -> brief -> glossary -> terms -> inventions ->
voice -> qlist -> rulings, and stops at the first artefact that needs a person.
Approve with:

```bash
literary-translation <slug> approve <relpath> --note "what you checked"
literary-translation <slug> prep        # resumes where it stopped
```

What each gate is for, and what to look at:

| Gate | Good looks like |
|---|---|
| `02_brief/brief.md` | 20-35 numbered `[Rn]` decisions, one per contested choice; every reader-bridge MARK row carries `INFER: what the reader must still understand`; licensed departures tabled with a why, or "Licensed inventions: none"; the `## Idiom decisions` table carries one PIN/FREE/LICENSE row per Appendix C row of every digest (a missing decision fails `check-brief --idiom-inventory`) |
| `03_glossary/binding.md` | 10-20 binding items, each traceable to a ruling; the "not binding" tail leaves ordinary words alone |
| `06_qa/terms.txt` | one term per line, exactly the spellings the binding pins; no line that a faithful candidate could not contain |
| `03_glossary/inventions.md` (only if the brief invents names) | one row per item, sound and joke both accounted for; `inventions-check` decides publishability |
| `03_glossary/voice-card.md` | one rule per voice ruling, no rule the brief does not carry |
| `06_qa/questions-quality.md` | every `[Rn]` cited by a gate question ending `(R<n>)`, or explicitly `waived:` in the brief; no question demanding a homophone the inventions table marks free |

`prep` ends with `rulings`, which writes a question for any ruling no question
cites. Re-run `prep` after that and approve the changed question list.

**If you add or change a ruling in the brief**, nothing downstream regenerates
itself: `prep` skips a file that already exists. Re-run the phase that owns the
affected artefact and re-approve it:

| Changed in the brief | Re-run | Then approve |
|---|---|---|
| a voice rule (register, tense, rhythm) | `literary-translation <slug> voice` | `03_glossary/voice-card.md` |
| a pinned rendering or a binding term | `literary-translation <slug> terms`, and `glossary` if the list itself changed | `06_qa/terms.txt`, `03_glossary/binding.md` |
| a decision no question tests | `literary-translation <slug> qlist`, then `prep` (for `rulings`) | `06_qa/questions-quality.md` |

`sweep` names whatever went stale, so running it after the edit is the reliable
way to find out rather than guessing from this table.

## 4. `sweep`

```bash
literary-translation <slug> sweep
```

Deterministic, no model calls: brief numbered, questions well-formed, every
ruling cited, voice card fresh against the brief, inventions publishable, names
not contradicting the questions. Exit 2 means a real contradiction; fix the
artefact and re-approve, do not edit a verdict file.

## 5. `canary`

```bash
literary-translation <slug> canary deepseek_v4_1_flash
```

The engine name is the producer slot name, not the model id: with the block above
it is `deepseek_v4_1_flash`, as the usage line reports it.

One producer, one first draft, one gate pass. A blanket failure means the
question set is impossible; a clean draft means nothing either way, so the phase
plants 4 faults (`MUTANTS_MAX`) and requires calibration to catch all of them and
pass the parent. Measured on the 206-word shakedown: 59 calls and 70 minutes with
8 faults, so expect about half that at 4, and 2-3 hours for a 1,000-word text
because the coverage judge runs per sentence.

A bad calibration is a stop, not a warning. Fix the questions or the binding, then
re-run; `rank` refuses a run whose calibration did not pass.

**Choose the panel by measurement, not reputation.** Three panels failed on the
same 1,000-word text before one worked, and each failure was visible in the log:

| model | failure | measured |
|---|---|---|
| grok-4.7 | cannot finish a 19-question judgment in 600s | 2 attempts, 0 verdicts, 20 minutes |
| MiniMax-M3 | emits 17-18 of 19 verdict lines | 3 attempts, then the phase aborted |
| Gemini 4 Argon | none | 19/19 lines in 10s, planted fault caught |

Before a first run, time one `judge-fidelity` call per candidate judge against a
mutant. Ten seconds is the bar; a model that needs minutes will not survive a
27-call calibration, however good its judgments are.

```bash
T=texts/<slug>
time LT_TIMEOUT=1800 literary-translation call <model> judge-fidelity /tmp/out.md \
  $T/00_source/source.txt $T/06_qa/mutants/m8.md \
  $T/06_qa/questions-quality.md $T/02_brief/brief.md $T/03_glossary/binding.md
grep -cE '^Q[0-9]+[[:space:]]*\|[[:space:]]*(Yes|No|Maybe)' /tmp/out.md   # want the QG count
```

A heavy model belongs in `CRITICS`, one call per phase. If it must judge, name it
in `LT_TIMEOUT_JUDGE_HEAVY`; `literary-translation call` gives it `LT_TIMEOUT_JUDGE_HEAVY_S`
(default 1500s) instead of the `LT_TIMEOUT_JUDGE` default (900s, was 600). The
budget is applied by the runner to every phase, so a one-shot phase (critique,
shadow, foreword) gets the same rule as a judgment; a call that hits its budget
fails once instead of being retried at the same ceiling.

**Calibrate on a candidate the gate has already cleared.** `mutate` does not
choose its parent; you do. Passing it "the first candidate on disk" cost a full
mutant set on this run: the parent carried a real Q8 defect (`stridente` rendered
as "taut"), so calibration failed, correctly, after 27 verdicts. Use a candidate
with gate status PASS, or CONTESTED with a repair (`-F`). If every candidate has a
real defect, repair it, gate the repair, and use that.

**A malformed judge abstains, it does not abort the phase.** With three judges,
a judge that cannot emit the full verdict set after three attempts writes a
recorded abstention and leaves the other two to decide. That lowers sensitivity
but cannot manufacture a pass: a fault still needs an explicit majority of No.
Two of three abstaining returns CONTESTED, never PASS.


## 6. The produce half

```bash
literary-translation <slug> produce          # pass1 + pass2 A/B per producer + baseline
literary-translation <slug> rank             # gate (auto-fix) -> factqa -> pick
literary-translation <slug> idiom-audit <alias>   # calibrated idiomaticity audit (runs before critique)
literary-translation <slug> critique <alias>
literary-translation <slug> polish <alias>
literary-translation <slug> publish <alias>
```

### The idiom audit is a gate, not a preference

`idiom-audit` runs on the winner before `critique`. It is calibrated: each
independent judge (panel models, never the critic; at least two are required) is
first shown two fixtures with planted faults, and must find them without inventing
findings. A judge that cannot demonstrate that is not trusted with the real text
and is dropped from the audit; if too few survive, the phase refuses rather than
publishing an uncalibrated opinion.

The surviving judges then read the candidate for stiff or calque English, and
their findings are unioned into `07_fixes/idiom/audit.md` with the calibration
record in its header. `critique` must turn every finding into a numbered polish
entry tagged with its audit id (`[audit: IDIOMnn]`), and `publish` refuses while
any finding is OPEN, the audit is missing or stale, or the calibration record is
absent. There is no hand-edit path: a real finding is fixed by reopening the
critique → polish cycle (a `v1.1`), never by editing the prose.

A clean audit says `NO-ISSUES`, and a judge that finds nothing must say exactly
that; an empty output is treated as a truncated judge and refused. Calibration
answers that arrive empty are also refused, so a silent model can never look like
a pass.

### Before `rank`: verify, do not hope

`rank` is the expensive stretch (factqa over every candidate, then the gate). A
refusal halfway through wastes the calls already spent, and the usual cause is a
stamp that no longer matches its inputs. `check` is that verification, compiled
into one command — it never runs a model call and never writes to the text
directory:

```bash
literary-translation <slug> check
```

It reports, in order: static setup (tools, runner agents, prompt files), every
approval in APPROVALS.tsv still matching its file (last row wins, same rule as
the pipeline), every `.deps/*.json` stamp still matching its inputs, the
`rulings-check` coverage check verbatim, the gate and calibration evidence, and
the state-driven next step. Exit 1 with `check: FAIL` if anything fails; exit 0
with `check: OK` otherwise. A clean run means `rank` starts on evidence that is
current — the three checks that used to live in copy-paste shell are all part of
the report now.

`gate`, `calib`, `align` and `factqa` gate `rank`, so a stale one of those is a
stop. `qlist.json` is advisory: it records the suggestion run, and
`gate`/`calib` re-stamp the question file itself, so a stale `qlist` only says
the suggestions predate the last rulings refresh. Do not "fix" a stamp with
`dep-write`; either the input changed (re-run the phase) or the stamp
over-records a file the phase regenerates (fix the stamp then).

Then read the roster the phase will *actually* use, not the one you meant to
set. Every phase prints `roster <file>` (or `CODE DEFAULTS`) as its first line,
and the per-phase panels are recorded in `.deps/engines-<phase>.txt`. If that
panel is not the pinned one, stop: verdicts already banked were judged by a
different jury, and the gate will either re-judge them (spending calls you
thought were saved) or reuse them under the wrong names.

`gate` repairs before `pick` ranks. Its flag list carries the same hard checks
`pick` applies (judge votes, coverage, missing binding terms and names), stages
`<alias>-F`, and records the list's sha in `07_fixes/_hot/<alias>.fixed.sha` and
the staged text's sha in `<alias>.fixed-text.sha`. An existing `-F` is reused
only while the pins, the list sha and the text sha still match; otherwise it is
rebuilt and re-judged in the same run. A contested repair (rank's `fix-gate`)
rewrites an existing `-F`: it refreshes both records and drops the previous
generation's gate, align and fact-QA verdicts, so the next gate judges the new
prose rather than re-adopting a Yes about the old text. The first `rank` after a check or a
pinned artefact changes can therefore spend extra fixer calls, and that is the
intended fail-closed behaviour: a repair built from an older list describes a
text that is no longer the one `pick` will test.

`mutate`/`calib` on the final candidate is optional when the canary calibration
still matches the current questions; the canary's line says when to re-derive.
`publish` re-runs the regression and the four publication gates (protected-token
diff, reader probe with `--gate`, shadow consensus, idiom gate). A refusal leaves
the previous target in place.

One `publish` quirk worth knowing: `publish` checks the polish stamp twice — once
before the fact-QA regression and once after the regression's adjudication writes
its questions. If the second check fails, the refusal means the regression wrote a
file the stamp recorded (a new fact-QA adjudication question or verdict). Re-running
`polish` re-stamps the same mechanism, so a "just re-run polish" instruction will
refuse again; either a genuinely stable content is publishable, or the polished
text changed in a way the stamp cannot represent — fix the root cause instead of
re-stamping.

### Re-verifying a hand-edited -P: `polish --recheck`

When the change review FAILs, a normal `polish` first spends one automatic
`fix-review` repair pass on the flagged spans (staged through the same
edit-guards, then regression + review re-run). The repair sees the approved
polish list and must not undo an approved fix: a repair that restores a span an
approved polish entry requires gone is refused and the pre-repair `-P` kept.
Both polish repair seams check the repaired text against the deterministic
binding gates (terms, binding names, pinned inventions) before clearing cached
verdicts; a repair that still leaves a required string missing is rejected and
gets one targeted `fix-gate` re-ask naming the exact string.
If the review still FAILs,
the refusal stands and the operator remedies it by hand or by dropping the
offending entry; `--reuse` and `--recheck` never make that extra call.

The polish regression can fail on a hand-fixed candidate (a one-word correction the
operator made in a flagged passage, a meta-commentary line dropped from the staged
output). The staged `05_pass2/<alias>-P.md` is then edited **by hand**, which
deliberately invalidates the polish stamp. The honest fix is:

```bash
literary-translation <slug> polish <alias> --recheck
```

`--recheck` **never** makes a fixer call, **never** re-stages the -P (hand-edits
are exactly what it verifies), **re-binds the stamp** to the edited file, and
regenerates the report with any operator-written sections (`## hand-edits`,
`## final verification`) carried forward verbatim. `polish --reuse` is the opposite
tool: it reuses the cached fixer output and re-stages the -P from it — a deliberate
overwrite, which prints a loud warning when the existing -P carries hand-edits. If
the -P should be verified as-is, `--recheck` is the answer, never `--reuse`.

## 7. House rules that are not obvious from the commands

- **Do not commit while a phase is running.** `literary-translation call` snapshots the working tree
  around every model call; a commit mid-call makes the guard report a change the
  model did not make. The guard now says when nothing is attributable, but the
  clean way is to hold commits until a phase returns.
- **Approvals are hash-bound.** Editing an approved artefact invalidates its
  approval; re-approve it, or use `restamp <glossary|terms>` only for a
  deliberately edited artefact that has been re-read.
- **Never edit an artefact to make a check pass.** If `check-brief`,
  `rulings-check` or `sweep` refuses, one of the two is wrong. The fixture in
  `tests/fixtures/maupassant-206/` exists to keep that distinction honest.
- **Archived texts are not retroactively checked.** A text shipped before a rule
  existed is the record of what the machine could do then; `sweep` says so when
  `09_final/target.md` exists.
- **`check` before a long run**, `doctor` for the deep stamp listing, `review` at
  any time: all read-only; `check` is the before-rank gate in one command. `review
  --next` additionally prints the state-driven "what to run next" suggestion at
  the end of the report.
- **Keep numbered rulings and bridge-table rows consistent.** The same kept word
  can appear in both, and each feeds a different screen family (waiver vs
  deferral): when they state opposite gloss policies the row is silently
  reclassified downstream. Reconcile the brief before revising a published
  text.

## 8. What a run actually costs

All figures are calls, not dollars; on the opencode-go block the marginal cost is
zero and the RUNLOG records the list price for the audit. The numbers below are
measured, not estimated:

| Run | Calls |
|---|---|
| 206-word text, full run (public-domain fixture) | 187 |
| ~1,000-word text, full run | 444 |
| the same text after ruling changes | 664 |
| seeded correction, no translation | 138 |
| authoring half only, 206 words (prep + sweep + canary) | 76 |

On the 206-word shakedown the split was 8 calls for `prep`, 59 for `canary` at 8
faults, and the rest in the produce and rank half. Rank is the bulk of every full
run: it pays for fact-QA, the gate, alignment coverage and adjudication. The run
summary prints `budget N calls vs ~M expected` for every phase, and warns above
2.5x with the three causes seen so far: retries, stale stamps, re-judging.

Single-model plumbing runs (`LT_SINGLE=1`) default to `LT_SINGLE_PROFILE=lean`,
which removes work no decision can consume: `produce` generates no `-Z` baseline,
the gate/fact-QA/alignment passes skip an existing one, an incomplete sheet is
re-asked only for its missing IDs, and the second fact-QA comparison covers only
the DIFF lines. Lean refuses the knobs that shrink evidence (`LT_QA_REASONING_EFFORT`
below `medium`, `MUTANTS_MAX` below 4, `RANK_MAX_CALLS` below 400,
`REPAIR_CONTESTED` other than `1`); `LT_SINGLE_PROFILE=full` restores the full
pipeline when a comparison demands it.
