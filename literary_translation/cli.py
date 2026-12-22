"""Command-line entry point.

CLI contract (preserved byte-for-byte where observable):
  literary-translation <text> <phase> [args...]
  literary-translation health
  literary-translation usage  (falls through to usage)
  --help / -h / --version / -V
  literary-translation call <model> <prompt> <out> [attachments...]   (the call wrapper)
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, envload, roster as roster_mod
from . import context as context_mod
from . import helpers
from . import languages as languages_mod
from .phases import manifest as _manifest


def _slug_ok(slug):
    return bool(slug) and not slug.startswith(".") and re.fullmatch(r"[A-Za-z0-9._-]+", slug) is not None


def _strip_input_flags(argv):
    """Strip the input/location flags (--in/--source, --out) from the *prefix* of argv.

    Input flags are not phase flags: they belong to the run, not the phase.
    Everything from the first positional token onward is left untouched, so a
    value that begins with "--" inside phase args (e.g. `approve --note ...`)
    is never eaten. Returns (source, out, rest).

    --in is an alias for --source. Its meaning depends on mode:
      - with a source-file flow (file path to a .txt/.md source, or when the
        value is a file): input source text file (same as --source).
      - with the slug flow: directory to read input artifacts from.
    --out names the directory where output artifacts are stored/read (run dir).
    --out may be used with --in/--source (source-file flow) or with the slug
    flow. When --in (dir) and --out are both given in slug flow, artifacts are
    read from --in and written to --out (out is seeded from in if empty).
    """
    source_flag = None
    out_flag = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--source", "--in", "--out"):
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                print(f"{a} needs a value", file=sys.stderr)
                raise SystemExit(2)
            if a == "--out":
                out_flag = argv[i + 1]
            else:
                source_flag = argv[i + 1]
            i += 2
            continue
        if a.startswith("--source="):
            source_flag = a.split("=", 1)[1]
            i += 1
            continue
        if a.startswith("--in="):
            source_flag = a.split("=", 1)[1]
            i += 1
            continue
        if a.startswith("--out="):
            out_flag = a.split("=", 1)[1]
            i += 1
            continue
        break  # first positional: the phase (or health)
    if source_flag is not None and not source_flag.strip():
        print("--in/--source needs a path", file=sys.stderr)
        raise SystemExit(2)
    if out_flag is not None and not out_flag.strip():
        print("--out needs a directory path", file=sys.stderr)
        raise SystemExit(2)
    return source_flag, out_flag, argv[i:]


def _derived_slug(stem):
    """File stem -> a plain slug (same rules as the slug law).

    Returns "" when nothing usable remains (e.g. a stem of only punctuation).
    """
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", stem)
    s = re.sub(r"-{2,}", "-", s).strip("-.")
    if not s or not _slug_ok(s):
        return ""
    return s


def _pipeline_state_in(t):
    """True when the run directory already carries pipeline state."""
    if not t.is_dir():
        return False
    if (t / "APPROVALS.tsv").is_file() or (t / "RUNSUMMARY.md").is_file():
        return True
    if (t / ".deps").is_dir():
        return True
    for d in ("00_source", "01_digest", "02_brief", "03_glossary", "04_pass1",
              "05_pass2", "06_qa", "07_fixes", "08_shadow", "09_final"):
        p = t / d
        if p.is_dir() and any(p.iterdir()):
            return True
    return False


def _usage_notes():
    """The static prose blocks that accompany the generated phase-list section.

    These stay static in cli.py on purpose (the phase-list rows, by contrast,
    are generated from the manifest). They carry the roster-independent notes
    that the hand-written heredoc used to carry inline — the gate auto-fix
    note, the after-phase notes, and the finalise notes.
    """
    return {
        "orchestrate": "  run walks the pipeline end-to-end with human sign-offs auto-approved\n"
                       "  through the real approval machinery (APPROVALS.tsv, note \"auto (e2e)\");\n"
                       "  deterministic gates are never waived. Default is full-auto: a contested\n"
                       "  polish, a pending tokens-allow.txt and shadow dispositions (KEEP TARGET per\n"
                       "  disagreement) are waived (noted \"auto (e2e, contested)\" and\n"
                       "  \"auto (e2e, tokens-allow)\" / \"auto (e2e, shadow-dispositions)\"); the run\n"
                       "  publishes at the end through publish's four gates. On a judges-not-reliable\n"
                       "  ESCALATE, full-auto adopts the decision sheet's gate-health recommendation;\n"
                       "  all other ESCALATE reasons still stop. --gated restores the approval stops and\n"
                       "  hands the publish command to the operator; --publish stays accepted (now the\n"
                       "  default).\n"
                       "  --no-canary skips the sharpness test; --winner <alias> asserts the winner\n"
                       "  when the decision sheet ESCALATES (honoured only for a gate-PASS candidate\n"
                       "  in the sheet, refused when the sheet's AUTO-SELECT names a different\n"
                       "  candidate). --no-foreword opts out of the translator's note even when the\n"
                       "  brief carries a §10 context note; the opt-out travels with the publish\n"
                       "  command the run hands off (and must be re-given on any manual publish).\n",
        "pick": "  gate auto-fixes flagged candidates (stages *-F, re-gated in the same run)",
        "after": "  shadow drafts the independent translation with SHADOW_MODEL (must be a\n"
                 "  different family from every producer) and answers the source fact\n"
                 "  questions from it; publish diffs those answers against the final target.\n"
                 "  read runs the reader test: source+brief -> questions, a non-producing\n"
                 "  model answers them from the English target alone, and reader-gaps lists\n"
                 "  what the target fails to tell a reader; --gate makes an unanswered\n"
                 "  question exit 3 (publish uses it).\n"
                 "  A reader's report (annotations) can be dropped at 07_fixes/reader-report.md;\n"
                 "  critique and polish then treat it as a first-class input.",
        "finalise": "  publish re-runs the regression and four publication gates: the\n"
                    "  protected-token diff vs the previous target (deliberate losses go in\n"
                    "  09_final/tokens-allow.txt), the reader probe (--gate), the shadow\n"
                    "  consensus (every DIFF dispositioned in 08_shadow/dispositions.md), and\n"
                    "  the idiom gate (every calibrated audit finding closed by a polish entry or\n"
                    "  an approved pin; a missing, stale or OPEN audit refuses).\n"
                    "  A refusal leaves the previous target in place.\n"
                    "  --no-foreword publishes without the translator's note - the operator's\n"
                    "  explicit per-invocation opt-out of the brief's §10 context-note requirement;\n"
                    "  it is never assumed from an earlier run.\n"
                    "  polish runs the full regression, resolves fact-QA misses and one contested\n"
                    "  gate rerun, and auto-repairs once (a regression FAIL, a change-review\n"
                    "  FAIL or a lone dissent): exit 0 clean, 3 contested (you decide at\n"
                    "  approval), 2 failed (publish refuses); --reuse re-stages the existing fixer\n"
                    "  output instead of calling the polisher again (regression only, no new prose).\n"
                    "  --recheck verifies the -P exactly as it exists on disk — no fixer call,\n"
                    "  no re-staging — so a hand-edited -P is re-verified in place and its\n"
                    "  stamp re-bound (the operator's hand-edits are never silently overwritten).\n"
                    "  A change review lists added/overcorrected/lost wording in the diff.\n"
                    "  A FAIL triggers one automatic fix-review repair pass; if the review\n"
                    "  still FAILs, polish refuses (exit 1) and the -P cannot publish until\n"
                    "  the spans are fixed and polish --recheck passes. A lone dissent gets\n"
                    "  the same bounded pass, but it is not a refusal: a surviving dissent\n"
                    "  stays visible for your decision at approval.",
    }


def _phase_list_block():
    """The phase-list section of the usage text, generated from the manifest.

    One row per registered phase (group, name, args, one-line help), grouped by
    group with the group label on the first row of each group. The static prose
    notes are spliced in after the groups they belong to (as in the shell's
    heredoc), so the content is preserved byte-for-byte while the rows are
    derived from the manifest — the drift the hand-written heredoc carried
    (duplicated `invent` rows, a merged `ucp qlist` row, merged `review`/`after`/
    `finalise` rows, a missing `brief`/`foreword` row) is fixed by construction.
    """
    notes = _usage_notes()
    lines = []
    for group, rows in _manifest.phases_by_group():
        for i, ph in enumerate(rows):
            row = ph.name + (" " + ph.args if ph.args else "")
            comment = f"# {ph.help_text}" if ph.help_text else ""
            label = f"  {group + ':':<13}" if i == 0 else "  " + " " * 13
            lines.append(f"{label}{row:<36} {comment}".rstrip())
        note = notes.get(group)
        if note:
            lines.append(note)
    return "\n".join(lines)


def _usage_text(engines="(unresolved)", judges="(unresolved)", judge_models="(unresolved)"):
    supported = ", ".join(languages_mod.supported_codes())
    recognized = ", ".join(languages_mod.recognized_codes())
    return f"""Usage: literary-translation <text> <phase> [args...]   (literary-translation health runs the pre-flight check)
       literary-translation --source <file> <phase> [args...]   (a run directory is derived from the file)

Input: --source/--in <file>  run straight from a source text file (no texts/<slug>/ setup);
       the run directory is derived as texts/<stem>/ (or --out <dir>). The file is copied
       into <run>/00_source/source.txt — later edits to the original are NOT seen.
       --in <dir> [slug] <phase>  read input artifacts from an existing run directory
       (optionally also write there). If --out is given, outputs go to --out (seeded from --in
       when --out has no pipeline state).
       --out <dir>      store output/run artifacts in this directory (works with --source/--in
       file flow, or with <slug> <phase>).
       Location flags apply to every phase except health (repo-global).

Phases (see README "How to use — via the CLI" for checkpoints between them):
{_phase_list_block()}

Source language: --language/--lang <code> (or SOURCE_LANG in texts/<slug>/.env).
        When neither is set, the source is detected from the text (recognised: {recognized}).
        Only profiled languages run (supported: {supported}): a recognised language with no
        profile (e.g. es) is detected and refused, never mis-labelled. A too-short, ambiguous
        or unreadable source is refused, never silently defaulted.

ENGINE (producers): {engines}
  (models come from PRODUCERS/JUDGES/CRITICS/UTILITY env specs, see "Model roles")
        Roster resolution: LT_ENV > <run>/.env > <run>/roster.env >
        code defaults (for the --source flow, <run> is the --out directory or texts/<stem>/).
        An explicit shell variable always wins. Each phase prints
        "roster <file>" and "source: <name> (<provenance>)" so the panel and the
        language that ran are never implicit.
        PRODUCERS_OVERRIDE="label=provider/family/model ..." replaces the producer spec for a run (e.g. a down model)
        SHADOW_MODEL=<id> names the independent shadow model; required by the shadow phase, and it must not share a producer's or judge's family
        JUDGE_FALLBACK_MODEL=<id> optional independent fallback judge for a provider refusal (content filter or repeated unexpected end of response); must not share a producer, judge, shadow or critic family
JUDGES (never produce): {judges}   (models: {judge_models})"""


def _render_usage(env=None):
    # The roster line is resolved best-effort: a roster that cannot resolve
    # (bad env, missing file) must not keep usage unprintable.
    engines = judges = judge_models = "(unresolved)"
    try:
        r = roster_mod.resolve_roster(env if env is not None else os.environ)
        engines = " ".join(r.producers) or "(none)"
        judges = " ".join(r.judges) or "(none)"
        try:
            judge_models = " ".join(r.engine_model(j) for j in r.judges) or "(none)"
        except SystemExit:
            judge_models = "(unresolved)"
    except SystemExit:
        # A roster that cannot resolve raises SystemExit (independence guards,
        # bad role entries). Usage must still print for a broken roster —
        # an operator whose roster is wrong needs the usage text most.
        pass
    except Exception:
        pass
    return _usage_text(engines, judges, judge_models)


def _usage(root=None, env=None):
    # The usage function prints to stdout, exactly like the shell's heredoc.
    print(_render_usage(env))
    raise SystemExit(1)


def _print_summary(ctx, phase, rc, run_start, rl_start):
    # Best-effort: a failure in the summary must never mask the phase's rc
    # (the shell's run_summary is best-effort too).
    try:
        summary_print(ctx, phase, rc, run_start, rl_start)
    except Exception:
        pass


def _strip_language(args):
    """Remove --lang/--language from the phase args; return (flag, kept).

    The flag is phase-independent, so it is stripped here (never passed to a
    phase). An unknown inline value is an early, loud refusal.
    """
    flag = None
    kept = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--lang", "--language"):
            if i + 1 >= len(args) or args[i + 1].startswith("--"):
                print(f"{a} needs a value (e.g. --language fr)", file=sys.stderr)
                raise SystemExit(2)
            flag = args[i + 1]
            i += 2
        elif a.startswith("--language="):
            flag = a.split("=", 1)[1]
            i += 1
        elif a.startswith("--lang="):
            flag = a.split("=", 1)[1]
            i += 1
        else:
            kept.append(a)
            i += 1
    if flag is None:
        return None, kept
    flag = flag.strip().lower()
    if not flag:
        print("--language needs a non-empty value", file=sys.stderr)
        raise SystemExit(2)
    if flag not in languages_mod.DETECTION:
        recognized = ", ".join(languages_mod.recognized_codes())
        print(f"unknown --language '{flag}' (recognized: {recognized})", file=sys.stderr)
        raise SystemExit(2)
    # A recognized-but-unprofiled flag (e.g. --language es) is NOT refused
    # here; it is refused in _resolve_language with the honest message.
    return flag, kept


def _resolve_language(ctx, lang_flag):
    """Resolve the active source-language profile.

    Precedence: --language flag > SOURCE_LANG (env file / shell) > detection
    on the source text > refuse loudly. The pipeline never silently defaults
    to French -- a too-short, ambiguous or unreadable source is refused with
    the escapes. A missing source file is not refused here (it is the phase's
    own error to report).
    """
    if lang_flag:
        try:
            return languages_mod.get_profile(lang_flag), "flag"
        except ValueError as e:
            print(f"invalid --language '{lang_flag}': {e}", file=sys.stderr)
            raise SystemExit(2)
    env_lang = (os.environ.get("SOURCE_LANG") or "").strip().lower()
    if env_lang:
        try:
            return languages_mod.get_profile(env_lang), "env"
        except ValueError as e:
            print(f"invalid SOURCE_LANG '{env_lang}': {e}", file=sys.stderr)
            raise SystemExit(2)
    if ctx.t is not None:
        src = ctx.src_file()
        if src is not None:
            try:
                code = languages_mod.detect_source_language(src.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"source language detection unavailable: {e}", file=sys.stderr)
                code = None
            if code:
                try:
                    return languages_mod.get_profile(code), "detected"
                except ValueError:
                    name = languages_mod.detection_display_name(code)
                    supported = ", ".join(languages_mod.supported_codes())
                    print(
                        f"detected {name} ({code}), but this pipeline has no profile for it yet (supported: {supported}).\n"
                        f"  This is not a bug: the text is recognised, not mis-labelled as French.\n"
                        f"  If you are certain the text is French (e.g. a false-positive detection),"
                        f" pin it with --language fr or SOURCE_LANG=fr.",
                        file=sys.stderr,
                    )
                    raise SystemExit(2)
            supported = ", ".join(languages_mod.supported_codes())
            print(
                f"could not detect the source language of {src.relative_to(ctx.t)}: the text is too short, ambiguous or weak,"
                f" or it is not one of the languages this detector recognises (recognized: {', '.join(languages_mod.recognized_codes())}).\n"
                f"  pin it explicitly if you know the language: --language <code> or SOURCE_LANG in texts/{ctx.textslug}/.env (supported: {supported})",
                file=sys.stderr,
            )
            raise SystemExit(2)
    # No source file (or health): nothing to detect; the French default is the
    # neutral fallback and the phase reports the missing source itself.
    return languages_mod.DEFAULT_PROFILE, "default"


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    # A Windows console defaults to a legacy codepage (cp1252), so printing a
    # French guillemet, a Chinese name or an em dash would raise
    # UnicodeEncodeError mid-run. Force UTF-8 on the standard streams once, here.
    # errors="replace" keeps a hostile stream from turning a report into a crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    # call subcommand (the original generic-runner CLI contract) — before anything else; call
    # takes no input flags at all.
    if argv and argv[0] == "call":
        _root = Path(__file__).resolve().parent.parent
        if (_root / "texts" / "call").is_dir():
            print("note: texts/call exists but 'call' is reserved for the call subcommand — it wins.",
                  file=sys.stderr)
        return _call_main(argv[1:])

    # --in/--source / --out are the only location flags: they apply to the run,
    # not to the phase. Strip them from the prefix of argv — anything from the
    # first positional onward (the phase and its args) is left untouched.
    source_flag, out_flag, argv = _strip_input_flags(argv)

    if argv and argv[0] in ("--version", "-V"):
        print(f"literary-translation {__version__}")
        raise SystemExit(0)
    if argv and argv[0] in ("--help", "-h"):
        # Surface a broken LT_ENV on stderr (it is the root cause of a wrong
        # roster in the usage text) without making help unprintable or failing.
        lt_env = os.environ.get("LT_ENV")
        if lt_env:
            try:
                envload.resolve_roster(Path(__file__).resolve().parent.parent, None, None)
            except SystemExit:
                pass
        print(_render_usage())
        raise SystemExit(0)

    root = Path(__file__).resolve().parent.parent
    # --in <dir> reads an existing run directory in place; like --source it
    # bypasses the texts/<slug> containment/existence check.
    in_dir_mode = False
    if not argv:
        _usage()

    if argv[0] == "health":
        # health is repo-global: no slug, no run dir, no location flags.
        # The flags are stripped from the prefix, so one reaching here must be
        # a phase trailing arg - still a refusal.
        if source_flag is not None or out_flag is not None:
            print("health is repo-global; no --source/--in/--out", file=sys.stderr)
            raise SystemExit(2)
        args = argv[1:]
        for a in args:
            if (a in ("--source", "--in", "--out")
                    or a.startswith("--source=") or a.startswith("--in=") or a.startswith("--out=")):
                print("health is repo-global; no --source/--in/--out", file=sys.stderr)
                raise SystemExit(2)
        slug, phase = None, "health"
        run_dir = None
    elif source_flag is not None:
        explicit_run_dir = False
        # --in/--source: either a source text file (source-file flow) or an
        # input artifacts directory (slug flow). An existing directory means
        # "read input artifacts from here"; otherwise treat as a source file.
        src_path = Path(source_flag).expanduser() if source_flag is not None else None
        if source_flag is not None and not Path(source_flag).expanduser().is_absolute():
            src_path = (Path.cwd() / Path(source_flag).expanduser())
        src_path_resolved = src_path.resolve() if src_path is not None else None
        if src_path_resolved is not None and src_path_resolved.is_dir():
            explicit_run_dir = True
            in_dir_mode = True
            # --in <dir> + <slug> <phase> (or --in <dir> <phase>): read artifacts
            # from --in. If --out is also given, seed --out from --in (when --out
            # has no pipeline state) and write new outputs to --out; otherwise
            # read/write in place.
            if not argv:
                _usage()
            from . import phases as _phases
            if len(argv) >= 2 and _phases.get_phase(argv[1]) is not None and _slug_ok(argv[0]):
                slug, phase = argv[0], argv[1]
                args = argv[2:]
            elif _phases.get_phase(argv[0]) is not None:
                # slug omitted: derive from input dir name
                slug = _derived_slug(src_path_resolved.name) or "run"
                phase = argv[0]
                args = argv[1:]
            else:
                # fall back to slug+phase form to produce the normal errors
                if len(argv) < 2:
                    _usage()
                slug, phase = argv[0], argv[1]
                args = argv[2:]
                if not _slug_ok(slug):
                    print(f"invalid text slug '{slug}': use a plain name under texts/", file=sys.stderr)
                    raise SystemExit(1)
                if _phases.get_phase(phase) is None:
                    print(_render_usage(), file=sys.stderr)
                    raise SystemExit(1)
            in_dir = src_path_resolved
            if out_flag is not None:
                run_dir = Path(out_flag).expanduser()
                if not run_dir.is_absolute():
                    run_dir = Path.cwd() / run_dir
                run_dir = run_dir.resolve()
                explicit_run_dir = True
                if not _pipeline_state_in(run_dir):
                    if run_dir.exists() and any(run_dir.iterdir()):
                        # non-empty but not pipeline state: refuse to mix
                        print(f"--out: directory {run_dir} is not empty and has no pipeline state; refusing to mix contents", file=sys.stderr)
                        raise SystemExit(1)
                    # seed from input dir
                    if run_dir.exists():
                        for child in in_dir.iterdir():
                            dest = run_dir / child.name
                            if dest.exists():
                                continue
                            if child.is_dir():
                                shutil.copytree(child, dest)
                            else:
                                shutil.copy2(child, dest)
                    else:
                        shutil.copytree(in_dir, run_dir)
                print(f"input: {in_dir} (out: {run_dir}, slug: {slug})")
            else:
                run_dir = in_dir
                print(f"input/run: {in_dir} (slug: {slug})")
            # source_flag cleared so later "source-file flow" branches don't fire
            source_flag = None
        else:
            # source-file flow (existing behavior, --in is alias of --source)
            from . import phases as _phases
            phase = argv[0] if argv else ""
            if _phases.get_phase(phase) is None:
                print(_render_usage(), file=sys.stderr)
                raise SystemExit(1)
            if not src_path_resolved.is_file():
                print(f"--in/--source: no such file: {source_flag}", file=sys.stderr)
                raise SystemExit(2)
            slug = _derived_slug(src_path_resolved.stem)
            if not slug:
                print(f"--in/--source: cannot derive a slug from '{src_path_resolved.name}' (no usable name)", file=sys.stderr)
                raise SystemExit(2)
            if out_flag is not None:
                run_dir = Path(out_flag).expanduser()
                if not run_dir.is_absolute():
                    run_dir = Path.cwd() / run_dir
                run_dir = run_dir.resolve()
                explicit_run_dir = True
            else:
                run_dir = root / "texts" / slug
            if _pipeline_state_in(run_dir):
                print(f"--in/--source: run directory {run_dir} already carries pipeline state; refusing to repurpose it", file=sys.stderr)
                print(f"  choose a different --out directory, or use the explicit slug flow: literary-translation {slug} <phase>", file=sys.stderr)
                raise SystemExit(1)
            (run_dir / "00_source").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_path_resolved, run_dir / "00_source" / "source.txt")
            print(f"input: {src_path_resolved} (run: {run_dir}, slug: {slug})")
            args = argv[1:]
    else:
        if len(argv) < 2:
            # Preserve old message for the common mistake.
            if out_flag is not None and len(argv) == 1:
                print("--out needs --source (it names the run directory, not the source); or use: --out <dir> <slug> <phase>", file=sys.stderr)
                raise SystemExit(2)
            _usage()
        slug, phase = argv[0], argv[1]
        args = argv[2:]
        if not _slug_ok(slug):
            print(f"invalid text slug '{slug}': use a plain name under texts/", file=sys.stderr)
            raise SystemExit(1)
        explicit_run_dir = False
        # --out without --in/--source: explicit slug flow but store/read the
        # run artifacts in a chosen directory instead of texts/<slug>/.
        if out_flag is not None:
            run_dir = Path(out_flag).expanduser()
            if not run_dir.is_absolute():
                run_dir = Path.cwd() / run_dir
            run_dir = run_dir.resolve()
            explicit_run_dir = True
        else:
            run_dir = None

    # --lang / --language is phase-independent: strip it out of the phase args
    # and validate it before anything else is resolved.
    lang_flag, args = _strip_language(args)

    # env resolution: LT_ENV wins for every phase, then the run dir's .env
    # (texts/<slug>/.env in the slug flow, the explicit --out/--in directory when
    # given, or the --out directory in the --source flow), then code defaults.
    lt_env = os.environ.get("LT_ENV")
    if lt_env:
        # explicit LT_ENV applies to every phase (including health)
        try:
            roster_pinned, _ = envload.resolve_roster(root, None, None)
        except SystemExit:
            raise
    elif run_dir is not None and explicit_run_dir:
        # Explicit run dir (--out, or --in dir mode, or source-file flow with --out):
        # prefer the run dir's .env, fall back to the slug's.
        roster_pinned = None
        for cand in (run_dir / ".env", run_dir / "roster.env"):
            if cand.is_file():
                loaded = envload.load_env_file(cand)
                if loaded:
                    roster_pinned = str(cand)
                    break
        if roster_pinned is None and slug is not None and _slug_ok(slug) and source_flag is None:
            roster_pinned, _ = envload.resolve_roster(root, slug, None)
    elif slug is not None and _slug_ok(slug):
        roster_pinned, _ = envload.resolve_roster(root, slug, None)
    else:
        roster_pinned, _ = None, {}

    # roster resolution (raises SystemExit with the right code)
    import os as _os
    try:
        r = roster_mod.resolve_roster(_os.environ)
    except SystemExit:
        # A broken roster must not keep usage unprintable: print the degraded
        # usage (roster section says "(unresolved)"), then re-raise. The roster
        # error is already on stderr from resolve_roster — do not resolve again.
        print(_usage_text())
        raise

    # Lean is a whole-run profile, not a rank-only switch: every phase,
    # including a standalone gate/factqa-all, must leave the reference-only
    # -Z baseline unjudged.
    roster_mod.apply_profile_env(r)

    # slug validation: every phase, including "<slug> health" (health is
    # repo-global; a slug is accepted only so its .env can be honored). Under
    # --source the run dir was created by us (or chosen by --out), and under
    # --in <dir> the run dir is the explicit input directory, so the
    # containment/existence checks do not apply. Under slug+--out, the run dir
    # is explicitly named (it may live outside texts/), so the texts/<slug>
    # containment/existence check is skipped.
    if slug is not None and source_flag is None and out_flag is None and not in_dir_mode:
        t = root / "texts" / slug
        resolved = Path(t).resolve()
        texts_root = (root / "texts").resolve()
        try:
            resolved.relative_to(texts_root)
        except ValueError:
            print(f"invalid text slug '{slug}': resolves outside {texts_root}/", file=sys.stderr)
            raise SystemExit(1)
        if not resolved.is_dir():
            print(f"missing text directory: texts/{slug} (run the slug's authoring phases, or check the name)",
                  file=sys.stderr)
            raise SystemExit(1)
    if source_flag is not None:
        # source-file flow: run_dir was created above
        t = run_dir
    elif phase == "health":
        t = None
    elif run_dir is not None:
        # --out (slug flow) or --in dir mode: use the explicit run dir.
        t = run_dir
        t.mkdir(parents=True, exist_ok=True)
    else:
        t = root / "texts" / slug
    # the slug-bearing phases print the roster line and banner below (after
    # language resolution); health prints both itself (from ctx.roster_pinned).
    # helpers: reset per-phase module state like the shell's fresh env
    helpers.VERDICT_IDS = None

    ctx = context_mod.Context(
        root=root,
        textslug=slug or "",
        roster=r,
        roster_pinned=roster_pinned,
        t=None if phase == "health" else t,
    )

    # source-language resolution (flag > env > detection > refuse)
    ctx.profile, ctx.source_lang_provenance = _resolve_language(ctx, lang_flag)

    # install the profile into the deterministic checks (scores.py)
    from . import checks as checks_mod
    checks_mod.set_profile(ctx.profile)

    # roster line + source-language line (the slug-bearing phases print both)
    if slug is not None and phase != "health":
        print(f"roster {roster_pinned or 'CODE DEFAULTS (no env file)'}")
        banner = roster_mod.single_mode_banner(r)
        if banner:
            print(banner)
        line = languages_mod.language_line(ctx)
        if line:
            print(line)

    from . import phases
    phase_fn = phases.get_phase(phase)
    if phase_fn is None:
        # unknown phase: usage, exit 1 (the shell's `*)` branch). The run summary
        # still fires on the way out — the shell's EXIT trap prints it, after the
        # usage text.
        import time
        run_start = time.time()
        rl_start = 0
        runlog = ctx.root / "RUNLOG.tsv"
        try:
            rl_start = sum(1 for _ in open(runlog, encoding="utf-8"))
        except Exception:
            rl_start = 0
        summary_on = _manifest.summary_on(phase)
        print(_render_usage())
        if summary_on:
            _print_summary(ctx, phase, 1, run_start, rl_start)
        raise SystemExit(1)

    # summary tracking: only for slug-bearing, non-no-summary phases
    run_start = None
    rl_start = 0
    summary_on = _manifest.summary_on(phase)
    if summary_on:
        import time
        import os as _os2
        run_start = time.time()
        runlog = ctx.root / "RUNLOG.tsv"
        try:
            rl_start = sum(1 for _ in open(runlog, encoding="utf-8"))
        except Exception:
            rl_start = 0

    phase_rc = 0
    try:
        try:
            raw = phase_fn(ctx, args)
            if raw is None:
                phase_rc = 0
            elif isinstance(raw, bool):
                # bool is an int subclass; map it explicitly (True -> 1, False -> 0)
                # so a truthy return can never masquerade as exit 0.
                phase_rc = 1 if raw else 0
            elif isinstance(raw, int):
                phase_rc = raw
            else:
                print(f"fatal: phase returned a non-integer exit code ({raw!r})", file=sys.stderr)
                phase_rc = 1
        except SystemExit as e:
            code = e.code
            if isinstance(code, bool):
                phase_rc = 1 if code else 0
            else:
                phase_rc = code if isinstance(code, int) else (0 if code is None else 1)
        except Exception as e:
            # A crashed phase must say where it crashed; the shell surfaces the
            # subprocess traceback, so we print the in-process one (file:line
            # included) rather than a bare message.
            import traceback
            print(f"fatal: {type(e).__name__}: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr, limit=5)
            phase_rc = 1

        if summary_on:
            summary_print(ctx, phase, phase_rc, run_start, rl_start)
        raise SystemExit(phase_rc)
    except SystemExit:
        raise


def summary_print(ctx, phase, rc, run_start, rl_start):
    """Print the run summary block (time/tokens/cost), like the shell's trap.

    Also appends the block to RUNSUMMARY.md when the text directory exists.
    The manifest's summary flag gates the output (health, review, doctor, ...).
    """
    if not _manifest.summary_on(phase):
        return
    from . import runlog
    try:
        import time
        end = time.time()
        elapsed = int(end - run_start)
        log = ctx.root / "RUNLOG.tsv"
        lines = []
        if log.is_file():
            lines = log.read_text(encoding="utf-8").splitlines()
        calls = len(lines[rl_start:])
        cost = 0.0
        for line in lines[rl_start:]:
            cols = line.split("\t")
            if len(cols) >= 6:
                try:
                    cost += float(cols[5].split("cost=", 1)[1] or "0")
                except Exception:
                    pass
        cum_n, cum_cost = (runlog.calls_for_text(ctx.root, ctx.textslug, getattr(ctx, "t", None))
                           if ctx.textslug else (0, 0.0))
        h, rem = divmod(elapsed, 3600)
        m2, s2 = divmod(rem, 60)
        block = []
        block.append("")
        single = bool(getattr(getattr(ctx, "roster", None), "single_mode", False))
        block.append(f"== run summary: {phase} ({ctx.textslug}) ==" + ("  [SINGLE MODE]" if single else ""))
        block.append(
            f"elapsed {h}h{m2:02d}m{s2:02d}s  model calls {calls}  est cost ${cost:.2f}   (this text so far: {cum_n} calls, ${cum_cost:.2f})"
        )
        budget = _manifest.budget_for(ctx, phase)
        if budget and calls > 0:
            try:
                b = float(budget)
                r = calls / b
                tail = ""
                if r > 2.5:
                    tail = "  <-- re-doing work: check retries, stale stamps or re-judging"
                block.append(f"budget {calls} calls vs ~{b:.0f} expected ({r:.1f}x){tail}")
            except Exception:
                pass
        if calls > 0:
            by_model = {}
            for line in lines[rl_start:]:
                cols = line.split("\t")
                if len(cols) < 6:
                    continue
                m = cols[1]
                n = 0
                try:
                    n = float(cols[5].split("cost=", 1)[1] or "0")
                except Exception:
                    n = 0.0
                by_model[m] = (by_model.get(m, (0, 0.0))[0] + 1, by_model.get(m, (0, 0.0))[1] + n)
            lines_out = []
            for m, (cnt, c) in sorted(by_model.items(), key=lambda kv: kv[0]):
                lines_out.append(f"  {m:<42} {cnt:3d} calls ${c:.2f}")
            block.extend(lines_out)
        if rc == 0:
            nxt = _manifest.next_hint_for(ctx, phase)
            if nxt:
                block.append(f"next: {nxt}")
        text = "\n".join(block) + "\n"
        print(text, end="")
        if ctx.t is not None and ctx.t.is_dir():
            try:
                with open(ctx.t / "RUNSUMMARY.md", "a", encoding="utf-8") as fh:
                    fh.write(text)
            except Exception:
                pass
    except Exception:
        pass



def _call_main(argv):
    """call subcommand: call <model> <prompt> <out> [attachments...]"""
    root = Path(__file__).resolve().parent.parent
    if len(argv) < 3:
        print("call: <model> <prompt> <out> [attachments...]", file=sys.stderr)
        raise SystemExit(1)
    model, prompt, out = argv[0], argv[1], argv[2]
    attachments = argv[3:]
    import os as _os
    r = roster_mod.resolve_roster(_os.environ)
    banner = roster_mod.single_mode_banner(r)
    if banner:
        print(banner, file=sys.stderr)
    ctx = context_mod.Context(
        root=root, textslug="", roster=r, roster_pinned=None, t=None,
    )
    from . import call
    try:
        call.run(ctx, model, prompt, out, *attachments)
    except SystemExit as e:
        # Bare success (SystemExit(None)) maps to 0, matching the CLI convention.
        code = e.code
        raise SystemExit(code if isinstance(code, int) else (0 if code is None else 1))
    raise SystemExit(0)


