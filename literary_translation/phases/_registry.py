"""Phase registry."""
from __future__ import annotations

_PHASES = {}


def register(name):
    def deco(fn):
        _PHASES[name] = fn
        return fn
    return deco


def get_phase(name):
    return _PHASES.get(name)


def phase_names():
    return sorted(_PHASES)
