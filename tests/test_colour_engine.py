import unittest
from rgb_sync.colour_engine import (
    ColourTransitionEngine,
    apply_contrast_guard,
    interpolate_hsv_shortest,
)


class _Clock:
    def __init__(self, start: float = 10.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def tick(self, dt: float) -> None:
        self.t += dt


class TestColourEngine(unittest.TestCase):
    def test_shortest_path_hue_wraparound(self) -> None:
        # Near-red hue (250, 10, 20) to magenta/violet-red (245, 10, 80) crosses hue 0/1 boundary.
        mid = interpolate_hsv_shortest((250, 10, 30), (240, 10, 90), 0.5)
        self.assertEqual(len(mid), 3)
        self.assertTrue(all(0 <= c <= 255 for c in mid))
        self.assertGreater(mid[0], mid[1])

    def test_contrast_guard_clamps_glare_and_separates_zones(self) -> None:
        p, s = apply_contrast_guard((255, 255, 255), (252, 250, 248), brightness=255)
        self.assertLess(max(p), 255)
        self.assertNotEqual(p, s)

    def test_contrast_guard_adapts_to_brightness(self) -> None:
        high_p, _ = apply_contrast_guard((220, 60, 40), (40, 120, 220), brightness=255)
        low_p, _ = apply_contrast_guard((220, 60, 40), (40, 120, 220), brightness=40)
        self.assertGreater(max(high_p), max(low_p))
        self.assertGreater(low_p[0], low_p[2])

    def test_transition_engine_progress_and_replacement(self) -> None:
        clk = _Clock(0.0)
        eng = ColourTransitionEngine(initial_pair=((200, 20, 20), (180, 20, 20)))
        eng.start_transition(
            "wallpaper_changed", (20, 20, 220), (20, 180, 220), now=clk(), duration_override=2.0
        )

        clk.tick(1.0)
        mid_p, _ = eng.update(clk())
        self.assertGreater(mid_p[2], 20)
        self.assertLess(mid_p[2], 220)

        # Interrupt mid-transition with a new event and verify it supersedes cleanly.
        eng.start_transition(
            "music_changed", (20, 220, 80), (10, 140, 50), now=clk(), duration_override=1.0
        )
        clk.tick(1.0)
        end_p, end_s = eng.update(clk())
        self.assertEqual(end_p, (20, 220, 80))
        self.assertEqual(end_s, (10, 140, 50))
        self.assertFalse(eng.is_transitioning)


if __name__ == "__main__":
    unittest.main()
