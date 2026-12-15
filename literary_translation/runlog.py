"""RUNLOG append (one row per model call) + the run summary block."""
from __future__ import annotations

import os
from pathlib import Path


def canonical_phase(prompt):
    """Canonical phase label for a RUNLOG prompt argument.

    Call sites pass either a template name ("gate") or a real path
    ("…/prompts/idiom-audit.md"). Collapse both to the stem so cost grouping
    does not split one phase across two spellings.
    """
    text = str(prompt or "").replace("\\", "/")
    name = text.rsplit("/", 1)[-1]
    if name.endswith(".md"):
        name = name[:-3]
    return name


def _flat(value):
    """Render a detail value TSV-safe. A tab or newline inside one would split
    a single row across lines, corrupting the log and every line-counting
    consumer (the call budgets, the cost report); engine error messages are
    the usual source, so every appended value goes through here."""
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _extra_cols(details):
    details = details or {}
    vals = {
        "run": details.get("run", ""),
        "phase": details.get("phase") or "",
        "purpose": details.get("purpose", ""),
        "in": details.get("input", ""),
        "out": details.get("output", ""),
        "reasoning": details.get("reasoning", ""),
        "cache_read": details.get("cache_read", ""),
        "cache_write": details.get("cache_write", ""),
        "status": details.get("status", ""),
    }
    if details.get("err"):
        vals["err"] = details.get("err")
    cols = []
    for key, value in vals.items():
        if value != "" and value is not None:
            cols.append(f"{key}={_flat(value)}")
    return cols


def append_row(ctx, model, prompt, outfile, tokens, cost, details=None):
    from datetime import datetime, timezone
    root = ctx.root
    local = bool(getattr(getattr(ctx, "roster", None), "single_mode", False))
    mode_col = "\tsingle_mode=1" if local else ""
    profile_col = ""
    if local and getattr(ctx.roster, "single_profile", "full") == "lean":
        profile_col = "\tprofile=lean"
    typed = ""
    if details:
        d = dict(details)
        d.setdefault("phase", canonical_phase(prompt))
        typed = "".join("\t" + c for c in _extra_cols(d))
    line = (f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\t{model}\t{prompt}\t{outfile}"
            f"\ttokens={tokens}\tcost={cost}{mode_col}{profile_col}{typed}\n")
    with open(root / "RUNLOG.tsv", "a", encoding="utf-8") as fh:
        fh.write(line)


def tail_rows(root, start):
    """Rows after the start line number (RUNLOG.tsv is append-only)."""
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return []
    lines = log.read_text(encoding="utf-8").splitlines()
    return lines[start:]


def count_rows_since(root, start, run_id):
    """Count RUNLOG rows recorded at or after ``start`` that belong to one
    pipeline invocation.

    The timestamp is the first column and ISO-8601 UTC, so a lexicographic >=
    is chronological. A row's ``run=`` column carries the writing process's id
    (call.process_run_id), so rows from a concurrent run on another text — or
    an earlier resume attempt — are excluded: a call budget must reflect this
    invocation's own spend, not the repository's. Rows without a ``run=``
    column predate run-id columns; they cannot be attributed, and dropping them
    would under-count spend, so they count. An unreadable log is a loud error,
    never a silent zero: a budget that cannot be measured must not read as an
    unused budget."""
    import sys
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return 0
    try:
        content = log.read_text(encoding="utf-8")
    except OSError as e:
        print(f"call budget: cannot read RUNLOG.tsv ({e}) - refusing to guess the spend",
              file=sys.stderr)
        raise SystemExit(1)
    n = 0
    for line in content.splitlines():
        cols = line.split("\t")
        if not cols or cols[0] < start:
            continue
        row = _parse_row(line, root)
        if row is None:
            continue
        r = row["run"]
        if not r or r == run_id:
            n += 1
    return n


def cost_of(row):
    """Parse the 'cost=<n>' part of a RUNLOG row."""
    for col in row.split("\t"):
        if col.startswith("cost="):
            return col[len("cost="):]
    return "0"


def _resolve_under(base, p):
    p = Path(p)
    if not p.is_absolute():
        p = Path(base) / p
    return p.resolve()


def _parse_row(line, root):
    cols = line.split("\t")
    if len(cols) < 6:
        return None
    meta = {}
    for col in cols[6:]:
        if "=" in col:
            k, v = col.split("=", 1)
            meta[k] = v
    try:
        tokens = int(cols[4].split("=", 1)[1])
    except (IndexError, ValueError):
        tokens = 0
    try:
        cost = float(cols[5].split("=", 1)[1])
    except (IndexError, ValueError):
        cost = 0.0
    return {
        "time": cols[0], "model": cols[1], "prompt": cols[2],
        "phase": meta.get("phase") or canonical_phase(cols[2]),
        "outfile": cols[3], "tokens": tokens, "cost": cost, "meta": meta,
        "run": meta.get("run", ""), "purpose": meta.get("purpose", ""),
        "status": meta.get("status", ""),
        "input": _int(meta.get("in")), "output": _int(meta.get("out")),
        "reasoning": _int(meta.get("reasoning")),
        "cache_read": _int(meta.get("cache_read")),
        "cache_write": _int(meta.get("cache_write")),
        "out_resolved": _resolve_under(root, cols[3]),
    }


def _int(v):
    try:
        return int(str(v))
    except (TypeError, ValueError):
        return 0


def rows_for_text(root, textslug=None, run_dir=None):
    """Parsed RUNLOG rows attributable to one text (same matching rule as calls_for_text)."""
    log = Path(root) / "RUNLOG.tsv"
    if not log.is_file():
        return []
    rd = _resolve_under(root, run_dir) if run_dir is not None else None
    out = []
    for line in log.read_text(encoding="utf-8").splitlines():
        row = _parse_row(line, root)
        if row is None:
            continue
        p = row["out_resolved"]
        matched = bool(textslug) and textslug in p.parts
        if not matched and rd is not None:
            matched = p.is_relative_to(rd)
        if matched:
            out.append(row)
    return out


def summarize(rows):
    """Aggregate parsed rows by canonical phase, invocation and repeated output.

    ``repeated`` counts calls beyond the first for the same (phase, outfile):
    a re-buy or retry visible directly from the log. It is a conservation
    signal, not a claim that every repeat was waste (a failed call followed by
    a successful one is in the same bucket).
    """
    by_phase = {}
    by_run = {}
    seen_out = {}
    repeated = []
    total_tokens = 0
    total_cost = 0.0
    measured = 0
    for r in rows:
        ph = by_phase.setdefault(r["phase"], {
            "calls": 0, "tokens": 0, "cost": 0.0, "measured": 0,
            "input": 0, "output": 0, "reasoning": 0,
            "cache_read": 0, "cache_write": 0, "failed": 0})
        ph["calls"] += 1
        ph["tokens"] += r["tokens"]
        ph["cost"] += r["cost"]
        if r["tokens"] > 0:
            ph["measured"] += 1
        for k in ("input", "output", "reasoning", "cache_read", "cache_write"):
            ph[k] += r[k]
        if r["status"] == "failed":
            ph["failed"] += 1
        total_tokens += r["tokens"]
        total_cost += r["cost"]
        if r["tokens"] > 0:
            measured += 1
        if r["run"]:
            run = by_run.setdefault(r["run"], {
                "calls": 0, "tokens": 0, "cost": 0.0,
                "first": r["time"], "last": r["time"]})
            run["calls"] += 1
            run["tokens"] += r["tokens"]
            run["cost"] += r["cost"]
            run["last"] = r["time"]
        key = (r["phase"], str(r["out_resolved"]))
        n = seen_out.get(key, 0) + 1
        seen_out[key] = n
        if n > 1:
            repeated.append({
                "phase": r["phase"], "outfile": str(r["out_resolved"]),
                "call": n, "tokens": r["tokens"], "run": r["run"],
                "time": r["time"], "status": r["status"]})
    return {
        "calls": len(rows), "tokens": total_tokens, "cost": total_cost,
        "measured": measured, "by_phase": by_phase, "by_run": by_run,
        "repeated": repeated,
    }


def render_report(summary, title="Cost report"):
    lines = [f"# {title}", ""]
    lines.append(f"- calls: **{summary['calls']}**")
    lines.append(f"- tokens: **{summary['tokens']}** "
                 f"({summary['measured']}/{summary['calls']} calls measured)")
    lines.append(f"- recorded cost: **{summary['cost']:.4f}**")
    lines.append("")
    lines.append("## By phase")
    lines.append("")
    lines.append("| phase | calls | tokens | input | output | reasoning | cache read | cache write | cost | failed |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for ph, d in sorted(summary["by_phase"].items(), key=lambda kv: (-kv[1]["tokens"], kv[0])):
        lines.append(
            f"| {ph} | {d['calls']} | {d['tokens']} | {d['input']} | {d['output']} | "
            f"{d['reasoning']} | {d['cache_read']} | {d['cache_write']} | "
            f"{d['cost']:.4f} | {d['failed']} |")
    if summary["by_run"]:
        lines.append("")
        lines.append("## By invocation")
        lines.append("")
        lines.append("| run | calls | tokens | cost | first | last |")
        lines.append("|---|---:|---:|---:|---|---|")
        for rid, d in sorted(summary["by_run"].items(), key=lambda kv: kv[1]["first"]):
            lines.append(f"| {rid} | {d['calls']} | {d['tokens']} | {d['cost']:.4f} | "
                         f"{d['first']} | {d['last']} |")
    if summary["repeated"]:
        lines.append("")
        lines.append("## Repeated outputs (possible re-buys)")
        lines.append("")
        lines.append("| time | run | phase | call# | tokens | status | outfile |")
        lines.append("|---|---|---|---:|---:|---|---|")
        for r in summary["repeated"]:
            lines.append(f"| {r['time']} | {r['run'] or '-'} | {r['phase']} | "
                         f"{r['call']} | {r['tokens']} | {r['status'] or '-'} | {r['outfile']} |")
    else:
        lines.append("")
        lines.append("No repeated output paths in this run.")
    lines.append("")
    return "\n".join(lines)


def write_report(ctx, textslug=None, run_dir=None):
    import json
    from datetime import datetime, timezone
    root = Path(ctx.root)
    slug = textslug or getattr(ctx, "textslug", None)
    if run_dir is None:
        # A --out run records its outfile verbatim outside texts/<slug>/, so
        # the run directory itself is the attribution boundary: without it an
        # --out invocation's rows never match and the report comes back empty.
        run_dir = getattr(ctx, "t", None)
    rows = rows_for_text(root, slug, run_dir=run_dir)
    summary = summarize(rows)
    out_dir = Path(getattr(ctx, "t", root / "texts" / slug)) / "09_final"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / "cost-report.md"
    js = out_dir / "cost-report.json"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    md.write_text(render_report(summary, f"Cost report: {slug} ({now})"), encoding="utf-8")
    js.write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    return summary, md, js


def calls_for_text(root, textslug, run_dir=None):
    """Calls and cost attributable to one text. A row matches when its outfile
    carries the /<textslug>/ segment (the normal texts/<slug>/ flow) or, when
    run_dir is given, when it resolves under that run dir — the --out flow
    records the outfile verbatim and may live outside texts/<slug>/.

    Matching is separator-agnostic so Windows backslash rows work too: the
    slug is matched on the resolved path's components, not a forward-slash
    substring, and the run-dir test uses is_relative_to, not a string
    prefix."""
    rows = rows_for_text(root, textslug, run_dir=run_dir)
    return len(rows), sum(r["cost"] for r in rows)
