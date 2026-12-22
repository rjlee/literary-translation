"""Shared orchestration helpers (model calls, verdict guards, regression)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import checks, deps, approvals, call, scores

_INVENT_MARK_RE = re.compile(r"\*\*([^*]+)\*\*")


def glossary_marks_invent(glossary_text):
    """True iff the glossary marks a bold item as invent-worthy.

    The mark is scores.line_marks_invent (the verb, un-negated) plus a bold
    name; importing the rule keeps this hint and the inventions check in step.
    A line that forbids invention ("keep as is; no invented address forms")
    is not a mark, so a run does not chase a table the glossary has ruled out.
    """
    for line in glossary_text.splitlines():
        if scores.line_marks_invent(line) and _INVENT_MARK_RE.search(line):
            return True
    return False


RX_FID = r"^Q[0-9]+\s*\|\s*(Yes|No|Maybe)"
RX_ALIGN = r"^S[0-9]+\s*\|\s*(OK|MISSING|CHANGED)"
RX_PAIR = r"^WINNER\s*\|\s*(A|B|TIE)\s*$"
RX_REVIEW = r"^C[0-9]+\s*\|\s*(OK|ADDED|OVERCORRECTED|LOST)\b"


def qg_count(qfile):
    try:
        n = 0
        with open(qfile, encoding="utf-8") as fh:
            for line in fh:
                if re.match(r"^Q\d+\|QG\|", line):
                    n += 1
        return n
    except Exception:
        return 0


def qg_count_or_exit(ctx, qfile):
    """QG count for a question file; a zero count is an empty/broken question
    set, which would pass gate and pick vacuously — refuse loudly."""
    n = qg_count(qfile)
    if n < 1:
        print(f"no QG questions in {qfile} - run qlist (or fix the question set) first", file=sys.stderr)
        raise SystemExit(1)
    return n


def count_md(dir_path):
    import glob
    try:
        return len([p for p in glob.glob(str(dir_path / "*.md")) if Path(p).is_file()])
    except Exception:
        return 0


def _roster_fallback(ctx):
    """The configured fallback model id, or '' (never a truthy mock/object)."""
    fb = getattr(getattr(ctx, "roster", None), "judge_fallback", "")
    return fb if isinstance(fb, str) else ""


def _prompt_label(prompt):
    text = str(prompt or "").replace("\\", "/")
    name = text.rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else name


def _is_provider_refusal(rc):
    """True for the provider refusals callers must not retry or treat as a
    verdict: content filter (76) and repeated unexpected end of response (77)."""
    return rc in (call.CONTENT_FILTER_EXIT, call.PROVIDER_INVALID_OUTPUT_EXIT)


def _refusal_why(rc):
    if rc == call.PROVIDER_INVALID_OUTPUT_EXIT:
        return "repeated provider invalid-output refusal"
    return "provider content filter refusal"


def _fallback_header(judge, fallback_model, prompt, why="provider content filter refusal"):
    return (f"# judge-fallback: {fallback_model} answered for {judge} on "
            f"{_prompt_label(prompt)} after {why}")


def _prepend_fallback_header(outfile, judge, fallback_model, prompt,
                             why="provider content filter refusal"):
    p = Path(outfile)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return
    if any(line.startswith("# judge-fallback:") for line in text.splitlines()):
        return
    header = _fallback_header(judge, fallback_model, prompt, why)
    try:
        p.write_text(header + "\n" + text, encoding="utf-8")
    except OSError:
        pass


def _existing_fallback_why(path):
    """The refusal wording already recorded in a verdict's provenance header
    (so a missing-ID retry does not prepend a second, differently-worded one)."""
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("# judge-fallback:") and " after " in line:
                return line.split(" after ", 1)[1].strip()
    except OSError:
        pass
    return "provider content filter refusal"


def _record_fallback_sidecar(outfile, judge, fallback_model, prompt,
                             why="provider content filter refusal"):
    """Provenance for evidence files that are themselves attached to a later
    model call (fact-QA answers, backtranslations): a comment line inside those
    files would be read as text by the next call, so keep it alongside instead."""
    try:
        sidecar = Path(str(outfile) + ".fallback.txt")
        line = _fallback_header(judge, fallback_model, prompt, why) + "\n"
        if sidecar.is_file() and line in sidecar.read_text(encoding="utf-8", errors="replace"):
            return
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        with open(sidecar, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def factqa_exit_code(rc):
    """The exit code a failed factqa_checked should propagate: refusals and
    quota stops keep their distinct code; an incomplete answer is 1."""
    if rc in (call.QUOTA_EXIT, call.CONTENT_FILTER_EXIT, call.PROVIDER_INVALID_OUTPUT_EXIT):
        return rc
    return 1


def _has_fallback_header(path):
    try:
        return "# judge-fallback:" in Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def call_with_fallback(ctx, model, prompt, outfile, *attachments,
                       reasoning_effort=None, purpose=None):
    """One evidence call (backtranslate/fact-QA chain) with the same provider-
    refusal fallback as judge_call: no retry of the refused model, one fallback
    attempt if configured, and a provenance header on the output file. Other
    failures are re-raised unchanged."""
    try:
        call.run(ctx, model, prompt, outfile, *attachments,
                 reasoning_effort=reasoning_effort, purpose=purpose)
        return 0
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
        fb = _roster_fallback(ctx)
        if not _is_provider_refusal(rc) or not fb or fb == model:
            if _is_provider_refusal(rc):
                print(f"call_with_fallback: {model} refused ({_refusal_why(rc)}) on "
                      f"'{_prompt_label(prompt)}' - no JUDGE_FALLBACK_MODEL configured; "
                      f"not retrying", file=sys.stderr)
            raise
        print(f"call_with_fallback: {model} refused ({_refusal_why(rc)}) on "
              f"'{_prompt_label(prompt)}'; fallback judge {fb} answering", file=sys.stderr)
        try:
            call.run(ctx, fb, prompt, outfile, *attachments,
                     reasoning_effort=reasoning_effort, purpose="judge-fallback")
        except SystemExit as e2:
            rc2 = e2.code if isinstance(e2.code, int) and e2.code > 0 else 1
            if _is_provider_refusal(rc2):
                print(f"call_with_fallback: fallback judge {fb} was also refused "
                      f"({_refusal_why(rc2)}) on '{_prompt_label(prompt)}' - not retrying",
                      file=sys.stderr)
            raise
        _record_fallback_sidecar(outfile, model, fb, prompt, _refusal_why(rc))
        return 0


def _retry_sleep_seconds(name, default=15):
    """Seconds to wait before the next attempt, from the ``name`` env knob.

    A malformed value must not crash the retry sequence: the failed attempt has
    already spent a model call, and the operator should get a verdict path, not
    a ValueError traceback. Warn and fall back to the default, the way
    qa_reasoning_effort treats an invalid level. JUDGE_RETRY_SLEEP is an
    allowlisted env-file knob; MODEL_RETRY_SLEEP is reachable via shell export.
    """
    raw = os.environ.get(name, "")
    if not raw.strip():
        return default
    try:
        seconds = int(raw)
    except ValueError:
        seconds = -1
    if seconds < 0:
        print(f"{name}='{raw}' is not a whole number of seconds - sleeping {default}s "
              f"instead", file=sys.stderr)
        return default
    return seconds


def judge_call(ctx, judge, prompt, outfile, *attachments, reasoning_effort=None, purpose=None,
               prefer_fallback=False):
    """judge_call <judge> <prompt> <outfile> [attachments...]

    The budget is the call wrapper's job (the same policy as the shell's generic runner): the
    call site must not compute its own timeout, or the one copy that forgets is the
    one that kills the call.

    ``purpose`` labels the RUNLOG row for this attempt; the default marks the
    wrapper's own second attempt as a retry, and an outer retry loop passes
    "retry" itself so a re-buy is visible in the log instead of hiding under
    ``purpose=call``.

    A provider content-filter refusal is classified by ``call.run`` as
    ``CONTENT_FILTER_EXIT`` (76); repeated unexpected end of response as
    ``PROVIDER_INVALID_OUTPUT_EXIT`` (77). Neither is retried on the same
    model; if the roster carries ``JUDGE_FALLBACK_MODEL``, that independent
    model answers this call once instead, and the verdict file records the
    substitution in a ``# judge-fallback:`` header. ``prefer_fallback`` lets
    a verdict retry (missing IDs) go straight to the fallback after the
    primary was refused."""
    import os
    m = ctx.roster.engine_model(judge)
    fb = _roster_fallback(ctx)

    def _fallback(why="provider content filter refusal"):
        if not fb or fb == m:
            return None
        try:
            call.run(ctx, fb, prompt, outfile, *attachments,
                     reasoning_effort=reasoning_effort, purpose="judge-fallback")
            _prepend_fallback_header(outfile, judge, fb, prompt, why)
            print(f"judge_call: {judge} ({m}) was refused on '{_prompt_label(prompt)}' "
                  f"({why}); fallback judge {fb} answered {Path(str(outfile)).name}",
                  file=sys.stderr)
            return 0
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
            if _is_provider_refusal(rc):
                print(f"judge_call: fallback judge {fb} was also refused on "
                      f"'{_prompt_label(prompt)}' ({_refusal_why(rc)}) - not retrying",
                      file=sys.stderr)
            else:
                print(f"judge_call: fallback judge {fb} failed on '{_prompt_label(prompt)}' "
                      f"(exit {rc})", file=sys.stderr)
            return rc

    if prefer_fallback:
        rc = _fallback(_existing_fallback_why(outfile))
        if rc is not None:
            return rc

    for try_ in (1, 2):
        try:
            call.run(ctx, m, prompt, outfile, *attachments, reasoning_effort=reasoning_effort,
                     purpose=purpose or ("retry" if try_ > 1 else None))
            return 0
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
            if rc == 124 or rc == 137:
                # A timeout is the model's own budget verdict, not a transient
                # failure: return immediately, never buy the same budget twice.
                print(f"judge_call: {judge} hit its timeout on '{prompt}' - not retrying the same budget", file=sys.stderr)
                return rc
            if rc == 127:
                # A launch failure (missing/unlaunchable toolchain) is an
                # environment fault, not a transient one: retrying buys the
                # same broken launch twice (review 2026-12-08, finding 6).
                print(f"judge_call: {judge} could not launch the engine (rc=127) - not retrying a broken toolchain", file=sys.stderr)
                return rc
            if rc == call.QUOTA_EXIT:
                # A quota refusal is a stop: the second attempt meets the same
                # wall and only delays the phase's honest exit.
                print(f"judge_call: {judge} was refused on '{prompt}' - the provider quota is exhausted; not retrying", file=sys.stderr)
                return rc
            if _is_provider_refusal(rc):
                # The same input is refused deterministically; do not re-buy it.
                print(f"judge_call: {judge} was refused ({_refusal_why(rc)}) on "
                      f"'{_prompt_label(prompt)}' - not retrying", file=sys.stderr)
                if fb and fb != m:
                    rcf = _fallback(_refusal_why(rc))
                    if rcf is not None:
                        return rcf
                else:
                    print("judge_call: no JUDGE_FALLBACK_MODEL configured - this call has no "
                          "verdict; set an independent fallback judge or resolve the input",
                          file=sys.stderr)
                return rc
            print(f"judge_call: {judge} attempt {try_} failed", file=sys.stderr)
            if try_ < 2:
                import time
                time.sleep(_retry_sleep_seconds("JUDGE_RETRY_SLEEP"))
    return 1


# Documented Inkling 2 Mini reasoning_effort levels (see the model card):
# none=0.0, minimal=0.1, low=0.2, medium=0.7, high=0.9 (default), xhigh/max=0.99.
# opencode only exposes these named levels, so the knob validates against them.
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def qa_reasoning_effort():
    """The reasoning effort QA-phase evidence calls are pinned to, or None.

    Phase-scoped knob: ``LT_QA_REASONING_EFFORT=<level>`` pins fact-QA, the
    fidelity/gate/align verdicts and the polish-review/polish-regression
    judges to that documented effort; producer and critique calls keep the
    model's own default, and the sensitivity-critical phases -- calib,
    calib-align and the pairs judgment -- pass ``False`` and stay at full
    thinking (a missed planted fault or a wrong pick must never silently
    become a medium-effort miss). Empty (the default) keeps today's behaviour
    -- the model's own default, high (0.9) for Inkling 2 Mini.

    A pinned lighter-than-high call (none/minimal/low/medium) also gets the
    reduced budget LT_TIMEOUT_QA (default 300s) rather than the 900s thinking
    budget.

    Values that preserve the approved verdicts are medium and higher on the QA
    prompt shape (direct-POST verified: medium reproduces the approved artifacts,
    while minimal/low miss a real translation drift). Measured through opencode
    on this engine (2026-12-07), medium is NOT a usable speed knob on the gate
    shape: the agent system prompt inflates generation past the provider's
    40960-output cap and the call dies at the 300s reduced budget, while the
    direct-POST ~14k-token advantage does not survive the opencode wrapper.
    Treat this knob as an explicit experiment; the default is full thinking
    (no pin), which is the proven path. An invalid level warns and is ignored.
    """
    import os
    import sys
    v = (os.environ.get("LT_QA_REASONING_EFFORT") or "").strip().lower()
    if not v:
        return None
    if v not in REASONING_EFFORTS:
        print(f"call: invalid LT_QA_REASONING_EFFORT '{v}' (expected one of "
              f"{'|'.join(REASONING_EFFORTS)}) - keeping the default", file=sys.stderr)
        return None
    return v


def model_call(ctx, model, prompt, outfile, *attachments, reasoning_effort=None, purpose=None):
    """model_call <model> <prompt> <outfile> [attachments...]

    ``purpose`` labels the RUNLOG row; see judge_call for the retry-label rule."""
    import os
    for try_ in (1, 2, 3):
        try:
            call.run(ctx, model, prompt, outfile, *attachments, reasoning_effort=reasoning_effort,
                     purpose=purpose or ("retry" if try_ > 1 else None))
            return 0
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
            if rc == 124 or rc == 137:
                # A timeout is the model's own budget verdict, not a transient
                # failure: return immediately, never buy the same budget twice.
                print(f"model_call: {model} hit its timeout on '{prompt}' - not retrying the same budget; raise LT_TIMEOUT_JUDGE_HEAVY_S or use a faster model", file=sys.stderr)
                return rc
            if rc == 127:
                # A launch failure is an environment fault, not a transient
                # one: retrying buys the same broken launch twice (finding 6).
                print(f"model_call: {model} could not launch the engine (rc=127) - not retrying a broken toolchain", file=sys.stderr)
                return rc
            if rc == call.QUOTA_EXIT:
                # A quota refusal is a stop, not a failure: retrying it spends
                # the next window's budget on the same wall.
                print(f"model_call: {model} was refused on '{prompt}' - the provider quota is exhausted; not retrying", file=sys.stderr)
                return rc
            if _is_provider_refusal(rc):
                # A content-filter/truncation refusal is deterministic on the
                # same input: retrying only spends calls and hides the real cause.
                print(f"model_call: {model} was refused on "
                      f"'{_prompt_label(prompt)}' ({_refusal_why(rc)}) - not retrying",
                      file=sys.stderr)
                return rc
            print(f"model_call: {model} attempt {try_} failed for {prompt}", file=sys.stderr)
            if try_ < 3:
                import time
                time.sleep(_retry_sleep_seconds("MODEL_RETRY_SLEEP"))
    return 1


# A question list is either the numbered "N. text" form or "Qn: text". Both
# carry exactly one leading ID, so one capture keeps the subset helpers generic.
_QUESTION_LINE_RX = re.compile(r"^\s*(?:Q)?(\d+)\s*(?:[:.)]|\|)\s*")
_QG_LINE_RX = re.compile(r"^Q(\d+)\s*\|")
_SENTENCE_LINE_RX = re.compile(r"^S(\d+)\s*:")
_FACTQA_RECORD_RX = {
    "answer": re.compile(r"^Q(\d+)\s*:"),
    "compare": re.compile(r"^Q(\d+)\s*\|\s*(?:SAME|DIFF)\s*\|", re.I),
}
_VERDICT_SOURCE_RX = {"qg": _QG_LINE_RX, "sentence": _SENTENCE_LINE_RX}
_VERDICT_RECORD_RX = {
    "qg": re.compile(r"^Q(\d+)\s*\|"),
    "sentence": re.compile(r"^S(\d+)\s*\|"),
}


def _ids_in(path, rx):
    """Integer IDs in file order (duplicates preserved)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        m = rx.match(line.strip())
        if m:
            out.append(int(m.group(1)))
    return out


def _subset_file(src, dest, ids, rx):
    """Write only the records of src whose ID is in ids, in source order."""
    want = {int(i) for i in ids}
    try:
        lines = Path(src).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    kept = []
    for line in lines:
        m = rx.match(line.strip())
        if m and int(m.group(1)) in want:
            kept.append(line)
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return str(dest)


def _merge_records(dest, fresh, ids, rx):
    """Splice a retry's records for ids into dest, replacing any old record for
    the same ID and keeping the file sorted by ID.

    Replacing matters for a malformed status line: check-ids calls that ID
    missing, and appending would leave the broken line behind as a repeat.
    Returns how many requested records the retry actually supplied."""
    want = {int(i) for i in ids}
    got = {}
    try:
        fresh_lines = Path(fresh).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        fresh_lines = []
    for line in fresh_lines:
        m = rx.match(line.strip())
        if m and int(m.group(1)) in want:
            got[int(m.group(1))] = line
    kept = []
    try:
        dest_lines = Path(dest).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        dest_lines = []
    for line in dest_lines:
        m = rx.match(line.strip())
        if m and int(m.group(1)) in want:
            continue
        kept.append(line)
    records, other = [], []
    for line in kept + list(got.values()):
        m = rx.match(line.strip())
        if m:
            records.append((int(m.group(1)), line))
        elif line.strip() and line not in other:
            if line.startswith("# judge-fallback:") and any(
                    o.startswith("# judge-fallback:") for o in other):
                continue
            other.append(line)
    records.sort(key=lambda t: t[0])
    # Non-record lines (notably a "# judge-fallback:" provenance header) stay
    # above the records and are not duplicated across a retry merge.
    body = other + [line for _n, line in records]
    Path(dest).write_text("\n".join(body) + ("\n" if body else ""), encoding="utf-8")
    return len(got)


def _missing_ids(stdout, label):
    """IDs check-ids reported missing, or [] when the failure needs a full
    retry (repeated or unexpected records cannot be repaired by splicing)."""
    if re.search(r"^(?:repeated|unexpected):", stdout, re.M):
        return []
    m = re.search(r"^missing:\s*(.+)$", stdout, re.M)
    if not m:
        return []
    return sorted({int(n) for n in re.findall(rf"{label}(\d+)", m.group(1))})


def factqa_checked(ctx, model, prompt, out, kind, questions, *attachments,
                   reasoning_effort=None, ids=None):
    """factqa_checked <model> <prompt> <out> <answer|compare> <questions> [attachments...]

    ``ids`` restricts the call to those question numbers: the questions file and
    the answer sheets are filtered, and the output is validated against the
    filtered list. ``factqa-all`` uses it for the second comparison pass, where
    only the questions the first pass marked DIFF need a second opinion.

    A retry after an incomplete response asks only for the missing IDs and
    splices the result into the existing file. A full re-ask re-buys every
    answer already produced; one dropped record is not a reason to pay for the
    whole sheet again.
    """
    want = sorted({int(i) for i in ids}) if ids is not None else None
    if want is not None and not want:
        return 0
    rec_rx = _FACTQA_RECORD_RX[kind]
    with tempfile.TemporaryDirectory(prefix="factqa-retry-") as td:
        td = Path(td)

        def inputs(sel):
            """Questions file and attachments for a call restricted to sel."""
            if sel is None:
                return questions, list(attachments)
            qsrc = _subset_file(questions, td / f"questions-{len(sel)}.md", sel,
                                _QUESTION_LINE_RX)
            atts = list(attachments)
            if kind == "answer" and atts:
                # The first attachment is the questions list.
                atts[0] = qsrc
            elif kind == "compare":
                # The attachments ARE ANSWERS-A and ANSWERS-B; the comparator
                # iterates ANSWERS-A, so both sheets must be filtered or it
                # answers every ID in A (and calls the absent B "DIFF").
                for k in (0, 1):
                    if k < len(atts):
                        atts[k] = _subset_file(atts[k], td / f"answers-{k}-{len(sel)}.md",
                                               sel, _FACTQA_RECORD_RX["answer"])
            return qsrc, atts

        expected_src, _ = inputs(want)
        current = want
        fb = _roster_fallback(ctx)
        fallback_active = False
        fallback_why = "provider content filter refusal"
        for try_ in (1, 2, 3):
            qsrc, atts = inputs(current)
            # A restricted retry writes to a scratch file and splices; a full
            # retry (current is None) rebuilds the whole sheet, so it writes
            # straight to out after the broken file was removed.
            target = out if try_ == 1 or current is None else str(td / f"retry-{try_}.md")
            active_model = fb if (fallback_active and fb and fb != model) else model
            try:
                try:
                    call.run(ctx, active_model, prompt, target, *atts,
                             reasoning_effort=reasoning_effort,
                             purpose="judge-fallback" if active_model != model
                             else ("retry" if try_ > 1 else None))
                    if active_model != model:
                        _record_fallback_sidecar(out, model, fb, prompt, fallback_why)
                except SystemExit as e:
                    rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
                    if (_is_provider_refusal(rc) and not fallback_active
                            and fb and fb != model):
                        fallback_why = _refusal_why(rc)
                        print(f"factqa_checked: {active_model} was refused on "
                              f"'{_prompt_label(prompt)}' ({fallback_why}); trying "
                              f"fallback judge {fb}", file=sys.stderr)
                        try:
                            call.run(ctx, fb, prompt, target, *atts,
                                     reasoning_effort=reasoning_effort,
                                     purpose="judge-fallback")
                            _record_fallback_sidecar(out, model, fb, prompt,
                                                     fallback_why)
                            fallback_active = True
                        except SystemExit as e2:
                            rc2 = e2.code if isinstance(e2.code, int) and e2.code > 0 else 1
                            if _is_provider_refusal(rc2):
                                print(f"factqa_checked: fallback judge {fb} was also refused "
                                      f"on '{_prompt_label(prompt)}' "
                                      f"({_refusal_why(rc2)}) - not retrying", file=sys.stderr)
                            Path(out).unlink(missing_ok=True)
                            return rc2
                    else:
                        raise
                # A model sometimes drops the newline between two records; recover them
                # before validating, or a complete answer reads as a missing one.
                if kind == "answer":
                    checks.run_scores("split-embedded", [target, r"Q[0-9]+\s*:",])
                elif kind == "compare":
                    checks.run_scores("split-embedded", [target, r"Q[0-9]+\s*\|"])
                if target != out:
                    _merge_records(out, target, current, rec_rx)
                if checks.run_scores("check-ids", [out, f"{kind}:{expected_src}"]) == 0:
                    return 0
                stdout = checks.run_scores_quiet("check-ids", [out, f"{kind}:{expected_src}"])
                print(f"factqa_checked: {prompt} output incomplete for {Path(out).name} (attempt {try_})", file=sys.stderr)
                if stdout:
                    print(stdout, file=sys.stderr)
                missing = _missing_ids(stdout, "Q")
                if missing:
                    current = missing
                    continue
                # Repeats/extra records cannot be repaired by splicing: ask for
                # the whole (filtered) set again.
                Path(out).unlink(missing_ok=True)
                current = want
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) and e.code > 0 else 1
                if rc == 124 or rc == 137:
                    # A timeout is the model's own budget verdict, not a transient
                    # failure: return immediately, never buy the same budget twice.
                    print(f"factqa_checked: {prompt} timed out for {Path(out).name}", file=sys.stderr)
                    return rc
                if _is_provider_refusal(rc):
                    # The provider refused this input; retrying the same sheet is
                    # wasted spend. Return the distinct stop code so callers can
                    # report a refusal, not an incomplete answer.
                    print(f"factqa_checked: {prompt} was refused for {Path(out).name} "
                          f"({_refusal_why(rc)}) - not retrying", file=sys.stderr)
                    Path(out).unlink(missing_ok=True)
                    return rc
                print(f"factqa_checked: {prompt} call failed for {Path(out).name} (attempt {try_})", file=sys.stderr)
                if try_ == 1:
                    # Nothing usable was written; a later attempt must build the
                    # whole (filtered) sheet, not splice into a missing file.
                    Path(out).unlink(missing_ok=True)
                    current = want
        Path(out).unlink(missing_ok=True)
    return 1


def pass1_draft(ctx):
    """The pass-1 draft for the text's first producer (``draft-{engine}.md``).

    ``pass1`` writes ``04_pass1/draft-{engine}.md`` per producer, so a literal
    ``draft-bp.md`` would only match a producer whose short name is literally
    ``bp`` (the long-standing default-named one). Resolve it from the roster
    instead; returns None when no producer draft exists.
    """
    for eng in ctx.roster.producers:
        if not eng:
            continue
        draft = ctx.t / "04_pass1" / f"draft-{eng}.md"
        if draft.is_file():
            return draft
    return None


def factqa_guard(ctx, src, brief, *candidates):
    """Refuse to use a fact-QA chain whose recorded inputs no longer match."""
    t = ctx.t

    # 1. The agreement chain's own stamp. The shared-input check below cannot
    # see a hand-edited answers-source*.md, an edited unverified list (the file
    # the regression consumes) or a swap of FACTQA_AGREE_MODEL - so the share
    # chain is verified too. Its stamp records the agreement judge's identity
    # alongside the files. When the chain has evidence but no stamp, the only
    # honest action is to re-run it (the Tier B fail-closed policy).
    fq = t / "06_qa" / "factqa"
    share = t / ".deps" / "factqa-share.json"
    # The unverified list is the one file the regression consumes, so a text
    # carrying it must carry the stamp that describes it. answers-source*.md
    # alone is intermediate state (the legacy chain, pre-stamp runs) and stays
    # fail-open, matching the shell's deliberate old-run policy.
    if not share.is_file():
        if (fq / "answers-source.unverified").is_file():
            print("STALE: fact-QA agreement-chain evidence exists but has no stamp; re-run the phase that produced it", file=sys.stderr)
            print(f"  re-run: literary-translation {ctx.textslug} factqa-all", file=sys.stderr)
            return 1
    else:
        share_list = [str(fq / "answers-source.md"),
                      str(fq / "answers-source2.md"),
                      str(ctx.root / "prompts" / "factqa-source-agree.md"),
                      str(fq / "answers-source.unverified"),
                      str(t / ".deps" / "engines-factqa-share.txt")]
        if checks.run_scores("dep-check", [str(share)] + share_list + ["--exact"]) != 0:
            print("STALE: the fact-QA agreement chain does not match its stamp; re-run the phase that produced it", file=sys.stderr)
            out = checks.run_scores_quiet("dep-check", [str(share)] + share_list + ["--exact"])
            if out:
                print("\n".join(f"  {line}" for line in out.splitlines()), file=sys.stderr)
            print(f"  re-run: literary-translation {ctx.textslug} factqa-all", file=sys.stderr)
            return 1
        # The recorded roster is only as fresh as the file written at record time;
        # verify the live roster too (the shell re-hashes a freshly-written file).
        if not deps._roster_ok(share, ctx, "factqa-share"):
            print("STALE: the fact-QA agreement chain was judged under a different roster; re-run factqa-all", file=sys.stderr)
            return 1

    # 2. The shared chain's own stamp. Shared inputs only. A candidate is not an
    # input of another candidate's chain: per-candidate files are validated
    # before reuse, so staging a repair does not throw away the answers already
    # computed for everyone else. The roster path is passed like the shell does:
    # a stamp that predates it fails as "unstamped".
    stamp = ctx.t / ".deps" / "factqa.json"
    deps_list = [str(src), str(brief),
                 str(ctx.root / "prompts" / "factqa-questions.md"),
                 str(ctx.root / "prompts" / "factqa-answer.md"),
                 str(ctx.root / "prompts" / "factqa-compare.md"),
                 str(ctx.root / "prompts" / "backtranslate.md"),
                 str(ctx.root / "prompts" / "factqa-source-agree.md"),
                 str(ctx.t / ".deps" / "engines-factqa.txt")]
    if not stamp.is_file():
        # Fail-open for old runs (the shell's deliberate cache policy); an
        # existing stamp that no longer matches is a refusal.
        return 0
    if checks.run_scores("dep-check", [str(stamp)] + deps_list + ["--exact"]) != 0:
        print("STALE: the fact-QA chain predates the current source, brief, prompts or roster", file=sys.stderr)
        out = checks.run_scores_quiet("dep-check", [str(stamp)] + deps_list + ["--exact"])
        if out:
            print("\n".join(f"  {line}" for line in out.splitlines()), file=sys.stderr)
        print(f"  re-run: literary-translation {ctx.textslug} factqa-all", file=sys.stderr)
        return 1
    # The recorded roster is only as fresh as the file written at record time;
    # verify the live roster too (the shell re-hashes a freshly-written file).
    if not deps._roster_ok(stamp, ctx, "factqa"):
        print("STALE: the fact-QA chain was judged under a different roster; re-run factqa-all", file=sys.stderr)
        return 1
    return 0


VERDICT_IDS = None  # module-global, mirrors the shell's VERDICT_IDS env var


def judge_verdict(ctx, judge, prompt, outfile, rx, min_lines, *attachments, verdict_ids=None, abstain_q=None, reasoning_effort=None, purpose=None):
    """judge_verdict <judge> <prompt> <outfile> <regex> <min-lines> [attachments...]

    Raises SystemExit(1) on an unrecoverable failure, exactly like the shell's
    exit 1 (which kills the phase when it is propagated). When abstain_q is set
    (and the panel is >= 3 judges), a persistently malformed judge ABSTAINS: a
    Maybe-verdict file is written and the call returns 0 — an odd panel can
    still reach a majority without the judge's voice. ``purpose`` labels the
    RUNLOG row for the first attempt; the loop's own re-asks are labelled
    "retry" regardless."""
    ids_spec = verdict_ids if verdict_ids is not None else VERDICT_IDS
    kind, _, source = ids_spec.partition(":") if ids_spec else ("", "", "")
    src_rx = _VERDICT_SOURCE_RX.get(kind)
    rec_rx = _VERDICT_RECORD_RX.get(kind)
    label = "S" if kind == "sentence" else "Q"
    # None means "the full expected set". A retry after a pure missing-ID
    # failure narrows this to the missing IDs and splices the result in: a
    # judge that dropped one line should not be asked to re-answer all of them
    # (that re-buys a full output budget to recover one record).
    current = None
    fallback_active = False
    with tempfile.TemporaryDirectory(prefix="judge-retry-") as td:
        for try_ in (1, 2, 3):
            target = outfile
            atts = attachments
            if current is not None and src_rx and rec_rx:
                sub = _subset_file(source, Path(td) / f"{kind}-{try_}.md", current, src_rx)
                src_abs = os.path.abspath(source)
                atts = tuple(sub if os.path.abspath(str(a)) == src_abs else a
                             for a in attachments)
                target = str(Path(td) / f"retry-{try_}.md")
            rc_call = judge_call(ctx, judge, prompt, target, *atts, reasoning_effort=reasoning_effort,
                                 purpose=purpose if try_ == 1 else "retry",
                                 prefer_fallback=fallback_active)
            if rc_call != 0:
                if _is_provider_refusal(rc_call):
                    print(f"{prompt}: judge {judge} was refused for {Path(outfile).name} "
                          f"({_refusal_why(rc_call)}) - no fallback verdict; not a "
                          f"translation failure and not retrying", file=sys.stderr)
                    raise SystemExit(rc_call)
                print(f"{prompt}: judge {judge} failed for {Path(outfile).name}", file=sys.stderr)
                raise SystemExit(1)
            if target != outfile:
                _merge_records(outfile, target, current, rec_rx)
            if not fallback_active and _has_fallback_header(outfile):
                fallback_active = True
            try:
                text = Path(outfile).read_text(encoding="utf-8")
                n = sum(1 for line in text.splitlines() if re.search(rx, line, re.IGNORECASE))
            except Exception:
                n = 0
            if n >= min_lines:
                if ids_spec:
                    rc = checks.run_scores("check-ids", [outfile, ids_spec])
                    if rc == 0:
                        return 0
                    print(f"{prompt}: judge {judge} verdict ids incomplete/repeated for {Path(outfile).name} (attempt {try_}):", file=sys.stderr)
                    out = checks.run_scores_quiet("check-ids", [outfile, ids_spec])
                    if out:
                        print(out, file=sys.stderr)
                    missing = _missing_ids(out, label) if src_rx and rec_rx else []
                    if missing:
                        current = missing
                        continue
                else:
                    return 0
            else:
                print(f"{prompt}: judge {judge} gave {n} parseable verdict line(s), need {min_lines}, for {Path(outfile).name} (attempt {try_})", file=sys.stderr)
                if ids_spec and src_rx and rec_rx:
                    # Count and ID validity differ: a line with a malformed
                    # status still carries its ID. Ask check-ids --status which
                    # IDs are unusable so the retry can target just those.
                    out = checks.run_scores_quiet("check-ids", [outfile, ids_spec, "--status"])
                    missing = _missing_ids(out, label)
                    if missing:
                        current = missing
                        continue
            try:
                Path(outfile).unlink()
            except Exception:
                pass
            current = None
    # A judge that cannot produce the full verdict set must not abort the phase
    # when the panel can still decide: an abstention leaves the other two to
    # decide. Loud on stderr, and the abstention is written into the verdict
    # file so the run summary shows who abstained and why.
    if abstain_q and len(ctx.roster.judges) >= 3:
        print(f"{prompt}: judge {judge} produced no complete verdict after 3 attempts - abstaining (the rest of the panel decides)", file=sys.stderr)
        # abstain-verdict's own print goes to stderr in the shell (>&2)
        rc = checks.run_scores("abstain-verdict", [abstain_q, outfile,
                                                   f"judge produced fewer than {min_lines} parseable verdict lines after 3 attempts; abstaining"])
        if rc != 0:
            print(f"{prompt}: judge {judge} abstain-verdict failed (rc={rc}) - no Maybe evidence recorded", file=sys.stderr)
            raise SystemExit(1)
        return 0
    print(f"{prompt}: judge {judge} failed after 3 attempts", file=sys.stderr)
    raise SystemExit(1)


def fidelity_cache_ok(ctx, verdict_file, questions):
    if not Path(verdict_file).is_file():
        return False
    return checks.run_scores("check-ids", [verdict_file, f"qg:{questions}", "--status"]) == 0


def align_cache_ok(ctx, verdict_file, sentences):
    if not Path(verdict_file).is_file():
        return False
    return checks.run_scores("check-ids", [verdict_file, f"sentence:{sentences}", "--status"]) == 0


def factqa_cache_ok(ctx, file, kind, questions):
    if not Path(file).is_file():
        return False
    return checks.run_scores("check-ids", [file, f"{kind}:{questions}"]) == 0


def factqa_subset_cache_ok(file, kind, ids):
    """True when file carries exactly the requested IDs, each once.

    Used by the filtered second comparison pass, whose output legitimately
    covers only the questions the first pass marked DIFF. It must not be
    mistaken for a truncated full file: the ID set has to match exactly.
    """
    if not Path(file).is_file():
        return False
    rx = _FACTQA_RECORD_RX.get(kind)
    if rx is None:
        return False
    seen = _ids_in(file, rx)
    want = sorted({int(i) for i in ids})
    return sorted(seen) == want and len(seen) == len(set(seen))


def factqa_recheck_ids(cmp_path):
    """Question numbers the first comparison marked DIFF, or None when the DIFF
    marker cannot be parsed (the caller then rechecks the full sheet)."""
    diff = checks.load_scores().parse_compare(str(cmp_path))
    return sorted(diff) if diff else None


def factqa_recheck_cached(ctx, path, kind, questions, ids):
    """A cached recheck file is usable as a full old-style sheet or as exactly
    the DIFF set the restricted pass was asked for. Anything else is incomplete."""
    if not Path(path).is_file():
        return False
    if factqa_cache_ok(ctx, str(path), kind, str(questions)):
        return True
    return bool(ids) and factqa_subset_cache_ok(str(path), kind, ids)


def pair_cache_ok(ctx, pair_file):
    if not Path(pair_file).is_file():
        return False
    return checks.run_scores("check-pair", [pair_file]) == 0


def review_cache_ok(ctx, verdict_file, changes):
    """True when the cached review verdict matches the current changes file.

    The review verdict reuses the same checks the judge does on a fresh file
    (check-ids over the current changes), so a verdict made against the spans
    of the previous -P is never reused silently.
    """
    if not Path(verdict_file).is_file():
        return False
    return checks.run_scores("check-ids", [verdict_file, f"change:{changes}", "--status"]) == 0


def tier_only_questions(qfile, keep_tier):
    """A stable copy of the question list carrying only the ``keep_tier`` lines.

    Both judge prompts tell the model to ignore one tier, yet the full list was
    attached: judge-fidelity says "Ignore QQ lines entirely" (8 QQ lines = 1.7 KB
    of the 6.9 KB list on the Verne text), judge-pair says "only the QQ lines
    apply; ignore QG lines" (18 QG lines = 5.2 KB). Return a copy with the
    ignored tier dropped; the original stays the authority for validation, retry
    subsets and abstention. Keyed by content hash so identical content keeps one
    path.
    """
    p = Path(qfile)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return str(qfile)
    lines = text.splitlines(keepends=True)
    drop = "|QQ|" if keep_tier == "QG" else "|QG|"
    kept = [line for line in lines if drop not in line]
    if len(kept) == len(lines) or not kept:
        return str(qfile)
    import hashlib
    digest = hashlib.sha1((keep_tier + text).encode("utf-8")).hexdigest()[:16]
    uid = getattr(os, "getuid", lambda: 0)()
    d = Path(tempfile.gettempdir()) / f"lt-q-{uid}"
    try:
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"questions-{keep_tier}-{digest}.md"
        if not out.is_file():
            out.write_text("".join(kept), encoding="utf-8")
    except OSError:
        return str(qfile)
    return str(out)


def qg_only_questions(qfile):
    return tier_only_questions(qfile, "QG")


def qq_only_questions(qfile):
    return tier_only_questions(qfile, "QQ")


def _duplicate_labels_agree(outfile):
    """(has_duplicates, agree): repeated verdict lines carry the same label.

    A verbose judge sometimes echoes its verdict lines after answering, or
    revises one ("Q01|Yes|..." followed by "Q01|No|..."). An echo repeat is
    noise that a dedupe normalises without buying a fresh full-prompt call; a
    revision is a real contradiction and keeps the single re-ask.
    """
    from .scores import VERDICT_RE
    seen = {}
    has_dups = False
    agree = True
    try:
        lines = Path(outfile).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False, False
    for line in lines:
        mm = VERDICT_RE.match(line.strip())
        if not mm:
            continue
        n = int(mm.group(1))
        label = mm.group(2).lower()
        if n in seen:
            has_dups = True
            if seen[n] != label:
                agree = False
        else:
            seen[n] = label
    return has_dups, agree


def judge_fidelity_checked(ctx, judge, outfile, candidate, src, qfile, brief, glos, reasoning_effort=None):
    """A fidelity judge with a self-contradiction guard."""
    # An empty QG question set would pass this gate vacuously (min_lines=0
    # matches no verdicts): refuse loudly, exactly as produce/pick do.
    n = qg_count_or_exit(ctx, str(qfile))
    qg_file = qg_only_questions(qfile)
    judge_verdict(ctx, judge, "judge-fidelity", outfile, RX_FID, n,
                  src, candidate, qg_file, brief, glos, abstain_q=qfile, reasoning_effort=reasoning_effort)
    if checks.run_scores("check-verdicts", [outfile, qfile]) != 0:
        # Same-label echo repeats: dedupe first; only a real revision (different
        # labels), a contradiction or missing lines needs the re-ask.
        has_dups, agree = _duplicate_labels_agree(outfile)
        if has_dups and agree:
            print(checks.run_scores_quiet("dedupe-verdict", [outfile, f"qg:{qfile}"]), file=sys.stderr)
    if checks.run_scores("check-verdicts", [outfile, qfile]) != 0:
        print(f"judge {judge}: verdict self-contradictory or repeated for {Path(candidate).name} - re-asking once", file=sys.stderr)
        try:
            Path(outfile).unlink()
        except Exception:
            pass
        judge_verdict(ctx, judge, "judge-fidelity", outfile, RX_FID, n,
                      src, candidate, qg_file, brief, glos, abstain_q=qfile,
                      reasoning_effort=reasoning_effort, purpose="retry")
        if checks.run_scores("check-verdicts", [outfile, qfile]) != 0:
            # Verbose judges echo every answer and then append "repeat not permitted"
            # lines. The verdicts are complete; the echoes are not new votes. Keep
            # the first line per ID, then re-check.
            has_dups, agree = _duplicate_labels_agree(outfile)
            if has_dups and agree:
                print(checks.run_scores_quiet("dedupe-verdict", [outfile, f"qg:{qfile}"]), file=sys.stderr)
            if checks.run_scores("check-verdicts", [outfile, qfile]) != 0:
                print(f"judge {judge}: still self-contradictory or repeated for {Path(candidate).name} - abstaining (Maybe on every QG)", file=sys.stderr)
                rc = checks.run_scores("abstain-verdict", [qfile, outfile, "judge output malformed after retry and dedupe; abstaining"])
                if rc != 0:
                    print(f"judge {judge}: abstain-verdict failed (rc={rc}) - no Maybe evidence recorded", file=sys.stderr)
                    raise SystemExit(1)


def _change_review_status(t, p):
    """The status word of the change-review flags header, or "" when there is
    no readable flags file and "?" when the file exists but cannot be read.

    The header carries the aggregate verdict written by scores.py's
    polish-review: "# Change-review flags for <alias> (<status>)"."""
    flags = Path(t) / "07_fixes" / "_hot" / f"{p}.review-flags.md"
    if not flags.is_file():
        return ""
    try:
        lines = flags.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return "?"
    if not lines:
        return ""
    for status in ("FAIL", "CONTESTED"):
        if f"({status})" in lines[0]:
            return status
    return ""


def change_review_failed(t, p):
    """True when the polish change review recorded a FAIL for this -P.

    The regression exit codes measure fidelity, not the fixer's additions, so
    the review is a separate gate: a flagged addition/overcorrection/loss in
    the -P is one publish must refuse, and one polish must not steer toward
    adopting. Fail closed on an unreadable flags file: a gate that cannot be
    verified is a closed gate, never an open one."""
    return _change_review_status(t, p) in ("FAIL", "?")


def change_review_contested(t, p):
    """True when the polish change review recorded a lone dissent (CONTESTED)
    for this -P.

    Counterpart of :func:`change_review_failed`: a contested review is not a
    refusal, but the auto-repair seam still buys it one targeted fix-review
    pass before the dissent falls back to the operator (or the full-auto
    waiver), so a span one judge reads as added while the others pass gets one
    second look instead of going straight to a human decision. Same fail-closed
    rule: an unreadable flags file counts as contested, never as clear."""
    return _change_review_status(t, p) in ("CONTESTED", "?")


def clear_polished_verdicts(ctx, alias_p):
    # The _hot review-flags file is verdict-bearing too: finalise reads it into
    # the polish report, so a survivor of the previous cycle would be reported
    # against the re-polished text (review 2026-12-08, finding 5).
    t = ctx.t
    for pattern in ["05_pass2/_jury/gate/{}--*.md",
                    "05_pass2/_jury/align/{}--*.md",
                    "05_pass2/_jury/factqa/{}--*.md",
                    "05_pass2/_jury/review/{}--*.md",
                    "06_qa/factqa/{}.*.md",
                    "07_fixes/_hot/{}.review-flags.md"]:
        import glob
        for f in glob.glob(str(t / pattern.format(alias_p, alias_p))):
            try:
                Path(f).unlink()
            except Exception:
                pass


# A leading process-note line the fixer wraps its output in ("Here is the full
# corrected translation. The only changes: ...") is presentation, never source
# prose — strip it before check-fixlog sees the file. The exact known headers
# ("**Full corrected translation**", "# Translation") are still stripped by
# check-fixlog itself; this heuristic is deliberately conservative: it only
# matches opener verbs that never begin source prose, and only lines that name
# the output ("translation"/"text"). Legitimate first lines are never
# consumed — e.g. a translation opening "Here is the ballet".
_META_LINE_RE = re.compile(
    r"^\s*(?:here is|here's|here are|here you go|please find|as requested)"
    r"\s+.{0,200}?\b(?:translation|text)\b",
    re.IGNORECASE,
)


def _strip_leading_meta(path):
    """Return a temp-file path carrying ``path`` with any leading meta-note
    line removed. When nothing is stripped, or the file is unreadable, the
    original path is returned unchanged (callers pass staging through)."""
    import tempfile

    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except Exception:
        return path
    lines = raw.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines or not _META_LINE_RE.match(lines[0].strip()):
        return path
    lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    stripped = "\n".join(lines) + ("\n" if lines else "")
    tmp = None
    try:
        tmp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".stage-meta-", suffix=".md",
            delete=False,
        )
        tmp.write(stripped)
        tmp.close()
        return tmp.name
    except Exception:
        try:
            if tmp is not None:
                tmp.close()
        except Exception:
            pass
        if tmp is not None and tmp.name != path:
            try:
                os.unlink(tmp.name)
            except Exception:
                pass
        return path


def stage_text(ctx, model_output, list_path, dest, require_log=False, fixlog_out=None):
    """Stage a fixer's output: meta-strip the raw file, split it via check-fixlog,
    write the staged text (+ FIXLOG) out, then run the deterministic edit-guards.

    Every staging path goes through here so the meta-note pre-strip — the one
    failure mode the fixer output reliably produced — is applied at the seam,
    not per-caller. ``fixlog_out`` is passed through to check-fixlog's
    --fixlog-out (the polish phase keeps the FIXLOG).

    When the destination already holds a previous version (a repair replacing an
    existing candidate or -P), the staged replacement is additionally judged by
    scores.py's edit-guards against that version and the source text: silent
    deletion, verbatim source leakage, or a French function-word skeleton in the
    newly written words refuses the stage. Rejection returns 4 (callers treat
    any non-zero as "do not stage"); the destination is restored to its
    previous content before returning, so "not staged" holds for every caller
    even though check-fixlog has already written the replacement. The rejection
    line names the cause on stderr. A first write has nothing to protect and
    skips the guards, as does a context with no resolvable source — an
    environment fault must not block staging of an otherwise valid edit."""
    import os
    prepared = _strip_leading_meta(model_output)
    prev = None
    try:
        dest_path = Path(dest)
        if dest_path.is_file():
            try:
                prev = dest_path.read_text(encoding="utf-8")
            except OSError:
                prev = None
        argv = [prepared]
        if list_path:
            argv.append(list_path)
        argv += ["--out", dest]
        if fixlog_out:
            argv += ["--fixlog-out", fixlog_out]
        if require_log:
            argv.append("--require-log")
        rc = checks.run_scores("check-fixlog", argv)
        if rc == 0 and prev is not None:
            rc = _stage_edit_guards(ctx, prev, dest)
            if rc == 4:
                # check-fixlog has already written the rejected replacement over
                # the previous text; put it back so the stage never leaves a
                # refused edit on disk. A failed restore is reported loudly: the
                # violation line above names the fault, this names the mess.
                try:
                    Path(dest).write_text(prev, encoding="utf-8")
                except OSError as e:
                    print(f"stage: WARNING - could not restore {dest} after the guard "
                          f"rejection ({e}); the rejected replacement is on disk",
                          file=sys.stderr)
        return rc
    finally:
        if prepared != model_output:
            try:
                os.unlink(prepared)
            except Exception:
                pass


def _stage_edit_guards(ctx, prev_text, dest):
    """Judge a staged replacement of ``dest`` with edit-guards. Returns 0 when
    clean or deliberately skipped, 4 when the guards rejected the edit (the
    caller must not stage). Fail-open on unusable inputs (scores' rc 2): a
    missing or unreadable input is an environment fault, not a defect in the
    edit, and every production caller has verified its inputs before staging."""
    if ctx is None:
        print("stage: edit-guards skipped - no text context available", file=sys.stderr)
        return 0
    src = ctx.src_file()
    if src is None:
        print("stage: edit-guards skipped - no source file found", file=sys.stderr)
        return 0
    fd, prev_path = tempfile.mkstemp(prefix="lt-guard-prev-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(prev_text)
        rc = checks.run_scores("edit-guards", [prev_path, dest, str(src)])
        if rc == 1:
            print(f"stage: edit-guards rejected {dest} - not staged (violations above)",
                  file=sys.stderr)
            return 4
        if rc == 2:
            print("stage: edit-guards could not run (inputs unusable) - not blocking the stage",
                  file=sys.stderr)
        return 0
    finally:
        try:
            os.unlink(prev_path)
        except OSError:
            pass


def verify_polished(ctx, alias_p, qfile):
    """Verify a polished alias: gate + coverage + terms + fact-QA. Returns rc."""
    t = ctx.t
    if (t / "03_glossary" / "inventions.md").is_file():
        approvals.require_approved(ctx, "03_glossary/inventions.md")
    args = [
        "--gate", str(t / "05_pass2" / "_jury" / "gate"),
        "--questions", qfile,
        "--align", str(t / "05_pass2" / "_jury" / "align"),
        "--cand", str(t / "05_pass2"),
        "--terms", str(t / "06_qa" / "terms.txt"),
        "--binding", str(t / "03_glossary" / "binding.md"),
        "--inventions", str(t / "03_glossary" / "inventions.md"),
        "--factqa", str(t / "06_qa" / "factqa"),
        "--adjudicate", str(t / "05_pass2" / "_jury" / "factqa"),
        "--write-adj", alias_p,
    ]
    audit = t / "07_fixes" / "idiom" / "audit.md"
    if audit.is_file():
        args += [
            "--idiom-audit", str(audit),
            "--idiom-dispositions", str(t / "07_fixes" / "idiom" / "dispositions.md"),
            "--idiom-brief", str(t / "02_brief" / "brief.md"),
            "--idiom-fixlog", str(t / "07_fixes" / f"{alias_p[:-2]}.fixlog.md"),
        ]
    return checks.run_scores("verify", args)


def polish_dep_paths(ctx, alias_p, candidate, src, brief, glos):
    t = ctx.t
    paths = [
        str(t / "05_pass2" / f"{alias_p}.md"),
        candidate,
        str(t / "07_fixes" / "critique.md"),
        src,
        brief,
        glos,
        str(t / "06_qa" / "questions-quality.md"),
        str(t / "06_qa" / "terms.txt"),
        str(t / "06_qa" / "source-sentences.md"),
        str(t / "06_qa" / "factqa" / "questions.md"),
        str(t / "06_qa" / "factqa" / "answers-source.md"),
        str(ctx.root / "prompts" / "judge-fidelity.md"),
        str(ctx.root / "prompts" / "align.md"),
        str(ctx.root / "prompts" / "factqa-answer.md"),
        str(ctx.root / "prompts" / "factqa-compare.md"),
        str(ctx.root / "prompts" / "backtranslate.md"),
    ]
    # The idiom evidence is part of what polish's verify checked, so it belongs
    # in the stamp: an audit edited after polish changes the verdict and must
    # stale it. Record only paths that exist, because a null entry can never be
    # matched again (the same rule as the optional -r2 evidence below). A run
    # that never audited is refused at publish by the gate itself, not by a
    # poisoned stamp, so a legacy or seeded polish stays checkable.
    for p in (
        t / "07_fixes" / "idiom" / "audit.md",
        t / "07_fixes" / "idiom" / "dispositions.md",
        t / "07_fixes" / "idiom" / "calib.md",
        ctx.root / "prompts" / "idiom-audit.md",
        ctx.root / "literary_translation" / "data" / "idiom" / "calib.md",
        ctx.root / "literary_translation" / "data" / "idiom" / "calib.key",
        ctx.root / "literary_translation" / "data" / "idiom" / "regression.md",
        ctx.root / "literary_translation" / "data" / "idiom" / "regression.key",
    ):
        if p.is_file():
            paths.append(str(p))
    import glob
    for j in ctx.roster.judges:
        # Run-2 evidence exists only when the regression actually re-ran a
        # verdict (a contested gate or a fact-QA adjudication). Recording an
        # absent -r2 path as null makes the polish stamp permanently STALE:
        # stampcheck cannot tell an optional rerun that never happened from
        # evidence someone deleted. (after a clean two-pass verify.)
        for f in (
            t / "05_pass2" / "_jury" / "gate" / f"{alias_p}--{j}.md",
            t / "05_pass2" / "_jury" / "gate" / f"{alias_p}--{j}-r2.md",
            t / "05_pass2" / "_jury" / "align" / f"{alias_p}--{j}.md",
            t / "05_pass2" / "_jury" / "factqa" / f"{alias_p}--{j}.md",
            t / "05_pass2" / "_jury" / "factqa" / f"{alias_p}--{j}-r2.md",
        ):
            if f.is_file():
                paths.append(str(f))
    for f in glob.glob(str(t / "06_qa" / "factqa" / f"{alias_p}.*.md")):
        if Path(f).is_file():
            paths.append(f)
    return paths


def factqa_candidates(t):
    """The candidate pool whose fact-QA chains a round consumes.

    Under SKIP_BASELINES the reference-only -Z baseline is not judged and buys
    no chain, so it must be excluded from every factqa stamp and evidence check
    too; otherwise the stamp written without Z looks unstamped the moment a
    consumer passes the whole pool.
    """
    files = sorted(f for f in Path(t).glob("05_pass2/*-[ABFZ].md") if f.is_file())
    if os.environ.get("SKIP_BASELINES") == "1":
        files = [f for f in files if not f.name.endswith("-Z.md")]
    return files


def factqa_evidence(ctx, *candidates):
    out = []
    t = ctx.t
    for f in candidates:
        if not Path(f).is_file():
            continue
        alias = Path(f).name[:-3]  # strip .md
        import glob
        for f2 in glob.glob(str(t / "06_qa" / "factqa" / f"{alias}.*.md")):
            if not Path(f2).is_file():
                continue
            if f2.endswith(".adj.md"):
                continue
            out.append(f2)
    return out


def pins_present(ctx, file):
    inventions = ctx.t / "03_glossary" / "inventions.md"
    if not inventions.is_file():
        return True
    import glob
    names = checks.run_scores_quiet("pinned-names", [str(inventions)])
    for line in names.splitlines():
        line = line.strip()
        if not line:
            continue
        if line not in Path(file).read_text(encoding="utf-8"):
            return False
    return True


def factqa_agree_guard(ctx):
    """Refuse if the agreement model is the model that answered the source."""
    import sys
    r = ctx.roster
    if r.single_mode:
        # One voice answers the source and signs its own agreement: the guard is
        # waived, loudly, and the roster stamp records the mode.
        print("factqa: [SINGLE MODE] waived: FACTQA_AGREE_MODEL is the same model that answered the source", file=sys.stderr)
        return 0
    if r.factqa_agree_model == r.factqa_model:
        print(f"factqa: FACTQA_AGREE_MODEL is the same model that answered the source ({r.factqa_model}); set it to an independent judge", file=sys.stderr)
        return 1
    if (c := r.family_conflicts(r.factqa_agree_model)):
        print(f"factqa: FACTQA_AGREE_MODEL '{r.factqa_agree_model}' is the same family as producer {c}; set it to an independent model", file=sys.stderr)
        return 1
    return 0


# ---------- gate (per-candidate fidelity judging) ----------

def gate_judge_one(ctx, candidate_file, src, qfile, brief, glos, force=False, targets=None, suffix=""):
    """gate_judge_one <candidate-file> [force] — per-candidate fidelity judging."""
    import glob
    t = ctx.t
    f = str(candidate_file)
    alias = Path(f).name[:-3] if f.endswith(".md") else Path(f).name
    if not force and targets and alias not in targets:
        return 0
    gdir = t / "05_pass2" / "_jury" / "gate"
    stamp = gdir / ".stamp" / f"{alias}{suffix}.json"
    shared = [f, qfile, brief, glos, str(ctx.root / "prompts" / "judge-fidelity.md"), src, str(t / ".deps" / "engines-gate.txt")]
    seen = [x for x in glob.glob(str(gdir / f"{alias}--*{suffix}.md")) if Path(x).is_file()]
    if not suffix:
        # A suffix-less record must not see the explicit run-N verdicts that
        # share this alias ("<alias>--<judge>-r2.md"): those carry their own
        # per-candidate stamp and must never leak into this record.
        seen = [x for x in seen if not re.search(r"-r[0-9]+\.md$", x)]
    record_stale = stamp.is_file() and not deps.cand_fresh(ctx, str(stamp), *shared, *seen)
    if not force and len(seen) >= len(ctx.roster.judges) and not record_stale:
        if stamp.is_file():
            return 0
        ok = True
        for jj in seen:
            if not fidelity_cache_ok(ctx, jj, qfile):
                ok = False
        if ok:
            deps.cand_stamp(ctx, str(stamp), *shared, *seen)
            return 0
    if record_stale and not force:
        # The recorded inputs have changed: the verdicts on disk were proven
        # against the older inputs and must not be adopted. Drop them and re-judge.
        # (A force demand deliberately keeps structurally valid verdicts -- see
        # fix_gate's comment; force means "judge if the file is missing".)
        for stale_f in glob.glob(str(gdir / f"{alias}--*{suffix}.md")):
            Path(stale_f).unlink()
    for j in ctx.roster.judges:
        out = gdir / f"{alias}--{j}{suffix}.md"
        if out.is_file() and fidelity_cache_ok(ctx, str(out), qfile):
            continue
        if out.is_file():
            print(f"gate: cached verdict {out} is incomplete or malformed - re-judging", file=sys.stderr)
            out.unlink()
        judge_fidelity_checked(ctx, j, str(out), f, src, qfile, brief, glos, reasoning_effort=qa_reasoning_effort())
    all_verdicts = [x for x in glob.glob(str(gdir / f"{alias}--*{suffix}.md")) if Path(x).is_file()]
    if not suffix:
        all_verdicts = [x for x in all_verdicts if not re.search(r"-r[0-9]+\.md$", x)]
    deps.cand_stamp(ctx, str(stamp), *shared, *all_verdicts)
    return 0


# ---------- polish regression ----------

def polish_change_review(ctx, alias_p, candidate, src, qfile, brief, glos):
    import glob
    t = ctx.t
    ch = t / "07_fixes" / f"{alias_p}.changes.md"
    rd = t / "05_pass2" / "_jury" / "review"
    rd.mkdir(parents=True, exist_ok=True)
    out_flags = t / "07_fixes" / "_hot" / f"{alias_p}.review-flags.md"
    rc = checks.run_scores("changed-spans", [candidate, str(t / "05_pass2" / f"{alias_p}.md"), str(ch)])
    if rc != 0:
        # Fail closed: without a computed span set there is no evidence of what
        # the fixer touched, and reading the failure as "no changed spans" would
        # unlink the review flags and leave publish accepting the -P unreviewed.
        # The same command aborts the phase in produce; polish refuses the same
        # way, and any previous flags stay untouched.
        print(f"polish: changed-spans failed (rc={rc}) - refusing to read the "
              f"change review for {Path(candidate).name} as clean", file=sys.stderr)
        raise SystemExit(rc)
    try:
        text = ch.read_text(encoding="utf-8")
    except Exception as e:
        # changed-spans exited 0 but the span file cannot be read: a gate that
        # cannot be verified is a closed gate, never an open one.
        print(f"polish: cannot read the changed spans in {ch.name} ({e}) - "
              f"refusing to read the change review as clean", file=sys.stderr)
        raise SystemExit(1)
    n_changes = len(re.findall(r"^C\d+", text, re.M))
    if n_changes == 0:
        out_flags.unlink(missing_ok=True)
        print(f"{alias_p} change-review: no changed spans")
        return 0
    for j in ctx.roster.judges:
        out = rd / f"{alias_p}--{j}.md"
        if out.is_file():
            if review_cache_ok(ctx, out, ch):
                continue
            print(f"polish: cached review verdict {out.name} no longer matches the current changes - re-judging", file=sys.stderr)
            try:
                out.unlink()
            except Exception:
                pass
        critique = t / "07_fixes" / "critique.md"
        judge_verdict(ctx, j, "polish-review", str(out), RX_REVIEW, n_changes,
                      src, candidate, str(t / "05_pass2" / f"{alias_p}.md"), str(ch), brief,
                      *([str(critique)] if critique.is_file() else []),
                      verdict_ids=f"change:{ch}", reasoning_effort=qa_reasoning_effort())
    out_flags.parent.mkdir(parents=True, exist_ok=True)
    rc = checks.run_scores("polish-review", ["--changes", str(ch), "--dir", str(rd), "--alias", alias_p, "--out-flags", str(out_flags)])
    return rc


def polish_regression(ctx, alias_p, candidate, src, qfile, brief, glos):
    """Full regression for a polished text. Returns 0 clean / 3 contested / 2 failed."""
    import glob
    t = ctx.t
    sent = t / "06_qa" / "source-sentences.md"
    if not sent.is_file():
        checks.run_scores("number-sentences", [src, str(sent)])
    fq = t / "06_qa" / "factqa"
    for j in ctx.roster.judges:
        gf = t / "05_pass2" / "_jury" / "gate" / f"{alias_p}--{j}.md"
        if gf.is_file() and not fidelity_cache_ok(ctx, str(gf), qfile):
            print(f"polish: cached gate verdict {gf} is incomplete or malformed - re-judging", file=sys.stderr)
            gf.unlink()
        if not gf.is_file():
            judge_fidelity_checked(ctx, j, str(gf), str(t / "05_pass2" / f"{alias_p}.md"), src, qfile, brief, glos, reasoning_effort=qa_reasoning_effort())
        af = t / "05_pass2" / "_jury" / "align" / f"{alias_p}--{j}.md"
        if af.is_file() and not align_cache_ok(ctx, str(af), str(sent)):
            print(f"polish: cached align verdict {af} is incomplete or malformed - re-judging", file=sys.stderr)
            af.unlink()
        if not af.is_file():
            try:
                sent_count = sum(1 for line in open(sent, encoding="utf-8") if re.match(r"^S\d+:", line))
            except Exception:
                sent_count = 1
            judge_verdict(ctx, j, "align", str(af), RX_ALIGN, sent_count,
                          str(sent), str(t / "05_pass2" / f"{alias_p}.md"), glos, brief,
                          verdict_ids=f"sentence:{sent}", reasoning_effort=qa_reasoning_effort())
    if not (fq / "questions.md").is_file():
        print(f"missing {fq / 'questions.md'} - run rank (factqa-all) first", file=sys.stderr)
        return 2
    bt = fq / f"{alias_p}.bt.md"
    if not (bt.is_file() and bt.stat().st_size > 0):
        call_with_fallback(ctx, ctx.roster.factqa_model, "backtranslate", str(bt),
                           str(t / "05_pass2" / f"{alias_p}.md"),
                           reasoning_effort=qa_reasoning_effort())
    ans = fq / f"{alias_p}.ans.md"
    if ans.is_file() and not factqa_cache_ok(ctx, str(ans), "answer", str(fq / "questions.md")):
        print(f"polish: cached {alias_p} answers are incomplete - regenerating", file=sys.stderr)
        ans.unlink()
    if not ans.is_file():
        rc_ans = factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(ans), "answer",
                                str(fq / "questions.md"), str(fq / "questions.md"), str(bt),
                                reasoning_effort=qa_reasoning_effort())
        if rc_ans != 0:
            if _is_provider_refusal(rc_ans):
                print(f"polish: {alias_p} answers refused ({_refusal_why(rc_ans)}); "
                      f"regression cannot score fact-QA", file=sys.stderr)
                raise SystemExit(rc_ans)
            print(f"polish: {alias_p} answers incomplete; regression cannot score fact-QA", file=sys.stderr)
            return 2
    cmp_file = fq / f"{alias_p}.cmp.md"
    if cmp_file.is_file() and not factqa_cache_ok(ctx, str(cmp_file), "compare", str(fq / "questions.md")):
        print(f"polish: cached {alias_p} comparison is incomplete - regenerating", file=sys.stderr)
        cmp_file.unlink()
    if not cmp_file.is_file():
        rc_cmp = factqa_checked(ctx, ctx.roster.factqa_model, "factqa-compare", str(cmp_file), "compare",
                                str(fq / "questions.md"), str(fq / "answers-source.md"), str(ans),
                                reasoning_effort=qa_reasoning_effort())
        if rc_cmp != 0:
            if _is_provider_refusal(rc_cmp):
                print(f"polish: {alias_p} comparison refused ({_refusal_why(rc_cmp)}); "
                      f"regression cannot score fact-QA", file=sys.stderr)
                raise SystemExit(rc_cmp)
            print(f"polish: {alias_p} comparison incomplete; regression cannot score fact-QA", file=sys.stderr)
            return 2
    if "|DIFF|" in (cmp_file.read_text(encoding="utf-8") if cmp_file.is_file() else ""):
        # Only the DIFF questions can change the miss set (it is d1 & d2, and
        # d2 only covers d1), so the recheck asks just those.
        recheck_ids = factqa_recheck_ids(cmp_file)
        ans2 = fq / f"{alias_p}.ans2.md"
        if ans2.is_file() and not factqa_recheck_cached(ctx, str(ans2), "answer",
                                                        fq / "questions.md", recheck_ids):
            print(f"polish: cached {alias_p} recheck answers are incomplete - regenerating", file=sys.stderr)
            ans2.unlink()
        if not ans2.is_file():
            rc_ans2 = factqa_checked(ctx, ctx.roster.factqa_model, "factqa-answer", str(ans2), "answer",
                                     str(fq / "questions.md"), str(fq / "questions.md"), str(bt),
                                     reasoning_effort=qa_reasoning_effort(), ids=recheck_ids)
            if rc_ans2 != 0:
                if _is_provider_refusal(rc_ans2):
                    print(f"polish: {alias_p} recheck answers refused ({_refusal_why(rc_ans2)})",
                          file=sys.stderr)
                    raise SystemExit(rc_ans2)
                print(f"polish: {alias_p} recheck answers incomplete", file=sys.stderr)
                return 2
        cmp2 = fq / f"{alias_p}.cmp2.md"
        if cmp2.is_file() and not factqa_recheck_cached(ctx, str(cmp2), "compare",
                                                        fq / "questions.md", recheck_ids):
            print(f"polish: cached {alias_p} recheck comparison is incomplete - regenerating", file=sys.stderr)
            cmp2.unlink()
        if not cmp2.is_file():
            rc_cmp2 = factqa_checked(ctx, ctx.roster.factqa_model, "factqa-compare", str(cmp2), "compare",
                                     str(fq / "questions.md"), str(fq / "answers-source.md"), str(ans2),
                                     reasoning_effort=qa_reasoning_effort(), ids=recheck_ids)
            if rc_cmp2 != 0:
                if _is_provider_refusal(rc_cmp2):
                    print(f"polish: {alias_p} recheck comparison refused ({_refusal_why(rc_cmp2)})",
                          file=sys.stderr)
                    raise SystemExit(rc_cmp2)
                print(f"polish: {alias_p} recheck comparison incomplete", file=sys.stderr)
                return 2
    rc = verify_polished(ctx, alias_p, qfile)
    if (fq / f"{alias_p}.adj.md").is_file():
        adj_dir = t / "05_pass2" / "_jury" / "factqa"
        adj_dir.mkdir(parents=True, exist_ok=True)
        ran = False
        adj_file = fq / f"{alias_p}.adj.md"
        for j in ctx.roster.judges:
            out = adj_dir / f"{alias_p}--{j}.md"
            if out.is_file():
                continue
            try:
                n_lines = sum(1 for line in open(adj_file, encoding="utf-8") if re.match(r"^Q\d+", line))
            except Exception:
                n_lines = 1
            judge_verdict(ctx, j, "judge-fidelity", str(out), RX_FID, n_lines,
                          src, str(t / "05_pass2" / f"{alias_p}.md"), str(adj_file), brief, glos,
                          reasoning_effort=qa_reasoning_effort())
            ran = True
        if ran:
            rc = verify_polished(ctx, alias_p, qfile)
    if rc == 3:
        import glob
        r2 = [x for x in glob.glob(str(t / "05_pass2" / "_jury" / "gate" / f"{alias_p}--*-r2.md"))]
        if not r2:
            for j in ctx.roster.judges:
                judge_fidelity_checked(ctx, j, str(t / "05_pass2" / "_jury" / "gate" / f"{alias_p}--{j}-r2.md"),
                                        str(t / "05_pass2" / f"{alias_p}.md"), src, qfile, brief, glos,
                                        reasoning_effort=qa_reasoning_effort())
            rc = verify_polished(ctx, alias_p, qfile)
    # The change review's VERDICTS are advisory: they are recorded in the
    # report but never change the regression exit code. A review that cannot
    # run at all (a changed-spans or span-read failure) is different: it
    # refuses loudly instead of reading as clean (see polish_change_review).
    if rc != 2:
        polish_change_review(ctx, alias_p, candidate, src, qfile, brief, glos)
    return rc


def polish_readvise(ctx, alias, alias_p, src, qfile, brief, glos):
    """Advisory re-critique after the single polish cycle.

    Returns 0 when findings were surfaced, 1 when the re-critique completed
    clean (no new, unsatisfied entries), 2 when it could not complete at all —
    so the report never reports a failed re-critique as "clean"."""
    t = ctx.t
    new_out = t / "07_fixes" / f"{alias_p}.recrit-new.md"
    new_out.unlink(missing_ok=True)  # never let a stale file linger past a failure
    critique_dir = t / "07_fixes" / "_critique"
    critique_dir.mkdir(parents=True, exist_ok=True)
    args = [src, str(t / "05_pass2" / f"{alias_p}.md"), brief, glos]
    ucp = t / "02_brief" / "ucp-list.md"
    if ucp.is_file():
        args.append(str(ucp))
    runs = []
    for i in range(1, ctx.roster.critique_runs + 1):
        r_file = critique_dir / f"recrit-{i}.md"
        r_file.unlink(missing_ok=True)
        if model_call(ctx, ctx.roster.critic, "critique", str(r_file), *args) != 0:
            print(f"polish: advisory re-critique critic run {i} failed; not merged into the list", file=sys.stderr)
            r_file.unlink(missing_ok=True)
            continue
        if r_file.is_file():
            runs.append(str(r_file))
    if ctx.roster.critic2:
        r_file = critique_dir / "recrit-extra.md"
        r_file.unlink(missing_ok=True)
        if model_call(ctx, ctx.roster.critic2, "critique", str(r_file), *args) != 0:
            print(f"polish: re-critique secondary {ctx.roster.critic2} failed", file=sys.stderr)
            r_file.unlink(missing_ok=True)
        elif r_file.is_file():
            runs.append(str(r_file))
    if not runs:
        print("polish: advisory re-critique produced no reports; skipping", file=sys.stderr)
        return 2
    new_list = t / "07_fixes" / f"{alias_p}.recrit.md"
    if len(runs) > 1:
        if checks.run_scores("merge-critique", [str(new_list)] + runs) != 0:
            print("polish: advisory re-critique could not merge the reports; skipping", file=sys.stderr)
            return 2
    else:
        try:
            import shutil
            shutil.copyfile(runs[0], new_list)
        except Exception:
            return 2
    if checks.run_scores("filter-new-entries", [str(new_list), str(t / "07_fixes" / "critique.md"),
                                                str(t / "05_pass2" / f"{alias_p}.md"), str(new_out)]) != 0:
        print("polish: advisory re-critique filter failed; skipping", file=sys.stderr)
        return 2
    try:
        new_lines = [line for line in open(new_out, encoding="utf-8") if re.match(r"^P\d+\|", line)]
    except Exception as e:
        print(f"polish: advisory re-critique could not read {new_out} ({e})", file=sys.stderr)
        return 2
    if not new_lines:
        print("polish: advisory re-critique clean (no new, unsatisfied entries)")
        return 1
    print(f"polish: advisory re-critique found {len(new_lines)} new, unsatisfied entr(ies) - surfaced in the report, NOT auto-applied")
    return 0


def _reintroduced_polish_fixes(critique, before, after):
    """[(pn, quoted)] for approved polish entries whose first quoted English
    span was absent from `before` and is present again in `after`.

    A change-review or regression repair may reword a flagged passage, but it
    must not undo an approved polish fix: reverting the change simply restores
    the span the entry was approved to remove. The same span rule the idiom
    gate uses decides whether a span is still live.
    """
    out = []
    try:
        entries = scores._critique_entries_with_numbers(str(critique))
    except Exception:
        return out
    for pn, _cat, body in entries:
        q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', body)
        if not q:
            continue
        if not scores._span_present(body, before) and scores._span_present(body, after):
            out.append((pn, q.group(1)))
    return out


def _reject_polish_fix_undo(p_file, critique, before, after):
    """Restore `before` and return True when an edit reintroduced a span that
    an approved polish entry had removed. Used by the change-review repair
    seam (fix-review); the regression repair seam is exempt because a
    QG/brief pin or binding term outranks an editorial polish entry."""
    if after is None:
        return False
    undone = _reintroduced_polish_fixes(critique, before, after)
    if not undone:
        return False
    names = ", ".join(f"P{pn} ({q[:40]!r})" for pn, q in undone)
    print(f"polish: repair would undo approved polish fix(es) {names} "
          f"- refused; restoring the previous -P", file=sys.stderr)
    try:
        p_file.write_text(before, encoding="utf-8")
    except OSError as e:
        print(f"polish: WARNING - could not restore {p_file} after refusing the repair "
              f"({e}); the rejected repair is on disk", file=sys.stderr)
    return True


def _deterministic_repair_misses(ctx, alias_p, text):
    """Deterministic gate items a repair must not leave unresolved.

    Mirrors verify's binding-term rule (including the -P term-list demotion),
    binding article names, and pinned inventions. These need no model call; a
    repair that leaves one missing must be rejected before the caller clears
    cached verdicts and re-buys the regression."""
    t = ctx.t
    terms_path = t / "06_qa" / "terms.txt"
    terms = scores.load_terms(str(terms_path)) if terms_path.is_file() else []
    names = scores.binding_article_names(str(t / "03_glossary" / "binding.md"))
    cand_dir = t / "05_pass2"
    gate_dir = cand_dir / "_jury" / "gate"
    active_terms, suspect = scores.active_terms_for(
        str(cand_dir), str(gate_dir), terms, names)
    base_path = cand_dir / f"{alias_p[:-2]}.md"
    if alias_p.endswith("-P") and base_path.is_file():
        base = scores.read(str(base_path))
        extra = [x for x in terms
                 if " " in x and x not in names and x not in suspect
                 and not scores.term_present(base, x)]
        suspect += extra
        active_terms = [x for x in active_terms if x not in extra]
    misses = [("TERM", x) for x in scores.missing_terms(text, active_terms)]
    inv = t / "03_glossary" / "inventions.md"
    pinned = scores.pinned_names(str(inv)) if inv.is_file() else []
    for name in (scores.missing_binding_names(text, names)
                 + scores.missing_pinned(text, pinned)):
        misses.append(("NAME", name))
    # The idiom gate is deterministic too: a repair that leaves an approved
    # polish entry's quoted span present (or a RULED span gone) would just
    # re-buy the regression and fail VERIFY. Only the text-related errors are
    # actionable by the fixer; audit staleness is not a repair problem.
    if alias_p.endswith("-P"):
        audit = t / "07_fixes" / "idiom" / "audit.md"
        disp = t / "07_fixes" / "idiom" / "dispositions.md"
        if audit.is_file() and disp.is_file():
            base = alias_p[:-2]
            cand_file = t / "05_pass2" / f"{base}.md"
            crit_file = t / "07_fixes" / "critique.md"
            if cand_file.is_file() and crit_file.is_file():
                import tempfile
                with tempfile.TemporaryDirectory(prefix="repair-idiom-") as td:
                    pth = Path(td) / f"{alias_p}.md"
                    pth.write_text(text, encoding="utf-8")
                    ierrs = scores.check_idiom_gate(
                        str(audit), str(disp), str(crit_file),
                        str(t / "02_brief" / "brief.md"),
                        str(t / "06_qa" / "questions-quality.md"),
                        str(cand_file), str(pth),
                        str(t / "07_fixes" / f"{base}.fixlog.md"))
                for e in ierrs:
                    if ("audited span survives" in e
                            or "span is gone from the polished text" in e):
                        misses.append(("IDIOM", e))
    return misses


def _write_deterministic_flags(path, alias_p, misses):
    lines = [f"# Deterministic flags for {alias_p}", ""]
    for kind, value in misses:
        lines.append(f"## {kind}: {value}")
        if kind == "TERM":
            lines.append(f"- the binding term {value!r} is missing from the translation. "
                         f"The corrected text MUST contain the exact string {value!r} "
                         f"verbatim (no words inserted inside the term).")
        elif kind == "IDIOM":
            lines.append(f"- the idiom gate still reports: {value}. Reword the flagged "
                         f"passage so the quoted span is gone from the text, without "
                         f"dropping or altering any binding term or name (keep them "
                         f"verbatim).")
        else:
            lines.append(f"- the binding name or pinned invention {value!r} is missing. "
                         f"The corrected text MUST contain it verbatim.")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _restore_p_file(p_file, before):
    if before is None:
        return
    try:
        p_file.write_text(before, encoding="utf-8")
    except OSError as e:
        print(f"polish: WARNING - could not restore {p_file} ({e}); "
              f"the rejected repair is on disk", file=sys.stderr)


def _deterministic_retry(ctx, model, alias_p, src, p_file, brief, glos,
                          candidate_text, misses, before, repair_out):
    """One targeted fix-gate re-ask for the still-missing deterministic
    strings. Reads the failed repair text, stages the retry only when the
    deterministic check passes; leaves p_file at `before` on any failure."""
    import tempfile
    t = ctx.t
    retry_flags = t / "07_fixes" / "_hot" / f"{alias_p}.flags.retry.md"
    _write_deterministic_flags(retry_flags, alias_p, misses)
    try:
        with tempfile.TemporaryDirectory(prefix="repair-retry-") as td:
            attempt = Path(td) / f"{alias_p}.md"
            attempt.write_text(candidate_text, encoding="utf-8")
            call.run(ctx, model, "fix-gate", str(repair_out), str(src), str(attempt),
                     str(retry_flags), str(brief), str(glos),
                     str(t / "06_qa" / "terms.txt"))
    finally:
        retry_flags.unlink(missing_ok=True)
    if stage_text(ctx, str(repair_out), None, str(p_file)) != 0:
        _restore_p_file(p_file, before)
        return None
    try:
        after = p_file.read_text(encoding="utf-8")
    except OSError:
        after = None
    if after is None:
        _restore_p_file(p_file, before)
        return None
    return after


def repair_change_review(ctx, alias_p, src, qfile, brief, glos, contested=False):
    """One repair pass on a -P whose change review FAILED (or stayed CONTESTED).

    Returns 0/non-zero.

    The change review flags additions, overcorrections and losses the polish
    fixer introduced. This is the change-review counterpart of
    :func:`repair_polished`: one fixer call on the flagged spans, staged through
    the same append-only seam and edit-guards. The caller must re-run the
    regression on the staged -P; the cached verdicts and flags are cleared here
    only after a real staging, so a failed or no-op repair leaves the previous
    text and its verdicts intact.

    ``contested`` targets a lone-dissent review: same seam, same guards, same
    bounded pass. A surviving dissent is never silently cured nor silently
    dropped: the caller re-buys the review on the repaired text, and if the
    dissent remains the repaired -P stands but the flags header still reads
    CONTESTED - the operator's decision (or the full-auto waiver) sees it.
    """
    t = ctx.t
    gate_ok = (change_review_contested(t, alias_p) if contested
               else change_review_failed(t, alias_p))
    if not gate_ok:
        return 1
    flags = t / "07_fixes" / "_hot" / f"{alias_p}.review-flags.md"
    if not flags.is_file():
        return 1
    eng = alias_p.split("-", 1)[0]
    try:
        model = ctx.roster.engine_model(eng)
    except SystemExit:
        return 1
    p_file = t / "05_pass2" / f"{alias_p}.md"
    try:
        before = p_file.read_text(encoding="utf-8")
    except Exception:
        return 1
    out = t / "07_fixes" / f"{alias_p}.review-repair.md"
    critique = t / "07_fixes" / "critique.md"
    call.run(ctx, model, "fix-review", str(out), str(src), str(p_file),
             str(flags), str(critique), str(brief), str(glos), str(qfile),
             purpose="repair")
    if stage_text(ctx, str(out), None, str(p_file)) != 0:
        return 1
    try:
        after = p_file.read_text(encoding="utf-8")
    except Exception:
        after = None
    if after is None:
        print("polish: change-review repair could not read the staged text - refusing the repair",
              file=sys.stderr)
        _restore_p_file(p_file, before)
        return 1
    misses = _deterministic_repair_misses(ctx, alias_p, after)
    if after == before and not misses:
        print("polish: change-review repair made no change - keeping the current -P and its flags",
              file=sys.stderr)
        return 1
    # The repair must not serve the change review by reverting an approved
    # polish fix: if a quoted span that was gone before is back, restore the
    # pre-repair text and keep the old verdicts bound to it.
    if _reject_polish_fix_undo(p_file, critique, before, after):
        return 1
    if misses:
        print("polish: change-review repair left deterministic flag(s) unresolved: "
              + ", ".join(f"{kind} {val!r}" for kind, val in misses)
              + " - one targeted re-ask", file=sys.stderr)
        _restore_p_file(p_file, before)
        after = _deterministic_retry(
            ctx, model, alias_p, src, p_file, brief, glos, after, misses, before,
            t / "07_fixes" / f"{alias_p}.review-repair.md")
        if after is None:
            print("polish: change-review repair did not apply (the deterministic re-ask "
                  "failed or was refused)", file=sys.stderr)
            return 1
        misses = _deterministic_repair_misses(ctx, alias_p, after)
        if misses:
            print("polish: change-review repair still leaves deterministic flag(s) "
                  "unresolved: " + ", ".join(f"{kind} {val!r}" for kind, val in misses)
                  + " - refusing the repair", file=sys.stderr)
            _restore_p_file(p_file, before)
            return 1
        if _reject_polish_fix_undo(p_file, critique, before, after):
            return 1
    # A staged replacement (or an unreadable post-stage file) invalidates the
    # cached verdicts and flags; clear them before the caller re-runs regression,
    # so no old verdict can be bound to the repaired text.
    clear_polished_verdicts(ctx, alias_p)
    return 0


def repair_polished(ctx, alias_p, src, qfile, brief, glos):
    """One repair pass on a failed polished text. Returns 0/non-zero."""
    t = ctx.t
    eng = alias_p.split("-", 1)[0]
    try:
        model = ctx.roster.engine_model(eng)
    except SystemExit:
        return 1
    flags = t / "07_fixes" / "_hot" / f"{alias_p}.flags.md"
    flags.parent.mkdir(parents=True, exist_ok=True)
    src_sentences = t / "06_qa" / "source-sentences.md"
    rc = checks.run_scores("flags", [
        "--gate", str(t / "05_pass2" / "_jury" / "gate"),
        "--questions", qfile,
        "--out-dir", str(t / "07_fixes" / "_hot"),
        "--align", str(t / "05_pass2" / "_jury" / "align"),
        "--sentences", str(src_sentences),
        "--binding", str(t / "03_glossary" / "binding.md"),
        "--inventions", str(t / "03_glossary" / "inventions.md"),
        "--terms", str(t / "06_qa" / "terms.txt"),
        "--cand", str(t / "05_pass2"),
        alias_p,
    ])
    if rc != 0:
        return 1
    try:
        if not re.search(r"^## ", flags.read_text(encoding="utf-8"), re.M):
            return 1
    except Exception:
        return 1
    p_file = t / "05_pass2" / f"{alias_p}.md"
    repair_out = t / "07_fixes" / f"{alias_p}.repair.md"
    try:
        before = p_file.read_text(encoding="utf-8")
    except OSError:
        before = None
    call.run(ctx, model, "fix-gate", str(repair_out),
           src, str(p_file), str(flags), brief, glos,
           str(t / "06_qa" / "terms.txt"))
    if stage_text(ctx, str(repair_out), None, str(p_file)) != 0:
        return 1
    try:
        after = p_file.read_text(encoding="utf-8")
    except OSError:
        after = None
    if after is None:
        print("polish: auto-repair could not read the staged text - refusing the repair",
              file=sys.stderr)
        _restore_p_file(p_file, before)
        return 1
    misses = _deterministic_repair_misses(ctx, alias_p, after)
    if after == before and not misses:
        print("polish: auto-repair made no change - keeping the current -P and its flags",
              file=sys.stderr)
        return 1
    if misses:
        print("polish: auto-repair left deterministic flag(s) unresolved: "
              + ", ".join(f"{kind} {val!r}" for kind, val in misses)
              + " - one targeted re-ask", file=sys.stderr)
        _restore_p_file(p_file, before)
        after = _deterministic_retry(ctx, model, alias_p, src, p_file, brief, glos,
                                     after, misses, before, repair_out)
        if after is None:
            print("polish: auto-repair did not apply (the deterministic re-ask "
                  "failed or was refused)", file=sys.stderr)
            return 1
        misses = _deterministic_repair_misses(ctx, alias_p, after)
        if misses:
            print("polish: auto-repair still leaves deterministic flag(s) unresolved: "
                  + ", ".join(f"{kind} {val!r}" for kind, val in misses)
                  + " - refusing the repair", file=sys.stderr)
            _restore_p_file(p_file, before)
            return 1
    # Note: unlike the change-review repair, a regression repair is NOT refused
    # for restoring a span an approved polish entry had removed: a QG/brief pin
    # or binding term outranks an editorial polish entry (Ribemont run: the
    # fix-gate repair restored the verbatim term "measured with the sunflower
    # standard"). The change-review repair keeps that guard.
    clear_polished_verdicts(ctx, alias_p)
    return 0
