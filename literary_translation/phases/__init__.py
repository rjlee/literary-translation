"""Phases: ported from bin/translation one-for-one.

Each phase is a callable ``fn(ctx, args)`` returning an exit code (or raising
SystemExit with one). Import the submodules to populate the registry.
"""
from __future__ import annotations

import sys

from ._registry import register, get_phase, phase_names  # noqa: F401

from . import audit  # noqa: F401
from . import authoring  # noqa: F401
from . import authoring_extra  # noqa: F401
from . import produce  # noqa: F401
from . import finalise  # noqa: F401
from . import pick  # noqa: F401
from . import after  # noqa: F401
from . import run  # noqa: F401
from .manifest import next_step  # noqa: F401

__all__ = ["register", "get_phase", "phase_names", "run_nested", "next_step"]


def run_nested(ctx, phase, args=None):
    """Invoke another phase in-process (nested, quiet). Returns the phase's exit
    code (or 1 when the phase is unknown/crashes) instead of exiting, so callers
    can handle a failure the way the shell's `|| exit 1` or `|| true` did."""
    fn = get_phase(phase)
    if fn is None:
        return 1
    try:
        rc = fn(ctx, list(args or []))
        if rc is None:
            return 0
        if isinstance(rc, bool):
            return 1 if rc else 0
        return rc if isinstance(rc, int) else 1
    except SystemExit as e:
        if e.code is None or e.code == 0:
            # Bare success — the code-0 convention used by cli.py.
            return 0
        if isinstance(e.code, bool):
            return 1 if e.code else 0
        return e.code if isinstance(e.code, int) else 1
    except Exception as e:
        import traceback
        print(f"nested phase '{phase}' crashed: {e!r}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1

