"""Native orchestration harness for the translation CLI.

Runs the real CLI (`python3 -m literary_translation`) against an isolated sandbox copy
of the repo so the real tree is never touched and no network is spent: every
model call is served by tests/fixtures/fake_opencode.py, launched through the
LT_OPENCODE_CMD env knob (a cross-platform replacement for putting a shell
shim on PATH).

Same sandbox layout, same roster bindings and same per-check env overrides
as the shell orchestration suite this suite replaces (now removed): the
native port proves the same claims on the same sequential run.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Explicit label=model bindings for the short names the fixtures carry. The
# pipeline has no alias table: a bare name never stands for a model, so each
# test binds its short name to a model id at the point of use.
R_BP = "bp=local/example-model"
R_DS = "ds=example/alpha-flash"
R_FABLE = "fable=example/bravo-flash"
R_MM = "mm=example/golf-flash"
R_MIMO = "mimo=example/delta-flash"
R_GEM = "gem=example/echo-flash"

# The suite-level role exports the shell suite makes (its default roster).
# SHADOW_MODEL is an independent family — no producer or judge/critic family
# in the suite's roster — so the hand-seeded shadow files carry a consistent
# model. A test that deliberately exercises an unset/conflicted shadow passes
# its own explicit SHADOW_MODEL (or ""), which overrides this.
DEFAULT_ROSTER_ENV = {
    "PRODUCERS_OVERRIDE": f"{R_BP} {R_DS} {R_FABLE}",
    "JUDGES": f"{R_MM} {R_MIMO} {R_GEM}",
    "CRITICS": f"{R_FABLE} {R_GEM}",
    "SHADOW_MODEL": "example/foxtrot-flash",
    "UTILITY": "example/alpha-flash",
    # The harness fixture text is a short French passage — too short to
    # detect honestly — so the fixture pins the language exactly as a real
    # operator does for a short French text.
    "SOURCE_LANG": "fr",
}


class Harness:
    """One sandbox per test class — never the real repo."""

    def __init__(self):
        # resolve(): on Windows mkdtemp hands back the 8.3 short form
        # (C:\Users\RUNNER~1\...), while the CLI canonicalises paths; the two
        # spellings never compare equal, so every dep stamp read as "unstamped".
        self.tmp = Path(tempfile.mkdtemp(prefix="translation-orch.")).resolve()
        self.sandbox = self.tmp / "repo"
        self.sandbox.mkdir()
        shutil.copytree(
            REPO / "literary_translation", self.sandbox / "literary_translation",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copytree(REPO / "prompts", self.sandbox / "prompts")
        # A real clone carries the runner agents project-locally; copy them so
        # the sandbox does not depend on a global ~/.config/opencode install
        # (that dependency passed on a developer machine and failed on CI).
        shutil.copytree(REPO / ".opencode", self.sandbox / ".opencode",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        bin_dir = self.sandbox / "bin"
        bin_dir.mkdir()
        # phases invoke scores.py as a script; the sandbox gets a plain copy
        shutil.copyfile(REPO / "literary_translation" / "scores.py", bin_dir / "scores.py")
        for f in ("judge-stress.sh", "stampcheck.py"):
            src = REPO / "bin" / f
            if src.is_file():
                shutil.copy2(src, bin_dir / f)
        (self.sandbox / "texts").mkdir()

    # -- paths / fixture helpers --------------------------------------------

    def text(self, slug):
        return self.sandbox / "texts" / slug

    def make_text(self, slug, source="Source francais.\n", brief="# brief\n",
                  binding="# binding\n", source_file="source.txt",
                  source_extra=None):
        d = self.text(slug)
        (d / "00_source").mkdir(parents=True, exist_ok=True)
        (d / "02_brief").mkdir(parents=True, exist_ok=True)
        (d / "03_glossary").mkdir(parents=True, exist_ok=True)
        if source is not None:
            (d / "00_source" / source_file).write_text(source, encoding="utf-8")
        if source_extra:
            (d / "00_source" / source_extra[0]).write_text(source_extra[1], encoding="utf-8")
        if brief is not None:
            (d / "02_brief" / "brief.md").write_text(brief, encoding="utf-8")
        if binding is not None:
            (d / "03_glossary" / "binding.md").write_text(binding, encoding="utf-8")
        return d

    def fixture_text(self):
        """The suite's default fixture (both source forms present)."""
        d = self.make_text(
            "fixture",
            source="Froides, noires, les châtaignes grillées grillaient...\n",
            brief="# brief\n",
            binding="# binding\n",
        )
        (d / "00_source" / "source.md").write_text(
            "# source.md (should lose to source.txt in src_file priority)\n",
            encoding="utf-8")
        return d

    def approve(self, slug, rel, env=None):
        return self.run(slug, "approve", rel, env=env)

    # -- running ------------------------------------------------------------

    def base_env(self, extra=None):
        import shlex
        env = os.environ.copy()
        fake = str(FIXTURES / "fake_opencode.py")
        # The engine knob: a shell-style command string that call.py shlex-splits,
        # so paths with spaces survive. Same shape on every platform.
        env["LT_OPENCODE_CMD"] = f"{shlex.quote(sys.executable)} {shlex.quote(fake)}"
        env.update(DEFAULT_ROSTER_ENV)
        if extra:
            env.update(extra)
        return env

    def run(self, *args, env=None, timeout=300):
        proc = subprocess.run(
            [sys.executable, "-m", "literary_translation", *args],
            cwd=self.sandbox, env=self.base_env(env),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        return SimpleNamespace(
            rc=proc.returncode, out=proc.stdout, err=proc.stderr,
            text=proc.stdout + proc.stderr,
        )

    def run_call(self, *args, env=None, timeout=120):
        return self.run("call", *args, env=env, timeout=timeout)

    def run_in(self, cwd, *args, env=None, timeout=300):
        """Run the CLI with a different working directory (e.g. a git repo)."""
        proc = subprocess.run(
            [sys.executable, "-m", "literary_translation", *args],
            cwd=cwd, env=self.base_env(env),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        return SimpleNamespace(
            rc=proc.returncode, out=proc.stdout, err=proc.stderr,
            text=proc.stdout + proc.stderr,
        )

    def scores(self, *argv, env=None):
        proc = subprocess.run(
            [sys.executable, str(self.sandbox / "bin" / "scores.py"), *argv],
            cwd=self.sandbox, env=self.base_env(env),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        return SimpleNamespace(
            rc=proc.returncode, out=proc.stdout, err=proc.stderr,
            text=proc.stdout + proc.stderr,
        )

    def dep_write(self, stamp, *paths):
        return self.scores("dep-write", str(stamp), *[str(p) for p in paths])

    # -- cleanup ------------------------------------------------------------

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.cleanup()
        return False
