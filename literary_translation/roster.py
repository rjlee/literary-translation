"""Model-role resolution and validation.

Port of the resolver in ``bin/pipeline.sh``: one resolution table, built
once, so the artefacts and the config cannot drift.

Models are assigned to roles as plain lists of model ids; nothing has to be
named.

LT_SINGLE=1 waives the panel-independence guards (producer-vs-judge,
judges-distinct, producer-family-vs-judges, shadow/fact-QA independence) for a
run whose panel is one model for every role — a single voice. It is an explicit
per-run opt-in, never a default: the waived lines are printed as banners, every
artefact carries the single-mode mark (`single_mode=1` in the dep stamps and the
RUNLOG column), and publish is refused downstream. Every other guard (missing
roles, malformed entries, unknown keys) still fires. The artefact identity of a model is derived from its id (the last path
segment, sanitized to [A-Za-z0-9_]; the full id if two ids collide), or you can
give a short name with "name:model". Names become file names, so they must
match [A-Za-z0-9_]+ and be unique across roles; a bare id is sanitized and
de-duplicated automatically. There is no alias table: a bare word with no "/"
in it is refused, because the old table mapped fable->grok-4.5, mimo->glm,
gem->Qwen and qwen->a local model, so a roster could read as one panel and bill
another.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field

DEFAULT_PRODUCERS = "opencode-go/deepseek-v4.1-flash"
DEFAULT_JUDGES = "opencode-go/glm-5.3-flash opencode-go/qwen3.8-flash opencode-go/grok-4.7"
DEFAULT_CRITICS = "opencode-go/grok-4.7"
DEFAULT_UTILITY = "opencode-go/deepseek-v4.1-flash"

# Reasoning-off models burn their thinking budget on long prompts (the call wrapper applies
# an overlay to switch it off). The list lives in call.py's fallback; repeat it
# here so the pipeline's own timeout policy (judge calls, health probes) can
# see it - it never did, so every thinking-model branch was dead code.
LT_REASONING_OFF_DEFAULT = (
    "commandcode/z-ai/glm-5.3-flash commandcode/Qwen/Qwen3.8-Flash "
    "commandcode/xai/grok-4.7 opencode-go/glm-5.3-flash opencode-go/grok-4.7 "
    "opencode-go/qwen3.8-flash"
)

# -- single-mode profile (LT_SINGLE_PROFILE) ---------------------------------
#
# Lean is the default for a single-model plumbing run. It permits only the
# savings that cannot change the translation (the reference-only -Z baseline is
# not generated or judged, incomplete outputs are re-asked only for the missing
# IDs, the second fact-QA comparison asks only about the DIFF lines). The knobs
# below can weaken a check, so lean refuses them; full is today's pipeline.
SINGLE_PROFILES = ("full", "lean")
DEFAULT_SINGLE_PROFILE = "lean"
# medium is the measured-safe floor: direct-POST on the QA prompt shape, medium
# reproduced every approved verdict on the measured run (the same SAME/DIFF
# split the high-effort pass gave), while none/minimal/low missed a real
# stone-colour drift (CHANGELOG, 2026-12-07). A medium pin can still
# die loudly through the opencode wrapper on the gate shape (output cap at the
# reduced QA budget), but a failed call is not a silent lighter-effort verdict.
LEAN_QA_LEVELS = ("medium", "high", "xhigh", "max")
LEAN_MUTANTS_MIN = 4
RANK_MAX_CALLS_DEFAULT = 400
LEAN_RANK_CALLS_MIN = RANK_MAX_CALLS_DEFAULT


def _refuse_lean_saving(detail):
    print(f"model assignment: LT_SINGLE_PROFILE=lean refuses {detail}", file=sys.stderr)
    print("model assignment: lean allows only savings that cannot change the translation; "
          "use a full-strength value or LT_SINGLE_PROFILE=full", file=sys.stderr)
    raise SystemExit(2)


def validate_lean_env(env):
    """Refuse the opt-in savings that can weaken quality under a lean profile.

    The four knobs are the only implemented savings that change the evidence
    (not just duplicate work): a QA pin below medium drops a measured verdict,
    fewer planted faults weaken calibration, a smaller rank budget can stop the
    decision loop early, and REPAIR_CONTESTED=0 skips a repair pass.
    """
    effort = (env.get("LT_QA_REASONING_EFFORT") or "").strip().lower()
    if effort and effort not in LEAN_QA_LEVELS:
        _refuse_lean_saving(
            f"LT_QA_REASONING_EFFORT={effort!r} (lean permits medium/high/xhigh/max)")
    raw = (env.get("MUTANTS_MAX") or "").strip()
    if raw:
        try:
            mutants = int(raw)
        except ValueError:
            _refuse_lean_saving(
                f"MUTANTS_MAX={raw!r} (lean needs an integer >= {LEAN_MUTANTS_MIN})")
        if mutants < LEAN_MUTANTS_MIN:
            _refuse_lean_saving(
                f"MUTANTS_MAX={mutants} (lean needs at least {LEAN_MUTANTS_MIN} planted faults)")
    if "RANK_MAX_CALLS" in env:
        raw = (env.get("RANK_MAX_CALLS") or "").strip()
        try:
            calls = int(raw)
        except ValueError:
            _refuse_lean_saving(
                f"RANK_MAX_CALLS={raw!r} (lean needs an integer >= {LEAN_RANK_CALLS_MIN})")
        if calls < LEAN_RANK_CALLS_MIN:
            _refuse_lean_saving(
                f"RANK_MAX_CALLS={calls} (lean needs at least {LEAN_RANK_CALLS_MIN} calls)")
    repair = env.get("REPAIR_CONTESTED")
    if repair is not None and repair != "1":
        _refuse_lean_saving(
            f"REPAIR_CONTESTED={repair!r} (lean needs the contested-repair pass; only 1 is allowed)")


def _sanitize_model(model_id: str) -> str:
    """File-name-safe token from a model id (the last path segment)."""
    seg = model_id.rsplit("/", 1)[-1]
    s = re.sub(r"[^a-z0-9]", "_", seg.lower()).rstrip("_")
    return s or "model"


def _sanitize_full(model_id: str) -> str:
    s = re.sub(r"[^a-z0-9]", "_", model_id.lower()).strip("_")
    return s or "model"


def _model_family(model_id: str) -> str:
    seg = model_id.rsplit("/", 1)[-1]
    return re.sub(r"^([a-z]+).*", r"\1", seg.lower())


@dataclass
class Roster:
    producers: list[str] = field(default_factory=list)
    judges: list[str] = field(default_factory=list)
    critics: list[str] = field(default_factory=list)
    utility: str = DEFAULT_UTILITY
    model_by_name: dict = field(default_factory=dict)
    producers_spec: str = ""
    judges_spec: str = ""
    critics_spec: str = ""

    # resolved slots
    critic: str = ""
    critic2: str = ""
    shadow_model: str = ""
    shadow_explicit: str = ""
    factqa_model: str = ""
    factqa_explicit: str = ""
    factqa_q_model: str = ""
    factqa_agree_model: str = ""
    factqa_agree_explicit: str = ""
    alt_model: str = ""
    probe_model: str = ""
    judge_fallback: str = ""
    read_qm: str = ""
    read_probe: str = ""
    idiom_model: str = ""
    invent_model: str = ""
    lt_reasoning_off: str = ""
    lt_timeout: str = ""
    critique_runs: int = 1
    single_mode: bool = False
    single_profile: str = "full"

    def engine_model(self, name: str) -> str:
        if name in self.model_by_name:
            return self.model_by_name[name]
        print(f"unknown engine {name}", file=sys.stderr)
        raise SystemExit(1)

    def producer_models(self):
        return [self.engine_model(a) for a in self.producers]

    def judge_models(self):
        return [self.engine_model(b) for b in self.judges]

    def family_conflicts(self, model: str):
        sf = _model_family(model)
        for a in self.producers:
            pm = self.engine_model(a)
            if _model_family(pm) == sf:
                return f"{a} ({pm})"
        return None

    def panel_conflicts(self, model: str):
        sf = _model_family(model)
        for b in self.judges:
            bm = self.engine_model(b)
            if _model_family(bm) == sf:
                return f"{b} ({bm})"
        return None


def single_mode_banner(roster) -> str:
    """One-line loud banner for single-model mode; empty string when not in single-model mode."""
    if not getattr(roster, "single_mode", False):
        return ""
    if getattr(roster, "single_profile", "full") == "lean":
        return ("[SINGLE MODE - LT_SINGLE=1 profile=lean: one voice; neutral savings only; "
                "not a certification; publish is refused]")
    return "[SINGLE MODE - LT_SINGLE=1: one voice; not a certification; publish is refused]"


def apply_profile_env(roster) -> None:
    """Apply the whole-run environment contract for the selected profile.

    Lean skips the reference-only -Z baseline in every phase, not just rank;
    full leaves the environment untouched (rank still sets the skip for its own
    loop, as it always has). Called once by the CLI after roster resolution, so
    a standalone phase sees the same contract as the `run` chain.
    """
    if getattr(roster, "single_profile", "full") == "lean":
        os.environ["SKIP_BASELINES"] = "1"


def resolve_roster(env=None) -> Roster:
    """Resolve the full roster from the process environment (or an override dict)."""
    if env is None:
        env = os.environ

    single_mode = (env.get("LT_SINGLE") or "").strip().lower() in ("1", "true", "yes", "on")

    raw_profile = (env.get("LT_SINGLE_PROFILE") or "").strip().lower()
    if raw_profile and raw_profile not in SINGLE_PROFILES:
        print(f"model assignment: LT_SINGLE_PROFILE must be one of "
              f"{', '.join(SINGLE_PROFILES)} (got {raw_profile!r})", file=sys.stderr)
        raise SystemExit(2)
    if raw_profile == "lean" and not single_mode:
        print("model assignment: LT_SINGLE_PROFILE=lean requires LT_SINGLE=1", file=sys.stderr)
        print("model assignment: lean is a single-model plumbing profile; "
              "use LT_SINGLE_PROFILE=full or set LT_SINGLE=1", file=sys.stderr)
        raise SystemExit(2)
    single_profile = raw_profile or (DEFAULT_SINGLE_PROFILE if single_mode else "full")
    if single_profile == "lean":
        validate_lean_env(env)

    def waive_or_refuse(msg):
        """Independence guard: refuse by default; in single-model mode, waive (loudly)."""
        if single_mode:
            print(f"model assignment: [SINGLE MODE] waived: {msg}", file=sys.stderr)
            return
        print(f"model assignment: {msg}", file=sys.stderr)
        raise SystemExit(1)

    def get(key, default=""):
        v = env.get(key)
        if v is None or v == "":
            return default
        return v

    producers_spec = get("PRODUCERS_OVERRIDE") or get("PRODUCERS") or DEFAULT_PRODUCERS
    if get("PRODUCERS_OVERRIDE") and get("PRODUCERS"):
        print("model assignment: both PRODUCERS and PRODUCERS_OVERRIDE are set; the override (PRODUCERS_OVERRIDE) wins", file=sys.stderr)
    judges_spec = get("JUDGES") or DEFAULT_JUDGES
    critics_spec = get("CRITICS") or DEFAULT_CRITICS
    utility = get("UTILITY") or DEFAULT_UTILITY
    lt_reasoning_off = get("LT_REASONING_OFF") or LT_REASONING_OFF_DEFAULT

    r = Roster()
    r.producers_spec = producers_spec
    r.judges_spec = judges_spec
    r.critics_spec = critics_spec
    r.utility = utility
    r.lt_reasoning_off = lt_reasoning_off

    model_by_name: dict[str, str] = {}
    role_names = {}

    def register(name, model, full=None):
        if not model:
            print(f"model assignment: empty model for '{name}'", file=sys.stderr)
            raise SystemExit(1)
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            print(f"model assignment: name '{name}' must match [A-Za-z0-9_]+ (it becomes a file name)", file=sys.stderr)
            raise SystemExit(1)
        base = name
        if name in model_by_name and model_by_name[name] != model and full:
            name = _sanitize_full(full)
        k = 1
        while name in model_by_name and model_by_name[name] != model:
            name = f"{base}_{k}"
            k += 1
        model_by_name[name] = model
        return name

    def parse_role(spec):
        names = []
        for e in spec.split():
            if "=" in e:
                n, m = e.split("=", 1)
            elif ":" in e:
                n, m = e.split(":", 1)
            else:
                n = _sanitize_model(e)
                m = e
            if "/" not in m:
                print(f"role entry '{e}' is not a model id: use provider/family/model, or label=provider/family/model", file=sys.stderr)
                raise SystemExit(2)
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", n):
                print(f"role label '{n}' in '{e}' must be letters, digits, dot, dash or underscore", file=sys.stderr)
                raise SystemExit(2)
            n = register(n, m, e)
            names.append(n)
        return names

    r.producers = parse_role(producers_spec)
    r.judges = parse_role(judges_spec)
    r.critics = parse_role(critics_spec)
    r.model_by_name = model_by_name

    # validate: producer vs judge same model
    for a in r.producers:
        am = r.engine_model(a)
        for b in r.judges:
            bm = r.engine_model(b)
            if am == bm:
                waive_or_refuse(f"producer '{a}' and judge '{b}' are the same model ({am})")

    # one model, one vote
    seen = {}
    for b in r.judges:
        bm = r.engine_model(b)
        if bm in seen:
            waive_or_refuse(f"judges '{seen[bm]}' and '{b}' are the same model ({bm}); the panel needs distinct models")
        seen[bm] = b

    raw_runs = (get("CRITIC_RUNS") or "").strip()
    try:
        runs = int(raw_runs) if raw_runs else 1
    except ValueError:
        runs = None
    if runs is None or runs < 0:
        print(f"CRITIC_RUNS must be a whole number >= 0 (got '{raw_runs}'; 0 runs no "
              "primary critic and lets CRITIC2 answer alone)", file=sys.stderr)
        raise SystemExit(2)
    r.critique_runs = runs

    # non-primary slots
    r.alt_model = utility
    r.probe_model = get("PROBE_MODEL") or utility
    if len(r.judges) >= 2:
        r.alt_model = r.engine_model(r.judges[1])
    elif len(r.judges) >= 1:
        r.alt_model = r.engine_model(r.judges[0])
    if not get("PROBE_MODEL") and len(r.judges) >= 1:
        r.probe_model = r.engine_model(r.judges[0])

    r.factqa_explicit = get("FACTQA_MODEL")
    r.factqa_model = r.factqa_explicit or r.probe_model
    r.factqa_q_model = get("FACTQA_Q_MODEL") or r.factqa_model

    r.shadow_explicit = get("SHADOW_MODEL")
    # A shadow is an independent read: it must never default to one of the
    # panel's own voices (an unset SHADOW_MODEL used to silently resolve to a
    # judge model, duplicating a panel vote). Keep it empty when unset and let
    # the shadow phase refuse it explicitly; publish and health degrade
    # gracefully on an empty shadow model.
    r.shadow_model = r.shadow_explicit

    r.read_qm = get("READ_QM") or r.alt_model
    r.read_probe = get("READ_PROBE") or r.probe_model
    r.idiom_model = get("IDIOM_MODEL")
    r.invent_model = get("INVENT_MODEL")

    # Question-drafting models must not share a producer's family either (same
    # independence rule as the answerer model, below): the question set is what
    # the regression judges, so a producer-family draft would let the producer
    # answer its own questions.
    for slot, expr in (("FACTQA_Q_MODEL", r.factqa_q_model), ("READ_QM", r.read_qm)):
        if not expr:
            waive_or_refuse(f"{slot} is empty")
            continue
        if (c := r.family_conflicts(expr)):
            waive_or_refuse(f"{slot} '{expr}' is the same family as producer {c}; the question set must be drafted by an independent model")

    # judges must not share producer family
    for b in r.judges:
        bm = r.engine_model(b)
        if (c := r.family_conflicts(bm)):
            waive_or_refuse(f"judge '{b}' ({bm}) is the same family as producer {c}; judges must not share a producer's family")

    # Optional fallback judge for a provider content-filter refusal. It is
    # deliberately not added to r.judges: the panel stays the configured
    # three voices; only a refused call is answered in its place, and the
    # verdict file records the substitution. It must be a distinct,
    # independent model so a fallback cannot duplicate a panel vote.
    r.judge_fallback = get("JUDGE_FALLBACK_MODEL")
    if r.judge_fallback:
        fb = r.judge_fallback
        if "/" not in fb or re.search(r"\s", fb):
            print(f"model assignment: JUDGE_FALLBACK_MODEL '{fb}' is not a model id: use provider/family/model", file=sys.stderr)
            raise SystemExit(2)
        for b in r.judges:
            bm = r.engine_model(b)
            if fb == bm:
                waive_or_refuse(f"JUDGE_FALLBACK_MODEL '{fb}' is the same model as judge '{b}'; the fallback must be independent")
            if _model_family(fb) == _model_family(bm):
                waive_or_refuse(f"JUDGE_FALLBACK_MODEL '{fb}' is the same family as judge '{b}' ({bm}); the fallback must be independent")
        if (c := r.family_conflicts(fb)):
            waive_or_refuse(f"JUDGE_FALLBACK_MODEL '{fb}' is the same family as producer {c}; the fallback judge must be independent")

    # explicit shadow/factqa validation
    if r.shadow_explicit:
        if (c := r.family_conflicts(r.shadow_model)):
            waive_or_refuse(f"shadow '{r.shadow_model}' is the same family as producer {c}; the shadow must not share a producer's family")
        if (c := r.panel_conflicts(r.shadow_model)):
            waive_or_refuse(f"shadow '{r.shadow_model}' is the same family as judge {c}; the shadow must be an independent read, not a duplicate of the panel")

    if r.factqa_explicit:
        if (c := r.family_conflicts(r.factqa_model)):
            waive_or_refuse(f"FACTQA_MODEL '{r.factqa_model}' is the same family as producer {c}; fact-QA must not share a producer's family")

    # critic slots
    if not get("CRITIC"):
        if r.critics:
            r.critic = r.engine_model(r.critics[0])
        else:
            r.critic = utility
    else:
        r.critic = get("CRITIC")
    if not get("CRITIC2") and len(r.critics) >= 2:
        r.critic2 = r.engine_model(r.critics[1])
    else:
        r.critic2 = get("CRITIC2")

    # The fallback judge is a substitute evidence voice: keep it outside the
    # shadow/critic roles too so using it cannot blur those independence reads.
    if r.judge_fallback:
        fb = r.judge_fallback
        for label, other in (("shadow", r.shadow_model), ("critic", r.critic),
                             ("critic2", r.critic2)):
            if not other:
                continue
            if fb == other or _model_family(fb) == _model_family(other):
                waive_or_refuse(f"JUDGE_FALLBACK_MODEL '{fb}' is the same model/family as {label} ({other}); the fallback judge must be independent")

    # factqa-agree model: must not be the model that authored either source-answer run
    r.factqa_agree_explicit = get("FACTQA_AGREE_MODEL")
    if not r.factqa_agree_explicit:
        agree = ""
        for j in r.judges:
            jm = r.engine_model(j)
            if jm != r.factqa_model and jm != r.alt_model:
                agree = jm
                break
        r.factqa_agree_model = agree or (r.critic or utility)
    else:
        r.factqa_agree_model = r.factqa_agree_explicit

    if r.factqa_agree_explicit:
        if (c := r.family_conflicts(r.factqa_agree_model)):
            waive_or_refuse(f"FACTQA_AGREE_MODEL '{r.factqa_agree_model}' is the same family as producer {c}; the source-agreement check must be independent")

    r.single_mode = single_mode
    r.single_profile = single_profile
    return r


def validate_roster_slots(r: Roster) -> None:
    """Additional validation called after phases that read these slots (no-op)."""
    return None
