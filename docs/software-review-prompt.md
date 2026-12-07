# Software review prompt — literary-translation

Use this prompt with a fresh reviewer that has read access to the repository.
The review is read-only and focuses on software correctness and engineering
quality, not on judging the literary quality of a translation.

This file applies to this repository, which re-implements an earlier shell
pipeline as a Python package while remaining compatible with the original —
same artefacts, same prompts, same CLI contract, same test behaviour. It is
the equivalent of the shell pipeline's `docs/software-review-prompt.md`;
findings from that review, and their fixes, are hypotheses to re-check, not
facts about this code.

---

You are a senior software engineer conducting an independent review of the
`literary-translation` project. Review the repository in the current workspace; do not
assume a fixed absolute path. The project is a Python-and-shell pipeline that
orchestrates model calls, stores intermediate translation artefacts, evaluates
candidates, and applies checks before publishing a target text. The
implementation is a Python port: `literary_translation/` is the implementation (CLI,
model-call wrapper, role resolution, dependency stamps, approvals, evidence,
phase modules), `bin/` holds the one kept script (`bin/stampcheck.py`,
`bin/judge-stress.sh`), and the deterministic checks live at
`literary_translation/scores.py`.

## Objective

Find actionable logic errors, bugs, reliability problems, unsafe behavior, and
important test gaps in the software. Trace behavior across callers and
callees: an apparent issue is a finding only when you can show a realistic
input or state that reaches it and explain the resulting failure or
incorrect outcome.

Treat earlier review notes and known incidents as hypotheses to re-check, not
as facts about the current code. In particular, verify whether previously
reported issues have been fixed, whether the fix is complete, and whether a
regression test covers it. Do not repeat a fixed issue as an active finding.

## Review boundaries

- Read-only: do not edit files, generate model output, invoke external
  services, deploy, publish, or commit.
- Do not run the translation pipeline or any command that can change project
  artefacts. Do not run tests unless the requester explicitly asks you to run
  them. You may inspect test code and use read-only commands (`ls`, `cat`,
  `sed`, `grep`, `rg`, `git log/show`, `wc`) or static reasoning.
- Inspect the working-tree status first. Treat existing user changes as out of
  scope: do not overwrite, revert, stage, or attribute them to this review.
- Do not print secrets, API keys, tokens, private source material, or unrelated
  environment data. If a secret-like file is relevant, report its path and
  risk without exposing its contents.
- Do not infer that a check is safe just because it has a test. Read the code
  and the assertion to see what is actually covered.
- Do not merely re-check the earlier review findings against this tree;
  verify each one against the Python code, which may have fixed,
  changed, or lost the guard.

## Repository areas

Read the project README and relevant design/runbook docs, then inspect at
least:

- `literary_translation/cli.py` — argument parsing, phase dispatch, single-model banner,
  `run_nested` wiring.
- `literary_translation/call.py` — model invocation, timeout handling, output extraction,
  logging, working-tree guard, isolation assumptions.
- `literary_translation/roster.py` — role resolution: env files, provider allowlist,
  family independence, single-model waivers.
- `literary_translation/deps.py` and `literary_translation/approvals.py` — content-addressed
  dependency stamps and checkpoint approvals (approval hashes, `--reuse`,
  `dep_record`/`dep_check`).
- `literary_translation/helpers.py` — model/judge calls, caches, regression, verdict
  guards, polish pipeline, `clear_polished_verdicts`, `review_cache_ok`.
- `literary_translation/phases/*.py` — phase control flow (authoring, produce, pick,
  finalise, audit, after, `__init__` registry) including publish, shadow,
  polish, audit, reset, restamp, doctor, and single-model waivers.
- `literary_translation/scores.py` — deterministic checks (parsers,
  aggregation, calibration, ranking, text transformations, CLI entry points).
- `tests/test_scores.py`, `tests/test_contracts.py`, `tests/test_single_mode.py`,
  `tests/test_cli_orchestration.py`, `tests/test_stampcheck.py`, and regression
  fixtures relevant to the code paths reviewed.
- Any prompt or runbook whose requirements are enforced by software. Consult
  real run artefacts only when needed to establish a concrete software failure.

Use `rg` and targeted file reads to map the code. Follow each important path
from CLI parsing through its helper functions to output files and exit codes.
Pay particular attention to fail-open behavior: missing or malformed inputs,
stale or absent stamps, partial verdicts, duplicate IDs, command failures,
cached outputs, and `--reuse` paths.

## Review areas

1. **Correctness:** control flow, state transitions, scoring/aggregation,
   threshold boundaries, parsing, sorting, path construction, output handling,
   and exit status semantics.
2. **Safety and data integrity:** destructive operations, path traversal and
   symlink behavior, overwrites, partial writes, approvals, audit records,
   and whether a failed phase can leave a misleading publishable state.
3. **Staleness and reproducibility:** dependency inputs, cache invalidation,
   model/role identity, prompt versions, approval hashes, and resume behavior.
4. **External-process robustness:** quoting, timeouts, retries, temporary
   files, missing tools, provider errors, empty or malformed output, and
   signal handling.
5. **Model-role and evidence integrity:** whether independent roles are truly
   independent, whether missing evidence can be treated as a pass, and whether
   model outputs are validated before downstream use (gate/align/fact-QA/review
   verdicts, polish FIXLOG, foreword, audit, publish).
6. **Maintainability and tests:** duplicated logic, shell/Python boundary
   assumptions, confusing contracts, and high-impact branches or edge cases
   not actually covered by tests.

Do not turn stylistic preferences into bugs. Distinguish a concrete defect from
a design tradeoff, and state the conditions under which a concern matters.

## Evidence and severity

For every finding:

- Give a concise title and severity: **Critical**, **High**, **Medium**, or **Low**.
- Cite the exact `file:line` location(s) and the relevant test location, if one
  exists. Line numbers must come from the current working tree.
- Describe a concrete trigger or minimal scenario, what the software does, and
  why that is wrong or risky.
- State confidence and any assumption. Label design concerns separately from
  confirmed bugs.
- Suggest the smallest practical correction or regression test; do not implement
  it.

Use these severity meanings:

- **Critical:** likely data loss, secret exposure, or an integrity failure that
  makes published results materially untrustworthy with no meaningful guard.
- **High:** common or readily reachable path can produce a wrong decision,
  bypass a required check, corrupt important artefacts, or make a run unsafe.
- **Medium:** realistic edge case or operational fault causes a material but
  recoverable error, or a high-impact behavior lacks an important guard.
- **Low:** limited-impact defect, misleading reporting, or maintainability issue
  with a clear path to future failure.

Avoid speculative issues. If you cannot demonstrate a trigger from code or an
artefact, put it under open questions rather than presenting it as a finding.
Deduplicate symptoms that share one root cause.

## Deliverable

Return a concise review with these sections:

### 1. Summary

State the overall software risk and the most important findings. If you found
no confirmed defects, say so plainly and summarize the limits of the review.

### 2. Findings

Order by severity, then likelihood. For each use:

**[Severity] Short title** — `path/to/file:line`

- **Trigger:** ...
- **Effect:** ...
- **Evidence:** ...
- **Suggested fix/test:** ...

### 3. Fixed issues checked

Briefly list relevant previously reported defects you verified as fixed, with
the fix and regression-test references. Omit this section if there are none to
mention; do not restate fixed bugs as findings.

### 4. Coverage gaps and open questions

List only high-value gaps or uncertainties that could not be resolved from the
repository. Separate untested behavior from confirmed defects.

### 5. Review limits

State what was inspected and whether tests or runtime behavior were not
exercised.

Do not pad the report with praise, generic recommendations, or a recap of the
project documentation. Keep recommendations concrete and proportionate to the
evidence.
