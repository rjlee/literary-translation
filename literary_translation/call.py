"""The model-call wrapper — the original shell pipeline's generic runner (mt.sh), ported.

Kept byte-for-byte where observable:
  * agent selection (hybrid): the Zen free tier rejects tool-restricted agents,
    so big-pickle and every `opencode/*-free` model run under the tool-enabled
    `headless`; every other engine runs under the tool-denied `headless-strict`.
    LT_AGENT overrides.
  * reasoning effort: thinking-capable models are run with a per-call
    inline OpenCode config pinning the documented ``reasoning_effort`` (Inkling
    2 Mini: none=0.0, minimal=0.1, low=0.2, medium=0.7, high=0.9 default) at the
    model level — only when a call explicitly pins a level. The overlay is
    built per call so it always names the model — a static overlay can silently
    no-op on a model it does not list. An explicit OPENCODE_CONFIG or
    OPENCODE_CONFIG_CONTENT already in the environment wins (the caller's
    environment is upstream of the wrapper). With no knob and no per-call
    decision: local/ models keep full thinking (the measured local behavior is
    unreliable at medium — see call.py's branch note — so nothing is pinned),
    and the unforced default (the shipped gateway roster) keeps the minimal
    overlay unchanged — medium is unmeasured for the gateway panel, so flipping
    the default would be an assumption, not a measurement. The pipeline never
    claims a speedup that does not exist — thinking is only clamped to a
    documented level, never disabled.
  * timeout: LT_TIMEOUT (default 600), enforced in-process (TERM, then a 15s
    grace, then KILL) — the same budget policy the shell's `timeout -k 15`
    applied. No external `timeout` binary is needed, so the call runs on
    Windows too.
  * prompt: a template name under prompts/, or a real path. A missing template
    fails before spending a call.
  * atomic write: output goes to a temp file beside the destination, then
    renamed; a killed process cannot leave a partial file.
  * best-effort tree guard: warn if the working tree changed beyond the expected
    output file during the call.
  * RUNLOG row appended per call.
"""
from __future__ import annotations

import json
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

def render_prompt(text, profile):
    """Render a prompt template for the resolved source-language profile.

    The templates carry the source-language tokens: {{SOURCE_LANG}} (the
    display name, e.g. "French"), {{PRONOUN_PAIR}} and {{PRONOUN_PAIR_CAP}}
    (e.g. "tu/vous" / "Tu/vous"), {{IMPERSONAL_MARKER}} (e.g. "on") and
    {{RESTRICTION_CONSTRUCTIONS}} (e.g. the « ne…que » list). The French
    profile renders byte-identical to the source files -- pinned by
    tests/test_languages.py -- so every French run is unaffected.
    """
    if profile is None:
        return text
    cap = getattr(profile, "pronoun_pair_cap", "") or profile.pronoun_pair
    return text.replace("{{SOURCE_LANG}}", profile.source_name) \
                .replace("{{PRONOUN_PAIR}}", profile.pronoun_pair) \
                .replace("{{PRONOUN_PAIR_CAP}}", cap) \
                .replace("{{IMPERSONAL_MARKER}}", profile.impersonal_marker) \
                .replace("{{RESTRICTION_CONSTRUCTIONS}}", profile.restriction_constructions)


DEFAULT_TIMEOUT = 600
# The 15s grace behind the shell's `timeout -k 15 <budget>`: after the budget
# expires the engine gets SIGTERM, and is SIGKILLed if still alive 15s later.
KILL_GRACE_S = 15


def engine_argv_prefix():
    """The argv prefix that launches the engine (the first command, before
    the per-call arguments).

    Defaults to the `opencode` binary on PATH. LT_OPENCODE_CMD overrides it
    with a shell-style command string (e.g. "opencode serve", a shim, or a
    Python interpreter running a local fake) — used by the test harness and by
    local overrides, so the pipeline never shells out to a PATH binary it
    did not intend.
    """
    raw = os.environ.get("LT_OPENCODE_CMD")
    if raw:
        return shlex.split(raw)
    return ["opencode"]


def _stop_engine(proc):
    """TERM, then KILL after the grace period. -> the engine's stderr."""
    err = ""
    try:
        proc.send_signal(signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        _, err = proc.communicate(timeout=KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        # Bound the post-kill drain too: a grandchild that inherited the
        # stderr pipe survives the kill and blocks EOF, and an unbounded
        # communicate() would then hang the phase until a human intervenes.
        # Second timeout (or a refused second drain): reap the killed child
        # with a bounded wait and report what was captured - an incomplete
        # tail beats a hung phase.
        try:
            _, err = proc.communicate(timeout=KILL_GRACE_S)
        except Exception:
            try:
                proc.wait(timeout=KILL_GRACE_S)
            except Exception:
                pass
    return err or ""


# A provider quota refusal (HTTP 402) is not a model failure. opencode holds the
# request and schedules its own retry hours later, so waiting out the call budget
# hides a condition only time (or a human) can resolve - and reports it as a
# phase failure, which sends the operator to look at the wrong thing. The engine
# writes the refusal into its event stream as it happens, so the budget loop
# watches for it and stops at once with a distinguishable exit code.
QUOTA_EXIT = 75
# A provider content-filter refusal is an external policy decision, not a
# translation verdict and not a transient failure: the same input will be
# refused again. Give it its own exit status so callers never retry it, never
# treat it as a No/Maybe verdict, and never trigger a quality auto-repair.
CONTENT_FILTER_EXIT = 76
# A provider that ends the response unexpectedly (provider.invalid-output)
# makes opencode retry the whole step inside one session - re-buying the prompt
# and any reasoning every time. On a deterministic truncation (a mid-answer
# content cut, as seen on a 91-question fact-QA sheet) that loops until the
# call budget expires. When the stream shows a second such retry, the budget
# loop stops the engine and callers treat it like a refusal: no retry, no
# verdict, and the configured fallback judge may answer once instead.
PROVIDER_INVALID_OUTPUT_EXIT = 77
_QUOTA_MARK = '"type":"provider.quota"'
_CONTENT_FILTER_MARK = "provider.content-filter"
_INVALID_OUTPUT_MARK = "provider.invalid-output"
_INVALID_OUTPUT_RETRY_LIMIT = 2
_POLL_SLICE_S = 15


def _quota_refusal(out_fh):
    """-> the provider's quota message if the engine has already reported one."""
    try:
        path = out_fh.name
    except AttributeError:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 262144))
            tail = fh.read()
    except OSError:
        return ""
    if _QUOTA_MARK not in tail:
        return ""
    for line in tail.splitlines():
        if _QUOTA_MARK not in line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = ((ev.get("error") or {}).get("message") or "").strip()
        if msg:
            return msg
    return "provider quota exhausted"


def _invalid_output_retries(events):
    """Number of opencode in-session retries caused by the provider ending the
    response unexpectedly (provider.invalid-output)."""
    n = 0
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "retry":
            continue
        err = ev.get("error")
        if isinstance(err, dict):
            typ = str(err.get("type", "")).lower()
            msg = str(err.get("message", "")).lower()
        else:
            typ, msg = "", str(err or "").lower()
        if "invalid-output" in typ or "ended unexpectedly" in msg:
            n += 1
    return n


def _invalid_output_refusal(out_fh):
    """-> (count, message) of provider.invalid-output retry events in the
    partial stream. Read while the engine is still running (budget loop)."""
    try:
        path = out_fh.name
    except AttributeError:
        return 0, ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 262144))
            tail = fh.read()
    except OSError:
        return 0, ""
    events = []
    for line in tail.splitlines():
        if _INVALID_OUTPUT_MARK not in line and "ended unexpectedly" not in line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(ev)
    if not events:
        return 0, ""
    msg = ""
    for ev in events:
        err = ev.get("error") if isinstance(ev, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or msg)
    return _invalid_output_retries(events), msg


def _neutral_cwd(root):
    """A project-less working directory for headless calls, carrying only agents.

    opencode injects the project's AGENTS.md into every session whose working
    directory sits inside the repository - 14.7 KB (~3.9k input tokens) on this
    repo, measured per call: the same one-word prompt costs 5,742 input tokens
    from the repo root and 1,785 from an empty directory, and copying AGENTS.md
    into the empty directory brings it back to 5,733. A headless call is
    tool-denied and reads only its attachments, so the developer instructions
    are pure per-call cost.

    Run the engine from a neutral directory that carries just the runner agent
    definitions (opencode still has to resolve `--agent`). Stable per repository
    so the engine's background service and caches are reused across calls.
    """
    import hashlib
    tag = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:12]
    uid = getattr(os, "getuid", lambda: 0)()
    base = Path(tempfile.gettempdir()) / f"lt-headless-{uid}-{tag}"
    agents = base / ".opencode" / "agents"
    try:
        agents.mkdir(parents=True, exist_ok=True)
        src_dir = Path(root) / ".opencode" / "agents"
        if not src_dir.is_dir():
            return None
        for src_agent in sorted(src_dir.glob("*.md")):
            dst = agents / src_agent.name
            try:
                data = src_agent.read_bytes()
                if not dst.is_file() or dst.read_bytes() != data:
                    dst.write_bytes(data)
            except OSError:
                continue
    except OSError:
        return None
    return base


def _run_engine(argv_list, out_fh, call_env, timeout, cwd=None):
    """Launch the engine and return its exit code.

    Enforces the budget in-process instead of via the `timeout` binary:
    SIGTERM at the budget, then SIGKILL KILL_GRACE_S later if the engine is
    still alive (the same TERM-then-KILL contract `timeout -k 15` applied).
    A budget expiry exits 124, exactly like `timeout` did — callers treat
    124/137 as the model's own budget verdict and never retry the same budget.

    The budget is spent in short slices so a provider quota refusal in the
    event stream is caught within seconds instead of after the whole budget.
    """
    proc = subprocess.Popen(argv_list, stdout=out_fh, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            env=call_env, cwd=str(cwd) if cwd else None)
    deadline = time.monotonic() + max(1, timeout)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 124, _stop_engine(proc)
        try:
            _, err = proc.communicate(timeout=min(remaining, _POLL_SLICE_S))
            return (proc.returncode if proc.returncode is not None else 0), (err or "")
        except subprocess.TimeoutExpired:
            quota = _quota_refusal(out_fh)
            if quota:
                print(f"call: the provider quota is exhausted - stopping now instead of "
                      f"waiting out the engine's own retry: {quota}", file=sys.stderr)
                return QUOTA_EXIT, _stop_engine(proc)
            inv_n, inv_msg = _invalid_output_refusal(out_fh)
            if inv_n >= _INVALID_OUTPUT_RETRY_LIMIT:
                print(f"call: the provider ended the response unexpectedly {inv_n} time(s) "
                      f"in one session - stopping now instead of letting the engine retry "
                      f"the whole prompt again: {inv_msg or 'provider.invalid-output'}",
                      file=sys.stderr)
                return PROVIDER_INVALID_OUTPUT_EXIT, _stop_engine(proc)


def engine_display_name():
    """Short name of the engine prefix (first argv element), for pre-flight checks."""
    prefix = engine_argv_prefix()
    return prefix[0] if prefix else "opencode"
# The documented Inkling 2 Mini reasoning_effort levels (0.0-0.99 numeric
# values are also accepted by the engine, but opencode only exposes the named
# levels, so the knob validates against these).
_REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# The lighter levels: a call pinned to one of these finishes well inside a
# modest budget, so it gets a reduced thinking budget instead of the wide one.
_LIGHT_REASONING_EFFORTS = ("none", "minimal", "low", "medium")

LT_REASONING_OFF_DEFAULT = (
    "commandcode/z-ai/glm-5.3-flash commandcode/Qwen/Qwen3.8-Flash "
    "commandcode/xai/grok-4.7 opencode-go/glm-5.3-flash opencode-go/grok-4.7 "
    "opencode-go/qwen3.8-flash"
)


def _timeout_for(model, reasoning_effort=None):
    """Timeout policy, ported from the shell's generic runner (one call site):
    LT_TIMEOUT wins; otherwise LT_TIMEOUT_DEFAULT/_JUDGE (600); local models
    get _SLOW/_QWEN (900); *-free engines get _FREE (420); reasoning-off models
    get _JUDGE_THINKING (900); a call pinned to a lighter-than-high level
    gets _QA (300); judge-heavy-listed models get _HEAVY_S (1500).

    Deliberate divergence from the shell's generic runner: the shell's reasoning-off branch reads
    only the explicit LT_REASONING_OFF env var (it is defaulted later in the
    file, so a model in the *default* list keeps 600s). Here the default list is
    honoured too — the shell's generic runner's own comment says a reasoning-burning model needs the
    wide budget, and applying the overlay to a model it does not budget is an
    inconsistent state. This is the one place the port deviates from the shell.

    ``reasoning_effort`` is an explicit per-call decision (None = decide from
    the model list, as before). A QA-phase call pinning a lighter level
    (none/minimal/low/medium) gets the reduced QA budget (LT_TIMEOUT_QA,
    default 300s) instead of the wide thinking budget -- so a hung call is
    bounded instead of burning 900s. Pinned to high/xhigh/max it is effectively
    full thinking and keeps the thinking budget. False (sensitivity-critical
    phases, producer calls) keeps the model's plain budget, keeping the wide
    thinking budget for the env-list models: they are thinking-capable and are
    run at full thinking.
    """
    env = os.environ
    if env.get("LT_TIMEOUT"):
        try:
            return int(env["LT_TIMEOUT"])
        except ValueError:
            print(f"call: invalid LT_TIMEOUT '{env['LT_TIMEOUT']}' (using default)", file=sys.stderr)
    tmo = _int_env("LT_TIMEOUT_DEFAULT", None, _int_env("LT_TIMEOUT_JUDGE", None, DEFAULT_TIMEOUT))
    if model.startswith("local/"):
        tmo = _int_env("LT_TIMEOUT_SLOW", None, _int_env("LT_TIMEOUT_QWEN", None, 900))
    elif model.endswith("-free"):
        tmo = _int_env("LT_TIMEOUT_FREE", None, 420)
    if reasoning_effort is None:
        # No per-call decision: the env-list default applies.
        if model in _reasoning_off_set():
            tmo = _int_env("LT_TIMEOUT_JUDGE_THINKING", None, 900)
    elif reasoning_effort is False:
        # Explicit full thinking: keep the plain budget for a local model /
        # free tier, and the wide thinking budget for env-list models.
        if model in _reasoning_off_set():
            tmo = _int_env("LT_TIMEOUT_JUDGE_THINKING", None, 900)
    elif reasoning_effort in _LIGHT_REASONING_EFFORTS:
        # Pinned lighter than high: the call finishes well inside a modest
        # budget, so it gets the reduced QA budget (LT_TIMEOUT_QA, 300s) --
        # a hung one must not burn the wide thinking budget before the kill.
        tmo = _int_env("LT_TIMEOUT_QA", None, 300)
    else:
        # Pinned high/xhigh/max: effectively full thinking, wide budget.
        tmo = _int_env("LT_TIMEOUT_JUDGE_THINKING", None, 900)
    heavy = (env.get("LT_TIMEOUT_JUDGE_HEAVY") or "").split()
    if model in heavy:
        tmo = _int_env("LT_TIMEOUT_JUDGE_HEAVY_S", None, 1500)
    return tmo


def _int_env(name, fallback=None, default=None):
    """int(env[name]) or fallback/default, loudly on garbage instead of crashing."""
    raw = os.environ.get(name)
    if not raw:
        return fallback if fallback is not None else default
    try:
        return int(raw)
    except ValueError:
        print(f"call: invalid {name} '{raw}' (using default)", file=sys.stderr)
        return fallback if fallback is not None else default


def _agent_for(model):
    lt_agent = os.environ.get("LT_AGENT")
    if lt_agent:
        return lt_agent
    # case "$MODEL" in opencode/big-pickle|opencode/*-free)
    if model == "opencode/big-pickle" or (model.startswith("opencode/") and model.endswith("-free")):
        return "headless"
    return "headless-strict"


def _reasoning_off_set():
    return set((os.environ.get("LT_REASONING_OFF") or LT_REASONING_OFF_DEFAULT).split())


def _reasoning_effort_content(model, effort):
    """An inline OpenCode config pinning ``model``'s documented reasoning effort.

    The Inkling 2 Mini spec (reasoning_effort) is mapped into the prompt as a
    numeric system message; the documented levels are none/minimal/low/medium/
    high/xhigh/max. The config targets the model entry (the global config sets
    reasoningEffort at the model level, and model-level settings win), built
    per call so it always names the model being called.

    Returns None for an unrecognised effort level — garbage must not be
    silently applied.
    """
    provider, _, name = model.partition("/")
    if not provider or not name or effort not in _REASONING_EFFORTS:
        return None
    return json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "providers": {
            provider: {
                "models": {
                    name: {"settings": {"reasoningEffort": effort}},
                },
            },
        },
    })


def _porcelain_status_lines(stdout, out_rel):
    """NUL-separated `git status --porcelain -z` stdout -> porcelain-style lines.

    ``-z`` emits every path verbatim: no C-quoting of spaces, quotes, control
    characters or non-ASCII bytes (plain porcelain octal-escapes those by
    default, so an accented slug like texts/l'ombre/... never matched out_rel
    and the guard fired on every call). Rename/copy entries carry two paths
    (new, then old); the pair is kept or dropped together, matching either side
    against out_rel. Exact match, not substring.
    """
    lines = []
    fields = stdout.split("\0")
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if not entry.strip():
            continue
        status, path = entry[:2], entry[3:].strip()
        if entry.startswith(("R", "C")) and i < len(fields):
            # rename/copy: the next field is the pre-rename path
            old = fields[i].strip()
            i += 1
            if path == out_rel or old == out_rel:
                continue
            lines.append(f"{status} {path}")
        else:
            if path == out_rel:
                continue
            lines.append(entry)
    return lines


def _snapshot_tree(root, out_rel):
    """Best-effort git status, minus any entry for the phase's own output file."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "-z"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode != 0:
            return None
        return _porcelain_status_lines(proc.stdout, out_rel)
    except Exception:
        return None


def _jq_text_parts(events):
    """Extract the text parts from the event stream, in-process (no jq).

    Same output shape as the shell's `jq -r 'select(.type == "text") | .part.text'`:
    strings pass through, a null text part prints "null", numbers/booleans print
    their string form, and anything else prints compact JSON.
    """
    out = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "text":
            continue
        part = ev.get("part")
        text = part.get("text") if isinstance(part, dict) else None
        if isinstance(text, str):
            out.append(text)
        elif text is None:
            out.append("null")
        elif isinstance(text, (int, float, bool)):
            out.append(str(text).lower() if isinstance(text, bool) else str(text))
        else:
            out.append(json.dumps(text, ensure_ascii=False))
    return out


def _content_filter_reason(events, raw=""):
    """The provider's content-filter message if one of the error events is a
    content-filter refusal. Supports both opencode shapes: the live
    ``{type: provider.content-filter, message: ...}`` and the older
    ``{name: ..., data: {message: ...}}`` form."""
    for ev in events or []:
        if not isinstance(ev, dict) or ev.get("type") != "error":
            continue
        err = ev.get("error")
        if not isinstance(err, dict):
            continue
        typ = str(err.get("type") or err.get("name") or "")
        msg = str(err.get("message") or "")
        data = err.get("data")
        if not msg and isinstance(data, dict):
            msg = str(data.get("message") or "")
        blob = (typ + " " + msg).lower()
        if ("content-filter" in typ.lower() or "datainspectionfailed" in blob
                or "inappropriate content" in blob):
            return msg or typ or "provider content filter"
    raw_l = (raw or "").lower()
    if _CONTENT_FILTER_MARK in raw_l or "datainspectionfailed" in raw_l:
        return "provider content filter"
    return ""


def _jq_errors(events):
    msgs = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "error":
            continue
        err = ev.get("error")
        if not isinstance(err, dict):
            msgs.append(str(err) if err is not None else "error")
            continue
        name = err.get("type") or err.get("name", "")
        data = err.get("data")
        msg = err.get("message", "")
        if not msg and isinstance(data, dict):
            msg = data.get("message", "")
        msgs.append(f"{name}: {msg}")
    return msgs


def _step_tokens(tokens_obj):
    """One step's token count from opencode's step_finish payload.

    opencode reports {input, output, reasoning, cache:{read,write}} with no
    "total" key (older builds and the fake engine do emit "total"). Prefer a
    numeric total; otherwise sum the parts - prompt + completion + reasoning +
    cache reads/writes - which is every token the model saw or produced. A
    payload with no usable number returns None, never 0-by-accident.
    """
    if not isinstance(tokens_obj, dict):
        return None
    total = tokens_obj.get("total")
    if isinstance(total, (int, float)) and not isinstance(total, bool):
        return total
    parts = [tokens_obj.get(k) for k in ("input", "output", "reasoning")]
    cache = tokens_obj.get("cache")
    if isinstance(cache, dict):
        parts += [cache.get("read"), cache.get("write")]
    nums = [p for p in parts
            if isinstance(p, (int, float)) and not isinstance(p, bool)]
    if not nums:
        return None
    return sum(nums)


def _jq_token_parts(events):
    """Per-channel token totals from step_finish events.

    The RUNLOG total is useful for budgeting; evaluating where the tokens went
    (attachments vs reasoning vs cached prefix) needs the parts separately.
    Absent channels stay blank rather than pretending to be zero.
    """
    keys = (("input", ("input",)), ("output", ("output",)),
            ("reasoning", ("reasoning",)),
            ("cache_read", ("cache", "read")), ("cache_write", ("cache", "write")))
    sums = {name: 0 for name, _ in keys}
    seen = set()
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "step_finish":
            continue
        part = ev.get("part")
        tokens = part.get("tokens") if isinstance(part, dict) else None
        if not isinstance(tokens, dict):
            continue
        for name, path in keys:
            value = tokens
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                sums[name] += value
                seen.add(name)
    return {name: (_fmt_num(sums[name]) if name in seen else "") for name, _ in keys}


def _jq_totals(events):
    tokens = []
    costs = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "step_finish":
            continue
        part = ev.get("part")
        if not isinstance(part, dict):
            part = {}
        total = _step_tokens(part.get("tokens"))
        tokens.append(total if total is not None else 0)
        cost = part.get("cost")
        costs.append(cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else 0)
    if not tokens and not costs:
        return "", ""
    return _fmt_num(sum(tokens)) if tokens else "", _fmt_num(sum(costs)) if costs else ""


def _fmt_num(n):
    if isinstance(n, float) and not math.isfinite(n):
        return ""
    if n == int(n) and abs(n) < 1e15:
        return str(int(n))
    return f"{n:.10g}"


_PROCESS_RUN_ID = None


def process_run_id():
    """Stable id for this pipeline invocation (one resume attempt, one CLI run).

    A resume is a new process and gets a new id, so RUNLOG rows from retries,
    later attempts, and superseded work can be separated without guessing from
    timestamps. LT_RUN_ID overrides for callers that want to group processes.
    """
    global _PROCESS_RUN_ID
    env = (os.environ.get("LT_RUN_ID") or "").strip()
    if env:
        return env
    if _PROCESS_RUN_ID is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        _PROCESS_RUN_ID = f"{stamp}-{os.getpid()}"
    return _PROCESS_RUN_ID


def run(ctx, model, prompt, out, *attachments, timeout=None, reasoning_effort=None, purpose=None):
    """Run one model call. Raises SystemExit(1) on failure, exactly like the shell's generic runner.

    ``reasoning_effort`` is the phase-scoped knob made per-call:
      * a documented level ("medium") — pin that reasoning effort for this call only
      * False — the producer answer: never apply an overlay, keep full thinking
      * None  — the env-list default: the reasoning overlay with the default
        (minimal) level, or, for local/ models, the local level

    An explicit OPENCODE_CONFIG / OPENCODE_CONFIG_CONTENT in the environment
    wins over the overlay (the caller's environment is upstream of the wrapper).
    """
    root = Path(ctx.root)

    out_arg = out  # the argument as given (the shell records it verbatim)
    timeout = timeout if timeout is not None else _timeout_for(model, reasoning_effort)

    agent = _agent_for(model)

    # Per-call environment: the overlay is applied to THIS subprocess only. The
    # shell exported it inside its own process for one invocation; mutating
    # os.environ here would leak the overlay into every later call in the same
    # process (a gateway model invoked after a default judge would inherit the
    # reasoning overlay instead of the default config).
    call_env = dict(os.environ)
    overlay_content = ""
    if reasoning_effort is False:
        pass  # explicit per-call decision: keep this call's full thinking
    elif reasoning_effort:
        overlay_content = _reasoning_effort_content(model, reasoning_effort)
        if overlay_content is None:
            print(f"call: unknown reasoning effort '{reasoning_effort}' for {model} - keeping the default", file=sys.stderr)
    elif model.startswith("local/"):
        # Generic local convention: local models keep full thinking. A medium
        # overlay was tried and measured on this engine through opencode: the
        # agent system prompt inflates generation past the 40,960 output cap
        # (killed at the 300s QA budget), and the direct-POST numbers for
        # medium (~23k tokens) are no better than high/default -- so the pin
        # was removed rather than kept as a false speed knob. A scenario that
        # pins LT_QA_REASONING_EFFORT gets the overlay explicitly; it will
        # need the matching budget.
        pass
    elif model in _reasoning_off_set():
        # The unforced default (shipped roster): thinking-capable gateway judges
        # run at minimal effort — unchanged behaviour. Minimal is kept as the
        # gateway default because medium is unmeasured for the gateway panel
        # (glm/qwen/grok): changing the shipped default would be an assumption,
        # not a measurement. The local/ convention and any scenario that pins
        # LT_QA_REASONING_EFFORT to medium get the measured-safe level.
        overlay_content = _reasoning_effort_content(model, "minimal")
    if overlay_content and not call_env.get("OPENCODE_CONFIG")             and not call_env.get("OPENCODE_CONFIG_CONTENT"):
        call_env["OPENCODE_CONFIG_CONTENT"] = overlay_content

    # Prompt resolution: a template name under prompts/, or a real path (a real
    # path wins). Relative paths resolve against the repo root — this is what
    # the shell's generic runner does through cwd=ROOT, made independent of the invocation cwd.
    prompt_path = Path(prompt)
    if not prompt_path.is_absolute():
        prompt_path = root / prompt_path
    if prompt_path.is_file():
        prompt_file = prompt_path
    else:
        prompt_file = root / "prompts" / f"{prompt}.md"
    if not prompt_file.is_file():
        print(f"call: no prompt file for '{prompt}' (looked for {prompt_file})", file=sys.stderr)
        raise SystemExit(1)
    prompt_text = prompt_file.read_text(encoding="utf-8")
    # A ctx that carries no profile (a duck-typed test fixture) renders as the
    # French default -- render with an empty token set is an identity operation.
    profile = getattr(ctx, "profile", None)
    if profile is None:
        from .languages import DEFAULT_PROFILE
        profile = DEFAULT_PROFILE
    prompt_text = render_prompt(prompt_text, profile)

    # Output path: absolute as given, otherwise relative to the repo root.
    out_path = Path(out)
    if not out_path.is_absolute():
        out_path = root / out_path
    out_path = out_path.resolve()
    try:
        out_rel = str(out_path.relative_to(root.resolve()))
    except Exception:
        out_rel = str(out_path)

    # best-effort tree guard (skipped outside a git repo)
    before = _snapshot_tree(root, out_rel)

    loggable = False
    logged = False
    fail_reason = ""
    events = []
    tmp_dir = Path(tempfile.mkdtemp(prefix=".call-tmp."))
    tmp_out = tmp_dir / "out.json"
    try:
        loggable = True
        argv_list = engine_argv_prefix() + [
            "run", "--agent", agent, "-m", model,
            "--format", "json", prompt_text]
        cwd = _neutral_cwd(root)
        for f in attachments:
            fp = Path(str(f))
            if not fp.is_absolute():
                fp = Path(root) / fp
            argv_list += ["-f", str(fp)]
        rc = 127
        stderr_text = ""
        try:
            with open(tmp_out, "w", encoding="utf-8") as out_fh:
                rc, stderr_text = _run_engine(argv_list, out_fh, call_env, timeout, cwd=cwd)
        except Exception as e:
            # The toolchain itself failed (missing opencode, unwritable tmp
            # file, undecodable stderr, ...). Report the real cause, not a
            # misleading exit-127 with no reason.
            print(f"call: could not launch opencode ({e!r})", file=sys.stderr)

        # Parse whatever streamed BEFORE checking the exit code: a killed or
        # timed-out call still spent the tokens its partial output accounts
        # for, and the failure row must record them. Parsing only after rc==0
        # (the old order) raised before the events existed, so every failed
        # call logged empty tokens and the cost report under-counted spend.
        events = []
        try:
            with open(tmp_out, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    events.append(ev)
        except Exception:
            events = []

        raw = ""
        if rc != 0:
            try:
                raw = tmp_out.read_text(encoding="utf-8", errors="replace")
            except Exception:
                raw = ""
        cf_reason = _content_filter_reason(events, raw)
        if cf_reason:
            print(f"call: provider content filter refused prompt {prompt} for model {model} - "
                  f"not retrying and not a translation verdict: {cf_reason}", file=sys.stderr)
            fail_reason = "provider content filter: " + cf_reason
            raise SystemExit(CONTENT_FILTER_EXIT)
        inv_n = _invalid_output_retries(events)
        if rc == PROVIDER_INVALID_OUTPUT_EXIT or (rc != 0 and inv_n >= _INVALID_OUTPUT_RETRY_LIMIT):
            msg = ""
            for ev in events:
                err = ev.get("error") if isinstance(ev, dict) else None
                if isinstance(err, dict) and ("invalid-output" in str(err.get("type", "")).lower()
                                              or "ended unexpectedly" in str(err.get("message", "")).lower()):
                    msg = str(err.get("message") or msg)
            print(f"call: the provider repeatedly ended the response unexpectedly for prompt "
                  f"{prompt} for model {model} - not retrying and not a translation verdict: "
                  f"{msg or 'provider.invalid-output'}", file=sys.stderr)
            fail_reason = "provider ended response unexpectedly repeatedly: " + (msg or "provider.invalid-output")
            raise SystemExit(PROVIDER_INVALID_OUTPUT_EXIT)
        if rc != 0:
            if rc != QUOTA_EXIT and _QUOTA_MARK in raw:
                # The engine refused the request outright instead of holding it.
                rc = QUOTA_EXIT
            if rc == QUOTA_EXIT:
                # Exit 75 is a quota stop, never a phase verdict: say so where a
                # log reader (human or supervisor) will see it, and keep the
                # cause visible even when the budget never expired. The RUNLOG
                # err= column says the same thing, so a log scan can tell a
                # quota stop from a genuine failure without reading stderr.
                print(f"call: provider quota exhausted for prompt {prompt} - not a phase "
                      f"failure and no work is lost; resume when the window resets",
                      file=sys.stderr)
            print(f"opencode run failed (exit {rc}) for prompt {prompt} (timeout={timeout})", file=sys.stderr)
            if stderr_text:
                print(stderr_text, end="", file=sys.stderr)
            if raw:
                print(raw, end="", file=sys.stderr)
            # Propagate the timeout (124) / kill (137) exit codes exactly like the shell.
            fail_reason = ("quota refused (provider exhausted)" if rc == QUOTA_EXIT
                           else f"engine exit {rc}")
            raise SystemExit(rc if rc > 0 else 1)

        error_msgs = _jq_errors(events)
        if error_msgs:
            print(f"provider/model error for prompt {prompt}:", file=sys.stderr)
            for m in error_msgs:
                print(m, file=sys.stderr)
            fail_reason = "provider error: " + "; ".join(error_msgs)
            raise SystemExit(1)

        # atomic write: sibling temp file beside the destination, then rename
        tmp_dest = None
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".call-out.", dir=str(out_path.parent))
            os.close(fd)
            tmp_dest = Path(tmp_name)
            with open(tmp_dest, "w", encoding="utf-8") as fh:
                for part in _jq_text_parts(events):
                    fh.write(part + "\n")
            if tmp_dest.stat().st_size == 0:
                print(f"empty output for prompt {prompt} (model returned no text events)", file=sys.stderr)
                try:
                    print(tmp_out.read_text(encoding="utf-8", errors="replace"), end="", file=sys.stderr)
                except Exception:
                    pass
                fail_reason = "empty output"
                raise SystemExit(1)
            # os.replace, not os.rename: on Windows rename refuses an existing
            # destination, so every artefact overwrite failed with WinError 183.
            os.replace(tmp_dest, out_path)
            tmp_dest = None
        except OSError as e:
            # The model call succeeded but the artefact did not land — say so
            # plainly instead of looking like a model failure.
            artefact_exists = out_path.is_file()
            print(f"call: could not write output artefact {out} ({e})", file=sys.stderr)
            if artefact_exists:
                print(f"call: an artefact exists at {out_path} (written by an earlier run or a race)", file=sys.stderr)
            fail_reason = f"write failed: {e}"
            raise SystemExit(1)
        finally:
            if tmp_dest is not None:
                try:
                    tmp_dest.unlink()
                except Exception:
                    pass

        # best-effort tree guard
        after = _snapshot_tree(root, out_rel)
        if before is not None and after is not None and before != after:
            added = [l for l in after if l not in before]
            removed = [l for l in before if l not in after]
            if added or removed:
                print(f"call guard: working tree changed during '{prompt}' (the model may have written or deleted files):", file=sys.stderr)
                for line in added:
                    print(f"  {line}", file=sys.stderr)
                for line in removed:
                    print(f"  (gone) {line}", file=sys.stderr)
            else:
                print(f"call guard: status changed during '{prompt}' but no path was added or removed (an outside edit or commit landed mid-call)", file=sys.stderr)

        # RUNLOG row (the shell records the prompt and the out argument verbatim).
        # Best-effort: a failed append must not turn a successful call into a
        # failure (the artefact is already in place).
        tokens, cost = _jq_totals(events)
        from .runlog import append_row
        details = {
            "run": process_run_id(),
            "purpose": purpose or "call",
            "status": "ok",
            **_jq_token_parts(events),
        }
        try:
            append_row(ctx, model, prompt, out_arg, tokens, cost, details=details)
        except Exception as e:
            print(f"call: RUNLOG row not appended ({e})", file=sys.stderr)
        logged = True
    finally:
        if loggable and not logged:
            # A failed call spent provider time/quota too; record it so the cost
            # report counts attempts, not just successful outputs. Best-effort.
            try:
                from .runlog import append_row
                tokens, cost = _jq_totals(events) if events else ("", "")
                details = {
                    "run": process_run_id(),
                    "purpose": purpose or "call",
                    "status": "failed",
                    "err": fail_reason or "failed",
                    **(_jq_token_parts(events) if events else {}),
                }
                append_row(ctx, model, prompt, out_arg, tokens, cost, details=details)
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
