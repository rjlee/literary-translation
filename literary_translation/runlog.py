"""RUNLOG append (one row per model call) + the run summary block."""
from __future__ import annotations

from pathlib import Path


def append_row(ctx, model, prompt, outfile, tokens, cost):
    from datetime import datetime, timezone
    root = ctx.root
    local = bool(getattr(getattr(ctx, "roster", None), "single_mode", False))
    mode_col = "\tsingle_mode=1" if local else ""
    profile_col = ""
    if local and getattr(ctx.roster, "single_profile", "full") == "lean":
        profile_col = "\tprofile=lean"
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\t{model}\t{prompt}\t{outfile}\ttokens={tokens}\tcost={cost}{mode_col}{profile_col}\n"
    with open(root / "RUNLOG.tsv", "a", encoding="utf-8") as fh:
        fh.write(line)


def tail_rows(root, start):
    """Rows after the start line number (RUNLOG.tsv is append-only)."""
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return []
    lines = log.read_text(encoding="utf-8").splitlines()
    return lines[start:]


def cost_of(row):
    """Parse the 'cost=<n>' part of a RUNLOG row."""
    for col in row.split("\t"):
        if col.startswith("cost="):
            return col[len("cost="):]
    return "0"


def calls_for_text(root, textslug, run_dir=None):
    """Calls and cost attributable to one text. A row matches when its outfile
    carries the /<textslug>/ segment (the normal texts/<slug>/ flow) or, when
    run_dir is given, when it resolves under that run dir — the --out flow
    records the outfile verbatim and may live outside texts/<slug>/.

    Matching is separator-agnostic so Windows backslash rows work too: the
    slug is matched on the resolved path's components, not a forward-slash
    substring, and the run-dir test uses is_relative_to, not a string
    prefix."""
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return 0, 0.0
    # run_dir and each outfile must be normalized the same way, or the
    # is_relative_to test compares paths on different bases. A drive-less
    # absolute path (e.g. "/elsewhere/out" on Windows) is not absolute per
    # is_absolute(), so it is joined under root like a relative one; resolve()
    # alone would anchor it to the process cwd instead.
    def _resolve_under(base, p):
        p = Path(p)
        if not p.is_absolute():
            p = Path(base) / p
        return p.resolve()

    rd = _resolve_under(root, run_dir) if run_dir is not None else None
    n = 0
    c = 0.0
    for line in log.read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) < 6:
            continue
        p = _resolve_under(root, cols[3])
        matched = textslug in p.parts
        if not matched and rd is not None:
            matched = p.is_relative_to(rd)
        if matched:
            n += 1
            try:
                c += float(cols[5].split("cost=", 1)[1])
            except (IndexError, ValueError):
                pass
    return n, c
