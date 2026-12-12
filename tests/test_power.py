from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from rgb_sync.config import ConfigManager
from rgb_sync.power import evaluate_sleep_reason, format_status_text, get_effective_brightness


class TestPowerRules(unittest.TestCase):
    def _make_cfg(self, overrides: dict | None = None) -> ConfigManager:
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp.close()
        path = Path(tmp.name)
        path.unlink()
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        cfg = ConfigManager(path)
        if overrides:
            cfg.update_many(overrides)
        return cfg

    def test_effective_brightness_auto_and_fixed(self) -> None:
        cfg = self._make_cfg({"auto_battery_dim": True, "hardware_brightness": 190})
        self.assertEqual(get_effective_brightness(cfg, on_ac=True), 255)
        self.assertEqual(get_effective_brightness(cfg, on_ac=False), 128)

        cfg.set("auto_battery_dim", False)
        self.assertEqual(get_effective_brightness(cfg, on_ac=True), 190)
        self.assertEqual(get_effective_brightness(cfg, on_ac=False), 190)

    def test_low_battery_triggers_sleep_immediately(self) -> None:
        outcome = evaluate_sleep_reason(
            on_ac=False, bat_pct=15, in_audio=True, idle_lim=120, low_bat=20
        )
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome[0], "low_battery")
        self.assertIn("Battery low", outcome[1])

    @patch("rgb_sync.power.get_idle_seconds", return_value=180.0)
    def test_ac_idle_respects_active_media(self, _mock_idle) -> None:
        self.assertIsNone(
            evaluate_sleep_reason(on_ac=True, bat_pct=100, in_audio=True, idle_lim=120, low_bat=20)
        )
        outcome = evaluate_sleep_reason(
            on_ac=True, bat_pct=100, in_audio=False, idle_lim=120, low_bat=20
        )
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome[0], "ac_idle")
        self.assertIn("AC idle", outcome[1])

    @patch("rgb_sync.power.get_idle_seconds", return_value=180.0)
    def test_battery_idle_turns_off_even_with_media(self, _mock_idle) -> None:
        outcome = evaluate_sleep_reason(
            on_ac=False, bat_pct=80, in_audio=True, idle_lim=120, low_bat=20
        )
        self.assertIsNotNone(outcome)
        assert outcome is not None
        self.assertEqual(outcome[0], "bat_idle")
        self.assertIn("Battery idle", outcome[1])

    def test_format_status_text_modes(self) -> None:
        custom = format_status_text(
            "custom", (10, 20, 255), "duotone", False, True, "Balanced", True, 100, 255, "clevo"
        )
        self.assertEqual(custom, "Custom #0A14FF | AC 100% [clevo]")

        mood = format_status_text(
            "wallpaper", (0, 0, 0), "duotone", True, True, "Energetic", False, 72, 128, "lenovo"
        )
        self.assertEqual(mood, "Duotone (Energetic) | Bat 72% (50%) [lenovo]")


if __name__ == "__main__":
    unittest.main()
