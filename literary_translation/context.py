"""Run context: repo root, text slug, resolved roster."""
from __future__ import annotations

import sys
from pathlib import Path

from . import languages as _languages


def make_context(root, textslug, roster, roster_pinned):
    root = Path(root).resolve()
    slug = textslug
    t = root / "texts" / slug
    return Context(root=root, textslug=slug, roster=roster,
                   roster_pinned=roster_pinned, t=t)


class Context:
    def __init__(self, root, textslug, roster, roster_pinned, t, profile=None,
                 source_lang_provenance="default"):
        self.root = Path(root).resolve()
        self.textslug = textslug
        self.roster = roster
        self.roster_pinned = roster_pinned
        self.t = Path(t) if t is not None else None
        # Source-language profile (French = default). Set by the CLI after
        # resolution; every code path that builds a Context gets the French
        # default so prompts render byte-identically to the pre-token state.
        self.profile = profile if profile is not None else _languages.DEFAULT_PROFILE
        self.source_lang_provenance = source_lang_provenance
        try:
            self.text_root = Path(self.root / "texts").resolve()
        except Exception:
            self.text_root = Path(self.root / "texts")

    def engine_model(self, name):
        return self.roster.engine_model(name)

    def src_file(self):
        """The source file that wins priority: source.txt, then source.md, then any source*.

        Returns the absolute path, or None if nothing is there (mirroring the
        shell, which prints the path or empties and the caller reports).
        """
        if self.t is None:
            return None
        src = self.t / "00_source"
        if not src.is_dir():
            return None
        for p in ["source.txt", "source.md"]:
            if (src / p).is_file():
                return src / p
        for p in sorted(src.glob("source*")):
            if p.is_file():
                return p
        files = sorted(p for p in src.iterdir() if p.is_file())
        if files:
            return files[0]
        return None

    def prompt_path(self, name):
        return self.root / "prompts" / f"{name}.md"

    def phase_exit(self, code):
        raise SystemExit(code)
