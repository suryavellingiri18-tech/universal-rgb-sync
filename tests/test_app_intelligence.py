import unittest
from unittest.mock import patch
from rgb_sync.app_intelligence import (
    ApplicationMonitor,
    LightingProfile,
    get_foreground_process_name,
    resolve_app_profile,
)


class TestAppIntelligence(unittest.TestCase):
    def test_resolve_default_and_custom_profiles(self) -> None:
        dev_profile = resolve_app_profile("Code.exe")
        self.assertIsNotNone(dev_profile)
        assert dev_profile is not None
        self.assertEqual(dev_profile.profile_name, "Development")

        custom_rules = {
            "code.exe": {
                "profile_name": "CustomEditor",
                "primary_rgb": [12, 240, 140],
                "secondary_rgb": [20, 120, 220],
                "brightness": 150,
            }
        }
        overridden = resolve_app_profile("code.exe", custom_rules=custom_rules)
        self.assertEqual(
            overridden,
            LightingProfile(
                profile_name="CustomEditor",
                primary_rgb=(12, 240, 140),
                secondary_rgb=(20, 120, 220),
                brightness=150,
                audio_mode=None,
            ),
        )
        self.assertIsNone(resolve_app_profile("unknown_app.exe", custom_rules=custom_rules))

    def test_application_monitor_tracks_transitions_and_missing_process(self) -> None:
        sequence = iter(["blender.exe", "blender.exe", "", "unknown.exe"])
        monitor = ApplicationMonitor(process_provider=lambda: next(sequence, ""))

        proc1, prof1, changed1 = monitor.poll()
        self.assertEqual(proc1, "blender.exe")
        self.assertTrue(changed1)
        self.assertIsNotNone(prof1)

        _proc2, _prof2, changed2 = monitor.poll()
        self.assertFalse(changed2)

        proc3, prof3, changed3 = monitor.poll()
        self.assertEqual(proc3, "")
        self.assertIsNone(prof3)
        self.assertTrue(changed3)

    def test_foreground_process_name_safe_when_win32_unavailable(self) -> None:
        with patch(
            "rgb_sync.app_intelligence._query_win32_foreground_exe", side_effect=OSError("no win32")
        ):
            self.assertEqual(get_foreground_process_name(), "")


if __name__ == "__main__":
    unittest.main()
