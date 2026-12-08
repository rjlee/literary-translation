# Software review — literary-translation (2026-12-08)

**Scope:** read-only review of the working tree at `1130db5` (clean). No files
edited, no tests run, no pipeline or model calls made. One pure-string helper
was exercised in memory (read-only) to confirm the nested-quote behaviour.

## 1. Summary

The gating and evidence machinery is largely sound: content-addressed
approvals, dependency stamps, fail-closed staleness, and the publish guards are
consistent, and several previously reported defects are verifiably fixed with
regression tests. The most important current issue is a **Medium fail-open**:
the fidelity gate accepts an empty QG question set vacuously, because
`judge_fidelity_checked` uses the unguarded `qg_count` rather than the
zero-rejecting `qg_count_or_exit` that produce/pick use. The blast radius is
bounded by the publish guard (which refuses an empty/missing question set), so
it cannot reach a published text, but intermediate phases can complete on a
vacuous gate and misreport PASS. The remaining findings are Low:
reporting/accounting inaccuracies, a typographic defect in nested single
quotes, an indistinguishable audit note for a judgment waiver, discarded return
codes in the deps/polish path, and a pointless retry of a missing-engine
failure. No Critical or High defects were found.

## 2. Findings

### [Medium] Empty QG question set passes the fidelity gate vacuously — `literary_translation/helpers.py:35-44, 593-596`

- **Trigger:** `06_qa/questions-quality.md` exists but has zero `Q\d+\|QG\|`
  lines (malformed, truncated, or emptied after produce/pick), and a phase
  reaches `judge_fidelity_checked` without an entry guard — the polish
  regression/verify path (`helpers.py:902, 960, 1051`).
- **Effect:** `qg_count` returns 0 (including via the bare
  `except Exception: return 0` at `helpers.py:43-44`). `judge_verdict` is
  called with `min_lines=0`, so `n >= min_lines` is trivially true
  (`helpers.py:475`), and with `ids_spec=None` (VERDICT_IDS is reset per phase
  at `cli.py:630` and never set on this path) it returns 0 with no verdict
  lines (`helpers.py:488-489`). The fidelity gate passes without a single real
  verdict; even an empty verdict file "passes."
- **Evidence:** `produce.py:256,747,1001,1073` and `pick.py:76,359` reject an
  empty set via `qg_count_or_exit` (`helpers.py:47-54`);
  `judge_fidelity_checked` (`helpers.py:595,603`) calls bare `qg_count`
  instead. Bounded at publish: `finalise.py:868-875` refuses an empty/missing
  question set ("the regression would pass vacuously"). So this cannot reach a
  published text, but polish/regression can complete on a vacuous gate and
  misreport PASS.
- **Suggested fix/test:** Use `qg_count_or_exit` in `judge_fidelity_checked`
  (or have `judge_verdict` reject `min_lines < 1`). Regression test: an empty
  question file must make the fidelity gate fail, not pass.
- **Confidence:** High (code path verified; the zero-count → vacuous-pass
  chain is direct).

### [Low] The tokens-allow waiver note is indistinguishable in APPROVALS.tsv — `literary_translation/phases/run.py:304, 141`

- **Trigger:** a full-auto `run` (the default) with a pending
  `09_final/tokens-allow.txt`.
- **Effect:** `_auto_approve(ctx, tokens_rel)` (`run.py:304`) uses the default
  note `"auto (e2e)"` (`run.py:141`) — the same note as routine authoring
  auto-approvals. The judgment waiver is indistinguishable in APPROVALS.tsv
  from a routine sign-off; only the runtime waiver summary (`run.py:316-317`)
  flags it. The module docstring (`run.py:12-14`) promises a "distinct
  'auto (e2e, ...)' note" for both contested polish and tokens-allow, but the
  code (and `cli.py:124-125`, `CHANGELOG.md:283`) give tokens-allow the plain
  note. Commit `8bb2a4a`'s message says "distinct notes" (plural).
- **Evidence:** `run.py:141, 304`; `cli.py:124-125`; `CHANGELOG.md:283`;
  tests `test_cli_orchestration.py:4336-4338` (tokens-allow waiver) and
  `4366` (contested gets the distinct note).
- **Suggested fix/test:** Either give tokens-allow a distinct note (e.g.
  `"auto (e2e, tokens-allow)"`) and update CHANGELOG/help/tests, or fix the
  docstring; make the three documents agree.
- **Confidence:** High (doc/code inconsistency verified; audit-trail
  consequence is real but minor).

### [Low] Nested single quotes render the outer opening as U+2019 — `literary_translation/scores.py:5503-5537`

- **Trigger:** literary text with nested single quotes, e.g.
  `'He said 'hello' to her'`, reached on the publish path via `typeset` on
  `09_final/target.next.md` (`finalise.py:919`).
- **Effect:** the span scan pairs the outer opening with the first closable
  quote (the inner opening), producing a span ending in a space followed by an
  alphanumeric; the guard at `scores.py:5528` (`not nxt.isalnum()`) fails, so
  it falls through to the elision branch (`scores.py:5535`) and the outer
  opening becomes U+2019 (`’`) instead of U+2018 (`‘`). Verified in memory:
  `'outer 'inner' tail'` → `’outer ‘inner’ tail’` (outer opening wrong; inner
  `‘inner’` correct).
- **Evidence:** the docstring (`scores.py:5504-5505`) promises "nested quotes
  stay correct." Distinct from the fixed word-internal-apostrophe issue
  (`17f9b51`, `test_scores.py:3795`), which this does not cover. No regression
  test pins the nested case: `test_scores.py:3786`
  (`test_smarten_nested_single_quotes`) only tests a single-level `'madame'`.
- **Suggested fix/test:** Add a regression test for `'He said 'hello' to
  her'`; the scan should skip quotes that open a word (preceded by non-alnum,
  followed by alnum) when looking for a span close, rather than falling through
  to elision.
- **Confidence:** High (confirmed by execution).

### [Low] RUNLOG "this text so far" undercounts for `--out` runs outside `texts/<slug>/` — `literary_translation/cli.py:623, 634, 754`

- **Trigger:** `literary-translation <slug> --out <dir> <phase>` where `<dir>`
  is not under `texts/<slug>/`.
- **Effect:** the run dir is `t = run_dir` (`cli.py:623`), but `textslug` is
  still the slug (`cli.py:634`). RUNLOG rows record the outfile verbatim
  (`call.py:544` → `runlog.py:15`), so the path lacks the `/<slug>/` segment.
  `calls_for_text` matches on the `/{textslug}/` substring (`runlog.py:48`), so
  those calls are not counted; the cumulative "this text so far" line
  (`cli.py:762`) undercounts calls and cost.
- **Evidence:** `cli.py:623` (t=run_dir) vs `cli.py:634` (textslug=slug);
  `runlog.py:48` substring match; `call.py:544` verbatim outfile.
- **Suggested fix/test:** Record the textslug in the RUNLOG row (or match on
  the resolved run dir) and add a test for an `--out` run outside
  `texts/<slug>/`.
- **Confidence:** High.

### [Low] Dep-write and changed-spans return codes discarded; stale review-flags survive a polish re-run — `literary_translation/deps.py:394-397`

- **Trigger / Effect** (three manifestations, one root cause — unchecked
  `checks.run_scores` rc / state not cleared between polish cycles; all
  fail-closed or misleading, none a gate bypass):
  1. `cand_stamp` discards the `dep-write` rc (`deps.py:394-397`; callers
     `helpers.py:886, 906`, `produce.py:948, 971`). A failed stamp write
     surfaces later as a confusing MISSING/STALE rejection rather than at the
     write site. (The seed path does check rc: `authoring_extra.py:333-336`.)
  2. `polish_change_review` discards the `changed-spans` rc
     (`helpers.py:918`); a failure reads as "no changed spans"
     (`helpers.py:924-926`). Advisory-only by design ("never change the exit
     code", `helpers.py:1055-1058`), so no gate impact — but misleading.
  3. `clear_polished_verdicts` (`helpers.py:618-630`) omits `07_fixes/_hot/*`
     from its pattern list, so a stale `{alias_p}.review-flags.md` survives a
     polish re-run; `finalise.py:497-501` reads the survivor into the polish
     report, so a stale change-review can be reported against a re-polished
     text.
- **Suggested fix/test:** Check the `dep-write` rc (abort or warn); add
  `07_fixes/_hot/{alias_p}.review-flags.md` to `clear_polished_verdicts`.
- **Confidence:** High.

### [Low] `judge_call` retries a missing-engine failure and sleeps after the final attempt — `literary_translation/helpers.py:74-88`

- **Trigger:** the `opencode` binary is missing/unlaunchable, so `call.run`
  raises `SystemExit(127)` (`call.py:442-464`: launch failure → rc stays 127 →
  `SystemExit(127)`).
- **Effect:** `judge_call` retries any rc except 124/137 (`helpers.py:80-84`),
  including 127, so a permanently broken toolchain is retried twice with 15s
  sleeps (~30s wasted) and two misleading "attempt failed" messages. It also
  sleeps after the final attempt before returning 1 (`helpers.py:86-88`),
  delaying the failure report by 15s for no benefit.
- **Suggested fix/test:** Don't retry rc=127 (or any launch failure); skip the
  sleep after the last attempt.
- **Confidence:** High.

## 3. Fixed issues checked

- **doctor stale-stamp UnboundLocalError** — fixed. `dp` is now computed
  unconditionally before the STALE branch (`deps.py:362-366`, with a comment
  naming the old bug); regression test
  `test_phases_coverage.py:263` (`test_changed_input_reports_stale_without_unbound_error`).
  Fix commit `5697d07`.
- **First-publish replacement line** — fixed. The "final target replaced"
  audit line is gated on `kept_predecessor` (`finalise.py:1104-1115`); a first
  publish writes "written from" and keeps no backup. Fix commit `9664e5a`;
  tests `test_cli_orchestration.py:2313` (test_67) and `2413, 2515-2525`
  (test_67a).
- **First-publish predecessor-kept line** — fixed. The "unpolished winner
  kept" line is gated on `kept_predecessor` (`finalise.py:1104, 1117-1118`).
  Fix commit `2f32955`; test_67a asserts no predecessor backup and no false
  claim (`test_cli_orchestration.py:2515-2525`).
- **Word-internal apostrophe** (`17f9b51`) — fixed and covered
  (`test_scores.py:3795`); note it is distinct from the nested-quote defect
  above, which it does not cover.

## 4. Coverage gaps and open questions

- **Nested-quote edge is untested.** `test_scores.py:3786`
  (`test_smarten_nested_single_quotes`) is misnamed — it only exercises a
  single-level `'madame'`. No regression test pins `'outer 'inner' tail'`
  (see finding 3).
- **Test-helper note matching is substring-based.** `_auto_approvals` matches
  `"auto (e2e)" in parts[3]` (`test_cli_orchestration.py:4226`), which also
  matches `"auto (e2e, contested)"` rows — the helper cannot distinguish plain
  from contested waivers.
- **Abstain branch is panel-size-conditional.** `judge_verdict` only abstains
  when `len(ctx.roster.judges) >= 3` (`helpers.py:510`). The gate-level
  abstain path is tested (`test_cli_orchestration.py:3064` test_80), but I
  could not confirm the <3-judge case (abort, not abstain) is exercised.
- **Open question (not a finding): `--write-adj` reads confusingly.**
  `verify_polished` passes `"--write-adj", alias_p` (`helpers.py:735`), but
  `--write-adj` is `action="store_true"` (`scores.py:4688`), so `alias_p` is
  correctly consumed as the positional `aliases` (`scores.py:4695`) — the
  behaviour is correct, just easy to misread as passing a value to a valueless
  flag. No demonstrated failure.
- **No live-run certification.** Per AGENTS.md, no live text run is certified
  by CI; this review is static + mocked-suite reasoning only.

## 5. Review limits

- Read-only inspection of the working tree at `1130db5` (clean). No files
  edited, no tests run, no pipeline or model calls made.
- The nested-quote behaviour (finding 3) was confirmed by exercising the pure
  `_smarten_singles` function in memory (read-only string computation); no
  project artefacts were touched.
- Line numbers are from the current tree at `1130db5`.
- This review focuses on software correctness and engineering quality, not
  literary quality. Previously reported issues were re-checked against the
  current code (several are fixed and covered by regression tests, per section
  3); no fixed issue is repeated as an active finding.