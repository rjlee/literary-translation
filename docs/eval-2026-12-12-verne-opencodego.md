# Eval record — 2026-12-12, Verne (opencode-go pair)

First measurement under `docs/real-run-evidence-plan.md`. The rubric and
decision rules are registered in that plan (committed 2026-12-09, commit
`e98ff49`); this record fixes the per-run parameters **before** any output was
scored, then carries the scores.

## Run parameters (registered before scoring)

| | Variant A | Variant B |
|---|---|---|
| Slug | `verne-michel-strogoff-opencodego-v1` | `verne-michel-strogoff-opencodego-v1-loop2` |
| Kind | fresh run | fresh run |
| Knob | defaults (single-cycle polish) | `POLISH_MAX_ROUNDS=2` |
| Roster | `.env.opencode-go` | `.env.opencode-go` |
| Mode | `run` full-auto | `run` full-auto |

- **Source**: Jules Verne, *Michel Strogoff*, chapter V of Part II, first three
  pages (1,100 words). Public domain (Verne, 1876). Byte-identical to the
  frozen Verne sources (md5 `485ca8ae26d978acdd6d19a75f3e56c7`); the frozen
  targets were not modified.
- **Panel**: producer `opencode-go/deepseek-v4.1-flash` (DeepSeek V4.1 Flash
  1017); judges GLM 5.3 Flash, Qwen3.8 Flash, Gemini 4 Argon; critic Grok
  4.7; fact-QA Qwen3.8 Flash; shadow MiniMax M3. Both runs used
  `.env.opencode-go`; B alone adds `POLISH_MAX_ROUNDS=2`.
- **Caveat, stated up front**: the pair ran `run` full-auto, so the judgment
  stops (contested polish, pending `tokens-allow.txt`) were machine-waived
  and the run published unattended. The evidence plan recommends gated
  approvals; that preference was not followed here (user decision). Scores
  below are therefore post-hoc human review of an unattended run, not a
  gated certification.
- **Second deviation, recorded at registration**: the evidence plan argues the
  first real run should use a text other than the frozen Verne pair, to keep
  the frozen comparison clean. The user asked for Verne here (as a new,
  independent version of the same excerpt), so this run does not exercise the
  "different text" axis. The frozen sources and targets were not modified, and
  both variants start from the identical source bytes, so the A/B comparison
  itself is unaffected.

## Evidence artefacts (where each score comes from)

| Score | Artefact the pipeline writes |
|---|---|
| 1 Voice | `03_glossary/voice-card.md` (rules) vs `09_final/target.md` |
| 2 Term consistency | `05_pass2/decision-sheet.md` term table; `05_pass2/_jury/summary.json` for agreement |
| 3 Idiomaticity | `07_fixes/idiom/audit.md` findings plus the final text |
| 4 Fidelity | the ten sampled spans, source vs `09_final/target.md` |
| 5 Blind preference | the two `09_final/target.md` files, labelled by the sha256 rule above |

The panel that produced and judged the run is recorded per phase in
`RUNLOG.tsv` and printed as `roster <file>` at each phase start; it is quoted
below once both runs finish.

## Span sampling (fixed rule, no discretion)

The source has 30 paragraphs. Ten spans are sampled as: every 3rd paragraph
starting at the first prose paragraph — i.e. 1-based paragraphs 3, 6, 9, 12,
15, 18, 21, 24, 27, 30. No span may be swapped after seeing the output.

## Blind preference (dimension 5)

The two `09_final/target.md` files are labelled by a fixed rule: sort the two
files by `sha256` of their bytes; the lexicographically smaller digest is
**Text 1**, the other **Text 2**. The mapping is recorded only after both
scores are entered.

## Rubric (0 = absent or wrong, 1 = partial, 2 = honoured)

| # | Dimension | Scored against | A | B |
|---|---|---|---|---|
| 1 | Voice / register | `03_glossary/voice-card.md` rules, per rule | | |
| 2 | Term consistency | decision-sheet term table, human adjudication of each flag | | |
| 3 | Idiomaticity | `07_fixes/idiom/audit.md` findings, addressed + good | | |
| 4 | Fidelity | 10 fixed spans, meaning preserved / nothing added or dropped | | |
| 5 | Blind preference | Text 1 vs Text 2 preference (no knob shown) | | |

Free-text notes per item go in the section below the table.

## Execution constraints (recorded 2026-12-12)

The first attempt stopped, not on a gate but on an environmental limit: the
OpenCode Go five-hour window was exhausted mid-`align` (HTTP 402, "limit is
used up"). The judge call then retried against the exhausted quota for 30
minutes before failing, and the run stopped with `the gate could not judge`.

- Measured: ~55 model calls exhausted one five-hour window. The subscription
  itself is healthy (5-hour window at 100% after the rollover, week 60%, month
  80%) - the constraint is how many calls one window buys, at this producer's
  token size.
- Root cause of the size: the producer's long calls (a 1,100-word digest ran
  ~9 minutes with `LT_TIMEOUT=1800`; the 600 s default killed it mid-call).
- Decision (user, 2026-12-12): continue across windows rather than shrink the
  text or move the producer off DeepSeek. The supervisor
  (`/tmp/opencode/lt-supervise.sh`, repo-external) restarts the run when it dies
  on quota, waits for the five-hour reset (HH:24:47 UTC), and **stops on any
  non-quota failure** - a refusal is never retried as if it were transient.
- Consequence for the record: the pair spans several windows, so wall-clock
  time is not a measurement here. Call counts and phases come from `RUNLOG.tsv`,
  which is the honest unit.
- Also recorded: the supervisor kill after a quota hit loses the call in flight
  (the verdict is written only on success), so a window boundary can cost one
  call of progress. No artefact is left half-written.

## Interim findings (recorded 2026-12-14, before any score)

These are observations from the run, not scores. The Scores section stays empty
until both variants produce a publishable pair.

### 1. The binding limit is the month, not the five-hour window

The 2026-12-12 note above assumed a five-hour window was the constraint. It is
not, on this subscription:

| window | 2026-12-14 07:27 | 2026-12-14 13:33 |
|---|---|---|
| five-hour | 91% left | 84% left |
| week | 57% left | 14% left |
| month | 29% left | 7% left |

Hours are not the unit; calls are. From a full five-hour window the run got 37
calls on 2026-12-12 and 34 on 2026-12-14, but the week and the month drain with
them, and the month has dropped 22 points in six hours of this work. At 7% left,
a second full variant (the plan's B) is not affordable this month without
changing something.

### 2. A quota refusal used to be invisible (fixed)

The 402 answer from the provider is held by the engine with its own retry hours
later, so the pipeline saw silence: the phase spent its whole budget, `run`
blamed the phase, and three supervised attempts were spent waiting on the wrong
reset. Fixed in this run: the budget loop watches the engine's event stream and
exits 75 at once, `model_call`/`judge_call` do not re-buy a refused call, and
`run` says the quota is exhausted rather than blaming calibration. Also fixed:
`produce` and `mutate` now resume instead of re-sampling (a restart was
re-buying candidates and mutants and invalidating the verdicts bought for them),
and a re-sample clears the calibration it supersedes.

### 3. Calibration failed twice, on two independent mutant samples

The panel is `glm_5_3_flash`, `qwen3_8_flash`, `grok_4_7`; a mutant counts as
caught at a 2/3 majority on its pinned question, or by coverage, or by names.
`calib` requires **every** mutant caught.

| sample | drawn | caught by gate | missed | class of the miss | coverage |
|---|---|---|---|---|---|
| 1 | 2026-12-12 21:59 | 7/8 | m3 (0/3) | impersonal `on eût dit` → "I would have said" | asked, caught 0 |
| 2 | 2026-12-14 07:35 | 7/8 | m8 (1/3, grok only) | dropped the brief-pinned appositive "— her finger-cymbals" | asked, caught 0 |

Two things are worth separating:

- The first-person shift was caught 2/3 in sample 2 (`m3: FAIL fails=[4]
  flagged-by=grok,qwen`), so sample 1's 0/3 was borderline judgement, not a
  systematic blindness to that class.
- The dropped appositive was seen by one judge in three and by none of the
  coverage pass. A single-clause omission of a brief-pinned help-in is exactly
  the fault class the panel is supposed to catch.

In both samples the coverage pass was asked (it is not skipped for a mutant the
gate missed) and caught nothing, so the miss is a judgement result, not an
unasked question.

### 4. What the refusal means

`calib` refused, twice, and `rank` refuses a run whose calibration did not pass.
That is the pipeline working as designed: it is telling us the panel cannot
certify this text at this length today. No gate was bypassed, no verdict was
hand-written, and the failing mutants remain on disk with their KEY rows.

Cost so far: **189 calls** - `judge-fidelity` 98, `align` 57, `fix-gate` 8,
`mutate` 3, producers 10, authoring 13. The align count is high because a
`fix-gate` rebuild of `-A-F` and `-B-F` correctly forced both candidates'
coverage to be re-judged; that is the price of not reusing stale evidence.

### 5. Why the earlier Verne runs appear to have succeeded

The three runs inside this repo were single-model runs, and calibration is waived
in single-model mode. (The Verne translation that *did* publish came from the
older bash pipeline - see 6.)

| run | date | roster | calibration verdicts | `09_final/target.md` |
|---|---|---|---|---|
| `verne-michel-strogoff-v2` | Dec 3 | one local llama for every role | none | **no** - publish refused |
| `verne-michel-strogoff-local-v1` | Dec 6 | one local llama | none | **no** |
| `verne-michel-strogoff-oneshot-v1` | Dec 7 | one local llama | 9, one voice, `[SINGLE MODE]` | **no** |
| `verne-michel-strogoff-opencodego-v1` | Dec 12-14 | DeepSeek producer, 3-judge panel | 27, three voices | not yet |

In single-model mode `calib` prints "not a certification (single-model mode) -
mechanical check only" and returns 0 **before** `checks.run_scores`
(`produce.py:285-289`, `:372-375`); publish then refuses a single-voice
translation, which is why none of them has a target. So the earlier runs did not
pass a gate this one failed - they never took it.

Worth recording, because it inverts the expected ranking: the oneshot run planted
the **same two fault classes** this run's panel missed, and its one local model
answered both correctly (for example `m3--local_model.md` says `Q04|No|"I should also add to
these the chords…" - impersonal shifted to first person`, and it cites the pinned
help-in wording under `Q09|Yes`. A single small local model was sharper on
these classes than the three hosted judges were, at least on that sample.

### 6. The Verne translation that *was* published (bash pipeline, 2026-12-08)

There is one, in `~/code/translation-challenge/texts/verne-michel-strogoff-v1/`
(59 lines, published 2026-12-08T11:36:48Z with polish, foreword, reader probe and
shadow consensus). Its roster and its cost are the whole story:

| | published run (08 Dec) | this run (12-14 Dec) |
|---|---|---|
| producer | `deepseek-v4.1-flash` | `deepseek-v4.1-flash` (same) |
| judges | glm-5.3-flash, Qwen3.8-Flash, **gemini-4-argon** | glm-5.3-flash, qwen3.8-flash, **grok-4.7** |
| critic / factqa | xai/grok-4.7, MiniMax-M3 | grok-4.7 / qwen3.8-flash |
| billing | per call (commandcode), ~$11 | subscription call cap |
| calibration | 4 attempts: 4 + 31 + 36 + 32 calls, panel changed mid-way (grok → MiniMax → gemini) | 2 attempts: 27 + 3 calls, refused twice |
| total | 296+ calls | 189 calls (month 7% left) |

Two facts follow, and they are not the ones I expected:

- The producing model is identical. The difference is the **third judge**:
  `gemini-4-argon` certifies this text, `grok-4.7` did not (and grok is the most
  expensive judge on the bill either way: $2.62 for nine verdicts).
- Even the successful run needed **four** calibration rounds - 103 calibration
  calls and three re-samples - before every mutant was caught. This run has
  bought two rounds and the month has ~20-25 calls left in it.

So the failure is budget and panel composition, not the text, the questions, or
the producer. `.env.opencode-go` now carries the published panel
(`glm-5.3-flash`, `qwen3.8-flash`, `gemini-4-argon` as the third judge, with
`grok-4.7` moved to critic) and argon was verified with a live call on
2026-12-14, not just found in the catalogue. That change invalidates every
model-dependent stamp already bought (gate 18 + align 18 + calib 27 + coverage
6 ≈ 69 calls), which the current month cannot pay; the run resumes on the new
panel after the month resets on 2027-01-12, or after the week resets on
2026-12-21 for a single calibration probe (~27 calls) that would settle whether
the new panel certifies this text before the rest is re-bought.

### 7. Token cost: what was measured and what changed (2026-12-14)

Everything below was measured, not assumed; the run's `RUNLOG` recorded
`tokens=0` for every row until the accounting fix, so the probes were run
directly against the engine.

- **Per judge call (opencode-go, before the fixes):** `judge-fidelity` carried
  43 KB of attachments (source 7.1 KB, candidate 6.4 KB, questions 6.9 KB,
  brief 15.0 KB, glossary 4.1 KB, prompt 3.6 KB) plus opencode's fixed system
  prompt: 5,742 input tokens for a one-word prompt from the repo root, 1,785
  from an empty directory, and 5,733 with `AGENTS.md` copied in - the 14.7 KB
  repository `AGENTS.md` was ~3.9k tokens on *every* call (~600k tokens across
  the run's ~155 judge/align calls). Headless calls now run from a neutral cwd
  carrying only the runner agents; a live `ping` recorded 1,833 tokens /
  $0.0074 against 5,7xx / $0.0267.
- **Token totals:** opencode emits `{input, output, reasoning, cache:{read,write}}`
  with no `total` key; `_jq_totals` read `tokens.total` and recorded 0 for every
  call. Fixed to sum the parts.
- **Prompt caching:** a repeat of a byte-identical judge call was served from
  cache (10,184 of 12,241 input tokens read; output still fresh), but a call
  with a *different candidate* (attachments src, qg, brief, glos, candidate)
  got `cache.read=0`. So attachment ordering / judge-outer loops would not help
  and were not changed; identical retries do benefit.
- **QQ lines:** the judge prompt says "Ignore QQ lines"; 8 QQ lines were 1.7 KB
  of the 6.9 KB question list (~4% of every judge call). The judge now gets a
  QG-only copy.
- **Re-asks:** 5 `check-verdicts` re-asks (~85k tokens) were bought before
  trying `dedupe-verdict`; same-label echo repeats are now deduped first, while
  a revision (different labels) still gets the re-ask.
- **Argon reasoning:** a judge-shaped call to `gemini-4-argon` reported
  `reasoning: 0` (12,241 input / 604 output) and a small reasoning probe also
  reported 0, so no reasoning pin was added.

### 8. The argon panel certifies the questions; a guard bug had hidden it (2026-12-14)

The run resumed at 16:01Z on the published panel
(`glm-5.3-flash`, `qwen3.8-flash`, `gemini-4-argon`; critic `grok-4.7`), with
all three quota windows reset to 100%. Gate (candidate A), align (all five
candidates including the reference baseline Z) and calibration were re-bought
on the new roster.

**The panel's verdict on the questions is yes.** Calibration passed 8/8 after
the fix below: every planted fault was caught by a majority (m8 by argon and
qwen, 2/3; the rest 3/3), and the parent passed (contested on Q02/Q04/Q06, no
fail). The new judge also shows the strictness the old panel lacked: argon
flagged the real Q02 plural-cords / Q04 impersonal-`on` faults on candidate A
at gate (glm and qwen passed them, so the gate still passed).

**A bug in the guard failed the first calibration pass.** `check-verdicts`
flags a No/Maybe verdict whose reason "reads as a pass" and re-asks the judge.
The regex matched bare `pass(?:es|ed)?` anywhere in the reason. On m3 the
honest fault reason quoted the mutant translation `"and I would have said that
a cloud of gauze passed"`; `passed` matched. glm and argon were re-asked
(+20,606 and +12,831 tokens, one argon re-ask also misfired on m4's chatter),
failed the same check again, and `abstain-verdict` overwrote their verdicts
with Maybe on all 18 QG questions - turning a 3/3 catch of the planted
first-person shift into a 0/3 miss and failing calibration. Fix
(`374b247`): strip quoted source/target spans before the conclusion test. The
two lost verdicts were restored from the recorded judge responses in
opencode's session database (no re-buy; both pass `check-ids` and
`check-verdicts` under the fixed guard), and `calib` passed with 0 calls. The
only unrecovered spend is the two re-asks (~33k tokens; argon $0.021).

**Cost of this run's new-panel re-buy so far** (RUNLOG, 16:00-17:10):
gate A 3 calls (glm 19.6k, qwen 24.4k, argon 12.8k tokens), align 15 calls
(all four candidates + Z: glm ~13k each except a 38.6k outlier on Z, qwen
14-24k, argon ~11.2k each at ~$0.051), calib 27 calls (glm 16-28k, qwen
17-36k, argon ~12.8k at ~$0.060), calib-align 6 calls, total 51 calls /
~$1.01 est. recorded. Argon is the only judge with a non-zero recorded price
on this account; the per-call token totals confirm the neutral-cwd and
QG-only fixes kept the judge prompt well below the pre-fix 5.7k-token system
floor per call (input+reasoning combined 11-36k).

### 9. Pool-wide fact-QA invalidation re-bought the chain on repair (fixed)

Rank round 1's fact-QA adjudication confirmed misses on the gate-repaired
`-F` candidates; the contested-repair pass rewrote `A-F` (18:28Z) and `B-F`
(18:36Z). The next `factqa-all` saw those candidate hashes differ from the
pool-wide `factqa.json` stamp and cleared `06_qa/factqa` and `_jury/factqa`
wholesale, starting to re-buy the shared question list and every answer chain
(~200k tokens avoidable: shared ~127k + untouched A/B chains ~80k, plus the
12-call adjudication re-run the next pick would trigger). The run was stopped
at this point (320 calls) and the invalidation was made per-candidate:
`factqa.json` now records shared inputs only (the shape `factqa_guard` already
documented), `factqa-cand-<alias>.json` tracks each candidate's own text +
question/answer inputs, and `factqa-adj-<alias>.json` tracks each alias's
candidate + `.adj.md` file. The wiped files were restored byte-exact from the
recorded model outputs in the opencode session database (verified against the
old stamp hashes with no model calls) and the phase resumed to rebuild only
the two changed candidates.

### 10. Calibration caught a majority miss on a required quoted rendering (fixed)

After the scoped fact-QA rebuild the run resumed at the top (19:16Z). Because
gate had repaired A into A-F, mutation re-sampled 8 mutants on the A-F parent
and calibration re-ran (27 judge calls); this re-buy was necessary (the parent
changed). Calibration failed at 19:57Z: 6/8 mutants were caught by the gate,
m5 (a dropped sentence) by coverage, and **m8 was missed by every channel**.
m8 strips only `— her finger-cymbals` after `the clatter of her *crotales*`;
Q21 explicitly requires one `"finger-cymbals"` help-in. Argon flagged Q21|No;
glm and qwen both voted Yes and quoted the crotales clause without noticing
the missing gloss. Majority is 2/3, so the gate passed; target-side gloss
removal is invisible to source alignment, so coverage had nothing to catch
(a lone qwen S10 MISSING was dissent). The supervisor left the run stopped
(377 calls total).

The output is a genuine certification failure, not a harness defect: the
panel did not apply a literal requirement that was already in Q21. Fix:
`prompts/judge-fidelity.md` now instructs the judge to check every quoted
English string a question presents as a required rendering literally
(ignoring markdown emphasis), fail on an omitted or reworded one even when the
sentence reads naturally, and name the missing/altered quotation in the
justification. Cost of the fix: the judge-fidelity prompt hash changes, so
current gate/calib/factqa-adjudication verdicts are stale and will be
re-bought on resume (estimated 40-45 judge calls); shared fact-QA answers and
per-candidate candidate chains are untouched by this prompt and stay cached.

### 11. A formatting em-dash turned 13 OK change-review verdicts into CONTESTED

On the first polish pass, qwen3.8-flash wrote every change-review line as
`C01|OK — <reason>` (em dash, not the prompt's second pipe). The verdict
validator (`RX_REVIEW` / `check-ids`) accepted the lines, so no re-ask fired,
but `parse_review` required `|` or end-of-line after the status: it parsed zero
lines and `review_status` recorded all 13 spans as `missing - unanswered`, one
of three votes -> every span CONTESTED. The judge's actual verdict was OK on
all 13. Fixed by making `REVIEW_RE` accept the same separators the validator
accepts; existing verdict files now parse without re-buying any call.

## Scores

Scored post hoc on 2026-12-15 against the fixed spans and each variant's
approved voice card. Scale: 0 = absent/wrong, 1 = partial, 2 = honoured.
Dimension 5 is the blind preference.

| # | Dimension | A | B | Notes |
|---|---|---|---|---|
| 1 | Voice / register | 2 | 2 | A honours all 12 voice-card rules; B honours all 8 of its own. |
| 2 | Term consistency | 2 | 2 | A 44/44, B 50/50; every flagged divergence is a possessive or derived form, not a competing rendering. |
| 3 | Idiomaticity | 2 | 1 | A: 18/18 idiom findings fixed and polish change-review PASS. B: 11/11 idiom findings fixed, but polish round 1 introduced new awkwardness and change-review FAIL. |
| 4 | Fidelity | 2 | 1 | Fixed spans: A 10/10; B 9/10, with span 27 mistranslating *crotales* as "castanets" (and one minor addition, "upright", in span 3). |
| 5 | Blind preference | Text 1 (preferred) | Text 2 | Text 1 = A (sha256 `5fff12f4…`); Text 2 = B (sha256 `ab940579…`), per the registered rule. Preferred: Text 1 (A). |

### Dimension notes

1. **Voice/register.** A: all 12 rules honoured — the command is identical at
   all three occurrences, "The very same!", "Prodigal as plunderers!" and
   italic *furia* are kept, British spelling and present-tense narrator asides
   are consistent. B: all 8 rules honoured — the command variant matches the
   source punctuation, the eyes/legs quip keeps "more money", "women spies",
   eyes and legs, `on` is rendered impersonally, and chapter numeral V and
   double quotation marks are kept. B merged two source paragraph breaks
   (paras 15/16 and 20/21) and its target carries a stray Foreword block;
   neither breaks a voice-card rule, but both are noted here.

2. **Term consistency.** A's only advisory flag is `emir` / `emir's`
   (possessive). B's four advisory flags are `Féofar-Khan` / `Féofar-Khan's`,
   `Emir` / `Emir's`, `Khan` / `Khan's`, and `Quran` / `Quranic` (possessive
   or derived adjective); all are adjudicated legitimate. B's `+1 suspect`
   note (`Tartars` absent from every non-baseline candidate) is a term-list
   advisory, not a rendering inconsistency. Both satisfy all required terms.

3. **Idiomaticity.** A: the 18 idiom findings were all fixed before polish,
   and polish's change review passed with no flags. B: all 11 idiom findings
   were fixed, but polish round 1 introduced "showed themselves indolent
   rather than impetuous" (a calque), "casting them as agents" and the
   change-review FAIL on "castanets"; the round-2 rework failed regression
   and the last clean `-P` was kept, which still carries the round-1 damage.

4. **Fidelity (10 fixed spans).**

   | source para | A | B | note |
   |---:|---:|---:|---|
   | 3 | 2 | 2 | B adds "upright" (minor) |
   | 6 | 2 | 2 | both keep the smile and the move beside Féofar-Khan |
   | 9 | 2 | 2 | exact |
   | 12 | 2 | 2 | both keep the Persian dancers, banishment, costume and jewels |
   | 15 | 2 | 2 | B merges the following command into the same paragraph; meaning intact |
   | 18 | 2 | 2 | both keep the tripod, brazier, frankincense and benzoin |
   | 21 | 2 | 2 | A uses *tsiganes*, B "Gypsies" per its binding |
   | 24 | 2 | 2 | both keep Sangarre and the costume |
   | 27 | 2 | 1 | A has *crotales* — finger-cymbals; B has "castanets", the wrong instrument |
   | 30 | 2 | 2 | exact |

   A's published target is body only, with the foreword in `09_final/foreword.md`.
   B's `09_final/target.md` repeats the foreword inside the body before "V" —
   an editorial addition outside the fixed spans, also noted in the decision.

5. **Blind preference.** Files were labelled by the registered sha256 rule:
   A digest `5fff12f496e8708b55754029a3453001a750dd8f2a0a1d80417a8083a1f7fecb`
   (Text 1), B digest `ab94057915cda664e8e352c3270e8c5dc60dd3fa429a8344fb73a248b78e4768`
   (Text 2); mapping recorded after the scores above. Text 1 (A) was preferred:
   B has the better "strange blend" rendering of « harmonie étrange » and
   stays idiomatic on the command/variants, but A is cleaner overall — correct
   *crotales*, no change-review FAIL, no stray foreword, and tighter prose.
   The A/B comparison is still confounded: each run regenerated its own
   brief/binding (A pins *tsiganes* and *crotales*; B pins "Gypsies" and omits
   *crotales*), so this preference is evidence about the two published texts,
   not an isolated measurement of the polish-loop knob.

## Decision

Per the pre-registered decision rules:

- **The loop helps?** No. B scored lower on dimensions 3 and 4 (2→1), tied 1
  and 2, and lost the blind preference. `POLISH_MAX_ROUNDS` default stays **1**.
  In fact B's second round did not land: after round 1 introduced a
  change-review FAIL, the rework's regression was unclean and polish kept the
  last clean `-P`, so B's published text carries the round-1 damage. The
  stop condition worked, but "last clean" was not change-review-clean; the
  publish gate now refuses a change-review FAIL (`b73e9ee`).
- **Gates pass but the fidelity spot-check finds real divergence?** Yes.
  B's span 27 (*crotales* → "castanets") passed the fidelity gate, fact-QA,
  and terms after polish; only the advisory change review caught it. This
  justifies **quality-plan item 4 (adversarial fidelity pass)** — the gate is
  only as good as its question set. Immediate mitigation already shipped:
  publish now blocks change-review FAILs.
- **Human rubric disagrees with judge majority on ≥ 2 spans?** No. Only span
  27 diverged in the fixed spans, and the pairwise slate itself was rejected
  as unreliable (order-consistency 44%, position-A 78%) and escalated to the
  gate-health ranking; item 2(b) is not triggered by this run.
- **Problems the gates missed:** dimension 4, span 27 (wrong instrument after
  polish); dimension 3, polish-introduced stiffness/regression in B. Both are
  recorded as the input to item 4, while the publish change-review gate closes
  the specific escape path.
- **Operational note:** A logged 499 calls, B 316 calls; B's post-instrumentation
  total is 5,644,928 tokens, while A's earlier rows include `tokens=0` because
  token accounting was fixed mid-run. The run also exposed and fixed resume
  re-buys (produce/mutate, idiom audit, reader probe, critique/polish) and
  pairwise over-buying (now an order-consistency probe short-circuits the
  remaining pair calls). The controlled A/B protocol for a future loop test is
  recorded in `docs/real-run-evidence-plan.md`.
