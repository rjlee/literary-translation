"""Source-language registry and detection.

Two registries, deliberately separate on purpose:

* ``DETECTION`` — detection-only signal tables for every language the
  detector can recognise. This drives ``detect_source_language()``. It
  is intentionally independent of ``PROFILES``: a language can be detected
  before any profile exists, and the pipeline must then say exactly that
  ("this is Spanish -- no profile yet") instead of either lying in French
  or mislabeling the text as unclassifiable.
* ``PROFILES`` — the per-source-language knowledge the pipeline actually
  runs with: display name, article-bearing-name pattern (the glossary
  check), stop-word set (ruling-token filtering), pronoun pair and other
  prompt content. Registered languages with no profile are recognized but
  must be refused at resolution.

French is today the only profile: the default for every run, the profile
the byte-for-byte prompt pin is taken against, and the behaviour every
existing text gets when no evidence exists.

Detection is a heuristic, not a guarantee: it returns None when the evidence
is weak or ambiguous rather than guessing. Callers must refuse loudly on
None (or on a detected language with no profile) and ask for an explicit
pin -- the pipeline never silently falls back to French.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DetectionSpec:
    """Detection-only signal table for a language (no profile needed)."""
    code: str
    display_name: str       # used in refusal messages: "Spanish"
    detect_words: dict                          # word -> weight
    detect_marks: tuple = ()                    # (char, weight) pairs, counted per occurrence


@dataclass(frozen=True)
class Profile:
    code: str                # "fr"
    source_name: str         # display name for prompts: "French"
    pronoun_pair: str        # "tu/vous"
    pronoun_pair_cap: str    # "Tu/vous" (sentence-initial; falls back to pronoun_pair)
    article_regex: str       # alternation inside the glossary bold regex
    stop_words: frozenset
    impersonal_marker: str   # used by the brief prompt
    restriction_constructions: str


_FRENCH_STOP = frozenset("alors quand comme dans avec pour par les des une uns est "
                         "sont était être avoir avait elle ils elles nous vous leur leurs "
                         "qui que quoi dont où sur sous entre chez tout tous toute toutes "
                         "plus moins très bien même aussi mais donc car si non oui".split())

_FRENCH_FREQ = {
    "le": 8, "la": 8, "les": 6, "de": 8, "du": 4, "des": 5, "un": 5, "une": 5,
    "et": 7, "en": 5, "à": 5, "au": 4, "aux": 3, "sur": 4, "pour": 4, "avec": 3,
    "ce": 4, "se": 3, "ses": 4, "son": 4, "sa": 4, "que": 5, "qui": 4, "ne": 4,
    "pas": 4, "mais": 3, "sont": 5, "est": 6, "était": 3, "être": 3, "avoir": 4,
    "avait": 3, "ont": 4, "a": 4, "il": 4, "elle": 4, "ils": 3, "elles": 3,
    "nous": 3, "vous": 2, "je": 3, "tu": 2, "moi": 3, "toi": 2, "lui": 3,
    "suis": 1, "ai": 3, "as": 2, "dit": 2, "fait": 2, "bien": 2,
    "plus": 2, "même": 2, "aussi": 2, "tout": 3, "tous": 2, "toute": 2,
    "toutes": 2, "très": 2, "si": 3, "quand": 3, "comme": 3,
    "dont": 3, "ou": 4, "où": 2, "sous": 2, "entre": 2, "chez": 1,
    "donc": 2, "car": 1, "oui": 2, "non": 3, "alors": 3, "encore": 2,
    "peut": 2, "cela": 2, "ça": 2, "mes": 2, "tes": 2, "vos": 2,
    "notre": 2, "votre": 2, "leur": 3, "leurs": 2, "mon": 2, "ton": 2,
    "dans": 4, "par": 3, "sans": 2, "vers": 2,
}

_SPANISH_FREQ = {
    "de": 10, "la": 9, "el": 9, "los": 6, "las": 6, "un": 6, "una": 6,
    "y": 8, "que": 8, "en": 6, "por": 5, "para": 4, "con": 4, "es": 8,
    "son": 6, "está": 4, "están": 3, "han": 3, "del": 5, "al": 5, "su": 4,
    "se": 4, "no": 4, "pero": 4, "como": 3, "más": 4, "esta": 4, "este": 3,
    "estos": 3, "estas": 3, "estoy": 2, "hay": 3, "hace": 2,
    "yo": 3, "tú": 3, "él": 3, "ella": 3, "nosotros": 2, "ellos": 3,
    "ellas": 2, "ahora": 2, "ya": 3, "porque": 3, "cuando": 2, "quien": 2,
    "también": 2, "pues": 2, "muy": 2, "sin": 2, "todo": 2, "todas": 2,
    "todos": 2, "ese": 2, "esos": 2, "esa": 2, "esas": 2, "era": 3,
    "había": 3, "habían": 2, "tiene": 3, "tenía": 2, "vino": 2, "viene": 2,
    "hizo": 2, "fue": 2, "fueron": 2, "sido": 1, "ser": 2,
    "cuál": 2, "cuales": 2, "entre": 3, "sobre": 2, "hacia": 2,
    "sus": 3, "mi": 2, "mis": 2, "tu": 2, "tus": 2,
    "nuestro": 1, "nuestra": 1, "nuestros": 1, "vuestro": 1, "vuestros": 1,
    "lo": 4, "le": 2, "les": 2, "me": 3, "te": 2, "nos": 3, "os": 2,
    "debe": 2, "va": 2, "van": 2, "ven": 2, "veo": 2,
    "aquí": 1, "allí": 1, "allá": 1, "nunca": 2, "siempre": 1, "aún": 1,
    "cada": 1, "cosa": 2, "cosas": 1, "tiempo": 1, "día": 1,
    "donde": 1, "esto": 2, "eso": 2, "hasta": 1, "desde": 1,
    "bajo": 1, "justo": 1, "mismo": 1, "incluso": 1, "antes": 1,
    "después": 1, "durante": 1, "mientras": 1, "aunque": 1, "debido": 1,
    "cuyo": 1, "cuya": 1,
}

_FRENCH_DETECT = DetectionSpec(
    code="fr",
    display_name="French",
    detect_words=dict(_FRENCH_FREQ),
    detect_marks=(),
)
_SPANISH_DETECT = DetectionSpec(
    code="es",
    display_name="Spanish",
    detect_words=dict(_SPANISH_FREQ),
    detect_marks=(("ñ", 6), ("¿", 4), ("¡", 4)),
)

DETECTION = {
    _FRENCH_DETECT.code: _FRENCH_DETECT,
    _SPANISH_DETECT.code: _SPANISH_DETECT,
}

PROFILES: dict[str, Profile] = {}


def _register_profile(p: Profile) -> Profile:
    PROFILES[p.code] = p
    return p


_register_profile(Profile(
    code="fr",
    source_name="French",
    pronoun_pair="tu/vous",
    pronoun_pair_cap="Tu/vous",
    article_regex=r"la\s+|le\s+|les\s+|l['’]",
    stop_words=_FRENCH_STOP,
    impersonal_marker="on",
    restriction_constructions="« ne…que », « seulement », « ne…plus », « pas… avant », « jusqu'à », « même pas », « rien que »",
))

DEFAULT_CODE = "fr"
DEFAULT_PROFILE = PROFILES[DEFAULT_CODE]


def detection_display_name(code: str) -> str:
    """Display name for a recognised language (e.g. 'Spanish'); the code itself if unknown."""
    spec = DETECTION.get(code.strip().lower())
    return spec.display_name if spec else code


def recognized_codes() -> list[str]:
    """Languages the detector can recognise (used for flag validation)."""
    return sorted(DETECTION)


def supported_codes() -> list[str]:
    """Languages with a registered profile (used for the refusal escapes)."""
    return sorted(PROFILES)


def get_profile(code: str | None) -> Profile:
    """Return the registered profile for code; raise ValueError with a clear message.

    Raises a distinct message for a recognized-but-unprofiled language so the
    refusal says exactly what is missing, not "unknown language".
    """
    if not code:
        return DEFAULT_PROFILE
    p = PROFILES.get(code.strip().lower())
    if p is not None:
        return p
    code = code.strip().lower()
    if code in DETECTION:
        recognized = ", ".join(recognized_codes())
        supported = ", ".join(supported_codes())
        raise ValueError(
            f"language '{code}' is recognised ({recognized}) but this pipeline has no profile for it yet (supported: {supported}). "
            "Do not pin it to a supported language to force it through -- that would mis-label the text."
        )
    recognized = ", ".join(recognized_codes())
    raise ValueError(
        f"unknown source language '{code}' (recognised: {recognized}). "
        "Pass --language <code> or pin SOURCE_LANG in the text's .env."
    )


_WORD_RE = re.compile(r"[a-zàâäæçéèêëîïôœùûüÿñü][a-zàâäæçéèêëîïôœùûüÿñ'’\-]*")

# Scoring thresholds. The winning spec must exceed FLOOR on raw score, clear
# a function-word density floor (so a text that only uses French-flavoured
# function words -- or a non-Romance text with few distinctive words -- never
# passes as French), and beat the runner-up by MARGIN. Below MIN_WORDS tokens
# the evidence is weak and we refuse rather than guess.
MIN_WORDS = 80
FLOOR = 30.0
DENSITY_FLOOR = 1.7
MARGIN = 1.35


def detect_source_language(text: str) -> str | None:
    """Guess a recognised source language from text, or None when unsure.

    Returns the code of a DETECTION-recognised language (e.g. "fr", "es"),
    or None if the text is too short, unreadable, or not clearly any
    recognised language. Never raises; callers must refuse loudly on None.
    Note the result may be a language with no profile registered (e.g. "es")
    -- that is a recognized-but-unprofiled language, not a French guess, and
    the caller must say exactly that.
    """
    text = (text or "").strip()
    if not text:
        return None
    # Drop a leading title line and any markdown-ish header so a title in
    # English (e.g. "The Thousand and One Nights") cannot drag the guess.
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if lines and len(lines[0]) < 120 and lines[0] == lines[0].upper():
        lines = lines[1:]
    body = "\n".join(lines)
    if not body.strip():
        return None
    words = _WORD_RE.findall(body.lower())
    if len(words) < MIN_WORDS:
        return None
    scores: dict[str, float] = {}
    for code, spec in DETECTION.items():
        s = 0.0
        for w in words:
            s += spec.detect_words.get(w, 0.0)
        for ch, weight in spec.detect_marks:
            s += weight * body.count(ch)
        scores[code] = s
    best_code, best = max(scores.items(), key=lambda kv: kv[1])
    if best < FLOOR or best / len(words) < DENSITY_FLOOR:
        return None
    if len(scores) > 1:
        second = max(v for k, v in scores.items() if k != best_code)
        if best < second * MARGIN:
            return None
    return best_code


def language_line(ctx) -> str:
    """One-line provenance line, e.g. 'source: French (pinned)'.

    Returns "" when there is nothing to say (no source in play, nothing to
    report).
    """
    if ctx is None or getattr(ctx, "profile", None) is None:
        return ""
    prov = getattr(ctx, "source_lang_provenance", "default")
    if prov == "default":
        return ""
    # An explicit pin is flag or env file; both mean the operator chose it.
    display = "pinned" if prov in ("flag", "env") else prov
    name = ctx.profile.source_name
    return f"source: {name} ({display})"
