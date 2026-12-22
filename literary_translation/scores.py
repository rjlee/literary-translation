#!/usr/bin/env python3
"""Quality-scored candidate pick, v2 (stdlib only).

Pick v2 = controls -> fidelity gate (pass/fail, source visible) -> pairwise
preference ranking (source hidden, Bradley-Terry) -> auto-select or escalate.

Subcommands:
  merge          <core> <suggestions> <out>       number a tiered question list
  split-mutants  <raw> <outdir>                   split mutate.md output into m1..m8.md + KEY.md
  calib          <questions> <calib-dir> <KEY.md> gate must catch every mutant, pass the parent
  flags          --gate <dir> --questions <q> --out-dir <d> alias...
                 write per-candidate lists of every non-Yes gate vote + reason (drives fix-gate)
                 [--align <dir> --sentences <f>] [--terms <t> --cand <dir>] also list
                 coverage misses and missing binding terms so the fixer can repair them
  verify         --gate <dir> --questions <q> [--align <dir> --cand <dir> --terms <t>]
                 [--factqa <dir> --adjudicate <dir>] [--write-adj] alias...
                 full status of one candidate; last line VERIFY PASS|CONTESTED|FAIL;
                 exit 0 clean, 3 contested (human decides), 2 fail (blocked)
  check-fixlog   <model-output> <critique> --out <text> [--fixlog-out <f>]
                 split the polished output from its FIXLOG, assert no leak, one log
                 entry per critique P-number, strip trailing blank lines; non-zero on fault
  check-critique <critique> <candidate>
                 assert consecutive P1..Pn (<=10), a known CATEGORY, each quoted English
                 span present in the candidate and each entry cites the French; non-zero
                 on fault; [--questions Q] also refuses an entry that removes a QG pin
  drop-critique  <critique> --questions Q [--brief B] [--candidate C]
                 remove polish entries that would remove a pinned rendering and
                 renumber the survivors; prints every drop with its Q or R number
  drop-unlocated <critique> <candidate>
                 remove P-entries whose quoted English span is not locatable in
                 the candidate (phantom findings) and renumber the survivors;
                 prints every drop with its reason; exit 2 on unreadable inputs
  pins-present   <text> --questions Q [--brief B]
                 advisory: every rendering the approved questions or brief
                 rulings pin must still occur in <text>; prints one MISSING
                 line per absent pin with its authority label; never refuses
                 (exit 2 only on unreadable inputs)
  typeset        <in> [<out>] [--indent N] [--check]
                 deterministic presentation pass: curly quotes, no blank-line runs, one
                 final newline, paragraph-convention indent; idempotent, no model
  reader-gaps    <questions> <answers> <out> [--gate]
                 score the monolingual reader probe: unanswered + possible-misread
                 items -> report; --gate exits 3 when a question is unanswered
  drop-waived-questions <questions> --brief <brief>
                 remove reader questions that demand a gloss the brief's MARK
                 decision waives ("no gloss"), renumber survivors; exit 2 on
                 unreadable/unparseable input
  shadow-diff    <target-answers> <shadow-answers> <out> [--check <dispositions>]
                 list questions where two independent English readings disagree;
                 --check requires one Qn|KEEP TARGET|KEEP SHADOW|BOTH WRONG line
                 with a reason per disagreement
  tokens-diff    <old> <new> <terms> <out> [--allow <file>]
                 list protected terms, italic spans and numbers lost or added
                 between two versions; exit 3 on an unallowed loss
  coverage-backstop <source> <target>
                 advisory structural coverage check (paragraph parity,
                 length-ratio band, repeated blocks); informs, never gates
  edit-guards   <before> <after> <source>
                 deterministic quality guards on a fixer-staged replacement:
                 silent deletion, verbatim source leakage and French
                 function-word skeletons in the newly written words refuse
                 the stage; exit 1 on violations, 2 on unusable inputs
  idiom-candidates <critique> <out> [--category CAT]
                 extract the quoted spans of the idiomaticity entries (IDIOMnn|phrase)
  idiom-report   <verdicts> <candidates> <out>
                 join the native-ear judge verdicts to the phrases -> advisory report
  pick           --gate <dir> --pairs <dir> --factqa <dir> --cand <dir> --questions <q>
                 [--terms <t>] [--mapping <m>] --out-sheet <f> [--out-shortlist-dir <d>] alias...
  dep-write      <stampfile> <path>...
                 record each input's sha256, so a derived artefact can be checked later
  dep-check      <stampfile> <path>...
                 exit 1 (listing them) if any recorded input has changed; 0 otherwise
  check-ids      <verdict-file> <kind>:<source> [--status]
  split-embedded <file> <marker-regex>   repair records merged onto one line
  pick-inventions <candidates> <glossary> <out> [--threshold N]
                 choose the closest-sounding pinned name per invent item
                 fail unless the verdict file names the source's IDs, each once
                 (sentence|change|qg; qg tolerates extra QQ lines); catches a
                 repeated ID masking a missing one. --status also rejects a line
                 whose status word is not one the parser understands.
  check-pair     <pair-file>
                 require exactly one valid WINNER|A|B|TIE line and no malformed
                 WINNER line, so a cached pair file is never silently reused
  check-questions <questions-file>
                 require numbered questions 1..N, each once, so a malformed
                 fact-QA question list cannot wedge every later fact-QA run
  check-foreword <foreword> <text>
                 assert every English phrase the foreword puts in double quotes
                 occurs in the approved translation; non-zero on a made-up quote
  check-audience <brief> <audience>
                 when an audience note was an input, assert the brief carries a
                 numbered Audience decision; a note nobody cites is a silent input
"""
import argparse
import difflib
import glob
import hashlib
import itertools
import json
import math
import os
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone

VERDICT_RE = re.compile(r"^Q(\d+)\s*\|\s*(Yes|No|Maybe)\s*(?:\|\s*(.*))?$", re.I)
PAIR_RE = re.compile(r"^WINNER\s*\|\s*(A|B|TIE)\s*$", re.I | re.M)
CMP_RE = re.compile(r"^Q(\d+)\s*\|\s*(SAME|DIFF)\s*\|", re.I)
BASELINE_SUFFIX = "-Z"
PENTRY_RE = re.compile(r"^P(\d+)\s*\|")                     # a critique polish-list entry
FIXLOG_RE = re.compile(r"^\s*[#>*_\s]*FIXLOG\b", re.I)      # tolerant FIXLOG header
REVIEW_RE = re.compile(
    r"^C(\d+)\s*\|\s*(OK|ADDED|OVERCORRECTED|LOST)\b\s*(?:[|—–-]\s*)?(.*)$", re.I)
# A non-Yes verdict whose rationale concludes the text passes (the judge's label
# and reason disagree) - a guard, not a gate; callers re-ask once.
CONTRADICTION_RE = re.compile(
    r"\b(pass(?:es|ed)?|no (?:violation|omission|omissions|addition|additions|change|changes|"
    r"clause-level)|nothing (?:added|omitted|changed)|does not violate|not a violation|"
    r"fully satisfies)\b", re.I)
# Quoted source/target prose is evidence, not the judge's conclusion. A cited
# "a cloud of gauze passed" contains the word "passed" but says nothing about
# whether the label and reason agree; stripping quotes before the conclusion
# test keeps the guard from abstaining a judge over the translation's own words.
QUOTED_SPAN_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”|«[^»\n]*»')
# A judge that flags one fault often certifies the remainder in the same
# sentence: "…; other pins (loins, counts, order) pass." That "pass" describes
# the subset, not the whole text, and is not a label/reason contradiction. The
# bare-word test treated it as one and abstained a correct qwen catch on a
# calibration mutant (m8, 2026-12-16).
SCOPED_PASS_RE = re.compile(
    r"\b(?:other|remaining|rest|others?|everything\s+else)\b[^.;]*?\bpass(?:es|ed)?\b"
    r"|\ball\s+(?:else|the\s+others?)\b[^.;]*?\bpass(?:es|ed)?\b", re.I)


def reason_reads_as_pass(reason):
    """True when a non-Yes rationale concludes the text passes (quotes ignored)."""
    cleaned = QUOTED_SPAN_RE.sub(" ", reason or "")
    cleaned = SCOPED_PASS_RE.sub(" ", cleaned)
    return bool(CONTRADICTION_RE.search(cleaned))


# --- recurring-objection detection (docs/similar-projects-review.md, candidate 1) ---
# A rework that fails to address a finding leaves the next re-critique repeating
# it; prozetta measured chunks burning nine redrafts on one complaint a human
# later proved wrong, and their lesson is that more attempts cannot settle what
# rework could not. Identity here is the finding's quoted English span(s) - the
# passage under critique is what a rework must change - using check-critique's
# own quote class (straight or curly doubles). The scaffolding around it (the
# P-number, which restarts each round; the CATEGORY; the French citation, which
# repeats across findings about the same source sentence; the trailing note)
# carries no identity and is excluded. Words are lowercased and truncated to six
# characters (prozetta's rule); two entries name the same objection when their
# token sets overlap by at least OBJECTION_OVERLAP_FLOOR of the shorter set.

OBJECTION_WORD_CHARS = 6        # prozetta truncates complaint words to 6 chars
OBJECTION_OVERLAP_FLOOR = 0.4   # prozetta's measured "same objection" floor
ENGLISH_SPAN_RE = re.compile(r'[“”"]([^“”"]+)[“”"]')


def objection_key(line):
    """Comparable identity of one critique-entry line, or None when it carries
    no locatable quoted span. The quoted English span(s) ARE the identity: the
    scaffolding around them (P-number, CATEGORY, French citation, note) repeats
    across findings about the same source sentence, so comparing it would match
    almost any two prose findings on function words alone - measured: two
    unrelated unquoted entries share "the"+"note" and land exactly on the 0.4
    floor. An entry without a quoted span therefore gets no identity and is
    excluded from recurrence tracking (fail-open toward continuing, never a
    guessed match). Words are lowercased and truncated to
    OBJECTION_WORD_CHARS; the result is a sorted tuple of distinct tokens."""
    if not line:
        return None
    body = re.sub(r"^P\d+\s*\|\s*", "", line.strip())
    spans = ENGLISH_SPAN_RE.findall(body)
    if not spans:
        return None
    words = {w[:OBJECTION_WORD_CHARS] for w in re.findall(r"\w+", " ".join(spans).lower())}
    return tuple(sorted(words)) if words else None


def objections_overlap(a, b):
    """True when two objection keys substantially name the same passage: shared
    tokens >= OBJECTION_OVERLAP_FLOOR of the shorter key's size. Either key
    None (nothing locatable to compare) -> False, never a guessed match."""
    if not a or not b:
        return False
    sa, sb = set(a), set(b)
    return len(sa & sb) >= OBJECTION_OVERLAP_FLOOR * min(len(sa), len(sb))


# The critique prompt's category list, verbatim. check-critique rejects an entry
# whose CATEGORY is not one of these: a category the polisher does not know how to
# honour is an unfixable instruction, and a drifted label ("Idiomaticity", "Too
# Literal") is the sign the model invented its own taxonomy instead of scanning.
CRITIQUE_CATEGORIES = (
    "TOO LITERAL",
    "OVER-PARTICULARISING",
    "OVER-GENERALISING",
    "FLAT IDIOM",
    "RHYTHM / REGISTER",
    "UNRESOLVED UCP",
    "SOFTENED CONSTRAINT",
    "UNIDIOMATIC COLLOCATION",
    "LITERAL TRAP",
    "DROPPED MARKED FEATURE",
    "INVENTED OR DRIFTED DETAIL",
)
# The single-run cap in prompts/critique.md; the merged union passes a higher --max.
DEFAULT_CRITIQUE_MAX = 10


# ---------- parsers ----------

def load_mapping(path):
    """Read MAPPING.keep-private lines 'alias -> engine [baseline]'."""
    m = {}
    if not path or not os.path.exists(path):
        return m
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or "->" not in line:
                continue
            left, right = line.split("->", 1)
            m[left.strip()] = right.strip().split()[0]
    return m


def parse_questions(path):
    """Lines 'Q01|QG|text' or 'Q01|QQ|text' -> list of (num, tier, text)."""
    qs = []
    if not os.path.exists(path):
        return qs
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            mm = re.match(r"^Q(\d+)\|(QG|QQ)\|(.*)$", line)
            if mm:
                qs.append((int(mm.group(1)), mm.group(2), mm.group(3)))
    return qs


def parse_judge(path):
    """Read a judge output file -> {qnum: (verdict, reason)}.

    The prompt forbids a second verdict for the same question; if a judge emits
    duplicates we take the first line and warn (deterministic, and matches the
    'do not revise' instruction)."""
    out = {}
    if not os.path.exists(path):
        return out
    dups = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            mm = VERDICT_RE.match(line)
            if mm:
                n = int(mm.group(1))
                if n in out:
                    dups.append(n)
                    continue
                out[n] = (mm.group(2).lower(), (mm.group(3) or "").strip())
    if dups:
        print(f"parse_judge: {path} repeats verdict(s) Q{sorted(set(dups))}; first kept", file=sys.stderr)
    return out


def parse_pair(path):
    """Read a judge-pair output -> 'a' | 'b' | 'tie' | None."""
    if not os.path.exists(path):
        return None
    mm = PAIR_RE.search(open(path, encoding="utf-8").read())
    return mm.group(1).lower() if mm else None


class FactqaIncomplete(Exception):
    """A fact-QA answer or comparison file is missing, repeated or unexpected IDs."""


def parse_compare(path):
    """Read a factqa-compare output -> set of question numbers marked DIFF."""
    diff = set()
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            mm = CMP_RE.match(line.strip())
            if mm and mm.group(2).upper() == "DIFF":
                diff.add(int(mm.group(1)))
    return diff


def factqa_expected(factqa_dir):
    """The exact question IDs the fact-QA chain must cover, from questions.md."""
    q = os.path.join(factqa_dir, "questions.md")
    ids = set(_question_text(q))
    if not ids:
        raise FactqaIncomplete(f"no question IDs in {q}")
    return ids


def checked_compare(path, expected):
    """parse_compare plus a completeness check: every question once, no extras.
    A truncated or malformed comparison would otherwise look like 'no misses'."""
    ids = _ids_from(path, r"^Q(\d+)\s*\|\s*(SAME|DIFF)\s*\|")
    seen = Counter(ids)
    dups = sorted(n for n, c in seen.items() if c > 1)
    missing = sorted(set(expected) - set(ids))
    extra = sorted(set(ids) - set(expected))
    if dups or missing or extra:
        parts = []
        if dups:
            parts.append("repeated " + ",".join(f"Q{n}" for n in dups))
        if missing:
            parts.append("missing " + ",".join(f"Q{n}" for n in missing))
        if extra:
            parts.append("unexpected " + ",".join(f"Q{n}" for n in extra))
        raise FactqaIncomplete(f"{path}: " + "; ".join(parts))
    return parse_compare(path)


ALIGN_RE = re.compile(r"^S(\d+)\s*\|\s*(OK|MISSING|CHANGED)\s*(?:\|\s*(.*))?$", re.I)


def parse_alignment(path):
    """Read an align output -> {sentence n: (status, note)}."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            mm = ALIGN_RE.match(line.strip())
            if mm:
                out[int(mm.group(1))] = (mm.group(2).lower(), (mm.group(3) or "").strip())
    return out


def alignment_status(align_dir, alias, min_judges=2):
    """{sentence n: [judges]} for sentences flagged MISSING/CHANGED by >= min_judges.

    Mechanical coverage check: a source sentence dropped or with a substituted
    entity is caught when a majority of judges agree, independent of the holistic
    'nothing omitted' gate question (which the pilot showed can be missed)."""
    flags = {}
    for judge, _run, path in gate_files(align_dir, alias):
        for n, (status, _note) in parse_alignment(path).items():
            if status in ("missing", "changed"):
                flags.setdefault(n, set()).add(judge)
    return {n: sorted(js) for n, js in sorted(flags.items()) if len(js) >= min_judges}


# ---------- polish change review (added / overcorrected material) ----------

def split_changes(old_text, new_text):
    """Sentence-level diff -> [(n, old_span, new_span)] for every changed span.

    The polish is meant to touch only the listed passages; this recovers exactly
    what changed so a reviewer can judge each change against the French (did it
    add, overcorrect, or drop anything)."""
    old = split_sentences(old_text)
    new = split_sentences(new_text)
    sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        o = " ".join(old[i1:i2]).strip()
        nw = " ".join(new[j1:j2]).strip()
        if o or nw:
            out.append((len(out) + 1, o, nw))
    return out


def parse_changes(path):
    """Read a change list ('C01|OLD: .. || NEW: ..') -> {n: (old, new)}."""
    out = {}
    for line in read(path).splitlines():
        mm = re.match(r"^C(\d+)\s*\|\s*(.*)$", line.strip())
        if mm:
            body = mm.group(2)
            old, _, new = body.partition("||")
            out[int(mm.group(1))] = (old.strip(), new.strip())
    return out


def parse_review(path):
    """Read a review verdict file -> {n: (verdict, reason)}."""
    out = {}
    for line in read(path).splitlines():
        mm = REVIEW_RE.match(line.strip())
        if mm:
            out[int(mm.group(1))] = (mm.group(2).lower(), (mm.group(3) or "").strip())
    return out


def review_status(changes, files):
    """Aggregate change-review verdicts across judges.

    Per change: FAIL if a majority says non-OK (ADDED/OVERCORRECTED/LOST/missing);
    CONTESTED if the non-OK share is >= 1/3 (or any non-OK with fewer than 3 votes).
    Returns (status, fails, contested, detail) with detail[n] = [(judge, verdict, reason)]."""
    if not files:
        return "NO-REVIEW", [], [], {}
    votes = {n: [] for n in changes}
    detail = {}
    for judge, _run, path in files:
        v = parse_review(path)
        for n in changes:
            verdict, reason = v.get(n, ("missing", "unanswered"))
            votes[n].append(verdict)
            if verdict != "ok":
                detail.setdefault(n, []).append((judge, verdict, reason))
    fails, contested = [], []
    for n in changes:
        non_ok = [x for x in votes[n] if x != "ok"]
        total = len(votes[n])
        if total and len(non_ok) * 2 > total:
            fails.append(n)
        elif non_ok and (total < 3 or len(non_ok) * 3 >= total):
            contested.append(n)
    status = "FAIL" if fails else ("CONTESTED" if contested else "PASS")
    return status, fails, contested, detail


def load_terms(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [l.strip() for l in fh if l.strip()]


def read(path):
    return open(path, encoding="utf-8").read() if os.path.exists(path) else ""


# ---------- per-tier counts (kept for calib reporting) ----------

def sub_scores(questions, verdicts):
    """Per-tier subscores: (yes, maybe, no, pct) where pct = (yes + .5*maybe)/total."""
    res = {"gate": {"yes": 0, "maybe": 0, "no": 0, "total": 0, "pct": None},
           "quality": {"yes": 0, "maybe": 0, "no": 0, "total": 0, "pct": None}}
    tier_key = {"QG": "gate", "QQ": "quality"}
    for num, tier, _ in questions:
        key = tier_key.get(tier)
        if key is None:
            continue
        v, _ = verdicts.get(num, ("maybe", ""))  # unanswered counts as Maybe
        res[key][v if v in ("yes", "no", "maybe") else "maybe"] += 1
        res[key]["total"] += 1
    for tier in res:
        t = res[tier]
        if t["total"]:
            t["pct"] = round(100 * (t["yes"] + 0.5 * t["maybe"]) / t["total"], 1)
    return res


# ---------- fidelity gate ----------

def gate_aliases(gate_dir):
    """Every alias with at least one gate verdict: the candidates that were judged."""
    if not gate_dir or not os.path.isdir(gate_dir):
        return []
    out = set()
    for f in os.listdir(gate_dir):
        if f.endswith(".md") and "--" in f:
            out.add(f.split("--", 1)[0])
    return sorted(out)


def gate_files(gate_dir, alias):
    """All gate verdict files for alias -> list of (judge, run, path)."""
    out = []
    if not gate_dir or not os.path.isdir(gate_dir):
        return out
    pre = alias + "--"
    for f in sorted(os.listdir(gate_dir)):
        if not (f.startswith(pre) and f.endswith(".md")):
            continue
        rest = f[len(pre):-3]
        mm = re.match(r"^([A-Za-z0-9_]+)(?:-r(\d+))?$", rest)
        if not mm:
            continue
        out.append((mm.group(1), int(mm.group(2) or 1), os.path.join(gate_dir, f)))
    return out


def gate_flips(files):
    """qnum -> set of judges who voted non-Yes in an earlier run and Yes in a later run.

    A verdict that flipped No/Maybe -> Yes on a rerun is residual risk (the first
    read was challenging it), not a clean pass - the decision sheet surfaces it so
    the operator reviews those questions."""
    seq = {}
    for judge, run, path in sorted(files, key=lambda t: (t[0], t[1])):
        for n, (verdict, _reason) in parse_judge(path).items():
            seq.setdefault(n, {}).setdefault(judge, []).append(verdict)
    flips = {}
    for n, by_judge in seq.items():
        for judge, verdicts in by_judge.items():
            saw_non_yes = False
            for ver in verdicts:
                if ver != "yes":
                    saw_non_yes = True
                elif saw_non_yes:
                    flips.setdefault(n, set()).add(judge)
                    break
    return flips


def contradictory_verdicts(questions, files):
    """[(judge, qnum, verdict, reason)] for non-Yes QG verdicts whose reason reads
    as a pass (label/reason disagreement). Callers re-ask these once."""
    qg = {n for n, t, _ in questions if t == "QG"}
    out = []
    for judge, _run, path in files:
        for n, (verdict, reason) in parse_judge(path).items():
            if n in qg and verdict in ("no", "maybe") and reason_reads_as_pass(reason):
                out.append((judge, n, verdict, reason))
    return out


def duplicate_verdicts(path, qg_questions):
    """Question numbers in qg_questions that appear on more than one verdict line.

    The judge prompt requires exactly one line per question. A duplicate means the
    judge restated or revised an answer; parse_judge keeps the first, which would
    silently discard a revision. The caller should treat the file as unreliable and
    re-ask the judge once (same path as a label/reason contradiction)."""
    seen = {}
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            mm = VERDICT_RE.match(line.strip())
            if not mm:
                continue
            n = int(mm.group(1))
            if n in qg_questions:
                seen[n] = seen.get(n, 0) + 1
    return sorted(n for n, c in seen.items() if c > 1)


ABSTAIN_RE = re.compile(r"abstain", re.I)


def _abstained(path):
    """True when a verdict file is a recorded abstention (every line Maybe)."""
    v = parse_judge(path)
    return bool(v) and all(verdict == "maybe" and ABSTAIN_RE.search(reason or "")
                           for verdict, reason in v.values())


def gate_status(questions, files):
    """Aggregate QG verdicts across judge runs.

    Per question: FAIL if a strict majority of votes is No; CONTESTED if the No
    share is >= 1/3 (or any No when fewer than 3 votes); a smaller lone dissent
    (e.g. 1 of 6 after a rerun) is a note only. Candidate status is the worst
    question status.
    Returns (status, fails, contested, detail) where detail maps qnum -> list of
    (judge, verdict, reason) for every non-Yes vote."""
    qg = [n for n, t, _ in questions if t == "QG"]
    if not files:
        return "NO-GATE", [], [], {}
    votes = {n: [] for n in qg}
    detail = {}
    real = []
    for judge, run, path in files:
        if _abstained(path):
            # A judge whose output was still malformed after retry abstains. Its
            # Maybe lines must not turn every question CONTESTED (that stalled a
            # whole run); it is recorded and removed from the vote.
            detail.setdefault(0, []).append((judge, "maybe", "abstained (malformed output)"))
            continue
        real.append((judge, run, path))
    # Quorum is a majority of the PANEL, not of the files on disk: a rerun adds
    # files without adding judges, and a two-judge panel must need both voices.
    panel = {j for j, _r, _p in files}
    needed = len(panel) // 2 + 1
    # One judge, however many times it re-read, is still one voice. A judge that
    # abstained in one run but produced a usable verdict in another counts once.
    if len({j for j, _r, _p in real}) < needed:
        return "CONTESTED", [], list(qg), detail
    # One vote per judge: the latest usable run, not every run on disk. A partial
    # rerun (some judges have -r2, others only -r1) used to let one judge's two
    # files outvote another judge's one, which turned a single dissent into a
    # majority FAIL. Older runs stay on disk for gate_flips, not for counting.
    latest = {}
    for judge, run, path in real:
        prev = latest.get(judge)
        if prev is None or run > prev[1]:
            latest[judge] = (judge, run, path)
    for judge, run, path in sorted(latest.values(), key=lambda t: t[0]):
        v = parse_judge(path)
        for n in qg:
            verdict, reason = v.get(n, ("maybe", "unanswered"))
            votes[n].append(verdict)
            if verdict != "yes":
                detail.setdefault(n, []).append((judge, verdict, reason))
    # A dissent that a rerun flipped to Yes is still evidence: the first read
    # challenged that passage. Record the latest non-Yes vote per judge for every
    # question where an earlier run was non-Yes, so the notes and the fix list keep
    # pointing at it even though the tally now sees only the latest voice.
    hist = {}
    for judge, run, path in sorted(real, key=lambda t: (t[0], t[1])):
        for n, (verdict, reason) in parse_judge(path).items():
            # Gate questions only: a judge's note on a QQ line is not gate evidence.
            if n in qg and verdict != "yes":
                hist[(judge, n)] = (verdict, reason)
    for (judge, n), (verdict, reason) in sorted(hist.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if any(j == judge for j, _v, _r in detail.get(n, [])):
            continue
        detail.setdefault(n, []).append((judge, verdict, reason))
    fails, contested = [], []
    for n in qg:
        no, total = votes[n].count("no"), len(votes[n])
        maybe = votes[n].count("maybe")
        if no * 2 > total:
            fails.append(n)
        elif no and (total < 3 or no * 3 >= total):
            contested.append(n)
        elif maybe and (total < 3 or maybe * 3 >= total):
            # An unanswered question (a missing verdict line = maybe) or one Maybe
            # of three is a dissent, not a pass: a single Maybe must not vanish
            # into a 2-of-3 Yes majority (an earlier run: Q2 read PASS while one judge never
            # answered it). This mirrors the No rule above.
            contested.append(n)
    status = "FAIL" if fails else ("CONTESTED" if contested else "PASS")
    return status, fails, contested, detail


def factqa_miss(factqa_dir, alias):
    """Questions marked DIFF in both compare runs (or the only run). None if no fact-QA.
    Questions whose two source-answer runs disagreed (answers-source.unverified) are
    excluded: the source truth is not trustworthy, so a DIFF cannot confirm a miss."""
    if not factqa_dir:
        return None
    cmp1 = os.path.join(factqa_dir, alias + ".cmp.md")
    if not os.path.exists(cmp1):
        return None
    expected = factqa_expected(factqa_dir)
    d1 = checked_compare(cmp1, expected)
    cmp2 = os.path.join(factqa_dir, alias + ".cmp2.md")
    d2 = None
    if os.path.exists(cmp2):
        # The second pass may be restricted to the questions run one marked
        # DIFF: those are the only verdicts that can change the miss set.
        # Accept either the full sheet (older runs) or exactly that DIFF set;
        # anything else is a truncated or hand-shrunk file and must refuse, or
        # a missing second verdict would silently clear a confirmed miss.
        ids2 = _ids_from(cmp2, r"^Q(\d+)\s*\|\s*(SAME|DIFF)\s*\|")
        if set(ids2) == set(expected):
            d2 = checked_compare(cmp2, expected)
        elif set(ids2) == d1 or (not d1 and set(ids2) <= set(expected)):
            if len(ids2) != len(set(ids2)):
                dup = sorted(n for n in set(ids2) if ids2.count(n) > 1)
                raise FactqaIncomplete(f"{cmp2}: repeated " + ",".join(f"Q{n}" for n in dup))
            d2 = parse_compare(cmp2)
        else:
            raise FactqaIncomplete(
                f"{cmp2}: covers {sorted(set(ids2))}, but the recheck set is "
                f"{sorted(d1)} and the full set is {sorted(expected)}")
    miss = d1 if d2 is None else (d1 & d2)
    # A refusal is not agreement. Apply after the intersection because this rule is
    # deterministic and does not depend on the comparator having agreed with itself.
    miss = miss | refusal_overrides(factqa_dir, alias)
    up = os.path.join(factqa_dir, "answers-source.unverified")
    if os.path.exists(up):
        miss = miss - {int(x) for x in read(up).split() if x.strip().isdigit()}
    return sorted(miss)


_NOT_COVERED_RE = re.compile(r"^\W*not\s+covered\b", re.I)

# An answer that says the text does not state the fact cannot be SAME as an answer
# that states it. an earlier run's Q56 read "the helicopter's own location is not stated" and
# the comparator still scored it SAME against the source's "in a hangar of the
# U.S. Air Forces", because both answers contained "hangar" and "US Air Force".
# Surface words agreed while the referent did not.
_DECLINE_RE = re.compile(
    r"\b(?:is|are|was|were|remains?)?\s*(?:not|never)\s+"
    r"(?:stated|specified|mentioned|said|given|made\s+clear|reported|shown)\b"
    r"|\bdoes(?:\s+not|n't)\s+(?:say|state|specify|mention|tell)\b"
    r"|\bno\s+(?:information|mention|statement)\b", re.I)

# A decline scoped to an open question ("does not say whom ...", "whom ... is
# not stated") is not a refusal of the source's fact when the answer still
# carries everything the source says: the source leaves that detail unstated
# too. A measured run's Q15 candidates read "The text does not say whom he was
# ordered to look at; he looked" and "whom/what he was ordered to look at is
# not stated" against the source's "ordered to look - he looked" - both SAME
# comparison passes, yet the override turned them into misses. A definite-NP
# decline ("the location is not stated") or a that-clause denial ("does not
# state that he looked") is untouched: those deny what the source states.
_OPEN_DECLINE_RE = re.compile(
    r"\b(?:not|never)\s+(?:says?|states?|specif(?:y|ies)|mentions?|tells?|"
    r"makes?\s+clear|reports?|shows?)\b[^.;:]{0,60}?"
    r"\b(?:who|whom|whose|what|which|where|when|why|how|whether)\b"
    r"|\b(?:who|whom|whose|what|which|where|when|why|how|whether)\b"
    r"[^.;:]{0,80}?\b(?:is|are|was|were|remains?)\s+(?:not|never)\s+"
    r"(?:stated|specified|mentioned|said|reported|shown)\b", re.I)


def answers_decline(s):
    """True when an answer explicitly says the text does not carry the fact."""
    text = re.sub(r"\[[^\]]*\]", " ", s or "")   # drop [cited span]
    return bool(_DECLINE_RE.search(text))


def _declines_only_an_unstated_detail(cand, truth):
    """True when a wh-scoped decline does not deny anything the source states.

    The candidate must still carry every content word of the source answer.
    The Q15 shape (see ``_OPEN_DECLINE_RE``) is agreement about a detail the
    source leaves unstated; the hangar refusal is not, because the source's
    "U.S. Air Forces" is absent from the candidate.
    """
    if not _OPEN_DECLINE_RE.search(cand or ""):
        return False
    t = _content(_norm_ans(truth))
    c = _content(_norm_ans(cand))
    return bool(t) and t <= c


def refusal_overrides(factqa_dir, alias):
    """Question numbers the comparator called SAME although the candidate answer
    declines to state the fact. Deterministic: no model call, so it holds even if
    the comparator is having a bad day."""
    ans = _answers(os.path.join(factqa_dir, alias + ".ans.md"))
    src = _answers(os.path.join(factqa_dir, "answers-source.md"))
    out = set()
    for n, cand in ans.items():
        truth = src.get(n)
        if truth is None:
            continue
        if answers_decline(cand) and not answers_decline(truth) \
           and not answers_missing(truth) \
           and not _declines_only_an_unstated_detail(cand, truth):
            out.add(n)
    return out



def answers_missing(s):
    """True when a source-answer run declined to state a fact.

    The answer prompt tells the model to write NOT COVERED rather than infer. A
    refusal is not a contradicting fact: excluding on it throws away a question
    the other run resolved from nearby context.
    """
    return not (s or "").strip() or bool(_NOT_COVERED_RE.match((s or "").strip()))


def answers_conflict(a, b):
    """True only when BOTH runs state a fact and the facts differ.

    A refusal on either side is not a conflict (the adjudication path resolves a
    candidate DIFF with the source visible). This is the whole exclusion rule.
    """
    if answers_missing(a) or answers_missing(b):
        return False
    return not answers_agree(a, b)


def _answers(path):
    out = {}
    for line in read(path).splitlines():
        mm = re.match(r"^Q(\d+)\s*[:|]\s*(.*)$", line.strip())
        if mm:
            out[int(mm.group(1))] = mm.group(2).strip()
    return out


def _question_text(path):
    """Question text by number. Accepts 'Qn: text' and the numbered 'N. text' list
    the fact-QA questions use - without the numbered form the adjudication file
    carried '?' where the question should be, so the adjudicator saw only the
    source answer."""
    out = _answers(path)
    for line in read(path).splitlines():
        mm = re.match(r"^\s*(\d+)[.)]\s+(.*)$", line.strip())
        if mm:
            out.setdefault(int(mm.group(1)), mm.group(2).strip())
    return out


_NUM_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
              "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
              "eleven": "11", "twelve": "12", "twenty": "20"}


def _norm_ans(s):
    s = (s or "").casefold().replace("\u2019", "'")
    s = re.sub(r"\([^)]*\)", " ", s)          # drop parenthetical asides
    s = re.sub(r"\[[^\]]*\]", " ", s)         # drop [cited span] evidence (factqa-answer)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = []
    for t in s.split():
        t = _NUM_WORDS.get(t, t)
        if len(t) > 4:
            t = re.sub(r"(ed|es|s)$", "", t)   # crude stem: croaked->croak, knots->knot
        toks.append(t)
    return " ".join(toks)


_NEGATION_RE = re.compile(
    r"\b(?:not|never|no|none|nobody|nothing|neither|nor|without)\b|n't\b", re.I)


def _negated(s):
    return bool(_NEGATION_RE.search(s or ""))


_AGREE_STOP = frozenset("""a an the of and or is are was were be been being his her
their its it this that these those to in on at by for with from as not no never
none nobody nothing neither nor without do does did done have has had""".split())


def _content(norm):
    """Content tokens of a normalised answer (stopwords removed)."""
    return {t for t in norm.split() if t not in _AGREE_STOP}


def answers_agree(a, b):
    """Tolerant agreement test for two short answers to the same fact question:
    catches contradictions (narrator vs Laura; no tribe vs Sioux; did vs did not)
    without flagging paraphrase (ten years vs 10 years; croak vs croaked)."""
    na, nb = _norm_ans(a), _norm_ans(b)
    if not na or not nb:
        return False
    # Set overlap cannot see a short polarity reversal ("he did it" vs "he did
    # not do it" still shares 3 of 6 tokens). Treat any disagreement about the
    # presence of a negation as a disagreement, even when the rest overlaps.
    if _negated(a) != _negated(b):
        return False
    if na and nb and (na == nb or na in nb or nb in na):
        return True
    # Sharing a definite article is not sharing a fact: "the Sioux" vs "the
    # Americans" scored 1/3 overlap and agreed. Compare content words only, and
    # fall back to the full token sets when an answer is nothing but stopwords.
    ta, tb = _content(na), _content(nb)
    if not ta or not tb:
        ta, tb = set(na.split()), set(nb.split())
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.3


def cmd_factqa_source_agree_filter(argv):
    """factqa-source-agree-filter <judge-output> <out-unverified>

    Parse the agreement judge's output ('NONE', or Q-numbers one per line) into the
    unverified list. Exit non-zero if nothing parseable, so the caller can fall
    back to the token-overlap check."""
    ap = argparse.ArgumentParser(prog="scores.py factqa-source-agree-filter")
    ap.add_argument("judge_output")
    ap.add_argument("out")
    ap.add_argument("--answers", help="first source-answer set")
    ap.add_argument("--answers2", help="second source-answer set")
    a = ap.parse_args(argv)
    src, out = a.judge_output, a.out
    txt = read(src)
    nums, none = [], False
    for line in txt.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"(?i)none\.?", s):
            none = True
            continue
        m = re.fullmatch(r"(?i)q?(\d+)\.?", s)
        if m:
            nums.append(int(m.group(1)))
    if not nums and not none:
        sys.exit("factqa-source-agree-filter: no question numbers in the judge output")
    unverified = sorted(set(nums))
    dropped = []
    if a.answers and a.answers2:
        A, B = _answers(a.answers), _answers(a.answers2)
        kept = []
        for n in unverified:
            if answers_conflict(A.get(n, ""), B.get(n, "")):
                kept.append(n)
            else:
                dropped.append(n)
        unverified = kept
    if dropped:
        print("factqa: not a fact conflict, kept in the gate: Q"
              + ",Q".join(f"{n:02d}" for n in dropped))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for n in unverified:
            f.write(f"{n}\n")
    if unverified:
        print("factqa: source answers materially disagree on Q"
              + ",Q".join(f"{n:02d}" for n in unverified)
              + " - excluded from fact-QA misses")
    else:
        print("factqa: the two source-answer runs agree on every question")


def cmd_factqa_source_check(argv):
    """factqa-source-check <answers-source> <answers-source2> <out-unverified>

    Two independent source-answer runs (different model families) must agree on
    each question's source fact. Where they disagree the 'source truth' is
    unreliable, so a candidate DIFF on that question cannot count as a miss - the
    Q14/Q64 class, where a wrong source answer failed correct translations. Writes
    the disagreeing question numbers (one per line) to <out-unverified>."""
    a1, a2, out = argv
    A, B = _answers(a1), _answers(a2)
    if not A and not B:
        sys.exit("factqa-source-check: no Q lines in either source-answer file")
    unverified = sorted(n for n in set(A) | set(B)
                        if answers_conflict(A.get(n, ""), B.get(n, "")))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for n in unverified:
            f.write(f"{n}\n")
    if unverified:
        print("factqa: source answers disagree on Q"
              + ",Q".join(f"{n:02d}" for n in unverified)
              + " - excluded from fact-QA misses")
    else:
        print("factqa: the two source-answer runs agree on every question")


MAX_UNVERIFIED_SHARE = 1.0 / 3.0


def check_unverified_share(answers, unverified):
    """Refuse when the agreement check excludes too much of the fact-QA set.

    Two source-answer runs are allowed to disagree on a handful of questions, and
    those questions are dropped from the miss count. But when most of them are
    dropped the fact-QA gate is silently doing nothing, which is worse than
    running without it. In an earlier run an empty agreement-judge reply plus a stale answer
    pair excluded 52 of 75 questions; the run then reported a clean fact-QA it had
    never checked. Past a third, the caller must stop and fix the evidence.
    """
    total = len(_answers(answers))
    bad = len([l for l in read(unverified).splitlines() if l.strip()])
    if total >= 8 and bad / total > MAX_UNVERIFIED_SHARE:
        sys.exit(f"factqa: {bad} of {total} questions excluded from fact-QA "
                 f"(more than a third) - the source answers are not usable; "
                 f"re-run factqa-all")


def write_adjudication_questions(factqa_dir, alias, misses):
    """One QG question per fact-QA miss -> <alias>.adj.md (numbered Q01.. locally).
    Returns the path, or None if nothing to adjudicate."""
    if not misses:
        return None
    qs = _question_text(os.path.join(factqa_dir, "questions.md"))
    ans = _answers(os.path.join(factqa_dir, "answers-source.md"))
    path = os.path.join(factqa_dir, alias + ".adj.md")
    with open(path, "w", encoding="utf-8") as f:
        for i, n in enumerate(misses, 1):
            f.write(f"Q{i:02d}|QG|Fact check (source Q{n}): {qs.get(n, '?')} "
                    f"The source answer is: {ans.get(n, '?')}. "
                    f"The translation preserves this fact (same person, action, object, "
                    f"number, polarity, order, attribution), whatever words it uses.\n")
    return path


def factqa_adjudication(factqa_dir, adj_dir, alias, misses):
    """(status, detail) from judges' verdicts on the adjudication questions.
    PASS = every miss cleared; FAIL = a miss confirmed by majority; CONTESTED otherwise;
    None = adjudication not run yet."""
    if not misses or not adj_dir:
        return None, {}
    qpath = os.path.join(factqa_dir, alias + ".adj.md")
    files = gate_files(adj_dir, alias)
    if not os.path.exists(qpath) or not files:
        return None, {}
    # A majority clears. The gate asks "can this candidate ship", so a 2-of-3
    # source-visible "this miss is not real" is a decision, not a tie. Only a
    # split with no majority (1-1-1, or 1-1 with an abstention) escalates.
    qs = parse_questions(qpath)
    qg = [n for n, t, _ in qs if t == "QG"]
    votes = {n: [] for n in qg}
    detail = {}
    for judge, run, path in files:
        if _abstained(path):
            detail.setdefault(0, []).append((judge, "maybe", "abstained (malformed output)"))
            continue
        v = parse_judge(path)
        for n in qg:
            verdict, reason = v.get(n, ("maybe", "unanswered"))
            votes[n].append(verdict)
            if verdict != "yes":
                detail.setdefault(n, []).append((judge, verdict, reason))
    fail = any(v.count("no") * 2 > len(v) for v in votes.values())
    clear = all(v.count("yes") * 2 > len(v) for v in votes.values())
    status = "FAIL" if fail else ("PASS" if clear else "CONTESTED")
    relabel = {i + 1: n for i, n in enumerate(misses)}
    detail = {f"fq{relabel.get(k, k)}": val for k, val in detail.items()}
    return status, detail


def _norm_term_text(s):
    """Fold the markup that differs between a term and a valid rendering.

    Italics around a name ('*la Blanchotte*'), typographic apostrophes and runs
    of whitespace are presentation, not wording; the term check compares words."""
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = re.sub(r"[*_`]", "", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def term_present(text, term):
    return _norm_term_text(term) in _norm_term_text(text)


def term_presence(text, terms):
    present = sum(1 for t in terms if term_present(text, t))
    return present, len(terms)


def missing_terms(text, terms):
    """Binding terms absent from the translation (case-insensitive, markup-folded)."""
    return [t for t in terms if not term_present(text, t)]


def _term_variants(term):
    """The singular/plural forms a term may legitimately take in a translation."""
    out = []
    if len(term) > 3 and term.endswith("es"):
        out += [term[:-2], term[:-1]]
    elif len(term) > 3 and term.endswith("s"):
        out.append(term[:-1])
    else:
        out.append(term + "s")
    return [v for v in out if v and v != term]


def _term_stem(term):
    """The inflection-free stem a term's renderings are built from.

    Mirrors _term_variants: the stem is what the singular/plural inflections
    are built from, so any whole word sharing this stem is a candidate
    rendering of the term.
    """
    if len(term) > 3 and term.endswith("es"):
        return term[:-2]
    if len(term) > 3 and term.endswith("s"):
        return term[:-1]
    return term


def term_consistency(text, terms):
    """Flag terms rendered two or more distinct ways (inflection-aware).

    Returns [(term, [(rendering, count), ...]), ...] for terms whose
    occurrences include two or more distinct renderings, each list sorted
    by count (desc) then rendering. Every whole-word occurrence of a term
    or its legitimate inflections (_term_variants) folds to the pinned
    term; any other whole word sharing the term's stem is a distinct
    rendering. Markup and case are folded by _norm_term_text, so
    presentation differences are not renderings. Advisory only - this
    never fails a gate.

    Multi-word phrases are matched by their head (last) word's stem;
    determiner variation (e.g. "la" vs "les") is not detected.
    """
    norm_text = _norm_term_text(text)
    out = []
    for term in terms:
        nterm = _norm_term_text(term)
        if not nterm:
            continue
        variants = {_norm_term_text(v) for v in [term] + _term_variants(term)}
        counts = {}
        if " " in nterm:
            # Multi-word phrase: the head (last) word carries the inflection.
            # Match the phrase with an inflected head; legitimate variants
            # fold to the pinned form, anything else sharing the head stem is
            # a distinct rendering.
            words = nterm.split()
            head = _term_stem(words[-1])
            pat = (r"\b" + r" ".join(re.escape(w) for w in words[:-1])
                   + " " + re.escape(head) + r"[\w']*")
            for m in re.finditer(pat, norm_text):
                hit = m.group(0)
                key = nterm if hit in variants else hit
                counts[key] = counts.get(key, 0) + 1
        else:
            stem = _term_stem(nterm)
            if len(stem) >= 2:
                for m in re.finditer(r"\b" + re.escape(stem) + r"[\w']*", norm_text):
                    hit = m.group(0)
                    key = nterm if hit in variants else hit
                    counts[key] = counts.get(key, 0) + 1
        if len(counts) > 1:
            ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
            out.append((term, ranked))
    return out


def suspect_terms(texts, terms, protected=()):
    """Terms absent from every non-baseline candidate.

    A term no faithful candidate contains cannot separate candidates; failing all
    of them is a term-list bug, not a translation bug. Keep it advisory and say so.
    Single-token terms and article-bearing binding names stay hard: a name that is
    missing everywhere is a real omission, not a bad phrase. With fewer than two
    candidates there is no consensus to appeal to, so nothing is demoted.

    A single token is also demoted when the only difference from a form every
    candidate uses is inflection: a term list said "drums" while every
    candidate wrote "a kind of frame drum". That is the same term-list bug at word
    level - a fragment of a gloss, not a rendering any faithful text must contain -
    and it must not fail a correct translation. A genuinely different word (the
    "crotales" the glossary pins, absent from all four) stays hard."""
    if len(texts) < 2:
        return []
    keep = set(protected)
    out = []
    for t in terms:
        if t in keep or any(term_present(txt, t) for txt in texts):
            continue
        if " " in t:
            out.append(t)
            continue
        variants = _term_variants(t)
        if variants and all(any(term_present(txt, v) for v in variants) for txt in texts):
            out.append(t)
    return out


def active_terms_for(cand_dir, gate_dir, terms, names):
    """The term list a candidate is actually held to, and the demoted suspects.

    `flags`, `pick` and `verify` must apply the same rule: a term absent from
    every producer is advisory when the producers use only a different inflection
    (a term-list "drums" vs "a kind of frame drum"). verify had its own narrower rule
    (multi-word only), so it failed a correct -P on a term pick had already
    demoted. One function, one answer."""
    pool = []
    if cand_dir and gate_dir:
        for alias in gate_aliases(gate_dir):
            if alias.endswith(BASELINE_SUFFIX) or alias.endswith("-P"):
                continue
            path = os.path.join(cand_dir, alias + ".md")
            if os.path.exists(path):
                pool.append(read(path))
    suspect = suspect_terms(pool, terms, names)
    return [t for t in terms if t not in suspect], suspect


def _worst(statuses):
    """Combine PASS/CONTESTED/FAIL, FAIL dominating CONTESTED dominating PASS."""
    for s in ("FAIL", "CONTESTED"):
        if s in statuses:
            return s
    return "PASS"


# ---------- pairwise preference (Bradley-Terry) ----------

def pair_files(pairs_dir):
    """-> list of (x, y, judge, verdict) with x shown as A and y as B."""
    out = []
    if not pairs_dir or not os.path.isdir(pairs_dir):
        return out
    for f in sorted(os.listdir(pairs_dir)):
        mm = re.match(r"^(.+?)__(.+?)--([A-Za-z0-9_]+)\.md$", f)
        if not mm:
            continue
        v = parse_pair(os.path.join(pairs_dir, f))
        if v:
            out.append((mm.group(1), mm.group(2), mm.group(3), v))
    return out


def outcomes(pairs):
    """-> list of (winner, loser, weight, judge); a tie is half a win each way."""
    res = []
    for x, y, j, v in pairs:
        if v == "a":
            res.append((x, y, 1.0, j))
        elif v == "b":
            res.append((y, x, 1.0, j))
        else:
            res.append((x, y, 0.5, j))
            res.append((y, x, 0.5, j))
    return res


def bradley_terry(items, outs, prior=0.1, iters=500):
    """MM fit of BT strengths. prior = pseudo half-wins each way per pair
    (keeps strengths finite when someone wins everything). Returns {item: strength}
    normalised to geometric mean 1."""
    items = list(items)
    if not items:
        return {}
    idx = {a: i for i, a in enumerate(items)}
    n = len(items)
    wins = [[0.0] * n for _ in range(n)]  # wins[i][j] = times i beat j
    for i in range(n):
        for j in range(n):
            if i != j:
                wins[i][j] = prior
    for w, l, wt, _ in outs:
        if w in idx and l in idx:
            wins[idx[w]][idx[l]] += wt
    p = [1.0] * n
    for _ in range(iters):
        new = []
        for i in range(n):
            wi = sum(wins[i])
            denom = sum((wins[i][j] + wins[j][i]) / (p[i] + p[j]) for j in range(n) if j != i)
            new.append(wi / denom if denom else p[i])
        g = math.exp(sum(math.log(x) for x in new) / n)
        new = [x / g for x in new]
        if max(abs(a - b) for a, b in zip(new, p)) < 1e-9:
            p = new
            break
        p = new
    return dict(zip(items, p))


def win_prob(strength, a, b):
    return strength[a] / (strength[a] + strength[b])


def head_to_head(outs, a, b):
    """(a's weighted wins over b, total weight between them)."""
    wa = sum(wt for w, l, wt, _ in outs if w == a and l == b)
    wb = sum(wt for w, l, wt, _ in outs if w == b and l == a)
    return wa, wa + wb


def agreement_stats(pairs):
    """Order-consistency (same alias wins in both A/B orders per judge) and
    position-A rate; judge agreement (same alias wins for both judges, per ordered pair)."""
    by = {}
    for x, y, j, v in pairs:
        key = tuple(sorted((x, y)))
        by.setdefault((key, j), {})[(x, y)] = v
    consistent = total = a_wins = decisions = 0
    for (_, j), orders in by.items():
        if len(orders) < 2:
            continue
        total += 1
        winners = set()
        for (x, y), v in orders.items():
            if v == "a":
                winners.add(x); a_wins += 1; decisions += 1
            elif v == "b":
                winners.add(y); decisions += 1
        if len(winners) == 1:
            consistent += 1
    per_judge = {}
    for x, y, j, v in pairs:
        per_judge.setdefault((x, y), {})[j] = v
    agree = n_multi = 0
    for verdicts in per_judge.values():
        if len(verdicts) >= 2:
            n_multi += 1
            if len(set(verdicts.values())) == 1:
                agree += 1
    return {
        "order_consistency": (consistent / total) if total else None,
        "position_a_rate": (a_wins / decisions) if decisions else None,
        "judge_agreement": (agree / n_multi) if n_multi else None,
    }


# ---------- stylometrics: signals only, never deciding ----------

def _tokens(text):
    return re.findall(r"[A-Za-z\u00C0-\u017F'][A-Za-z\u00C0-\u017F'\-]*",
                      text.lower().replace("\u2014", " "))


def _sentence_lengths(text):
    parts = re.split(r"(?<=[.!?\"'\u00bb])\s+(?=[A-Z\u00ab'\"\u2014-])", text.strip())
    return [len(_tokens(p)) for p in parts if _tokens(p)]


def senlen_cv(text):
    lens = _sentence_lengths(text)
    if not lens:
        return 0.0
    mean = sum(lens) / len(lens)
    sd = math.sqrt(sum((n - mean) ** 2 for n in lens) / len(lens))
    return round(sd / mean, 2) if mean else 0.0


def dash_profile(text):
    """Counts of em-dash, en-dash, spaced hyphen. Flag when more than one style is used."""
    em = text.count("\u2014")
    en = text.count("\u2013")
    hy = len(re.findall(r"\s-\s", text))
    styles = sum(1 for c in (em, en, hy) if c)
    return {"em": em, "en": en, "hyphen": hy, "mixed": styles > 1}


def similarity(a, b):
    return difflib.SequenceMatcher(None, _tokens(a), _tokens(b), autojunk=False).ratio()


_STOP = set("""
a an the and or but if then there their these those this that of in on for to
with without by from at as is are was were be been being i you he she it we they
not no do does did his her hers its our ours your yours them their had has have
so such would could should will shall may might must very about can into over
between after before when while where what who whom which why how all any some
more most each both other another than because too also just only own same off
up down out here there again below above
""".split())


def _proper_or_always_cap(text, w):
    """True if word w looks like a name in text: every occurrence is capitalised.

    Names (e.g. "Odile") are legitimately repeated and are not the translationese
    tell; skip words that never appear lowercase in the raw text."""
    lw = w.lower()
    raw = text.lower().replace("\u2014", " ")
    per = [t for t in re.findall(r"[A-Za-z\u00C0-\u017F'][A-Za-z\u00C0-\u017F'\-]*", text)
           if t.lower() == lw]
    return bool(per) and all(t == w.capitalize() or (t and t[0].isupper()) for t in per)


def word_echo(text, min_len=3, window=6):
    """Repeated content words within a short window (Terry's "drew"/"working-class" tell).

    Content word = not in _STOP, length >= min_len, not a name. A word counts as an
    echo if it reappears within the following `window` tokens. Returns sorted unique
    echoes. Signal only - never deciding (like the other stylometric flags)."""
    toks = _tokens(text)
    out = []
    for i, w in enumerate(toks):
        if len(w) < min_len or w in _STOP or w in out:
            continue
        if _proper_or_always_cap(text, w):
            continue
        if w in toks[i + 1:i + 1 + window]:
            out.append(w)
    return sorted(out)


def convergence(texts):
    """Mean pairwise token-sequence similarity across candidate texts (dict alias->text)."""
    keys = sorted(texts)
    sims = {}
    for a, b in itertools.combinations(keys, 2):
        sims[(a, b)] = round(similarity(texts[a], texts[b]), 3)
    mean = round(sum(sims.values()) / len(sims), 3) if sims else None
    return mean, sims


def stylometry(text, source=None):
    toks = _tokens(text)
    ttr = len(set(toks)) / len(toks) if toks else 0.0
    dp = dash_profile(text)
    flags = []
    if dp["mixed"]:
        flags.append("mixed-dashes")
    echoes = word_echo(text)
    if echoes:
        flags.append("word-echo:" + "+".join(echoes))
    out = {"words": len(toks), "ttr": round(ttr, 3), "senlen-cv": senlen_cv(text),
           "dashes": dp, "flags": flags}
    if source:
        out["source-senlen-cv"] = senlen_cv(source)
    return out


# ---------- mutants ----------

def split_mutants(raw_path, outdir, max_mutants=None):
    """Write every mutant (or the first `max_mutants`) plus a KEY cut to match.

    A cap keeps the KEY honest: a row whose mutant was not written would be read
    as an unjudged mutant by calib and fail it for a mutant nobody planted."""
    raw = read(raw_path)
    os.makedirs(outdir, exist_ok=True)
    parts = re.split(r"^=== (M\d|KEY) ===\s*$", raw, flags=re.M)
    # parts: [preamble, tag, body, tag, body, ...]
    written = []
    for tag, body in zip(parts[1::2], parts[2::2]):
        if tag != "KEY" and max_mutants and int(tag[1:]) > max_mutants:
            continue
        if tag == "KEY" and max_mutants:
            body = "\n".join(line for line in body.splitlines()
                             if not (re.match(r"^M(\d+)\s*\|", line.strip())
                                     and int(re.match(r"^M(\d+)\s*\|", line.strip()).group(1)) > max_mutants))
        name = "KEY.md" if tag == "KEY" else tag.lower() + ".md"
        with open(os.path.join(outdir, name), "w", encoding="utf-8") as f:
            f.write(body.strip() + "\n")
        written.append(name)
    return written


def load_key(path):
    key = {}
    for line in read(path).splitlines():
        mm = re.match(r"^(M\d)\s*\|\s*(.*)$", line.strip())
        if mm:
            key[mm.group(1).lower()] = mm.group(2)
    return key


_EXPECT_RE = re.compile(r"expects:\s*(.+)$", re.I)


def expected_channel(desc):
    """The channel a KEY entry declares it should be caught by: 'coverage', a legacy
    'Q<nn>', or a distinctive phrase from the gate question text. A phrase is the
    stable form: question ordinals shift when qlist regenerates, but the question
    text is preserved by the monotonic carry, so a phrase still resolves."""
    m = _EXPECT_RE.search(desc or "")
    if not m:
        return None
    tag = m.group(1).strip().strip("\"'").strip()
    return tag or None


def resolve_expect(qs, tag):
    """(channel, error) for a mutant's declared expectation against the question list.
    channel is 'coverage' or a QG question number. Matches a legacy Q<nn> by number,
    else a phrase against the QG question text (substring, then token overlap)."""
    if not tag:
        return None, None
    if tag.lower() == "coverage":
        return "coverage", None
    qg = {n: t for n, tier, t in qs if tier == "QG"}
    m = re.fullmatch(r"Q(\d+)", tag, re.I)
    if m:
        n = int(m.group(1))
        return (n, None) if n in qg else (None, f"tagged {tag}, which is not a gate question")
    p = _norm(tag)
    hits = sorted(n for n, t in qg.items() if p and p in _norm(t))
    if not hits:
        pt = set(p.split())
        scored = []
        for n, t in qg.items():
            tt = set(_norm(t).split())
            if pt and tt:
                j = len(pt & tt) / len(pt | tt)
                if j >= 0.5:
                    scored.append((j, n))
        hits = [n for _j, n in sorted(scored, reverse=True)]
    if not hits:
        return None, f"tagged {tag!r}, which matches no gate question"
    if len(set(hits)) > 1:
        return None, f"tagged {tag!r}, which matches more than one gate question"
    return hits[0], None


def key_omitted(desc):
    """True for a KEY row that records an intentionally omitted variant (M6 on a
    text whose marks are all colour, M7 with no literal trap, ...): no mutant
    file exists, so it must not be required to have verdicts."""
    return bool(re.match(r"\s*omitted\b", desc or "", re.I))


# ---------- decision ----------

FALLBACK_FIELDS = ("confirmed fail", "fact-QA", "contested", "terms/names", "coverage")


def fault_ledger(row):
    """(tuple, text) counting what is wrong with one candidate, worst first.

    Used only when nothing passes the gate. A confirmed majority FAIL is not in
    this scale on purpose: such a candidate is never shipped automatically, so
    the fallback compares only candidates with no confirmed failure.
    """
    def num(cell):
        try:
            a, b = str(cell).split("/")
            return max(0, int(b) - int(a))
        except (ValueError, TypeError):
            return 0

    fails = len(row.get("fails") or [])
    contested = len(row.get("contested") or [])
    fq = len(row.get("factqa") or [])
    terms = num(row.get("terms", "0/0"))
    nm = str(row.get("names") or "")
    names = 0 if nm in ("", "ok", "-") else max(0, nm.count(",") + 1)
    cov = len(row.get("coverage_detail") or {})
    ledger = (fails, fq, contested, terms + names, cov)
    bits = []
    if fails:
        bits.append(f"{fails} confirmed QG fail(s)")
    if fq:
        bits.append(f"{fq} fact-QA miss(es)")
    if contested:
        bits.append(f"{contested} contested")
    if terms + names:
        bits.append(f"{terms + names} term/name gap(s)")
    if cov:
        bits.append(f"{cov} coverage miss(es)")
    return ledger, ", ".join(bits) or "no recorded fault"


def escalation_ranking(rows, ranking, baselines):
    """Deterministic gate-health order of gate-PASS candidates on ESCALATE.

    Advisory only: it does not turn an escalation into an auto-select. When the
    pairwise ranking is refused (position noise, forced calibration escalation),
    the operator still needs a stable first choice; this orders the gate-PASS
    candidates by their recorded hard checks, using pairwise strength only as a
    last-resort tie-break. Returns a list of row dicts augmented with
    ``escalation_rank``, ``escalation_recommended`` and the health tuple used.
    """
    def term_gap(cell):
        try:
            a, b = str(cell).split("/")
            return max(0, int(b) - int(a))
        except (ValueError, TypeError):
            return 0

    def health(r):
        nm = str(r.get("names") or "")
        names = 0 if nm in ("", "ok", "-") else max(0, nm.count(",") + 1)
        return (
            len(r.get("fails") or []),
            len(r.get("contested") or []),
            len(r.get("factqa") or []),
            len(r.get("flips") or {}),
            len(r.get("detail") or {}),
            term_gap(r.get("terms", "0/0")),
            names,
            len(r.get("coverage_detail") or {}),
            len(r.get("consistency") or []),
            len((r.get("stylo") or {}).get("flags") or []),
        )

    pw_strength = {r["alias"]: r.get("strength", 0.0) for r in ranking or []}
    cand = [r for r in rows if r["status"] == "PASS" and r["alias"] not in baselines]
    if len(cand) < 2:
        return []
    ordered = sorted(cand, key=lambda r: (health(r), -pw_strength.get(r["alias"], 0.0),
                                          r["alias"]))
    out = []
    for i, r in enumerate(ordered, 1):
        item = dict(r)
        item["escalation_rank"] = i
        item["escalation_recommended"] = (i == 1)
        item["escalation_health"] = health(r)
        out.append(item)
    return out


def pick_fallback(rows, baselines):
    """The least-faulted candidate when none passes the gate, or None.

    Only contested candidates are eligible: a candidate with a confirmed
    majority failure is not shippable at any price. The winner must be strictly
    better than the runner-up, so a machine tie escalates instead of guessing.
    """
    cands = [r for r in rows if r["status"] == "CONTESTED"
             and r["alias"] not in baselines]
    if not cands:
        return None, ""
    scored = sorted(((fault_ledger(r)[0], r) for r in cands), key=lambda t: t[0])
    best_ledger, best = scored[0]
    if len(scored) > 1 and scored[1][0] == best_ledger:
        tie = ", ".join(r["alias"] for ledger, r in scored if ledger == best_ledger)
        return None, f"no gate-PASS candidate and the least-faulted tie ({tie}) is a machine tie"
    margin = ""
    if len(scored) > 1:
        margin = f"; next best {scored[1][1]['alias']} has {fault_ledger(scored[1][1])[1]}"
    reason = (f"no gate-PASS candidate; shipping {best['alias']} as the least-faulted "
              f"contested candidate ({fault_ledger(best)[1]}){margin}")
    return best["alias"], reason


# The floor below which a panel's ranking is not trusted: order-consistency
# (the same alias winning in both A/B orders) under 0.5 means a judge flips
# more often than not when the order swaps - position noise, not judgment.
# Judge agreement under 0.5 means the panel disagrees more than chance on
# multi-judge pairs. Both are chance-level for the two-judge minimum panel.
JUDGE_RELIABILITY_FLOOR = 0.5


def decide(clean, strength, outs, per_judge_strength, baselines, min_prob=0.75, stats=None):
    """Return (winner|None, reason). `clean` = gate-PASS aliases, ranked by strength.

    `stats` (agreement_stats output) gates the ranking on judge reliability:
    below JUDGE_RELIABILITY_FLOOR on order-consistency or judge agreement the
    verdict is a "judges not reliable" refusal, because a ranking computed
    from position noise is not a decision. stats=None (no pairs judged, e.g.
    a single candidate) skips the gate."""
    if not clean:
        return None, "no candidate passes the fidelity gate"
    ranked = sorted(clean, key=lambda a: -strength[a])
    leader = ranked[0]
    if leader in baselines:
        return None, f"a zero-shot baseline ({leader}) leads the ranking - pipeline adds no value here"
    if len(ranked) == 1:
        return leader, "single candidate passes the gate"
    if stats is not None:
        oc = stats.get("order_consistency")
        ja = stats.get("judge_agreement")
        below = []
        if oc is not None and oc < JUDGE_RELIABILITY_FLOOR:
            below.append(f"order-consistency {oc:.0%}")
        if ja is not None and ja < JUDGE_RELIABILITY_FLOOR:
            below.append(f"judge agreement {ja:.0%}")
        if below:
            return None, ("judges not reliable: " + " and ".join(below) +
                          f" below the {JUDGE_RELIABILITY_FLOOR:.0%} floor - "
                          "the ranking is position noise, not judgment")
    runner = ranked[1]
    p = win_prob(strength, leader, runner)
    if p < min_prob:
        return None, f"P({leader} > {runner}) = {p:.2f} below {min_prob:.2f}"
    for j, st in per_judge_strength.items():
        top = max(clean, key=lambda a: st[a])
        if top != leader:
            return None, f"judges disagree on the leader ({j} ranks {top} first)"
    for b in baselines:
        if b in strength and b != leader:
            wa, tot = head_to_head(outs, leader, b)
            if tot and wa * 2 <= tot:
                return None, f"{leader} does not beat baseline {b} head-to-head ({wa:g}/{tot:g})"
    return leader, f"P({leader} > {runner}) = {p:.2f}, judges agree, beats every baseline"


def write_sheet(path, questions, rows, ranking, stats, conv, winner, reason, shortlist,
                need_pairs, baselines, suspect_terms=(), fallback=None, escalation=None):
    qg = sum(1 for _, t, _ in questions if t == "QG")
    qq = sum(1 for _, t, _ in questions if t == "QQ")
    L = []
    L.append("# Decision sheet (pick v2)\n")
    L.append(f"Questions: {len(questions)} ({qg} gate, {qq} quality). "
             f"Gate = source-visible fidelity, pass/fail. Ranking = source-hidden pairwise preference.\n")
    L.append("## Fidelity gate\n")
    L.append("| alias | gate | QG fail | QG contested | factqa-miss | terms | names | coverage | stylo | QG flipped |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        fq = "-" if r["factqa"] is None else (",".join(f"Q{n}" for n in r["factqa"]) or "0")
        if r["factqa"] and r.get("fq_status"):
            fq += {"PASS": " (cleared)", "FAIL": " (confirmed)", "CONTESTED": " (split)"}[r["fq_status"]]
        elif r["factqa"]:
            fq += " (adjudicate)"
        flips = ",".join(f"Q{n:02d}" for n in r.get("flips", {})) or "-"
        L.append(f"| {r['alias']} | {r['status']} | "
                 f"{','.join(f'Q{n:02d}' for n in r['fails']) or '-'} | "
                 f"{','.join(f'Q{n:02d}' for n in r['contested']) or '-'} | {fq} | "
                 f"{r['terms']} | {r.get('names', '-')} | {r.get('coverage', '-')} | "
                 f"{','.join(r['stylo']['flags']) or '-'} | {flips} |")
    L.append("")
    if suspect_terms:
        L.append("Term-list notes (absent from every non-baseline candidate, so advisory, "
                 "not a candidate failure): " + ", ".join(f"`{t}`" for t in suspect_terms) + "\n")
    notes = [r for r in rows if r["detail"] or r.get("flips")]
    if notes:
        L.append("Gate notes (every non-Yes vote; → = verdict flipped to Yes on a rerun):\n")
        for r in notes:
            for n, votes in sorted(r["detail"].items(), key=lambda kv: str(kv[0])):
                label = "abstain" if n == 0 else (
                    f"Q{n:02d}" if isinstance(n, int) else str(n))
                for judge, verdict, why in votes:
                    arrow = " →" if judge in r.get("flips", {}).get(n, set()) else ""
                    L.append(f"- {r['alias']} {label} {judge}{arrow}: {verdict} - {why}")
        L.append("")
    cons = [(r["alias"], term, renderings) for r in rows
            for term, renderings in r.get("consistency", [])]
    if cons:
        L.append("## Term consistency (advisory)\n")
        L.append("Terms rendered two or more distinct ways (inflection-aware; markup and "
                 "case folded; flagged `(+N divergent)` in the gate table above). "
                 "Advisory only - not a gate failure; the term presence check is "
                 "what fails a candidate.\n")
        L.append("| alias | term | renderings seen | distinct |")
        L.append("|---|---|---|---|")
        for alias, term, renderings in cons:
            rend = ", ".join(f"{rn} x{ct}" for rn, ct in renderings)
            L.append(f"| {alias} | {term} | {rend} | {len(renderings)} |")
        L.append("")
    L.append("## Preference ranking (gate-PASS candidates)\n")
    if need_pairs:
        L.append("Pairwise judgments missing for: " + ", ".join(need_pairs) +
                 "\n\nRun: pipeline.sh <slug> pairs " + " ".join(need_pairs) + "\n")
    elif ranking:
        judges = sorted({j for j in ranking[0]["per_judge"]})
        L.append("| rank | alias | BT strength | win% | " + " | ".join(f"{j} rank" for j in judges) +
                 " | vs baselines |")
        L.append("|---|---|---|---|" + "---|" * len(judges) + "---|")
        for i, r in enumerate(ranking, 1):
            L.append(f"| {i} | {r['alias']}{' (baseline)' if r['alias'] in baselines else ''} | "
                     f"{r['strength']:.2f} | {r['win_pct']:.0f} | " +
                     " | ".join(str(r['per_judge'][j]) for j in judges) +
                     f" | {r['vs_baselines']} |")
        L.append("")
        oc = stats["order_consistency"]; pa = stats["position_a_rate"]; ja = stats["judge_agreement"]
        L.append("Order-consistency (same winner in both A/B orders): "
                 f"{'n/a' if oc is None else f'{100*oc:.0f}%'}; "
                 f"position-A win rate: {'n/a' if pa is None else f'{100*pa:.0f}%'}; "
                 f"judge agreement: {'n/a' if ja is None else f'{100*ja:.0f}%'}\n")
    elif len([r for r in rows if r["status"] == "PASS"]) == 1:
        L.append("Single gate-PASS candidate; nothing to rank.\n")
    else:
        L.append("No gate-PASS candidates to rank.\n")
    if conv[0] is not None:
        L.append("## Convergence\n")
        L.append(f"Mean pairwise token similarity across candidates: {conv[0]} "
                 "(higher = candidates converging on the same rendering).\n")
    if fallback:
        L.append("## Fallback ledger\n")
        L.append("No candidate passed the gate. Confirmed majority failures are never shipped, "
                 "so these are the contested candidates ranked by recorded faults, worst first "
                 f"({', '.join(FALLBACK_FIELDS)}):\n")
        L.append("| alias | confirmed fail | fact-QA | contested | terms/names | coverage |")
        L.append("|---|---|---|---|---|---|")
        for ledger, r in fallback:
            L.append(f"| {r['alias']} | {ledger[0]} | {ledger[1]} | {ledger[2]} | "
                     f"{ledger[3]} | {ledger[4]} |")
        L.append("")
    if not winner and not fallback and escalation:
        prank = {r["alias"]: i + 1 for i, r in enumerate(ranking or [])}
        L.append("## Escalation ranking (gate health, advisory)\n")
        L.append("The pairwise ranking is not trusted, so gate-PASS candidates are ordered "
                 "by their recorded hard checks (fails, contested, residual fact-QA misses, "
                 "verdict flips, gate notes, term gaps, names/coverage gaps, divergent terms, "
                 "stylometry flags); pairwise strength breaks a tie. Advisory only - "
                 "ESCALATE still needs the operator's `--winner`.\n")
        L.append("| rank | alias | gate | fact-QA | flips | gate notes | terms | stylo | pairwise rank | flag |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in escalation:
            fq = "-" if r.get("factqa") is None else (",".join(f"Q{n}" for n in r["factqa"]) or "0")
            if r.get("factqa") and r.get("fq_status"):
                fq += {"PASS": " (cleared)", "FAIL": " (confirmed)",
                       "CONTESTED": " (split)"}[r["fq_status"]]
            flips = ",".join(f"Q{n:02d}" for n in r.get("flips", {})) or "-"
            L.append(f"| {r['escalation_rank']} | {r['alias']} | {r['status']} | {fq} | "
                     f"{flips} | {len(r.get('detail') or {})} | {r.get('terms', '-')} | "
                     f"{','.join((r.get('stylo') or {}).get('flags', [])) or '-'} | "
                     f"{prank.get(r['alias'], '-')} | "
                     f"{'RECOMMENDED' if r['escalation_recommended'] else '-'} |")
        L.append("")
    L.append("## Verdict\n")
    if winner and fallback:
        L.append(f"**AUTO-SELECT (fallback): {winner}**  \nReason: {reason}\n")
    elif winner:
        L.append(f"**AUTO-SELECT: {winner}**  \nReason: {reason}\n")
    else:
        L.append(f"**ESCALATE**  \nReason: {reason}\n")
        if escalation:
            L.append("Recommended operator choice (gate health, advisory): "
                     f"{escalation[0]['alias']}\n")
        if shortlist:
            L.append("Tie-break read (single rater, source hidden): " + ", ".join(shortlist) + "\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"decision sheet -> {path}")


def write_summary(path, mode, questions, rows, gate_dir, pairs, stats,
                 ranking, winner, reason, shortlist, need_pairs, fallback,
                 escalation=None):
    """Machine-readable companion to the decision sheet (``--out-summary``).

    A deterministic dump of the verdict evidence pick already consumed, so an
    evidence run can be audited without scraping the markdown verdict files:
    per-candidate gate verdicts (per judge, per run), the pairwise verdicts, the
    agreement statistics (the reliability floor) and the decision. Derived data
    only - the verdict files and the decision sheet remain the source of truth;
    nothing reads this back. The verdict reasons are kept verbatim so the file is
    self-contained; keys are sorted and the layout is fixed so two runs over the
    same evidence differ only in ``generated``.
    """
    qg = sum(1 for _n, t, _ in questions if t == "QG")
    qq = sum(1 for _n, t, _ in questions if t == "QQ")
    # The panel that actually took part in this decision: gate judges plus the
    # judges whose pair verdicts feed the ranking.
    judges = sorted(({j for r in rows
                      for j, _run, _p in gate_files(gate_dir, r["alias"])}
                     | {j for _x, _y, j, _v in pairs}))

    candidates = {}
    for r in rows:
        alias = r["alias"]
        gate_verdicts = {}
        for _j, run, p in gate_files(gate_dir, alias):
            # Stem on disk ("<judge>" or "<judge>-rN") is the run's own key, so
            # the matrix stays faithful to the verdict files it summarises.
            stem = os.path.basename(p)[len(alias) + 2:-3]
            gate_verdicts[stem] = {
                "run": run,
                "verdicts": {str(n): [verdict, vreason]
                             for n, (verdict, vreason) in sorted(parse_judge(p).items())},
            }
        candidates[alias] = {
            "status": r["status"],
            "fails": r["fails"],
            "contested": r["contested"],
            "flips": {str(n): sorted(js) for n, js in r.get("flips", {}).items()},
            "factqa_miss": r["factqa"],
            "fq_status": r.get("fq_status"),
            "terms": r["terms"],
            "names": r.get("names"),
            "coverage": r.get("coverage"),
            "term_consistency": [[term, rend] for term, rend in r.get("consistency", [])],
            "gate_verdicts": gate_verdicts,
        }

    summary = {
        "schema": "verdict-summary-v1",
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "judges": judges,
        "questions": {"total": len(questions), "gate": qg, "quality": qq},
        "candidates": candidates,
        "pairs": [{"x": x, "y": y, "judge": j,
                   "winner": ("tie" if v == "tie" else (x if v == "a" else y))}
                  for x, y, j, v in pairs],
        "agreement": {
            "order_consistency": stats.get("order_consistency"),
            "position_a_rate": stats.get("position_a_rate"),
            "judge_agreement": stats.get("judge_agreement"),
            "reliability_floor": JUDGE_RELIABILITY_FLOOR,
        },
        "ranking": [{"alias": r["alias"], "strength": r["strength"],
                     "win_pct": r["win_pct"], "per_judge": r["per_judge"],
                     "vs_baselines": r["vs_baselines"]} for r in ranking],
        "decision": {
            "winner": winner,
            "reason": reason,
            "shortlist": shortlist,
            "need_pairs": need_pairs,
            "fallback": [{"alias": row["alias"], "faults": list(ledger)}
                         for ledger, row in fallback],
            "escalation_ranking": [{
                "rank": r["escalation_rank"],
                "alias": r["alias"],
                "recommended": r["escalation_recommended"],
                "health": list(r["escalation_health"]),
            } for r in (escalation or [])],
        },
    }
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    print(f"verdict summary -> {path}")


# ---------- main ----------

def _qlist_items(path):
    """[(tier, text)] from either 'QG|text' or an already-merged 'Q<n>|QG|text' file."""
    out = []
    for line in read(path).splitlines():
        mm = re.match(r"^(?:Q\d+\s*\|\s*)?(QG|QQ)\s*\|\s*(.*)$", line.strip())
        if mm:
            out.append((mm.group(1), mm.group(2).strip()))
    return out


def cmd_merge(argv):
    """merge <core> <suggestions> <out> [--carry <previous-questions>] [--cap N]

    Union the fixed core with the new suggestions, plus the text-specific questions
    from the previously approved list (--carry). qlist generation is a lottery run
    to run, so a re-run must never drop a question the approved list already had;
    the text-specific side is capped (default 14) with carried questions kept first."""
    ap = argparse.ArgumentParser(prog="scores.py merge")
    ap.add_argument("core")
    ap.add_argument("suggestions")
    ap.add_argument("out")
    ap.add_argument("--carry", help="previously approved questions list to seed the union")
    ap.add_argument("--cap", type=int, default=14, help="max text-specific questions")
    a = ap.parse_args(argv)
    core = _qlist_items(a.core)
    seen = {(t, _norm(x)) for t, x in core}
    items = list(core)
    carried = new = 0
    for path, is_carry in ((a.carry, True), (a.suggestions, False)):
        if not path:
            continue
        for tier, text in _qlist_items(path):
            k = (tier, _norm(text))
            if k in seen:
                continue
            if carried + new >= a.cap:
                continue
            seen.add(k)
            items.append((tier, text))
            if is_carry:
                carried += 1
            else:
                new += 1
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for i, (tier, text) in enumerate(items, 1):
            f.write(f"Q{i:02d}|{tier}|{text}\n")
    print(f"merged {len(items)} questions ({len(core)} core + {carried} carried + {new} new) -> {a.out}")


def _critique_entries(path):
    """[(category, body)] for every 'P<n>|CATEGORY|body' line in a critique file."""
    out = []
    for line in read(path).splitlines():
        mm = re.match(r"^P\d+\s*\|\s*([^|]+?)\s*\|\s*(.*)$", line.strip())
        if mm:
            out.append((mm.group(1).strip(), mm.group(2).strip()))
    return out


def _quote_key(body):
    """The (category-independent) span key: first double-quoted English span, else
    the first guillemet French span, else the first 40 chars. Used to de-duplicate
    the same issue reported with slightly different wording."""
    q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', body)
    if not q:
        q = re.search(r"\u00ab([^\u00bb]+)\u00bb", body)
    return _norm(q.group(1))[:80] if q else _norm(body)[:80]


def _span_present(body, text):
    """True if the entry's first quoted English span still occurs in text (so the
    issue is still live). Used to drop carried entries already applied.

    Whole words, not substrings: an idiom fix often changes only an inflection
    ("their waist" -> "their waists"), and a substring test reads the corrected
    plural as still containing the fault, failing a clean run.
    """
    q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', body)
    if not q:
        return True                    # no English quote: cannot prove applied, keep
    needle = re.escape(_norm_quote(q.group(1)))
    return bool(re.search(r"(?<!\w)" + needle + r"(?!\w)", _norm_quote(text)))


def merge_critique(paths, cap=12, carry=None, carry_text=None):
    """Union of several critique runs, de-duplicated, optionally carried forward.

    Key = (category, first quoted English/French span). The first body seen for a
    key wins; later identical keys increment that entry's run count. With `carry`
    (a previous list) its entries are seeded FIRST (so they win the key and keep
    their position) and any whose quoted span is absent from `carry_text` is
    dropped - it was already applied. `cap` bounds only the entries the fresh runs
    add: a carried entry was already approved and is still live in the text, so a
    reopen must not lose a fresh finding to the length of the approved list.
    Returns (entries, contributions, conflicts, dropped) with entries =
    [(cat, body, [runs])] where a carried entry has runs == ["carry"]."""
    entries = []            # [(key, cat, body, [runs])]
    by_key = {}
    conflicts = []
    if carry:
        for cat, body in _critique_entries(carry):
            if carry_text is not None and not _span_present(body, carry_text):
                continue
            k = _quote_key(body)
            if k in by_key:
                continue
            # 4th element is (carried, [runs]); carried marks provenance for the footer
            e = (k, cat, body, (True, []))
            by_key[k] = e
            entries.append(e)
    for idx, path in enumerate(paths, 1):
        for cat, body in _critique_entries(path):
            k = _quote_key(body)
            if k in by_key:
                e = by_key[k]
                if idx not in e[3][1]:
                    e[3][1].append(idx)
                if cat.lower() != e[1].lower():
                    conflicts.append((k, e[1], cat, idx))
                continue
            e = (k, cat, body, (False, [idx]))
            by_key[k] = e
            entries.append(e)
    carried = [e for e in entries if e[3][0]]
    fresh = [e for e in entries if not e[3][0]]
    dropped = max(0, len(fresh) - cap)
    entries = carried + fresh[:cap]
    used = sorted({r for _k, _c, _b, (_cr, runs) in entries for r in runs})
    contributions = {r: sum(1 for _k, _c, _b, (_cr, runs) in entries if r in runs) for r in used}
    n_carried = sum(1 for _k, _c, _b, (cr, _runs) in entries if cr)
    contributions["carry"] = n_carried
    return entries, contributions, conflicts, dropped


def _report_items(text):
    """The reader-report item numbers ('<<n>>' markers), sorted."""
    return sorted({int(m) for m in re.findall(r"<<(\d+)>>", text)})


def _dispositions(text):
    """n -> (verdict, reason) for every 'RR<<n>>|ENTRY|...' / 'RR<<n>>|HANDLED|...'
    line in a critique run. ENTRY wins over HANDLED; the first reason is kept."""
    out = {}
    for line in text.splitlines():
        mm = re.match(r"^RR<<(\d+)>>\s*\|\s*(ENTRY|HANDLED)\s*\|?\s*(.*)$",
                      line.strip(), re.I)
        if mm:
            n, verdict, reason = int(mm.group(1)), mm.group(2).upper(), mm.group(3).strip()
            prev = out.get(n)
            if prev and prev[0] == "ENTRY":
                continue
            if prev and verdict == "HANDLED" and prev[1]:
                continue
            out[n] = (verdict, reason)
    return out


def cmd_report_dispositions(argv):
    """report-dispositions <report> <out> <run>... [--carry <previous>]

    Merge the per-run reader-report dispositions into one table and require one
    line per report item: an item with no disposition was silently dropped (an earlier run's
    critique judged <<11>> 'handled' with no record). Exits non-zero listing the
    missing items, so the caller can refuse the critique."""
    ap = argparse.ArgumentParser(prog="scores.py report-dispositions")
    ap.add_argument("--carry", help="previous table; its lines seed the union")
    ap.add_argument("report")
    ap.add_argument("out")
    ap.add_argument("runs", nargs="+")
    a = ap.parse_args(argv)
    items = _report_items(read(a.report))
    merged = {}
    for path in ([a.carry] if a.carry else []) + list(a.runs):
        for n, v in _dispositions(read(path)).items():
            prev = merged.get(n)
            if prev and prev[0] == "ENTRY":
                continue
            if prev and v[0] == "HANDLED" and prev[1]:
                continue
            merged[n] = v
    missing = [n for n in items if n not in merged]
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for n in items:
            if n in merged:
                verdict, reason = merged[n]
                f.write(f"RR<<{n}>>|{verdict}|{reason}\n")
        for n in sorted(set(merged) - set(items)):
            verdict, reason = merged[n]
            f.write(f"RR<<{n}>>|{verdict}|{reason}  (not in the report)\n")
    if missing:
        print("report-dispositions: %d report item(s) have no disposition: %s"
              % (len(missing), ", ".join(f"<<{n}>>" for n in missing)))
        sys.exit(1)
    print("report-dispositions: every report item has a disposition (%d item(s))" % len(items))


def cmd_merge_critique(argv):
    """merge-critique <out> <run>... [--cap N]

    Union several critique runs into one polish list: exact issues are de-duplicated
    (same category + quoted span), entries are renumbered P1..Pn consecutively, and
    a provenance footer records which run first raised each entry. This keeps the
    polish list cumulative across runs instead of trading one run's findings for the
    next (single-model recall is a lottery). --cap bounds the entries the fresh runs
    may add; carried entries are always kept because they are already approved."""
    ap = argparse.ArgumentParser(prog="scores.py merge-critique")
    ap.add_argument("--cap", type=int, default=12)
    ap.add_argument("--carry", help="previous approved list; its entries seed the union "
                                    "(dropped if their quoted span is absent from --carry-text)")
    ap.add_argument("--carry-text", help="the text a carried entry must still match to be kept")
    ap.add_argument("out")
    ap.add_argument("runs", nargs="+")
    a = ap.parse_args(argv)

    carry_text = read(a.carry_text) if a.carry_text else (read(a.carry) if a.carry else None)
    entries, contrib, conflicts, dropped = merge_critique(a.runs, a.cap, a.carry, carry_text)
    if a.out in a.runs or a.out == a.carry:
        sys.exit("merge-critique: output must differ from every input")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for i, (_k, cat, body, _src) in enumerate(entries, 1):
            f.write(f"P{i}|{cat}|{body}\n")
        f.write("\n<!-- merged from %d run(s)%s, fresh cap %d; %d entries after de-dup\n"
                % (len(a.runs), " + carry" if a.carry else "", a.cap, len(entries)))
        for i, (_k, _cat, _body, (cr, runs)) in enumerate(entries, 1):
            if cr and not runs:
                f.write("     P%d carried from the previous list\n" % i)
            elif cr:
                f.write("     P%d carried from the previous list, re-raised by run %s\n"
                        % (i, ",".join(map(str, runs))))
            else:
                f.write("     P%d first raised by run %s\n" % (i, ",".join(map(str, runs))))
        for k, c1, c2, idx in conflicts:
            f.write("     note: %r categorised as %s and %s (kept %s, run %d)\n"
                    % (k[:40], c1, c2, c1, idx))
        f.write("-->\n")
    print("merged %d entry(ies) from %d run(s)%s -> %s"
          % (len(entries), len(a.runs), " + carry" if a.carry else "", a.out))
    if contrib.get("carry"):
        print("  carried: %d entr(ies)" % contrib["carry"])
    for r in sorted(x for x in contrib if x != "carry"):
        print("  run %d: %d entr(ies)" % (r, contrib[r]))
    if conflicts:
        print("  %d category conflict(s) resolved by first occurrence" % len(conflicts))
    if dropped:
        print("  note: the fresh runs raised %d entr(ies) beyond the cap of %d; "
              "they were dropped" % (dropped, a.cap))


def filter_new_entries(cur_path, prev_path, text_path, out_path):
    """Entries in `cur_path` that are NEW and UNSATISFIED against `text_path`.

    New = the (category, quoted-span) key is not in `prev_path` (so it is not a
    re-application of an entry already given). Unsatisfied = the entry's quoted
    English span is still present in `text_path` (so there is still something to
    fix). Used to build the advisory list shown after the single polish cycle -
    mechanical, no model judgement, and the result is never auto-applied."""
    prev = {_quote_key(b) for _c, b in _critique_entries(prev_path)}
    text = read(text_path)
    keep = [(c, b) for c, b in _critique_entries(cur_path)
            if _quote_key(b) not in prev and _span_present(b, text)]
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for i, (cat, body) in enumerate(keep, 1):
            f.write(f"P{i}|{cat}|{body}\n")
    return keep


def cmd_filter_new_entries(argv):
    """filter-new-entries <cur-list> <prev-list> <text> <out>

    Write only the entries of <cur-list> that are not already in <prev-list> and
    whose quoted span is still present in <text> (new and unsatisfied). Prints the
    counts and exits 0; an empty result means a re-critique found nothing new."""
    cur, prev, text, out = argv
    kept = filter_new_entries(cur, prev, text, out)
    total = len(_critique_entries(cur))
    print("filter-new-entries: %d new+unsatisfied of %d entry(ies) -> %s"
          % (len(kept), total, out))


def cmd_split_mutants(argv):
    args = list(argv)
    cap = None
    if "--max" in args:
        i = args.index("--max")
        if i + 1 >= len(args) or not args[i + 1].isdigit() or int(args[i + 1]) < 1:
            sys.exit("--max needs a positive number of mutants")
        cap = int(args[i + 1])
        del args[i:i + 2]
    raw, outdir = args
    written = split_mutants(raw, outdir, cap)
    print("wrote " + ", ".join(written))
    # The prompt asks for 8 mutants (M6-M8 omitted when the text lacks the
    # feature), so 5-8 generated are legal; fewer than 5 means the output was
    # truncated. The cap applies to what is KEPT, so a capped run still proves
    # the model produced a full set before the trim.
    n_raw = len(re.findall(r"^=== M\d+ ===\s*$", read(raw), flags=re.M))
    n = len([w for w in written if w.startswith("m")])
    if "KEY.md" not in written or not 5 <= n_raw <= 8:
        sys.exit("mutate output did not yield 5-8 mutants + KEY")
    if cap and n < n_raw:
        print(f"kept {n} of {n_raw} mutants (--max {cap})")


def split_sentences(text):
    """Sentence units for coverage voting. Splits on sentence punctuation followed
    by whitespace (but not before a closing quote/guillemet) and on blank lines;
    collapses whitespace; folds any fragment without a word character (a stray
    « » or dash) into the previous unit so judges never vote on punctuation."""
    text = text.strip()
    q = "\u00bb\u201d\"'"   # closing guillemet / curly quote / straight quotes
    raw = re.split(r"(?<=[.!?\u2026])\s+(?![" + q + r"])"          # punct then space, not before a quote
                   r"|(?<=[.!?\u2026][" + q + r"])\s+"               # punct+quote then space
                   r"|(?<=[.!?\u2026] [" + q + r"])\s+"              # punct, space, quote then space
                   r"|\n{2,}", text)
    parts = []
    for p in raw:
        p = " ".join(p.split())
        if not p:
            continue
        if parts and not re.search(r"\w", p):
            parts[-1] = parts[-1] + " " + p
        else:
            parts.append(p)
    return parts


def cmd_number_sentences(argv):
    """Number the source sentences (S1, S2, ...) so every align judge uses the
    same indices and majority-of-3 coverage voting is meaningful."""
    src, out = argv
    parts = split_sentences(read(src))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for i, p in enumerate(parts, 1):
            f.write(f"S{i}: {p}\n")
    print(f"numbered {len(parts)} sentences -> {out}")


# --- source-language profile ------------------------------------------
# Three checks carry French-specific assumptions: the article-bearing-name
# regex below, the stop-word set used by ruling_tokens(), and the invented-name
# judge prompt's language name. The CLI resolves the source language once and
# calls set_profile() before dispatch; the French default below keeps every
# pre-profile golden test byte-identical.
_FR_ARTICLE_RE = re.compile(r"\*\*(la\s+|le\s+|les\s+|l['\u2019])([A-Z][^\s*]*)\*\*")

_ACTIVE_ARTICLE_RE = _FR_ARTICLE_RE
_ACTIVE_STOP = None   # lazy French default (rebuilt below)
_ACTIVE_SOURCE_NAME = "French"


def set_profile(profile):
    """Install the active source-language profile for the deterministic checks.

    Accepts any object with `article_regex` (a regex fragment naming the
    article alternation, as used in the French pattern), `stop_words` (an
    iterable of stop words) and `source_name` (for the invented-name judge
    prompt). None restores the French default -- the pre-profile behaviour.
    """
    global _ACTIVE_ARTICLE_RE, _ACTIVE_SOURCE_NAME, _ACTIVE_STOP
    if profile is None:
        _ACTIVE_ARTICLE_RE = _FR_ARTICLE_RE
        _ACTIVE_STOP = None
        _ACTIVE_SOURCE_NAME = "French"
        return
    _ACTIVE_ARTICLE_RE = re.compile(r"\*\*(" + profile.article_regex + r")([A-Z][^\s*]*)\*\*")
    _ACTIVE_STOP = frozenset(profile.stop_words)
    _ACTIVE_SOURCE_NAME = profile.source_name


def article_name_re():
    return _ACTIVE_ARTICLE_RE


def _active_stop():
    """The active stop-word set (French default until a profile is set)."""
    global _ACTIVE_STOP
    if _ACTIVE_STOP is None:
        _ACTIVE_STOP = _FR_STOP
    return _ACTIVE_STOP



def binding_article_names(path):
    """Bold glossary entries that are a French article plus a proper name.

    '**la Blanchotte**' is a do-not-drift name whose article is part of the
    name. '**le fils de la Blanchotte**' is a phrase, not a name, and is not
    returned: the English rendering is free to reorder it.

    An entry that gives an explicit translated rendering without the article
    ('**la Table** — "the Table"') is not an article-bearing literal: the
    article is translated, so the English text cannot be required to contain
    the French form. Its quoted rendering is what the gate pins.
    """
    if not path or not os.path.exists(path):
        return []
    names = []
    for line in read(path).splitlines():
        mm = article_name_re().search(line)
        if mm:
            art = mm.group(1).strip().replace("\u2019", "'")
            proper = mm.group(2)
            name = art + ("" if art.endswith("'") else " ") + proper
            qm = QUOTED_SPAN_RE.search(line[mm.end():])
            if qm:
                rendering = qm.group(0).lower()
                if ("keep as is" not in rendering
                        and name.lower() not in rendering):
                    continue
            names.append(name)
    return names


def missing_binding_names(text, names):
    """Article-bearing binding names absent from `text`.

    The article is matched case-insensitively (sentence-initial 'La' is the same
    name) and an ASCII or typographic apostrophe is accepted; the name itself is
    case-sensitive, because 'blanchotte' is a different word."""
    missing = []
    for name in names:
        art, _, proper = name.partition(" ")
        if not proper:  # l'Olympia: the apostrophe is the separator
            art, proper = name.split("'", 1)
            art += "'"
        art_rx = re.escape(art).replace("'", "['\u2019]")
        sep = "" if art.endswith("'") else r"\s+"
        rx = re.compile(r"(?i:%s)%s%s" % (art_rx, sep, re.escape(proper)))
        if not rx.search(text):
            missing.append(name)
    return missing


INVENT_SOURCE_RE = re.compile(r"\*\*([^*]+)\*\*")
# The verb, not the family: "invented" and "invention" are description, not
# instruction. A negation immediately before it ("do not invent", "no ...
# invent") forbids the invention rather than marking it.
INVENT_VERB_RE = re.compile(r"\binvent\b", re.I)
INVENT_NEG_BEFORE_RE = re.compile(
    r"\b(?:no|not|never|without|don'?t|do\s+not|cannot|can'?t|avoid)\b"
    r"[^.;!?]{0,40}$", re.I)
# An honest "there is no good match" is not a pin. The whole point of the table is
# to stop a meaning pun being blessed as a sound pun, so this fails closed.
WEAK_SOUND_RE = re.compile(
    r"no (good )?(english )?sound( match)?|sound match is weak|meaning[- ]led|"
    r"not fully carr|does not carry|cannot carry", re.I)


def line_marks_invent(line):
    """True when a glossary line positively instructs an invention.

    A glossary decides "invent an English pun name" for a bold name, but uses
    the same vocabulary to forbid one ("**X** - do not invent...") and to say
    what it did not do ("keep as is; no invented address forms"). Only the
    positive imperative is a mark, so a bold line that rules invention out
    cannot send the pipeline chasing an invention the glossary has already
    refused. `helpers.glossary_marks_invent` imports this same rule.
    """
    for m in INVENT_VERB_RE.finditer(line):
        if not INVENT_NEG_BEFORE_RE.search(line[:m.start()]):
            return True
    return False


def invented_sources(glossary_path):
    """Bold glossary terms whose entry says to invent an English rendering."""
    out = []
    for line in read(glossary_path).splitlines():
        if not line_marks_invent(line):
            continue
        mm = INVENT_SOURCE_RE.search(line)
        if mm:
            name = mm.group(1).strip()
            if name and name not in out:
                out.append(name)
    return out


POLICY_RE = re.compile(r"inventions?\s+policy\s*:\s*([a-z_-]+)", re.I)


def inventions_policy(path):
    """The brief's licensed-invention policy.

    homophone    - the pinned name must sound like the source (default).
    license-pun  - the pinned name must land as a joke; a weak sound match is
                   recorded but does not block, because some names have no
                   honest English homophone (a policy choice, not a model bug).
    """
    m = POLICY_RE.search(read(path)) if path else None
    if not m:
        return "homophone"
    v = m.group(1).lower().replace("_", "-")
    return v if v in ("homophone", "license-pun") else "homophone"


IPA_MAP = str.maketrans({
    "ʁ": "r", "ɹ": "r", "ɾ": "r", "ɛ": "e", "ə": "e", "ɜ": "e", "ø": "e",
    "œ": "e", "ɑ": "a", "æ": "a", "ʌ": "a", "ɒ": "o", "ɔ": "o", "ʊ": "u",
    "ɪ": "i", "ʃ": "s", "ʒ": "z", "ŋ": "n", "θ": "t", "ð": "d", "ɡ": "g",
    "ç": "s", "ɲ": "n", "j": "i", "w": "u", "y": "u", "ː": "", "ˈ": "",
    "ˌ": "", "ˑ": "", "̃": "", "ʰ": "", "'": "", "’": "", "-": "", " ": "",
})


def phonetic_key(ipa):
    """Strip IPA decoration and fold near-equivalent symbols to one key.

    This is deliberately coarse: it is a stability proxy for "do these two
    strings sound close", not a phonology engine. Two renderings that a reader
    would hear as the same name collapse to the same key; unrelated ones do not.
    """
    s = ipa.strip().strip("/[]()").lower()
    s = re.sub(r"[^a-z\u0250-\u02ff\u0300-\u036f]", "", s.translate(IPA_MAP))
    return re.sub(r"(.)\1+", r"\1", s)


def _edit_distance(a, b):
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for k, cb in enumerate(b, 1):
            cur.append(min(prev[k] + 1, cur[k - 1] + 1, prev[k - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def phonetic_similarity(a, b):
    """0..1 similarity between two IPA strings (1 = same sound key)."""
    ka, kb = phonetic_key(a), phonetic_key(b)
    if not ka or not kb:
        return 0.0
    return 1.0 - _edit_distance(ka, kb) / max(len(ka), len(kb))


def parse_candidates(path):
    """Read candidate rows -> dicts.

    Five columns keep the original table
    (SOURCE|CANDIDATE|IPA SOURCE|IPA CANDIDATE|JOKE). Seven columns add the
    English phrase the name is meant to sound like:
    SOURCE|CANDIDATE|IPA SOURCE|IPA CANDIDATE|JOKE PHRASE|IPA JOKE|JOKE.
    The joke columns are scored separately so a name is not judged "close"
    only because it imitates the French spelling.
    """
    keys5 = ("source", "candidate", "ipa_source", "ipa_candidate", "joke")
    keys7 = ("source", "candidate", "ipa_source", "ipa_candidate",
             "joke_phrase", "ipa_joke", "joke")
    keys8 = keys7 + ("mechanism",)
    rows = []
    for line in read(path).splitlines():
        line = line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 5:
            keys = keys5
        elif len(cells) == 7:
            keys = keys7
        elif len(cells) == 8:
            keys = keys8
        else:
            continue
        if cells[0].lower() == "source":
            continue
        if all(set(c.replace(" ", "")) <= set(":-") and c for c in cells):
            continue
        rows.append(dict(zip(keys, cells)))
    return rows


def _words(x):
    return re.findall(r"[a-z0-9]+", (x or "").lower())


def self_joke(c):
    """A blend names its own fusion, so it is exempt; only a homophone can cheat."""
    """True only when the candidate repeats the joke phrase word for word.

    Segmentation puns are the pattern, not a cheat: "Don Key" / "donkey" and
    "Ted E. Baer" / "teddy bear" have different word boundaries, and the rule counts
    them. Flattening punctuation and spaces here was wrong: it banned exactly
    the names this rule exists to find. A literal repeat ("jackass" as both
    name and phrase) is still not a homophone.
    """
    if c.get("mechanism") == "blend":
        return False
    name, phrase = _words(c.get("candidate")), _words(c.get("joke_phrase"))
    if not name or not phrase:
        return False
    return name == phrase


def candidate_scores(c):
    """(sound-vs-source, joke-audibility or None) for one candidate row."""
    src = phonetic_similarity(c.get("ipa_source", ""), c.get("ipa_candidate", ""))
    joke = None
    if c.get("ipa_joke"):
        joke = phonetic_similarity(c["ipa_joke"], c.get("ipa_candidate", ""))
    return src, joke


FUNNY_LINE_RE = re.compile(r"^RANK\s*\|\s*(\d+)\s*\|\s*(.+?)\s*$", re.I)


def _funny_key(name):
    """Compare judge names tolerantly: models re-type apostrophes and spaces."""
    return re.sub(r"\s+", " ", name.replace("\u2019", "'").strip()).casefold()


def parse_funny_verdicts(dirpath, expected=None):
    """Read funny-judge verdicts -> [ [name, ...ranked first to last], ... ].

    One entry per judge file. A file that repeats or omits a name is dropped
    whole: a partial ranking would silently favour whichever names survived.
    """
    out = []
    if not dirpath or not os.path.isdir(dirpath):
        return out
    for name in sorted(os.listdir(dirpath)):
        if not name.endswith(".md"):
            continue
        rows, bad = [], False
        for line in read(os.path.join(dirpath, name)).splitlines():
            mm = FUNNY_LINE_RE.match(line.strip())
            if mm:
                rows.append((int(mm.group(1)), mm.group(2).strip()))
        if not rows:
            continue
        rows.sort()
        order = [n for _, n in rows]
        if [r for r, _ in rows] != list(range(1, len(rows) + 1)):
            bad = True
        if len(set(order)) != len(order):
            bad = True
        if expected is not None:
            if {_funny_key(n) for n in order} != {_funny_key(n) for n in expected}:
                bad = True
        if not bad:
            out.append(order)
    return out


def funny_points(rankings, candidates):
    """Borda points and first-place votes per candidate name."""
    points = {c: 0 for c in candidates}
    firsts = {c: 0 for c in candidates}
    for order in rankings:
        n = len(order)
        for i, name in enumerate(order):
            if name in points:
                points[name] += n - i
                if i == 0:
                    firsts[name] += 1
    return points, firsts


def cmd_funny_prompts(argv):
    """funny-prompts <candidates> <out-dir> --judges N

    One prompt per source item per judge. Candidate order rotates per judge so a
    position bias cannot decide the winner. No IPA or phonetic score is shown:
    the judge is asked only which name is funnier.
    """
    ap = argparse.ArgumentParser(prog="scores.py funny-prompts")
    ap.add_argument("candidates")
    ap.add_argument("out_dir")
    ap.add_argument("--judges", type=int, default=1)
    ap.add_argument("--carry", help="pinned table whose names must also compete")
    a = ap.parse_args(argv)
    rows = parse_candidates(a.candidates)
    if a.carry:
        for r in parse_inventions(a.carry):
            rows.append(dict(
                source=r["source"], candidate=r["pinned"],
                ipa_source="", ipa_candidate="", ipa_joke="",
                joke_phrase=r.get("joke_phrase", ""), joke=r.get("joke", ""),
                mechanism=norm_mechanism(r.get("policy")) or "free",
                carried=True))
        # One row per name, so a re-offer does not split the incumbent's votes.
        seen, uniq = set(), []
        for r in rows:
            k = (r["source"], _funny_key(r["candidate"]))
            if k in seen:
                continue
            seen.add(k)
            uniq.append(r)
        rows = uniq
    if not rows:
        sys.exit("funny-prompts: no candidate rows")
    by_src = {}
    for r in rows:
        by_src.setdefault(r["source"], []).append(r)
    os.makedirs(a.out_dir, exist_ok=True)
    made = 0
    for i, (src, cands) in enumerate(sorted(by_src.items()), 1):
        for j in range(a.judges):
            order = cands[j % len(cands):] + cands[:j % len(cands)]
            lines = [
                f"You are judging invented English names for a comic {_ACTIVE_SOURCE_NAME} novel.",
                "",
                f"SOURCE ITEM: {src}",
                "",
                "Candidates:",
            ]
            for c in order:
                lines.append(f"- {c['candidate']}: {c['joke']}")
            lines += [
                "",
                "Rank them from funniest to least funny for an English reader who",
                "likes crude, irreverent humour. Judge the joke and the name's",
                "plausibility as a name, not how close it sounds to the French.",
                "",
                "Answer with one line per candidate and nothing else:",
                "RANK|1|<exact candidate name>",
                "RANK|2|<exact candidate name>",
                "",
            ]
            path = os.path.join(a.out_dir, f"s{i}-j{j + 1}.md")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            made += 1
    print(f"funny-prompts: {made} prompt(s) in {a.out_dir}")


def cmd_pick_inventions(argv):
    """pick-inventions <candidates> <glossary> <out> [--threshold 0.55]

    The invention phase produces several candidates per source item. This picks
    the best sounding one deterministically, so the choice does not depend on a
    model's self-reported claim that a name "sounds similar". If no candidate
    clears the threshold the best one is still pinned, and the row records
    `license-pun` instead of pretending the sound carried the joke.
    """
    ap = argparse.ArgumentParser(prog="scores.py pick-inventions")
    ap.add_argument("candidates")
    ap.add_argument("glossary")
    ap.add_argument("out")
    ap.add_argument("--threshold", type=float, default=0.55)
    ap.add_argument("--funny-dir", help="directory of funny-judge RANK verdicts")
    ap.add_argument("--sound-floor", type=float, default=None,
                    help="deprecated, ignored: the phonetic score is advisory")
    ap.add_argument("--only", help="settle just this source item")
    ap.add_argument("--merge", help="replace that item's row in an existing table")
    ap.add_argument("--carry", help="existing table: its pinned names compete, so a "
                                    "re-draft cannot silently downgrade them")
    a = ap.parse_args(argv)
    all_want = invented_sources(a.glossary)
    if not all_want:
        sys.exit("pick-inventions: the glossary marks no item as invent")
    want = all_want
    if a.only:
        if a.only not in all_want:
            sys.exit(f"pick-inventions: '{a.only}' is not marked invent in the glossary")
        want = [a.only]
    rows = parse_candidates(a.candidates)
    if not rows:
        sys.exit("pick-inventions: no candidate rows (need SOURCE|CANDIDATE|"
                 "IPA SOURCE|IPA CANDIDATE|JOKE)")
    by_src = {}
    for r in rows:
        by_src.setdefault(r["source"], []).append(r)
    incumbents = {}
    if a.carry and os.path.exists(a.carry):
        for r in parse_inventions(a.carry):
            src = r.get("source")
            if not src or not r.get("pinned"):
                continue
            mech = norm_mechanism(r.get("policy"))
            phrase = r.get("joke_phrase") or ""
            if mech == "blend" and phrase and phrase != "-" \
               and blend_provenance(r["pinned"], phrase, src):
                print(f"pick-inventions: not carrying {r['pinned']} for {src}: "
                      "it no longer passes the blend rule", file=sys.stderr)
                continue
            if any(c["candidate"] == r["pinned"] for c in by_src.get(src, [])):
                continue
            cand = dict(source=src, candidate=r["pinned"], ipa_source="",
                        ipa_candidate="", joke_phrase=phrase, ipa_joke="",
                        joke=r.get("joke", ""), mechanism=r.get("policy", ""),
                        carried=True, funny=r.get("funny", "-"))
            by_src.setdefault(src, []).append(cand)
            incumbents[src] = cand
    out, picked_policy, missing = [], "homophone", []
    for src in want:
        cands = by_src.get(src) or []
        # A name whose "joke phrase" is the name itself is not a homophone. Keep
        # the row so the judge rankings still parse, but never let it win.
        banned = {c["candidate"] for c in cands if self_joke(c)}
        if banned:
            print(f"pick-inventions: {src}: not selectable (joke phrase is the "
                  f"name itself): {', '.join(sorted(banned))}", file=sys.stderr)
        if not cands or all(c["candidate"] in banned for c in cands):
            missing.append(src)
            continue
        scored = []
        for c in cands:
            src_s, joke_s = candidate_scores(c)
            # When a joke phrase is supplied, the question is whether the name
            # sounds like the joke, not whether it imitates the French. That is
            # the rule the review set ("Phil McCavity", "Ted E. Baer"): the joke must be
            # audible in the English name. Source similarity still ranks ties.
            primary = joke_s if joke_s is not None else src_s
            scored.append((primary, src_s, joke_s, c))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        picks = [t for t in scored if t[3]["candidate"] not in banned]
        names = [c["candidate"] for c in cands]
        by_key = {_funny_key(n): n for n in names}
        rankings = [[by_key[_funny_key(n)] for n in order]
                    for order in parse_funny_verdicts(a.funny_dir, expected=names)]
        funny_label = "-"
        if rankings:
            pts, firsts = funny_points(rankings, names)
            top = max(names, key=lambda n: (pts.get(n, 0), firsts.get(n, 0)))
            funny_label = f"{pts.get(top, 0)}pt/{firsts.get(top, 0)}x1"
            eligible = [t for t in picks if t[3]["candidate"] in names]
            winner = max(eligible or picks,
                         key=lambda t: (pts.get(t[3]["candidate"], 0),
                                        firsts.get(t[3]["candidate"], 0),
                                        t[0], t[1]))
        else:
            winner = picks[0]
        # An incumbent keeps its row unless a challenger beats it on the judges'
        # first-place votes, then on points. Re-drafting is a lottery: without
        # this, a name that already won can vanish because it was not offered
        # again, and the table silently changes for the worse.
        inc = incumbents.get(src)
        if inc and not rankings:
            # No judges this time: there is no evidence to unseat a name, so keep it.
            winner = next(t for t in scored if t[3]["candidate"] == inc["candidate"])
            print(f"pick-inventions: {src}: kept {inc['candidate']} (no funny verdicts)",
                  file=sys.stderr)
        if inc and rankings and inc["candidate"] in names:
            win = winner[3]["candidate"]
            if win != inc["candidate"]:
                wi = (firsts.get(win, 0), pts.get(win, 0))
                ii = (firsts.get(inc["candidate"], 0), pts.get(inc["candidate"], 0))
                if wi <= ii:
                    winner = next(t for t in scored if t[3]["candidate"] == inc["candidate"])
                    print(f"pick-inventions: {src}: kept {inc['candidate']} "
                          f"({ii[0]}x1/{ii[1]}pt); {win} did not beat it "
                          f"({wi[0]}x1/{wi[1]}pt)", file=sys.stderr)
                else:
                    print(f"pick-inventions: {src}: replaced {inc['candidate']} with {win} "
                          f"({wi[0]}x1/{wi[1]}pt vs {ii[0]}x1/{ii[1]}pt)", file=sys.stderr)
        score, src_score, joke_score, best = winner
        # The mechanism is declared by the row, never inferred from the score:
        # a threshold cannot tell a homophone from a meaning pun.
        policy = norm_mechanism(best.get("mechanism")) or infer_mechanism(
            best.get("joke_phrase"), best["candidate"])
        if policy == "free":
            picked_policy = "license-pun"
        def ipa(x):
            return "/" + x.strip().strip("/[]") + "/"
        sound = (f"source {ipa(best['ipa_source'])} -> {ipa(best['ipa_candidate'])}; "
                 f"phonetic score {score:.2f} (advisory)")
        if joke_score is not None:
            sound += (f"; joke {ipa(best.get('ipa_joke', ''))} vs name "
                      f"{joke_score:.2f}, source match {src_score:.2f}")
        out.append(dict(source=src, pinned=best["candidate"], sound=sound,
                        joke=best["joke"], score=f"{score:.2f}", policy=policy,
                        funny=funny_label, joke_phrase=best.get("joke_phrase", "")))
    if missing:
        sys.exit("pick-inventions: no candidates for: " + ", ".join(missing))
    if a.merge:
        if not os.path.exists(a.merge):
            sys.exit(f"pick-inventions: --merge table not found: {a.merge}")
        merged = {r["source"]: r for r in parse_inventions(a.merge)}
        for r in out:
            merged[r["source"]] = r
        missing = [x for x in all_want if x not in merged]
        if missing:
            sys.exit("pick-inventions: merged table would lose row(s): " + ", ".join(missing))
        out = [merged[x] for x in all_want]
    lines = ["| SOURCE | PINNED ENGLISH | SOUND | JOKE | SCORE | MECHANISM | FUNNY | JOKE PHRASE |",
             "|---|---|---|---|---|---|---|---|"]
    for r in out:
        lines.append(f"| {r['source']} | {r['pinned']} | {r['sound']} | "
                     f"{r['joke']} | {r['score']} | {r['policy']} | {r['funny']} | "
                     f"{r.get('joke_phrase') or '-'} |")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    for r in out:
        print(f"{r['source']} -> {r['pinned']}  score={r['score']}  {r['policy']}")
    if picked_policy == "free":
        print("pick-inventions: at least one item is declared free (no sound claim); "
              "the brief must allow it with 'Inventions policy: license-pun'")


MECHANISMS = ("homophone", "blend", "free")


def norm_mechanism(value):
    """A row's stated mechanism, normalised.

    Old tables used POLICY=license-pun to mean "the sound does not carry this
    joke", which is exactly `free`. Kept as an alias so existing tables still
    parse; new tables write the mechanism directly.
    """
    v = (value or "").strip().lower().replace("_", "-")
    if v in ("license-pun", "licensed-pun", "free-invention"):
        return "free"
    return v if v in MECHANISMS else ""


def blend_words(phrase):
    return [w for w in _words(phrase) if len(w) >= 3]


def blend_covers(name, phrase):
    """True when every content word of the phrase is written in the name.

    Hamsterdam / "hamster Amsterdam" is a blend: both words are visible, so a
    reader need not hear anything hidden. A homophone hides different words,
    which is why only that mechanism needs the blind hearing test.
    """
    flat = _flat(name)
    words = blend_words(phrase)
    return len(words) >= 2 and all(w in flat for w in words)


def blend_provenance(name, phrase, source):
    """Words of the phrase that do not come from the source name.

    A blend must reuse the source's own material: 'Hamsterdam' fuses hamster and
    dam, both present in 'Hamsterdamer'. Without this, a fresh English name whose
    words merely appear in itself passes as a source-linked blend - 'Squeakweed'
    for Hamsterdamer, which drops the brand the joke depends on.
    """
    flat_src = _flat(source)
    return [w for w in blend_words(phrase) if w not in flat_src]


def infer_mechanism(phrase, name):
    if not phrase or phrase.strip() == "-":
        return "free"
    return "blend" if blend_covers(name, phrase) else "homophone"


def parse_inventions(path):
    """Read the pinned table -> [dict(source, pinned, sound, joke)]."""
    rows = []
    for line in read(path).splitlines():
        line = line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 8:
            keys = ("source", "pinned", "sound", "joke", "score", "policy",
                    "funny", "joke_phrase")
        elif len(cells) == 7:
            keys = ("source", "pinned", "sound", "joke", "score", "policy", "funny")
        elif len(cells) == 6:
            keys = ("source", "pinned", "sound", "joke", "score", "policy")
        elif len(cells) == 4:
            keys = ("source", "pinned", "sound", "joke")
        else:
            continue
        if cells[0].lower() == "source":
            continue
        if all(set(c.replace(" ", "")) <= set(":-") and c for c in cells):
            continue
        rows.append(dict(zip(keys, cells)))
    return rows


HEAR_RE = re.compile(r"^HEAR\s*\|\s*(.+?)\s*$", re.I | re.M)


def _flat(x):
    return re.sub(r"[^a-z0-9]", "", (x or "").lower())


def heard_match(heard, intended):
    """True when a blind reader's phrase is the pinned joke phrase.

    Allows word-boundary and spelling slack ("block head" / "blockhead",
    "don key" / "donkey"), because the point is what a reader hears.
    """
    h, i = _flat(heard), _flat(intended)
    if not h or not i:
        return False
    if h == i or h in i or i in h:
        return True
    ht, it = set(_words(heard)), set(_words(intended))
    return bool(ht and it) and len(ht & it) / len(ht | it) >= 0.6


def cmd_pinned_names(argv):
    """pinned-names <inventions.md> -> one pinned name per line."""
    if len(argv) != 1:
        sys.exit("pinned-names needs the inventions table")
    for n in pinned_names(argv[0]):
        print(n)


def cmd_hear_prompts(argv):
    """hear-prompts <inventions.md> <outdir> [--judges N]

    Blind test: each judge sees only the pinned name and is asked what English
    phrase they hear in it. The intended phrase is deliberately withheld, so a
    name that only looks like a pun is caught before it reaches production.
    """
    ap = argparse.ArgumentParser(prog="scores.py hear-prompts")
    ap.add_argument("table")
    ap.add_argument("outdir")
    ap.add_argument("--judges", type=int, default=1)
    a = ap.parse_args(argv)
    rows = parse_inventions(a.table)
    if not rows:
        sys.exit("hear-prompts: no rows in " + a.table)
    os.makedirs(a.outdir, exist_ok=True)
    manifest = []
    n = 0
    for idx, r in enumerate(rows, 1):
        if not r.get("pinned") or not r.get("joke_phrase") or r["joke_phrase"] == "-":
            continue
        # Only a homophone hides different words behind the name. A blend is
        # verified mechanically, so a blind reader adds nothing but cost.
        mech = norm_mechanism(r.get("policy")) or infer_mechanism(
            r.get("joke_phrase"), r["pinned"])
        if mech != "homophone":
            continue
        manifest.append(f"s{idx}\t{r['source']}")
        for j in range(1, a.judges + 1):
            prompt = (
                "You are an English reader. A translated story uses this invented "
                f"name: '{r['pinned']}'. What English word or phrase do you hear "
                "hidden in it? Reply with exactly one line and nothing else:\n"
                "HEAR|<the words you hear>\n"
                "or HEAR|none. Do not explain.\n")
            with open(os.path.join(a.outdir, f"s{idx}-j{j}.md"), "w",
                      encoding="utf-8") as fh:
                fh.write(prompt)
            n += 1
    with open(os.path.join(a.outdir, "manifest.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(manifest) + "\n")
    print(f"hear-prompts: {n} blind prompt(s) in {a.outdir}")


def cmd_hear_check(argv):
    """hear-check <inventions.md> <verdict-dir> [--min N]

    A name passes only when at least N blind readers hear the pinned joke
    phrase. Recorded as HEARD in the report; a miss is a refusal.
    """
    ap = argparse.ArgumentParser(prog="scores.py hear-check")
    ap.add_argument("table")
    ap.add_argument("verdicts")
    ap.add_argument("--min", type=int, default=1)
    a = ap.parse_args(argv)
    rows = parse_inventions(a.table)
    bad = 0
    for idx, r in enumerate(rows, 1):
        intended = r.get("joke_phrase") or ""
        if not intended or intended == "-" or not r.get("pinned"):
            continue
        heard, ok = [], 0
        for path in sorted(glob.glob(os.path.join(a.verdicts, f"s{idx}-j*.md"))):
            m = HEAR_RE.search(read(path))
            if not m:
                continue
            phrase = m.group(1).strip()
            heard.append(phrase)
            if heard_match(phrase, intended):
                ok += 1
        verdict = "ok" if ok >= a.min else "UNHEARD"
        print(f"{r['source']}: {verdict} {ok}/{len(heard)} heard '{intended}' "
              f"as {', '.join(repr(h) for h in heard) or '-'}")
        if ok < a.min:
            bad += 1
    if bad:
        print("hear-check: a pinned name is not heard as its joke; redraft that row",
              file=sys.stderr)
        sys.exit(2)


def pinned_names(path):
    return [r["pinned"] for r in parse_inventions(path) if r.get("pinned")]


def missing_pinned(text, names):
    """Pinned inventions absent from `text`, exact case, markup-insensitive."""
    hay = _norm_term_text(text)
    return [n for n in names if _norm_term_text(n) not in hay]


RULING_WORD_RE = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\u2019'-]{3,}")

_RULING_STOP = frozenset("""that this with from have been they their there which
when what where whose would could should about into over under than then them
also only just like must need needs says said same such very were does doing
done being both each more most some any all not but and the for are was will
translation english french source brief should translate rendered render reader
text line verdict attachment clarify attached attached picture pictured inside
explodes explodes does does must must reads reading following follows""".split())

# Function words of the source language. Their presence in a ruling line says
# nothing about whether any check looks at that ruling.
_FR_STOP = frozenset("""alors quand comme dans avec pour par les des une uns est
sont était être avoir avait avait elle ils elles nous vous leur leurs qui que
quoi dont où sur sous entre chez tout tous toute toutes plus moins très bien
même aussi mais donc car si non oui""".split())


def brief_rulings(path):
    """Bullet lines of the brief that state a decision the English must follow."""
    out = []
    for line in read(path).splitlines():
        t = line.strip()
        if not t.startswith(("- ", "* ")) or len(t) < 12:
            continue
        if re.search(r"\bwaived\s*:", t, re.I):
            out.append((t, True))
            continue
        out.append((t, False))
    return out


def ruling_tokens(line):
    """Distinctive tokens a check could refer to.

    Only what the ruling actually names: quoted source or target forms, and proper
    nouns. Generic prose ("the reader", "the English") appears in every question and
    would make every ruling look covered, which is how the hangar ruling slipped
    through an earlier run.
    """
    toks = set()
    spans = re.findall("\u00ab([^\u00bb]{2,80})\u00bb", line)
    spans += re.findall(r'[\u201c"]([^\u201d"]{2,80})[\u201d"]', line)
    spans += re.findall(r"[*`]([^*`]{2,80})[*`]", line)
    for span in spans:
        toks.update(w.lower() for w in RULING_WORD_RE.findall(span))
    # proper nouns, not the first word of the line or of a sentence
    for mm in re.finditer(r"(?<![.!?]\s)(?<!^)\b([A-Z][A-Za-z\u00c0-\u00ff'-]{2,})\b", line):
        toks.add(mm.group(1).lower())
    toks -= _RULING_STOP
    toks -= _active_stop()
    return {t for t in toks if len(t) >= 3}


RULING_ID_RE = re.compile(r"\[R(\d+)\]")
CITED_RE = re.compile(r"\(R(\d+)\)")


def ruling_ids(brief):
    """[(id, line, waived)] for every bullet carrying a [Rn] tag."""
    out = []
    for line in read(brief).splitlines():
        t = line.strip()
        mm = RULING_ID_RE.search(t)
        if not mm or not t.startswith(("- ", "* ")):
            continue
        out.append((int(mm.group(1)), t, bool(re.search(r"\bwaived\s*:", t, re.I))))
    return out


def cited_rulings(questions_text):
    """Ruling ids cited by the questions. A question may cite several:
    "(R1,R2,R6)" or "(R1 R2 R6)" both work, so a generic question can state the
    whole family of rulings it enforces."""
    out = set()
    for group in re.findall(r"\(([^)]*\bR\d+\b[^)]*)\)", questions_text or ""):
        out.update(int(n) for n in re.findall(r"\bR(\d+)\b", group))
    return out


def _pinned_targets(line):
    """Target strings after an arrow, quoted or bare.

    `Viets -> "the Vietnamese"` and `Ted Deulars -> an invented pun name` both
    name a pinned rendering; the second is enforced by the inventions table
    rather than by terms.txt, so both shapes have to be read.
    """
    out = []
    for m in re.finditer(r"->\s*[\"\u201c']([^\"\u201d']{2,40})[\"\u201d']", line):
        out.append(m.group(1).strip())
    for m in re.finditer(r"->\s*([A-Za-z][^\"\u201c(\n]{2,40})", line):
        out.append(m.group(1).strip().rstrip(".,;"))
    return out


def mechanically_covered(line, pins_text):
    """True when a ruling is a term mapping the pinned tables already enforce.

    R24 `Viets -> "the Vietnamese"` needs no question: `terms.txt` refuses a
    candidate that drops "the Vietnamese". Six rulings in an earlier run were of this shape and
    were being reported as gaps, which made the coverage gate cry wolf.
    """
    if not pins_text:
        return False
    hay = re.sub(r"\(s\)", "s", pins_text.lower())
    for t in _pinned_targets(line):
        t = re.sub(r"\(s\)", "s", t.lower())
        # "Yank(s)" must match the pinned "Yank" and the plural "Yanks".
        for cand in {t, t.rstrip("s"), t + "s"}:
            if cand and cand in hay:
                return True
        # An invention ruling is enforced by the pinned table, not by terms.
        if "invent" in line.lower() and re.search(r"\bpinned\b", hay):
            return True
    return False


def publish_scoped(path):
    """Ruling ids declared paratext: checked at publish, not by the gate.

    A candidate text can never satisfy "the edition ships with a translator's
    foreword", so such a ruling must not become a gate question. That is exactly
    what calibration caught on an earlier-run Q40: the parent failed its own gate."""
    if not path or not os.path.exists(path):
        return set()
    return {l.strip().lstrip("R") for l in read(path).splitlines() if l.strip()}


MARK_ROW_WORDS = "mark"


def mark_rows(brief):
    """[(source, note, infer)] for reader-bridge table rows decided MARK.

    A MARK decision keeps a French word in the English. That is a choice with a
    consequence: the reader must still be able to understand something without
    the translation. an earlier run shipped `commissaire` MARK with the note "context = the
    narrator's rank" and no text ever said he was a police officer, so the reader
    probe failed at publish. The note is an intention; INFER is the obligation.
    """
    out = []
    for line in read(brief).splitlines():
        t = line.strip()
        if not t.startswith("|"):
            continue
        cells = [c.strip() for c in t.strip("|").split("|")]
        if len(cells) < 3 or cells[1].lower() != "mark":
            continue
        infer = cells[3] if len(cells) > 3 else ""
        out.append((cells[0], cells[2], infer))
    return out


def mark_rows_without_infer(brief):
    """MARK rows that do not say what the reader must still understand."""
    bad = []
    for src, note, infer in mark_rows(brief):
        if not infer or infer in ("-", "\u2014") or not re.search(r"[A-Za-z]", infer):
            bad.append(src)
    return bad


# A MARK decision that explicitly declines a gloss ("no gloss", "no fair gloss",
# "no craft gloss") is the brief's ruling that the translation will not convey the
# term. An INFER on such a row is an obligation the brief has waived: the reader
# cannot be asked for a fact the decision forbids the text to tell. Earlier runs
# drafted an unanswerable probe question for exactly this shape - "les houris du
# ciel de Mahomet", kept un-glossed by ruling, yet demanded of the reader.
NO_GLOSS_RE = re.compile(r"\bno\s+(?:\w+\s+)?gloss\b", re.I)


def mark_row_waives_gloss(note):
    """True when a MARK decision explicitly declines a gloss."""
    return bool(NO_GLOSS_RE.search(note or ""))


# A MARK note can also defer the kept word's sense to its surroundings instead of
# refusing a gloss outright ("the paradise context carries it", "source apposition
# carries it", "context supplies the sense"). Deferral is not permission to demand
# the definition: the decision does not oblige the text to convey the sense, so a
# question demanding it is answerable only if the translator happened to gloss it.
# Verne 2026-12-22: the houris row deferred ("the paradise context carries it"),
# the drafter asked who they were, and the probe honestly answered NOT TOLD at
# publish. A deferred row is curated, not forbidden: only the outright
# definitional interrogative below is dropped - a question asking what the scene
# establishes around the kept word survives, because such a question naturally
# restates the obligation's own words and a content-only screen would gut it.
# The window is deliberately loose: a factual statement whose verb merely
# follows the carrier noun ("the context in which she carries her daïré") can
# match too. Over-matching screens a row that perhaps need not be screened, and
# every drop prints its reason, so the error stays visible to the operator; the
# reverse miss would silently weaken the gate. Lean toward the visible over-block.
CONTEXT_CARRIER_RE = re.compile(
    r"\b(?:context|apposition|description|surroundings?)\b[^.|]*?"
    r"\b(?:carr(?:y|ies|ied)|suppl(?:y|ies|ied))\b", re.I)

DEFINITION_STEM_RE = re.compile(r"^(?:what|who)\s+(?:is|are)\b")


def mark_row_defers_gloss(note):
    """True when a MARK decision entrusts the kept word's sense to context."""
    return bool(CONTEXT_CARRIER_RE.search(note or ""))


# Single quotes must not be elision apostrophes: "l'U.S. Air-Forces" is not a
# quotation, and reading it as one reported the French source as a pinned
# English rendering.
QUOTED_LITERAL_RE = re.compile(
    r"(?:[\"\u201c]([^\"\u201d]{3,60})[\"\u201d])|(?<![A-Za-z\u2019])'([^']{3,60})'(?![A-Za-z])")


def pinned_literals(line):
    """Quoted renderings a ruling pins, e.g. R8's "Mister Beaumont".

    Only quoted spans are read. Keywords were tried for coverage before and
    lied; a quoted string is unambiguous, and an arrow target (`-> "the
    Vietnamese"`) is already handled by the pinned tables.
    """
    out = []
    for m in QUOTED_LITERAL_RE.finditer(line or ""):
        lit = m.group(1).strip()
        # French source quotes use guillemets, so straight quotes here are the
        # English the ruling requires.
        if more_than_stopwords(lit):
            out.append(lit)
    return out


def more_than_stopwords(x):
    words = re.findall(r"[A-Za-z]{2,}", x or "")
    return any(w.lower() not in _AGREE_STOP for w in words)


DEONTIC_RE = re.compile(
    r"\b(must|never|do not|don't|keep|preserve|use|avoid|retain|leave)\b", re.I)


def _looks_pinned(span):
    """A quoted English rendering, not a French source quote or a bare word.

    "Mister Beaumont" is a pinned rendering. "combien opportun" and "Vous
    connaissez Curt" are French source. "she" and "innit" are single tokens.
    Requiring every word capitalised (allowing a leading article) separates them
    without a word list.
    """
    words = [w for w in re.split(r"\s+", span.strip()) if w]
    if len(words) < 2:
        return False
    body = [w for w in words if w.lower() not in ("the", "a", "an", "my", "his", "her")]
    return bool(body) and all(w[0].isupper() or w[0].isdigit() for w in body)


def untagged_pinned_literals(brief, terms_text=""):
    """Quoted English renderings stated in brief prose with no [Rn] tag.

    an earlier run shipped `Monsieur Beaumont` although the brief pins "Mister
    Beaumont". That requirement lived in a prose paragraph, so no question
    could cite it and nothing could fail it. A rule the checks cannot see is not
    a rule.
    """
    out = []
    for line in read(brief).splitlines():
        t = line.strip()
        if not t or t.startswith(("- ", "* ", "#", "|", ">", "```")):
            continue
        if RULING_ID_RE.search(t):
            continue
        # Drop French source quotations first: an apostrophe inside a guillemet
        # span otherwise reads as an English quote and reports the source as a
        # pinned rendering.
        prose = re.sub(r"\u00ab[^\u00bb]*\u00bb", " ", t)
        for m in QUOTED_LITERAL_RE.finditer(prose):
            lit = (m.group(1) or m.group(2) or "").strip()
            if not _looks_pinned(lit):
                continue
            # A literal terms.txt already enforces needs no question. The glossary
            # is not enough: an earlier run's glossary MENTIONS "Mister Beaumont" while the
            # text says "Monsieur", and nothing failed it.
            if terms_text:
                hay = re.sub(r"\(s\)", "s", terms_text.lower())
                words = [w for w in re.findall(r"[A-Za-z\u00c0-\u017f-]{3,}", lit.lower())
                         if w not in _AGREE_STOP]
                if words and all(w in hay for w in words):
                    continue
            out.append((lit, t))
    return out


def untagged_prose_rules(brief):
    """Advisory: prose that states a rule but carries no tag. Never fatal."""
    out = []
    for line in read(brief).splitlines():
        t = line.strip()
        if not t or t.startswith(("- ", "* ", "#", "|", ">", "```")):
            continue
        if RULING_ID_RE.search(t) or len(t) < 40 or not DEONTIC_RE.search(t):
            continue
        out.append(t)
    return out


_PIN_VERB_RE = re.compile(
    r"\b(?:use|uses|keep|keeps|render|renders|spell|spells|call|calls|say|says|write|writes"
    r"|must|never|exactly|as)\b[^.;]{0,45}$", re.I)


def _pin_context(line, lit):
    """True when a pin verb governs this literal, not prose that merely quotes it.

    R33 `She calls the narrator "Mister Beaumont" exactly` pins the rendering.
    R12 `his verdict on "Ted Porker" is that it does not land` quotes a
    failed attempt. Both are capitalised names in straight quotes, so the verb
    before the quote is what separates a requirement from an anecdote.
    """
    i = line.find(lit)
    if i < 0:
        return False
    before = line[max(0, i - 60):i]
    after = line[i + len(lit):i + len(lit) + 14]
    return bool(_PIN_VERB_RE.search(before)) or "exactly" in after.lower()


def unquoted_rulings(brief, questions_text, pins_text="", publish_ids=()):
    """[(rid, literal, line)] for rulings a question cites but does not quote.

    Citation is not coverage. an earlier run's R33 pins "Mister Beaumont"; a question that
    says "Is Laura's address appropriately formal? (R33)" cites it and tests
    nothing, so `Monsieur` passes. The inspection that caught the real defect was
    reading the text against the literal, and here that becomes a check on the
    question instead of on the author.
    """
    skip = {str(x) for x in publish_ids}
    text = questions_text or ""
    lines = text.splitlines()
    out = []
    for rid, line, waived in ruling_ids(brief):
        if waived or str(rid) in skip:
            continue
        # Only English renderings: a French source quotation like
        # "Quand il m'a eu tiré de là" is what the question translates, not a
        # string it must repeat, and requiring it would fail every correct
        # question set. Parenthetical examples are stripped for the same reason:
        # R12 illustrates with `(REVIEW: "Chief Sitting Bull"-class)`, which is a
        # comparison, not a rendering the clause pins.
        body = re.sub(r"\([^)]*\)", " ", line)
        lits = [x for x in pinned_literals(body)
                if _looks_pinned(x) and _pin_context(body, x)]
        if not lits:
            continue
        # A term mapping is already enforced by terms.txt/the glossary; quoting it
        # in a question would be ceremony, not coverage.
        if mechanically_covered(line, pins_text):
            continue
        citing = [q for q in lines if re.search(rf"\bR{rid}\b", q)]
        if not citing:
            continue     # uncited: uncovered_rulings already reports it
        hay = " ".join(citing).lower()
        if any(lit.lower() in hay for lit in lits):
            continue
        out.append((rid, lits[0], line))
    return out


def uncovered_rulings(brief, questions_text, pins_text="", publish_ids=(),
                      idiom_dispositions=""):
    """Rulings that no check cites.

    Coverage is explicit. A question that enforces a ruling must say so: "(R12)".
    Token overlap was tried first and it lied: the hangar ruling looked covered
    because the word "Curt" appears in Q17, which is about a different ruling.
    Entities are shared across rulings, so no keyword heuristic can tell them apart.

    A keep-pin is covered by evidence rather than by a question: a ruling the
    idiom audit disposed as RULED|Rn is enforced at publish by ``idiom-gate``,
    which refuses a polished text whose pinned span has gone. Requiring a
    question too would ask a judge to test "this wording stays" against a
    version of the text that has not been written yet.
    """
    skip = {str(x) for x in publish_ids}
    ruled = idiom_ruled_ids(idiom_dispositions)
    uncited = ({rid for rid, _l, w in ruling_ids(brief) if not w}
               - cited_rulings(questions_text) - ruled)
    return [(rid, line) for rid, line, w in ruling_ids(brief)
            if rid in uncited and not w and str(rid) not in skip
            and not mechanically_covered(line, pins_text)]


def idiom_ruled_ids(dispositions):
    """Ruling ids a dispositions file records as RULED, e.g. {32} for RULED|R32."""
    out = set()
    if not dispositions:
        return out
    rows, _errs = parse_idiom_dispositions(dispositions)
    for _n, status, target in rows:
        if status == "RULED":
            m = re.fullmatch(r"R(\d+)", target or "")
            if m:
                out.add(int(m.group(1)))
    return out


def cmd_gate_status(argv):
    """gate-status <gate-dir> <questions> <alias>...

    Print PASS/FAIL/CONTESTED/NO-GATE per alias. Used to stop work on candidates
    that cannot win: a gate-FAIL alias is out of the pool, so adjudicating its
    fact-QA questions cannot change any decision.
    """
    ap = argparse.ArgumentParser(prog="scores.py gate-status")
    ap.add_argument("gate")
    ap.add_argument("questions")
    ap.add_argument("aliases", nargs="+")
    a = ap.parse_args(argv)
    qs = parse_questions(a.questions)
    for alias in a.aliases:
        status, _f, _c, _d = gate_status(qs, gate_files(a.gate, alias))
        print(f"{alias} {status}")
    return 0


VOICE_BLOCK_RE = re.compile(r"^## (V\d+)\s*\[R(\d+)\]:\s*(.*)$", re.M)


def voice_flag_blocks(text):
    """Split a voice-diagnose output into blocks keyed by V-number."""
    out = []
    cur = None
    for line in text.splitlines():
        m = VOICE_BLOCK_RE.match(line)
        if m:
            cur = {"id": m.group(1), "rule": int(m.group(2)),
                   "title": m.group(3).strip(), "span": "", "ruled": "", "why": ""}
            out.append(cur)
            continue
        if cur is None:
            continue
        for key, pre in (("span", "SPAN:"), ("ruled", "RULED:"), ("why", "WHY:")):
            if line.strip().upper().startswith(pre):
                cur[key] = line.split(":", 1)[1].strip().strip('"').strip()
    return out


_TYPO_MAP = {
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u2032": "'",
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u2026": "...",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ",
}


def _norm_span(x):
    """Compare text for quoting, not for typography.

    A diagnoser retypes what it reads, and a retyped curly quote is ASCII again.
    Matching on raw bytes then rejects true spans, which is a false alarm, so
    fold typography first and whitespace after.
    """
    x = x or ""
    for a, b in _TYPO_MAP.items():
        x = x.replace(a, b)
    x = re.sub(r"\s+", " ", x).strip()
    return x.strip('"\' ').lower()


def card_ids(path):
    """V-ids declared by the voice card, in order."""
    return re.findall(r"^(V\d+)\s*\[R\d+\]", read(path), re.M)


def card_tag_forms(card):
    """(Vid, Rid, verb, ruled_form) for every quoted '<verb> I' in the card.

    The card is the pinned artefact, so the forms to check come from it and not
    from a hand-written list. A text that uses the ruled inversion for a verb and
    also the plain 'I <verb>' tag in the same text is internally inconsistent:
    two judges can each look at a different instance and both be right, which is
    why this cannot be left to agreement.
    """
    out = []
    for line in read(card).splitlines():
        m = re.match(r"^(V\d+)\s*\[(R\d+)\]", line)
        if not m:
            continue
        for q in re.findall(r"\"([a-z]+) I\"", line):
            out.append((m.group(1), int(m.group(2)[1:]), q, f"{q} I"))
    return out


def voice_spans(path):
    out = []
    for line in read(path).splitlines():
        line = line.strip()
        if not line.startswith('SPAN:'):
            continue
        val = line[5:].strip().strip('"').strip()
        if val:
            out.append(val)
    return out


def cmd_voice_spans(argv):
    spans = voice_spans(argv[0])
    if not spans:
        sys.exit(1)
    for sp in spans:
        print(sp)


def cmd_voice_consistency(argv):
    """voice-consistency <card> <candidate> <out> [--append]

    Deterministic, model-free: if the card rules '<verb> I' and the candidate
    contains both that and 'I <verb>', the text contradicts itself. No judge
    needed, so the result cannot drift between runs.
    """
    ap = argparse.ArgumentParser(prog="scores.py voice-consistency")
    ap.add_argument("card")
    ap.add_argument("candidate")
    ap.add_argument("out")
    ap.add_argument("--append", action="store_true")
    a = ap.parse_args(argv)

    text = read(a.candidate)
    found = []
    for vid, rid, verb, ruled in card_tag_forms(a.card):
        have_ruled = re.search(r"\b" + re.escape(ruled) + r"\b", text, re.I)
        have_plain = re.search(r"\bI\s+" + re.escape(verb) + r"\b", text)
        if have_ruled and have_plain:
            span = have_plain.group(0)
            found.append((vid, rid, verb, span, have_ruled.group(0)))

    if not found:
        print("voice-consistency: every card-listed tag keeps one form")
        return 0

    lines = []
    for vid, rid, verb, span, ruled in found:
        lines.append(f"## {vid} [R{rid}]: tag used both ways")
        lines.append(f'SPAN: "{span}"')
        lines.append(f'RULED: "{ruled}"')
        lines.append(f"WHY: the same text uses both '{ruled}' and '{span}', so the "
                     f"inverted tag is not applied consistently.")
        lines.append("")
    body = "\n".join(lines).rstrip() + "\n"
    if a.append:
        # A deterministic fault beats a judge's OK for the same rule: the text
        # contradicts itself regardless of who noticed. Drop the OK line first,
        # or voice-check would see the rule judged twice.
        drop = {v for v, _r, _v2, _s, _ruled in found}
        keep = [l for l in read(a.out).splitlines()
                if not (re.match(r"^OK\s+(V\d+)\s*$", l)
                        and re.match(r"^OK\s+(V\d+)\s*$", l).group(1) in drop)]
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write("\n".join(keep).rstrip() + "\n\n" + body)
    else:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(body)
    for vid, rid, verb, span, ruled in found:
        print(f"voice-consistency: {vid} uses both '{ruled}' and '{span}'")
    return 1


def cmd_voice_merge(argv):
    """voice-merge <dir> <card> <out> --alias <a>

    One diagnoser call is unstable: on the same text, V2 was flagged on one run
    and passed on the next. Merge by majority, rule by rule, so a repair is
    triggered by agreement rather than by one voice. A tie is not a majority and
    is reported as disputed, not as a fault.
    """
    ap = argparse.ArgumentParser(prog="scores.py voice-merge")
    ap.add_argument("dir")
    ap.add_argument("card")
    ap.add_argument("out")
    ap.add_argument("--alias", required=True)
    a = ap.parse_args(argv)

    want = card_ids(a.card)
    pat = os.path.join(a.dir, a.alias + ".voice--*.md")
    files = sorted(glob.glob(pat))
    if not files:
        sys.exit(f"voice-merge: no diagnoser output for {a.alias} in {a.dir}")

    faults, oks, disputed = {}, {}, []
    for f in files:
        text = read(f)
        blocks = {b["id"]: b for b in voice_flag_blocks(text)}
        ok = set(re.findall(r"^OK\s+(V\d+)\s*$", text, re.M))
        for v in want:
            if v in blocks:
                faults.setdefault(v, []).append(blocks[v])
            elif v in ok:
                oks[v] = oks.get(v, 0) + 1

    n = len(files)
    lines, nfault = [], 0
    for v in want:
        nf = len(faults.get(v, []))
        if nf * 2 > n:
            b = faults[v][0]
            nfault += 1
            lines.append(f"## {v} [R{b['rule']}]: {b['title']}")
            lines.append(f"SPAN: {b['span']}")
            lines.append(f"RULED: {b['ruled']}")
            lines.append(f"WHY: {b['why']}")
            lines.append("")
        elif nf:
            disputed.append(f"{v} ({nf}/{n})")
            lines.append(f"OK {v}")
        else:
            lines.append(f"OK {v}")

    body = "\n".join(lines).rstrip() + "\n"
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(body)
        if disputed:
            fh.write("\nDISPUTED: " + ", ".join(disputed)
                     + " - no majority, treated as passing\n")
    print(f"voice-merge: {n} diagnoser(s), {nfault} fault(s) agreed"
          + (f", {len(disputed)} disputed" if disputed else ""))
    sys.exit(0)


def cmd_voice_check(argv):
    """voice-check <flags-file> <candidate> <brief> <card>

    A voice flag is only usable if its SPAN really appears in the candidate, its
    RULE is a decision the brief numbers, and its RULED text is something the
    brief or the card actually requires. Every rule in the card must get exactly
    one verdict, so a diagnoser cannot stay silent on the rules it did not read.
    """
    ap = argparse.ArgumentParser(prog="scores.py voice-check")
    ap.add_argument("flags")
    ap.add_argument("candidate")
    ap.add_argument("brief")
    ap.add_argument("card")
    a = ap.parse_args(argv)

    text = read(a.flags)
    if text.strip().upper() == "NONE" or not text.strip():
        print("voice: no faults")
        sys.exit(0)

    brief_ids = set(int(n) for n in re.findall(r"\[R(\d+)\]", read(a.brief)))
    card = read(a.card)
    card_lower = card.lower()
    want = card_ids(a.card)
    cand = _norm_span(read(a.candidate))
    blocks = voice_flag_blocks(text)
    ok_ids = re.findall(r"^OK\s+(V\d+)\s*$", text, re.M)

    errs = []
    if not blocks and not ok_ids:
        errs.append("no verdicts: expected 'OK Vn' lines and/or '## Vn [Rm]: ...' blocks")
    for b in blocks:
        if not b["span"]:
            errs.append(f"{b['id']}: SPAN missing")
            continue
        if _norm_span(b["span"]) not in cand:
            errs.append(f"{b['id']}: SPAN not found in the candidate: {b['span'][:60]}")
        if not b["ruled"]:
            errs.append(f"{b['id']}: RULED missing")
        else:
            # RULED is prose, so require that its vocabulary comes from the
            # pinned card or the brief. A model that invents a rule it made up
            # will not manage that; a model that quotes the card will.
            hay = (card_lower + " " + read(a.brief).lower())
            words = [w for w in re.findall(r"[a-z']{3,}", b["ruled"].lower())]
            if words and not any(w in hay for w in words):
                errs.append(f"{b['id']}: RULED shares no wording with the card or brief: {b['ruled'][:70]}")
        if brief_ids and b["rule"] not in brief_ids:
            errs.append(f"{b['id']}: cites R{b['rule']}, which the brief does not number")

    if want:
        seen = {}
        for v in [b["id"] for b in blocks] + ok_ids:
            seen[v] = seen.get(v, 0) + 1
        for v in want:
            if v not in seen:
                errs.append(f"{v}: no verdict (every rule in the card needs OK or a fault block)")
        for v, n in seen.items():
            if n > 1:
                errs.append(f"{v}: judged {n} times")
            if v not in want:
                errs.append(f"{v}: not a rule in the card")

    if errs:
        print("voice-check: unusable voice verdicts:", file=sys.stderr)
        for e in errs:
            print("  " + e, file=sys.stderr)
        sys.exit(1)
    print(f"voice: {len(want)} rule(s) judged, {len(blocks)} fault(s)")
    sys.exit(0)


def cmd_rulings_tag(argv):
    """rulings-tag <brief>

    Prefix every decision bullet with [Rn] so a question can cite it. Idempotent:
    an already-tagged line keeps its number, and numbering continues after the
    highest one seen, so appending a ruling later does not renumber the others."""
    ap = argparse.ArgumentParser(prog="scores.py rulings-tag")
    ap.add_argument("brief")
    ap.add_argument("--check", action="store_true",
                    help="report untagged decision lines; do not write")
    a = ap.parse_args(argv)
    path = a.brief
    if not os.path.exists(path):
        print(f"rulings-tag: no such file: {path}", file=sys.stderr)
        return 2
    lines = read(path).splitlines()
    seen = [int(n) for n in RULING_ID_RE.findall("\n".join(lines))]
    nxt = max(seen) + 1 if seen else 1
    out, added = [], 0
    for line in lines:
        t = line.strip()
        if t.startswith(("- ", "* ")) and len(t) >= 12 and not RULING_ID_RE.search(t):
            if any(mark in t for mark in ("- >", "- [", "**Do-not-drift", "Inventions policy")):
                out.append(line)
                continue
            out.append(f"- [R{nxt}]" + t[1:])
            nxt += 1
            added += 1
            continue
        out.append(line)
    if a.check:
        print(f"rulings-tag: {added} untagged decision line(s)")
        return 0
    if added:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
    print(f"rulings-tag: tagged {added} line(s); {nxt - 1} ruling(s) total")
    return 0


def cmd_reader_obligations(argv):
    """reader-obligations <brief> -> the INFER obligations, one per line.

    The reader probe asks what a monolingual reader understood. A MARK decision
    (a French word kept in the English) creates a specific thing the reader must
    still get, and this is where that becomes an input to the probe rather than
    an unenforced note in a table. A MARK decision that explicitly declines a
    gloss ("no gloss") waives the obligation: the brief has forbidden the text
    from conveying it, so no question may demand it.
    """
    ap = argparse.ArgumentParser(prog="scores.py reader-obligations")
    ap.add_argument("brief")
    a = ap.parse_args(argv)
    rows = []
    for src, note, infer in mark_rows(a.brief):
        if not infer or infer in ("-", "\u2014"):
            continue
        if mark_row_waives_gloss(note):
            continue
        rows.append((src, infer, mark_row_defers_gloss(note)))
    if not rows:
        return 0
    print("# Reader obligations from MARK decisions")
    print("# A kept French word must still leave the reader understanding this.")
    if any(framed for _src, _infer, framed in rows):
        print("# A (context-borne) obligation rides on the scene: ask what the English")
        print("# establishes around the kept word, never what the word itself means.")
    for src, infer, framed in rows:
        if framed:
            print(f"- {src}: {infer} (context-borne: the English conveys this "
                  f"sense through the scene; never ask what the kept word means)")
        else:
            print(f"- {src}: {infer}")
    return 0


def cmd_ruling_quoted(argv):
    """ruling-quoted <question-file> <rid> <brief>

    Exit 0 when the generated question names a rendering the ruling pins, or when
    the ruling pins none (nothing to quote). Exit 1 when it cites a ruling whose
    pinned literal it never mentions - the shape that let `Monsieur` pass R33.
    """
    ap = argparse.ArgumentParser(prog="scores.py ruling-quoted")
    ap.add_argument("question")
    ap.add_argument("rid")
    ap.add_argument("brief")
    a = ap.parse_args(argv)
    rid = str(a.rid).lstrip("R")
    line = next((l for r, l, w in ruling_ids(a.brief)
                 if str(r) == rid and not w), "")
    if not line:
        return 0
    body = re.sub(r"\([^)]*\)", " ", line)
    lits = [x for x in pinned_literals(body)
            if _looks_pinned(x) and _pin_context(body, x)]
    if not lits:
        return 0
    hay = read(a.question).lower()
    if any(lit.lower() in hay for lit in lits):
        return 0
    print(f"ruling-quoted: R{rid} pins \"{lits[0]}\" and the question never mentions it",
          file=sys.stderr)
    return 1


# ---------- idiom inventory and brief decisions ----------

IDIOM_AUDIT_LINE_RE = re.compile(r"^IDIOM(\d+)\s*\|(.*)$", re.I)
IDIOM_AUDIT_ROW_RE = re.compile(
    r"^IDIOM(\d+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*(STIFF|CALQUE)\s*"
    r"\|\s*(.*?)\s*\|\s*(.*?)\s*$", re.I)
IDIOM_TAG_RE = re.compile(r"\[audit:\s*IDIOM(\d+)\]", re.I)
IDIOM_INVENTORY_RE = re.compile(
    r"^\s*FR:\s*(?P<fr>.+?)\s*\|\s*LITERAL:\s*(?P<literal>.*?)\s*"
    r"\|\s*TRAP:\s*(?P<trap>.*?)\s*\|\s*KIND:\s*(?P<kind>.*?)\s*$", re.I)
IDIOM_KEY_RE = re.compile(r"^K(\d+)\s*\|\s*(FAULT|CONTROL)\s*\|\s*(.*)$", re.I)
IDIOM_DISP_RE = re.compile(r"^IDIOM(\d+)\s*\|\s*(FIXED|RULED|OPEN)\s*\|\s*(.*)$", re.I)


def _idiom_norm(s):
    """Fold an idiom snippet for matching: typography, case, guillemets, space."""
    s = _norm_quote(s or "")
    return re.sub(r"\s+", " ", s).strip(" \t\u00ab\u00bb\"'").strip().lower()


def _idiom_match(a, b):
    """True when one normalised idiom span contains the other as whole words.

    A minimum length keeps a two-letter function word from matching everything;
    containment lets a brief decide the digest's longer sentence with the shorter
    idiom that carries it.
    """
    na, nb = _idiom_norm(a), _idiom_norm(b)
    if len(na) < 6 or len(nb) < 6:
        return False
    for needle, hay in ((na, nb), (nb, na)):
        if re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", hay):
            return True
    return False


_IDIOM_TABLE_COLS = ("FR", "LITERAL", "TRAP", "KIND")
_TABLE_SEP_RE = re.compile(r"^:?-{2,}:?$")


def _table_cells(line):
    """Cells of a markdown table row, or None when the line is not one."""
    t = line.strip()
    if len(t) < 3 or not (t.startswith("|") and t.endswith("|")):
        return None
    return [c.strip() for c in t[1:-1].split("|")]


def parse_idiom_inventory(path):
    """Appendix C rows from a digest: [(fr, literal, trap, kind)].

    Two grammars are accepted. The prompt gives the row as
    'FR: <snippet> | LITERAL: ... | TRAP: ... | KIND: ...', which reads as a
    table and is rendered as one by every model tested (DeepSeek, GLM); so a
    markdown table whose header names the four columns (in any order) parses
    the same rows. The gate is unchanged: each row still needs exactly one
    PIN/FREE/LICENSE decision in the brief. A table without those headers
    (Appendix A's FR|ITEM|PERIOD|READER WOULD GUESS, say) is not an inventory.
    """
    rows = []
    cols = None
    for line in read(path).splitlines():
        m = IDIOM_INVENTORY_RE.match(line.strip())
        if m:
            rows.append((m.group("fr").strip(), m.group("literal").strip(),
                         m.group("trap").strip(), m.group("kind").strip()))
            continue
        cells = _table_cells(line)
        if cells is None:
            cols = None
            continue
        if cols is None:
            names = [c.strip("*_ ").upper() for c in cells]
            if all(k in names for k in _IDIOM_TABLE_COLS):
                cols = {k: names.index(k) for k in _IDIOM_TABLE_COLS}
            continue
        if all(_TABLE_SEP_RE.match(c) for c in cells):
            continue
        if len(cells) != len(_IDIOM_TABLE_COLS):
            # A row that does not line up is not silently re-split: it is
            # left unparsed, and a digest with no parseable row still fails.
            cols = None
            continue
        rows.append((cells[cols["FR"]], cells[cols["LITERAL"]],
                     cells[cols["TRAP"]], cells[cols["KIND"]]))
    return rows


def parse_idiom_decisions(brief):
    """Rows of the brief's '## Idiom decisions' table: [(fr, decision, en, note)].

    None when the section is absent, so a legacy brief stays distinguishable
    from a present-but-empty table, which is a fault.
    """
    text = read(brief)
    m = re.search(r"^##\s+Idiom decisions\s*$", text, re.I | re.M)
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"^##\s+", rest, re.M)
    if nxt:
        rest = rest[:nxt.start()]
    rows = []
    for line in rest.splitlines():
        t = line.strip()
        if not t.startswith("|"):
            continue
        cells = [c.strip() for c in t.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if re.fullmatch(r":?-{2,}:?", cells[0]) or cells[0].upper() == "FR":
            continue
        rows.append((cells[0], cells[1], cells[2], cells[3]))
    return rows


def _brief_invention_rows(brief):
    """The licensed-inventions table rows, one text blob per row."""
    rows = []
    in_table = False
    for line in read(brief).splitlines():
        t = line.strip()
        if t.startswith("|") and re.search(r"LICENSED\s+ENGLISH", t, re.I):
            in_table = True
            continue
        if in_table:
            if not t.startswith("|"):
                break
            cells = [c.strip() for c in t.strip("|").split("|")]
            if not cells or all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            rows.append(" | ".join(cells))
    return rows


def parse_idiom_audit(path):
    """Findings from an audit judge or an audit file: [(n, span, source, verdict, reason, direction)].

    A malformed IDIOM line is an error, not a silently dropped finding. Other
    lines (a model's preamble) are ignored: the format is what the row carries.
    """
    rows, errs = [], []
    for line in read(path).splitlines():
        t = line.strip()
        if not t.upper().startswith("IDIOM"):
            continue
        if t.upper() == "NO-ISSUES":
            continue
        m = IDIOM_AUDIT_ROW_RE.match(t)
        if not m:
            errs.append(f"{os.path.basename(path)}: malformed audit line: {t[:90]!r}")
            continue
        rows.append((int(m.group(1)), m.group(2).strip(), m.group(3).strip(),
                     m.group(4).upper(), m.group(5).strip(), m.group(6).strip()))
    nums = [r[0] for r in rows]
    if len(set(nums)) != len(nums):
        errs.append(f"{os.path.basename(path)}: duplicate IDIOM id(s): {nums}")
    return rows, errs


def parse_idiom_key(path):
    """Calibration key rows: [(kind, span)] with kind FAULT or CONTROL."""
    rows = []
    for line in read(path).splitlines():
        m = IDIOM_KEY_RE.match(line.strip())
        if m:
            rows.append((m.group(2).upper(), m.group(3).strip()))
    return rows


def parse_idiom_dispositions(path):
    """[(n, status, target)] from a dispositions file, or (None, errors)."""
    rows, errs = [], []
    for line in read(path).splitlines():
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        m = IDIOM_DISP_RE.match(t)
        if not m:
            errs.append(f"{os.path.basename(path)}: malformed disposition: {t[:90]!r}")
            continue
        rows.append((int(m.group(1)), m.group(2).upper(), (m.group(3) or "").strip()))
    return rows, errs


def _idiom_audit_span_ok(span, target):
    """True when the verbatim English span occurs in the target.

    Typography and emphasis are presentation; the words are the claim.
    """
    nspan = _idiom_norm(span)
    ntarget = _idiom_norm(target)
    if len(nspan) < 3 or not ntarget:
        return False
    return bool(re.search(r"(?<!\w)" + re.escape(nspan) + r"(?!\w)", ntarget))


def _idiom_pin_lines(brief):
    """Numbered [Rn] rulings that pin an English rendering, with the literal.

    Polarity is the same idea as a QG pin: a quote introduced by a negative
    marker ("never", "avoid", "rather than") is the form to avoid, not a pin.
    A pin needs a positive governing verb, so a ruling that merely quotes a bad
    rendering cannot certify it. Polarity is read from the nearest marker, so
    'never use X; write Y' pins Y and forbids X.
    """
    polarity = re.compile(
        r"\b(never|avoid|do not|don't|not|rather than|instead of|no"
        r"|keep|keeps|use|uses|render|renders|rendered as|write|writes|spell|spells"
        r"|call|calls|say|says|must|exactly|stays|retained|preserve|pinned|fixed)\b", re.I)
    negative = {"never", "avoid", "do not", "don't", "not", "rather than",
                "instead of", "no"}
    # A negative construction governs the quote even when a positive verb sits
    # inside it ("never use X"), so read the nearest clause and let a negative
    # marker within a short window win. A semicolon starts a new decision:
    # "never use X; write Y" forbids X and pins Y.
    neg_near = re.compile(
        r"\b(?:never|avoid|do not|don't|not|rather than|instead of|no)\b[^.;]{0,25}$",
        re.I)
    out = []
    for rid, line, waived in ruling_ids(brief):
        if waived:
            continue
        for m in QUOTED_LITERAL_RE.finditer(line):
            lit = (m.group(1) or m.group(2) or "").strip()
            if not lit:
                continue
            before = line[max(0, m.start() - 100):m.start()]
            clause = re.split(r"[.;]", before)[-1]
            if neg_near.search(clause):
                continue
            marks = list(polarity.finditer(clause))
            if not marks or marks[-1].group(1).lower() in negative:
                continue
            if not _pin_specific(lit):
                continue
            out.append((rid, lit))
    return out


def _critique_entries_with_numbers(path):
    """[(pn, category, body)] for every P entry, keeping the number."""
    out = []
    for line in read(path).splitlines():
        m = re.match(r"^P(\d+)\s*\|\s*([^|]+?)\s*\|\s*(.*)$", line.strip())
        if m:
            out.append((int(m.group(1)), m.group(2).strip(), m.group(3).strip()))
    return out


def _entry_matches_span(body, span):
    """True when a critique entry's quoted English span and an audit span name
    the same words (either may carry the other's context)."""
    q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', body)
    return bool(q) and _idiom_match(q.group(1), span)


def compute_idiom_dispositions(audit_rows, critique, brief, questions):
    """Map every audit finding to FIXED|Pn, RULED|Qn/Rn, or OPEN.

    Deterministic; no model judgement. A QG or brief pin outranks a polish
    entry (the pin is the approved requirement). An audit tag claims its
    finding only when the entry's quoted span also names it: a stale tag
    left by a renumbered audit must not close a finding it does not address.
    Otherwise the first quoted English span in any entry is matched.
    """
    qg = qg_pinned_literals(read(questions)) if questions else []
    pins = _idiom_pin_lines(brief) if brief else []
    entries = _critique_entries_with_numbers(critique) if critique else []
    out = []
    for n, span, _source, _verdict, _reason, _direction in audit_rows:
        hit = next(((qn, lit) for qn, lit in qg if _idiom_match(span, lit)), None)
        if hit:
            out.append((n, "RULED", f"Q{hit[0]:02d}"))
            continue
        hit = next(((rid, lit) for rid, lit in pins if _idiom_match(span, lit)), None)
        if hit:
            out.append((n, "RULED", f"R{hit[0]}"))
            continue
        tagged = next((pn for pn, _cat, body in entries
                       if n in [int(x) for x in IDIOM_TAG_RE.findall(body)]
                       and _entry_matches_span(body, span)), None)
        if tagged is not None:
            out.append((n, "FIXED", f"P{tagged}"))
            continue
        hit = next((pn for pn, _cat, body in entries if _entry_matches_span(body, span)), None)
        if hit is not None:
            out.append((n, "FIXED", f"P{hit}"))
            continue
        out.append((n, "OPEN", ""))
    return out


def _audit_header(path):
    """Key/value header lines before the '---' separator of an audit file."""
    head = {}
    for line in read(path).splitlines():
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$", line.strip())
        if m:
            head.setdefault(m.group(1).lower(), []).append(m.group(2).strip())
    return head


def _audit_fixture_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "idiom")


def check_idiom_calibration(verdicts, key, target, label="calibration"):
    """Score one judge's audit output against a fixture key.

    Returns (errors, stats). Every planted fault must be found; every finding
    must match a key row, and a finding that matches a CONTROL is a false
    positive. The fixture is the only text in play, so precision is exact.
    """
    rows, errs = parse_idiom_audit(verdicts)
    key_rows = parse_idiom_key(key)
    if not key_rows:
        errs.append(f"{os.path.basename(key)}: no K<nn>|FAULT|span or K<nn>|CONTROL|span rows")
    target_text = read(target)
    for n, span, _src, _v, _r, _d in rows:
        if not _idiom_audit_span_ok(span, target_text):
            errs.append(f"{label}: IDIOM{n:02d} span is not in the fixture target: {span[:70]!r}")
    faults = [s for k, s in key_rows if k == "FAULT"]
    controls = [s for k, s in key_rows if k == "CONTROL"]
    found = [f for f in faults
             if any(_idiom_match(f, span) for _n, span, _s, _v, _r, _d in rows)]
    missed = [f for f in faults if f not in found]
    false_pos = []
    for n, span, _s, _v, _r, _d in rows:
        if any(_idiom_match(span, c) for c in controls):
            false_pos.append((n, span, "control"))
        elif not any(_idiom_match(span, f) for f in faults):
            false_pos.append((n, span, "not in key"))
    for f in missed:
        errs.append(f"{label}: missed planted fault: {f[:70]!r}")
    for n, span, why in false_pos:
        errs.append(f"{label}: false positive (IDIOM{n:02d}, {why}): {span[:70]!r}")
    return errs, {"faults": len(faults), "found": len(found),
                  "controls": len(controls), "false_positives": len(false_pos)}


def cmd_idiom_calib(argv):
    """idiom-calib <verdicts> <key> <target> [--label NAME]

    Deterministic calibration scoring for one judge. Exit 2 on a failed
    calibration (a missed fault or a false positive), so a phase never writes a
    gating audit from a judge whose recall is unmeasured."""
    ap = argparse.ArgumentParser(prog="scores.py idiom-calib")
    ap.add_argument("verdicts")
    ap.add_argument("key")
    ap.add_argument("target")
    ap.add_argument("--label", default="calibration")
    a = ap.parse_args(argv)
    errs, stats = check_idiom_calibration(a.verdicts, a.key, a.target, a.label)
    if errs:
        print(f"idiom-calib FAIL: {a.label}: {stats['found']}/{stats['faults']} faults, "
              f"{stats['false_positives']} false positive(s)")
        for e in errs:
            print("  - " + e)
        sys.exit(2)
    print(f"idiom-calib PASS: {a.label}: {stats['found']}/{stats['faults']} faults, "
          f"{stats['controls']} control(s), 0 false positives")


def check_idiom_merge(target, verdict_paths):
    """Validate and union judge outputs. Returns (rows, errors).

    Every span must occur in the target: a finding on text that is not there
    cannot be fixed or pinned, so it rejects that judge's whole output rather
    than entering the audit as an unactionable line.
    """
    target_text = read(target)
    rows, errs = [], []
    for path in verdict_paths:
        judge_rows, jerrs = parse_idiom_audit(path)
        errs.extend(jerrs)
        # A judge must say something: no rows and no NO-ISSUES is a truncated
        # output, not a clean audit, and must not be read as "nothing found".
        if not judge_rows and not re.search(r"(?mi)^\s*NO-ISSUES\s*$", read(path)):
            errs.append(f"{os.path.basename(path)}: no IDIOM findings and no NO-ISSUES line")
        for n, span, source, verdict, reason, direction in judge_rows:
            if not _idiom_audit_span_ok(span, target_text):
                errs.append(f"{os.path.basename(path)}: IDIOM{n:02d} span not found in "
                            f"the target: {span[:70]!r}")
                continue
            # Dedup by containment, not only by exact text: two judges commonly
            # quote one fault at different lengths ("showed themselves indolent"
            # inside "showed themselves indolent rather than fiery"), because
            # each chose its own shortest span. Keeping both would ask polish to
            # fix one fault twice and inflate the findings count. The first
            # judge to report it wins, so roster order decides.
            if any(_idiom_match(span, prior[0]) for prior in rows):
                continue
            rows.append((span, source, verdict, reason, direction))
    return rows, errs


def cmd_idiom_merge(argv):
    """idiom-merge <target> <out> <verdicts>...

    Union the judges' findings by normalised span and write the body of the
    audit (no header; the phase writes that). Exit 2 when any judge's output is
    malformed or cites a span the target does not carry."""
    ap = argparse.ArgumentParser(prog="scores.py idiom-merge")
    ap.add_argument("target")
    ap.add_argument("out")
    ap.add_argument("verdicts", nargs="+")
    a = ap.parse_args(argv)
    rows, errs = check_idiom_merge(a.target, a.verdicts)
    if errs:
        print("idiom-merge FAIL:")
        for e in errs:
            print("  - " + e)
        sys.exit(2)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        if not rows:
            f.write("NO-ISSUES\n")
        for i, (span, source, verdict, reason, direction) in enumerate(rows, 1):
            f.write(f"IDIOM{i:02d}|{span}|{source}|{verdict}|{reason}|{direction}\n")
    print(f"idiom-merge: {len(rows)} finding(s) from {len(a.verdicts)} judge run(s) -> {a.out}")


def cmd_idiom_link(argv):
    """idiom-link <audit> <critique> <brief> --out <dispositions> [--questions Q]

    Deterministic disposition of every audit finding: FIXED by a polish entry,
    RULED by an approved QG or brief pin, or OPEN. OPEN is a finding nothing
    has closed; the critique phase appends it and publish refuses it."""
    ap = argparse.ArgumentParser(prog="scores.py idiom-link")
    ap.add_argument("audit")
    ap.add_argument("critique")
    ap.add_argument("brief")
    ap.add_argument("--questions")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows, errs = parse_idiom_audit(a.audit)
    if errs:
        for e in errs:
            print("idiom-link: " + e, file=sys.stderr)
        sys.exit(2)
    # A clean audit legitimately has no rows; `idiom-merge` writes NO-ISSUES
    # so an empty file is distinguishable from a truncated one.
    if not rows and not re.search(r"(?mi)^\s*NO-ISSUES\s*$", read(a.audit)):
        print(f"idiom-link: no IDIOM rows and no NO-ISSUES in {a.audit}", file=sys.stderr)
        sys.exit(2)
    disp = compute_idiom_dispositions(rows, a.critique, a.brief, a.questions)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for n, status, target in disp:
            f.write(f"IDIOM{n:02d}|{status}|{target}\n")
    counts = Counter(s for _n, s, _t in disp)
    print(f"idiom-link: {counts.get('FIXED', 0)} fixed, {counts.get('RULED', 0)} ruled, "
          f"{counts.get('OPEN', 0)} open -> {a.out}")
    if counts.get("OPEN"):
        print("  open: " + ", ".join(f"IDIOM{n:02d}" for n, s, _t in disp if s == "OPEN"))


def check_idiom_gate(audit, dispositions, critique, brief, questions, candidate,
                     polished, fixlog):
    """Errors that block publication of a polished text against its audit.

    This is the hard gate: the audit must be fresh and calibrated, every
    finding must be closed, a FIXED span must be gone and logged, and a RULED
    span must still be present (a deliberate keep, not a silent rewrite).
    """
    errs = []
    rows, aerrs = parse_idiom_audit(audit)
    errs.extend(aerrs)
    # A clean audit is a valid outcome, but only when the merged body says so:
    # an empty file could be a truncated judge run and must not publish.
    if not rows and not re.search(r"(?mi)^\s*NO-ISSUES\s*$", read(audit)):
        return [f"{os.path.basename(audit)}: no audit findings and no NO-ISSUES"]
    head = _audit_header(audit)
    def one(key):
        return (head.get(key) or [""])[0]
    cand_text = read(candidate)
    if one("target-sha") != _sha256(candidate):
        errs.append("audit is stale: target-sha does not match the candidate")
    prompt = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "prompts", "idiom-audit.md")
    if one("prompt-sha") != _sha256(prompt):
        errs.append("audit is stale: the idiom-audit prompt changed since it ran")
    fx = _audit_fixture_dir()
    for key, fname in (("calib-sha", "calib.md"), ("calib-key-sha", "calib.key"),
                       ("regression-sha", "regression.md"),
                       ("regression-key-sha", "regression.key")):
        if one(key) != _sha256(os.path.join(fx, fname)):
            errs.append(f"audit is stale: {fname} changed since calibration ran")
    judges = head.get("judge") or []
    if len(judges) < 2:
        errs.append(f"audit carries {len(judges)} judge(s); two independent judges are required")
    for j in judges:
        if (head.get("calib") or []).count(f"{j} PASS") == 0:
            errs.append(f"judge {j} has no PASS calibration record")
        if (head.get("regression") or []).count(f"{j} PASS") == 0:
            errs.append(f"judge {j} has no PASS regression record")
    for n, span, _src, _v, _r, _d in rows:
        if not _idiom_audit_span_ok(span, cand_text):
            errs.append(f"IDIOM{n:02d}: the audited span is not in the candidate: {span[:60]!r}")
    # Recompute rather than trust the file: a changed critique or question set
    # makes the recorded disposition stale, and the gate must see that.
    recomputed = compute_idiom_dispositions(rows, critique, brief, questions)
    recorded, derrs = parse_idiom_dispositions(dispositions)
    errs.extend(derrs)
    rec = {}
    for n, status, target in recorded:
        if n in rec:
            errs.append(f"IDIOM{n:02d}: duplicate disposition")
            continue
        rec[n] = (status, target)
    expected = {n: (status, target) for n, status, target in recomputed}
    for n in sorted(set(rec) | set(expected)):
        if n not in rec:
            errs.append(f"IDIOM{n:02d}: no recorded disposition")
        elif n not in expected:
            errs.append(f"IDIOM{n:02d}: disposition names an audit id that does not exist")
        elif rec[n] != expected[n]:
            errs.append(f"IDIOM{n:02d}: recorded {rec[n][0]}|{rec[n][1]} but the "
                        f"critique/brief/questions say {expected[n][0]}|{expected[n][1]}")
    pol = read(polished)
    log = read(fixlog)
    pnums = {int(m.group(1)) for m in
             (re.match(r"^\s*\**\s*P(\d+)\b", line) for line in log.splitlines()) if m}
    entries = {pn: (cat, body) for pn, cat, body in _critique_entries_with_numbers(critique)}
    for n, span, _src, _v, _r, _d in rows:
        status, target = expected.get(n, ("OPEN", ""))
        if status == "OPEN":
            errs.append(f"IDIOM{n:02d}: OPEN - no polish entry and no approved pin: {span[:60]!r}")
            continue
        if status == "RULED":
            if not _idiom_audit_span_ok(span, pol):
                errs.append(f"IDIOM{n:02d}: RULED by {target} but the span is gone from the "
                            f"polished text (a pin is a keep, not a rewrite): {span[:60]!r}")
            continue
        try:
            pn = int(target.lstrip("P"))
        except ValueError:
            errs.append(f"IDIOM{n:02d}: bad FIXED target {target!r}")
            continue
        if pn not in entries:
            errs.append(f"IDIOM{n:02d}: FIXED by {target}, but that entry is not in the critique")
            continue
        # Verify the finding's own span, not the entry's quote: when a mapping
        # is wrong the wrong string gets checked and the gate passes vacuously.
        if _idiom_audit_span_ok(span, pol):
            errs.append(f"IDIOM{n:02d}: FIXED by {target} but the audited span survives "
                        f"in the polished text: {span[:60]!r}")
        if pn not in pnums:
            errs.append(f"IDIOM{n:02d}: {target} has no FIXLOG entry")
    # An audit tag on a P entry must name a real finding.
    valid = {n for n, _s, _src, _v, _r, _d in rows}
    for pn, _cat, body in _critique_entries_with_numbers(critique):
        for tag in IDIOM_TAG_RE.findall(body):
            if int(tag) not in valid:
                errs.append(f"P{pn}: tags unknown audit id IDIOM{int(tag):02d}")
    return errs


def cmd_idiom_gate(argv):
    """idiom-gate --audit A --dispositions D --critique C --brief B --questions Q
                  --candidate BASE --polished P --fixlog F

    The publication gate for the idiom audit. Exit 2 on any failure; publish
    refuses the text. No model call, no heuristics beyond the recorded rules.
    """
    ap = argparse.ArgumentParser(prog="scores.py idiom-gate")
    ap.add_argument("--audit", required=True)
    ap.add_argument("--dispositions", required=True)
    ap.add_argument("--critique", required=True)
    ap.add_argument("--brief", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--polished", required=True)
    ap.add_argument("--fixlog", required=True)
    a = ap.parse_args(argv)
    errs = check_idiom_gate(a.audit, a.dispositions, a.critique, a.brief,
                            a.questions, a.candidate, a.polished, a.fixlog)
    if errs:
        print("idiom-gate FAIL:")
        for e in errs:
            print("  - " + e)
        sys.exit(2)
    rows, _ = parse_idiom_audit(a.audit)
    print(f"idiom-gate PASS: {len(rows)} finding(s), all closed")


def check_idiom_closure(audit, critique, brief, questions):
    """Audit-specific errors for a critique list: OPEN findings and bad tags.

    Separate from the general format checks so the critique phase can keep the
    old contract (format problems warn) while an unclosed audit finding is
    fatal: the approved list is the only way a finding gets fixed.
    """
    arows, errs = parse_idiom_audit(audit)
    if not arows and not re.search(r"(?mi)^\s*NO-ISSUES\s*$", read(audit)):
        errs.append(f"{os.path.basename(audit)}: no audit findings and no NO-ISSUES")
        return errs
    if not arows:
        return errs
    disp = compute_idiom_dispositions(arows, critique, brief, questions)
    for n, status, _target in disp:
        if status == "OPEN":
            errs.append(f"IDIOM{n:02d}: OPEN - no polish entry closes the audit "
                        f"finding and no approved pin rules it")
    valid = {n for n, _s, _src, _v, _r, _d in arows}
    for pn, _cat, body in _critique_entries_with_numbers(critique):
        for tag in IDIOM_TAG_RE.findall(body):
            if int(tag) not in valid:
                errs.append(f"P{pn}: tags unknown audit id IDIOM{int(tag):02d}")
    return errs


def cmd_idiom_closure(argv):
    """idiom-closure <audit> <critique> <brief> [--questions Q]

    Exit 2 when any audit finding is OPEN or a critique entry tags an unknown
    audit id. Called by the critique phase after the generic format check, so
    format problems still warn while an unclosed finding cannot be approved.
    """
    ap = argparse.ArgumentParser(prog="scores.py idiom-closure")
    ap.add_argument("audit")
    ap.add_argument("critique")
    ap.add_argument("brief")
    ap.add_argument("--questions")
    a = ap.parse_args(argv)
    errs = check_idiom_closure(a.audit, a.critique, a.brief, a.questions or "")
    if errs:
        print("idiom-closure FAIL:")
        for e in errs:
            print("  - " + e)
        sys.exit(2)
    print("idiom-closure PASS: every audit finding is closed")


def check_idiom_inventory(brief, inventory_paths):
    """Cross-check the brief's idiom decisions against the digests' Appendix C.

    Returns a list of errors. The check is dormant when no digest carries an
    inventory (legacy runs); a digest that prints the Appendix C heading but no
    parseable row is a fault, not silence.
    """
    errs = []
    digest_rows = []
    for p in inventory_paths:
        rows = parse_idiom_inventory(p)
        if not rows and re.search(r"Appendix C", read(p), re.I):
            errs.append(f"{os.path.basename(p)}: Appendix C is present but has no "
                        f"parseable 'FR: ... | LITERAL: ... | TRAP: ... | KIND: ...' row")
        digest_rows.extend((p, r[0]) for r in rows)
    if not digest_rows:
        if not errs:
            print("check-brief: no idiom inventory in the digest(s); idiom decisions skipped")
        return errs
    decisions = parse_idiom_decisions(brief)
    if decisions is None:
        return errs + [f"missing '## Idiom decisions'; the digests list {len(digest_rows)} idiom row(s)"]
    if not decisions:
        return errs + ["'## Idiom decisions' has no rows"]
    brief_rows = []
    for fr, dec, en, note in decisions:
        nfr = _idiom_norm(fr)
        if not nfr:
            errs.append("idiom row with no FR snippet")
            continue
        if any(nfr == seen for seen, _fr in brief_rows):
            errs.append(f"duplicate idiom row: {fr[:60]!r}")
        brief_rows.append((nfr, fr))
        d = dec.strip().strip("*_ ").upper()
        if d not in ("PIN", "FREE", "LICENSE"):
            errs.append(f"{fr[:50]!r}: DECISION must be PIN, FREE or LICENSE (got {dec!r})")
            continue
        if d == "PIN":
            m = re.search(r'"([^"]+)"', en) or re.search(r"\u201c([^\u201d]+)\u201d", en)
            if not m:
                errs.append(f"{fr[:50]!r}: PIN needs EN in double quotes")
            else:
                lit = m.group(1).strip()
                tagged = [line for _rid, line, waived in ruling_ids(brief) if not waived]
                if not any(lit.lower() in line.lower() for line in tagged):
                    errs.append(f"{fr[:50]!r}: PIN {lit!r} appears in no numbered [Rn] decision")
        elif d == "FREE":
            if en.strip().strip("\"' ") not in ("", "-", "\u2013"):
                errs.append(f"{fr[:50]!r}: FREE must have EN '-' (got {en!r})")
        else:  # LICENSE
            inv = _brief_invention_rows(brief)
            hay = " || ".join(inv)
            m = re.search(r'"([^"]+)"', en)
            if not inv:
                errs.append(f"{fr[:50]!r}: LICENSE but the brief has no licensed-inventions table")
            elif not (_idiom_match(fr, hay) or (m and _idiom_match(m.group(1), hay))):
                errs.append(f"{fr[:50]!r}: LICENSE row is not in the licensed-inventions table")
    for p, dfr in digest_rows:
        if not any(_idiom_match(dfr, fr) for _n, fr in brief_rows):
            errs.append(f"{os.path.basename(p)}: idiom row not decided in the brief: {dfr[:70]!r}")
    for nfr, fr in brief_rows:
        if not any(_idiom_match(fr, dfr) for _p, dfr in digest_rows):
            errs.append(f"brief idiom row is not in either digest: {fr[:70]!r}")
    counts = Counter(dec.strip().strip("*_ ").upper() for _fr, dec, _en, _n in decisions)
    print(f"check-brief: {len(decisions)} idiom row(s): "
          f"{counts.get('PIN', 0)} PIN, {counts.get('FREE', 0)} FREE, "
          f"{counts.get('LICENSE', 0)} LICENSE")
    return errs


def cmd_check_brief(argv):
    """check-brief <brief>

    The brief is the machine's rule book. A binding decision with no [Rn] tag
    cannot be cited by a question, so no vote can fail it; a freshly drafted
    brief carried none at all, and `rulings` reported coverage of an empty set.
    Check the shape the coverage machinery needs before a person approves it.
    """
    ap = argparse.ArgumentParser(prog="scores.py check-brief")
    ap.add_argument("brief")
    ap.add_argument("--idiom-inventory", action="append", default=[], metavar="DIGEST",
                    help="a digest carrying Appendix C; repeat for each digest. "
                         "When present, every inventory row must have exactly one "
                         "PIN/FREE/LICENSE decision in the brief")
    a = ap.parse_args(argv)
    rows = ruling_ids(a.brief)
    errs = []
    if not rows:
        errs.append("no numbered decisions: expected '- [R1] <decision>' bullets")
    ids = [rid for rid, _line, _waived in rows]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errs.append("duplicate id(s): " + ", ".join(f"R{i}" for i in dup))
    if ids:
        missing = [i for i in range(1, max(ids) + 1) if i not in ids]
        if missing:
            errs.append("missing id(s): " + ", ".join(f"R{i}" for i in missing))
    for rid, line, _waived in rows:
        if not RULING_ID_RE.sub("", line, count=1).strip():
            errs.append(f"R{rid}: no decision text")
    bad = mark_rows_without_infer(a.brief)
    if bad:
        errs.append("MARK row(s) with no INFER: " + ", ".join(bad))
    if a.idiom_inventory:
        errs.extend(check_idiom_inventory(a.brief, a.idiom_inventory))
    if errs:
        print("check-brief: gaps:", file=sys.stderr)
        for e in errs:
            print("  " + e, file=sys.stderr)
        return 2
    print(f"check-brief: {len(rows)} numbered decision(s)")
    return 0


def cmd_terms_add_pins(argv):
    """terms-add-pins <brief> <terms>

    Append every PIN rendering from the brief's idiom table to the term list.
    A PIN the terms file does not carry is a brief decision nothing enforces,
    so the append is mandatory and idempotent.
    """
    ap = argparse.ArgumentParser(prog="scores.py terms-add-pins")
    ap.add_argument("brief")
    ap.add_argument("terms")
    a = ap.parse_args(argv)
    rows = parse_idiom_decisions(a.brief) or []
    pins = []
    for fr, dec, en, _note in rows:
        if dec.strip().strip("*_ ").upper() != "PIN":
            continue
        m = re.search(r'"([^"]+)"', en) or re.search(r"\u201c([^\u201d]+)\u201d", en)
        if not m or not m.group(1).strip():
            print(f"terms-add-pins: PIN row has no quoted EN rendering: {fr[:60]!r}",
                  file=sys.stderr)
            sys.exit(2)
        pins.append(m.group(1).strip())
    lines = [line for line in read(a.terms).splitlines() if line.strip()]
    have = {_idiom_norm(line) for line in lines}
    added = []
    for pin in pins:
        if _idiom_norm(pin) not in have:
            lines.append(pin)
            have.add(_idiom_norm(pin))
            added.append(pin)
    os.makedirs(os.path.dirname(a.terms) or ".", exist_ok=True)
    with open(a.terms, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    print(f"terms-add-pins: {len(added)} added, {len(pins) - len(added)} already present")


def cmd_check_audience(argv):
    """check-audience <brief> <audience>

    An audience note is an input, not a suggestion: if it is attached to the
    brief call, the brief must carry a numbered decision that says who the
    translation is for and what that changes. A note nobody cites is a silent
    input, and every downstream check can pass while the register ignores it.
    """
    ap = argparse.ArgumentParser(prog="scores.py check-audience")
    ap.add_argument("brief")
    ap.add_argument("audience")
    a = ap.parse_args(argv)
    if not os.path.exists(a.audience):
        print(f"check-audience: missing audience note: {a.audience}", file=sys.stderr)
        return 2
    rows = ruling_ids(a.brief)
    # The decision must be labelled Audience at the start of the decision text,
    # not merely mention the word somewhere (a waived Audience decision next to
    # an unrelated ruling that says "audience:" used to count as a live pin).
    live = []
    waived_rids = []
    empty_rids = []
    for rid, line, waived in rows:
        body = RULING_ID_RE.sub("", line, count=1)
        mm = re.match(r"^\s*[-*]\s*\*{0,2}\s*audience\s*:\s*(.*)$", body, re.I)
        if not mm:
            continue
        if waived:
            waived_rids.append(rid)
            continue
        if not mm.group(1).strip().strip("*").strip():
            empty_rids.append(rid)
            continue
        live.append((rid, line))
    if not live:
        print("check-audience: gaps:", file=sys.stderr)
        if waived_rids:
            print("  the Audience decision is waived; an attached note is binding",
                  file=sys.stderr)
        elif empty_rids:
            print("  the Audience decision has no consequence; state the reader and what changes",
                  file=sys.stderr)
        else:
            print("  no numbered Audience decision; add '- [Rn] Audience: <who>; <consequence>'",
                  file=sys.stderr)
        print("  fix: state the target reader and the consequence for register",
              file=sys.stderr)
        return 2
    rid, _line = live[0]
    print(f"check-audience: R{rid} pins the audience")
    return 0


def cmd_rulings_check(argv):
    """rulings-check <brief> <questions> [--binding F] [--terms F]

    Every decision line in the brief must be reachable from a check: a dedicated
    question, a binding-glossary entry, or a terms entry. a pilot run's hangar ruling had
    none of the three, so all three judges passed the catch-all Q11 without ever
    looking at it. Fail closed: an unenforced ruling is a silent gap, and a ruling
    that genuinely needs no check must say "waived: <reason>"."""
    ap = argparse.ArgumentParser(prog="scores.py rulings-check")
    ap.add_argument("brief")
    ap.add_argument("questions")
    ap.add_argument("--binding")
    ap.add_argument("--terms")
    ap.add_argument("--publish-list")
    ap.add_argument("--inventions")
    ap.add_argument("--idiom-dispositions",
                    help="the audit's dispositions file: a RULED|Rn row is the "
                         "check for a keep-pin ruling (idiom-gate enforces it)")
    a = ap.parse_args(argv)
    pins = ""
    for p in (a.binding, a.terms, a.inventions):
        if p and os.path.exists(p):
            pins += read(p) + "\n"
    gap = uncovered_rulings(a.brief, read(a.questions), pins,
                            publish_scoped(getattr(a, "publish_list", None)),
                            a.idiom_dispositions or "")
    errs = []
    if gap:
        errs.append("brief decisions no question cites:")
        for rid, line in gap:
            errs.append(f"  R{rid}: " + line[:150])
        errs.append("  fix: add a QG question ending '(R<n>)', or mark the line "
                    "'waived: <reason>' in the brief")

    # A MARK decision keeps a French word, so the reader must still be able to
    # understand something without a translation. The note is an intention; INFER
    # is the obligation, and the reader probe is what tests it.
    no_infer = mark_rows_without_infer(a.brief)
    if no_infer:
        errs.append("reader-bridge MARK rows with no INFER column:")
        for src in no_infer:
            errs.append(f"  {src}: add '| INFER: <what the reader must still understand> |'")
        errs.append("  fix: a MARK row must state the inference it preserves; "
                    "the reader probe is generated from it")

    # A cited ruling is not a tested ruling: the question has to name the pinned
    # rendering, or a rewrite of the requirement (Mister -> Monsieur) passes.
    publish = publish_scoped(getattr(a, "publish_list", None))
    unquoted = unquoted_rulings(a.brief, read(a.questions), pins, publish)
    if unquoted:
        errs.append("rulings a question cites but does not quote:")
        for rid, lit, line in unquoted:
            errs.append(f"  R{rid}: cites it, never mentions \"{lit}\"")
        errs.append("  fix: quote the pinned rendering in the citing question, or "
                    "drop the citation if the question does not test the ruling")

    # A quoted English rendering stated in prose is a rule the questions cannot
    # cite, so nothing can fail it. an earlier run shipped "Monsieur Beaumont" that way.
    terms_text = read(a.terms) if getattr(a, "terms", None) else ""
    untagged = untagged_pinned_literals(a.brief, terms_text)
    if untagged:
        errs.append("pinned renderings stated in brief prose, with no [Rn] tag:")
        for lit, line in untagged:
            errs.append(f"  \"{lit}\": " + line[:120])
        errs.append("  fix: move it into a tagged ruling and cite that ruling "
                    "from a question, or add the literal to terms.txt")

    if errs:
        print("rulings-check: gaps:", file=sys.stderr)
        for e in errs:
            print(e, file=sys.stderr)
        return 2
    for line in untagged_prose_rules(a.brief)[:5]:
        print(f"rulings-check: note (advisory, prose rule with no tag): {line[:110]}")
    print("rulings-check: every brief decision has a check")
    return 0


def cmd_inventions_check(argv):
    """inventions-check <table> <glossary> [--brief B] [--hear DIR] [--hear-min N]

    Fail unless the pinned table names every glossary item marked invent, exactly
    once, with a pinned English rendering that is not the source, a sound and a
    joke account, and a stated mechanism that the evidence supports:

      homophone - the name hides a DIFFERENT English phrase. Requires JOKE PHRASE
                  and a blind hearing pass: readers who see only the name must
                  say that phrase. No phrase, or no hearing evidence, is a
                  refusal. This is what stops a model asserting its own pun.
      blend     - the name is a portmanteau of words that are visibly written in
                  it ("Hamsterdam" / hamster + Amsterdam). Checked mechanically.
      free      - a licensed free invention with no sound claim. Allowed only
                  when the brief says 'Inventions policy: license-pun'.

    The phonetic SCORE is advisory: it is printed and recorded, never used to
    decide what a name is.
    """
    ap = argparse.ArgumentParser(prog="scores.py inventions-check")
    ap.add_argument("table")
    ap.add_argument("glossary")
    ap.add_argument("--brief", help="read 'Inventions policy:' from this brief")
    ap.add_argument("--hear", help="directory of blind HEAR verdicts")
    ap.add_argument("--hear-min", type=int, default=0,
                    help="readers who must hear the joke (default: 1, or 2 with 3+)")
    a = ap.parse_args(argv)
    policy = inventions_policy(a.brief)
    if not os.path.exists(a.table):
        print(f"missing inventions table: {a.table}", file=sys.stderr)
        sys.exit(2)
    want = invented_sources(a.glossary)
    rows = parse_inventions(a.table)
    if not want:
        print("glossary marks no item as invent; no table needed", file=sys.stderr)
        sys.exit(2)
    if a.hear:
        njudges = len(glob.glob(os.path.join(a.hear, "s*-j*.md")))
        hmin = a.hear_min or (2 if njudges >= 3 else 1)
    else:
        hmin = a.hear_min
    errs = []
    if not rows:
        errs.append("table has no data rows")
    seen, seen_pin = {}, {}
    for idx, r in enumerate(rows, 1):
        src = r["source"]
        seen[src] = seen.get(src, 0) + 1
        if not src:
            errs.append("empty SOURCE cell")
        for col in ("pinned", "sound", "joke"):
            if len(r[col]) < 6:
                errs.append(f"{src or '?'}: {col.upper()} is empty or too thin")
        pin = r["pinned"]
        phrase = r.get("joke_phrase") or ""
        declared = norm_mechanism(r.get("policy"))
        mech = declared or infer_mechanism(phrase, pin)
        if not mech:
            errs.append(f"{src}: MECHANISM must be one of {', '.join(MECHANISMS)}")
            continue
        if mech == "free" and policy != "license-pun":
            errs.append(
                f"{src}: MECHANISM free needs 'Inventions policy: license-pun' in the brief;"
                " otherwise the name must be a hearable pun or a visible blend")
        if mech == "blend":
            if not phrase or phrase.strip() == "-":
                errs.append(f"{src}: blend needs JOKE PHRASE (the words fused in the name)")
            elif not blend_covers(pin, phrase):
                errs.append(
                    f"{src}: blend claims {phrase!r} but the name does not contain every "
                    "content word of it")
            else:
                stray = blend_provenance(pin, phrase, src)
                if stray:
                    errs.append(
                        f"{src}: blend word(s) not found in the source name: {stray!r} - a "
                        "blend must fuse the source's own material; a fresh English name is "
                        "'free' and needs the policy")
        if mech == "homophone":
            problem = ""
            if not phrase or phrase.strip() == "-":
                problem = "homophone needs JOKE PHRASE (the English words a reader hears)"
            elif self_joke(dict(candidate=pin, joke_phrase=phrase)):
                problem = "JOKE PHRASE repeats the name; that is not a homophone"
            if problem:
                errs.append(f"{src}: {problem}")
            elif not a.hear:
                errs.append(
                    f"{src}: homophone is not hearing-tested (pass --hear <verdict dir>)")
            else:
                skip = False
                man = os.path.join(a.hear, "manifest.tsv")
                if os.path.exists(man):
                    owner = ""
                    for line in read(man).splitlines():
                        parts = line.split("\t")
                        if len(parts) == 2 and parts[0] == f"s{idx}":
                            owner = parts[1].strip()
                    if owner and owner != src:
                        errs.append(
                            f"{src}: hearing verdicts at s{idx} belong to {owner!r}; "
                            "re-run the invent phase so the table and the test agree")
                        skip = True
                if not skip:
                    heard, ok = [], 0
                    for path in sorted(glob.glob(os.path.join(a.hear, f"s{idx}-j*.md"))):
                        m = HEAR_RE.search(read(path))
                        if not m:
                            continue
                        got = m.group(1).strip()
                        heard.append(got)
                        if heard_match(got, phrase):
                            ok += 1
                    if ok < hmin:
                        errs.append(
                            f"{src}: no reader heard {phrase!r} in {pin!r} "
                            f"({ok}/{len(heard)}: {', '.join(repr(h) for h in heard) or 'no verdicts'})")
        if WEAK_SOUND_RE.search(r["sound"] + " " + r["joke"]) and mech != "free":
            errs.append(
                f"{src}: SOUND admits there is no usable match; declare MECHANISM free "
                "(with a license-pun brief) rather than calling it a homophone")
        if pin and _norm_term_text(pin).lower() == _norm_term_text(src).lower():
            errs.append(f"{src}: PINNED ENGLISH is the source itself (a calque)")
        seen_pin[pin.lower()] = seen_pin.get(pin.lower(), 0) + 1
    for k, n in seen.items():
        if n > 1:
            errs.append(f"{k}: listed {n} times")
    for k, n in seen_pin.items():
        if k and n > 1:
            errs.append(f"pinned name '{k}' used {n} times")
    for src in want:
        if src not in seen:
            errs.append(f"{src}: marked invent in the glossary but missing from the table")
    for src in seen:
        if src not in want:
            errs.append(f"{src}: not marked invent in the glossary")
    if errs:
        print("inventions-check: table is not publishable:", file=sys.stderr)
        for e in errs:
            print(f"  {e}", file=sys.stderr)
        sys.exit(2)
    mechs = {}
    for r in rows:
        m = norm_mechanism(r.get("policy")) or infer_mechanism(
            r.get("joke_phrase"), r["pinned"])
        mechs[m] = mechs.get(m, 0) + 1
    shown = ", ".join(f"{k} {v}" for k, v in sorted(mechs.items()))
    print(f"inventions complete: {len(rows)} pinned name(s) ({shown})")
    if mechs.get("free", 0) == len(rows):
        print("inventions-check: note - every row is a free invention; no name "
              "makes a sound claim", file=sys.stderr)


def cmd_calib(argv):
    """calib <questions> <calib-dir> <KEY.md> [align-dir] [--binding G] [--cand D]

    The gate must catch every planted mutant by a MAJORITY of judges, by the
    sentence-coverage check when an align dir is given, or by a dropped
    article-bearing binding name (a deterministic check - a judge cannot be
    trusted to notice every dropped article). The unmutated parent must not fail
    by a majority, must cover every sentence and must keep every binding name.
    A lone dissent on the parent is reported but is not a false positive (rank
    re-gates lone dissents)."""
    qpath, cdir, keypath = argv[:3]
    adir = None
    binding_path = None
    cand_dir = None
    rest = list(argv[3:])
    i = 0
    while i < len(rest):
        if rest[i] == "--binding" and i + 1 < len(rest):
            binding_path = rest[i + 1]; i += 2
        elif rest[i] == "--cand" and i + 1 < len(rest):
            cand_dir = rest[i + 1]; i += 2
        else:
            adir = rest[i]; i += 1
    names_keep = binding_article_names(binding_path)
    qs = parse_questions(qpath)
    key = load_key(keypath)
    names = sorted({f.split("--")[0] for f in os.listdir(cdir) if "--" in f and f.endswith(".md")})
    if not names:
        sys.exit("no calib judge outputs in " + cdir)
    # Every mutant named in KEY must have been judged. Otherwise the denominator
    # shrinks to whatever verdict files happen to exist and calib can report a
    # PASS having never exercised a fault it was meant to prove (earlier runs generated
    # M6-M8 but the calib loop only judged M1-M5, yet the report claimed all 8).
    # A KEY row marked "omitted" is not a planted mutant and needs no verdicts.
    key_ids = {n for n, d in key.items() if not key_omitted(d)}
    judged = {n for n in names if n != "parent"}
    unjudged = sorted(key_ids - judged)
    if unjudged:
        print("calib: KEY mutant(s) with no judge output: " + ", ".join(unjudged))
        sys.exit("CALIB FAIL: the mutant set is not fully judged - refusing to pass")
    ok = True
    illegal = []
    n_judges = len({j for name in names for j, _r, _p in gate_files(cdir, name)})
    majority = (n_judges // 2) + 1          # strict majority of N judges
    gate_caught = cov_caught = term_caught = cov_judged = 0
    # A KEY row marked "omitted" records a variant that is NOT a planted fault
    # (e.g. a licensed change, or a class with no gate question). Its verdicts may
    # still exist on disk, but it must not be counted as a mutant the gate has to
    # catch - otherwise a correct panel FAILS calibration on a non-fault.
    mut_names = [n for n in names
                 if n != "parent" and not (n in key and key_omitted(key[n]))]
    for name in names:
        if name != "parent" and name not in mut_names:
            continue
        status, fails, contested, detail = gate_status(qs, gate_files(cdir, name))
        judges_no = sorted({j for votes in detail.values() for j, v, _ in votes if v == "no"})
        cov = alignment_status(adir, name) if adir else {}
        covstr = ("cov=" + ",".join(f"S{n}x{len(js)}" for n, js in cov.items())) if adir else ""
        lost = []
        if names_keep and cand_dir:
            cpath = os.path.join(cand_dir, name + ".md")
            if os.path.exists(cpath):
                text = read(cpath)
                lost = [n for n in names_keep if n.lower() not in text.lower()]
        termstr = ("names=" + ",".join(lost)) if lost else ("names=ok" if names_keep and cand_dir else "")
        if name == "parent":
            good = status != "FAIL" and not cov and not lost
            note = ("ok" if status == "PASS" and not cov and not lost
                    else ("lone dissent (ok)" if good else "FALSE POSITIVE"))
            print(f"parent: {status} (fails={fails} contested={contested}) {covstr} {termstr} {note}")
        else:
            by_gate = status == "FAIL" or len(judges_no) >= majority
            by_cov = bool(cov)
            by_names = bool(lost)
            caught = by_gate or by_cov or by_names
            good = caught
            gate_caught += int(by_gate)
            cov_caught += int(by_cov)
            term_caught += int(by_names)
            # Coverage is the rescue path for a fault the gate misses. The phase
            # skips it for mutants the gate already caught (24 of 59 calls on the
            # a small fixture run re-confirmed a recorded failure), so a mutant
            # the gate missed MUST have coverage verdicts - otherwise the miss is
            # "coverage was never asked", not "coverage found nothing".
            cov_absent = bool(name != "parent" and adir and not by_gate
                              and not gate_files(adir, name))
            if name != "parent" and adir and not by_gate:
                cov_judged += 1
            if cov_absent:
                good = False
            how = "+".join(x for x, f in (("gate", by_gate), ("coverage", by_cov),
                                          ("names", by_names)) if f) or "nobody"
            # The KEY row declares the channel meant to catch the mutant: 'coverage'
            # or a phrase from the gate question (stable across renumbering). It must
            # resolve to a real QG question; being caught by a different channel than
            # predicted is a note, an uncaught mutant is a miss.
            tag = expected_channel(key.get(name, ""))
            tagstr = f" expects={tag!r}" if tag else ""
            note = ""
            if cov_absent:
                note = " (coverage never judged this mutant; rerun calib)"
            if tag:
                chan, err = resolve_expect(qs, tag)
                if err:
                    # A KEY tag is a PREDICTION of which question fires, not
                    # evidence: `mutate` writes it and can name a phrase no
                    # question carries. An unresolvable tag does not weaken a
                    # catch that several judges reached independently, so it is
                    # a warning there. Where the catch is thin (one judge, or
                    # only the majority threshold) the prediction cannot be
                    # checked at all, and that stays fatal.
                    strong = len(judges_no) >= 2 or by_cov or by_names
                    if strong:
                        print(f"calib: note - {name}: {err}; the catch does not "
                              f"depend on it ({len(judges_no)}/{n_judges} judges)",
                              file=sys.stderr)
                    else:
                        illegal.append(f"{name}: {err}")
                elif chan == "coverage":
                    if not by_cov and by_gate:
                        note = " (tagged coverage; caught via gate)"
                elif not (chan in detail and any(v == "no" for _, v, _ in detail.get(chan, []))):
                    note = f" (tagged {tag!r} -> Q{chan:02d} did not fire; caught via {how})"
            print(f"{name}: {status} fails={fails or '-'} contested={contested or '-'} "
                  f"flagged-by={','.join(judges_no) or 'nobody'} ({len(judges_no)}/{n_judges}) {covstr} {termstr} "
                  f"caught-by={how}{tagstr} | {key.get(name, '?')}{'' if caught else '  <-- MISSED'}{note}")
        ok = ok and good
    if illegal:
        for u in illegal:
            print("calib: " + u)
        ok = False
    n_mut = len(mut_names)
    print(f"judges={n_judges} majority={majority}; mutants caught by gate {gate_caught}/{n_mut}"
          + (f"; coverage judged the {cov_judged} the gate missed and caught {cov_caught}"
             if adir and cov_judged else
             ("; coverage pass skipped - the gate caught every mutant" if adir else ""))
          + (f", by binding names {term_caught}/{n_mut}" if names_keep and cand_dir else ""))
    print("CALIB PASS: gate catches every mutant and passes the parent" if ok
          else "CALIB FAIL: do NOT trust the gate yet")
    sys.exit(0 if ok else 1)


def cmd_calib_gate_failed(argv):
    """calib-gate-failed <questions> <calib-dir> <alias>

    Exit 0 when the gate already caught this candidate (a majority of judges says
    No on some question). calib uses this to skip the coverage pass, which can
    only rescue a fault the gate missed."""
    qpath, cdir, alias = argv
    qs = parse_questions(qpath)
    files = gate_files(cdir, alias)
    status, _fails, _contested, detail = gate_status(qs, files)
    judges_no = {j for votes in detail.values() for j, v, _ in votes if v == "no"}
    n_judges = len({j for j, _r, _p in files})
    majority = (n_judges // 2) + 1
    return 0 if (status == "FAIL" or len(judges_no) >= majority) else 1


WAIVER_RE = re.compile(
    r"need not|not (?:be )?a homophone|where the (?:approved )?(?:inventions )?(?:table|row) says|"
    r"unless the (?:table|row)|license-pun|\bfree\b", re.I)


PINNED_ROW_RE = re.compile(r"^\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|.*?\|\s*([a-z-]+)\s*\|")


def policy_conflicts(questions_text, inventions_path):
    """Questions that demand a homophone the approved table does not claim.

    The inventions table is the approved artefact. If it pins a name as
    `license-pun` or `free`, no question may require a homophone for it: a judge
    reading the question literally must vote No, and the candidate is contested
    forever. An earlier run lost two rounds to exactly that.
    """
    if not inventions_path or not os.path.exists(inventions_path):
        return []
    soft = {}
    for line in read(inventions_path).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6 or cells[0].lower() == "source":
            continue
        mech = cells[5].lower()
        if mech in ("license-pun", "free"):
            soft[cells[0]] = mech
    if not soft:
        return []
    out = []
    for line in questions_text.splitlines():
        line = line.strip()
        if "|QG|" not in line:
            continue
        qid = line.split("|", 1)[0]
        body = line.lower()
        if "homophon" not in body:
            continue
        # An explicit waiver is not a demand: the question may name the
        # mechanism while accepting that the table declares otherwise.
        if WAIVER_RE.search(body):
            continue
        hit = False
        for src, mech in soft.items():
            if src.lower() in body:
                out.append((qid, src, mech))
                hit = True
        # A question that names no item but demands homophony demands it for every
        # name, including the ones the table waives. Missing that is how a generic
        # "the joke names must be homophones" reached the gate and failed a
        # correctly-pinned text.
        if not hit:
            for src, mech in list(soft.items())[:3]:
                out.append((qid, src, mech))
    return out


def cmd_policy_check(argv):
    """policy-check <questions> <inventions>

    Fail when a question demands a homophone for a name the approved table pins
    as license-pun/free/blend. Both artefacts are approved, so a conflict means
    one of them is wrong and a judge is being asked to fail the translation for
    a rule its own table waives.
    """
    ap = argparse.ArgumentParser(prog="scores.py policy-check")
    ap.add_argument("questions")
    ap.add_argument("inventions")
    a = ap.parse_args(argv)
    bad = policy_conflicts(read(a.questions), a.inventions)
    if not bad:
        print("policy consistent: no question demands a homophone the table waives")
        return
    print("policy-check: question(s) demand a homophone the table does not claim:", file=sys.stderr)
    for qid, src, mech in bad:
        print(f"  {qid}: '{src}' is pinned {mech}; the question still requires a homophone", file=sys.stderr)
    print("  fix: pin a homophone, or reword the question to accept the declared mechanism", file=sys.stderr)
    sys.exit(2)


def cmd_flags(argv):
    """Write per-candidate flag lists: every non-Yes gate vote with its reason.

    Points the fix-gate step at the exact passages a candidate got flagged on
    (a No vote, a Maybe, or a verdict flipped to Yes on a rerun). Fixing these
    is mandatory before the candidate ships - they are the laundered dissents
    (an example: a verdict flipped No -> Yes on a rerun, and the ranker ranked that sentence worst)."""
    ap = argparse.ArgumentParser(prog="scores.py flags")
    ap.add_argument("--gate", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--min-severity", choices=("any", "confirmed"), default="confirmed",
                    help="confirmed = only questions the gate marks FAIL (majority No) or that "
                         "flipped to Yes on a rerun; any = every non-Yes vote (lone notes included)")
    ap.add_argument("--align", help="coverage verdict dir: also flag MISSING/CHANGED sentences")
    ap.add_argument("--sentences", help="numbered source sentences (S1: ...) to quote in flags")
    ap.add_argument("--terms", help="binding terms to check for presence")
    ap.add_argument("--binding", help="glossary: enforce bold article-bearing names verbatim")
    ap.add_argument("--inventions", help="pinned-inventions table: enforce each pinned name verbatim")
    ap.add_argument("--cand", help="candidate dir: source of the text the terms are checked in")
    ap.add_argument("aliases", nargs="+")
    a = ap.parse_args(argv)

    qs = parse_questions(a.questions)
    qtext = {n: (t, text) for n, t, text in qs}
    sentences = {}
    if a.sentences and os.path.exists(a.sentences):
        for line in read(a.sentences).splitlines():
            mm = re.match(r"^S(\d+)\s*:\s*(.*)$", line.strip())
            if mm:
                sentences[int(mm.group(1))] = mm.group(2)
    terms = load_terms(a.terms) if a.terms else []
    names = binding_article_names(a.binding)
    # pick judges term consensus on producers only. A baseline (or a polished
    # draft) is not evidence of what a faithful candidate must contain, and a
    # decision sheet that happens to live in the candidate dir is not a
    # candidate at all: a sheet quoted "drums" and "fifteen years at
    # most" in its notes, so a directory scan made flags demand those terms
    # from every text while pick had already demoted them.
    active_terms, suspect = active_terms_for(a.cand, a.gate, terms, names)
    os.makedirs(a.out_dir, exist_ok=True)
    for alias in a.aliases:
        files = gate_files(a.gate, alias)
        status, fails, contested, detail = gate_status(qs, files)
        flips = gate_flips(files)
        confirmed = set(fails)   # a lone dissent is re-gated by rank, not "fixed"
        lines = [f"# Fidelity flags for {alias} (gate {status})", ""]
        flagged = 0
        for n in sorted(detail):
            if a.min_severity == "confirmed" and n not in confirmed and n not in flips:
                continue
            tier, text = qtext.get(n, ("?", "unknown question"))
            votes = [v for v in sorted(detail[n]) if v[2] != "unanswered"]
            if not votes:
                continue
            lines.append(f"## Q{n:02d} ({tier}): {text}")
            for judge, verdict, reason in votes:
                arrow = " (flipped to Yes on rerun)" if judge in flips.get(n, set()) else ""
                lines.append(f"- {judge}: {verdict} - {reason}{arrow}")
            lines.append("")
            flagged += 1
        # Coverage misses are already majority-confirmed by alignment_status, so they
        # are always "confirmed" and always repairable (the -P regression runs align).
        if a.align:
            for n, judges in sorted(alignment_status(a.align, alias).items()):
                sent = sentences.get(n, "(source sentence %d)" % n)
                lines.append(f"## S{n:02d} (COVERAGE): {sent}")
                lines.append(f"- dropped or substituted (flagged by {','.join(judges)})")
                lines.append("")
                flagged += 1
        # Missing binding terms are a hard failure; give the fixer the exact term.
        if a.cand:
            text = read(os.path.join(a.cand, alias + ".md"))
            if active_terms:
                for t in missing_terms(text, active_terms):
                    lines.append(f"## TERM: {t}")
                    lines.append(f"- the binding term {t!r} is missing from the translation")
                    lines.append("")
                    flagged += 1
            pinned = pinned_names(a.inventions) if a.inventions else []
            for t in missing_binding_names(text, names) + missing_pinned(text, pinned):
                lines.append(f"## NAME: {t}")
                lines.append(f"- the binding name or pinned invention {t!r} is missing")
                lines.append("")
                flagged += 1
        if not flagged:
            lines.append("No confirmed gate votes.")
        path = os.path.join(a.out_dir, f"{alias}.flags.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    print("flag lists -> " + " ".join(os.path.join(a.out_dir, f"{al}.flags.md")
                                      for al in a.aliases))


def cmd_verify(argv):
    """verify --gate D --questions Q [--align D] [--cand D] [--terms T]
              [--factqa D] [--adjudicate D] [--write-adj] alias...

    Report the full fidelity/quality status of one candidate (gate, coverage,
    terms, fact-QA). Exit 0 = clean (auto-publishable), 3 = contested (a lone
    dissent or a split fact-QA adjudication: escalate to the operator, who decides at
    approval), 2 = fail (majority No / coverage miss / missing term / confirmed
    fact-QA miss: publish is blocked). With --write-adj a fact-QA miss also
    drafts <alias>.adj.md so the judges can clear or confirm it (as rank does)."""
    ap = argparse.ArgumentParser(prog="scores.py verify")
    ap.add_argument("--gate", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--align")
    ap.add_argument("--cand")
    ap.add_argument("--terms")
    ap.add_argument("--binding", help="glossary: enforce bold article-bearing names verbatim")
    ap.add_argument("--inventions", help="pinned-inventions table: enforce each pinned name verbatim")
    ap.add_argument("--factqa")
    ap.add_argument("--adjudicate")
    ap.add_argument("--write-adj", action="store_true",
                    help="draft <alias>.adj.md for each fact-QA miss (needs --factqa)")
    ap.add_argument("--idiom-audit", help="approved idiom audit; when present the gate is "
                                          "part of verification (publish refuses an OPEN finding)")
    ap.add_argument("--idiom-dispositions")
    ap.add_argument("--idiom-brief")
    ap.add_argument("--idiom-fixlog")
    ap.add_argument("aliases", nargs="+")
    a = ap.parse_args(argv)

    qs = parse_questions(a.questions)
    terms = load_terms(a.terms) if a.terms else []
    names = binding_article_names(a.binding)
    statuses = []
    for alias in a.aliases:
        parts = []
        status, fails, contested, detail = gate_status(qs, gate_files(a.gate, alias))
        print(f"{alias} gate: {status}"
              + (f" fails={fails}" if fails else "")
              + (f" contested={contested}" if contested else ""))
        parts.append("PASS" if status == "PASS" else
                     ("FAIL" if status in ("FAIL", "NO-GATE") else "CONTESTED"))
        if a.align:
            cov = alignment_status(a.align, alias)
            n = len(gate_files(a.align, alias))
            covstr = "-" if not n else (",".join(f"S{k}x{len(v)}" for k, v in cov.items()) or "ok")
            print(f"{alias} coverage: {covstr}"
                  + ("" if n >= 2 else " (only %d judge(s): cannot confirm)" % n))
            if cov:
                parts.append("FAIL")
            elif n < 2:
                parts.append("CONTESTED")
        if a.cand:
            text = read(os.path.join(a.cand, alias + ".md"))
            # Same demotion flags/pick apply: a term every producer renders only
            # by a different inflection ("drums" vs "a kind of frame drum") is a
            # term-list fragment, not a candidate failure.
            active_terms, suspect = active_terms_for(a.cand, a.gate, terms, names)
            # For a polished text, a multi-word term the unpolished candidate
            # never had is not a polish regression; it is the same term-list bug
            # pick demotes. Single tokens and binding names stay hard unless the
            # producer consensus above demoted them.
            base_path = os.path.join(a.cand, alias[:-2] + ".md")
            if alias.endswith("-P") and os.path.exists(base_path):
                base = read(base_path)
                extra = [t for t in terms
                         if " " in t and t not in names and t not in suspect
                         and not term_present(base, t)]
                suspect += extra
                active_terms = [t for t in active_terms if t not in extra]
            if terms:
                pres, tot = term_presence(text, active_terms)
                miss = missing_terms(text, active_terms)
                print(f"{alias} terms: {pres}/{tot}"
                      + (f" (+{len(suspect)} suspect)" if suspect else "")
                      + (f" missing={miss}" if miss else ""))
                if miss:
                    parts.append("FAIL")
            pinned = pinned_names(a.inventions) if a.inventions else []
            if names or pinned:
                nmiss = missing_binding_names(text, names) + missing_pinned(text, pinned)
                print(f"{alias} names: {'ok' if not nmiss else 'missing=' + ','.join(nmiss)}")
                if nmiss:
                    parts.append("FAIL")
        if a.idiom_audit:
            if not alias.endswith("-P") or not a.cand:
                print(f"{alias} idiom: FAIL (the audit gate applies to a polished -P alias)")
                parts.append("FAIL")
            elif not (a.idiom_dispositions and a.idiom_brief and a.idiom_fixlog):
                print(f"{alias} idiom: FAIL (audit gate needs --idiom-dispositions, "
                      f"--idiom-brief and --idiom-fixlog)")
                parts.append("FAIL")
            else:
                idiom_dir = os.path.dirname(a.idiom_audit)
                critique = os.path.join(os.path.dirname(idiom_dir), "critique.md")
                base = alias[:-2]
                gerrs = check_idiom_gate(
                    a.idiom_audit, a.idiom_dispositions, critique, a.idiom_brief,
                    a.questions, os.path.join(a.cand, base + ".md"),
                    os.path.join(a.cand, alias + ".md"), a.idiom_fixlog)
                if gerrs:
                    print(f"{alias} idiom: FAIL ({len(gerrs)} problem(s))")
                    for e in gerrs:
                        print("  - " + e)
                    parts.append("FAIL")
                else:
                    print(f"{alias} idiom: PASS")
        if a.factqa:
            try:
                miss = factqa_miss(a.factqa, alias)
            except FactqaIncomplete as e:
                print(f"VERIFY FAIL: {alias} fact-QA evidence invalid: {e}", file=sys.stderr)
                sys.exit(2)
            if miss:
                if a.write_adj:
                    write_adjudication_questions(a.factqa, alias, miss)
                fqs, _ = factqa_adjudication(a.factqa, a.adjudicate, alias, miss)
                print(f"{alias} factqa: {miss} ({fqs or 'unadjudicated'})")
                if fqs == "FAIL":
                    parts.append("FAIL")
                elif fqs != "PASS":
                    parts.append("CONTESTED")
            else:
                print(f"{alias} factqa: 0")
        st = _worst(parts)
        print(f"{alias}: {'CLEAN' if st == 'PASS' else st}")
        statuses.append(st)
    overall = _worst(statuses) if statuses else "FAIL"
    print(f"VERIFY {overall}")
    sys.exit({"PASS": 0, "CONTESTED": 3, "FAIL": 2}[overall])


def cmd_check_fixlog(argv):
    """check-fixlog <model-output> <critique> --out <text> [--fixlog-out <f>]

    Split a fixer's model output into translation text and its FIXLOG. Fail if the
    text leaks FIXLOG or P-number lines, if the header is missing, or if the FIXLOG
    does not account for every P-number in the approved critique (a silently
    dropped entry). Strip a leading meta-header the model sometimes wraps the text
    in ("**Full corrected translation**", "# Translation", ...) - a presentation
    artefact, never translation. On success write the text (trailing blank lines
    stripped) to --out and the log to --fixlog-out. Non-zero exit on any fault, so
    the caller never stages a malformed polished candidate."""
    ap = argparse.ArgumentParser(prog="scores.py check-fixlog")
    ap.add_argument("output")
    ap.add_argument("critique", nargs="?", help="approved polish list; when given, every "
                                                "P-number must appear in the FIXLOG")
    ap.add_argument("--out", required=True)
    ap.add_argument("--fixlog-out")
    ap.add_argument("--require-log", action="store_true",
                    help="a missing FIXLOG section is fatal (polish); otherwise it is a warning")
    a = ap.parse_args(argv)

    text_lines, log_lines, in_log = [], [], False
    for line in read(a.output).splitlines():
        if not in_log and FIXLOG_RE.match(line):
            in_log = True
            continue
        (log_lines if in_log else text_lines).append(line)

    errs = []
    if not in_log and a.require_log:
        errs.append("no FIXLOG section found")
    # Strip a leading meta-header the model wraps its output in. Only a bold/heading
    # line that names the output itself ("corrected translation", "translation",
    # "final text") is stripped - never prose that merely starts with bold.
    stripped_meta = []
    while text_lines and not text_lines[0].strip():
        text_lines.pop(0)
    while text_lines:
        first = text_lines[0].strip().strip("*#").strip().rstrip(":").strip().lower()
        if first in ("full corrected translation", "corrected translation", "translation",
                     "full translation", "final translation", "final text", "polished text",
                     "output"):
            stripped_meta.append(text_lines.pop(0))
            while text_lines and not text_lines[0].strip():
                text_lines.pop(0)
            continue
        break
    # A model that wraps the text in a markdown fence leaves "---" rules around it
    # (an earlier run: the auto-repair's "Full corrected translation:" came fenced top and
    # bottom, and the rules were staged into the -P). Drop a leading/trailing
    # horizontal rule; the target text uses em dashes, never hyphen rules.
    if text_lines and re.fullmatch(r"-{3,}", text_lines[0].strip()):
        stripped_meta.append(text_lines.pop(0))
        while text_lines and not text_lines[0].strip():
            text_lines.pop(0)
    while text_lines and not text_lines[-1].strip():
        text_lines.pop()
    if text_lines and re.fullmatch(r"-{3,}", text_lines[-1].strip()):
        stripped_meta.append(text_lines.pop())
        while text_lines and not text_lines[-1].strip():
            text_lines.pop()
    if not text_lines and not in_log:
        errs.append("the output is empty")
    for i, line in enumerate(text_lines, 1):
        if FIXLOG_RE.match(line):
            errs.append(f"FIXLOG header leaked into the text at line {i}")
        if PENTRY_RE.match(line.strip()):
            errs.append(f"P-number line leaked into the text at line {i}: {line.strip()[:60]!r}")
        # Model commentary must never be staged as translation. A fixer that
        # argues with a flag writes its NO-FIX note under a markdown heading
        # (Ribemont 2026-12-21: "## NO-FIX — Flag 1" landed in the -P, and the
        # quoted binding term inside the note fooled the deterministic check).
        # Target prose never uses markdown headings; a NO-FIX note belongs only
        # in the FIXLOG section after the FIXLOG line.
        sline = line.strip()
        if re.match(r"^#{1,6}\s+\S", sline):
            errs.append(f"markdown heading leaked into the text at line {i}: {sline[:60]!r}")
        if re.search(r"\bNO-FIX\b", line):
            errs.append(f"NO-FIX commentary leaked into the text at line {i}: {sline[:60]!r}")
    text = "\n".join(text_lines) + "\n"
    if not text.strip() and not errs:
        errs.append("the translation text is empty")

    want = {int(m.group(1)) for line in read(a.critique).splitlines()
            for m in [PENTRY_RE.match(line)] if m} if a.critique else set()
    log = "\n".join(log_lines)
    counts = {}
    for line in log.splitlines():
        m = re.match(r"^\s*\**\s*P(\d+)\b", line)   # a FIXLOG entry line, not a mention
        if m:
            n = int(m.group(1))
            counts[n] = counts.get(n, 0) + 1
    got = set(counts)
    missing = sorted(n for n in want if counts.get(n, 0) == 0)
    repeats = sorted(n for n in want if counts.get(n, 0) > 1)
    if missing:
        errs.append("FIXLOG has no entry for: " + ", ".join(f"P{n}" for n in missing))
    if repeats:
        errs.append("FIXLOG has more than one entry for: " + ", ".join(f"P{n}" for n in repeats))
    nofix = sorted(n for n in got if re.search(rf"\bP{n}\b[^\n]*\bNO-FIX\b", log, re.I))

    if errs:
        print("check-fixlog FAIL:")
        for e in errs:
            print("  - " + e)
        sys.exit(1)
    if not in_log:
        print("check-fixlog: warning: no FIXLOG section (whole output treated as text)", file=sys.stderr)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text)
    if a.fixlog_out:
        os.makedirs(os.path.dirname(a.fixlog_out) or ".", exist_ok=True)
        with open(a.fixlog_out, "w", encoding="utf-8") as f:
            f.write(log + "\n")
    extra = sorted(got - want)
    print(f"fixlog OK: logged {sorted(got)}" +
          (f" (NO-FIX: {', '.join('P%d' % n for n in nofix)})" if nofix else "") +
          (f" [extra: {', '.join('P%d' % n for n in extra)}]" if extra else "") +
          (f" [stripped meta-header: {stripped_meta[0].strip()[:40]!r}]" if stripped_meta else ""))


def _norm(s):
    return " ".join(s.split()).lower().replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')


def _norm_quote(s):
    """Fold a quoted span for a presence check: same words, not same markup.

    The critic quoted "her crotales, hand cymbals" from a line that italicises
    *crotales* at first use (a brief rule), and the raw comparison read the
    asterisks as a different string and called a true quote hallucinated. The
    emphasis is presentation; a genuinely different span still fails.
    """
    s = _norm_span(s)
    s = re.sub(r"[*_`]", "", s)
    return re.sub(r"\s+", " ", s).strip()


_QG_POLARITY = re.compile(
    r"\b(not|rather than|instead of|never|no|is|are|reads|kept|rendered as|stays|appears)\b",
    re.I)


# Single function words and pronouns are not usable as pin markers: they occur
# in almost every sentence, so a quote containing "you" or "one" says nothing
# about whether an entry targets the pinned rendering (and "you" sits inside
# "young", "one" inside "mentioned"). Multi-word phrases and content words
# stay. Addressed-rendering questions still bind the judges; only the
# quote-presence guards skip these words.
_QG_PIN_STOP = frozenset("""a an the and or but nor not no of in on at to for
with from by as is are was were be been being am do does did have has had will
would shall should can could may might must this that these those it its he him
his she her hers they them their theirs we us our ours i me my mine you your
yours one ones one's thou thee thy thine""".split())


def _pin_specific(lit):
    """True when a quoted literal can serve as a pin marker.

    Common single words are skipped (see _QG_PIN_STOP), and so are grammatical
    templates with a placeholder X and an ellipsis ("It was X who ..."): they
    describe a construction, not a rendering present in the text."""
    norm = _norm_quote(lit)
    if "..." in norm and re.search(r"(?<![a-z])x(?![a-z])", norm):
        return False
    words = re.findall(r"[a-z0-9']+", norm)
    if not words:
        return False
    return len(words) > 1 or words[0] not in _QG_PIN_STOP


def _pin_whole_word(needle, hay):
    """Whole-word occurrence of a normalised pin in normalised text."""
    return re.search(r"(?<![a-z0-9'])" + re.escape(needle) + r"(?![a-z0-9'])", hay) is not None


def qg_pinned_literals(questions_text):
    """The English renderings a QG question pins: its quoted literals that are not
    introduced as the thing to avoid.

    Q22 says « au courant » is "versed in", not "up to date with"; the first is a
    pin, the second a fault. A critique entry that changes a passing QG's pinned
    rendering silently removes the evidence the question was approved to test
    (a polished draft rewrote "versed in" and made Q22 contested). Quoted French and
    forbidden English are not pins; polarity comes from the nearest marker before
    the quote, with an "or" list inheriting the previous member's polarity."""
    pins = []
    for line in questions_text.splitlines():
        m = re.match(r"^Q(\d+)\|QG\|(.*)$", line)
        if not m:
            continue
        qn, body = int(m.group(1)), m.group(2)
        for sent in re.split(r"(?<=[.;])\s+", body):
            last_neg = None
            for qm in re.finditer(r'"([^"]+)"', sent):
                pre = sent[:qm.start()]
                marks = list(_QG_POLARITY.finditer(pre))
                neg = None
                if marks:
                    neg = marks[-1].group(1).lower() in {
                        "not", "rather than", "instead of", "never", "no"}
                if re.search(r"\bor\s*$", pre) and last_neg is not None:
                    neg = last_neg
                if not neg and _pin_specific(qm.group(1)):
                    pins.append((qn, qm.group(1)))
                last_neg = neg
    return pins


def critique_pin_conflicts(entry, pins, candidate_norm):
    """Pins a polish entry would remove: the entry's English quote contains a
    pinned literal that is present in the candidate.

    ``pins`` is a list of ``(label, literal)`` pairs, where the label names the
    authority (``Q22`` for an approved question, ``R32`` for a brief ruling).
    The same test serves both: a pin only conflicts when the candidate still
    carries the wording the pin protects, so an entry that quotes a pin only to
    repair an already-changed span is not blocked.
    """
    q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', entry)
    if not q:
        return []
    quoted = _norm_quote(q.group(1))
    out = []
    for label, lit in pins:
        ln = _norm_quote(lit)
        if (len(ln) >= 3 and _pin_whole_word(ln, quoted)
                and _pin_whole_word(ln, candidate_norm)):
            out.append((label, lit))
    return out


def critique_qg_conflicts(entry, pins, candidate_norm):
    """The QG-only form of :func:`critique_pin_conflicts`.

    Kept as its own name because ``check-critique`` reports the Q number it
    returns and the QG scan has its own, older contract."""
    return critique_pin_conflicts(entry, [(qn, lit) for qn, lit in pins],
                                  candidate_norm)


def _cat_key(c):
    """Normalise a CATEGORY field to a lookup key: casefold, collapse runs of
    whitespace, and treat - and / as the same separator ("rhythm/register" ==
    "RHYTHM / REGISTER")."""
    return re.sub(r"[\s/-]+", " ", c).strip().casefold()


_CAT_KEYS = {_cat_key(c): c for c in CRITIQUE_CATEGORIES}


def _quote_presence_problems(line, cand_norm):
    """Quote problems of one P-entry line against a normalized candidate text:
    the absence reasons, empty when the entry's quoted English is locatable.

    Shared by check-critique (which warns) and drop-unlocated (which drops), so
    the accept boundary and the drop boundary agree by construction: a phantom
    quote can never pass one check and fail the other. The rule mirrors
    prozetta's finding intake - a finding must quote text that is actually
    there, or it is reported by reason and set aside - with this repo's folding
    (_norm_quote: same words, not same markup) and its short-segment skip
    (under 4 normalized characters proves nothing either way)."""
    probs = []
    q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', line)
    if not q:
        probs.append("does not quote an English span in double quotes")
    else:
        for seg in re.split(r"\.\.\.|\u2026", q.group(1)):
            sn = _norm_quote(seg)
            if len(sn) >= 4 and sn not in cand_norm:
                probs.append(f"quoted English not found in the candidate: {seg.strip()[:50]!r}")
    return probs


def cmd_check_critique(argv):
    """check-critique <critique> <candidate> [--max N] [--questions Q]

    Sanity-check a generated polish list before a human approves it: entries must
    be P1..Pn consecutive (max N, default 10 - the single-run prompt cap; the merged
    union passes a higher --max), each must carry a CATEGORY from the prompt's list,
    quote an English span that actually occurs in the candidate (a hallucinated quote
    would send the polisher after text that is not there) and cite the French in
    guillemets. With --questions, also refuse an entry that would remove a rendering
    an approved passing QG pins. Prints problems and exits non-zero; the caller
    warns rather than blocks (the operator still reviews)."""
    ap = argparse.ArgumentParser(prog="scores.py check-critique")
    ap.add_argument("critique")
    ap.add_argument("candidate")
    ap.add_argument("--max", type=int, default=DEFAULT_CRITIQUE_MAX)
    ap.add_argument("--questions", help="approved question set; QG pins are binding")
    ap.add_argument("--idiom-audit", help="approved idiom audit; every non-RULED finding "
                                         "must be closed by an entry and no finding may be OPEN")
    ap.add_argument("--idiom-brief", help="brief for the audit's RULED dispositions")
    ap.add_argument("--idiom-questions", help="question set for the audit's RULED dispositions "
                                              "(defaults to --questions)")
    a = ap.parse_args(argv)
    critique, candidate = a.critique, a.candidate
    lines = read(critique).splitlines()
    entries = [l for l in lines if PENTRY_RE.match(l)]
    errs = []
    nums = [int(PENTRY_RE.match(l).group(1)) for l in entries]
    if not entries:
        errs.append("no P1|... entries found")
    elif nums != list(range(1, len(nums) + 1)):
        errs.append(f"P-numbers are not consecutive from 1: {nums}")
    if len(entries) > a.max:
        errs.append(f"{len(entries)} entries (max {a.max})")
    cand = _norm_quote(read(candidate))
    pins = qg_pinned_literals(read(a.questions)) if a.questions else []
    for l in entries:
        n = PENTRY_RE.match(l).group(1)
        parts = l.split("|", 2)
        cat = parts[1].strip() if len(parts) > 2 else ""
        if not cat:
            errs.append(f"P{n}: no CATEGORY field (expected P{n}|CATEGORY|...)")
        elif _cat_key(cat) not in _CAT_KEYS:
            errs.append(f"P{n}: unknown CATEGORY {cat!r} (not one of: "
                        f"{', '.join(CRITIQUE_CATEGORIES)})")
        for prob in _quote_presence_problems(l, cand):
            errs.append(f"P{n}: {prob}")
        if not ("\u00ab" in l and "\u00bb" in l):
            errs.append(f"P{n}: does not cite the French (no \u00ab ... \u00bb)")
        if pins:
            conflicts = critique_qg_conflicts(l, pins, cand)
            if conflicts:
                qn, lit = conflicts[0]
                errs.append(
                    f"P{n}: targets a rendering pinned by Q{qn:02d} ({lit!r}); a polish "
                    f"entry cannot overrule an approved QG - drop the entry or amend the question")
    if a.idiom_audit:
        errs.extend(check_idiom_closure(a.idiom_audit, critique,
                                        a.idiom_brief or "",
                                        a.idiom_questions or a.questions or ""))
    if errs:
        print("check-critique FAIL:")
        for e in errs:
            print("  - " + e)
        sys.exit(1)
    print(f"critique OK: {len(entries)} entries, categories, quotes and French citations verified"
          + (f", no QG conflicts" if pins else ""))


def cmd_drop_critique(argv):
    """drop-critique <critique> --questions Q [--brief B] [--candidate C]

    Remove polish entries that would remove a pinned rendering, then renumber.
    An approved question set and an approved brief both outrank an editorial
    suggestion; dropping the entry (rather than letting polish apply it and
    break the pin) keeps the fix list executable. Prints each drop with the Q
    or R number, so the union's provenance is not silently changed."""
    ap = argparse.ArgumentParser(prog="scores.py drop-critique")
    ap.add_argument("critique")
    ap.add_argument("--questions", required=True)
    ap.add_argument("--brief")
    ap.add_argument("--candidate")
    a = ap.parse_args(argv)
    pins = [(f"Q{qn:02d}", lit) for qn, lit in qg_pinned_literals(read(a.questions))]
    if a.brief:
        pins += [(f"R{rid}", lit) for rid, lit in _idiom_pin_lines(a.brief)]
    cand = _norm_quote(read(a.candidate)) if a.candidate else ""
    lines = read(a.critique).splitlines()
    out, dropped = [], []
    n = entries = 0
    for line in lines:
        m = PENTRY_RE.match(line)
        if not m:
            out.append(line)
            continue
        n += 1
        conflicts = critique_pin_conflicts(line, pins, cand) if pins else []
        if conflicts:
            label, lit = conflicts[0]
            dropped.append((n, label, lit))
            continue
        entries += 1
        out.append(re.sub(r"^P\d+", f"P{entries}", line))
    if not dropped:
        print(f"drop-critique: nothing to drop ({n} entries)")
        return
    with open(a.critique, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    for pn, label, lit in dropped:
        print(f"drop-critique: dropped P{pn} (conflicts with {label} {lit!r})")
    print(f"drop-critique: kept {n - len(dropped)} of {n} entries")


def cmd_drop_unlocated(argv):
    """drop-unlocated <critique> <candidate>

    Remove P-entries whose quoted English span is not locatable in the candidate
    - hallucinated or misquoted passages the polisher could not act on - then
    renumber the survivors consecutively. Prints every drop with its reason and
    the kept/total count, so the list's provenance is never silently changed.

    Uses check-critique's own quote rules (_quote_presence_problems), so the two
    can never disagree about what a phantom quote is. Exit 0 whether or not
    anything was dropped (the drops are reported for the operator, not a refusal
    here); exit 2 on unreadable inputs - an empty read must never be mistaken
    for "everything is phantom"."""
    ap = argparse.ArgumentParser(prog="scores.py drop-unlocated")
    ap.add_argument("critique")
    ap.add_argument("candidate")
    a = ap.parse_args(argv)
    for p in (a.critique, a.candidate):
        if not os.path.isfile(p):
            print(f"drop-unlocated: cannot read {p}", file=sys.stderr)
            sys.exit(2)
    lines = read(a.critique).splitlines()
    cand = _norm_quote(read(a.candidate))
    out, dropped = [], []
    n = entries = 0
    for line in lines:
        m = PENTRY_RE.match(line)
        if not m:
            out.append(line)
            continue
        n += 1
        probs = _quote_presence_problems(line, cand)
        if probs:
            dropped.append((int(m.group(1)), probs[0]))
            continue
        entries += 1
        out.append(re.sub(r"^P\d+", f"P{entries}", line))
    if not dropped:
        print(f"drop-unlocated: nothing to drop ({n} entries)")
        return
    with open(a.critique, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    for pn, reason in dropped:
        print(f"drop-unlocated: dropped P{pn} ({reason})")
    print(f"drop-unlocated: kept {n - len(dropped)} of {n} entries")


def _pin_segments(lit):
    """Checkable segments of one pinned literal: ellipsis-split, folded to
    words-not-markup, punctuation-trimmed, short fragments skipped. Mirrors
    check-critique's quote-presence rule so a pin is held to the standard the
    critique list is held to. An empty list means the literal carries nothing
    long enough to check either way."""
    segs = []
    for seg in re.split(r"\.\.\.|…", lit):
        s = _norm_quote(seg).strip(" \t\"'.;,!:?")
        if len(s) >= 4:
            segs.append(s)
    return segs


def cmd_pins_present(argv):
    """pins-present <text> --questions Q [--brief B]

    Advisory presence check for every rendering an approved question or brief
    ruling pins: each pinned literal must still occur in <text>. The failure
    class is recorded twice in docs/eval-2026-12-12-verne-opencodego.md: the
    planted finger-cymbals omission was seen by one judge in three (m8), and
    Verne B published "castanets" where its binding demanded the crotales
    rendering - target-side substitutions are invisible to source alignment,
    and judges read for fluency. A string-presence test cannot be charmed by
    fluent prose: it answers exactly one question per pin, mechanically.

    Polarity is already handled upstream: qg_pinned_literals and
    _idiom_pin_lines exclude quoted forms marked as things to avoid, and
    waived rulings never pin. Matching folds typography and markup
    (_norm_quote) and skips fragments under 4 characters, the repo's standing
    rule for what proves nothing either way. Nothing here refuses: findings
    print as MISSING lines with their authority label and a present/checked
    summary; exit 0 for any readable input, exit 2 only when an input cannot
    be read (an empty read must never masquerade as "everything missing")."""
    ap = argparse.ArgumentParser(prog="scores.py pins-present")
    ap.add_argument("text")
    ap.add_argument("--questions", required=True)
    ap.add_argument("--brief")
    a = ap.parse_args(argv)
    paths = [a.text, a.questions] + ([a.brief] if a.brief else [])
    for p in paths:
        if not os.path.isfile(p):
            print(f"pins-present: cannot read {p}", file=sys.stderr)
            sys.exit(2)
    text_n = _norm_quote(read(a.text))
    pins = [(f"Q{qn:02d}", lit) for qn, lit in qg_pinned_literals(read(a.questions))]
    if a.brief:
        # _idiom_pin_lines -> ruling_ids read the brief themselves; passing
        # pre-read content would silently match nothing (house convention:
        # drop-unlocated and check-critique pass the path too)
        pins += [(f"R{rid}", lit) for rid, lit in _idiom_pin_lines(a.brief)]
    checked, missing = 0, []
    for label, lit in pins:
        segs = _pin_segments(lit)
        if not segs:
            continue
        checked += 1
        if not all(s in text_n for s in segs):
            missing.append((label, lit))
    if not checked:
        print("pins-present: no pinned renderings - nothing to check")
        return
    for label, lit in missing:
        print(f'pins-present: MISSING {label}: "{lit}"')
    if missing:
        print(f"pins-present: {checked - len(missing)} of {checked} pinned "
              f"rendering(s) present - review the MISSING lines above")
    else:
        print(f"pins-present: all {checked} pinned rendering(s) present")


def cmd_check_verdicts(argv):
    """check-verdicts <verdict-file> <questions>

    Report QG verdicts a judge cannot be trusted for: a non-Yes verdict whose
    justification concludes the text passes (label/reason contradiction, e.g.
    "No ... nothing added or omitted - pass"), or a question answered on more than
    one line (a restatement/revision, where parse_judge keeps the first and would
    discard the judge's later answer). Exit non-zero so the caller can re-ask that
    judge once. A guard, not a gate: a persisting problem stays a conservative
    dissent."""
    ap = argparse.ArgumentParser(prog="scores.py check-verdicts")
    ap.add_argument("verdict")
    ap.add_argument("questions")
    a = ap.parse_args(argv)
    qg = {n for n, t, _ in parse_questions(a.questions) if t == "QG"}
    parsed = parse_judge(a.verdict)
    bad = []
    for n, (verdict, reason) in sorted(parsed.items()):
        if n in qg and verdict in ("no", "maybe") and reason_reads_as_pass(reason):
            bad.append((n, verdict, reason))
    dups = duplicate_verdicts(a.verdict, qg)
    # A QG question with no verdict line at all. The judge prompt permits only QG
    # lines, but a model that also answers QQ questions can still reach the line
    # count while a gate question is missing; nothing downstream then sees it.
    missing = sorted(n for n in qg if n not in parsed)
    # An ID outside the question set. The judge sometimes continues numbering
    # past the end of the list. check-ids refuses such a file on reuse, so if this
    # guard tolerates it the gate writes a verdict that pick then rejects,
    # stranding the run. Both validators must agree on the exact QG set.
    extra = sorted(n for n in parsed if n not in qg)
    if not bad and not dups and not missing and not extra:
        print("verdicts consistent")
        sys.exit(0)
    for n, verdict, reason in bad:
        print(f"Q{n:02d}: verdict '{verdict}' but reason reads as a pass - {reason[:110]}")
    if dups:
        print("Q" + ",Q".join(f"{n:02d}" for n in dups)
              + ": repeated verdict line(s) - the prompt requires exactly one per question")
    if missing:
        print("Q" + ",Q".join(f"{n:02d}" for n in missing)
              + ": no verdict line - incomplete")
    if extra:
        print("Q" + ",Q".join(f"{n:02d}" for n in extra)
              + ": not a question in the list - the judge went past the end")
    sys.exit(1)


def _ids_from(path, rx):
    """Integer IDs captured by rx, in file order (duplicates preserved)."""
    if not os.path.exists(path):
        return []
    ids = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(rx, line.strip())
            if m:
                ids.append(int(m.group(1)))
    return ids


def cmd_dedupe_verdict(argv):
    """dedupe-verdict <verdict-file> <kind>:<source>

    Keep the first verdict line for each ID and drop later repeats. Some models
    answer every question and then append "repeat not permitted" echo lines; the
    verdicts are complete and unique once the echoes go, but check-ids rightly
    rejects the duplicates. This is a normalisation step, not a judgement: the
    caller re-checks the exact ID set afterwards."""
    ap = argparse.ArgumentParser(prog="scores.py dedupe-verdict")
    ap.add_argument("verdict")
    ap.add_argument("spec")
    a = ap.parse_args(argv)
    if not os.path.exists(a.verdict):
        sys.exit(f"dedupe-verdict: missing {a.verdict}")
    rx = re.compile(r"^([A-Z])(\d+)\b")
    seen = set()
    kept = []
    dropped = 0
    for line in read(a.verdict).splitlines():
        mm = rx.match(line.strip())
        if mm:
            key = (mm.group(1), int(mm.group(2)))
            if key in seen:
                dropped += 1
                continue
            seen.add(key)
        kept.append(line)
    with open(a.verdict, "w", encoding="utf-8") as f:
        f.write("\n".join(kept) + ("\n" if kept else ""))
    print(f"deduped: {dropped} repeated verdict line(s) removed")


def cmd_split_embedded(argv):
    """split-embedded <file> <marker-regex>

    A model sometimes runs two records together ("RQ5|... RQ6|...") and drops the
    newline. Every validator parses line-anchored IDs, so the merged record is
    lost and a complete answer reads as a missing one. Insert a newline before
    every marker that is not already at the start of a line. Idempotent."""
    ap = argparse.ArgumentParser(prog="scores.py split-embedded")
    ap.add_argument("path")
    ap.add_argument("marker")
    a = ap.parse_args(argv)
    text = read(a.path)
    rx = re.compile(a.marker)
    out, last = [], 0
    for m in rx.finditer(text):
        if m.start() and text[m.start() - 1] != "\n":
            out.append(text[last:m.start()].rstrip(" \t"))
            out.append("\n")
            last = m.start()
    out.append(text[last:])
    fixed = "".join(out)
    if fixed != text:
        with open(a.path, "w", encoding="utf-8") as fh:
            fh.write(fixed)
        print(f"split-embedded: repaired merged record(s) in {a.path}")


def cmd_abstain_verdict(argv):
    """abstain-verdict <questions> <out> <note>

    Write a complete, unique Maybe verdict for every QG question. Used only when a
    judge's output is still malformed after a retry and normalisation: the judge
    stays in the denominator but cannot fail the clean parent or falsely catch a
    mutant. The note is carried into the evidence so the abstention is visible."""
    ap = argparse.ArgumentParser(prog="scores.py abstain-verdict")
    ap.add_argument("questions")
    ap.add_argument("out")
    ap.add_argument("note")
    a = ap.parse_args(argv)
    qs = [(n, t) for n, t, _ in parse_questions(a.questions) if t == "QG"]
    if not qs:
        sys.exit(f"abstain-verdict: no QG questions in {a.questions}")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for n, _t in qs:
            f.write(f"Q{n:02d}|Maybe|{a.note}\n")
    print(f"abstain-verdict: {len(qs)} Maybe verdict(s) written to {a.out}")


def cmd_check_ids(argv):
    """check-ids <verdict-file> <kind>:<source> [--status]

    Fail unless the verdict file names the IDs the source implies, each once (for
    qg, an extra answer to a QQ question is tolerated, but every QG must appear).
    The line-count check in judge_verdict counts parseable lines, so a response
    that repeats S1 and omits S2 keeps the count while leaving S2 unchecked -
    parse_alignment keys by number, so the repeat is silently dropped. This closes
    that hole. With --status, a line whose ID is followed by a status the parser
    does not understand is treated as missing, so a cached verdict cannot pass on
    an unrecognised word. Kinds:
      sentence  source lines "S<n>: ..."   verdict lines "S<n>|STATUS"
      change    source lines "C<n>|OLD..." verdict lines "C<n>|STATUS"
      qg        source "Q<n>|QG|..." lines (expected set), verdict "Q<n>|Verdict"
      answer    source questions "Q<n>: ..." or "N. ...", answer "Q<n>: text"
      compare   source questions as above, compare "Q<n>|SAME|..." lines
    """
    ap = argparse.ArgumentParser(prog="scores.py check-ids")
    ap.add_argument("verdict")
    ap.add_argument("spec")
    ap.add_argument("--status", action="store_true",
                    help="require a recognised status word after each ID")
    a = ap.parse_args(argv)
    kind, _, source = a.spec.partition(":")
    if not source:
        sys.exit("check-ids: spec must be <kind>:<source>")
    if kind == "qg":
        qs = parse_questions(source)
        all_q = {n for n, _, _ in qs}
        want = {n for n, t, _ in qs if t == "QG"}
        vrx = (r"^Q(\d+)\s*\|\s*(Yes|No|Maybe)\b" if a.status
               else r"^Q(\d+)\s*\|")
        label = "Q"
    elif kind == "sentence":
        all_q = None
        want = set(_ids_from(source, r"^S(\d+)\s*:"))
        vrx = (r"^S(\d+)\s*\|\s*(OK|MISSING|CHANGED)\b" if a.status
               else r"^S(\d+)\s*\|")
        label = "S"
    elif kind == "reader":
        want = set(int(n) for n in re.findall(r"^RQ(\d+)\s*\|", read(source), re.M))
        all_q = want
        vrx = r"^RQ(\d+)\s*\|"
        label = "RQ"
    elif kind == "change":
        all_q = None
        want = set(_ids_from(source, r"^C(\d+)\s*\|"))
        vrx = (r"^C(\d+)\s*\|\s*(OK|ADDED|OVERCORRECTED|LOST)\b" if a.status
               else r"^C(\d+)\s*\|")
        label = "C"
    elif kind in ("answer", "compare"):
        want = set(_question_text(source))
        if not want:
            sys.exit(f"check-ids: no question IDs in {source}")
        all_q = want
        if kind == "answer":
            vrx = r"^Q(\d+)\s*:"
        else:
            vrx = r"^Q(\d+)\s*\|\s*(SAME|DIFF)\s*\|"
        label = "Q"
    else:
        sys.exit(f"check-ids: unknown kind {kind!r}")
    seen = {}
    for n in _ids_from(a.verdict, vrx):
        seen[n] = seen.get(n, 0) + 1
    if kind == "qg":
        # only a repeated *gate* verdict is a fault; a judge that also answers a
        # QQ question (against the prompt) is tolerated, but it cannot pad over a
        # missing QG, which the explicit missing-set catches.
        dups = sorted(n for n in want if seen.get(n, 0) > 1)
        missing = sorted(n for n in want if seen.get(n, 0) == 0)
        extra = sorted(set(seen) - all_q)          # ids not in the question list at all
    else:
        dups = sorted(n for n, c in seen.items() if c > 1)
        missing = sorted(want - set(seen))
        extra = sorted(set(seen) - want)
    if not dups and not missing and not extra:
        print("ids complete and unique")
        sys.exit(0)
    if dups:
        print("repeated: " + ", ".join(f"{label}{n}" for n in dups))
    if missing:
        print("missing: " + ", ".join(f"{label}{n}" for n in missing))
    if extra:
        print("unexpected: " + ", ".join(f"{label}{n}" for n in extra))
    sys.exit(1)


def cmd_check_pair(argv):
    """check-pair <pair-file>

    A cached pairwise verdict is reusable only when it has exactly one valid
    WINNER|A|B|TIE line and no malformed WINNER line. `parse_pair` searches for
    the first match, so a truncated or duplicated file would otherwise be read as
    a judgment without complaint."""
    ap = argparse.ArgumentParser(prog="scores.py check-pair")
    ap.add_argument("pair")
    a = ap.parse_args(argv)
    if not os.path.exists(a.pair):
        print(f"check-pair: missing {a.pair}", file=sys.stderr)
        sys.exit(1)
    valid, bad = [], []
    with open(a.pair, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if not s.upper().startswith("WINNER"):
                continue
            if PAIR_RE.match(s):
                valid.append(s)
            else:
                bad.append(s)
    if len(valid) != 1 or bad:
        print(f"check-pair: {a.pair}: {len(valid)} valid WINNER line(s), "
              f"{len(bad)} malformed", file=sys.stderr)
        for s in bad:
            print(f"  malformed: {s[:80]}", file=sys.stderr)
        sys.exit(1)
    print("pair verdict valid")
    sys.exit(0)


def cmd_check_questions(argv):
    """check-questions <questions-file>

    A fact-QA question list is usable only when it numbers questions 1..N, each
    exactly once. A malformed list otherwise wedges every later fact-QA run: the
    answer/compare validators demand the exact ID set the bad list implies."""
    ap = argparse.ArgumentParser(prog="scores.py check-questions")
    ap.add_argument("questions")
    a = ap.parse_args(argv)
    if not os.path.exists(a.questions):
        print(f"check-questions: missing {a.questions}", file=sys.stderr)
        sys.exit(1)
    ids = []
    with open(a.questions, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            m = re.match(r"^Q(\d+)\s*[:|]", s) or re.match(r"^(\d+)[.)]\s+\S", s)
            if m:
                ids.append(int(m.group(1)))
    if not ids:
        print(f"check-questions: no numbered questions in {a.questions}", file=sys.stderr)
        sys.exit(1)
    seen = Counter(ids)
    dups = sorted(n for n, c in seen.items() if c > 1)
    missing = sorted(set(range(1, max(ids) + 1)) - set(ids))
    if dups or missing:
        if dups:
            print("check-questions: repeated: " + ", ".join(f"Q{n}" for n in dups),
                  file=sys.stderr)
        if missing:
            print("check-questions: missing: " + ", ".join(f"Q{n}" for n in missing),
                  file=sys.stderr)
        sys.exit(1)
    print(f"questions OK: {len(ids)} numbered question(s)")
    sys.exit(0)


def cmd_check_foreword(argv):
    """check-foreword <foreword> <text>

    Every English phrase the translator's foreword puts in double quotation marks
    must be the approved translation's own wording. A first draft quoted
    "Tartar manners" while the text reads "Tartar customs" (Q22's pin), so the
    reader was sent after a phrase the translation never uses. Source terms are
    set in *italics*, mirroring the translation's own presentation; « ... »
    spans quote the source, not the translation, and are not checked; emphasis
    markup is presentation and folds away before comparison."""
    ap = argparse.ArgumentParser(prog="scores.py check-foreword")
    ap.add_argument("foreword")
    ap.add_argument("text")
    a = ap.parse_args(argv)
    raw = read(a.foreword)
    if not raw.strip():
        print("check-foreword FAIL: the foreword is empty", file=sys.stderr)
        sys.exit(1)
    if "\u2014" in raw:
        print("check-foreword FAIL: the foreword uses an em dash; "
              "use commas, semicolons, colons or full stops", file=sys.stderr)
        sys.exit(1)
    fw = raw
    for x, y in _TYPO_MAP.items():
        fw = fw.replace(x, y)
    # Curly double quotes are ASCII now, so one pattern finds both; keep the
    # original case here so a failure quotes the phrase as the reader sees it.
    if fw.count('"') % 2:
        print("check-foreword FAIL: unbalanced double quotation marks", file=sys.stderr)
        sys.exit(1)
    spans = re.findall(r'"([^"\n]+)"', fw)
    ref = _norm_quote(read(a.text))
    missing = []
    for sp in spans:
        q = _norm_quote(sp)
        if len(q) < 3:
            continue
        if q not in ref:
            missing.append(" ".join(sp.split()))
    if missing:
        print("check-foreword FAIL:")
        for m in missing:
            print(f"  - quoted phrase not found in the translation: \"{m}\"")
        print("  - quote the translation's own wording, or set a source-language term in *italics*")
        sys.exit(1)
    print(f"foreword OK: {len(spans)} quoted phrase(s) match the translation")
    sys.exit(0)


def cmd_changed_spans(argv):
    """changed-spans <old> <new> <out>   ->  C01|OLD: .. || NEW: .. (one per change)"""
    old, new, out = argv
    changes = split_changes(read(old), read(new))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for n, o, nw in changes:
            f.write(f"C{n:02d}|OLD: {o} || NEW: {nw}\n")
    print(f"{len(changes)} changed span(s) -> {out}")


# ---------- typeset (deterministic presentation normalisation, no model) ----------

def _smarten_doubles(s):
    """Straight double quotes -> curly. A quote opens after start, whitespace, an
    opening bracket/dash, or an opening quote; it closes otherwise."""
    out = []
    for i, ch in enumerate(s):
        if ch != '"':
            out.append(ch)
            continue
        prev = out[-1] if out else ""
        if prev == "" or prev in " \t([{\u2014\u2013-/\u201c\u2018":
            out.append("\u201c")
        else:
            out.append("\u201d")
    return "".join(out)


def _smarten_singles(s):
    """Straight single quotes -> U+2019 apostrophes, except a matched quoted span
    at a word boundary ('word' -> U+2018...U+2019) so nested quotes stay correct.
    A quote followed by an alphanumeric (a word-internal apostrophe like in
    'Here's the ballet', or an inner opening quote) cannot close a span: the
    scan skips it, and inside a matched span it becomes U+2018 when it opens a
    word, U+2019 otherwise."""
    out = list(s)
    i = 0
    while i < len(s):
        if s[i] != "'":
            i += 1
            continue
        prev = s[i - 1] if i else ""
        if prev.isalnum():
            out[i] = "\u2019"                       # it's, don't, l'heure
            i += 1
            continue
        j = i + 1
        while j < len(s):
            # Neither a word-internal apostrophe nor a word-opening quote can
            # close a span; the close is a quote followed by a non-alphanumeric.
            if s[j] == "'" and not s[j + 1:j + 2].isalnum():
                break
            j += 1
        if j < len(s):
            span = s[i + 1:j]
            nxt = s[j + 1:j + 2]
            if span[:1].isalpha() and any(c.isalnum() for c in span) and not nxt.isalnum():
                out[i], out[j] = "\u2018", "\u2019"  # 'Here's the ballet'
                for k in range(i + 1, j):
                    if s[k] == "'":
                        kprev = s[k - 1] if k else ""
                        if (not kprev.isalnum()) and s[k + 1:k + 2].isalnum():
                            out[k] = "\u2018"        # inner opening quote
                        else:
                            out[k] = "\u2019"        # inner apostrophe
                i = j + 1
                continue
        out[i] = "\u2019"                           # 'tis, 'erbert (elision)
        i += 1
    return "".join(out)


def _smarten_prose(s):
    parts = s.split("`")
    for i in range(0, len(parts), 2):               # even parts are prose, odd code
        parts[i] = _smarten_singles(_smarten_doubles(parts[i]))
    return "`".join(parts)


def smarten_quotes(text):
    """Curly quotes throughout, leaving fenced and inline code spans alone."""
    out, in_fence = [], False
    for line in text.split("\n"):
        ls = line.lstrip()
        if ls.startswith("```") or ls.startswith("~~~"):
            in_fence = not in_fence
            out.append(line)
            continue
        out.append(line if in_fence else _smarten_prose(line))
    return "\n".join(out)


_STRUCTURAL_RE = re.compile(r"^(#{1,6}\s|>|\||```|~~~|[-*+]\s|\d+[.)]\s)")


def _is_structural(stripped):
    return bool(_STRUCTURAL_RE.match(stripped))


def typeset_text(text, indent=2):
    """Normalise presentation deterministically: curly quotes, no blank-line runs,
    no trailing whitespace, exactly one final newline, and the reader's paragraph
    convention - the first paragraph of a section is flush, every later paragraph
    (dialogue included) takes `indent` leading spaces. Idempotent."""
    text = smarten_quotes(text.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [l.rstrip() for l in text.split("\n")]
    collapsed, blank, in_fence = [], False, False
    for l in lines:
        ls = l.lstrip()
        if ls.startswith("```") or ls.startswith("~~~"):
            in_fence = not in_fence
            collapsed.append(l)
            blank = False
            continue
        if in_fence:
            collapsed.append(l)
            continue
        if not l.strip():
            if collapsed and not blank:
                collapsed.append("")
            blank = True
        else:
            collapsed.append(l)
            blank = False
    while collapsed and not collapsed[-1].strip():
        collapsed.pop()

    res, i, n, first_para, in_fence = [], 0, len(collapsed), True, False
    while i < n:
        line = collapsed[i]
        ls = line.lstrip()
        if in_fence:
            res.append(line)
            if ls.startswith("```") or ls.startswith("~~~"):
                in_fence = False
            i += 1
            continue
        if ls.startswith("```") or ls.startswith("~~~"):
            in_fence = True
            res.append(line)
            i += 1
            continue
        if not line.strip():
            res.append("")
            i += 1
            continue
        if ls.startswith("#"):
            res.append(line)
            first_para = True                       # a heading opens a new section
            i += 1
            continue
        if _is_structural(ls):
            res.append(line)
            i += 1
            continue
        pad = "" if first_para else " " * indent
        while i < n and collapsed[i].strip() and not collapsed[i].lstrip().startswith("#") \
                and not _is_structural(collapsed[i].lstrip()):
            res.append(pad + collapsed[i].strip())
            i += 1
        first_para = False
    return "\n".join(res) + "\n"


def cmd_typeset(argv):
    """typeset <in> [<out>] [--indent N] [--check]

    Deterministic presentation pass for the approved final (no model): straight
    quotes/apostrophes -> curly, blank-line runs collapsed, trailing whitespace
    removed, one final newline, and the paragraph convention applied with N spaces
    (default 2; 0 disables; must stay <4 or markdown makes a code block). Writes
    <out> (default: in place). Idempotent. --check only reports; exits 1 when the
    file is not yet normalised."""
    ap = argparse.ArgumentParser(prog="scores.py typeset")
    ap.add_argument("infile")
    ap.add_argument("outfile", nargs="?")
    ap.add_argument("--indent", type=int, default=2)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if not 0 <= a.indent < 4:
        sys.exit("typeset: --indent must be 0-3 (>=4 makes a markdown code block)")
    src = read(a.infile)
    if not src:
        sys.exit(f"typeset: empty or missing {a.infile}")
    out = typeset_text(src, indent=a.indent)
    if a.check:
        if out == src:
            print(f"typeset OK: {a.infile} already normalised")
            return
        print(f"typeset: {a.infile} needs normalisation")
        sys.exit(1)
    dest = a.outfile or a.infile
    if out == src:
        print(f"typeset OK: {dest} unchanged")
        return
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"typeset: {a.infile} -> {dest}")


# ---------- idiomaticity spike (advisory, Item 5) ----------

IDIOM_VERDICT_RE = re.compile(r"^IDIOM(\d+)\s*\|\s*(NATURAL|STIFF|CALQUE)\s*(?:\|\s*(.*))?$", re.I)
IDIOM_CAND_RE = re.compile(r"^IDIOM(\d+)\s*\|\s*(.+)$")


def cmd_idiom_candidates(argv):
    """idiom-candidates <critique> <out> [--category CAT]

    Extract the quoted English spans of every critique entry in the given category
    (default UNIDIOMATIC COLLOCATION) into IDIOMnn|phrase lines, for the
    native-ear idiom judge. Deterministic, advisory."""
    ap = argparse.ArgumentParser(prog="scores.py idiom-candidates")
    ap.add_argument("critique")
    ap.add_argument("out")
    ap.add_argument("--category", default="UNIDIOMATIC COLLOCATION")
    a = ap.parse_args(argv)
    key = _cat_key(a.category)
    lines = []
    for l in read(a.critique).splitlines():
        if not PENTRY_RE.match(l):
            continue
        parts = l.split("|", 2)
        if len(parts) < 3 or _cat_key(parts[1]) != key:
            continue
        q = re.search(r'["\u201c\u201d]([^"\u201c\u201d]+)["\u201c\u201d]', l)
        if q:
            lines.append(f"IDIOM{len(lines) + 1:02d}|{q.group(1).strip()}")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    print(f"{len(lines)} idiomaticity candidate(s) -> {a.out}")


def parse_idiom_verdicts(path):
    out = {}
    for line in read(path).splitlines():
        m = IDIOM_VERDICT_RE.match(line.strip())
        if m:
            out[int(m.group(1))] = (m.group(2).upper(), (m.group(3) or "").strip())
    return out


def parse_idiom_candidates(path):
    out = {}
    for line in read(path).splitlines():
        m = IDIOM_CAND_RE.match(line.strip())
        if m:
            out[int(m.group(1))] = m.group(2).strip()
    return out


def cmd_idiom_report(argv):
    """idiom-report <verdicts> <candidates> <out>

    Join the native-ear judge's verdicts to the candidate phrases and write the
    advisory report (counts + table). Exit 2 when either input is unparseable, 0
    otherwise - the spike never gates anything."""
    ap = argparse.ArgumentParser(prog="scores.py idiom-report")
    ap.add_argument("verdicts")
    ap.add_argument("candidates")
    ap.add_argument("out")
    a = ap.parse_args(argv)
    cands = parse_idiom_candidates(a.candidates)
    verds = parse_idiom_verdicts(a.verdicts)
    if not cands:
        print(f"idiom-report: no IDIOM lines in {a.candidates}", file=sys.stderr)
        sys.exit(2)
    if not verds:
        print(f"idiom-report: no IDIOM lines in {a.verdicts}", file=sys.stderr)
        sys.exit(2)
    counts = {"NATURAL": 0, "STIFF": 0, "CALQUE": 0, "MISSING": 0}
    lines = [
        "# Idiomaticity spike report (advisory)",
        "",
        "A native-ear judge re-rated the critique's UNIDIOMATIC COLLOCATION phrases. "
        "NATURAL = the scan over-flagged; STIFF/CALQUE = the finding holds. This is a "
        "precision signal, never a gate.",
        "",
        "| # | phrase | verdict | reason |",
        "|---|---|---|---|",
    ]
    for n in sorted(cands):
        verdict, reason = verds.get(n, ("MISSING", ""))
        counts[verdict] = counts.get(verdict, 0) + 1
        cell = lambda s: " ".join(s.split()).replace("|", "/")
        lines.append(f"| {n:02d} | {cell(cands[n])} | {verdict} | {cell(reason) or '-'} |")
    lines.append("")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"idiom-report: {counts['NATURAL']} natural, {counts['STIFF']} stiff, "
          f"{counts['CALQUE']} calque, {counts['MISSING']} missing -> {a.out}")


# ---------- reader comprehension test (advisory) ----------

RQUESTION_RE = re.compile(
    r"^RQ(\d+)\s*\|\s*Q:\s*(.*?)\s*\|\s*MUST SAY:\s*(.*?)(?:\s*\|\s*KEY:\s*(.*))?$", re.I)
RANSWER_RE = re.compile(
    r"^RQ(\d+)\s*\|\s*ANSWER:\s*(.*?)\s*\|\s*BASIS:\s*(.*)$", re.I)
NOT_TOLD_RE = re.compile(r"^\s*NOT\s+TOLD\b", re.I)
NO_BASIS_RE = re.compile(r"^\s*(none|n/?a|-|not told|no basis)\s*$", re.I)


def parse_reader_questions(path):
    """Read RQn|Q: ..|MUST SAY: ..|KEY: .. lines -> {n: (question, fact, [key...])}."""
    out = {}
    for line in read(path).splitlines():
        m = RQUESTION_RE.match(line.strip())
        if m:
            keys = [k.strip().casefold() for k in (m.group(4) or "").split(",") if k.strip()]
            out[int(m.group(1))] = (m.group(2).strip(), m.group(3).strip(), keys)
    return out


def parse_reader_answers(path):
    """Read RQn|ANSWER: ..|BASIS: .. lines -> {n: (answer, basis)}."""
    out = {}
    for line in read(path).splitlines():
        m = RANSWER_RE.match(line.strip())
        if m:
            out[int(m.group(1))] = (m.group(2).strip(), m.group(3).strip())
    return out


def reader_gaps(questions, answers):
    """Classify each question against the probe's answer: told / unanswered /
    possible misread (the answer shares none of the fact's KEY terms - a lexical
    heuristic, so a paraphrase can trip it; the report says so)."""
    rows, unanswered, misreads = [], [], []
    for n in sorted(questions):
        q, must, keys = questions[n]
        if n not in answers:
            rows.append((n, "unanswered", q, "", must))
            unanswered.append(n)
            continue
        ans, basis = answers[n]
        if NOT_TOLD_RE.match(ans) or NO_BASIS_RE.match(basis):
            rows.append((n, "unanswered", q, ans, must))
            unanswered.append(n)
            continue
        norm = ans.casefold()
        if keys and not any(k in norm for k in keys):
            rows.append((n, "possible misread", q, f"{ans} (basis: {basis})", must))
            misreads.append(n)
        else:
            rows.append((n, "told", q, f"{ans} (basis: {basis})", must))
    return rows, unanswered, misreads


def cmd_reader_gaps(argv):
    """reader-gaps <questions> <answers> <out> [--gate]

    Compare the monolingual probe's answers to the source facts the questions
    encode and write the report: questions the English target does not answer,
    and answers whose wording shares none of the fact's KEY terms (possible
    misread - a heuristic, never a gate). With --gate, an unanswered question
    exits 3 (the target does not tell the reader a fact the source states), so
    publish can refuse. Exit 2 when either input is unparseable."""
    ap = argparse.ArgumentParser(prog="scores.py reader-gaps")
    ap.add_argument("questions")
    ap.add_argument("answers")
    ap.add_argument("out")
    ap.add_argument("--gate", action="store_true",
                    help="exit 3 when any question is unanswered")
    a = ap.parse_args(argv)
    questions = parse_reader_questions(a.questions)
    answers = parse_reader_answers(a.answers)
    if not questions:
        # An empty question set is a setup failure, not a clean reader test: the
        # gate must never pass because there was nothing to ask.
        print(f"reader-gaps: no RQ lines in {a.questions}", file=sys.stderr)
        sys.exit(3 if a.gate else 2)
    if not answers:
        print(f"reader-gaps: no RQ lines in {a.answers}", file=sys.stderr)
        sys.exit(2)
    rows, unanswered, misreads = reader_gaps(questions, answers)
    def cell(s):
        return " ".join(s.split()).replace("|", "/")
    title = "# Reader-gap report" + (" (GATE)" if a.gate else " (advisory)")
    gate_note = (
        "GATE: an unanswered question blocks publication. A possible misread is a "
        "lexical heuristic and remains advisory."
        if a.gate else
        "The misread check is lexical: an answer that paraphrases the fact without any "
        "of its KEY words is flagged for review, not failed. This report never gates a "
        "candidate - it feeds the critique/polish decisions."
    )
    lines = [
        title,
        "",
        f"{len(rows)} question(s); {len(unanswered)} unanswered; "
        f"{len(misreads)} possible misread(s).",
        "",
        gate_note,
        "",
        "| # | status | question | what the target tells the reader | what it must convey |",
        "|---|---|---|---|---|",
    ]
    for n, status, q, ans, must in rows:
        lines.append(f"| {n} | {status} | {cell(q)} | {cell(ans) or '-'} | {cell(must)} |")
    lines.append("")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"reader-gaps: {len(unanswered)} unanswered, {len(misreads)} possible misread(s) "
          f"of {len(rows)} -> {a.out}")
    if unanswered:
        print("  unanswered: " + ", ".join(f"RQ{n}" for n in unanswered))
    if misreads:
        print("  review: " + ", ".join(f"RQ{n}" for n in misreads))
    if a.gate and unanswered:
        print(f"  GATE FAILED: {len(unanswered)} unanswered question(s)", file=sys.stderr)
        sys.exit(3)


# ---------- reader-question screen: no question may demand a waived gloss ----------

_READER_Q_TOKEN_RE = re.compile(r"[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff]+")
_READER_Q_STOP = frozenset("""
a an the and or but nor not no of in on at to for with from by as is are was
were be been being his her their its it this that these those he she they we
you i him them us my your our who whom whose what which when where why how
does do did done has have had than then there here into onto over under
about after before between through during all any both each few more most
other some such only own same so too very can will just should now would
one two three four real
les des une dans avec pour plus que qui sur par pas son ses mais et la le du de
au aux en un il elle on nous vous ils elles ce cet cette ces mon ton notre
votre leur leurs est sont etre avoir fait comme tout tous toute toutes tres
bien sans sous entre vers chez dont ou quand quoi quel quelle aussi alors
""".split())


def _reader_q_fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower().replace("\u2019", "'")


def _reader_q_words(s):
    return [w for w in _READER_Q_TOKEN_RE.findall(_reader_q_fold(s))]


def waived_gloss_reader_questions(questions_path, brief_path):
    """[(n, reason)] reader questions that demand a gloss a MARK row waived.

    A MARK row whose decision says "no gloss" forbids the translation from
    explaining the kept foreign word (reader-obligations waives its INFER for
    the same reason). A generated question that still asks what that word means
    is unanswerable by design and would fail the reader gate at publish (the
    Ribemont `rue du Dome` question did exactly that). A row that defers the
    sense to the scene ("the paradise context carries it", Verne 2026-12-22)
    does not oblige the text to convey it either, so a definition-demanding
    question is flagged the same way - the two reasons are reported distinctly.
    Detect it from the brief and the question text, not from a model's opinion.
    """
    qs = parse_reader_questions(questions_path)
    waived = []
    for src, note, infer in mark_rows(brief_path):
        if not (mark_row_waives_gloss(note) or mark_row_defers_gloss(note)):
            continue
        spans = re.findall(r"`([^`]+)`", src) or [src]
        lit_words = set()
        for span in spans:
            lit_words |= {w for w in _reader_q_words(span)
                          if len(w) >= 4 and w not in _READER_Q_STOP}
        infer_words = {w for w in _reader_q_words(infer)
                       if len(w) >= 4 and w not in _READER_Q_STOP}
        if lit_words and infer_words:
            waived.append((src.strip(), lit_words, infer_words,
                           mark_row_waives_gloss(note)))
    out = []
    for n in sorted(qs):
        q, must, _keys = qs[n]
        hay = set(_reader_q_words(q)) | set(_reader_q_words(must))
        must_words = set(_reader_q_words(must))
        for src, lit_words, infer_words, waives in waived:
            if not (lit_words & hay):
                continue
            if not waives and not DEFINITION_STEM_RE.match(_reader_q_fold(q)):
                continue  # deferred row: only definitional interrogatives drop
            overlap = {w for w in infer_words
                       if any(w == mw or (min(len(w), len(mw)) >= 4
                                          and (w.startswith(mw) or mw.startswith(w)))
                              for mw in must_words)}
            if len(overlap) >= min(2, len(infer_words)):
                why = (f"demands a gloss the brief's MARK decision waives ({src!r})"
                       if waives else
                       f"demands the meaning of a term the MARK decision defers "
                       f"to context ({src!r})")
                out.append((n, f"{why}: {', '.join(sorted(overlap))}"))
                break
    return out


def cmd_drop_waived_questions(argv):
    """drop-waived-questions <questions> --brief <brief>

    Remove reader-probe questions that demand a gloss a MARK row waived and
    renumber the survivors consecutively. Prints each drop; exit 2 when the
    questions or brief are unreadable/unparseable, 0 otherwise.
    """
    ap = argparse.ArgumentParser(prog="scores.py drop-waived-questions")
    ap.add_argument("questions")
    ap.add_argument("--brief", required=True)
    a = ap.parse_args(argv)
    if not (os.path.isfile(a.questions) and os.path.isfile(a.brief)):
        print("drop-waived-questions: unreadable questions or brief", file=sys.stderr)
        return 2
    qs = parse_reader_questions(a.questions)
    if not qs:
        print(f"drop-waived-questions: no RQ lines in {a.questions}", file=sys.stderr)
        return 2
    bad = waived_gloss_reader_questions(a.questions, a.brief)
    if not bad:
        return 0
    dropped = {n for n, _ in bad}
    for n, why in bad:
        print(f"drop-waived-questions: dropped RQ{n} ({why})")
    out_lines, new = [], 0
    for line in read(a.questions).splitlines():
        m = RQUESTION_RE.match(line.strip())
        if m:
            if int(m.group(1)) in dropped:
                continue
            new += 1
            line = re.sub(r"^(\s*)RQ\d+", rf"\g<1>RQ{new}", line)
        out_lines.append(line)
    with open(a.questions, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines).rstrip("\n") + "\n")
    print(f"drop-waived-questions: dropped {len(dropped)} of {len(qs)} question(s); "
          f"{new} remain")
    return 0


SHADOW_DISP_RE = re.compile(
    r"^Q(\d+)\s*\|\s*(KEEP TARGET|KEEP SHADOW|BOTH WRONG)\s*\|\s*(.+)$", re.I)


def shadow_rows(target, shadow):
    """Compare two answer sets question by question. A question missing from
    either side is a DIFF: the two readings do not both cover the fact."""
    rows = []
    for n in sorted(set(target) | set(shadow)):
        a, b = target.get(n, ""), shadow.get(n, "")
        ok = bool(a) and bool(b) and answers_agree(a, b)
        rows.append((n, "AGREE" if ok else "DIFF", a, b))
    return rows


def cmd_shadow_diff(argv):
    """shadow-diff <target-answers> <shadow-answers> <out> [--check <dispositions>]

    Compare the target's own answers to the source fact questions with the
    shadow the target's answers. Agreement means two independent English texts
    carry the same fact; DIFF is a review flag, not proof of a fault. With
    --check, require one disposition line per DIFF:
        Q<n>|KEEP TARGET|<reason>
        Q<n>|KEEP SHADOW|<reason>
        Q<n>|BOTH WRONG|<reason>
    Exit 3 when a disposition is missing, 2 when either answer file is unreadable."""
    ap = argparse.ArgumentParser(prog="scores.py shadow-diff")
    ap.add_argument("target_answers")
    ap.add_argument("shadow_answers")
    ap.add_argument("out")
    ap.add_argument("--check", metavar="DISPOSITIONS")
    ap.add_argument("--questions",
                    help="source question file; require both answer sets to cover it exactly")
    a = ap.parse_args(argv)
    target = _answers(a.target_answers)
    shadow = _answers(a.shadow_answers)
    if not target:
        print(f"shadow-diff: no Q lines in {a.target_answers}", file=sys.stderr)
        sys.exit(2)
    if not shadow:
        print(f"shadow-diff: no Q lines in {a.shadow_answers}", file=sys.stderr)
        sys.exit(2)
    if a.questions:
        expected = set(_question_text(a.questions))
        if not expected:
            print(f"shadow-diff: no question IDs in {a.questions}", file=sys.stderr)
            sys.exit(2)
        for path, label in ((a.target_answers, "target"), (a.shadow_answers, "shadow")):
            ids = _ids_from(path, r"^Q(\d+)\s*[:|]")
            seen = Counter(ids)
            dups = sorted(n for n, c in seen.items() if c > 1)
            missing = sorted(expected - set(ids))
            extra = sorted(set(ids) - expected)
            if dups or missing or extra:
                print(f"shadow-diff: {label} answers do not cover the question set"
                      + (f"; repeated {dups}" if dups else "")
                      + (f"; missing {missing}" if missing else "")
                      + (f"; unexpected {extra}" if extra else ""), file=sys.stderr)
                sys.exit(2)
    rows = shadow_rows(target, shadow)
    diffs = [n for n, status, _, _ in rows if status == "DIFF"]
    def cell(s):
        return " ".join((s or "").split()).replace("|", "/")
    lines = [
        "# Shadow-translation consensus check",
        "",
        f"{len(rows)} question(s); {len(diffs)} disagreement(s).",
        "",
        "Both texts are independent English readings of the same source. AGREE means "
        "they carry the same fact; DIFF is a review flag, not proof of a fault. "
        "Disposition every DIFF before publication.",
        "",
        "| Q | status | target | shadow |",
        "|---|---|---|---|",
    ]
    for n, status, ta, sa in rows:
        lines.append(f"| {n} | {status} | {cell(ta) or '-'} | {cell(sa) or '-'} |")
    lines.append("")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"shadow-diff: {len(diffs)} disagreement(s) of {len(rows)} -> {a.out}")
    if diffs:
        print("  review: " + ", ".join(f"Q{n}" for n in diffs))
    if a.check:
        dispositions = {}
        if diffs and not os.path.exists(a.check):
            print(f"shadow-diff: no disposition file {a.check}; every DIFF needs "
                  f"Q<n>|KEEP TARGET|KEEP SHADOW|BOTH WRONG|<reason>",
                  file=sys.stderr)
            sys.exit(3)
        if os.path.exists(a.check):
            for line in read(a.check).splitlines():
                m = SHADOW_DISP_RE.match(line.strip())
                if m:
                    dispositions[int(m.group(1))] = (m.group(2).upper(), m.group(3).strip())
        missing = [n for n in diffs if n not in dispositions]
        if missing:
            print("  missing disposition(s): " + ", ".join(f"Q{n}" for n in missing),
                  file=sys.stderr)
            sys.exit(3)
        print(f"shadow-diff: {len(diffs)} disagreement(s) dispositioned")


ITALIC_RE = re.compile(r"\*([^*\n]+)\*")
NUMBER_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")


def _protected_terms(path):
    terms = []
    for line in read(path).splitlines():
        t = line.strip()
        if t and not t.startswith("#"):
            terms.append(t)
    return sorted(set(terms), key=len, reverse=True)


def _term_counts(text, terms):
    low = text.casefold()
    out = {}
    for t in terms:
        pat = r"(?<!\w)" + re.escape(t.casefold()) + r"(?!\w)"
        out[t] = len(re.findall(pat, low))
    return out


def _span_counts(text):
    return Counter(" ".join(m.split()) for m in ITALIC_RE.findall(text))


def _number_counts(text):
    return Counter(NUMBER_RE.findall(text))


def cmd_tokens_diff(argv):
    """tokens-diff <old> <new> <terms> <out> [--allow <file>]

    Compare two versions of a text for mechanical regressions: protected terms
    (one per line in <terms>), italic spans, and numbers. A count that falls is
    a LOST item; a count that rises is ADDED. Items listed in --allow are marked
    ALLOWED and do not fail. Exit 3 on any unallowed loss, 2 on a missing input."""
    ap = argparse.ArgumentParser(prog="scores.py tokens-diff")
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("terms")
    ap.add_argument("out")
    ap.add_argument("--allow", metavar="FILE")
    a = ap.parse_args(argv)
    for p in (a.old, a.new, a.terms):
        if not os.path.exists(p):
            print(f"tokens-diff: missing {p}", file=sys.stderr)
            sys.exit(2)
    old = read(a.old)
    new = read(a.new)
    terms = _protected_terms(a.terms)
    allowed = set()
    if a.allow:
        allowed = {t.strip().casefold() for t in read(a.allow).splitlines()
                   if t.strip() and not t.strip().startswith("#")}

    def rows(old_counts, new_counts, kind):
        out = []
        for item in sorted(set(old_counts) | set(new_counts)):
            o, n = old_counts.get(item, 0), new_counts.get(item, 0)
            if o == n:
                continue
            status = "LOST" if n < o else "ADDED"
            if status == "LOST" and item.casefold() in allowed:
                status = "ALLOWED"
            out.append((kind, item, o, n, status))
        return out

    all_rows = (rows(_term_counts(old, terms), _term_counts(new, terms), "term")
                + rows(_span_counts(old), _span_counts(new), "italic")
                + rows(_number_counts(old), _number_counts(new), "number"))
    lost = [r for r in all_rows if r[4] == "LOST"]
    def cell(s):
        return " ".join(str(s).split()).replace("|", "/")
    lines = [
        "# Protected-token diff",
        "",
        f"old: {a.old}",
        f"new: {a.new}",
        f"{len(lost)} unallowed loss(es), {len(all_rows) - len(lost)} other change(s).",
        "",
        "| kind | item | old | new | status |",
        "|---|---|---|---|---|",
    ]
    for kind, item, o, n, status in all_rows:
        lines.append(f"| {kind} | {cell(item)} | {o} | {n} | {status} |")
    lines.append("")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"tokens-diff: {len(lost)} unallowed loss(es), {len(all_rows)} change(s) -> {a.out}")
    for kind, item, o, n, status in lost:
        print(f"  LOST {kind}: {item!r} ({o} -> {n})")
    if lost:
        sys.exit(3)


# --- mechanical coverage backstop (docs/similar-projects-review.md, candidate 2) ---
# Our coverage authority is judge-marked alignment (S<n> | OK|MISSING|CHANGED),
# and our own pilot notes record that models MISS the "nothing omitted"
# question. A deterministic structural comparison is an independent backstop
# that does not depend on judges being attentive. Deliberately limited to the
# language-agnostic signals Tolmach proved transferable: paragraph-count parity
# and a length-ratio band. Numeric-token multiset diffing is deliberately NOT
# done here - French writes "deux cents" where English writes "200", so digits
# alone would generate false assurance (Tolmach refuses spelled-out numbers for
# the same reason). This is an ADVISORY companion: it informs, never gates;
# promotion to a hard gate only if it earns it.

COVERAGE_RATIO_LO = 0.55   # Tolmach's measured band, final/source
COVERAGE_RATIO_HI = 1.6


def _paragraph_blocks(text):
    """Non-empty paragraph blocks of a text (blank-line separated)."""
    return [p for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def coverage_parity(source_text, target_text):
    """Structural comparison of two texts for the coverage backstop. Returns a
    dict: paragraph counts on both sides, the char-length ratio (target/
    source, None when the source carries no characters), whether the ratio
    falls outside the band, and the indices of target paragraphs that repeat
    the immediately preceding one verbatim (modulo whitespace). Paragraph
    counts differing is normal for literary prose (French dialogue sets one
    line per speech; English may merge them) - it is a hint, never a verdict."""
    src = _paragraph_blocks(source_text)
    tgt = _paragraph_blocks(target_text)
    ratio = (len(target_text or "") / len(source_text)) if source_text else None
    ratio_flag = ratio is None or not (COVERAGE_RATIO_LO <= ratio <= COVERAGE_RATIO_HI)
    repeats = []
    prev = None
    for i, p in enumerate(tgt):
        s = " ".join(p.split())
        if prev is not None and s == prev:
            repeats.append(i)
        prev = s
    return {"source_paragraphs": len(src), "target_paragraphs": len(tgt),
            "ratio": ratio, "ratio_flag": ratio_flag, "repeats": repeats}


def cmd_coverage_backstop(argv):
    """coverage-backstop <source> <target>

    Advisory structural backstop beside judge-marked alignment: paragraph
    parity, length-ratio band and repeated-block detection. Exit 0 whenever
    the inputs can be evaluated - findings are reported, not enforced (the
    docstring above states why); exit 2 when an input is missing, unreadable
    or carries no content to compare against."""
    ap = argparse.ArgumentParser(prog="scores.py coverage-backstop")
    ap.add_argument("source")
    ap.add_argument("target")
    a = ap.parse_args(argv)
    for p in (a.source, a.target):
        if not os.path.exists(p):
            print(f"coverage-backstop: missing {p}", file=sys.stderr)
            sys.exit(2)
    try:
        src = read(a.source)
        tgt = read(a.target)
    except OSError as e:
        print(f"coverage-backstop: unreadable input: {e}", file=sys.stderr)
        sys.exit(2)
    if not src.strip():
        print("coverage-backstop: source carries no content - nothing to compare",
              file=sys.stderr)
        sys.exit(2)
    res = coverage_parity(src, tgt)
    ratio_txt = ("%.2f" % res["ratio"]) if res["ratio"] is not None else "n/a"
    warnings = []
    if res["source_paragraphs"] != res["target_paragraphs"]:
        warnings.append(
            f"paragraph counts differ: source {res['source_paragraphs']}, "
            f"target {res['target_paragraphs']} - check for dropped or merged blocks")
    if res["ratio_flag"]:
        warnings.append(
            f"length ratio {ratio_txt} outside band {COVERAGE_RATIO_LO}-"
            f"{COVERAGE_RATIO_HI} (target/source chars) - possible omission or padding")
    for i in res["repeats"]:
        warnings.append(f"target paragraph {i + 1} repeats the previous one verbatim")
    print(f"coverage-backstop: source {res['source_paragraphs']} paragraph(s), "
          f"target {res['target_paragraphs']}, length ratio {ratio_txt}")
    for w in warnings:
        print(f"  WARNING: {w}")
    print(f"coverage-backstop: {len(warnings)} warning(s) "
          "(advisory - judge-marked alignment remains the coverage authority)")


# --- edit-guards on fixer-staged repairs (docs/similar-projects-review.md, candidate 3) ---
# Tolmach refuses a proposed edit when pure string checks say the replacement is
# worse than what it replaces: source-language leakage into the replacement,
# silent deletion, repeated filler. Our fixers rewrite whole texts rather than
# patching spans, so the guards judge what the fixer ACTUALLY WROTE: the diff
# between the text being replaced and the staged text. Two consequences shape
# the rules:
#   - only delta tokens are judged, so passages the fixer left alone (legitimate
#     French titles, epigraphs, pinned names) can never trigger a leak flag;
#   - a delta n-gram that already appeared in the previous text is likewise
#     exempt: re-emphasising an existing phrase is not new leakage.
# Deliberately NOT ported: Tolmach's trailing-repetition rule - their patches are
# span-anchored, ours are whole-text, and consecutive-duplicate detection lives
# in coverage-backstop. A rejected edit only ever refuses to stage; it never
# approves anything, so the guards are additive stopping power.
# Exit codes follow house convention: 0 clean, 1 on violations (one labelled line
# each), 2 when the inputs are unusable (missing file, empty source).

GUARD_LEAK_RUN = 6          # prozetta/Tolmach: >= 6 consecutive folded words shared with the source
GUARD_SHRINK_FLOOR = 0.4    # Tolmach: a replacement below 0.4x the original is a silent deletion
GUARD_FILLER_SHARE = 0.38   # Tolmach, measured over 12,506 paragraphs: > 38% function words
GUARD_FILLER_MIN_TOKENS = 4  # tiny deltas are noise; do not judge a filler share on them

# French function words for the filler-skeleton guard. Derived from this repo's
# own language data (languages.py's French frequency-table keys plus the French
# stop-word profile), minus every member that collides with an ordinary English
# word - counting those would flag legitimate English. Three derivational notes,
# all pinned by drift tests in tests/test_scores.py:
#   - members are written in their ACCENT-FOLDED form, because _guard_tokens
#     strips accents before comparing ("être" matches as "etre");
#   - collisions excluded outright: "a" (folds from "à"), "car", "son", "ton",
#     "as", "plus", "non", "oui", "dit", "fait", "vers" (English: a line of
#     poetry), and "encore" (common enough in English prose that a stray hit
#     would erode trust in the guard);
#   - "ma" and "nos" are deliberate additions beyond the source data: the
#     frequency table simply omits them, and neither collides with English.
# What remains is the grammatical skeleton (articles, pronouns, prepositions,
# auxiliaries, conjunctions) - exactly what a leaked French sentence is made of.
GUARD_FRENCH_WORDS = frozenset("""
ai au aux avoir avait avec alors aussi bien ca ce cela chez comme dans de des
donc dont du elle elles en entre est et etait etre il ils je la le les lui
leur leurs mais ma meme mes moi moins mon ne notre nos nous ont ou pas par
peut pour quand que qui quoi sa ses se si sont sans sous sur suis tes toi
tout tous toute toutes tres tu un une uns votre vos vous
""".split())

_GUARD_MARK_RE = re.compile(r"[\u0300-\u036f]")  # combining marks left by NFD


def _guard_tokens(text):
    """Folded word tokens for guard comparisons: NFD-normalised, accents
    stripped, case-folded, punctuation-delimited. 'École' == 'ecole';
    "l'arbre" -> ['l', 'arbre']; digits kept as tokens."""
    folded = unicodedata.normalize("NFD", text or "")
    folded = _GUARD_MARK_RE.sub("", folded).casefold()
    return re.findall(r"\w+", folded, flags=re.UNICODE)


def _guard_ngrams(tokens, n):
    """The n-word windows of a token list (empty when shorter than n)."""
    if len(tokens) < n:
        return []
    return [tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]


def _guard_delta(before_tokens, after_tokens):
    """(start, end) spans of `after_tokens` the fixer actually wrote.

    Opcodes carry both sides; the guard judges only what was WRITTEN, so the
    returned ranges index the AFTER list - for "insert" that is the whole new
    stretch (the before range is empty), for "replace" it is the swapped-in
    tokens. autojunk is off deliberately: the default heuristic treats frequent
    elements as junk and would hide diffs concentrated on common words - exactly
    where a leaked skeleton lives."""
    sm = difflib.SequenceMatcher(None, before_tokens, after_tokens, autojunk=False)
    return [(j1, j2) for tag, _i1, _i2, j1, j2 in sm.get_opcodes()
            if tag in ("replace", "insert")]


def cmd_edit_guards(argv):
    """edit-guards <before> <after> <source>

    Deterministic quality gates on a fixer-staged edit: the staged text replaces
    <before>, judged against the <source> it translates. Refuses (exit 1, one
    labelled line per violation) on silent deletion, on newly written runs of
    >= GUARD_LEAK_RUN words matching the source verbatim, or — for a French
    profile — on a rewrite whose newly written tokens are dominated by French
    function words. Exit 2 on missing/unreadable inputs or an empty source.
    See the section comment above for why only delta tokens are judged."""
    ap = argparse.ArgumentParser(prog="scores.py edit-guards")
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("source")
    a = ap.parse_args(argv)
    for p in (a.before, a.after, a.source):
        if not os.path.exists(p):
            print(f"edit-guards: missing {p}", file=sys.stderr)
            sys.exit(2)
    try:
        before_text = read(a.before)
        after_text = read(a.after)
        source_text = read(a.source)
    except OSError as e:
        print(f"edit-guards: unreadable input: {e}", file=sys.stderr)
        sys.exit(2)
    if not source_text.strip():
        print("edit-guards: source carries no content - nothing to judge", file=sys.stderr)
        sys.exit(2)
    before_tokens = _guard_tokens(before_text)
    after_tokens = _guard_tokens(after_text)
    source_tokens = _guard_tokens(source_text)
    violations = []
    # 1. Silent deletion: the rewrite dropped most of what was there.
    if before_tokens and len(after_tokens) < GUARD_SHRINK_FLOOR * len(before_tokens):
        violations.append(
            f"shrink: staged text is {len(after_tokens)}/{len(before_tokens)} tokens "
            f"({len(after_tokens) / len(before_tokens):.2f}x) - below the "
            f"{GUARD_SHRINK_FLOOR} floor; silent deletion suspected")
    # 2. Source leakage: newly written words reproducing the source verbatim.
    # Runs already present in the previous text are exempt (not new writing).
    delta_spans = _guard_delta(before_tokens, after_tokens)
    src_grams = set(_guard_ngrams(source_tokens, GUARD_LEAK_RUN))
    old_grams = set(_guard_ngrams(before_tokens, GUARD_LEAK_RUN))
    leak_hits = []
    for i1, i2 in delta_spans:
        for g in _guard_ngrams(after_tokens[i1:i2], GUARD_LEAK_RUN):
            if g in src_grams and g not in old_grams:
                leak_hits.append(g)
    if leak_hits:
        violations.append(
            f"leak: {len(leak_hits)} new run(s) of >= {GUARD_LEAK_RUN} words match the "
            f"source verbatim; first: \"{' '.join(leak_hits[0])}\"")
    # 3. Filler skeleton: the rewrite is mostly French grammar words. Only the
    # French profile has a curated function-word list; other profiles skip this
    # guard loudly rather than guessing.
    if _ACTIVE_SOURCE_NAME.lower() != "french":
        print("edit-guards: filler guard skipped (active profile is not French)")
    else:
        delta_tokens = [t for i1, i2 in delta_spans for t in after_tokens[i1:i2]]
        if len(delta_tokens) >= GUARD_FILLER_MIN_TOKENS:
            filler = sum(1 for t in delta_tokens if t in GUARD_FRENCH_WORDS)
            share = filler / len(delta_tokens)
            if share > GUARD_FILLER_SHARE:
                violations.append(
                    f"filler: {filler}/{len(delta_tokens)} newly written tokens are French "
                    f"function words ({share:.0%} > {GUARD_FILLER_SHARE:.0%}) - the source "
                    "skeleton is leaking into the rewrite")
    if violations:
        print(f"edit-guards: REJECTED {len(violations)} violation(s)")
        for v in violations:
            print(f"  - {v}")
        sys.exit(1)
    print(f"edit-guards: ok ({len(after_tokens)} tokens compared, "
          f"{sum(i2 - i1 for i1, i2 in delta_spans)} rewritten)")


def cmd_polish_review(argv):
    """polish-review --changes <f> --dir <verdicts> --alias <a> [--out-flags <f>]

    Aggregate the non-producing judges' change review: OK / ADDED / OVERCORRECTED /
    LOST per changed span. FAIL if a majority flags any span, CONTESTED on a lone
    dissent; exit 0/3/2. The flags file is a fix list for repair."""
    ap = argparse.ArgumentParser(prog="scores.py polish-review")
    ap.add_argument("--changes", required=True)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--alias", required=True)
    ap.add_argument("--out-flags")
    a = ap.parse_args(argv)

    changes = parse_changes(a.changes)
    if not changes:
        print(f"{a.alias} change-review: no changed spans")
        sys.exit(0)
    status, fails, contested, detail = review_status(changes, gate_files(a.dir, a.alias))
    print(f"{a.alias} change-review: {status}"
          + (f" fails={fails}" if fails else "")
          + (f" contested={contested}" if contested else ""))
    for n in sorted(detail):
        _o, nw = changes[n]
        print(f"  C{n:02d}: {nw[:90]}")
        for judge, verdict, reason in sorted(detail[n]):
            print(f"    {judge}: {verdict} - {reason}")
    if a.out_flags:
        os.makedirs(os.path.dirname(a.out_flags) or ".", exist_ok=True)
        with open(a.out_flags, "w", encoding="utf-8") as f:
            f.write(f"# Change-review flags for {a.alias} ({status})\n\n")
            for n in sorted(detail):
                o, nw = changes[n]
                f.write(f"## C{n:02d} (change review): {o}  =>  {nw}\n")
                for judge, verdict, reason in sorted(detail[n]):
                    f.write(f"- {judge}: {verdict} - {reason}\n")
                f.write("\n")
            if not detail:
                f.write("No change-review flags.\n")
    print(f"CHANGE-REVIEW {status}")
    sys.exit({"PASS": 0, "CONTESTED": 3, "FAIL": 2}[status])


def cmd_pick(argv):
    ap = argparse.ArgumentParser(prog="scores.py pick")
    ap.add_argument("--mapping")
    ap.add_argument("--gate", required=True)
    ap.add_argument("--pairs")
    ap.add_argument("--factqa")
    ap.add_argument("--adjudicate", help="dir of judge verdicts on <alias>.adj.md questions")
    ap.add_argument("--align", help="dir of sentence-coverage verdicts (<alias>--<judge>.md)")
    ap.add_argument("--cand", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--terms")
    ap.add_argument("--binding", help="glossary: enforce bold article-bearing names verbatim")
    ap.add_argument("--inventions", help="pinned-inventions table: enforce each pinned name verbatim")
    ap.add_argument("--source")
    ap.add_argument("--out-sheet", required=True)
    ap.add_argument("--out-shortlist-dir")
    ap.add_argument("--out-summary",
                    help="also write a machine-readable verdict summary (JSON) here")
    ap.add_argument("--mode", default="panel", choices=["panel", "single"],
                    help="pipeline mode recorded in the summary; single-mode runs "
                         "are plumbing and cannot certify")
    ap.add_argument("--min-prob", type=float, default=0.75)
    ap.add_argument("--force-escalate", action="store_true",
                    help="force ESCALATE (used when the calibration gate is not trusted)")
    ap.add_argument("--panel-unreliable", action="store_true",
                    help="the pairs phase stopped after its reliability probe failed; "
                         "aggregate the partial pairs for statistics and escalate on the "
                         "order-consistency floor instead of demanding missing pairs")
    ap.add_argument("--judges", default="",
                    help="space/comma separated judge aliases expected in every pairwise file")
    ap.add_argument("--require-factqa", action="store_true",
                    help="refuse a clean candidate with no fact-QA comparison file")
    ap.add_argument("aliases", nargs="+")
    a = ap.parse_args(argv)

    qs = parse_questions(a.questions)
    terms = load_terms(a.terms)
    names = binding_article_names(a.binding)
    source = read(a.source) if a.source else None
    baselines = {al for al in a.aliases if al.endswith(BASELINE_SUFFIX)}

    texts = {al: read(os.path.join(a.cand, al + ".md")) for al in a.aliases}
    producer_texts = [texts[al] for al in a.aliases if al not in baselines]
    suspect = suspect_terms(producer_texts, terms, names)
    active_terms = [t for t in terms if t not in suspect]
    if suspect:
        print("pick: term(s) absent from every candidate, treated as advisory: "
              + ", ".join(repr(t) for t in suspect), file=sys.stderr)

    rows, need_adjudication = [], []
    for alias in a.aliases:
        text = texts[alias]
        status, fails, contested, detail = gate_status(qs, gate_files(a.gate, alias))
        if a.require_factqa and alias not in baselines:
            if not a.factqa:
                sys.exit("pick: --require-factqa needs --factqa")
            cmp1 = os.path.join(a.factqa, alias + ".cmp.md")
            if not os.path.exists(cmp1):
                print(f"pick: missing fact-QA comparison for {alias}: {cmp1}",
                      file=sys.stderr)
                sys.exit(5)
        try:
            miss = factqa_miss(a.factqa, alias)
        except FactqaIncomplete as e:
            print(f"pick: invalid fact-QA evidence for {alias}: {e}", file=sys.stderr)
            sys.exit(5)
        fq_status = None
        if miss:
            write_adjudication_questions(a.factqa, alias, miss)
            fq_status, fq_detail = factqa_adjudication(a.factqa, a.adjudicate, alias, miss)
            detail = dict(detail); detail.update(fq_detail)
            if fq_status == "FAIL":
                status = "FAIL"
            elif fq_status == "PASS":
                pass  # back-translation noise, cleared by both judges with the source
            elif status != "FAIL":
                status = "CONTESTED"
                if fq_status is None:
                    need_adjudication.append(alias)
        pres, tot = term_presence(text, active_terms) if active_terms else (0, 0)
        termstr = (f"{pres}/{tot}" if tot else "-")
        if suspect:
            termstr += f" (+{len(suspect)} suspect)"
        consistency = term_consistency(text, active_terms)
        if consistency:
            termstr += f" (+{len(consistency)} divergent)"
        if tot and pres < tot:
            status = "FAIL"
        pinned = pinned_names(a.inventions) if a.inventions else []
        nmiss = missing_binding_names(text, names) + missing_pinned(text, pinned)
        namestr = "ok" if not nmiss else "missing=" + ",".join(nmiss)
        if nmiss:
            status = "FAIL"
        cov = alignment_status(a.align, alias) if a.align else {}
        n_align = len(gate_files(a.align, alias)) if a.align else 0
        if not n_align:
            covstr = "-"
        elif n_align < 2:
            # One judge cannot reach the majority threshold, so a MISSING sentence
            # could be sitting in the gap. That is unverified coverage, not clean
            # coverage: it keeps the candidate out of the shipping pool.
            covstr = "partial"
            if status == "PASS":
                status = "CONTESTED"
        else:
            covstr = ",".join(f"S{n}x{len(js)}" for n, js in cov.items()) or "ok"
        if cov:
            status = "FAIL"
        rows.append({"alias": alias, "status": status, "fails": fails, "contested": contested,
                     "flips": gate_flips(gate_files(a.gate, alias)),
                     "detail": detail, "factqa": miss, "fq_status": fq_status, "terms": termstr,
                     "names": namestr,
                     "coverage": covstr, "coverage_detail": cov,
                     "consistency": consistency,
                     "stylo": stylometry(text, source)})

    clean = [r["alias"] for r in rows if r["status"] == "PASS"]
    contested_aliases = [r["alias"] for r in rows if r["status"] == "CONTESTED"]
    pairs = [p for p in pair_files(a.pairs) if p[0] in clean and p[1] in clean]
    judge_list = a.judges.replace(",", " ").split() if a.judges else []
    judges = sorted(set(judge_list)) if judge_list else sorted({j for _, _, j, _ in pairs})
    if a.panel_unreliable and pairs:
        # The pairs phase bought one probe pair in both orders and stopped
        # because its order-consistency was below the floor. Aggregate what was
        # bought: decide() returns ESCALATE on the same floor, and the sheet's
        # gate-health ranking supplies the advisory/auto choice.
        need = []
    elif judges:
        # The full planned set: every unordered pair in both display orders, for
        # every judge. A single surviving order is not a covered pair; ranking on
        # it would auto-select from one judgment.
        expected = []
        for x, y in itertools.combinations(sorted(clean), 2):
            for j in judges:
                expected.append((x, y, j))
                expected.append((y, x, j))
        have = {(x, y, j) for x, y, j, _ in pairs}
        missing = [e for e in expected if e not in have]
        need = sorted({al for x, y, _ in missing for al in (x, y)})
    else:
        have = {tuple(sorted((x, y))) for x, y, _, _ in pairs}
        need = sorted({al for x, y in itertools.combinations(sorted(clean), 2)
                       if (x, y) not in have for al in (x, y)})

    ranking, stats, strength, outs, per_judge = [], {}, {}, [], {}
    winner, reason, shortlist, fallback = None, "", [], []
    fallback_reason = ""
    rerun, fqa_rerun = [], []
    if clean and not need and len(clean) >= 2:
        outs = outcomes(pairs)
        strength = bradley_terry(clean, outs)
        judges = sorted({j for _, _, j, _ in pairs})
        per_judge = {j: bradley_terry(clean, [o for o in outs if o[3] == j]) for j in judges}
        pj_rank = {j: {al: i + 1 for i, al in enumerate(sorted(clean, key=lambda x: -st[x]))}
                   for j, st in per_judge.items()}
        for al in sorted(clean, key=lambda x: -strength[x]):
            w = sum(wt for wn, _, wt, _ in outs if wn == al)
            n = sum(wt for wn, ls, wt, _ in outs if al in (wn, ls))
            vb = []
            for b in sorted(baselines):
                if b != al and b in clean:
                    wa, tot = head_to_head(outs, al, b)
                    vb.append(f"{b}:{wa:g}/{tot:g}")
            ranking.append({"alias": al, "strength": strength[al],
                            "win_pct": 100 * w / n if n else 0,
                            "per_judge": {j: pj_rank[j][al] for j in judges},
                            "vs_baselines": " ".join(vb) or "-"})
        stats = agreement_stats(pairs)
        winner, reason = decide(clean, strength, outs, per_judge, baselines, a.min_prob,
                               stats=stats)
        if not winner:
            shortlist = [r["alias"] for r in ranking if r["alias"] not in baselines][:3]
    elif clean and len(clean) == 1:
        winner, reason = decide(clean, {clean[0]: 1.0}, [], {}, baselines, a.min_prob)
    elif not clean:
        winner, reason = pick_fallback(rows, baselines)
        if winner:
            fb_rows = [r for r in rows if r["status"] == "CONTESTED"
                       and r["alias"] not in baselines]
            fallback = sorted(((fault_ledger(r)[0], r) for r in fb_rows), key=lambda t: t[0])
        else:
            fallback_reason = reason
            reason = reason or "no candidate passes the fidelity gate"
    else:
        reason = "pairwise judgments missing"

    if contested_aliases:
        # A contested candidate blocks only while a resolution is still pending
        # (an unrun gate/adj rerun). Once those reruns have happened and the
        # dissent persists, the candidate is unshippable: exclude it rather than
        # blocking a clean winner every judge ranks first.
        shortlist = [r["alias"] for r in ranking if r["alias"] not in baselines][:3]
        todo = []
        if need_adjudication:
            todo.append("pipeline.sh <slug> factqa-adjudicate")
        # Only a gate-contested alias (a judge's No on a question) can be resolved
        # by re-running the gate, and only once: after a rerun a persisting dissent
        # is a standing note - escalate with a ranking rather than loop forever.
        gate_contested = {r["alias"] for r in rows if r["contested"]}
        already_rerun = {al for al in contested_aliases
                         if any(run >= 2 for _j, run, _p in gate_files(a.gate, al))}
        rerun = [al for al in contested_aliases
                 if al not in need_adjudication and al in gate_contested and al not in already_rerun]
        if rerun:
            todo.append("pipeline.sh <slug> gate 2")
        # A split fact-QA adjudication (a lone No on an adjudicated fact) gets the
        # same single rerun as a contested gate: re-ask the judges once as -r2;
        # after that a persisting dissent is a standing note (1 of 6), not an
        # endless loop. Without this, gem's 1-of-3 No held ds-A-F at CONTESTED
        # with no mechanism to resolve it.
        fq_contested = {r["alias"] for r in rows if r["fq_status"] == "CONTESTED"}
        already_fq_rerun = {al for al in contested_aliases
                            if any(run >= 2 for _j, run, _p in gate_files(a.adjudicate, al))}
        fqa_rerun = [al for al in contested_aliases
                     if al in fq_contested and al not in already_fq_rerun]
        if fqa_rerun:
            todo.append("pipeline.sh <slug> factqa-adjudicate 2")
        if todo:
            winner = None
            reason = ("unresolved for " + ", ".join(contested_aliases) +
                      " (one judge's No, not confirmed) - run: " + "; ".join(todo) + "; then pick again")
        elif winner:
            others = [a for a in contested_aliases if a != winner]
            if others:
                reason += ("; excluded as unshippable: " + ", ".join(others)
                           + " (gate contested)")
        else:
            reason = fallback_reason or (
                "unresolved and not auto-resolvable (dissent persisted after rerun or "
                "fact-QA adjudication split for " + ", ".join(contested_aliases)
                + ") - escalate to the operator")

    if a.force_escalate and winner:
        winner = None
        reason = "forced escalation: calibration gate not trusted (mutants missed)"
    if a.force_escalate and not shortlist:
        shortlist = [r["alias"] for r in ranking if r["alias"] not in baselines][:3]

    conv = convergence({k: v for k, v in texts.items() if k not in baselines and v})
    escalation = ([] if winner or fallback else
                  escalation_ranking(rows, ranking, baselines))
    write_sheet(a.out_sheet, qs, rows, ranking, stats, conv, winner, reason, shortlist,
                need, baselines, suspect, fallback=fallback, escalation=escalation)
    if a.out_summary:
        write_summary(a.out_summary, a.mode, qs, rows, a.gate, pairs, stats,
                      ranking, winner, reason, shortlist, need, fallback,
                      escalation=escalation)

    if a.out_shortlist_dir and shortlist:
        os.makedirs(a.out_shortlist_dir, exist_ok=True)
        for rank, alias in enumerate(shortlist, 1):
            with open(os.path.join(a.out_shortlist_dir, f"{rank:02d}-READ.md"), "w",
                      encoding="utf-8") as f:
                f.write(texts[alias])
    if need_adjudication or rerun or fqa_rerun:
        print("gate unresolved: " + " ".join(sorted(set(need_adjudication + contested_aliases))))
        if rerun:
            print("gate rerun needed: " + " ".join(sorted(rerun)))
        if fqa_rerun:
            print("fqa rerun needed: " + " ".join(sorted(fqa_rerun)))
        sys.exit(4)
    if need:
        print("need pairs: " + " ".join(need))
        sys.exit(3)


def _sha256(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None


def _dep_key(path):
    """Canonical spelling of a recorded dependency path.

    A path reaches this module as whatever string the caller built. On Windows
    the same file has several legal spellings (8.3 short names, drive-letter
    case, backslashes), and a stamp written under one spelling was then read as
    "unstamped" under another — every input of every verdict looked stale. The
    key is the realpath in POSIX form, so a stamp is compared by identity of
    the file, not by how the caller happened to spell it.
    """
    p = os.path.realpath(path)
    return p.replace(os.sep, "/")


def cmd_factqa_share_check(argv):
    """factqa-share-check <answers-source> <unverified>

    Standalone guard for callers that build the unverified list themselves."""
    answers, unverified = argv
    check_unverified_share(answers, unverified)


def cmd_dep_write(argv):
    """dep-write <stampfile> <path>...

    Record the sha256 of each input path in a JSON stamp. A later run compares the
    stamp to the live inputs, so a derived artefact can tell whether the inputs it
    was built from have since changed (the class of bug where editing the glossary
    silently stranded a derived terms.txt)."""
    ap = argparse.ArgumentParser(prog="scores.py dep-write")
    ap.add_argument("stamp")
    ap.add_argument("paths", nargs="+")
    a = ap.parse_args(argv)
    data = {_dep_key(p): _sha256(p) for p in a.paths}
    d = os.path.dirname(a.stamp)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(a.stamp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)


def cmd_dep_check(argv):
    """dep-check <stampfile> <path>...

    Exit 0 when every input still hashes as recorded, or when there is no stamp
    (nothing to compare). Exit 1 listing the changed/missing inputs otherwise."""
    ap = argparse.ArgumentParser(prog="scores.py dep-check")
    ap.add_argument("stamp")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--exact", action="store_true",
                    help="also fail when an expected input is absent from the stamp")
    ap.add_argument("--self", dest="selfcheck", action="store_true",
                    help="check every path recorded in the stamp, not a caller list")
    a = ap.parse_args(argv)
    if not os.path.exists(a.stamp):
        print("no stamp")
        sys.exit(0)
    with open(a.stamp, encoding="utf-8") as fh:
        old = json.load(fh)
    if a.selfcheck:
        # A stamp is a record of what was judged. Checking it against itself keeps
        # the evidence self-describing: a caller does not need to know the list, and
        # a hand-edited verdict fails without invalidating anyone else's verdicts.
        a.paths = sorted(old)
        a.exact = True
    # Compare by canonical key (see _dep_key): the recorded spelling and the
    # caller's spelling need not match byte-for-byte.
    recorded = {_dep_key(k): v for k, v in old.items() if isinstance(k, str)}
    changed = [p for p in a.paths
               if _dep_key(p) in recorded and recorded[_dep_key(p)] != _sha256(p)]
    unstamped = ([p for p in a.paths if _dep_key(p) not in recorded]
                 if a.exact else [])
    if not changed and not unstamped:
        print("deps current")
        sys.exit(0)
    for p in changed:
        state = "missing" if _sha256(p) is None else "changed"
        print(f"{state}: {p}")
    for p in unstamped:
        print(f"unstamped: {p}")
    sys.exit(1)


def main():
    # Match cli.py: a Windows console defaults to a legacy codepage, and this
    # script prints source/target text. Emit UTF-8 on both streams so readers
    # (the CLI's own subprocess calls, the tests) can decode one encoding
    # everywhere. errors="replace" keeps a hostile stream from crashing a check.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sub, argv = sys.argv[1], sys.argv[2:]
    if sub == "merge":
        cmd_merge(argv)
    elif sub == "split-mutants":
        cmd_split_mutants(argv)
    elif sub == "number-sentences":
        cmd_number_sentences(argv)
    elif sub == "calib":
        cmd_calib(argv)
    elif sub == "calib-gate-failed":
        sys.exit(cmd_calib_gate_failed(argv))
    elif sub == "flags":
        cmd_flags(argv)
    elif sub == "verify":
        cmd_verify(argv)
    elif sub == "check-fixlog":
        cmd_check_fixlog(argv)
    elif sub == "check-critique":
        cmd_check_critique(argv)
    elif sub == "drop-critique":
        cmd_drop_critique(argv)
    elif sub == "drop-unlocated":
        cmd_drop_unlocated(argv)
    elif sub == "pins-present":
        cmd_pins_present(argv)
    elif sub == "check-verdicts":
        cmd_check_verdicts(argv)
    elif sub == "check-ids":
        cmd_check_ids(argv)
    elif sub == "split-embedded":
        cmd_split_embedded(argv)
    elif sub == "pick-inventions":
        cmd_pick_inventions(argv)
    elif sub == "hear-prompts":
        cmd_hear_prompts(argv)
    elif sub == "pinned-names":
        cmd_pinned_names(argv)
    elif sub == "hear-check":
        cmd_hear_check(argv)
    elif sub == "funny-prompts":
        cmd_funny_prompts(argv)
    elif sub == "inventions-check":
        cmd_inventions_check(argv)
    elif sub == "dedupe-verdict":
        cmd_dedupe_verdict(argv)
    elif sub == "abstain-verdict":
        cmd_abstain_verdict(argv)
    elif sub == "check-pair":
        cmd_check_pair(argv)
    elif sub == "check-questions":
        cmd_check_questions(argv)
    elif sub == "check-foreword":
        cmd_check_foreword(argv)
    elif sub == "policy-check":
        cmd_policy_check(argv)
    elif sub == "reader-obligations":
        return cmd_reader_obligations(argv)
    elif sub == "drop-waived-questions":
        sys.exit(cmd_drop_waived_questions(argv))
    elif sub == "ruling-quoted":
        sys.exit(cmd_ruling_quoted(argv))
    elif sub == "check-brief":
        sys.exit(cmd_check_brief(argv))
    elif sub == "terms-add-pins":
        cmd_terms_add_pins(argv)
    elif sub == "check-audience":
        sys.exit(cmd_check_audience(argv))
    elif sub == "rulings-check":
        sys.exit(cmd_rulings_check(argv))
    elif sub == "voice-spans":
        cmd_voice_spans(argv)
    elif sub == "voice-consistency":
        sys.exit(cmd_voice_consistency(argv))
    elif sub == "voice-merge":
        cmd_voice_merge(argv)
    elif sub == "voice-check":
        cmd_voice_check(argv)
    elif sub == "rulings-tag":
        sys.exit(cmd_rulings_tag(argv))
    elif sub == "gate-status":
        sys.exit(cmd_gate_status(argv))
    elif sub == "factqa-source-check":
        cmd_factqa_source_check(argv)
    elif sub == "factqa-source-agree-filter":
        cmd_factqa_source_agree_filter(argv)
    elif sub == "factqa-share-check":
        cmd_factqa_share_check(argv)
    elif sub == "dep-write":
        cmd_dep_write(argv)
    elif sub == "dep-check":
        cmd_dep_check(argv)
    elif sub == "merge-critique":
        cmd_merge_critique(argv)
    elif sub == "report-dispositions":
        cmd_report_dispositions(argv)
    elif sub == "filter-new-entries":
        cmd_filter_new_entries(argv)
    elif sub == "changed-spans":
        cmd_changed_spans(argv)
    elif sub == "typeset":
        cmd_typeset(argv)
    elif sub == "reader-gaps":
        cmd_reader_gaps(argv)
    elif sub == "shadow-diff":
        cmd_shadow_diff(argv)
    elif sub == "tokens-diff":
        cmd_tokens_diff(argv)
    elif sub == "coverage-backstop":
        cmd_coverage_backstop(argv)
    elif sub == "edit-guards":
        cmd_edit_guards(argv)
    elif sub == "idiom-candidates":
        cmd_idiom_candidates(argv)
    elif sub == "idiom-report":
        cmd_idiom_report(argv)
    elif sub == "idiom-calib":
        cmd_idiom_calib(argv)
    elif sub == "idiom-merge":
        cmd_idiom_merge(argv)
    elif sub == "idiom-link":
        cmd_idiom_link(argv)
    elif sub == "idiom-closure":
        cmd_idiom_closure(argv)
    elif sub == "idiom-gate":
        cmd_idiom_gate(argv)
    elif sub == "polish-review":
        cmd_polish_review(argv)
    elif sub == "pick":
        cmd_pick(argv)
    else:
        sys.exit("unknown subcommand: " + sub)


if __name__ == "__main__":
    main()
