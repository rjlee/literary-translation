# Changelog

All notable changes to this project are documented in this file. The format is
derived from [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- **One typographic convention for source terms: italics, never guillemets
  (Verne run, 2026-12-22).** The foreword prompt taught the model to set a
  French term in « ... », while the published target set kept terms in
  *italics*: one package, two conventions for the same mark-up. Worse, the old
  foreword cited « barbares » - a word the translation renders "barbarians"
  and never keeps - so the paratext quoted a phrase the reader would never meet
  in the prose. prompts/foreword.md now instructs that a source term appears in
  *italics*, as the translation itself sets it; check-foreword's failure hint
  follows (the guillemet suggestion replaced by the italics rule); the
  French-render pin for foreword.md is regenerated (accepted prompt change);
  contract tests pin the convention and the absence of guillemets in the
  prompt. The Verne redo's foreword was re-run through the producing phase
  (regeneration path, not a hand edit); approving the new draft stays a user
  checkpoint recorded in the ledger.


- **The reader-gate screen covers deferred MARK rows too (Verne run,
  2026-12-22).** A reader-bridge row whose note entrusts the kept foreign word's
  sense to the scene ("the paradise context carries it", "source apposition
  carries it") is neither a refusal ("no gloss") nor a licence: the decision does
  not oblige the text to convey the word's definition, so a definitional demand
  on the kept word is unanswerable by design. On the Verne run this exact shape
  (RQ9 "Who are the houris…?" against « les houris du ciel de Mahomet ») refused
  publish at the reader gate; a fresh draw dodged it only by luck. A new
  `mark_row_defers_gloss` predicate is a separate family from the waiver matcher
  (whose behaviour stays byte-for-byte identical); `drop-waived-questions` drops
  definitional interrogatives on deferred rows under a distinct reason
  ("defers to context") while scene-grounded questions survive the curation; and
  obligations derived from deferred rows are printed "(context-borne)" so the
  drafter asks what the English establishes around the kept word, never what the
  word itself means. Pinned expectations updated (the doutare fixture now flags),
  regression goldens added for tonight's exact failure, suite fully mocked/offline.

- **A lone-dissent change review gets one targeted auto-repair pass
  (Ribemont-Dessaignes run, 2026-12-21).** A change review recording a single
  dissenting judge (CONTESTED — e.g. the "randy dogs" span read as an addition
  by one judge and passed by two) used to fall straight through to the
  operator's decision (or the full-auto waiver) with no second look. `polish`
  now spends one bounded `fix-review` pass on the flagged spans and re-buys
  the review verdicts on the result; the repaired text stands either way, but
  a surviving dissent stays visible ("note: the change review still records a
  lone dissent") for the operator's decision (or the full-auto waiver) rather
  than being silently dropped or silently cured. Same guards as
  the FAIL seam: the undo protection (a repair may not restore OLD wording an
  approved polish entry removed), the deterministic-flag retry, the no-op
  refusal and the provider-refusal propagation all apply. Detection reads the
  flags-file header (`(CONTESTED)`), because the regression exit code has
  always treated the review as advisory.

- **`run --no-foreword` and `publish --no-foreword`: the translator's note
  becomes optional by explicit operator choice.** A brief's §10 context note
  required a foreword published with the target; for some texts and readers a
  translator's note is noise. The flag skips drafting the note in `run`,
  waives the publish gate, travels verbatim into the hand-off command for
  `--gated` runs, and is per-invocation: never assumed from an earlier run,
  printed wherever it takes effect, and recorded in the run's closing waivers.
  Without the flag nothing changes: the gate still refuses a missing or
  unapproved note, and unknown options (a typo'd flag included) are still
  refused.

- **Provider content-filter handling and an optional `JUDGE_FALLBACK_MODEL`.**
  A provider content-filter refusal (`provider.content-filter` /
  `DataInspectionFailed`) is now classified by `call.py` with its own exit
  status (76), logged with `err=provider content filter: ...`, and never
  retried by `judge_call`, `model_call` or `factqa_checked` (the same input is
  refused deterministically). It is not a translation verdict: `polish` stops
  cleanly without buying the regression auto-repair, and `run` reports a
  content-filter stop like a quota stop. When the roster sets an independent
  `JUDGE_FALLBACK_MODEL` (validated against producer, judge, shadow and critic
  families and distinct from every judge), a refused judge call is answered
  once by that fallback; the verdict file records `# judge-fallback: <model> answered for
  <judge> ...`, the call is logged as `purpose=judge-fallback`, and missing-ID
  retries go straight to the fallback instead of re-asking the refused judge.
  The same fallback covers fact-QA evidence calls and the backtranslate calls in
  polish/authoring; non-verdict evidence files keep the provenance in a
  `.fallback.txt` sidecar so the attached text is not polluted. Without a
  fallback the phase stops with the distinct code and a clear remedy.

- **Provider invalid-output retry-loop guard.** When a provider keeps ending
  the response unexpectedly (`provider.invalid-output`), opencode retries the
  whole step inside one session — re-buying the prompt and reasoning each time.
  On a deterministic mid-answer truncation this loops until the call budget
  expires. The budget loop now watches the stream's `retry` events; after a
  second `provider.invalid-output` retry it stops the engine at once and
  classifies the call as its own refusal (exit 77): never retried, never a
  No/Maybe verdict, never a regression failure or auto-repair trigger, and the
  same `JUDGE_FALLBACK_MODEL` may answer once instead (with provenance).

- **Change review sees the approved polish list.** `polish-review` now
  receives `07_fixes/critique.md` as well as the change list; a change that
  implements an approved polish entry is expected and only wording that goes
  beyond the source and the entry is flagged (Ribemont run, 2026-12-21).

- **Deterministic repair pre-check and one targeted re-ask.** Both polish
  repair seams (`fix-gate` after a failed regression, `fix-review` after a
  failed change review) now check the repaired text against the deterministic
  binding gates (terms, binding names, pinned inventions — the same rule
  `verify` uses) plus the text-level idiom-gate errors (a FIXED entry's span
  still present, a RULED span gone) before staging it and clearing the cached
  verdicts. If a
  required string is still missing — including when the repair itself leaves
  the text unchanged (a NO-FIX reply) — the repair is rejected, the previous
  `-P` is restored, and one targeted `fix-gate` re-ask runs on the failed
  repair with a flags file stating the exact missing string (e.g. `measured with the
  sunflower standard` verbatim, no inserted words). Only a repair that clears
  the check reaches the regression; if the re-ask fails too, the repair is
  refused with the old `-P` and its verdicts intact — no judge calls are
  re-bought on a failed repair (Ribemont-Dessaignes run, 2026-12-21).

- **Automatic change-review repair pass in `polish`.** When the polish
  regression passes but the change review records a FAIL (added,
  overcorrected, or lost wording in the `-P`), `polish` now makes one
  `fix-review` repair call on the flagged spans, stages the result through
  `helpers.stage_text` (edit-guards included), clears the cached verdicts and
  re-runs the regression + change review. The repair call receives the
  approved polish list and must reword, not revert, where the OLD wording
  quotes a span an approved polish entry requires gone; a post-repair guard
  refuses any repair that reintroduces such a span (restoring the pre-repair
  `-P` and keeping its verdicts). If the review passes, the repaired `-P` is
  adopted; if the repair is malformed, rejected by the guards, a no-op, undoes
  an approved polish fix, or the review still FAILs, the normal refusal (exit 1
  with the remedy) stays in force. Skipped under `--reuse` and `--recheck`
  (those never buy new prose). The pass mirrors the existing one-pass
  regression auto-repair; its FIXLOG is recorded in the progress report. The
  polish-undo guard applies to the change-review `fix-review` pass only: a
  regression `fix-gate` repair may restore a span a polish entry removed when
  a QG/brief pin or binding term requires it (Ribemont run).

- **`scores.py pins-present <text> --questions Q [--brief B]` — advisory
  pinned-rendering presence check, wired into publish.** Every rendering an
  approved question or brief ruling pins ("finger-cymbals", not "castanets")
  must still occur in the text; each absent pin prints one MISSING line with
  its authority label (Qn/Rn) and a present/checked summary. Polarity lives
  upstream (`qg_pinned_literals`, `_idiom_pin_lines` exclude avoided forms and
  waived rulings), matching folds typography and markup via `_norm_quote`, and
  fragments under four characters are skipped, the repo's standing rule. Nothing
  refuses: exit 0 with findings, exit 2 only on unreadable inputs; publish warns
  if the check cannot run and publishes regardless. The failure class is
  recorded twice in `docs/eval-2026-12-12-verne-opencodego.md`: the planted
  finger-cymbals omission was seen by one judge in three (m8), and Verne B
  published castanets where its binding demanded crotales - target-side
  substitutions are invisible to source alignment and judges read for fluency,
  while a presence check cannot be charmed. From the 2026-12-15 eval-record
  review, not from `docs/similar-projects-review.md`.

- **`scores.py drop-unlocated <critique> <candidate>` — phantom-finding
  validation at critique intake, wired into both list-construction paths.** A
  critique entry whose quoted English is not locatable in the candidate sends
  the fixer after text that does not exist; until now the format check only
  warned about it. Every P-entry is now validated against the candidate through
  the same rule `check-critique` uses (a shared helper, `_quote_presence_problems`,
  so the accept boundary and the drop boundary cannot drift apart), dropped
  entries print with their reason, and the survivors are renumbered
  consecutively. Applied to the merged list before approval, and again to
  machine-appended idiom-audit entries: a dropped appended finding stays OPEN,
  and the closure check then refuses the list (the disposition machinery alone
  would mark it FIXED, since a present entry quotes its span whatever the
  candidate says); where validation itself cannot run, the phase warns and the
  list still faces the format checks. Unreadable inputs exit 2 and leave the
  list untouched. From `docs/similar-projects-review.md`, candidate 4.

- **`scores.py coverage-backstop <source> <target>` — a mechanical, advisory
  coverage backstop beside the judge-marked alignment.** Pilot experience
  recorded that models miss the "nothing omitted" question; this check computes
  the structural signals independently: paragraph-count parity, a target/source
  length-ratio band (0.55–1.6, Tolmach's measured bounds) and consecutive
  repeated-block detection. Findings are printed as warnings and never affect
  an exit code beyond input errors (missing/unreadable source → 2): it informs,
  does not gate, until it earns promotion. Numeric-token diffing is deliberately
  excluded — French writes "deux cents" where English writes "200", so digits
  alone would generate false assurance. From
  `docs/similar-projects-review.md`, candidate 2.

- **`scores.py edit-guards <before> <after> <source>` — deterministic quality
  guards on a fixer-staged replacement, wired into the staging seam every
  repair path goes through.** A fixer rewrites whole texts rather than patching
  spans, so the guards judge the diff the fixer actually wrote: silent deletion
  (below a 0.4x token floor), newly written runs of >= 6 words matching the
  source verbatim, and — for the French profile — a rewrite whose new words are
  dominated by French function words (> 38%, Tolmach's measured threshold) all
  refuse the stage (exit 1, one labelled line per violation; exit 2 on
  missing/unreadable/empty inputs). Runs already present in the previous text
  are exempt — re-emphasising existing prose is not new writing — so untouched
  passages (titles, epigraphs, pinned names) can never trip a leak flag.
  Non-French profiles skip the filler rule loudly rather than guessing; an
  unusable input warns and does not block the stage. Tolmach's
  trailing-repetition rule is deliberately not ported — our edits are
  whole-text, and consecutive-duplicate detection lives in coverage-backstop.
  From `docs/similar-projects-review.md`, candidate 3.

### Changed

- **Fixer and review prompts hold the source invariant in both directions
  (Ribemont-Dessaignes run, 2026-12-21).** Four prompts tightened against the
  flaws that survived every gate in that run: `idiom-audit`'s direction rule
  now requires grounding in the quoted {{SOURCE_LANG}} phrase — name the
  quality the source words carry, the invariant the English must keep, never
  prescribe a replacement, never request a sense, image, intensity or
  judgement the source lacks (the "petit jeune homme" → "very young man"
  class); `fix-polish` and `fix-review` must proofread their full corrected
  text as published English before returning it, and neither a direction nor
  a flag licenses dropping, flattening or weakening source content, nor
  breaking grammar ("a dirty arse that are scratched"); `polish-review` now
  flags ADDED even where an approved POLISH LIST entry directed the change —
  an entry licenses the edit, never meaning the source lacks ("sorry
  cacophony"). French renders byte-identically, so the FRENCH_PROMPT_SHA256
  pins and the contract tests move with the edits.

- **The polish refinement loop stops on a recurring objection instead of
  burning its round budget.** When a re-critique repeats an earlier round's
  finding — same quoted passage under a new number/category — the loop keeps
  the last clean -P and stops for human review (`deadlock: ...` stop reason),
  because further rounds cannot settle what the rework could not. Objection
  identity is the finding's quoted span (check-critique's own quote class),
  normalised to truncated word tokens with prozetta's 0.4-overlap floor;
  entries without a locatable quote carry no identity rather than guessing a
  match. Only adds a stop; existing caps and the approved--P protection are
  unchanged. From `docs/similar-projects-review.md`, candidate 1.

- **Rank escalates on a recurring objection in the contested-repair path.**
  When pick asks to re-gate a candidate that this invocation already gave its
  one repair pass, the loop stops for human review
  (`rank: deadlock: <alias> still contested after this run's repair pass`)
  instead of spending another gate + fact-QA round to learn the same thing.
  Invocation-local state; the persistent one-repair-per-run ledger semantics
  are unchanged. From `docs/similar-projects-review.md`, candidate 1.

- **Repair staging can refuse an edit.** `polish` reworks, `fix-gate` repairs
  and the gate's auto-repair all stage through `helpers.stage_text`; a staged
  replacement that trips the edit-guards is refused and the destination keeps
  its previous content — the stage restores it, because the fixer-output split
  has already written the replacement by the time the guards judge it — and the
  polish refinement loop records the rejection as its stop reason
  (`edit-guards rejected the rework - kept last clean -P`). Purely additive
  stopping power: it never approves anything, and a first write (no previous
  text to replace) is unguarded by design. From
  `docs/similar-projects-review.md`, candidate 3.

### Fixed

- **Five robustness fixes from an independent code review (2026-12-22).**
  The polish change review discarded the `changed-spans` exit code, so a failed
  span computation read as "no changed spans": the review flags were unlinked
  and publish accepted the `-P` without any change review. It now refuses the
  phase on a non-zero rc - the policy produce already applied to the same
  command - and leaves previous flags untouched. The seed path, which used to
  stamp any result that was not a regression FAIL, likewise refuses an
  incomplete regression instead of registering an unjudged text. The retry-sleep knobs
  (`JUDGE_RETRY_SLEEP`, `MODEL_RETRY_SLEEP`) parsed with bare `int()` and
  crashed the retry sequence with a traceback after the spend; a malformed
  value now warns and falls back to the documented default, mirroring the QA
  reasoning-effort knob. The working-tree guard compared raw porcelain lines,
  but plain porcelain octal-escapes paths with non-ASCII bytes, so an accented
  French slug never matched the output-file exclusion and the guard warned on
  every call; it now reads `git status --porcelain -z`, which emits paths
  verbatim. Engine termination could hang indefinitely when a killed engine
  left a grandchild holding the stderr pipe: the post-kill drain is now
  bounded and the dead child is reaped. `CRITIC_RUNS` accepted any integer -
  garbage crashed with a ValueError traceback and a negative count silently
  emptied the primary-critic loop; values now validate against the documented
  meaning (a whole number >= 0, where 0 keeps its secondary-critic-only
  passthrough), and a zero-run configuration with no CRITIC2 refusal names the
  configuration instead of blaming the provider.

- **A stale audit tag can no longer claim a finding it does not quote
  (Ribemont-Dessaignes run, 2026-12-21).** The dispositions matcher treated an
  `[audit: IDIOMnn]` tag on a polish entry as authoritative without checking
  the entry's own quoted span, and the idiom gate verified a FIXED finding
  against the target entry's quote rather than the audited span. A renumbered
  audit therefore left yesterday's tags free to remap findings onto unrelated
  entries: in the RD redo, IDIOM13 («les marches de l'escalier», genuinely
  unfixed) mapped onto P20 — whose different quote had vanished from the text —
  so both the link and the gate reported a false closure while the phrase
  survived. An audit tag now claims its finding only when the entry's quoted
  span also names it (the machine-appended entries built from audit rows always
  do), otherwise content matching decides; the gate checks the finding's own
  span against the polished text, and the deterministic repair pre-check keys
  on the new message. A finding whose only "closer" was a mis-tagged entry
  now surfaces as OPEN, where the existing machinery demands a real fix or an
  approved pin.

- **Reader questions that demand a gloss the brief's MARK decision waives are
  dropped before the probe (Ribemont-Dessaignes run, 2026-12-21).** `publish`
  refused at the reader gate because a generated question asked what "rue du
  Dôme" is — a street — while the brief's MARK row says "keep rue du Dôme; no
  gloss" (and `reader-obligations` had already waived that INFER for the same
  reason). `scores.py drop-waived-questions <questions> --brief <brief>` drops
  any question whose MUST SAY enforces the waived gloss (the waived literal is
  named and at least two content words — or all of a one-word INFER — overlap
  the INFER), prints each drop and renumbers the survivors; `read` runs it
  before the probe (the probe stamp includes the question file, so answers are
  re-bought for the surviving set). The `reader-questions` prompt now also
  forbids asking what a "no gloss" MARK word means. Empty-after-drop refuses
  the vacuous gate (exit 2).

- **Model commentary can no longer be staged into the translation text
  (Ribemont-Dessaignes run, 2026-12-21).** A `fix-gate` repair replied with a
  full translation followed by a `## NO-FIX — Flag 1` section (quoting the
  missing binding term) before its FIXLOG; `check-fixlog` passed it, staged the
  note into the `-P`, and the quoted term inside the note made the deterministic
  term pre-check pass. `check-fixlog` now rejects any markdown heading line or
  `NO-FIX` note in the text section before the FIXLOG (the translation text is
  prose only; a NO-FIX belongs in the FIXLOG section), and the `fix-gate` prompt
  now tells the fixer to state NO-FIX only in the FIXLOG entry, never under a
  heading in the text.

- **Full-auto `run` no longer auto-approves a polish list that fails
  check-critique (Ribemont-Dessaignes run, 2026-12-16).** The critique phase
  warns on format problems (the manual operator reviews the list), but `run`
  then auto-approved the list as a waived human sign-off and proceeded to
  polish even after printing `check-critique FAIL`; on the Ribemont run this
  let five conflicting entries through. The critique phase now writes a
  `.deps/critique-check-fail` marker when the merged list fails check-critique
  (cleared on a passing check), and `run` stops with the remedies instead of
  approving when that marker is present. The manual `critique` command keeps
  its warning-only contract. Covered by an orchestration test.

- **QG pin conflicts no longer flag entries on common words or substrings
  (Ribemont-Dessaignes run, 2026-12-16).** `critique_pin_conflicts` matched a
  pinned literal anywhere inside an entry's quoted English, so Q24's pronoun
  pins (`"you"`, `"one"`) flagged "the little young man" (`you` in `young`) and
  "haven't yet mentioned" (`one` in `mentioned`): drop-critique wrongly removed
  a valid critique entry and check-critique failed five valid audit-appended
  entries (whose deletion would break idiom closure). Single function words and
  pronouns in `qg_pinned_literals` / `_idiom_pin_lines` are now skipped as pin
  markers, quoted grammatical templates with a placeholder X ("It was X who
  …", Q06) are not required literal renderings, and pin presence in
  `critique_pin_conflicts` is matched on whole words only ("versed in" cannot
  match inside "conversed in"). The pins-present advisory consequently no
  longer warns on template pins or pronouns either. Regressions covered in
  `tests/test_scores.py`.

- **Two guard false positives that stopped the Ribemont-Dessaignes calibration
  (2026-12-16).** `reason_reads_as_pass` treated any unquoted "pass" as the
  judge concluding the whole text passes, so qwen3.8-flash's correct `No` on a
  planted mutant ("…; other pins (loins, counts, order) pass.") was rejected,
  re-asked, and abstained to all-`Maybe`, leaving the mutant at 1/3 instead of
  the 2/3 majority; scoped subset clauses ("other … pass", "the rest passes",
  "everything else passes") no longer count as contradictions, while an
  unqualified "pass" still does. `binding_article_names` took every bold
  article-plus-name glossary entry as a literal French form the English must
  contain, so `**la Table** — "the Table"` was reported missing from a parent
  that followed its own binding ("names=la Table", FALSE POSITIVE); an entry
  whose quoted rendering explicitly translates the article is now exempt (its
  quoted rendering remains the gate's pin), while "keep as is" and
  no-rendering names like `la Blanchotte` stay literal. Both regressions
  covered in `tests/test_scores.py`.

- **Polish refuses a `-P` whose change review FAILED instead of steering toward
  an approval publish would turn down.** The stamp-bound "review the diff; to
  adopt" hint printed even when the hot review-flags file said `(FAIL)`, and
  full-auto `run` then auto-approved and bought foreword/shadow work against a
  `-P` publish must refuse. `polish` (including `--recheck`) now exits 1 with
  the remedy ("fix the flagged spans ... re-run `polish --recheck`") while
  keeping the stamp bound, so publish still refuses with its own precise reason
  rather than a misleading stale-stamp error. A resumed `run` likewise no longer
  skips past a review-FAILED `-P`. Unreadable flags files count as FAIL: a gate
  that cannot be verified is a closed gate.

- **Failed model calls record the tokens they spent.** Events streamed before a
  kill, timeout or engine error were parsed only after a zero exit code, so the
  failure row logged empty token parts and the cost report under-counted spend.
  Parsing now happens on every path, and a quota stop logs `err=quota refused
  (provider exhausted)` so a log scan tells an exhausted window (resume later)
  from a genuine failure without reading stderr. Outer retry loops (fact-QA
  re-asks, judge-verdict retries, question regeneration) also label their rows
  `purpose=retry` instead of hiding under `purpose=call`.

- **RUNLOG appends cannot corrupt the log.** A tab or newline inside an appended
  detail value (engine error messages are the usual source) split one row across
  lines, breaking `_parse_row`, the line-counting call budgets and the cost
  report. Appended values are now rendered TSV-safe.

- **Rank/polish call budgets count only this invocation's calls.** Both counted
  every RUNLOG row past the phase start, so a concurrent run on another text —
  or an earlier resume attempt — could exhaust this phase's budget. Rows are now
  filtered by the writing process's run id (rows predating run-id columns still
  count: they cannot be attributed), and an unreadable RUNLOG fails loudly
  instead of reading as an unused budget.

- **`cost-report` covers `--out` runs.** A `--out` invocation records its
  outfile verbatim outside `texts/<slug>/`, so rows never matched the slug
  segment and the report came back empty; the run directory is now the
  attribution boundary when no explicit run dir is given.

- **Resume-skip for critique is symmetric with what the phase stamps.** The
  idiom audit shapes the merged critique list, so it is now recorded in and
  checked against the critique stamp — a late audit edit stales the skip
  instead of approving a list the audit has moved past. Conversely, the
  secondary critic's run is required in the skip check only when the file
  exists (a failed critic2 warns and the union continues without it), which
  previously made the skip unreachable forever on exactly those runs.

- **`pairs` refuses a duplicated alias.** A repeated alias buys self-comparison
  calls, pollutes the pairs evidence with meaningless verdicts and can trip the
  reliability probe with a meaningless order-consistency figure.

- **`POLISH_MAX_CALLS=0` is refused**, mirroring `POLISH_MAX_ROUNDS`: a zero
  budget is either a typo or a loop that may not rework at all, never a silently
  free cap.

- **The polish loop treats a change-review FAIL as unclean.** A reworked `-P`
  that passes the regression but fails the change review is now rolled back to
  the previous `-P` and the loop stops (`change review FAIL - kept last clean
  -P`), instead of keeping a text publish will refuse. A no-change polish pass
  also clears a stale review-flags file.

- **RUNLOG now records invocation, purpose and token parts; cost report added.**
  New rows keep the first six columns and append `run=<invocation-id>`,
  canonical `phase=`, `purpose=` (`call|retry|repair|polish|rework`), separate
  `in= out= reasoning= cache_read= cache_write=`, and `status=ok|failed` (failed
  calls are logged too instead of vanishing). `literary-translation <slug>
  cost-report` writes `09_final/cost-report.md` and `.json` with per-phase and
  per-invocation totals plus repeated-output paths; publish refreshes it.

- **Publish refuses a polish change-review FAIL.** The change review caught the
  Verne B run's `crotales -> castanets` regression, but as an advisory note it
  did not stop publication. `publish` now refuses when the hot review-flags file
  says `(FAIL)`; fix the flagged spans and run `polish --recheck`.

- **Pairwise buying stops after a failed reliability probe.** With three or
  more gate-PASS candidates, `pairs` buys one probe pair in both display orders
  first; if order-consistency is below 50%, it records
  `_panel-unreliable.json` and skips the remaining pairs. `pick` aggregates the
  probe evidence and escalates on the same floor, leaving the gate-health
  ranking to recommend the candidate instead of spending the full slate on
  position noise.

- **A resumed `run` skips polish when the winner's polish stamp is current.**
  After a post-polish stop (a reader-probe or shadow refusal at publish), `run`
  re-entered `polish` and re-bought fix-polish, the full regression and the
  re-critique for a `-P` whose evidence was already stamped and verified. The
  resume now reuses the current `-P` (same exact stamp check publish performs)
  and only re-enters polish when the stamp is stale or missing. A resumed run
  also leaves an approved, current critique list untouched instead of
  re-merging the carried list over the same cached critic runs.

- **Reader questions must be grounded in the attached passage.** The
  `reader-questions` prompt now forbids importing prior knowledge of the work,
  its characters or its plot, and requires every `MUST SAY` fact to be stated or
  directly implied by this passage alone. A question set that demanded an
  unstated future plot event (the B run's RQ4) failed the reader gate for a
  fact no faithful translation of the passage could carry.

- **An escalated pick now carries one automatic gate-health recommendation.**
  When `pick` refuses the pairwise ranking (judges below the reliability floor,
  or forced calibration escalation), the decision sheet adds an advisory
  `## Escalation ranking (gate health)` table ordering gate-PASS candidates by
  their recorded hard checks (fails, contested, residual fact-QA misses,
  verdict flips, gate notes, term/name/coverage gaps, divergent terms, stylo
  flags; pairwise strength only as tie-break) and flags
  `Recommended operator choice`. The verdict stays `ESCALATE` (the operator's
  `--winner` is still required unless full-auto `run` adopts it for the
  judges-not-reliable escalation); the verdict summary records the same ranking
  under `decision.escalation_ranking`.

- **Full-auto `run` adopts the gate-health recommendation on a judge-reliability
  ESCALATE.** When the decision sheet escalates because pairwise judges are not
  order-consistent, `run` (not `--gated`, and not with an explicit `--winner`)
  takes the sheet's `Recommended operator choice`, notes the pick, records the
  waiver and continues. Other ESCALATE causes (missing pairs, unresolved
  contested evidence, calibration failure, a baseline lead) still stop.

- **Full-auto `run` auto-accepts shadow dispositions as KEEP TARGET.** `publish
  --auto-dispositions` (used only by full-auto `run`) writes any missing
  `Q<n>|KEEP TARGET|...` lines for current shadow DIFFs without overwriting
  existing dispositions, auto-approves the file with the distinct note `auto
  (e2e, shadow-dispositions)`, rebinds its stamp, and records the waiver. Manual
  `publish` and `--gated` still require the human disposition/approval.

- **A resumed `run` skips canary once produce is current.** Re-entering canary
  after produce could re-read the first draft's now-clean gate verdicts and
  plant a fresh fault set through `mutate` - a paid calibration call for a
  sharpness answer already obtained before produce. Current produced candidates
  mean canary already passed; a stale produce stamp still runs canary.

- **Produce reuses the canary's stamped pass1/pass2-A pair.** Canary runs the
  first draft, pass2-A and the gate before produce, but produce ignored the
  existing files and paid for pass1 and pass2-A again, overwriting the draft
  and invalidating the gate/align verdicts already bought (on the Verne B run:
  ~350k tokens of canary evidence discarded). Per-part stamps now record
  `pass1-<engine>`, `pass2-<engine>-<label>` and `baseline-<engine>`; produce
  reuses any current part and re-samples only missing or stale ones (or all
  with `--force`).

- **Idiom-audit calibration and judges are cached on unchanged inputs.**
  Re-running `idiom-audit` re-bought its two-fixture calibration and two judge
  passes every time. Calibration outputs and judge runs are now stamped
  (`idiom-calib`, `idiom-runs`, roster-aware) and reused after re-validating
  the calibration verdicts and the merged body; `IDIOM_AUDIT_REGEN=1` forces
  fresh calls.

- **Critique reuses stored critic runs for unchanged inputs.** `critique` now
  reuses the stored `_critique/run-*.md` samples when the candidate, brief,
  glossary, source, optional inputs, critic roster and `CRITIC_RUNS` are
  unchanged, still validating every run against the candidate before
  re-merging. `CRITIQUE_REGEN=1` forces fresh samples; `--reuse` keeps its
  explicit re-merge semantics.

- **The reader probe is reused for an unchanged target and question set.**
  Publish runs the reader gate on every attempt, so a retry after approving
  shadow dispositions re-bought the same `reader-probe` call. The answers are
  now stamped as `reader-probe` (keyed on the target, the question file, the
  prompt and the probe model roster) and reused after validating that they
  still name every question; `READ_PROBE_REGEN=1` bypasses the cache.

- **A candidate repair does not invalidate the mutant set on resume.** A gate
  repair during rank rewrites the candidate used as mutate's parent, so the
  next `run` saw `mutate` stale on the parent path, re-sampled mutants, cleared
  calibration and re-bought the whole calibration slate. The repair fixes a
  candidate for shipping; calibration stays bound to the copied
  `06_qa/mutants/parent.md` it was judged against. Reuse now requires the stamp
  to name the same parent path and all non-parent inputs to be current; a
  different parent path or `--force` still re-samples.

- **Rank keeps looping while a round makes progress past round 4.** The rank
  loop was capped at four iterations even when a round changed the evidence.
  On the Verne B run rounds 1-4 were consumed by fact-QA adjudication, two
  contested repairs and the pairwise slate; the 18 pair verdicts bought in
  round 4 were therefore never aggregated and rank exited 1 with an ESCALATE
  sheet that still said "pairwise judgments missing". The ceiling is now 12
  iterations; the existing no-progress guard still stops a spinning loop and
  `RANK_MAX_CALLS` still bounds the spend. Regression test:
  `tests/test_rank_rounds.py`.

- **Change-review parses a non-pipe separator after the verdict.** `judge_verdict`\n  accepts `C01|OK — reason` as a verdict line (the leading `C<n>|OK` prefix is\n  valid), but `parse_review` required either end-of-line or a second `|` after\n  the verdict. A judge that used an em dash instead of a second pipe therefore\n  delivered 13 real `OK` verdicts that the aggregator scored as `missing -\n  unanswered`, which marked every changed span CONTESTED (one missing vote out\n  of three). The parser now accepts `|`, an em/en dash, or a hyphen as the\n  verdict/reason separator, matching the validator.\n\n- **`SKIP_BASELINES` fact-QA evidence stays consistent.** `factqa-all` skipped
  the reference-only `-Z` baseline when the flag was set, but its evidence
  stamp and `pick`'s check still included an older baseline chain, so `pick`
  refused the run with `fact-QA evidence does not match its stamp`. Both phases
  now use one shared `factqa_candidates` pool (baseline excluded under the
  flag) for the guard, the stamp and the check.

- **Gate judges check required quoted renderings literally.** Calibration on the
  Verne run exposed a majority miss (glm and qwen passed Q21 while the required
  `finger-cymbals` help-in had been stripped from the candidate; argon caught
  it). `prompts/judge-fidelity.md` now tells a judge to verify every quoted
  English string that a question presents as a required rendering, ignoring
  markdown emphasis, and to name the missing or altered quotation in its
  justification. A universal question's omission still fails on one missing
  quoted item.

- **Fact-QA source agreement is cached.** `factqa-all` re-called the
  `factqa-source-agree` judge on every invocation even when the question list,
  both source-answer passes and the roster were unchanged (measured on the
  Verne run: one avoidable 9.5k-token call per `factqa-all`). An unfiltered
  `answers-source.agree.md` is now stamped as `factqa-agree` (keyed on the
  agreement prompt, the two source answer files, their unverified lists and
  the roster, like `factqa-share`); an existing verdict is reused and re-stamped
  rather than re-bought.

- **Fact-QA and adjudication invalidate per candidate, not pool-wide.** The
  `factqa` dependency stamp listed every candidate file, so one gate repair of
  one candidate cleared `06_qa/factqa` and `_jury/factqa` wholesale: the next
  round re-bought the source question list, both source-answer passes, the
  agreement filter, every untouched candidate's chain and all adjudication
  verdicts (measured on the Verne run: ~200k tokens of avoidable re-buy after a
  single repair). The shared `factqa` stamp now records the shared inputs only
  (source, brief, prompts, roster) - matching what `factqa_guard` already
  documented - and each candidate gets its own `factqa-cand-<alias>` stamp
  (candidate text + question list + source answers). A changed candidate clears
  only its own files and verdicts. `factqa-adjudicate` likewise stamps the judge
  prompt/brief/glossary globally (`factqa-adj`) and each alias's candidate +
  `.adj.md` question file per alias (`factqa-adj-<alias>`), so one alias's
  change re-judges only that alias; legacy unstamped verdicts keep the old
  fail-open reuse and are stamped on first use. `audit` reports the new stamp
  shapes.

- **Quoted prose no longer trips the judge-contradiction guard.** The guard
  that flags a No/Maybe verdict whose reason "reads as a pass" matched bare
  `pass(?:es|ed)?` anywhere in the rationale. On the Verne calibration mutant
  m3 the honest fault reason quoted the translation `"and I would have said
  that a cloud of gauze passed"`; `passed` matched, so glm and gemini-4-argon
  were re-asked (2 extra calls), failed the same check again, and their verdict
  was overwritten by `abstain-verdict` (all QG questions Maybe) - turning a
  3/3 catch of the planted first-person fault into a 0/3 miss and failing
  calibration. `reason_reads_as_pass` now strips quoted source/target spans
  (straight/curly double quotes and guillemets) before testing the
  conclusion; a genuine `nothing added or omitted - pass` is still flagged.
  The two abstained verdicts were restored from the recorded judge responses
  (no re-buy) and calibration passed 8/8 on the same panel.

- **Pairwise judges get a QQ-only question list.** `judge-pair` says "only the
  QQ lines apply; ignore QG lines", yet the full 26-line list was attached on
  every pair call; 18 QG lines were 5.2 KB of the 6.9 KB list (~1.3k tokens per
  call, 36 calls on a four-candidate panel). `pairs` now attaches a stable
  QQ-only copy (`qq_only_questions`, same content-keyed helper as the QG copy
  the fidelity judge gets). Pair verdicts are not validated against the question
  file, so only the attachment changes.

- **A fidelity judge's same-label echo repeats are deduped before re-asking.**
  `judge_fidelity_checked` re-sent the whole 12k-token judge prompt whenever
  `check-verdicts` failed, and only then tried `dedupe-verdict`; on the Verne
  run that bought 5 extra calls for outputs that were already complete. When
  the only defect is repeated verdict lines that all carry the same label
  ("Q03|Yes|ok" echoed), dedupe now normalises the file in place and no call
  is bought. A real revision (different labels for the same ID), a label/reason
  contradiction or a missing line still gets the single re-ask, and a still
  malformed file still abstains. Measured against the gateway: a repeat of a
  byte-identical judge call is served from prompt cache (10,184 of 12,241 input
  tokens), while a different candidate gets 0 cached tokens — so attachment
  reordering would not have helped and was not changed.

- **Token totals are recorded instead of always 0.** `_jq_totals` read
  `tokens.total` from opencode's `step_finish` event, but the engine emits
  `{input, output, reasoning, cache: {read, write}}` with no `total` key, so
  `RUNLOG.tsv` showed `tokens=0` for every opencode-go and commandcode call and
  no token-cost question could be answered from the log. It now prefers an
  explicit numeric total (older builds and the fake engine) and otherwise sums
  input + output + reasoning + cache read/write. A live probe then recorded
  `tokens=1833 cost=0.007364` where it used to record 0.

- **Headless calls no longer carry the repository `AGENTS.md`.** opencode
  injects the project's `AGENTS.md` (14.7 KB, ~3.9k input tokens) into every
  session whose working directory is inside the repo; a headless call is
  tool-denied and reads only its attachments, so those instructions were pure
  per-call cost on ~155 judge/align calls. Measured with one identical one-word
  prompt: 5,742 input tokens from the repo root, 1,785 from an empty directory,
  5,733 from the empty directory with `AGENTS.md` copied in. `call.run` now
  launches the engine from a stable per-repo neutral directory that carries
  only `.opencode/agents/*.md` (refreshed each call so a changed runner agent
  still applies) and resolves relative attachment paths against the repo root.
  A live `literary-translation call ... ping` probe recorded 1,833 tokens /
  $0.007364 against 5,7xx / $0.0267 before.

- **Fidelity judges no longer receive the QQ lines they are told to ignore.**
  `judge-fidelity` says "Ignore QQ lines entirely", yet the full question list
  was attached: on the Verne text 8 QQ lines were 1.7 KB of the 6.9 KB list,
  ~4% of every judge call. `judge_fidelity_checked` now attaches a stable
  QG-only copy (`qg_only_questions`, keyed by content hash so identical content
  keeps one path); the original list stays the authority for validation, retry
  subsets and abstention.

- **A provider quota refusal stops the call instead of looking like a slow
  model.** opencode answers a 402 by holding the request and scheduling its own
  retry hours later, so the pipeline saw only silence: the phase spent its whole
  budget (30 min at `LT_TIMEOUT=1800`), `model_call` reported "hit its timeout",
  and `run` blamed the phase ("mutate failed — calibration did not pass"). On the
  Verne evidence run that pattern cost three quarantined attempts and then a
  give-up, with the actual cause invisible until the process exited. The budget
  loop now spends its time in 15 s slices and watches the engine's event stream
  for `provider.quota`; a refusal exits 75 at once. `model_call` and
  `judge_call` never re-buy a refused call, and `run` says "the provider quota is
  exhausted; this is not a phase failure; no finished work was lost" before its
  phase message.

- **`mutate` resumes instead of re-sampling the mutant set.** The same defect as
  `produce`, in the phase that runs just before `rank`: every restart re-bought
  the sampler, which rewrote every `m*.md` — the input `calib` stamps against —
  and silently invalidated all calibration verdicts already bought. It now
  records a `mutate` dep stamp over the source, parent, brief, questions,
  glossary and the mutate prompt, and skips when that stamp is current and the
  full set is present. `--force` re-samples; a `MUTANTS_MAX` canary set always
  re-samples, because a trimmed set is not the set `rank` needs. A re-sample also
  clears `_jury/calib` and `_jury/calib-align`, because those verdicts describe
  the mutants just replaced. `calib` can only invalidate against its own stamp
  and it stamps only at the end, so an interrupted calib left verdicts about the
  previous set that a re-sample would otherwise have adopted.

- **Coverage evidence adopted without a per-candidate record now says so.** A
  `-F` candidate rebuilt by `fix-gate` has its align verdicts dropped and
  re-judged, and `pick` refuses per-candidate stamps whose bytes changed. The
  one gap was the legacy fail-open: verdicts present, no record — adopted and
  stamped as if judged against the current bytes, silently. It prints now.

- **`produce` resumes instead of re-sampling when nothing changed.** It ran the
  producer unconditionally, so any restart of `run` rewrote `draft-*`, `-A`, `-B`
  and `-Z` with a fresh sample. New bytes then invalidated every align, gate and
  pair verdict already bought, and a quota-limited run could spend a whole window
  re-buying the front of the pipeline — observed live on the Verne evidence run,
  where one restart re-produced four candidates and forced the fifteen align
  verdicts to be re-judged. It now records a `produce` dep stamp over the source,
  brief, binding, inventions and the pass1/passtwo/baseline prompts, and skips
  when that stamp is current and all outputs exist. `--force` re-rolls on purpose.
  Tests cover the skip, the `--force` re-roll and a missing-output rebuild.
- **A glossary line that forbids invention is no longer read as an invent mark.**
  `invented_sources` and `helpers.glossary_marks_invent` matched any line
  containing "invent" plus a bold name, so a gloss like
  "**Harry Blount** — keep as is; … no invented address forms" counted as a
  request to invent. On a real run that sent `invent` down two model calls, it
  correctly produced no rows (the glossary says no licensed invention exists),
  and prep hard-failed with "no complete candidate set after two attempts". The
  mark is now the positive imperative: the verb `invent` (word-bounded, so
  "invented"/"invention" do not count) with no negation immediately before it.
  The hint and the check share one rule, so they cannot drift. Tests pin
  "no invented …", "do not invent", and the positive "invent an English pun
  name".

- **`check-brief` accepts the Appendix C table form the digest prompt invites.**
  The digest prompt gives each idiom row as
  `FR: <snippet> | LITERAL: ... | TRAP: ... | KIND: ...`, which reads as a
  table — and both models tested on a real run (DeepSeek V4.1 Flash, GLM 5.3
  Flash) rendered Appendix C as a markdown table with a
  `| FR | LITERAL | TRAP | KIND |` header. `parse_idiom_inventory` accepted
  only the inline prefix row, so `check-brief` refused a complete digest with
  "Appendix C is present but has no parseable ... row" and stopped the run at
  the brief checkpoint. The parser now accepts a table whose header names the
  four columns in any order, and still refuses a bullet-list appendix, a
  header with no rows, an unrelated table (Appendix A's `FR | ITEM | PERIOD`
  is not an inventory), and any row with no PIN/FREE/LICENSE decision in the
  brief — the gate itself is unchanged.

- **The two polish-loop `-P` approval tests hash the file's raw bytes.**
  `test_polish_loop_approved_p_not_reworked` and
  `test_run_loop_full_auto_approves_reworked_p` hashed the `-P` with
  `read_text().encode("utf-8")`, which normalises line endings to LF, while the
  approval they compare against binds to the file's raw bytes
  (`approvals.sha256_of` opens it `rb`). The `-P` is staged in text mode, so on
  Windows it carries CRLF endings and the two hashes never matched — all three
  Windows CI jobs were red on this while the three Ubuntu jobs stayed green. They
  now hash the raw bytes with `read_bytes()`, exactly as `approvals.sha256_of`
  does; on Linux the two computations are identical, so only the Windows
  assertion changes. Test-only — the pipeline and the approval machinery are
  untouched.

- **The fidelity gate no longer passes vacuously on an empty question set.**
  `judge_fidelity_checked` used the bare `qg_count`, which returns 0 for an
  empty, malformed or emptied `questions-quality.md`; `judge_verdict` was then
  called with `min_lines=0`, so `n >= min_lines` was trivially true and the gate
  passed without a single real verdict — even an empty verdict file "passed".
  It now uses `qg_count_or_exit`, which refuses an empty set loudly, exactly as
  produce and pick already do. The blast radius was bounded at publish (the
  publish guard refuses an empty question set), but intermediate phases could
  complete on a vacuous gate and misreport PASS.

- **The tokens-allow waiver is distinguishable in APPROVALS.tsv.** The full-auto
  `run` approved a pending `tokens-allow.txt` with the plain `auto (e2e)` note —
  the same note as routine authoring sign-offs, so the judgment waiver was
  identifiable only in the runtime waiver summary, not in the audit trail. It
  now records the distinct `auto (e2e, tokens-allow)` note the run module's
  docstring always promised; the CLI help and changelog had given the plain
  note until now.

- **Nested single quotes render the outer opening as a left quote.** The span
  scan paired the outer opening with the first closable quote — the inner
  opening — so `'He said 'hello' to her'` became `’outer ‘inner’ tail’`: the
  outer opening fell through to the elision branch and rendered U+2019. The scan
  now skips any quote followed by an alphanumeric (a word-internal apostrophe
  or an inner opening quote) when looking for a span close, and turns inner
  quotes that open a word into U+2018. Elisions and word-internal apostrophes
  are unchanged; the pass stays idempotent.

- **RUNLOG "this text so far" counts `--out` runs outside `texts/<slug>/`.** The
  run dir is the `--out` directory, but the RUNLOG row records the outfile
  verbatim, so a run outside `texts/<slug>/` carried no `/<slug>/` segment and
  its calls were not counted: the cumulative line undercounted calls and cost.
  `calls_for_text` now also matches a row whose outfile resolves under the run
  dir; each row still counts once, never twice.

- **A failed stamp write aborts at the write site, and a re-polish clears the
  stale review-flags.** `cand_stamp` discarded the `dep-write` return code, so a
  failed stamp write surfaced later as a confusing MISSING/STALE rejection that
  blamed the inputs instead of the write; it now aborts the phase with a legible
  message, the same treatment `dep_record_required` and the seed path give an
  unstamped verdict. `clear_polished_verdicts` also omitted
  `07_fixes/_hot/<alias>.review-flags.md`, so a stale change-review survived a
  polish re-run and `finalise` reported it against the re-polished text; the
  pattern list now includes it.

- **A launch failure is no longer retried.** `judge_call` (and `model_call`)
  retried any exit code except 124/137, including 127 — a missing or
  unlaunchable toolchain — so a permanently broken environment was retried with
  15s sleeps and misleading "attempt failed" messages, and the final sleep
  delayed the failure report. rc=127 now returns immediately; transient
  failures still retry, but the sleep is skipped after the last attempt.

- **A quoted span with an internal apostrophe now opens with a left quote.**
  `_smarten_singles` found the closing quote at the first `'` after the opening,
  so in `'Here's the ballet,'` it stopped at the apostrophe in *Here's*, saw a
  letter after it, and read the opening quote as an elision (U+2019) instead of a
  quote (U+2018). The scan now skips word-internal apostrophes (a letter on both
  sides) while looking for the closing quote and turns the ones it passes over
  inside a matched span into U+2019, so the span opens correctly and the
  apostrophe stays an apostrophe. Elisions, nested quotes and code spans are
  unchanged; the pass stays idempotent.

- **A first publish no longer claims a predecessor it never kept.** The publish
  audit recorded "- unpolished winner kept as 09_final/target-unpolished.md"
  unconditionally, but that backup is only copied when a previous `target.md`
  exists. On a first publish there is no predecessor, so the line was a false
  claim about an artefact that was never written. The backup copy and the audit
  line are now both gated on the predecessor actually existing, so a first
  publish leaves no `target-unpolished.md` and claims none.

- **The publish audit no longer claims a replacement that never happened.**
  "- final target replaced by the approved polish of ..." was recorded
  unconditionally, but a first publish has no prior target to replace. The
  wording is now gated on the predecessor existing, like the backup itself: a
  first publish records "- final target written from the approved polish of
  ...".

- **`doctor` reports a stale stamp instead of crashing on it.** The stamp's
  self-check compares every path recorded in the stamp against the live file.
  When that check failed, the diagnostic that prints the failure details
  referenced the caller's path list, which was only computed when the self-check
  passed — so the details branch reached an unbound variable and `doctor` died
  with `UnboundLocalError`, never printing the rest of the audit. A changed
  brief is the common trigger (the stamp records the brief's hash, and editing
  the brief changes it). The path list is now computed before the branch (it is
  a pure path filter, no side effects), so the STALE line and its `changed:` /
  `unstamped:` details print as intended.

- **A no-gloss MARK decision waives its reader obligation.** A MARK row keeps a
  French word and carries an INFER: what the reader must still understand, fed to
  the reader probe as a comprehension question. But the decision column is the
  brief's ruling: when it says "no gloss" (or "no fair gloss", "no craft gloss"),
  the brief has forbidden the text conveying the term, so the INFER is an
  obligation the brief has waived. The obligations generator now drops such rows,
  so no unanswerable question is ever drafted. An earlier run kept "les houris du
  ciel de Mahomet" un-glossed by ruling, yet the probe was asked what houris are;
  the source never says and the ruling forbids a gloss, so the only honest answer
  was NOT TOLD and the reader gate failed publish.

- **A corrected inflection no longer reads as an unfixed span.** `_span_present`
  matched the quoted span as a plain substring, so an idiom fix that changed
  only an inflection was called still present: the audit's finding was
  `"cinched their waist"`, the fixer followed its direction and wrote
  `"cinched their waists"`, and the gate answered `IDIOM05: P16 still quotes a
  span present in the polished text`, failing a run the fixer had fixed
  correctly. It now matches whole words, as the idiom gate's own span check
  already did. This also applies where the same helper drops a carried entry
  that has already been applied, so a carried entry whose fix changed the
  inflection is no longer kept as live.

- **A keep-pin can be covered by its disposition.** `rulings-check` demanded a
  QG question cite every brief decision, but a brief ruling that keeps a
  rendering is enforced by the idiom gate, not by a question: the audit spans
  "that crowned them" and "showed themselves indolent rather than fiery" are
  pinned keeps, so no QG was written for them and the phase could never pass
  coverage for any run with such a pin. `rulings-check --idiom-dispositions`
  now accepts a `RULED|Rn` row as the check for that class, and the post-audit
  passes (`check`, `doctor`, `pick`, `rulings`) pass it when the file exists.
  A pin whose span has disappeared, or a pin the audit did not rule on, still
  fails.

- **A brief pin now removes a conflicting polish entry.** The disposition
  resolver already let an approved brief ruling outrank a critique entry, but
  `drop-critique` only dropped conflicts with a QG pin. A live reopen hit the
  gap: the idiom audit called « qui les couronnait » a calque, polish followed
  it, the independent change review said the plain verb lost the image (3/3),
  and the brief then pinned "that crowned them"; the entry survived the drop
  pass and would have removed the pinned span. `drop-critique --brief` now
  applies the same conflict test to the brief's numbered pins, and the critique
  phase always passes the brief. Tests cover the drop, a forbidden form (not a
  pin), and a pin the candidate no longer carries.

- **A carried polish list no longer starves the fresh critique entries.** On a
  reopen, `merge-critique` seeds the previously approved list first and then
  applied `--cap` to the whole union. With nine live carried entries, only
  three slots remained, so the critic's remaining findings were silently
  dropped even though it had stayed within its own per-run limit. The cap now
  bounds only what the fresh runs add; carried entries are kept because they
  were already approved and are still present in the candidate. The provenance
  footer reports the fresh cap, and the phase's format check allows for the
  carried list instead of flagging it. `critique --reuse` also re-merges stored
  run files without a model call, refusing a stored sample whose quoted spans
  no longer occur in the candidate, so a merge fix is replayable instead of
  needing a fresh paid sample.

- **The test suite no longer depends on a global `~/.config/opencode`**: the
  CLI harness sandbox copied `literary_translation/` and `prompts/` but not
  `.opencode/agents/`, so `health`'s runner-agent check passed only on a
  machine that already had the agents installed globally. It now copies the
  project-local agents too, exactly as a clean clone ships them. The suite
  failed this way on a fresh CI runner and not locally.

- **Windows: artefact writes, roster stamps, approval keys, stampcheck paths,
  and non-ASCII output.** The first Windows run after the sandbox fix failed 45
  test cases in five distinct ways, every one a real portability defect rather
  than test noise:
  - the atomic artefact write used `os.rename`, which on Windows refuses an
    existing destination (`WinError 183`), so any overwrite — a retry, a
    `health` ping, a second `digest` — failed with "could not write output
    artefact"; it now uses `os.replace`;
  - the roster-stamp key pattern was POSIX-only (`/\.deps/engines…`), so no
    roster entry ever matched on Windows and a model or profile swap silently
    failed to invalidate a stamp; the pattern accepts either separator;
  - approval rows are keyed with forward slashes, but callers derived the key
    with `str(path.relative_to(t))`, which yields backslashes on Windows, so
    `is_approved` never matched its own row and `next_step` suggested
    `publish` forever; keys are normalised at the boundary;
  - `stampcheck` stripped `str(t) + "/"`, which never matches a Windows path,
    so the report printed absolute `C:\Users\…` paths; display now normalises
    separators (and tolerates a run dir moved between platforms);
  - the CLI, the git snapshot reader, and the engine's stderr were decoded
    with the locale codepage, so a French guillemet or an IPA glyph raised
    `UnicodeEncodeError`/`UnicodeDecodeError` mid-run on a cp1252 console;
    standard streams are UTF-8 with `errors="replace"`, and `scores.py` and
    `stampcheck.py` do the same so a subprocess reader decodes one encoding
    everywhere. The test harnesses now decode subprocess output as UTF-8
    instead of the locale codepage, matching the writers.

  Regression tests pin each call site so these cannot return silently.

- **Dep stamps are keyed by file identity, not by path spelling.** A later
  Windows CI run showed every recorded input of every verdict reported as
  `unstamped`: `tempfile.mkdtemp()` returns the 8.3 short form
  (`C:\Users\RUNNER~1\…`) while the CLI canonicalises to the long form, so a
  stamp written under one spelling never matched the other. `dep-write` and
  `dep-check` now key on `os.path.realpath()` in POSIX form, which also makes
  `..`, `.` and symlinked spellings compare equal. The CLI test harness
  resolves its sandbox root for the same reason.

- **The roster stamp file is written with `newline=""`.** `roster_sha()` hashes
  LF text, but `engine_roster()` wrote the file in text mode, which on Windows
  emits CRLF, so the file's bytes could never hash to the value being compared.
  Every roster check then reported "judged under a different roster" on
  Windows, failing whole families of pick/rank orchestration tests on nothing
  but that. A regression test asserts the written file's bytes hash to
  `roster_sha()`.

- **Per-candidate freshness compares canonical stamp keys.** `dep-write` stores
  canonical keys, but `cand_fresh` looked them up by the caller's raw string, so
  every candidate verdict record read as stale on a path whose spelling differed
  (`..`, a symlink, a Windows 8.3 name). It deleted the verdicts and then
  recorded paths for the files it had just removed, which is what produced
  "missing: …-r2.md" during rank. Both sides now compare canonical keys, and a
  test pins the two canonicalisers (in `scores.py` and `deps.py`) together.

- **The fake engine's planted-fault knob is separator-agnostic.** `FAKE_FAULT_PATH`
  is a path substring, and the tests write it POSIX-style while real paths use
  the host separator; on Windows it matched nothing, so calibration saw clean
  mutants and `run` stopped at the canary. Both sides are normalised before the
  comparison.

### Added

- **A machine-readable verdict summary accompanies the decision sheet.** The
  `pick`/`rank` phase now writes `05_pass2/_jury/summary.json` beside
  `decision-sheet.md`: a deterministic dump of the verdict evidence pick
  consumed — per-candidate gate verdicts (per judge, per run, with the r1/r2
  flip signal), the pairwise verdicts normalized to the winning alias, the
  agreement statistics behind the reliability floor, and the decision (winner,
  reason, shortlist, need-pairs, fault-ledger fallback). It lets an evidence run
  be audited without scraping the markdown verdict files, and records the
  agreement / order-swap / rerun dimensions the real-run evidence plan needs in
  one place. Purely additive: a new file only, regenerable from the jury verdicts
  on every run, derived data nothing reads back — the verdict files and the
  decision sheet stay the source of truth, and no pinned format (RUNLOG,
  APPROVALS, verdict files) changes. `--mode` records panel vs single-model, so a
  plumbing run is distinguishable from a certifiable one.

- **A pre-registered plan for measuring translation quality on a real run.**
  `docs/real-run-evidence-plan.md` defines what "better" means before any
  real text runs: five rubric dimensions derived from approved artefacts
  (voice-card rules, term-consistency flags, idiom-audit findings, fidelity
  spot-checks over pre-registered spans, blind A-B preference), a two-variant
  run design that measures the polish refinement loop's value instead of
  assuming it, decision rules that map each outcome to the next lever
  (quality-plan items 2b and 4, or prompt/model work), and recording
  conventions — eval records committed under `docs/`, run artefacts
  (`texts/`, `RUNLOG.tsv`) never. No code changes; the plan is committed
  before the run so the rubric cannot drift mid-run.

- **Bounded refinement loop: polish can rework the -P across rounds, within a
  budget.** Polish was deliberately single-cycle — the advisory re-critique
  detected residual findings and reported them, but the fix was withheld, so
  they never got addressed. The refinement loop closes that gap: it re-critiques
  the `-P`, and while new, unsatisfied findings remain and the budget holds,
  reworks the `-P` (regression re-checked each round) and re-critiques again.
  `POLISH_MAX_ROUNDS` (default 1 = today's single-cycle behaviour; 2-3 as an
  opt-in) caps the rework rounds and `POLISH_MAX_CALLS` (default 400, mirroring
  `RANK_MAX_CALLS`) caps the phase's model calls; both are refused loudly if
  malformed, so a typo'd cost knob cannot become an unbounded or unexpectedly
  cheap loop. The loop stops on a clean re-critique, the round cap, the call
  budget, an unclean regression (keeps the last clean `-P`), a failed or
  malformed fixer (keeps the last clean `-P`), or an incomplete re-critique
  (never treated as clean). An already-approved `-P` is never reworked
  (non-negotiable 5): the loop stops and the `-P` stays as approved, so any
  rework re-approves through the normal machinery. The report keeps per-round
  history (findings + diff per round), so nothing is silently dropped. The
  default stays single-cycle until real-run evidence justifies more.

- **A ranking computed from position noise is refused: judges below a
  reliability floor cannot decide.** `decide()` never consumed the agreement
  stats the sheet already printed, so a judge that flipped its verdict when
  A/B order swapped carried the same weight as a stable one. `decide()` now
  takes the stats and refuses with a "judges not reliable" reason (→ ESCALATE)
  when order-consistency or judge agreement falls below `JUDGE_RELIABILITY_FLOOR`
  (0.5 — chance level for the two-judge minimum panel); the refusal states the
  floor, and the sheet's ranking section still prints the stats, so the
  operator sees why it fired. Panels with no complete A/B pair (None stats)
  are not refused: that is "no data", not "low agreement". No existing verdict
  changes — a split panel escalated before and still escalates, now with the
  reliability reason.

- **Term rendering consistency is an advisory check on the decision sheet.**
  Term checking was presence-based: a pinned term could be rendered three
  different ways and every occurrence would pass. `term_consistency` now flags
  terms rendered two or more distinct ways, reusing the existing inflection
  handling (`_term_variants`) and the markup/case folding: legitimate
  inflections fold to the pinned form, any other whole word sharing the term's
  stem is a distinct rendering. Multi-word phrases match on the head (last)
  word's stem, so determiner variation ("la" vs "les") is not detected
  (documented limitation). The flag is advisory, like `suspect_terms`: it shows
  as `(+N divergent)` in the gate table's terms column plus a consistency table
  (term → renderings seen → count) in the sheet, and never fails a gate.

- **A calibrated idiom gate, so a stiff or calque rendering cannot reach
  publish.** The pipeline had no machine check for the defect a bilingual
  reader notices first: English that is grammatical, faithful and unidiomatic
  ("made a cold of duck" for « il faisait un froid de canard »). A person
  catching it by eye was the only defence, and a hand-edit was the only fix.
  The gate is now two mechanisms, and both are machine-settled:
  - **brief-time inventory (B)**: `prompts/digest.md` gains Appendix C, one row
    per idiom, fixed collocation or unit of wordplay with the word-for-word
    rendering and the calque to avoid; `prompts/brief.md` gains an
    `## Idiom decisions` table with exactly one PIN/FREE/LICENSE decision per
    row. `check-brief --idiom-inventory` (repeatable, wired into the prep and
    audit phases) fails when a digest row has no decision, and a PIN joins the
    binding term list so `terms-add-pins`/`check-terms` hold every candidate to
    it.
  - **calibrated full-text audit gate (A)**: the new `idiom-audit` phase runs
    on the winner before `critique`. Each independent judge (panel models, never
    the critic; two voices required) first audits two fixtures with planted
    faults and 6 controls and must demonstrate recall *and* precision; a judge
    that cannot is dropped, and fewer than two survivors refuses the phase. The
    survivors audit the text; `idiom-merge` unions findings (deduplicating on
    the normalised span) and refuses a hallucinated span or an empty answer.
    `critique` runs `idiom-link` to turn each finding into a numbered polish
    entry tagged `[audit: IDIOMnn]`, and `publish` runs `idiom-gate`, which
    refuses a missing/stale audit, an absent calibration record, an OPEN
    finding, a duplicate disposition or an unknown tag. A clean audit is the
    literal line `NO-ISSUES`; a truncated judge can never look like a clean
    one. `verify` and `check-critique` take the audit/dispositions/brief/fixlog
    evidence, and `idiom-check` is marked superseded.
  - The gate is hard for every run after it lands, with no legacy exception: a
    run whose audit is missing simply cannot publish. A finding is fixed by
    reopening critique → polish (a `v1.1`), never by editing the prose.
  - `tests/test_idiom_gate.py` (50 tests) covers the inventory, calibration
    precision/recall, merge dedup and hallucinated spans, every disposition
    (QG pin, forbidden QG form, brief pin, forbidden brief form, entry match,
    audit tag) and the gate negatives (stale sha, OPEN, span still present, no
    FIXLOG, RULED span gone, duplicate disposition, unknown id, missing
    calibration/regression record); the fake engine serves both fixtures and
    the orchestration fixtures seed the audit so the end-to-end chain still
    exercises the gate.

- **`SECURITY.md`**: a private-reporting path (GitHub vulnerability reporting,
  enabled on the repository) plus an explicit scope — the interesting failures
  are gates that pass without their evidence, and path handling that escapes
  the run directory; translation quality and the external `opencode` CLI are
  out of scope. The README also carries the CI badge now that the suite runs on
  a public matrix.

- **`LT_SINGLE_PROFILE=lean|full` for single-model runs**: `lean` (now the
  default under `LT_SINGLE=1`) does only the work whose absence cannot change a
  verdict. `produce` skips the reference-only `-Z` baseline, `SKIP_BASELINES=1`
  applies to every phase, incomplete fact-QA/judge sheets are re-asked only for
  their missing IDs, and the second fact-QA comparison asks only about the DIFF
  lines. It refuses the opt-in savings that can weaken a check, with exit 2 and
  the knob named: `LT_QA_REASONING_EFFORT` below `medium`, `MUTANTS_MAX` below 4,
  `RANK_MAX_CALLS` below 400, and `REPAIR_CONTESTED` other than `1`. `full`
  restores the pre-profile pipeline exactly. The profile is part of the roster
  stamp (`single_profile=lean` under lean; full stamps stay byte-identical) and
  of the RUNLOG row (`profile=lean`), so verdicts never cross profiles. An
  explicit `lean` without `LT_SINGLE=1` exits 2 rather than silently doing
  nothing. The standalone `baseline` phase still runs when explicitly asked, but
  prints that its `-Z` is reference-only and will not be judged.

- **Input/output location flags `--in` and slug-flow `--out`**: `--source
  <file>` gains the `--in <file>` alias. `--in <dir> [<slug>] <phase>` runs a
  phase against an existing run directory in place (the slug is taken from the
  directory name when omitted), and `--in <dir> --out <dir2> [<slug>] <phase>`
  seeds a fresh `<dir2>` from it and writes only there; a `<dir2>` that is
  non-empty without pipeline state is refused rather than mixed. `--out <dir>
  <slug> <phase>` keeps the ordinary slug flow while storing artifacts outside
  `texts/<slug>/`. An explicit run directory prefers its own `.env` /
  `roster.env`, then the slug's. Covered by new CLI tests (file alias, in-place
  dir, seeding, mix refusal, slug-flow out).

- **Reduced thinking budget for light-pinned calls**: a call pinned to a
  lighter-than-high `reasoningEffort` (none/minimal/low/medium) gets a reduced
  budget, `LT_TIMEOUT_QA` (default 300s) instead of the 900s thinking budget --
  a light-pinned call measured ~100s on the real QA prompt (medium, direct-POST),
  and a hung one should not burn 900s before the kill. High/xhigh/max keep the
  wide budget.
  The sensitivity-critical phases (calibration, alignment coverage, pairwise
  verdicts) stay at full thinking regardless of the QA knob: they pass
  `reasoning_effort=False` -- no overlay, no reduced budget -- so a planted
  fault or a pick decision can never silently become a lighter-effort miss.
  Full list of call sites: see `LT_QA_REASONING_EFFORT` below.

- **`factqa-all --shared-only`**: builds only the shared fact-QA chain
  (questions, both source-answer passes, the agreement filter and its stamps)
  and skips the per-candidate chains. `polish --recheck` consumes the shared
  chain plus the polished candidate's own files, so re-verifying an
  already-picked text no longer re-derives fact-QA for the whole pool. Such a
  run does **not** write the pool-coverage stamp (`factqa-evidence`), so it can
  never make `pick` believe the candidate pool was checked: `pick` refuses pool
  verdicts that carry no stamp, and an older stamp stays subject to the normal
  staleness check.

- **Phase-scoped reasoning-effort knob `LT_QA_REASONING_EFFORT`**: QA-time
  evidence calls (fact-QA, gate/align verdicts, polish-regression judges and
  review) are pinned to the documented reasoning effort this variable names
  (`none|minimal|low|medium|high|xhigh|max`) when it is set, while producer/critique
  calls keep the model's own default regardless of `LT_REASONING_OFF`. The
  global `LT_REASONING_OFF` still applies to every call it lists. Per-call
  overrides (`call.run(..., reasoning_effort=<level>/False)`) make the choice
  explicit at each phase's call sites. Validated against the documented Inkling
  2 Mini levels; an invalid value warns and is ignored.

### Changed

- **`run` is full-auto by default: it publishes at the end and waives the
  judgment stops.** The end-to-end `run` wrapper used to stop before publish
  (handing the operator the `publish` command) and stop at every contested
  polish and pending `tokens-allow.txt`. It now defaults to the full-auto path:
  a contested polish and a pending `tokens-allow.txt` are auto-approved with a
  distinct note (`auto (e2e, contested)` / `auto (e2e, tokens-allow)`), a closing waiver
  summary reports them, and the run publishes through publish's own gates.
  `--gated` restores the step-by-step behavior — those two stops still need a
  human, and the run hands off the `publish` command. `--publish` stays accepted
  (now the default). A decision sheet that ESCALATES with no AUTO-SELECT winner
  is never waived — the winner stays a human decision and the run stops with the
  refusal, in both modes. Deterministic gates (calibration, gate/pick, critique,
  idiom audit, regression, protected-token diff, reader probe, shadow consensus,
  family independence) are never waived.

- **Baseline fact-QA/alignment is skipped under `SKIP_BASELINES`, and retries
  ask only for what is missing**: `rank` sets `SKIP_BASELINES=1`; `gate`
  already skipped the reference-only `-Z` baseline, and `factqa-all` and the
  align pass now do the same — a baseline can never be selected (`pick` refuses
  it as a leader), so its back-translation, answers, comparison and coverage
  verdicts were evidence no decision consumed. `pick --require-factqa` exempts
  baseline aliases instead of exiting 5 on their absent comparison. An
  incomplete fact-QA answer/comparison or judge verdict no longer re-buys the
  whole sheet: the retry is asked only for the IDs `check-ids` reports missing
  and the records are spliced in (repeats/extras still trigger a full re-ask, and
  a timeout still returns immediately). The second fact-QA comparison pass now
  asks only about the questions the first pass marked DIFF — the miss set is
  `d1 & d2` with `d2 ⊆ d1` — and `scores.factqa_miss` accepts that partial file
  only when it covers exactly the DIFF set (a truncated or hand-shrunk `cmp2`
  still refuses); `polish`'s regression recheck follows the same rule.

- **Reasoning effort is pinned inline, at the model level, with documented
  levels, only when a call explicitly pins one**: the reasoning overlay is no
  longer a static file (`bin/opencode-reasoning.json` and `bin/opencode-local.json`
  are removed), and it is built per call so it always names the model being
  called. Two things this fixes on its own: provider-level settings are ignored
  (the global config sets effort at the model level and model-level settings
  win), and a generic/static overlay can silently no-op on a model it does not
  list (exactly what the pre-fix overlay did, leaving local models on full
  thinking). The Inkling 2 Mini spec (`reasoning_effort` mapped into the prompt
  as a numeric system message) is the authority for the level choice.

  **Measured, and reverted**: the generic `local/` convention originally ran an
  inline medium-effort overlay (0.7) with a reduced 300s QA budget. Through
  opencode on this engine (2026-12-07) this is unreliable: the agent system
  prompt inflates generation past the provider's 40,960-output cap and the call
  dies at the reduced budget (the one-shot plumbing run's canary gate failed on
  exactly this), while the direct-POST ~23k-token advantage of medium over
  high/default does not survive the wrapper. Local models now keep full
  thinking — the proven path — and `LT_QA_REASONING_EFFORT` is an explicit
  experiment with a reduced budget, not a default. The unforced default stays
  "minimal" for the shipped gateway roster (glm-5.3-flash, qwen3.8-flash,
  grok-4.7) — the gateway panel has no medium measurement; flipping the shipped
  default would be an assumption, not a measurement. For the QA prompt shape,
  direct-POST measured: none ~475 tok / ~5s (false SAME), minimal ~2.8k tok /
  ~19s, low ~4.4k tok / ~29s, medium ~14.2k tok / ~93s, high ~17.0k tok / ~101s
  — and minimal/low drop a real translation drift catch (a stone-colour drift
  in the one-shot run) while medium preserves the approved verdicts; both
  numbers and the opencode-era result are recorded here so the margin for
  error is visible.

- **Harness-first framing**: the primary way to use the pipeline is now via the
  harness (OpenCode Desktop / TUI) — the `literary-translation` skill is the
  operating contract the agent loads, and the README is restructured
  harness-first with the CLI path afterwards. The `.opencode/skills/literary-translation/
  SKILL.md` skill is rewritten as that contract: the agent's role and hard
  no-rules, the default phase order, the approval discipline, when to use `run`
  (only when asked) and the safety rules — every safety rule and file-format
  table from before kept.
- **Renamed `mt` → `call` (breaking)**: the model-call wrapper is now
  `literary_translation/call.py` (`call.run`) and the CLI subcommand is
  `literary-translation call <model> <prompt> <out>` — the former `mt`
  subcommand is gone with no alias kept. `bin/judge-stress.sh`'s command
  knob and temp-dir prefix follow the same rename (`CALL`, `CALL_STRESS_OUT`,
  `call-role-shift.XXXXXX`).

- **Renamed the `MT_*` env knobs to `LT_*` (breaking)**: every knob is now
  `LT_TIMEOUT`, `LT_TIMEOUT_DEFAULT`, `LT_TIMEOUT_PING`, `LT_TIMEOUT_SLOW`,
  `LT_TIMEOUT_QWEN`, `LT_TIMEOUT_FREE`, `LT_TIMEOUT_THINKING`,
  `LT_TIMEOUT_JUDGE`, `LT_TIMEOUT_JUDGE_HEAVY`, `LT_TIMEOUT_JUDGE_HEAVY_S`,
  `LT_TIMEOUT_JUDGE_THINKING`, `LT_REASONING_OFF`, `LT_AGENT`, `LT_ENV`,
  `LT_LOCAL_MODE` (later renamed to `LT_SINGLE`, see below), and `LT_OPENCODE_CMD`. No alias is kept — the old knob
  names no longer resolve. The `LT_REASONING_OFF_DEFAULT` constant and the
  internal `mt_*` parameter names (`lt_env`, `lt_agent`, `lt_reasoning_off`,
  `lt_timeout`) follow the same rename.

- **Renamed `LT_LOCAL_MODE` → `LT_SINGLE` (breaking)**: the knob names a
  single model, not a local one — `LT_SINGLE=1` opts into the one-voice
  waiver (`single_mode` on the roster, the `single_mode=1` RUNLOG/dep-stamp
  mark, the `[SINGLE MODE - LT_SINGLE=1 ...]` banner), and the test files
  are renamed `test_single_mode.py` / `test_single_mode_runtime.py`. No alias
  is kept. `.env.local-model` now describes the single-model scenario it
  covers (one voice for every role); the scenario is local-model-shaped in
  this example but the knob itself is local-free — any one model works.

### Fixed

- **A wh-scoped fact-QA aside is not a refusal**: `refusal_overrides` treated
  any "does not say ..." in a candidate answer as a denial of the source's
  fact, even when the source answer leaves the same detail unstated. One
  fact-QA item had both comparison passes say `SAME`, yet
  the override turned the candidate's "the text does not say whom he was
  ordered to look at; he looked" and "whom/what he was ordered to look at is
  not stated" into a miss against the source's "ordered to look - he looked".
  The override now exempts
  only an open-question decline (active "does not say whom/what/where ..." or
  passive "whom/what ... is not stated") whose answer still carries every
  content word of the source answer; a definite-NP refusal ("the location is
  not stated") or a that-clause denial ("does not state that he looked") still
  overrides a `SAME` verdict.

### Added

- **`opencode-go` is the default gateway scenario**: the reference roster in
  `.env.opencode-go` is now the shipped default — the code defaults in
  `roster.py` (producers/judges/critics/utility) and `LT_REASONING_OFF_DEFAULT`
  use the same opencode-go panel, and the shipped inline reasoning overlays
  follow it. The shadow was argon (an
  unavailable id on both tiers) and is now `opencode-go/minimax-m3`. The
  pay-as-you-go `.env.opencode` scenario is removed; it was never part of the
  shipped scenario.
- **`.env.commandcode` is back, refreshed**: the funded-gateway scenario ships
  again — one producer (deepseek), three judges (glm, qwen, grok — argon is
  unavailable on either tier), the grok critic, and minimax as the independent
  shadow and fact-QA. `LT_REASONING_OFF_DEFAULT` covers the commandcode ids
  again; the unreferenced `bin/opencode-glm.json` is removed.
- **`local/*` is the local-model convention**: the single-voice scenario is now
  driven by any `local/*` model id. The call wrapper's local detection is the
  `local/` prefix, and `.env.llama-cpp` is renamed `.env.local-model`. Public
  docs, the health/audit prefix checks and the test suite follow the same
  convention. Local models keep full thinking — a medium pin was tried and
  measured flaky on this engine (see the reasoning-effort amendment below).
- **Test fixture ids are provider-neutral**: the harness bindings and every
  hand-seeded fixture id are generic (`example/alpha-flash`, `example/delta-flash`,
  `example/golf-flash`, …) instead of ids tied to a specific gateway; the
  scenario files meant for real runs keep the shipped gateway's ids.

- **Windows support (pipeline + tests)**: the model-call wrapper no longer
  shells out to `timeout` or `jq` — the budget is enforced in-process
  (SIGTERM, then a 15s grace, then SIGKILL — the same contract `timeout -k 15`
  applied, exit 124 on expiry) and event parsing is in-process, so the
  pipeline runs on Windows. `diff -u` (polish report) is replaced by
  stdlib `difflib`; the publish gate's `/dev/null` terms fallback becomes a
  real temp empty file; `stage_meta`'s `/tmp/opencode` hardcode now uses the
  system temp dir; the test harness's bash fakes are replaced by the
  cross-platform `tests/fixtures/fake_opencode.py` (launched through the
  `LT_OPENCODE_CMD` env knob — no PATH shims); the health/check pre-flight
  drops the unused `jq`/`timeout` tools; the suite's bash/symlink tests skip
  themselves on Windows; CI gains a `windows-latest` job.
- **OpenCode Desktop / TUI support**: the pipeline is an ordinary OpenCode
  project — the runner agents ship project-locally (`.opencode/agents/`),
  the pipeline skill moved from the repo root to the auto-discovered
  `.opencode/skills/literary-translation/SKILL.md`, and a minimal
  `.opencode/opencode.json(c)` marks the project. Opening this folder in
  OpenCode Desktop (or the TUI) discovers the same context the headless CLI
  uses; the health/check agent-presence checks accept the project-local
  copies. The global `~/.config/opencode/agent/` install is still read.
- **`run` phase**: one command that walks the pipeline end-to-end — prep →
  sweep → canary → produce → gate/mutate → rank → critique → polish, then
  (with `--publish`) shadow → publish. Human sign-offs are auto-approved
  through the real content-addressed approval machinery (`APPROVALS.tsv`,
  note `auto (e2e)`, lapse-on-edit), while every deterministic gate —
  contradiction checks, calibration, gate/pick, critique, polish and
  publish's own gates — still runs; any failure stops the run with the exact
  command that unblocks it. `--publish` (off by default) opts into publish;
  `--no-canary` skips the sharpness test; `--winner <alias>` asserts the winner when the decision sheet ESCALATES
  (honoured only for gate-PASS candidates, and refused when the sheet's
  AUTO-SELECT names a different candidate). `09_final/tokens-allow.txt` and shadow dispositions
  are never auto-approved — their presence stops the run with the approval
  commands.
- **`--source <path>` / `--out <dir>`**: run straight from a text file — the
  run directory is derived as `texts/<stem>/` (the file copied to
  `00_source/source.txt`, original untouched), or `--out <dir>` for a
  non-default location. The derived slug is printed in the `input:` line;
  the run refuses a directory that already carries pipeline state (including a
  populated `00_source/`); `health` refuses `--source` (repo-global).
- Original, invented test fixtures under `tests/fixtures/` (an original French
  source, its annotated and clean translations, 25 annotated footnotes, a
  self-consistent licensed-invention corpus) so the suite runs green on a clean
  clone with no live `texts/` tree.
- CI workflow (`.github/workflows/ci.yml`): the mocked offline suite on Python
  3.11 / 3.12 / 3.13.
- This changelog.

### Changed

- 15 new tests for the `run` phase and the `--source`/`--out` input flags
  (happy path through polish, `--publish`, stop-on-failure, auto-approval
  lapse-on-edit, winner-hint validation — conflict with AUTO-SELECT,
  ESCALATE, non-gate-PASS, sheet parsing, collision refusal, unknown-phase
  and populated-`00_source` refusals, health refusal, missing-file refusal).
- Renamed the package, the console script and the documentation from
  `translation` to `literary-translation` (package `literary_translation`).
- The test suite now runs against the invented fixtures; no live text artefacts
  are tracked or required.
- Internal references scrubbed: no private text slugs or personal names remain
  in the public tree. The docs deliberately keep their measured-cost tables and
  run-history narrative (dates and the runs they describe).

### Removed

- Tracked live text slices (`texts/...`) and the two annotation-style regression
  fixture sets that embedded them; the suite is fully fixture-driven.

## [1.0.0] - 2026-12-06

First public-release candidate.

- Suite: 773 offline tests green (no network, no real engines, no tokens).
- Not verified against a live source text: a real end-to-end run is a manual
  step, not a CI gate. Treat 1.0.0 as "built and tested, not certified".
- Licence: MIT (whole repository).
