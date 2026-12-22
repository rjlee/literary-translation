"""Source-language registry and detection.

Two registries, deliberately separate: DETECTION (code -> detection signals,
drives the detector) and PROFILES (code -> profile, drives the pipeline), so a
language can be *detected* before any profile exists and the caller can refuse
honestly instead of mis-labelling it French. The French render of the prompts
is pinned byte-for-byte (sha256), which is the invariant that kept every French
run unaffected by the tokenisation.
"""
import hashlib
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

REPO = pathlib.Path(__file__).resolve().parent.parent
PROMPTS = REPO / "prompts"

from literary_translation.languages import (
    PROFILES, DETECTION, DEFAULT_PROFILE, DEFAULT_CODE,
    get_profile, detect_source_language, detection_display_name,
    recognized_codes, supported_codes,
)
from literary_translation.call import render_prompt

# Pre-token French bytes: the invariant that rendering the French profile
# reproduces the exact prompts that every French run used before the tokens
# existed. Regenerating this pin means accepting a prompt change.
FRENCH_PROMPT_SHA256 = {
    "align.md": "ec82b6848601be1043c09c4207f8194c25c441a7a0da7176cf3f77e3594ce37b",
    "backtranslate.md": "17b5193d07a041a676bbc2e396ae21d2cdd249db803b3813d8084985760464f9",
    "baseline.md": "2ae7f3931481ab246cdd33fd8e20b45caf9468608f47c797fa4a4e80afb6662b",
    "binding.md": "4136036947a0e4b9bfb97b0cea1a846963f3899340f5aef9c4687b509286195a",
    "brief.md": "177e985a4eac6aeac042759fa952ca4ed1bdffada2e5a63080b80d1ef4efaa9e",
    "critique.md": "59f0685fb535bff043bc8bccd5a1f768c776735fa7d9d4350903784187de8e63",
    "crosscheck.md": "e7bf3ccab33f8c26145236b5e5ee92f66be2dfda970fd201d1079d1c32db19bb",
    "digest.md": "fe104370dd945300bb1a3d0921a2aafd411b1fd92f30ba0845e2a58bd3d96331",
    "factqa-answer.md": "7be5c86cf7bc035119daee8abd9579c1af97e13cd523b5cb33a476e2bc640ded",
    "factqa-compare.md": "ef8722484c5de2f9ad1103ec8c2b27de67d88e4f073ed86524e6663dcfce2299",
    "factqa-questions.md": "3e68fcdaab310a013397160b82723275b9f5b629653a48e42982e7dead4e4151",
    "factqa-source-agree.md": "981ec3ea0098469634379a9b907741ff9b9503d207c8614345e285441d8591b6",
    "fix-adequacy.md": "08380237ebb716b13e747607ec132f9f1223a91508bb35147644f3ee8b9f3aa1",
    "fix-gate.md": "4a2b54858b9aa1acc65598b57524eb62fc1413dc94c4e4b666a7aa52fc8f0973",
    "fix-polish.md": "e013b68a94349708df2913ab60f504b0dfdc6e5ae13661b1c7a577c1402e012d",
    "fix-review.md": "e791f6c41ae5c7675e10a799bb3abb2ff1a2349db84180d76c7dd4418ded7aa9",
    "fix-style.md": "f5580173875a9aab11ec364ab535cc212c0ce4c3eef84663b4db78e19f90429f",
    "fix-ucp.md": "7bc2ea9cc749543e9a5205336eef3a346175f9d7f25d7a5f3331fede1bd11f3b",
    "foreword.md": "4f2d009612c3745b467a204fd6e18887975bac2fdd39b03a32c1d0569545b671",
    "glossary.md": "896410a2cf7dbae4e1296663eb0c243edcf0c3deac8d132699b7028a0e93af5f",
    "idiom-audit.md": "565f1e2aa381cd12d9e5165d9d48242f4f66573c42a04554f46b6d97a3237898",
    "idiom-check.md": "8ca4cf18513508023e3181bf6672562c2e19ecf47fff41500ce04f84cff297c0",
    "invent.md": "1857218599168afb32a0308155b229b7ab8cda36906261a2b22e9aee1bbe54dd",
    "judge-core.md": "4d8a1ca18013562a618ec52927eb46215389a131ded6f8045606a66e17c4bfc7",
    "judge-fidelity.md": "4c448fea48852d8f670d1597555aea48eba5091c74a4b3bd8d00a9845afb0bb3",
    "judge-pair.md": "569ec43f1027c2fed5fb15f7a8845dd461c455d126052f305e8bc8a3043e73f9",
    "mutate.md": "1f9ad9f3a6abe69eaa7b492d81d81838daea7d7267f03d34cbbfafb07461b0d9",
    "pass1.md": "eaeaacff716fdb2744612c4c4bf789b03082fb95a2c8b3cb1aaf66886a9a2f5f",
    "passtwo.md": "913213362a56d68108f438145a6bfc649cd2b721e02de06f8330f7bb9fd8cafb",
    "ping.md": "6557fb22a717723ca03ecc3a766bbe2dad124d5e3b6b2ca86aa72c2b641fd0a3",
    "polish-review.md": "2a83e47b50aa85f810a031d8d7a47968639aa7c1c17c194b9017d72c9bdb3bf6",
    "qlist.md": "62647ead031c5190ce237fdf77258ac3fd89ace4c6ed940ba8fccb68d23f92ba",
    "reader-probe.md": "60ed94518fa1c5c782a8b1b4546776bc3253f88b8da2add82278eb039107b55b",
    "reader-questions.md": "a912bfa3dd9def6c991f2fd8b1d134512eac5d3757522e584e933c8b1c2caeb3",
    "ruling-question.md": "88352291002aaa9b6885a16561b0ae5fb9aa4bf837bf986817d55e601bb470a9",
    "shadow.md": "f959a605fd4b9f5c2924037091e3f9b8642a78239468ea45a4f037108d1416d6",
    "terms.md": "0932d3bbb78a0cae64b7d45466d2951af101c95571f695fee482485a30c33951",
    "ucp.md": "db3ebbf06bc808a44feb22e9a0ac8d643aa5be30c7a77fb4c8fdf90426e11184",
    "voice-card.md": "1a773b4d3b9da9328a227375b6d9bac5718599a7771d802aaf89ac62ccd3e14b",
    "voice-diagnose.md": "15401466a6f691ec2fa97960f74e233a49f7c9c9157237ad099e41c7bb9ba5b7",
}

class TestRegistry(unittest.TestCase):
    def test_french_is_the_default_profile(self):
        self.assertEqual(DEFAULT_CODE, "fr")
        self.assertEqual(DEFAULT_PROFILE.source_name, "French")
        self.assertIs(get_profile(None), DEFAULT_PROFILE)

    def test_french_is_the_only_registered_profile(self):
        self.assertEqual(sorted(PROFILES), ["fr"])

    def test_spanish_is_detected_but_unprofiled(self):
        # Detection recognises Spanish even though no profile exists: that is
        # the whole point of keeping the two registries separate.
        self.assertIn("es", recognized_codes())
        self.assertNotIn("es", supported_codes())
        self.assertEqual(detection_display_name("es"), "Spanish")

    def test_recognized_but_unprofiled_raises_with_honest_message(self):
        with self.assertRaises(ValueError) as ctx:
            get_profile("es")
        msg = str(ctx.exception)
        self.assertIn("recognised", msg)
        self.assertIn("no profile", msg)
        self.assertNotIn("unknown", msg.lower())

    def test_unknown_profile_raises(self):
        with self.assertRaises(ValueError):
            get_profile("pt")

    def test_unknown_profile_message_names_escapes(self):
        with self.assertRaises(ValueError) as ctx:
            get_profile("zz")
        self.assertIn("SOURCE_LANG", str(ctx.exception))


class TestRender(unittest.TestCase):
    def test_french_render_is_byte_identical(self):
        # The pin: every French prompt, rendered through the template, must
        # reproduce the exact pre-token bytes. A prompt edit that forgets the
        # pin is caught here.
        for f in sorted(PROMPTS.glob("*.md")):
            rendered = render_prompt(f.read_text(encoding="utf-8"), DEFAULT_PROFILE)
            digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
            self.assertEqual(
                digest, FRENCH_PROMPT_SHA256.get(f.name),
                f"{f.name} renders differently under the French profile",
            )

    def test_every_prompt_file_is_pinned(self):
        # The pin must cover every prompt file, not a subset.
        pinned = set(FRENCH_PROMPT_SHA256)
        actual = {f.name for f in PROMPTS.glob("*.md")}
        self.assertEqual(actual, pinned, "prompt set changed without updating the pin")

    def test_french_render_contains_french(self):
        text = render_prompt("Translate the {{SOURCE_LANG}} text.", DEFAULT_PROFILE)
        self.assertEqual(text, "Translate the French text.")

    def test_french_render_keeps_capitalised_pronoun_pair(self):
        text = render_prompt("3. {{PRONOUN_PAIR_CAP}} and impersonal \"{{IMPERSONAL_MARKER}}\" carry weight", DEFAULT_PROFILE)
        self.assertEqual(text, '3. Tu/vous and impersonal "on" carry weight')

    def test_french_render_keeps_french_restriction_constructions(self):
        text = render_prompt("Walk for {{RESTRICTION_CONSTRUCTIONS}}.", DEFAULT_PROFILE)
        self.assertIn("ne…que", text)
        self.assertNotIn("ni siquiera", text)

    def test_render_is_identity_for_prompts_without_tokens(self):
        self.assertEqual(render_prompt("plain text", DEFAULT_PROFILE), "plain text")

    def test_render_with_none_profile_is_identity(self):
        self.assertEqual(render_prompt("plain text", None), "plain text")


class TestDetector(unittest.TestCase):
    def test_real_french_fixture_sources_detect_french(self):
        # The two tracked French texts are the pipeline's ground truth for the
        # negative control.
        for rel in [
            "tests/fixtures/invented-text/00_source/source.txt",
        ]:
            p = REPO / rel
            if not p.is_file():
                self.skipTest(f"fixture {rel} not present")
            self.assertEqual(detect_source_language(p.read_text(encoding="utf-8")), "fr", rel)

    def test_spanish_passage_is_detected_as_spanish_not_french(self):
        # The Spanish passage must be identified as Spanish (so the caller
        # refuses honestly), not silently mis-labelled French.
        spanish = """En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha
mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga
antigua, rocín flaco y galgo corredor. Una olla de algo más vaca que carnero,
salpicón las más noches, duelos y quebrantos los sábados, lantejas los
viernes, algún palomino de añadidura los domingos, consumían las tres
partes de su hacienda. El resto della concluían sayo de velarte, calzas de
velludo para las fiestas, con sus pantuflos de lo mesmo, y los días de
entresemana se honraba con su vellorí de lo más fino. Tenía en su casa una
ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte,
y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la
podadera. Frisaba la edad de nuestro hidalgo con los cincuenta años."""
        self.assertEqual(detect_source_language(spanish), "es")

    def test_english_text_refuses_instead_of_calling_it_french(self):
        # An English passage must never be accepted as French: its few
        # French-flavoured function words fail the density floor.
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIsNone(detect_source_language(readme))

    def test_short_sample_refuses(self):
        self.assertIsNone(
            detect_source_language("Il est parti. Elle a marché. Il a dit oui.")
        )

    def test_unreadable_text_refuses(self):
        self.assertIsNone(detect_source_language(""))
        self.assertIsNone(detect_source_language(None))

    def test_pure_numbers_refuse(self):
        self.assertIsNone(detect_source_language("1 2 3 4 5 " * 40))

    def test_title_line_is_excluded(self):
        # A leading ALL-CAPS title line (e.g. an English title) must not
        # drag the guess.
        with open("tests/fixtures/invented-text/00_source/source.txt", encoding="utf-8") as fh:
            body = fh.read()
        titled = "THE FAMOUS TITLE\n" + body
        self.assertEqual(detect_source_language(titled), "fr")


class TestProfileChecks(unittest.TestCase):
    """Scores dispatch: the CLI installs the profile once; the checks read it."""

    def setUp(self):
        from literary_translation import checks
        import importlib
        self.checks = checks
        # reset to French before each subcase
        checks.set_profile(None)

    def tearDown(self):
        # never leak a non-French profile into the rest of the suite
        self.checks.set_profile(None)

    def test_french_default_is_pre_profile_behaviour(self):
        scores = self.checks.load_scores()
        self.assertIn("la\\s+", scores.article_name_re().pattern)
        stop = scores._active_stop()
        self.assertIn("les", stop)
        self.assertIn("des", stop)

    def test_french_profile_restores_french_checks(self):
        scores = self.checks.load_scores()
        self.checks.set_profile(DEFAULT_PROFILE)
        self.assertIn("la\\s+", scores.article_name_re().pattern)
        self.assertEqual(scores._active_stop() & {"des", "les"}, {"des", "les"})


if __name__ == "__main__":
    unittest.main()
