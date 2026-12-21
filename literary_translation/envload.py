"""Env-file loading for the translation pipeline.

Port of the resolver in ``bin/pipeline.sh``:
resolution order, first match wins:
  $LT_ENV (explicit; a missing file is an error) > texts/<slug>/.env
  > texts/<slug>/roster.env (legacy name) > code defaults

An explicit environment variable always beats the file, so a one-off override
needs no edit. Only the keys in the allowlist below are read, and a file
carrying any other key is REFUSED (exit 2): a typo in a key is how a roster
silently keeps a default, and a silently dropped knob is how a run spends hours
on the wrong model settings. The allowlist is closed on purpose — adding a knob
means adding it here.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_ALLOWLIST = {
    "PRODUCERS", "PRODUCERS_OVERRIDE", "JUDGES", "CRITICS", "SHADOW_MODEL",
    "FACTQA_MODEL", "FACTQA_Q_MODEL", "FACTQA_AGREE_MODEL", "CRITIC", "CRITIC2",
    "JUDGE_FALLBACK_MODEL",
    "CRITIC_RUNS", "UTILITY", "PROBE_MODEL", "READ_QM", "READ_PROBE",
    "IDIOM_MODEL", "INVENT_MODEL", "LT_REASONING_OFF", "LT_QA_REASONING_EFFORT",
    "LT_SINGLE_PROFILE",
    "SOURCE_LANG",
    "LT_TIMEOUT_JUDGE", "LT_TIMEOUT_JUDGE_HEAVY", "LT_TIMEOUT_JUDGE_HEAVY_S",
    "LT_TIMEOUT_JUDGE_THINKING", "LT_TIMEOUT_QA", "LT_TIMEOUT_PING",
    "JUDGE_RETRY_SLEEP",
    # polish refinement-loop knobs (item 1 of docs/quality-improvements-plan.md):
    # POLISH_MAX_ROUNDS caps the re-critique/rework cycles (default 1 = the
    # single-cycle cap); POLISH_MAX_CALLS caps the phase's model calls (default
    # 400, mirroring RANK_MAX_CALLS). Both are runtime cost controls read from
    # the environment; allowlisting them lets a per-text roster file set them.
    "POLISH_MAX_ROUNDS", "POLISH_MAX_CALLS",
}


def _strip_comment(val: str) -> str:
    """Strip a trailing comment, then the surrounding quotes.

    A quoted value may be followed by a comment; an unquoted one may contain
    one as well. Strip it only when it is outside the quotes, and strip the
    quotes themselves, so ``JUDGES="a b"  # note`` reads as ``a b``.
    """
    val = val.strip()
    if val.startswith('"'):
        end = val.find('"', 1)
        if end != -1:
            return val[1:end]
        return val[1:]
    if val.startswith("'"):
        end = val.find("'", 1)
        if end != -1:
            return val[1:end]
        return val[1:]
    # unquoted: comment starts at the first #-preceded-by-space token... The
    # bash original treated the first run of [space]# as the comment start.
    import re
    m = re.search(r"\s#", val)
    if m:
        val = val[:m.start()]
    return val.strip()


def _env_error(path, detail):
    """Refuse a roster file that cannot be applied exactly as written.

    Fail-closed on purpose: the loader's whole job is to make the file the
    run actually uses visible. A skipped line is a roster that silently keeps
    a default (or a knob that silently does nothing), which is worse than a
    run that stops and asks.
    """
    import sys

    print(f"env: {detail} in {path}", file=sys.stderr)
    print("env: a roster file must contain only allow-listed KEY=VALUE lines",
          file=sys.stderr)
    print(f"env: known keys: {' '.join(sorted(ENV_ALLOWLIST))}", file=sys.stderr)
    print("env: fix the key, or add it to ENV_ALLOWLIST in literary_translation/envload.py",
          file=sys.stderr)
    raise SystemExit(2)


def load_env_file(path):
    """Read an env file; export allow-listed keys not already set.

    Returns the parsed dict of keys read (for display). An unknown key, or a
    line that is not a KEY=VALUE assignment, is fatal (exit 2) — never silently
    dropped. An explicitly-set environment variable always wins — an empty one
    too: the shell treats ``JUDGES=`` as "not set" (the file still applies), and
    this warns so the file-default fallback is never silent.
    """
    path = Path(path)
    if not path.is_file():
        return None
    read = {}
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                _env_error(path, f"line is not a KEY=VALUE assignment: {line!r}")
            key, val = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            key = "".join(ch for ch in key if not ch.isspace())
            if key not in ENV_ALLOWLIST:
                _env_error(path, f"unknown key '{key}'")
            val = _strip_comment(val)
            # global explicit env wins. The shell treats an explicitly-set but
            # empty var as unset ("${!key:-}"), so the file still applies — and
            # silence about that would be misleading, so warn.
            if key in os.environ and os.environ.get(key):
                continue
            if key in os.environ and not os.environ.get(key):
                print(f"env: {key} is explicitly set but empty; the file value applies (shell semantics)", file=__import__("sys").stderr)
            read[key] = val
            os.environ[key] = val
    return read


def resolve_roster(root, slug=None, lt_env=None):
    """Resolve the roster env file for this run.

    Returns ``(roster_pinned, loaded_keys)`` where roster_pinned is the path
    string (relative to repo root as printed) or None when no file matched.
    An explicit LT_ENV that does not resolve raises SystemExit(2), matching
    the shell's `LT_ENV ... no such env file` failure.
    """
    root = Path(root)
    lt_env = lt_env if lt_env is not None else os.environ.get("LT_ENV")
    if lt_env:
        f = Path(lt_env)
        if not f.is_absolute():
            f = root / lt_env
        loaded = load_env_file(f)
        if loaded is None:
            print(f"LT_ENV={lt_env}: no such env file", file=__import__("sys").stderr)
            raise SystemExit(2)
        return str(f), loaded
    if slug and slug != "health":
        if re_is_plain_slug(slug):
            for cand in (root / "texts" / slug / ".env", root / "texts" / slug / "roster.env"):
                loaded = load_env_file(cand)
                # An empty (or comment-only) file is not a roster: it would
                # pin the run to a path that loaded nothing and shadow the
                # fallback. Skip it and let the fallback apply.
                if loaded:
                    return str(cand), loaded
    return None, {}


def re_is_plain_slug(slug: str) -> bool:
    """True for a plain directory name (same rule as the shell's slug check)."""
    import re
    return bool(re.fullmatch(r"[A-Za-z0-9._-]+", slug)) and not slug.startswith(".")
