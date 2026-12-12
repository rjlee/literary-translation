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
  1017); judges GLM 5.3 Flash, Qwen3.8 Flash, Grok 4.7; critic Grok 4.7;
  fact-QA Qwen3.8 Flash; shadow MiniMax M3.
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

## Scores

_(filled after both runs complete)_

## Decision

_(per the plan's pre-registered decision rules)_
