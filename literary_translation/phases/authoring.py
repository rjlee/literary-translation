"""Authoring phases: digest, brief, foreword, glossary, invent, voice,
voice-diagnose, backtranslate.

Port of the corresponding blocks in bin/pipeline.sh (line ranges in parens):
  digest (1952-1963)  brief (1965-2003)  foreword (2004-2016)
  glossary (2017-2029)  invent (2030-2156)  voice (2157-2177)
  voice-diagnose (2178-2237)  backtranslate (2307-2319)

Kept byte-for-byte where observable: echo messages, stderr streams, exit
codes, file writes, dep_record/require_approved/src_file semantics.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import sys
from pathlib import Path

from .. import approvals, checks, deps, helpers, call
from ._registry import register


# helpers local to this module (mirror the shell's inline redirects) ----------

def _silence_out_rc(sub, argv):
    """`scores.py ... >/dev/null` — stdout silenced, stderr passes through."""
    old = sys.stdout
    sys.stdout = io.StringIO()
    try:
        return checks.run_scores(sub, argv)
    finally:
        sys.stdout = old


def _quiet_rc(sub, argv):
    """`scores.py ... >/dev/null 2>&1` — both streams silenced."""
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        return checks.run_scores(sub, argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err


def _approve_auto(ctx, args):
    """Nested `approve`. The auto-approval is machine-vouching for the artefact;
    a failure must not be misreported as a phase success, so the rc is checked."""
    from . import run_nested
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()
    sys.stderr = io.StringIO()
    try:
        rc = run_nested(ctx, "approve", args)
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    if rc != 0:
        print(f"invent: auto-approval of {args[0]} failed (rc={rc}) - leaving the artefact unapproved", file=sys.stderr)
        raise SystemExit(1)


@register("digest")
def digest(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    # DIGEST_MODEL / CROSSCHECK_MODEL let a run swap the digest models when the
    # default (big-pickle) is in a bad window; the file names are just the two slots.
    model_digest = os.environ.get("DIGEST_MODEL") or ctx.roster.utility
    model_cross = os.environ.get("CROSSCHECK_MODEL") or ctx.roster.alt_model
    call.run(ctx, model_digest, "digest", str(t / "01_digest" / "digest-1.md"), str(src))
    call.run(ctx, model_cross, "crosscheck", str(t / "01_digest" / "digest-2.md"), str(src))
    print(f"digests written to {t}/01_digest/ - drafting the brief, then pausing for review")
    # Draft the brief from both digests, then stop at the checkpoint. The digests
    # and brief stay on disk for the operator to review; approve before running glossary/produce.
    from . import run_nested
    rc = run_nested(ctx, "brief")
    if rc != 0:
        raise SystemExit(rc)
    print(f"review 01_digest/* and 02_brief/brief.md, then: literary-translation {ctx.textslug} approve 02_brief/brief.md")


@register("brief")
def brief(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    # neutral slot names for new runs; the first-runs used the model-family names
    dig_bp = t / "01_digest" / "digest-1.md"
    if not dig_bp.is_file():
        dig_bp = t / "01_digest" / "big-pickle.md"
    dig_ds = t / "01_digest" / "digest-2.md"
    if not dig_ds.is_file():
        dig_ds = t / "01_digest" / "deepseek.md"
    if not dig_bp.is_file():
        print(f"missing {dig_bp} - run digest first")
        raise SystemExit(1)
    if not dig_ds.is_file():
        print(f"missing {dig_ds} - run digest first")
        raise SystemExit(1)
    aud = t / "00_source" / "audience.md"
    brief_path = t / "02_brief" / "brief.md"
    attachments = [str(src), str(dig_bp), str(dig_ds)]
    if aud.is_file():
        attachments.append(str(aud))
    model = os.environ.get("BRIEF_MODEL") or ctx.roster.utility
    call.run(ctx, model, "brief", str(brief_path), *attachments)
    # A brief with no [Rn] bullets is invisible to the coverage machinery: rulings
    # reports an empty gap list and every check passes vacuously. Refuse it here,
    # before a person is asked to approve it. The idiom inventory is checked
    # against both digests, so a source idiom cannot be left undecided.
    brief_check = [str(brief_path)]
    for dig in (dig_bp, dig_ds):
        brief_check += ["--idiom-inventory", str(dig)]
    if checks.run_scores("check-brief", brief_check) != 0:
        print("brief: rejected - the draft needs numbered '- [Rn]' decisions and an INFER column;", file=sys.stderr)
        print(f"brief: the draft is on disk; edit it, then re-run: literary-translation {ctx.textslug} prep", file=sys.stderr)
        print("brief: (do not re-run the brief phase: it would redraft over your edit)", file=sys.stderr)
        raise SystemExit(1)
    if aud.is_file() and checks.run_scores("check-audience", [str(brief_path), str(aud)]) != 0:
        print("brief: rejected - 00_source/audience.md was attached but the draft has no numbered Audience decision;", file=sys.stderr)
        print("brief: add '- [Rn] Audience: <who>; <consequence>' or re-run; the draft is on disk", file=sys.stderr)
        print("brief: (do not re-run the brief phase: it would redraft over your edit)", file=sys.stderr)
        raise SystemExit(1)
    print(f"brief written to {brief_path} - review, then approve")
    # Surface the ambiguity decisions (§7) in plain view: these are the calls the operator
    # may want to push to the review before they are baked into the glossary and gate.
    text = brief_path.read_text(encoding="utf-8")
    if re.search("Ambiguity decisions", text, re.IGNORECASE):
        print("--- ambiguity decisions (brief §7) ---")
        in_section = False
        for line in text.splitlines():
            if re.search("Ambiguity decisions", line):
                in_section = True
            if in_section and re.match(r"^\*\*8\.", line):
                break
            if in_section:
                print(line)
        print("--------------------------------------")


@register("foreword")
def foreword(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md")
    brief = t / "02_brief" / "brief.md"
    with open(brief, encoding="utf-8") as fh:
        if not re.search("context note", fh.read(), re.IGNORECASE):
            print("foreword: the brief carries no context note (§10) - nothing to draft")
            return 0
    # The foreword may only quote the approved polished text (or the published
    # target as a fallback); without one the phase refuses.
    ref = args[0] if args else ""
    if not ref:
        for f in sorted((t / "05_pass2").glob("*-P.md")) if (t / "05_pass2").is_dir() else []:
            if f.is_file() and approvals.is_approved(ctx, str(f.relative_to(t))):
                if ref:
                    print(f"foreword: more than one approved -P text; pass the reference text: literary-translation {ctx.textslug} foreword <path>", file=sys.stderr)
                    raise SystemExit(2)
                ref = str(f)
    # The published target is the fallback for a text with no polished winner
    # (a seeded or republished artefact); it must not outrank the -P being
    # published, which is the text the foreword is being written for.
    target = t / "09_final" / "target.md"
    if not ref and target.is_file():
        ref = str(target)
    if not ref or not Path(ref).is_file():
        print("foreword refused: no published target or approved -P text to quote; approve the polished text first", file=sys.stderr)
        raise SystemExit(2)
    (t / "09_final").mkdir(parents=True, exist_ok=True)
    model = os.environ.get("BRIEF_MODEL") or ctx.roster.utility
    call.run(ctx, model, "foreword", str(t / "09_final" / "foreword.md"), str(src), str(brief), ref)
    rc = checks.run_scores("check-foreword", [str(t / "09_final" / "foreword.md"), ref])
    if rc != 0:
        print("foreword: FAIL - the draft quotes English the translation does not contain; fix the draft and rerun this phase", file=sys.stderr)
        raise SystemExit(2)
    print("translator's foreword drafted in 09_final/foreword.md - review, then approve")


@register("glossary")
def glossary(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md")
    model = ctx.roster.utility
    call.run(ctx, model, "glossary", str(t / "03_glossary" / "candidates.md"), str(src))
    call.run(ctx, model, "binding",
           str(t / "03_glossary" / "binding.md"),
           str(src), str(t / "03_glossary" / "candidates.md"), str(t / "02_brief" / "brief.md"))
    deps.dep_record_required(ctx, "glossary", src, t / "02_brief" / "brief.md")
    print(f"candidates + binding draft in {t}/03_glossary/ - review binding.md, then approve")


@register("invent")
def invent(ctx, args):
    t = ctx.t
    src = ctx.src_file()
    if src is None:
        print(f"no source in {t}/00_source/")
        raise SystemExit(1)
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    out = t / "03_glossary" / "inventions.md"
    cand = t / "03_glossary" / "inventions-candidates.md"
    thresh = os.environ.get("INVENT_MIN_SOUND", "0.55")
    only = args[0] if args else ""
    prompt = ctx.root / "prompts" / "invent.md"
    if only:
        if not out.is_file():
            print(f"invent --only needs an existing table: {out} (run invent first)")
            raise SystemExit(1)
        prompt = t / "03_glossary" / "invent-only.md"
        prompt.write_text(
            (ctx.root / "prompts" / "invent.md").read_text(encoding="utf-8")
            + "\n"
            + f"ONLY THIS ITEM: {only}\n"
            + "Emit candidate rows for that source item only, 5 to 8 rows. Every row must\n"
            + "be a serious attempt at the same sound, not a different joke.\n",
            encoding="utf-8",
        )
    # Nothing to pin means nothing to buy: a text whose glossary marks no item
    # invent (Maupassant) spent eight calls generating a table it then rejected.
    # The skip rule must match scores.py's actual marker (a bold item in a line
    # that says "invent"): a bare "invent" token — including the "do not invent"
    # in a negative tail — is not a mark and must not trigger the draft.
    if not only:
        glos_text = glos.read_text(encoding="utf-8")
        if not helpers.glossary_marks_invent(glos_text):
            # Record the no-op: prep treats a phase as done when its artefact
            # exists, so without this marker it re-ran invent on every invocation
            # and never printed "invent done" (Maupassant's glossary marks nothing
            # invent).
            (t / ".deps").mkdir(parents=True, exist_ok=True)
            (t / ".deps" / "invent-none").write_text("", encoding="utf-8")
            print("invent: no glossary item is marked invent; nothing to pin")
            return 0
    # The marker is only true while it is being written above; once the phase
    # proceeds to draft, a leftover marker (stale glossary, an earlier reset)
    # must not outlive the run.
    (t / ".deps" / "invent-none").unlink(missing_ok=True)
    if not only and out.is_file() and os.environ.get("INVENT_REGEN", "0") != "1":
        hear_dir = t / "03_glossary" / "hear" / "verdicts"
        reuse_argv = [str(out), str(glos), "--brief", str(brief)]
        if hear_dir.is_dir():
            reuse_argv += ["--hear", str(hear_dir)]
        if checks.run_scores("inventions-check", reuse_argv) == 0:
            _approve_auto(ctx, ["03_glossary/inventions.md", "--note", "auto: machine-settled inventions table"])
            print(f"inventions already pinned in {out} (INVENT_REGEN=1 to redraft)")
            return 0
    model = ctx.roster.invent_model or ctx.roster.utility
    # A failed re-draft must not cost the table that is already pinned. Draft into
    # NEW, validate it, and only then replace OUT. The incumbent is copied first so
    # it can still compete with the fresh candidates.
    prev = t / "03_glossary" / "inventions.prev.md"
    new = t / "03_glossary" / "inventions.new.md"
    prev.unlink(missing_ok=True)
    new.unlink(missing_ok=True)
    if not only and out.is_file():
        shutil.copyfile(out, prev)
    n_judges = len(ctx.roster.judges)
    for _try in (1, 2):
        if helpers.model_call(ctx, model, str(prompt), str(cand), str(brief), str(glos)) != 0:
            continue
        # The candidates carry IPA for both sides, so sound is scored rather than
        # taken on trust. Sound is a floor, not the final word: judges then rank the
        # names that clear it by which joke actually lands. A funny winner below the
        # floor is never promoted, so a loud pun cannot outrank a wrong sound.
        funny = t / "03_glossary" / "funny"
        shutil.rmtree(funny, ignore_errors=True)
        (funny / "prompts").mkdir(parents=True, exist_ok=True)
        (funny / "verdicts").mkdir(parents=True, exist_ok=True)
        if os.environ.get("INVENT_FUNNY", "1") == "1" and n_judges >= 1:
            fc_argv = [str(cand), str(funny / "prompts"), "--judges", str(n_judges)]
            if prev.is_file():
                fc_argv += ["--carry", str(prev)]
            if _silence_out_rc("funny-prompts", fc_argv) == 0:
                for pf in sorted((funny / "prompts").glob("*.md")):
                    bn = pf.stem
                    try:
                        idx = int(bn.rsplit("-j", 1)[-1])
                        judge = ctx.roster.judges[idx - 1]
                    except Exception:
                        raise SystemExit(1)
                    helpers.judge_call(ctx, judge, str(pf), str(funny / "verdicts" / f"{bn}.md"), str(brief))
        funny_args = []
        if any(p.is_file() for p in (funny / "verdicts").glob("*.md")):
            funny_args = ["--funny-dir", str(funny / "verdicts")]
        else:
            print("invent: no funny verdicts; keeping an existing pin rather than guessing", file=sys.stderr)
        pick_args = [str(cand), str(glos), str(new), "--threshold", thresh]
        pick_args += funny_args
        if prev.is_file():
            pick_args += ["--carry", str(prev)]
        if only:
            pick_args += ["--only", only, "--merge", str(out)]
        # An existing pin competes with the fresh candidates, so a re-draft cannot
        # drop a name that already won simply by not offering it again.
        if checks.run_scores("pick-inventions", pick_args) != 0:
            continue
        # Blind hearing test first, then the gate that uses it. A homophone is only
        # pinned if readers who see the name alone say the joke phrase; a table with
        # no hearing evidence is refused rather than trusted.
        hear = t / "03_glossary" / "hear"
        shutil.rmtree(hear, ignore_errors=True)
        (hear / "prompts").mkdir(parents=True, exist_ok=True)
        (hear / "verdicts").mkdir(parents=True, exist_ok=True)
        hear_args = []
        if n_judges >= 1:
            _silence_out_rc(
                "hear-prompts", [str(new), str(hear / "prompts"), "--judges", str(n_judges)]
            )
            for pf in sorted((hear / "prompts").glob("*.md")):
                bn = pf.stem
                try:
                    idx = int(bn.rsplit("-j", 1)[-1])
                    judge = ctx.roster.judges[idx - 1]
                except Exception:
                    raise SystemExit(1)
                helpers.judge_call(ctx, judge, str(pf), str(hear / "verdicts" / f"{bn}.md"))
            hmin = 2 if n_judges >= 3 else 1
            hear_args = ["--hear", str(hear / "verdicts"), "--hear-min", str(hmin)]
        if checks.run_scores("inventions-check", [str(new), str(glos), "--brief", str(brief)] + hear_args) == 0:
            os.replace(new, out)
            prev.unlink(missing_ok=True)
            deps.dep_record_required(ctx, "inventions", brief, glos, ctx.root / "prompts" / "invent.md")
            _approve_auto(ctx, ["03_glossary/inventions.md", "--note", f"auto: machine-settled (phonetic threshold {thresh})"])
            print(f"pinned inventions in {out} (machine-settled at threshold {thresh}; INVENT_REGEN=1 to redraft)")
            return 0
    new.unlink(missing_ok=True)
    if out.is_file():
        print(f"invent: no complete candidate set after two attempts; keeping the pinned table in {out} (re-run with another INVENT_MODEL)", file=sys.stderr)
    else:
        print("invent: no complete candidate set after two attempts; re-run with another INVENT_MODEL", file=sys.stderr)
    raise SystemExit(2)


@register("voice")
def voice(ctx, args):
    t = ctx.t
    approvals.require_approved(ctx, "02_brief/brief.md", "03_glossary/binding.md")
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    out = t / "03_glossary" / "voice-card.md"
    model = os.environ.get("VOICE_MODEL") or ctx.roster.utility
    if out.is_file() and os.environ.get("VOICE_REGEN", "0") != "1":
        print(f"voice: card already pinned at {out} (VOICE_REGEN=1 to redraft)")
        return 0
    if helpers.model_call(ctx, model, "voice-card", str(out), str(brief), str(glos)) != 0:
        print("voice: card call failed")
        raise SystemExit(2)
    with open(out, encoding="utf-8") as fh:
        if re.search(r"^VOICE: none$", fh.read(), re.IGNORECASE | re.MULTILINE):
            print("voice: the brief rules nothing about voice; nothing to check")
    # The model reads brief and binding; both are inputs to record, or a binding
    # edit would leave the card stale with nothing to notice.
    deps.dep_record_required(ctx, "voice-card", brief, glos, ctx.root / "prompts" / "voice-card.md")
    print(f"voice card in {out} - review, then approve 03_glossary/voice-card.md")


@register("voice-diagnose")
def voice_diagnose(ctx, args):
    t = ctx.t
    alias = args[0] if args else ""
    if not alias:
        print("voice-diagnose needs an alias")
        raise SystemExit(1)
    card = t / "03_glossary" / "voice-card.md"
    if not card.is_file():
        print(f"missing {card} - run voice first")
        raise SystemExit(1)
    brief = t / "02_brief" / "brief.md"
    glos = t / "03_glossary" / "binding.md"
    # NOTE: the shell checks `dep_stale voice-card "$BRIEF" ...` before $BRIEF is
    # assigned (a latent bug: it crashes with "BRIEF: unbound variable"). This
    # port uses the brief path the shell assigns immediately after, so the phase
    # actually works.
    if deps.dep_stale(ctx, "voice-card", brief, glos, ctx.root / "prompts" / "voice-card.md"):
        print("voice-diagnose: the card predates the current brief - run 'voice' to redraft it", file=sys.stderr)
        raise SystemExit(1)
    approvals.require_approved(ctx, "03_glossary/voice-card.md")
    cand = Path(args[1]) if len(args) >= 2 and args[1] else t / "05_pass2" / f"{alias}.md"
    if not cand.is_file():
        print(f"no candidate at {cand}")
        raise SystemExit(1)
    out = t / "07_fixes" / "_hot" / f"{alias}.voice.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    # Verdicts are cached per judge, so they must be stamped on the card and the
    # candidate. Without this a redrafted card kept judging with the old findings:
    # a regenerated card allowed the source's past frame while the cached V2
    # fault still demanded present tense, and the repair was refused for it.
    vstamp = t / ".deps" / f"voice-{alias}.json"
    if vstamp.is_file():
        rc = _quiet_rc("dep-check", [str(vstamp), str(card), str(cand)])
        if rc != 0:
            print("voice-diagnose: card or candidate changed - discarding stale voice verdicts", file=sys.stderr)
            hot = t / "07_fixes" / "_hot"
            for f in hot.glob(f"{alias}.voice--*.md"):
                f.unlink(missing_ok=True)
            out.unlink(missing_ok=True)
    model = os.environ.get("VOICE_MODEL") or ctx.roster.utility
    if ctx.roster.judges and os.environ.get("VOICE_SINGLE", "0") != "1":
        judges_use = list(ctx.roster.judges)
    else:
        judges_use = [""]
    hot = t / "07_fixes" / "_hot"
    for vj in judges_use:
        if vj:
            m = ctx.roster.engine_model(vj)
            tag = vj
        else:
            m = model
            tag = "single"
        if helpers.model_call(ctx, m, "voice-diagnose", str(hot / f"{alias}.voice--{tag}.md"),
                              str(brief), str(card), str(cand)) != 0:
            print(f"voice-diagnose: {tag} call failed for {alias}")
            raise SystemExit(2)
    rc = checks.run_scores("voice-merge", [str(hot), str(card), str(out), "--alias", alias])
    if rc != 0:
        raise SystemExit(2)
    # Judge agreement is unstable, so add the model-free check on top: if a card
    # form and its plain opposite both appear, the text contradicts itself and no
    # vote can make that false.
    if checks.run_scores("voice-consistency", [str(card), str(cand), str(out), "--append"]) != 0:
        print(f"voice-diagnose: {alias} contradicts itself on a card tag", file=sys.stderr)
    rc = checks.run_scores("voice-check", [str(out), str(cand), str(brief), str(card)])
    if rc == 0:
        text = out.read_text(encoding="utf-8")
        n_blocks = sum(1 for line in text.splitlines() if line.startswith("## V"))
        if n_blocks == 0:
            print(f"{alias}: no voice faults")
        else:
            print(f"{alias}: voice faults in {out}")
            print(f"  blocks: {n_blocks}")
    else:
        print(f"voice-diagnose: merged verdicts unusable for {alias} - the check above says why", file=sys.stderr)
        raise SystemExit(1)
    deps.dep_record_required(ctx, f"voice-{alias}", card, cand)


@register("backtranslate")
def backtranslate(ctx, args):
    t = ctx.t
    tgt = args[0] if args else ""
    if tgt == "pass1":
        f = helpers.pass1_draft(ctx)
        if f is None:
            print("missing pass1 draft (no 04_pass1/draft-*.md found)")
            raise SystemExit(1)
        f = str(f)
    elif "candidate" in tgt:
        f = tgt
    elif "draft-" in tgt:
        f = tgt
    else:
        print("backtranslate needs the target file as 3rd arg (pass1 or a path)")
        raise SystemExit(1)
    if not Path(f).is_file():
        print(f"missing {f}")
        raise SystemExit(1)
    helpers.call_with_fallback(ctx, ctx.roster.factqa_model, "backtranslate",
                               str(t / "06_qa" / "backtranslation.md"), str(f))
    print(f"back-translation in {t}/06_qa/backtranslation.md")
