# Similar projects: a review and adoption candidates

Researched 2026-12-15. This document surveys open-source literary-translation
projects that share problems — or architecture — with this pipeline, and records
which of their mechanisms would strengthen this project, which belong on a
roadmap for longer texts, and which contradict our design principles and should
be deliberately not adopted. It is a design-rationale document, not an operational
one; the runbook (`new-text-runbook.md`) and the overview
(`pipeline-overview.md`) remain the authoritative descriptions of how we work.

**Method and honesty notes.** Two projects were source-deep-read (prozetta,
Tolmach — docs and source trees, not just READMEs); wenyi, sunny-narrator,
polytome and ArmenianLitTranslator were read at documentation level. Star counts,
commit counts and version figures are point-in-time observations from 2026-12-15
and will drift. Nothing here is recalled from memory; every claim below traces to
a repository page fetched that day.

## The subjects

| Project | License | Stack | Scale at review time | Read depth |
|---|---|---|---|---|
| [BigDawnGhost/wenyi](https://github.com/BigDawnGhost/wenyi) | GPL-3.0 | Python + Rust native ext; desktop/CLI/web | 3.1k stars, 1600 commits | docs (pipeline guide, README) |
| [UrgenProchnoff/prozetta](https://github.com/UrgenProchnoff/prozetta) | MIT | Node.js, local web UI | 12 stars, 415 commits | deep (docs + source tree) |
| [KazKozDev/book-translator](https://github.com/KazKozDev/book-translator) ("Tolmach") | AGPL-3.0 | Python, Flask + SQLite + Ollama | ~144 stars, 133 commits | deep (docs + source tree) |
| [NW15D/sunny-narrator](https://github.com/neowisard/sunny-narrator) | MIT | Python CLI, dual-LLM | v2.12.0 | README + docs listing |
| [animeliodas/polytome](https://github.com/animeliodas/polytome) | GPL-3.0-or-later | Python CLI/API/MCP, any provider | — | README (detailed) |
| [Edmon02/ArmenianLitTranslator](https://github.com/Edmon02/ArmenianLitTranslator) | — | Gemini-targeted "build me this app" prompt | — | prompt artifact only |

ArmenianLitTranslator is listed for completeness but weighted accordingly: its
`build.prompt.md` is a mega-prompt instructing Gemini to generate a whole
codebase (Translation Bible concept; six-dimension critic with thresholds), not
a mature, verifiable implementation. It is cited as a design-pattern artifact.

## A convergence observation

Two independent designs arrived at our core patterns from the other direction,
which is reassuring for the architecture:

- prozetta's "best-attempt staleness" rule — high scores computed before the
  latest whole-book evidence are excluded from selection — mirrors our dependency
  stamps ("this verdict was computed from these exact inputs").
- Tolmach fingerprints everything into its cache keys (including glossary
  `{notes}`, since a note changes the prompt), which is content-addressing in
  another dialect, close to `APPROVALS.tsv`.

The value below lies in the tactics these projects have that we do not.

## Adoption candidates, ranked by value ÷ cost

### 1. Recurring-objection deadlock detection → escalate to human *(prozetta)*

Their measured failure: one chunk burned **nine redrafts** on a complaint a human
later proved wrong. Mechanic: normalize complaints (lowercase, truncate words to
six characters), compare sets; ≥ 0.4 overlap against the shorter complaint means
"the same objection" → stop looping and mark the part **disputed** for a human,
because more attempts provably cannot settle it.

**Our real gap** (verified against the code, correcting an overstatement in the
research notes): we *do* have defined escalation exits — `factqa-adjudicate`,
contested-repair verdict drops, rank round caps (12 rounds / `RANK_MAX_CALLS`),
and the `--winner` assertion (honoured only for a gate-PASS candidate, refused
when the sheet's AUTO-SELECT disagrees). What we lack is **recurrence
detection**: our `polish` cycles (`POLISH_MAX_ROUNDS`), gate auto-repair and
adjudication loops end on *budget exhaustion*, never on noticing that the same
objection has survived multiple repair rounds.

**Placement:** the polish refinement loop, the gate auto-repair loop,
`factqa-adjudicate`. Pure stdlib string comparison; mocks cleanly in the existing
suite; adds a stop, so it cannot weaken a gate.

### 2. Mechanical coverage backstop beside judge-marked alignment *(Tolmach, polytome)*

Tolmach computes missing text structurally: chunk-count parity, empty-final-chunk
scan, and a length-ratio band (final/source outside 0.55–1.6 flagged; deliberately
measured against the source, not the draft). Polytome adds paragraph
duplication/shift detection.

**Why it matters here:** our alignment coverage is judge-marked (`S<n> |
OK|MISSING|CHANGED` with majority-vote logic), and our own pilot experience
(recorded in `scores.py` comments) is that models *miss* the "nothing omitted"
question. A deterministic count/parity/ratio check is an independent backstop
that does not depend on judges being attentive.

**Honest caveats:**

- The numeric-multiset diff is **language-dependent**. Tolmach explicitly refuses
  to compare spelled-out numbers ("one"/"один") as too language-dependent, and
  French literary prose writes "deux cents" where English writes "200". A
  digit-only diff would produce false assurance; any numeric check must be
  advisory with its limits stated.
- The language-agnostic parts — paragraph parity, length-ratio band, duplication
  detection — are the safe adoptables.
- Adopt as an **advisory** companion to the existing alignment verdicts at
  `gate`/`pick` first; promote to a hard gate only if it earns it.

### 3. Deterministic edit-guards on repair/polish spans *(Tolmach)*

Before any suggested edit touches text, Tolmach runs pure-string guards and
rejects the edit when: the replacement shares ≥ 6 consecutive folded words with
the source (leaked source copy); it shrinks the span below 0.4× (0.15×
cross-script) (silent deletion); it repeats ≥ 9 words following its span; or ≥ 38%
of a ≥ 4-word replacement is source-language function words (a threshold tuned
against a measured 12,506-paragraph corpus). Every rejection is **counted per
reason and surfaced** ("N found · M actionable · K patched · X not applied
(reason counts)"). Their fold-helper (strip case/diacritics/punctuation before
comparison) is stdlib-friendly and directly reusable.

**Placement:** the fixer path — `fix-gate` repair and `polish` auto-repair — in
`scores.py`. Directly serves non-negotiable #1: a repair that fabricates or
deletes content cannot pass unnoticed.

**Difference to preserve:** Tolmach auto-applies edits after guards pass; we keep
human approval. Guards strengthen our `-P`/`--recheck` discipline; they do not
replace it.

### 4. Finding-quote verification with counted rejections *(prozetta)*

In prozetta's whole-book review, every finding must quote the translation
**verbatim**; the *code* locates the quote (searching each chunk, then the joined
text for boundary-straddling quotes); quotes absent or ambiguous are **dropped
with counted reasons**; scope must be a declared category (`chunk|glossary|
passport`). Substance kept, address computed — our fact-QA principle applied to
review intake.

**Placement:** `critique` and `idiom-audit` ingestion. We already re-check
verdicts against judged candidates and mask repeated IDs (`cmd_check_ids`); the
novel piece is requiring every finding to carry a locatable verbatim quote and
reporting the unlocatable ones by reason. Weakest-new of the four candidates,
but cheap.

### 5. Provenance-flagged brief decisions and "undetermined → avoid" rules *(prozetta)*

prozetta's passport distinguishes **verifiable-in-text** facts (author gender from
the copyright page) from **recognized-by-convention** ones, carrying honesty
metadata per decision (`author.inText`). When the point of view is undetermined
it instructs "avoid gendered forms" rather than guessing — a rule they measured
(their coin-flip baseline fixed 35/36 female narrators). Fiction/nonfiction even
splits the referent of second-person "you".

**Our analogs exist** — brief `[Rn]` rulings, voice-card rules, binding items —
but carry no per-decision provenance flag and no explicit abstain-rule for
undetermined gender/pronoun choices. Relevant to texts like Jarry (female
narrator, doctors' genders) and RD (real-person references: Isadora Duncan,
Néron, Mahomet).

**Caution:** this lives in `prompts/` — a shared interface. Any template change
ripples through `tests/test_contracts.py` corpus fixtures and every future run.
It must be one deliberate, tested change, not a drive-by edit.

## Roadmap tier — only matters for whole books

These solve problems that ~1,000-token excerpts do not yet exercise. Recorded so
they are not rediscovered from scratch later.

- **Rolling-context windows** *(wenyi)*: each batch receives the recent translated
  text (default budget 512 tokens, favouring complete paragraphs) plus the **next**
  source segment as a read-only lookahead reference ("helps continuity; not
  translated early"). Essential for novels; irrelevant at excerpt size. Wenyi's
  preparation stage also builds chapter digests, style guidance from opening/
  middle/ending samples, and a whole-book synopsis before any body translation,
  with checkpointed reuse on retry.
- **Risk-ranked sampling** *(Tolmach)*: a deterministic risk score (name-hits ×3
  + dialogue hits + digit count, capped, index tie-break for rerun reproducibility)
  chooses which chunks get the expensive model calls (heavier checks sample only
  5 chunks). The index tie-break detail is the part worth keeping: reproducible
  sampling.
- **Code-check model bench** *(polytome)*: `polytome bench` scores candidate models
  on shared test texts using **code checks, not LLM-judges-against-LLM**, plus
  speed and price, with a public leaderboard. Strategic option for roster
  selection between runs; needs a fixture corpus, so bigger scope.
- **Dictionary-first two-run workflow** *(sunny-narrator)*: build and approve the
  dictionary first, with an explicit **"what the book does not settle"** report
  (`dictcheck.txt`) instead of silent defaults; the authoritative `.dic` is never
  silently changed — machine-proposed corrections go to a separate
  `<dic>.reviewed.dic`. Our prep already front-loads authoring; the stealable nuance
  is the unresolved-items report format. Their GENDER stage deserves a mention:
  `PERSON` entries carry gender into every stage prompt and a dedicated stage
  enforces agreement.
- **Three-drafts-plus-synthesis** *(wenyi)*: considered and **rejected for us** —
  synthesis treats the drafts as fallible data and merges them, whereas our A/B +
  independent-judge pick preserves producer independence, which the
  family-independence rules exist to protect. Noted here so the idea is not
  re-litigated without this reasoning.
- **Chunk-length auto-calibration** *(sunny-narrator)*: chunk size recalibrated
  per book from the median acceptance ratio, with only the first 3 chunks checked
  for gross failures. Worth revisiting if we ever process multi-chapter sources.

## Patterns to deliberately NOT adopt

Recorded with reasons, because each looks attractive in isolation:

- **Scalar score thresholds** (prozetta's accept ≥ 9.1 / fix ≥ 7.5;
  ArmenianLitTranslator's overall < 9.0 or any dimension < 8.0 triggers revision):
  a number replacing evidence gates is Goodhart-bait. Even prozetta hedges — its
  approve rule fires on the *perfect verdict* with the score irrelevant. Our
  Yes/No/Maybe verdict files + majority + calibration remain the standard.
- **Auto-apply fixes** (Tolmach's `auto` refinement mode; wenyi's
  `review_autofix` default-on): contradicts approval-lapses-on-edit. Our `-P` +
  `polish --recheck` + approved-dispositions discipline stays. (Wenyi is candid
  about the consequence: turning Autofix off "is not an undo".)
- **Unseeded randomness in judge sampling** (Tolmach shuffles with
  `random.random()`, making verdicts non-reproducible): violates our determinism
  principle. Borrow the sampling idea, seed it.
- **Silent auto-correction of glossaries** (Tolmach's `enforce_exact_source_forms`
  rewrites leaked source forms of exact terms without a human step): bounded and
  deterministic, but in tension with gated edits. Our `restamp`-after-re-approval
  flow is the honest version.
- **Provider-down burn protection** *(polytome: "the job stops itself instead of
  burning the book on errors")*: philosophically aligned with fail-closed, but
  our `call.py` timeout/retry behaviour was not examined in this review — no claim
  either way is made here.

## Suggested next step

Candidates 1 (deadlock detection), 2's language-agnostic half (coverage
backstop, advisory), 3 (edit-guards) and 4 (finding-quote verification) are
**implemented** — see CHANGELOG under [Unreleased] (2026-12-15): recurring-objection
stops in the polish refinement loop and the rank contested-repair path,
`scores.py coverage-backstop`, `scores.py edit-guards` wired into the staging
seam every repair path goes through, and `scores.py drop-unlocated` validating
every polish-list entry's quoted English against the candidate at intake (shared
rule with `check-critique`; a dropped appended finding stays OPEN so the
closure check refuses the list). One adaptation to record: Tolmach's guards are
span-anchored, ours judge whole-text rewrites, so they run on the DIFF the
fixer actually wrote (runs already present in the previous text are exempt),
and his trailing-repetition rule was deliberately not ported — consecutive-
duplicate detection lives in coverage-backstop. The remaining candidates were
evaluated and left unadopted for now (each with reasons above); candidate 5
(provenance-flagged brief decisions and undetermined -> avoid rules) is next in
rank order if this list is revisited.

## Source links

- wenyi: https://github.com/BigDawnGhost/wenyi (pipeline guide:
  https://bigdawnghost.github.io/wenyi/)
- prozetta: https://github.com/UrgenProchnoff/prozetta (docs: `CHAT.en.md`,
  `GLOSSARY.en.md`, `GUIDE.en.md`)
- Tolmach: https://github.com/KazKozDev/book-translator
- sunny-narrator: https://github.com/neowisard/sunny-narrator (docs:
  `DICTIONARY_FORMAT.md`, `TRANSLATION_STAGES.md`)
- polytome: https://github.com/animeliodas/polytome (leaderboard:
  https://animeliodas.github.io/polytome/)
- ArmenianLitTranslator: https://github.com/Edmon02/ArmenianLitTranslator
  (`build.prompt.md`)