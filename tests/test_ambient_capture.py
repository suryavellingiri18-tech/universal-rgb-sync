import unittest
from PIL import Image
from rgb_sync.ambient_capture import (
    AmbientCaptureConfig,
    AmbientCaptureEngine,
    AmbientGateState,
)


def _split_frame(left_rgb: tuple[int, int, int], right_rgb: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGB", (64, 36), left_rgb)
    for x in range(32, 64):
        for y in range(36):
            img.putpixel((x, y), right_rgb)
    return img


class TestAmbientCapture(unittest.TestCase):
    def test_disabled_by_default_and_gated_by_source(self) -> None:
        calls = 0

        def provider() -> Image.Image:
            nonlocal calls
            calls += 1
            return _split_frame((240, 30, 30), (20, 140, 245))

        engine = AmbientCaptureEngine(frame_provider=provider)
        self.assertFalse(engine.config.enabled)
        self.assertIsNone(engine.poll(1.0, AmbientGateState(color_source="ambient")))
        self.assertEqual(calls, 0)

        enabled_cfg = AmbientCaptureConfig(enabled=True, poll_interval_s=0.15)
        engine.configure(enabled_cfg)
        self.assertIsNone(engine.poll(1.0, AmbientGateState(color_source="wallpaper")))
        self.assertEqual(calls, 0)

        pair = engine.poll(2.0, AmbientGateState(color_source="ambient"))
        self.assertIsNotNone(pair)
        self.assertEqual(calls, 1)

    def test_duplicate_suppression_interval_and_timer_reset_after_pause(self) -> None:
        frames = iter(
            [
                _split_frame((240, 30, 30), (20, 140, 245)),
                _split_frame((240, 30, 30), (20, 140, 245)),
                _split_frame((20, 220, 110), (235, 180, 25)),
            ]
        )
        engine = AmbientCaptureEngine(
            frame_provider=lambda: next(frames, None),
            config=AmbientCaptureConfig(enabled=True, poll_interval_s=0.15),
        )
        active_ambient = AmbientGateState(color_source="ambient")

        first = engine.poll(0.0, active_ambient)
        self.assertIsNotNone(first)
        # Too soon (< 0.15s) -> skipped without consuming second frame.
        self.assertIsNone(engine.poll(0.05, active_ambient))
        # At 0.20s with identical frame -> duplicate suppressed.
        self.assertIsNone(engine.poll(0.20, active_ambient))

        # Sleep/inactive gap resets timer; resuming at 10.0s captures the next frame cleanly.
        self.assertIsNone(engine.poll(5.0, AmbientGateState(color_source="ambient", sleeping=True)))
        third = engine.poll(10.0, active_ambient)
        self.assertIsNotNone(third)
        self.assertNotEqual(first, third)

    def test_power_restrictions_block_capture(self) -> None:
        calls = 0

        def provider() -> Image.Image:
            nonlocal calls
            calls += 1
            return _split_frame((220, 40, 40), (40, 90, 220))

        engine = AmbientCaptureEngine(
            frame_provider=provider,
            config=AmbientCaptureConfig(
                enabled=True,
                poll_interval_s=0.15,
                pause_on_battery_saver=True,
                min_battery_percent=20,
            ),
        )
        self.assertIsNone(
            engine.poll(1.0, AmbientGateState(color_source="ambient", battery_saver=True))
        )
        self.assertIsNone(
            engine.poll(
                1.2,
                AmbientGateState(color_source="ambient", on_ac=False, battery_percent=15),
            )
        )
        self.assertEqual(calls, 0)


if __name__ == "__main__":
    unittest.main()
