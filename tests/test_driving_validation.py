from pathlib import Path
import unittest
from unittest.mock import patch

from dotkit.canvas_game import browser_path, check_game, is_driving_game


FIXTURE = Path(__file__).parent / "fixtures" / "juego-coches.html"


class DrivingProofTests(unittest.TestCase):
    def test_only_driving_objectives_select_the_probe(self):
        self.assertTrue(is_driving_game("examples/juego-coches.html"))
        self.assertTrue(is_driving_game("index.html", "Create a racing game"))
        self.assertFalse(is_driving_game("index.html", "Crear una web de coches"))
        with patch("dotkit.canvas_game.browser_path", return_value=None):
            self.assertFalse(check_game("<canvas></canvas>")["tested"])

    @unittest.skipUnless(browser_path(), "Requiere Chromium, Chrome o Edge.")
    def test_controls_reset_and_frame_rate_have_observable_effects(self):
        game = FIXTURE.read_text(encoding="utf-8")
        for label, src, ok in (
            ("funcional", game, True),
            ("canvas vacío", "<canvas></canvas>", False),
            ("dirección", game.replace("x -= 100", "x += 100"), False),
            ("reinicio", game.replace('=== "KeyR"', '=== "KeyQ"'), False),
            ("FPS", game.replace("(time - last) / 1000", "1 / 60"), False),
        ):
            with self.subTest(label=label):
                result = check_game(src)
                self.assertEqual(result["ok"], ok, result)
                self.assertTrue(result["tested"], result)

    @unittest.skipUnless(browser_path(), "Requiere Chromium, Chrome o Edge.")
    def test_explicit_control_scheme_and_unverified_criteria(self):
        source = FIXTURE.read_text(encoding="utf-8").replace('"KeyA"', '"UnusedA"').replace('"KeyD"', '"UnusedD"')
        arrow_only = check_game(source, goal="Juego de coches con flechas")
        self.assertTrue(arrow_only["ok"], arrow_only)
        required = check_game(source, goal="Juego con flechas y WASD, tráfico, puntuación y choque")
        self.assertFalse(required["ok"])
        self.assertIn("controles WASD", required["pending"])
        self.assertIn("tráfico en movimiento", required["pending"])
