"""Shared loader for scores.py and the prompts."""
import importlib.util
import pathlib
import sys

TESTS_DIR = pathlib.Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
SCORES = REPO / "literary_translation" / "scores.py"
PROMPTS = REPO / "prompts"


def load_scores():
    spec = importlib.util.spec_from_file_location("scores", SCORES)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["scores"] = mod
    spec.loader.exec_module(mod)
    return mod


scores = load_scores()


def read_prompt(name):
    """Read a prompt file and render it with the French default profile.

    Assertions on prompt text should evaluate what the operator sees, which is
    the rendered prompt — the raw template file contains {{SOURCE_LANG}} tokens
    by design.
    """
    sys.path.insert(0, str(REPO))
    from literary_translation.call import render_prompt
    from literary_translation.languages import DEFAULT_PROFILE
    return render_prompt((PROMPTS / f"{name}.md" if not name.endswith(".md") else PROMPTS / name).read_text(encoding="utf-8"), DEFAULT_PROFILE)
