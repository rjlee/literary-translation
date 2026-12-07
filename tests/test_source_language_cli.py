"""End-to-end source-language resolution: flag, .env pin, detection, refusal.

Runs the real CLI through the harness (no network). The harness fixture text
is a short French passage, so the pins are explicit; the detection path uses
a long French source (the tracked v3 fixture) and a Spanish control that is
recognised but refused (no profile exists).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_harness import Harness  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def _hermetic_home(tmp):
    home = tmp / "home-lang"
    agent = home / ".config" / "opencode" / "agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "headless.md").write_text("# headless\n", encoding="utf-8")
    (agent / "headless-strict.md").write_text("# headless-strict\n", encoding="utf-8")
    return home


class TestSourceLanguageCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness()
        cls.sandbox = cls.h.sandbox

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def run_cli(self, *args, env=None):
        return self.h.run(*args, env=env, timeout=300)

    def _slug(self, name, source, env_lines=None):
        text = self.h.text(name)
        (text / "00_source").mkdir(parents=True, exist_ok=True)
        (text / "00_source" / "source.txt").write_text(source, encoding="utf-8")
        if env_lines:
            (text / ".env").write_text(env_lines, encoding="utf-8")
        return text

    def test_flag_pins_french_and_prints_provenance(self):
        self._slug("lang-flag", "Brève phrase française.\n")
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-flag", "check", "--language", "fr",
                         env={"HOME": str(home)})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("source: French (pinned)", r.out)

    def test_env_file_pins_french(self):
        self._slug("lang-env", "Brève phrase française.\n", "SOURCE_LANG=fr\n")
        home = _hermetic_home(self.h.tmp)
        # the shell env carries the harness's default SOURCE_LANG=fr; an
        # explicitly-empty shell value lets the .env win
        r = self.run_cli("lang-env", "check",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("source: French (pinned)", r.out)

    def test_detection_on_long_french_text(self):
        tracked = REPO / "tests" / "fixtures" / "invented-text" / "00_source" / "source.txt"
        if not tracked.is_file():
            self.skipTest("tracked invented French fixture missing")
        self._slug("lang-detect", tracked.read_text(encoding="utf-8"))
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-detect", "check",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("source: French (detected)", r.out)

    def test_short_text_without_pin_refuses_and_names_escapes(self):
        self._slug("lang-refuse", "Brève phrase française.\n")
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-refuse", "check",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("pin it explicitly", r.err + r.out)
        self.assertIn("--language", r.err + r.out)

    def test_spanish_text_is_detected_and_refused_not_mislabelled(self):
        # Spanish is detected, then refused honestly: it is recognised, but no
        # profile exists for it -- never silently called French.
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
        self._slug("lang-spanish", spanish)
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-spanish", "check",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("no profile", r.err + r.out)
        self.assertIn("Spanish", r.err + r.out)
        self.assertNotIn("source: French", r.out)

    def test_invalid_flag_refuses_with_escapes(self):
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("fixture", "check", "--language", "pt",
                         env={"HOME": str(home)})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("recognized", r.err + r.out)

    def test_unprofiled_language_refuses(self):
        # Spanish is recognised but unprofiled: the flag and the .env both refuse.
        self._slug("lang-es-flag", "Brève phrase française.\n")
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-es-flag", "check", "--language", "es",
                         env={"HOME": str(home)})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("no profile", r.err + r.out)

        self._slug("lang-env-es", "Brève phrase française.\n", "SOURCE_LANG=es\n")
        r = self.run_cli("lang-env-es", "check",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("no profile", r.err + r.out)

    def test_health_slug_honours_source_lang_pin(self):
        self._slug("lang-health", "Brève phrase française.\n", "SOURCE_LANG=fr\n")
        home = _hermetic_home(self.h.tmp)
        r = self.run_cli("lang-health", "health",
                         env={"HOME": str(home), "SOURCE_LANG": ""})
        self.assertIn("source: French (pinned)", r.out)


if __name__ == "__main__":
    unittest.main()
