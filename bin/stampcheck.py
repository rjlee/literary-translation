#!/usr/bin/env python3
"""Read-only staleness report over a text's .deps/*.json stamps.

Each stamp records the sha256 of every input a derived artefact was built from
(`dep-write`). `dep-check` answers "is *this* stamp current for *these* paths";
this answers the runbook's pre-flight question, "which stamps in this text are
stale", without spending a model call. Mirrors dep_stale's rule: a missing file
counts as changed, and a missing stamp is not this tool's business.

Usage: stampcheck.py <text-dir>
Exit:  0 every recorded input still hashes the same, 1 any changed or missing.
"""
import hashlib
import json
import os
import sys
from pathlib import Path


def sha(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


def display_path(path: str, t: Path) -> str:
    """Show a recorded path relative to the text dir, on either separator.

    A stamp may have been written on another OS (a run dir can be moved), and
    Windows records backslashes. Normalise both sides before comparing, so the
    report never prints an absolute temp path. Both sides are also resolved:
    ``mkdtemp`` hands back the 8.3 short form on Windows while the recorded
    path may use the long form, and the two spellings differ byte-for-byte.
    """
    def norm(s):
        p = str(s).replace("\\", "/")
        try:
            p = os.path.realpath(p).replace(os.sep, "/")
        except OSError:
            pass
        return p

    p_norm, t_norm = norm(path), norm(t).rstrip("/") + "/"
    if p_norm.startswith(t_norm):
        return p_norm[len(t_norm):]
    return str(path)


def main(argv):
    # Paths and notes can be non-ASCII; emit UTF-8 so a cp1252 console does
    # not turn a report into a UnicodeEncodeError.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    t = Path(argv[1] if len(argv) > 1 else ".").resolve()
    deps = t / ".deps"
    if not deps.is_dir():
        print(f"stampcheck: no {deps} directory", file=sys.stderr)
        return 2
    stale_any = False
    for f in sorted(deps.glob("*.json")):
        try:
            recorded = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"STALE {f.name}")
            print(f"        unreadable stamp: {exc}")
            stale_any = True
            continue
        if not isinstance(recorded, dict):
            print(f"STALE {f.name}")
            print(f"        malformed stamp: expected a JSON object, got {type(recorded).__name__}")
            stale_any = True
            continue
        bad = []
        for path, want in recorded.items():
            if not isinstance(path, str) or not isinstance(want, str):
                bad.append(("malformed", str(path)))
                continue
            p = Path(path)
            if not p.exists():
                bad.append(("missing", path))
            elif sha(p) != want:
                bad.append(("changed", path))
        print(f"{'STALE' if bad else 'ok':5} {f.name}")
        for why, path in bad:
            print(f"        {why}: {display_path(path, t)}")
        stale_any = stale_any or bool(bad)
    return 1 if stale_any else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
