"""Dependency stamps.

Port of the staleness guard in ``bin/pipeline.sh``: derived artefacts record the
hashes of the inputs they were built from; a consumer refuses (or clears a
stale verdict cache) when an input has changed. Verdict-bearing stamps also
record the engine/judge roster so swapping the model behind a name invalidates
verdicts computed by the old model.

The roster is verified against the *current* roster content in-process rather
than by re-writing and re-hashing an engines-*.txt file at check time: a
check must not mutate .deps/ (doctor, review, publish are read-only), and a
stale on-disk engines file must never masquerade as the current roster.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from . import checks

# name -> whether its verdicts depend on which models judged
_MODEL_DEPENDENT = {"gate", "align", "calib", "calib-align", "factqa", "factqa-evidence", "pairs", "polish", "reader-questions", "reader-probe", "critique", "idiom-calib", "idiom-runs", "factqa-share", "factqa-agree"}


def roster_slots(name: str):
    """The slot list that phase depends on (keeps the roster file small)."""
    if name in {"gate", "align", "calib", "calib-align", "pairs", "polish"}:
        return ["producers", "judges"]
    if name in {"factqa", "factqa-adj", "factqa-evidence"}:
        return ["producers", "factqa", "factqa_q"]
    if name in {"factqa-share", "factqa-agree"}:
        return ["factqa_agree"]
    if name == "reader-questions":
        return ["reader_q"]
    if name == "reader-probe":
        return ["read_probe"]
    if name == "critique":
        return ["critic", "critic2", "critique_runs"]
    if name in {"idiom-calib", "idiom-runs"}:
        return ["producers", "judges", "critic", "critic2"]
    return ["producers", "judges", "critic", "critic2", "factqa", "factqa_q", "factqa_agree", "reader_q", "read_probe"]


def roster_lines(ctx, name=""):
    """The (name, value) lines that make up a roster stamp file.

    Kept pure (no I/O) so check-time code can hash a fresh copy without
    rewriting .deps/. Per-label lines (label=resolved model) are kept for the
    slots the phase depends on, so a model swap behind an unchanged label is
    detected by the stamp hash.
    """
    r = ctx.roster
    lines = []

    seen = set()
    for a in list(r.producers) + list(r.judges) + list(r.critics):
        if a in seen:
            continue
        seen.add(a)
        try:
            lines.append((a, r.engine_model(a)))
        except SystemExit:
            raise
    lines.append(("judges", " ".join(r.judges)))
    lines.append(("producers", " ".join(r.producers)))
    lines.append(("critic", r.critic or ""))
    lines.append(("shadow", r.shadow_model or ""))
    lines.append(("critic2", r.critic2 or ""))
    if name == "critique":
        lines.append(("critique_runs", str(r.critique_runs)))
    lines.append(("factqa", r.factqa_model or ""))
    lines.append(("factqa_q", r.factqa_q_model or r.factqa_model or ""))
    lines.append(("factqa_agree", r.factqa_agree_model or ""))
    lines.append(("reader_q", r.read_qm or r.alt_model or ""))
    lines.append(("read_probe", r.read_probe or r.probe_model or ""))
    if getattr(r, "single_mode", False):
        # The mode is part of the panel's identity: flipping it must invalidate
        # every verdict stamped under the other mode.
        lines.append(("single_mode", "1"))
        if getattr(r, "single_profile", "full") == "lean":
            # Lean and full are different contracts: a verdict computed under
            # full may have used a savings knob lean refuses, so a profile swap
            # must not reuse it. Full keeps today's identity byte-for-byte.
            lines.append(("single_profile", "lean"))

    if not name:
        return lines

    keep = set(roster_slots(name))
    label_agg_keys = {"judges", "producers"}
    kept_labels = set()
    for key, value in lines:
        if key in keep and key in label_agg_keys:
            kept_labels.update(value.split())
    filtered = []
    for key, value in lines:
        if key in ("single_mode", "single_profile"):
            filtered.append((key, value))  # identity lines survive the filter
        elif key in keep:
            filtered.append((key, value))
        elif key in kept_labels:
            # per-label line for a kept producer/judge: keep the label->model map
            filtered.append((key, value))
    return filtered


def dep_key(path):
    """Canonical spelling of a recorded dependency path.

    Mirrors ``scores._dep_key`` (that module is standalone and script-runnable,
    so it cannot import this one; a test pins the two in agreement). A path can
    reach the stamp under several legal spellings — 8.3 short names on Windows,
    ``..``, ``.``, symlinks — and a stamp written under one used to read as
    "unstamped" under another.
    """
    return os.path.realpath(path).replace(os.sep, "/")


def roster_file_content(ctx, name=""):
    return "".join(f"{key}={value}\n" for key, value in roster_lines(ctx, name))


def roster_sha(ctx, name=""):
    """The current roster's identity hash. Pure: never touches the filesystem."""
    return hashlib.sha256(roster_file_content(ctx, name).encode("utf-8")).hexdigest()


def _roster_path(ctx, name=""):
    t = ctx.t
    return str(t / ".deps" / (f"engines-{name}.txt" if name else "engines.txt"))


def engine_roster(ctx, name=""):
    """Write the roster file for that phase and return its (stable) path.

    Record-time use: the stamp hashes the file, so the file must exist with the
    current content. Raises OSError when the file cannot be written — a
    record-time caller must refuse rather than record a roster it cannot see.
    """
    t = ctx.t
    f = t / ".deps" / (f"engines-{name}.txt" if name else "engines.txt")
    content = roster_file_content(ctx, name)
    f.parent.mkdir(parents=True, exist_ok=True)
    # newline="": text mode would translate "\n" to "\r\n" on Windows, so the
    # file's hash would never equal roster_sha()'s (which hashes the LF text)
    # and every roster check would report "judged under a different roster".
    with open(f, "w", encoding="utf-8", newline="") as out:
        out.write(content)
    return str(f)


def dep_paths(ctx, name, *paths):
    """Paths for a dep-write (record time): caller paths plus the roster.

    Raises OSError when the roster file cannot be written (record-time refusal).
    """
    out = [str(p) for p in paths]
    if ctx.textslug and name in _MODEL_DEPENDENT:
        out.append(engine_roster(ctx, name))
    return out


def dep_check_paths(ctx, name, *paths):
    """Paths for a dep-check (check time): caller paths with any roster path
    removed — the roster is verified against live content, not the on-disk file.
    """
    expected = _roster_path(ctx, name) if (ctx.textslug and name in _MODEL_DEPENDENT) else None
    out = []
    for p in paths:
        s = str(p)
        if s == expected:
            continue
        out.append(s)
    return out


def _roster_name_from_key(key):
    """-> phase name for a roster stamp key, or None for a non-roster key.

    Stamp keys are written with the host separator, so match both `/` and `\\`
    (a POSIX-only pattern silently skipped every roster check on Windows).
    """
    m = re.search(r"[\\/]\.deps[\\/]engines(?:-([^\\/]+))?\.txt$", str(key))
    if not m:
        return None
    return m.group(1) or ""


def _roster_ok(stamp_path, ctx, name=""):
    """True when the stamp's roster entry matches the live roster content."""
    try:
        data = json.loads(Path(stamp_path).read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    for key, recorded in data.items():
        kn = _roster_name_from_key(key)
        if kn is None or kn != name:
            continue
        if not isinstance(recorded, str):
            return False
        return recorded == roster_sha(ctx, kn)
    # No roster entry recorded (older/hand-written stamps): nothing to compare —
    # match the shell, which skips unrecorded paths.
    return True


def _sha256_file(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except Exception:
        return None


def stamp_problems(ctx, stamp):
    """In-process description of why a stamp does not verify (no I/O beyond reads)."""
    stamp = Path(stamp)
    if not stamp.is_file():
        return ["no stamp"]
    try:
        data = json.loads(stamp.read_text(encoding="utf-8"))
    except Exception:
        return ["unreadable stamp"]
    if not isinstance(data, dict):
        return ["malformed stamp (expected a JSON object)"]
    problems = []
    for key, recorded in data.items():
        kn = _roster_name_from_key(key)
        if kn is not None:
            if not isinstance(recorded, str) or recorded != roster_sha(ctx, kn):
                problems.append(f"roster {kn or '(all)'} does not match the live roster")
            continue
        if not isinstance(recorded, str) or recorded is None:
            problems.append(f"{key}: empty recorded hash")
            continue
        live = _sha256_file(key)
        if live is None:
            problems.append(f"missing: {key}")
        elif live != recorded:
            problems.append(f"changed: {key}")
    if not problems:
        problems = ["(no problems - the stamp is current)"]
    return problems


def dep_record(ctx, name, *paths):
    """Record the dependency stamp for a derived artefact (fail-open, loudly).

    Returns 0 on success, 1 on failure; callers that own a verdict-bearing
    artefact should use dep_record_required.
    """
    if not ctx.textslug:
        return 0
    t = ctx.t
    deps_dir = t / ".deps"
    try:
        deps_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"dep-record: cannot create {deps_dir}; evidence for '{name}' is not recorded", file=sys.stderr)
        return 1
    try:
        dp = dep_paths(ctx, name, *paths)
    except OSError as e:
        print(f"dep-record: cannot write the roster file for '{name}': {e}; evidence for '{name}' is not recorded", file=sys.stderr)
        return 1
    rc = checks.run_scores("dep-write", [str(deps_dir / f"{name}.json")] + dp)
    if rc != 0:
        print(f"dep-record: could not write {deps_dir / f'{name}.json'}", file=sys.stderr)
        print(f"dep-record: evidence for '{name}' is now missing, so later checks will not see it", file=sys.stderr)
        return 1
    return 0


def dep_record_required(ctx, name, *paths):
    """Record a verdict-bearing stamp or abort the phase."""
    if dep_record(ctx, name, *paths) != 0:
        raise SystemExit(1)


def dep_stale(ctx, name, *paths) -> bool:
    """-> True if the inputs changed since the record was written.

    A missing stamp is fail-open (returns False), matching the shell."""
    s = ctx.t / ".deps" / f"{name}.json"
    if not s.is_file():
        return False
    dp = dep_check_paths(ctx, name, *paths)
    if dp and checks.run_scores("dep-check", [str(s)] + dp) != 0:
        return True
    if ctx.textslug and name in _MODEL_DEPENDENT and not _roster_ok(s, ctx, name):
        return True
    return False


def dep_guard(ctx, name, label, *paths):
    """-> warn + non-zero if stale."""
    if dep_stale(ctx, name, *paths):
        print(f"STALE: {label} was built from inputs that have since changed:", file=sys.stderr)
        dp = dep_check_paths(ctx, name, *paths)
        if dp:
            out = checks.run_scores_quiet("dep-check", [str(ctx.t / ".deps" / f"{name}.json")] + dp)
            if out:
                print("\n".join(f"  {line}" for line in out.splitlines()), file=sys.stderr)
        if name in _MODEL_DEPENDENT and not _roster_ok(ctx.t / ".deps" / f"{name}.json", ctx, name):
            print(f"  roster for '{name}' does not match the live roster", file=sys.stderr)
        print(f"  re-run the phase that produced it (literary-translation {ctx.textslug} {name}), then re-approve.", file=sys.stderr)
        return 1
    return 0


def dep_clear_if_stale(ctx, name, dir_path, *paths):
    if dep_stale(ctx, name, *paths):
        print(f"guard: inputs changed since the {name} verdicts were judged - clearing {dir_path}", file=sys.stderr)
        import shutil
        shutil.rmtree(dir_path, ignore_errors=True)


def evidence_current(ctx, name, label, *paths):
    """-> True if the evidence's inputs still match its stamp.

    A missing stamp is fail-open for old runs (the deliberate shell cache
    policy: evidence that predates the stamp mechanism must not wedge the
    pipeline). An existing stamp that no longer matches — including a
    hand-edited verdict or a roster swap — IS a refusal.
    """
    s = ctx.t / ".deps" / f"{name}.json"
    if not s.is_file():
        return 0
    # A caller that lists existing files cannot see a verdict/input that was
    # recorded in the stamp and deleted since — walk the stamp's own recorded
    # paths (--self) so deletions surface as failures.
    if checks.run_scores("dep-check", [str(s), "--self"]) != 0:
        print(f"STALE: {label} evidence does not match its stamp; re-run the phase that produced it", file=sys.stderr)
        out = checks.run_scores_quiet("dep-check", [str(s), "--self"])
        if out:
            print("\n".join(f"  {line}" for line in out.splitlines()), file=sys.stderr)
        return 1
    dp = [str(p) for p in paths]
    if ctx.textslug and name in _MODEL_DEPENDENT:
        # The shell passes the roster path to dep-check --exact; a stamp that
        # predates it fails as "unstamped", exactly as the shell refuses it.
        # Live roster drift is caught separately by _roster_ok (in-process, not
        # by re-writing the file at check time).
        dp.append(_roster_path(ctx, name))
    if checks.run_scores("dep-check", [str(s)] + dp + ["--exact"]) != 0:
        print(f"STALE: {label} evidence does not match its stamp; re-run the phase that produced it", file=sys.stderr)
        out = checks.run_scores_quiet("dep-check", [str(s)] + dp + ["--exact"])
        if out:
            print("\n".join(f"  {line}" for line in out.splitlines()), file=sys.stderr)
        return 1
    if ctx.textslug and name in _MODEL_DEPENDENT and not _roster_ok(s, ctx, name):
        print(f"STALE: {label} evidence was judged under a different roster; re-run the phase that produced it", file=sys.stderr)
        return 1
    return 0


def stamp_state(ctx, name, label, *paths):
    """Print a doctor line for a stamp."""
    s = ctx.t / ".deps" / f"{name}.json"
    if not s.is_file():
        print(f"  {label:<24} MISSING")
        return
    rc = checks.run_scores("dep-check", [str(s), "--self"])
    # dep_check_paths is a pure path filter (no filesystem writes), so compute it
    # unconditionally: the STALE branch below reports the --exact details even when
    # the --self check already failed, and that branch references dp. Binding it
    # only inside the rc==0 block left it unbound when --self failed -> UnboundLocalError.
    dp = dep_check_paths(ctx, name, *paths)
    if rc == 0:
        rc = checks.run_scores("dep-check", [str(s)] + dp + ["--exact"])
    roster_ok = True
    if ctx.textslug and name in _MODEL_DEPENDENT:
        roster_ok = _roster_ok(s, ctx, name)
    if rc == 0 and roster_ok:
        print(f"  {label:<24} OK")
    else:
        print(f"  {label:<24} STALE")
        if rc != 0:
            out = checks.run_scores_quiet("dep-check", [str(s), "--self"])
            if out:
                print("\n".join(f"      {line}" for line in out.splitlines()))
            out = checks.run_scores_quiet("dep-check", [str(s)] + dp + ["--exact"])
            if out:
                print("\n".join(f"      {line}" for line in out.splitlines()))
        if not roster_ok:
            print("      roster does not match the live roster")


def evidence_state(ctx, label, path):
    if path and Path(path).is_file() and Path(path).stat().st_size > 0:
        print(f"  [ok] {label}")
    else:
        print(f"  [--] {label}")


def cand_stamp(ctx, stamp, *paths):
    """Record a verdict-bearing candidate stamp; a failed write aborts the phase.

    Fail-open here hides the failure until a later MISSING/STALE rejection
    blames the inputs instead of the write site (review 2026-12-08, finding 5);
    dep_record_required and the seed path treat an unstamped verdict as fatal
    for the same reason."""
    stamp = Path(stamp)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    rc = checks.run_scores("dep-write", [str(stamp)] + [str(p) for p in paths])
    if rc != 0:
        print(f"dep-record: could not write the stamp {stamp} (rc={rc})", file=sys.stderr)
        raise SystemExit(rc if rc > 0 else 1)


def cand_fresh(ctx, stamp, *paths):
    """-> True if the stamp is current for every recorded input AND the caller's paths.

    Fully in-process: file hashes come from the live files, the roster entry
    (if any) from the current roster content — never from a stale on-disk
    engines-*.txt file.
    """
    stamp = Path(stamp)
    if not stamp.is_file():
        return False
    try:
        data = json.loads(stamp.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    # Recorded paths must all still hash the same (the --self check).
    for key, recorded in data.items():
        if not isinstance(key, str):
            return False
        kn = _roster_name_from_key(key)
        if kn is not None:
            if not isinstance(recorded, str) or recorded != roster_sha(ctx, kn):
                return False
            continue
        live = _sha256_file(key)
        if live != recorded:
            return False
    # Caller-supplied paths must be recorded, with a matching hash. Keys are
    # stored canonically (see scores._dep_key), so compare on the canonical form.
    # _roster_name_from_key is also tried on the canonical spelling, since the
    # recorded roster key went through the same normalisation.
    by_key = {}
    for key, recorded in data.items():
        if not isinstance(key, str):
            continue
        by_key[key.replace(os.sep, "/")] = recorded
        by_key[dep_key(key)] = recorded
    for p in paths:
        s = str(p)
        canonical = dep_key(s)
        kn = _roster_name_from_key(s)
        if kn is not None:
            # The hash was verified above. The caller's path must still be
            # recorded: a missing roster entry is not fresh (the pre-canonical
            # code required ``s in data`` before this exemption).
            if canonical not in by_key:
                return False
            continue
        if canonical not in by_key:
            return False
        if by_key[canonical] != _sha256_file(s):
            return False
    return True
