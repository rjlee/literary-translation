"""In-process dispatch to the deterministic checks (scores.py).

The shell invoked `python3 bin/scores.py <sub> ...` as a subprocess for every
check. In-process dispatch keeps the exact same logic and output formats but
removes the subprocess spawn per check, which is the consolidation win.
"""
from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path

_SCORES_MODULE = None


def set_profile(profile):
    """Install the active source-language profile into the loaded scores module.

    The CLI calls this once per run, before any dispatch. Without a call the
    checks keep the French default (every existing golden test is French).
    """
    load_scores().set_profile(profile)


def load_scores():
    global _SCORES_MODULE
    if _SCORES_MODULE is not None:
        return _SCORES_MODULE
    path = Path(__file__).with_name("scores.py")
    spec = importlib.util.spec_from_file_location("translation_scores", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["translation_scores"] = mod
    spec.loader.exec_module(mod)
    _SCORES_MODULE = mod
    return mod


# Subcommands whose return value is wired into the process exit code by
# scores.py's main() (`sys.exit(cmd_<sub>(argv))`). Everything else is called
# bare and signals failure by raising SystemExit itself.
_EXIT_ARG_SUBS = {
    "calib-gate-failed",
    "ruling-quoted",
    "check-brief",
    "check-audience",
    "rulings-check",
    "voice-consistency",
    "rulings-tag",
    "gate-status",
    "drop-waived-questions",
}


def _dispatch(sub, argv):
    scores = load_scores()
    fn = getattr(scores, f"cmd_{sub.replace('-', '_')}", None)
    if fn is None:
        raise KeyError(sub)
    if sub in _EXIT_ARG_SUBS:
        # main() wraps these in sys.exit(fn(argv)) — the return value IS the rc.
        code = fn(argv)
        if isinstance(code, int) and not isinstance(code, bool):
            raise SystemExit(code)
        # A bool is never a meaningful exit code here (False reads as 0, True
        # as 1); a non-int return is a contract violation, so fail loudly.
        print(f"scores.py: {sub} returned a non-int exit code ({code!r}); treating as failure", file=sys.stderr)
        raise SystemExit(1)
    return fn(argv)


def run_scores(sub, argv):
    """Run a scores.py subcommand in-process. Returns the exit code.

    Mirrors the shell: `scores.py <sub> <argv...>` exits 0 on success, non-zero
    on failure. SystemExit codes map to the returned value, exactly as a
    subprocess would report them (a string argument prints to stderr and
    exits 1, as CPython does in the subprocess).
    """
    argv = [str(a) for a in argv]
    try:
        _dispatch(sub, argv)
        return 0
    except SystemExit as e:
        code = e.code
        if isinstance(code, int):
            return code
        if code is None:
            return 0
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return 1
        return 1
    except KeyError:
        print(f"scores.py: unknown subcommand: {sub}", file=sys.stderr)
        return 1
    except Exception:
        # The shell ran scores.py as a subprocess: a crash printed a traceback
        # and exited 1. In-process we mirror that, without dying.
        import traceback
        traceback.print_exc()
        return 1


def run_scores_quiet(sub, argv):
    """Run a check, returning its captured stdout. Never raises."""
    old_stdout = sys.stdout
    buf = io.StringIO()
    sys.stdout = buf
    try:
        run_scores(sub, argv)
    except Exception:
        pass
    finally:
        sys.stdout = old_stdout
    return buf.getvalue()


def run_scores_or_exit(sub, argv):
    rc = run_scores(sub, argv)
    if rc != 0:
        raise SystemExit(rc)
    return 0
