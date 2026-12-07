"""Checkpoint approvals.

Port of the approval machinery in ``bin/pipeline.sh``: approvals are
content-addressed (editing an approved file lapses the approval) and recorded in
APPROVALS.tsv (artefact, sha256, timestamp, note).
"""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CHECKPOINTS = [
    "02_brief/brief.md", "03_glossary/binding.md", "03_glossary/inventions.md",
    "03_glossary/voice-card.md", "06_qa/questions-quality.md", "06_qa/terms.txt",
    "07_fixes/critique.md", "09_final/foreword.md",
]

AUTHORING_CHECKPOINTS = [
    "02_brief/brief.md", "03_glossary/binding.md", "03_glossary/inventions.md",
    "03_glossary/voice-card.md", "06_qa/questions-quality.md", "06_qa/terms.txt",
]


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel_key(rel) -> str:
    """Approval rows are keyed with forward slashes.

    On Windows ``str(Path.relative_to(...))`` yields backslashes, so a caller
    that derives a key from a path would never match its own recorded row.
    Normalise once, here, rather than trusting every caller.
    """
    return str(rel).replace("\\", "/")


def is_approved(ctx, rel) -> bool:
    rel = _rel_key(rel)
    abs_path = ctx.t / rel
    if not abs_path.is_file():
        return False
    tsv = ctx.t / "APPROVALS.tsv"
    if not tsv.is_file():
        return False
    h = sha256_of(abs_path)
    with open(tsv, encoding="utf-8") as fh:
        rec = None
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if not parts:
                continue
            if parts[0] == rel:
                rec = parts[1] if len(parts) > 1 else ""
    return bool(rec) and rec == h


def require_approved(ctx, *rels):
    for rel in rels:
        if not (ctx.t / rel).is_file():
            print(f"checkpoint not met: {rel} not drafted yet (run its phase first)", file=sys.stderr)
            raise SystemExit(1)
        if not is_approved(ctx, rel):
            print(f"checkpoint not met: {rel} needs approval - review it, then run:", file=sys.stderr)
            print(f"  literary-translation {ctx.textslug} approve {rel}", file=sys.stderr)
            raise SystemExit(1)


def sanitize_note(note):
    # Notes are TSV row content: a newline would inject a row, a tab would put
    # the note's content in the wrong column. Refuse, not escape — a note with
    # control characters is a forged or malformed approval either way.
    if "\n" in note or "\t" in note or "\r" in note:
        print("approve: note may not contain newlines or tabs", file=sys.stderr)
        raise SystemExit(1)
    return note


def approve(ctx, rel, note=""):
    art = _rel_key(rel)
    abs_path = ctx.t / art
    if not abs_path.is_file():
        print(f"cannot approve missing {abs_path}", file=sys.stderr)
        raise SystemExit(1)
    note = sanitize_note(note)
    h = sha256_of(abs_path)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(ctx.t / "APPROVALS.tsv", "a", encoding="utf-8") as fh:
        fh.write(f"{art}\t{h}\t{ts}\t{note}\n")
    print(f"approved: {art}")


def pending_reviews(ctx):
    out = []
    for c in AUTHORING_CHECKPOINTS:
        if not (ctx.t / c).is_file():
            continue
        if is_approved(ctx, c):
            continue
        out.append(c)
    return out
