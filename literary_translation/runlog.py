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


def calls_for_text(root, textslug):
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return 0, 0.0
    n = 0
    c = 0.0
    for line in log.read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) < 6:
            continue
        outfile = cols[3]
        if f"/{textslug}/" in outfile:
            n += 1
            try:
                c += float(cols[5].split("cost=", 1)[1])
            except (IndexError, ValueError):
                pass
    return n, c
