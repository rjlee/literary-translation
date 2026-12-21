#!/usr/bin/env python3
"""fake_opencode.py — mock `opencode` CLI for tests. Real network never touched.

Cross-platform port of the retired bash fixture (tests/fixtures/fake_opencode.sh)
— same knobs, same emitted events, same side effects. Invoked as
`python3 <this file> run --agent <agent> -m MODEL --format json PROMPT-TEXT -f F ...`.

Masked behaviours of `opencode run --agent headless -m MODEL --format json PROMPT-TEXT -f F ...`:
  FAKE_MODE=success    (default) emit step_start + one text part + step_finish tokens/cost
  FAKE_MODE=error      emit a provider "error" event (call must wrap it into failure)
  FAKE_MODE=empty      emit no text part -> call "empty output" trap
  FAKE_MODE=exit       exit non-zero -> call "run failed" path
  FAKE_MODE=timeout    exit 124 (the code `timeout` uses) -> call propagates it,
                       so a caller can tell a budget verdict from a transient error
  FAKE_CALL_LOG=<path> append the model id per invocation (proves retry counts)
  FAKE_VERDICT=<text>  overrides the emitted text for NON-judge prompts (mutate,
                       fix-*, critique, factqa, ...) verbatim
  FAKE_JUDGE=<text>    forces judge/align prompts to emit this instead of valid
                       verdicts (for testing the parse/format guards)
  FAKE_JUDGE_CONTESTED_PATH=<substr>
                       fidelity-judge prompts attaching a path containing this
                       substring emit a Maybe (dissent) verdict on every QG
                       question: one stage's gate contested, the rest unaffected
  FAKE_READER_QUESTIONS / FAKE_READER_ANSWERS  serve the reader-questions and
                       reader-probe prompts distinctly (falling back to FAKE_VERDICT)

In success mode the emitted text depends on the prompt (judge/align prompts take
precedence over FAKE_VERDICT so tests get parseable verdicts by default):
  - judge-fidelity prompt -> one "Qnn|Yes|ok" line per QG question in the attached list
  - align prompt          -> one "Snn|OK|" line per numbered source sentence
  - judge-pair prompt     -> "WINNER|A\nWHY|fake"
  - other prompts         -> FAKE_VERDICT if set, else "FAKE:<MODEL>:<nargs-json>:ok"
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

STEP_START = '{"type":"step_start","sessionID":"ses_fake","part":{"type":"step-start","id":"p0"}}'
STEP_FINISH = ('{"type":"step_finish","sessionID":"ses_fake","part":{"reason":"stop",'
                '"tokens":{"total":100,"input":90,"output":10,"reasoning":0,'
                '"cache":{"write":0,"read":0}},"cost":0.000123}}')
ERROR = ('{"type":"error","sessionID":"ses_fake","error":{"name":"ProviderError",'
         '"data":{"message":"FAKE provider error"}}}')
CONTENT_FILTER = ('{"type":"error","sessionID":"ses_fake","error":{"type":'
                  '"provider.content-filter","message":"Upstream request failed: '
                  '[DataInspectionFailed] Input text data may contain inappropriate content.",'
                  '"status":400}}')

DEFAULT_INVENTIONS = """| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE PHRASE | IPA JOKE | JOKE | MECHANISM |
|---|---|---|---|---|---|---|---|
| Ted Deulars | Ted Deadloss | /tɛt dəlaʁ/ | /tɛd dɛdlɒs/ | dead loss | /dɛd lɒs/ | a hopeless case | free |
| Ted Deulars | Ted Doolally | /tɛt dəlaʁ/ | /tɛd duːlæli/ | doolally | /duːlæli/ | mad; pejorative surname | homophone |
| Ted Deulars | Ted DeLout | /tɛt dəlaʁ/ | /tɛd də laʊt/ | the lout | /ðə laʊt/ | a lout is a yob | homophone |"""

# Perfect audit answers for the calibration fixtures. Kept in sync by
# tests/test_idiom_gate.py, which scores these against the real key files.
IDIOM_CALIB_PERFECT = """IDIOM01|made a cold of duck|« il faisait un froid de canard »|CALQUE|word for word|render the sense of freezing
IDIOM02|beat the sole|« battaient la semelle »|CALQUE|word for word|use the ordinary verb for stamping feet
IDIOM03|had the heart on the hand|« avait le cœur sur la main »|CALQUE|word for word|render the sense of generosity
IDIOM04|took the decision to leave|« prit la décision de partir »|STIFF|nominalisation|use the verb decide
IDIOM05|the silence of the house was heavy to carry|« le silence de la maison était lourd à porter »|CALQUE|word for word|render the sense of the silence being hard to bear
IDIOM06|put the hand to the work|« mit la main à l'ouvrage »|CALQUE|word for word|use the ordinary phrase for setting to work
IDIOM07|it was falling ropes|« il tombait des cordes »|CALQUE|word for word|render the sense of heavy rain
IDIOM08|soaked her until the bones|« trempée jusqu'aux os »|CALQUE|word for word|render the sense of being soaked through
"""

IDIOM_REGRESSION_PERFECT = """IDIOM01|had the long arm|« avait le bras long »|CALQUE|word for word|render the sense of having influence
IDIOM02|executioner of the high works|« bourreau des hautes œuvres »|CALQUE|word for word|use the ordinary term for the executioner
IDIOM03|falling halberds|« tombe des hallebardes »|CALQUE|word for word|render the sense of very heavy rain
"""


def _files_arg(files):
    # printf '%s|' "${FILES[@]}" — one "|" per file, trailing when empty.
    if not files:
        return "|"
    return "|".join(files) + "|"


def _read_lines(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _first_file_matching(files, regex):
    for f in files:
        try:
            text = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(re.search(regex, line) for line in text.splitlines()):
            return f, text
    return None, None


def _counter(counter_path):
    n = 0
    try:
        n = int(Path(counter_path).read_text(encoding="utf-8").strip() or "0")
    except Exception:
        n = 0
    n += 1
    Path(counter_path).write_text(str(n), encoding="utf-8")
    return n


def _sed_capture(line, pattern):
    m = re.search(pattern, line)
    return m.group(1) if m else ""


def main():
    argv = sys.argv[1:]

    # Match the real engine, which writes UTF-8 regardless of console codepage.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    model = ""
    files = []
    prompt = ""
    prev = ""
    for a in argv:
        if prev == "-m":
            model = a
        if prev == "-f":
            files.append(a)
        if not a.startswith("-") and prev not in ("-m", "-f"):
            prompt = a
        prev = a

    prompt_text = prompt
    try:
        if Path(prompt).is_file():
            prompt_text = Path(prompt).read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # One line per invocation: a retry is visible as a second line, which is how the
    # "a timeout is not retried three times" rule is checked.
    call_log = os.environ.get("FAKE_CALL_LOG")
    if call_log:
        with open(call_log, "a", encoding="utf-8") as fh:
            fh.write(model + "\n")

    # FAKE_CONTENT_FILTER_MODEL=<substr>: models whose id contains it emit the
    # provider's real content-filter error event and exit 1 (the same shape the
    # live provider returned on 2026-12-21).
    cf_match = os.environ.get("FAKE_CONTENT_FILTER_MODEL", "")
    if cf_match and cf_match in model:
        print(CONTENT_FILTER)
        sys.exit(1)

    # FAKE_WRITE / FAKE_DELETE simulate a model that touches the tree during the
    # call, so the working-tree guard in call can be tested without a real agent.
    if os.environ.get("FAKE_WRITE"):
        with open(os.environ["FAKE_WRITE"], "a", encoding="utf-8") as fh:
            fh.write("stray\n")
    if os.environ.get("FAKE_DELETE"):
        try:
            Path(os.environ["FAKE_DELETE"]).unlink()
        except OSError:
            pass

    text = ""

    if "Your only job is to find places where" in prompt_text:
        # idiom-audit: the fixture target names select the answer, so calibration
        # and the real audit can be served deterministically without call order.
        names = {Path(f).name for f in files}
        if "calib.md" in names:
            first = os.environ.get("FAKE_IDIOM_CALIB_FIRST_MISS")
            if first:
                # The first draw for each judge is short one fault: a stochastic
                # judge missing once must not fail the gate, so this proves the
                # phase takes a second sample instead of refusing outright.
                n = _counter(os.path.join(os.environ["FAKE_IDIOM_CALIB_COUNTER"],
                                          "counter"))
                text = IDIOM_CALIB_PERFECT
                if n == 1:
                    text = "\n".join(l for l in text.splitlines()
                                     if not l.startswith("IDIOM04|")) + "\n"
            else:
                text = os.environ.get("FAKE_IDIOM_CALIB") or IDIOM_CALIB_PERFECT
        elif "regression.md" in names:
            text = os.environ.get("FAKE_IDIOM_REGRESSION") or IDIOM_REGRESSION_PERFECT
        else:
            text = os.environ.get("FAKE_IDIOM_TARGET") or "NO-ISSUES"

    elif "drafting a translation brief" in prompt_text:
        # A brief must carry numbered decisions (check-brief); the fixture waives
        # its one decision so the coverage checks have nothing to cite. When an
        # audience note is attached, add the Audience decision the brief phase requires.
        text = f"FAKE:{model}:{_files_arg(files)}:ok" + "\n\n## Decisions\n"
        aud = any(f.endswith("audience.md") for f in files)
        if aud:
            text += "- [R1] Audience: fixture readers; keep the register plain.\n"
            text += "- [R2] Fixture decision (waived: mock brief; no prose is produced from it).\n"
        else:
            text += "- [R1] Fixture decision (waived: mock brief; no prose is produced from it).\n"
        if os.environ.get("FAKE_BRIEF"):
            text = os.environ["FAKE_BRIEF"]

    elif "FIDELITY only" in prompt_text:
        judge_dir = os.environ.get("FAKE_JUDGE_DIR")
        if judge_dir:
            # serve j-<N>.txt by call counter, so a test can make the first judge call
            # malformed (e.g. a repeated verdict) and the re-ask clean
            n = _counter(os.path.join(judge_dir, "counter"))
            jf = os.path.join(judge_dir, f"j-{n}.txt")
            if Path(jf).is_file():
                text = Path(jf).read_text(encoding="utf-8", errors="replace")
            else:
                text = "Q01|Yes|ok\n"
        elif os.environ.get("FAKE_JUDGE"):
            text = os.environ["FAKE_JUDGE"]
        else:
            qf, _ = _first_file_matching(files, r"^Q[0-9]+\|QG\|")
            text = ""
            if qf:
                for line in _read_lines(qf):
                    n = _sed_capture(line, r"^Q([0-9]+)\|QG\|.*")
                    if n:
                        text += f"Q{n}|Yes|ok\n"
            if not text:
                text = "Q01|Yes|ok\n"
            # keep the model + attachments visible for shell assertions (ignored by parse_judge)
            text += f"# FAKE:{model}:{_files_arg(files)}:ok\n"
        # FAKE_FAULT_PATH: if an attachment path contains this substring, the candidate
        # carries a planted fault -> every QG verdict is No. Lets an end-to-end test make
        # calibration mutants fail (caught) while the real candidates stay clean.
        # Compare on a separator-normalised form: the knob is written in one spelling
        # by tests (POSIX-style) while real paths use the host separator.
        def _slashed(s):
            return s.replace("\\", "/")

        fault_path = os.environ.get("FAKE_FAULT_PATH")
        if fault_path:
            for f in files:
                if _slashed(fault_path) in _slashed(f):
                    # sed 's/|Yes|/|No|fault/' with command substitution: first match
                    # per line, trailing newline stripped.
                    text = "\n".join(
                        re.sub(r"\|Yes\|", "|No|fault", line, count=1)
                        for line in text.split("\n")
                    ).rstrip("\n")
                    break

        # FAKE_JUDGE_CONTESTED_PATH: if an attachment path contains this substring,
        # the judge dissents on every QG question instead of answering. A Maybe on
        # each question is a CONTESTED gate verdict, so an end-to-end test can make
        # one stage's gate contested (e.g. the polished text's regression) without
        # disturbing the pipeline's other judge calls. Every question gets a line:
        # check-verdicts rejects a verdict set with missing IDs.
        contest_path = os.environ.get("FAKE_JUDGE_CONTESTED_PATH")
        if contest_path and any(_slashed(contest_path) in _slashed(f) for f in files):
            qf, _ = _first_file_matching(files, r"^Q[0-9]+\|QG\|")
            text = ""
            if qf:
                for line in _read_lines(qf):
                    n = _sed_capture(line, r"^Q([0-9]+)\|QG\|.*")
                    if n:
                        text += f"Q{n}|Maybe|fixture dissent\n"
            if not text:
                text = "Q01|Maybe|fixture dissent\n"

    elif "COVERAGE sentence by sentence" in prompt_text:
        if os.environ.get("FAKE_JUDGE"):
            text = os.environ["FAKE_JUDGE"]
        else:
            text = ""
            sf, stext = _first_file_matching(files, r"^S[0-9]+:")
            if sf:
                for line in stext.splitlines():
                    n = _sed_capture(line, r"^S([0-9]+):.*")
                    if n:
                        text += f"S{n}|OK|\n"
            if not text:
                text = "S1|OK|\n"

    elif "strict bilingual revisor" in prompt_text:
        if os.environ.get("FAKE_REVIEW_DIR"):
            n = _counter(os.path.join(os.environ["FAKE_REVIEW_DIR"], "counter"))
            review_file = os.path.join(os.environ["FAKE_REVIEW_DIR"], f"review-{n}.txt")
            raw = ""
            if Path(review_file).is_file():
                raw = Path(review_file).read_text(encoding="utf-8", errors="replace").strip()
            if raw in ("OK", "FAIL"):
                verdict = "OK" if raw == "OK" else "ADDED"
                cf, ctext = _first_file_matching(files, r"^C[0-9]+\|")
                text = ""
                if cf:
                    for line in ctext.splitlines():
                        m = _sed_capture(line, r"^C([0-9]+)\|.*")
                        if m:
                            text += f"C{m}|{verdict}|fake\n"
                if not text:
                    text = f"C01|{verdict}|fake\n"
            elif raw:
                text = raw
            else:
                text = "C01|OK|fake\n"
        elif os.environ.get("FAKE_REVIEW_JUDGE"):
            text = os.environ["FAKE_REVIEW_JUDGE"]
        elif os.environ.get("FAKE_JUDGE"):
            text = os.environ["FAKE_JUDGE"]
        else:
            text = ""
            cf, ctext = _first_file_matching(files, r"^C[0-9]+\|")
            if cf:
                for line in ctext.splitlines():
                    n = _sed_capture(line, r"^C([0-9]+)\|.*")
                    if n:
                        text += f"C{n}|OK|fake\n"
            if not text:
                text = "C01|OK|fake\n"

    elif "editor of literary translations" in prompt_text:
        if os.environ.get("FAKE_JUDGE"):
            text = os.environ["FAKE_JUDGE"]
        else:
            text = "WINNER|A\nWHY|fake\n"

    elif os.environ.get("FAKE_CRITIQUE_DIR") and "bilingual literary editor" in prompt_text:
        # Distinct critique per invocation: a counter file gives each run its own list,
        # so tests can prove the union accumulates entries across runs (and the
        # post-polish advisory re-critique gets its own list).
        n = _counter(os.path.join(os.environ["FAKE_CRITIQUE_DIR"], "counter"))
        crit_file = os.path.join(os.environ["FAKE_CRITIQUE_DIR"], f"run-{n}.txt")
        if Path(crit_file).is_file():
            text = Path(crit_file).read_text(encoding="utf-8", errors="replace")
        else:
            text = "P1|TOO LITERAL|fallback"

    elif "CHANGE-REVIEW FLAG LIST" in prompt_text:
        # fix-review (the one auto-repair pass after a failed change review):
        # a dedicated knob keeps the repaired text distinct from the initial
        # fixer output, with FAKE_REPAIR_TEXT as the shared fallback.
        text = os.environ.get("FAKE_REVIEW_REPAIR_TEXT") or os.environ.get(
            "FAKE_REPAIR_TEXT") or os.environ.get("FAKE_VERDICT") or ""

    elif "FIX LIST naming specific passages" in prompt_text:
        # fix-gate (the one auto-repair pass in polish): a dedicated knob keeps the
        # repaired text distinct from the initial fixer output, so a test can prove
        # the -P was rewritten by the repair. Without the knob, fall back to the
        # same output the generic path used to produce (tests match on the files echoed).
        retry_text = os.environ.get("FAKE_REPAIR_RETRY_TEXT")
        if retry_text and _first_file_matching(files, r"^# Deterministic flags for")[0]:
            text = retry_text
        elif os.environ.get("FAKE_REPAIR_TEXT"):
            text = os.environ["FAKE_REPAIR_TEXT"]
        else:
            text = os.environ.get("FAKE_VERDICT") or f"FAKE:{model}:{_files_arg(files)}:ok"

    elif "Attached: the full French source text, the full current English translation, a POLISH LIST" in prompt_text:
        # fix-polish: a per-call file lets a test serve a distinct fix (and FIXLOG);
        # a second file proves the single-cycle cap cannot consume a second fix.
        if os.environ.get("FAKE_POLISH_DIR"):
            n = _counter(os.path.join(os.environ["FAKE_POLISH_DIR"], "counter"))
            polish_file = os.path.join(os.environ["FAKE_POLISH_DIR"], f"fix-{n}.txt")
            if Path(polish_file).is_file():
                text = Path(polish_file).read_text(encoding="utf-8", errors="replace")
            else:
                text = os.environ.get("FAKE_VERDICT") or ""
        else:
            text = os.environ.get("FAKE_VERDICT") or "FAKE:polished text"

    elif "generate fact-level questions ABOUT THE SOURCE" in prompt_text:
        text = os.environ.get("FAKE_FACTQA_QUESTIONS") or "1. What happened?\n2. Who did it?\n"

    elif "comparing two answer sheets" in prompt_text:
        # factqa-compare: SAME for every question in ANSWERS-A, so the chain is complete.
        a_file, a_text = _first_file_matching(files, r"^Q[0-9]+:")
        text = ""
        if a_file:
            for line in a_text.splitlines():
                n = _sed_capture(line, r"^Q([0-9]+):.*")
                if n:
                    text += f"Q{n}|SAME|\n"
        if not text:
            text = "Q1|SAME|\n"

    elif "You receive two attached files" in prompt_text:
        # factqa-answer: answer every numbered question with the same fixed line, so a
        # target and a shadow reading agree unless a test supplies FAKE_FACTQA_ANSWERS
        # or FAKE_FACTQA_DIR (a per-call counter, for a deliberate disagreement).
        if os.environ.get("FAKE_FACTQA_DIR"):
            n = _counter(os.path.join(os.environ["FAKE_FACTQA_DIR"], "counter"))
            fqa_file = os.path.join(os.environ["FAKE_FACTQA_DIR"], f"f-{n}.txt")
            if Path(fqa_file).is_file():
                text = Path(fqa_file).read_text(encoding="utf-8", errors="replace")
            else:
                text = "Q1: fake answer"
        elif os.environ.get("FAKE_FACTQA_ANSWERS"):
            text = os.environ["FAKE_FACTQA_ANSWERS"]
        else:
            qf, q_text = _first_file_matching(files, r"^[0-9]+[.)]\s")
            text = "Q1: fake answer\n"
            if qf:
                text = ""
                for line in q_text.splitlines():
                    n = _sed_capture(line, r"^([0-9]+)[.)]\s")
                    if n:
                        text += f"Q{n}: fake answer\n"
                if not text:
                    text = "Q1: fake answer\n"

    elif "designing a comprehension test" in prompt_text:
        text = (os.environ.get("FAKE_READER_QUESTIONS")
                or os.environ.get("FAKE_VERDICT")
                or "RQ1|Q: what is it?|MUST SAY: it is a thing|KEY: thing")

    elif "monolingual English reader" in prompt_text:
        text = (os.environ.get("FAKE_READER_ANSWERS")
                or os.environ.get("FAKE_VERDICT")
                or "RQ1|ANSWER: NOT TOLD|BASIS: none")

    elif "What English word or phrase do you hear" in prompt_text:
        text = f"HEAR|{os.environ.get('FAKE_HEAR', 'the lout')}"

    elif "Ruling R" in prompt_text:
        # ruling-question: echo back a single cited question for the ruling in the prompt.
        # FAKE_WAIVE_RULING serves the paratext waive path (SKIP|publish) instead.
        m = re.search(r"Ruling R([0-9][0-9]*)", prompt_text)
        rn = m.group(1) if m else "01"
        if os.environ.get("FAKE_WAIVE_RULING"):
            text = "SKIP|publish"
        else:
            text = f"Q01|QG|Mock ruling question for R{rn} (R{rn})."

    elif "judging invented English names" in prompt_text:
        # funny-judge prompt: candidates appear as "- Name: joke" bullets. Echo them as
        # a ranking; FAKE_FUNNY_REVERSE flips it so a test can show the winner moving.
        names = []
        for line in prompt.splitlines():
            m = re.match(r"^-\s*(.*):\s.*$", line)
            if m:
                names.append(m.group(1))
        funny_pick = os.environ.get("FAKE_FUNNY_PICK")
        if funny_pick:
            rest = [n for n in names if n != funny_pick]
            names = [funny_pick] + rest
        text = ""
        if os.environ.get("FAKE_FUNNY_REVERSE") == "1":
            n_total = len(names)
            for i in range(n_total - 1, -1, -1):
                text += f"RANK|{n_total - i}|{names[i]}\n"
        else:
            for i, n in enumerate(names):
                text += f"RANK|{i + 1}|{n}\n"
        if not text:
            text = "RANK|1|unknown"

    elif "inventing the licensed English names" in prompt_text:
        text = os.environ.get("FAKE_INVENTIONS") or DEFAULT_INVENTIONS

    elif "machine-checkable term-presence list" in prompt_text:
        text = os.environ.get("FAKE_TERMS") or "candidate"

    elif "translator's foreword" in prompt_text:
        # The default quotes the staged candidate ("candidate polished text"), so the
        # phase's check-foreword runs a true match; FAKE_FOREWORD supplies a mismatch.
        text = (os.environ.get("FAKE_FOREWORD")
                or 'This foreword flags the loaded material in "candidate polished text" for the reader.')

    else:
        text = os.environ.get("FAKE_VERDICT") or f"FAKE:{model}:{_files_arg(files)}:ok"

    mode = os.environ.get("FAKE_MODE", "success")

    if mode == "success":
        print(STEP_START)
        print(f'{{"type":"text","sessionID":"ses_fake","part":{{"type":"text","id":"p1","text":{json.dumps(text, ensure_ascii=False)}}}}}')
        print(STEP_FINISH)
    elif mode == "error":
        print(ERROR)
    elif mode == "empty":
        print(STEP_START)
        print(STEP_FINISH)
    elif mode == "exit":
        print("FAKE opencode crashed", file=sys.stderr)
        sys.exit(13)
    elif mode == "timeout":
        print(STEP_START)
        sys.exit(124)
    else:
        print(f"unknown FAKE_MODE {mode}", file=sys.stderr)
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
