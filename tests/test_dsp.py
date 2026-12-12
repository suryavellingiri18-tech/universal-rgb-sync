import unittest
import numpy as np
from rgb_sync.dsp import (
    TempoEstimator,
    compute_analogous_pulse,
    compute_duotone_pulse,
    effective_min_glow,
    render_audio_frame,
    scale_rgb,
)


class _DummyBackend:
    def __init__(self, supports_zones: bool = False):
        self.supports_zones = supports_zones
        self.last_color: tuple[int, int, int] | None = None
        self.last_zones: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        self.last_color = (r, g, b)

    def set_zone_colors(
        self,
        primary_rgb: tuple[int, int, int],
        secondary_rgb: tuple[int, int, int],
        force: bool = False,
    ) -> None:
        self.last_zones = (primary_rgb, secondary_rgb)


class TestDSP(unittest.TestCase):
    def test_scale_rgb_clamps_factor(self) -> None:
        self.assertEqual(scale_rgb((200, 100, 50), 0.5), (100, 50, 25))
        self.assertEqual(scale_rgb((200, 100, 50), 2.0), (200, 100, 50))
        self.assertEqual(scale_rgb((200, 100, 50), -0.5), (0, 0, 0))

    def test_effective_min_glow_adapts_to_tempo(self) -> None:
        self.assertAlmostEqual(effective_min_glow(0.35, None), 0.35)
        self.assertLess(effective_min_glow(0.35, 1.0), 0.20)
        self.assertGreater(effective_min_glow(0.35, 0.0), 0.50)

    def test_tempo_estimator_classifies_soothing_and_energetic(self) -> None:
        est = TempoEstimator()
        self.assertEqual(est.mood, "Balanced")

        # Steady, unchanging spectrum -> Soothing
        steady = np.full(64, 50.0, dtype=np.float32)
        for i in range(80):
            est.update(steady, rms=400.0, t_now=i * 0.05)
        self.assertEqual(est.mood, "Soothing")
        self.assertLess(est.score, 0.32)

        est.reset()
        self.assertEqual(est.mood, "Balanced")

        # Sharp alternating transients with high crest -> Energetic
        low_spec = np.full(64, 5.0, dtype=np.float32)
        spike_spec = np.full(64, 200.0, dtype=np.float32)
        for i in range(120):
            is_beat = (i % 4) == 0
            est.update(
                spike_spec if is_beat else low_spec,
                rms=2500.0 if is_beat else 180.0,
                t_now=i * 0.05,
            )
        self.assertEqual(est.mood, "Energetic")
        self.assertGreaterEqual(est.score, 0.62)

    def test_pulse_functions_return_valid_rgb(self) -> None:
        smooth = np.array([0.8, 0.4, 0.2], dtype=np.float32)
        duo = compute_duotone_pulse(
            (255, 0, 0), (0, 0, 255), smooth, 0.35, tempo_score=0.2, now=1.5
        )
        ana = compute_analogous_pulse((0, 255, 128), smooth, 0.35, tempo_score=0.8, now=1.5)
        for rgb in (duo, ana):
            self.assertEqual(len(rgb), 3)
            self.assertTrue(all(0 <= c <= 255 for c in rgb))

    def test_render_audio_frame_routes_zones_vs_single(self) -> None:
        smooth = np.array([0.9, 0.5, 0.3], dtype=np.float32)
        pair = ((255, 100, 0), (0, 180, 255))

        single_kb = _DummyBackend(supports_zones=False)
        render_audio_frame(single_kb, pair, "duotone", smooth, 0.35, 0.5, 1.0)
        self.assertIsNotNone(single_kb.last_color)
        self.assertIsNone(single_kb.last_zones)

        zone_kb = _DummyBackend(supports_zones=True)
        render_audio_frame(zone_kb, pair, "duotone", smooth, 0.35, 0.5, 1.0)
        self.assertIsNotNone(zone_kb.last_zones)
        self.assertIsNone(zone_kb.last_color)


if __name__ == "__main__":
    unittest.main()
