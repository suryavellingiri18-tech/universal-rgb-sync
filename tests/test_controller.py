from rgb_sync.power import get_effective_brightness
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import numpy as np
from rgb_sync.backends.base import KeyboardBackend
from rgb_sync.config import ConfigManager
from rgb_sync.controller import RGBController


class _FakeClock:
    def __init__(self, start: float = 100.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeBackend(KeyboardBackend):
    id = "fake"
    name = "Fake Test Backend"
    supports_zones = False

    def __init__(self):
        self.brightness_calls: list[tuple[int, bool]] = []
        self.color_calls: list[tuple[int, int, int, bool]] = []
        self.turn_off_calls = 0
        self.closed = False

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        self.brightness_calls.append((brightness, force))

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        self.color_calls.append((r, g, b, force))

    def turn_off(self) -> None:
        self.turn_off_calls += 1
        self.set_color(0, 0, 0, force=True)

    def close(self) -> None:
        self.closed = True


class _FakeAudioMonitor:
    def __init__(self, stop_event: threading.Event, cfg):
        self.stop_event = stop_event
        self.cfg = cfg
        self.lock = threading.Lock()
        self.last_active = -999.0
        self.smooth = np.zeros(3, dtype=np.float32)
        self.tempo_score = 0.50
        self.mood_label = "Balanced"

    def start(self) -> None:
        pass

    def set_active(self, ts: float, mood: str = "Energetic") -> None:
        with self.lock:
            self.last_active = ts
            self.mood_label = mood


class TestControllerStateMachine(unittest.TestCase):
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

    def test_corrupt_wallpaper_does_not_kill_controller(self) -> None:
        bad_img = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        bad_img.write(b"not-a-valid-png")
        bad_img.close()
        bad_path = Path(bad_img.name)
        self.addCleanup(lambda: bad_path.unlink(missing_ok=True))

        cfg = self._make_cfg({"backend": "fake", "color_source": "wallpaper"})
        backend = _FakeBackend()
        clock = _FakeClock(start=200.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)

        with (
            patch("rgb_sync.controller.get_power_status", return_value=(True, 100)),
            patch(
                "rgb_sync.controller.get_active_desktop_wallpaper",
                return_value=("Desktop 1", bad_path),
            ),
        ):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock)
            ctrl._tick(clock(), mon)
            clock.advance(0.2)
            ctrl._tick(clock(), mon)
            clock.advance(0.2)
            ctrl._tick(clock(), mon)
            ctrl._shutdown()

        self.assertTrue(backend.closed)
        self.assertGreaterEqual(len(backend.color_calls), 2)

    def test_custom_mode_with_ac_audio_avoids_idle_sleep(self) -> None:
        cfg = self._make_cfg(
            {
                "backend": "fake",
                "color_source": "custom",
                "custom_color": [10, 20, 255],
                "audio_mode": "duotone",
                "idle_timeout_seconds": 60,
            }
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=500.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)

        with (
            patch("rgb_sync.controller.get_power_status", return_value=(True, 100)),
            patch("rgb_sync.power.get_idle_seconds", return_value=120.0),
        ):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock)
            ctrl._st.on_ac = True
            ctrl._st.bat_pct = 100

            mon.set_active(ts=499.8, mood="Energetic")
            ctrl._tick(clock(), mon)
            self.assertEqual(backend.turn_off_calls, 0)
            self.assertNotIn("Sleep", ctrl.status_text)

            clock.advance(2.0)
            ctrl._tick(clock(), mon)
            self.assertEqual(backend.turn_off_calls, 1)

    def test_sleep_turns_off_once_across_repeated_idle_ticks(self) -> None:
        cfg = self._make_cfg({"backend": "fake", "idle_timeout_seconds": 30})
        backend = _FakeBackend()
        clock = _FakeClock(start=1000.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)

        with (
            patch("rgb_sync.controller.get_power_status", return_value=(False, 90)),
            patch("rgb_sync.power.get_idle_seconds", side_effect=[35.0, 36.0, 37.0]),
        ):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock)
            ctrl._st.on_ac = False
            ctrl._st.bat_pct = 90

            for _ in range(3):
                clock.advance(1.0)
                ctrl._tick(clock(), mon)

        self.assertEqual(backend.turn_off_calls, 1)
        self.assertIn("Sleep", ctrl.status_text)

    def test_smtc_artwork_sets_palette_and_audio_pulses(self) -> None:
        from io import BytesIO
        from PIL import Image
        from rgb_sync.media_intelligence import MediaSessionSnapshot

        img = Image.new("RGB", (40, 20), (20, 110, 235))
        for x in range(20, 40):
            for y in range(20):
                img.putpixel((x, y), (220, 140, 30))
        buf = BytesIO()
        img.save(buf, format="PNG")

        snap = MediaSessionSnapshot(
            app_id="Spotify.exe",
            title="Night Drive",
            artist="Artist",
            album="Album",
            is_playing=True,
            artwork_bytes=buf.getvalue(),
        )
        cfg = self._make_cfg(
            {"backend": "fake", "color_source": "wallpaper", "audio_mode": "duotone"}
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=300.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)
        mon.set_active(ts=299.9, mood="Energetic")
        mon.smooth = np.array([0.8, 0.5, 0.3], dtype=np.float32)

        with patch("rgb_sync.controller.get_power_status", return_value=(True, 100)):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, smtc_fetcher=lambda: snap)
            clock.advance(1.0)
            ctrl._tick(clock(), mon)
            clock.advance(2.0)
            ctrl._tick(clock(), mon)

        self.assertTrue(ctrl._st.media_active)
        self.assertGreater(len(backend.color_calls), 0)

    def test_foreground_app_triggers_transition_and_reverts(self) -> None:
        from rgb_sync.app_intelligence import ApplicationMonitor

        procs = iter(["code.exe", ""])
        app_mon = ApplicationMonitor(process_provider=lambda: next(procs, ""))
        cfg = self._make_cfg(
            {"backend": "fake", "color_source": "custom", "custom_color": [10, 20, 30]}
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=600.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)

        with patch("rgb_sync.controller.get_power_status", return_value=(True, 100)):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, app_monitor=app_mon)
            clock.advance(0.6)
            ctrl._tick(clock(), mon)
            self.assertIsNotNone(ctrl._st.app_profile)
            self.assertTrue(ctrl._engine.is_transitioning)

            clock.advance(0.6)
            ctrl._tick(clock(), mon)
            self.assertIsNone(ctrl._st.app_profile)

    def test_logs_loopback_inactive_and_bluetooth_switch(self) -> None:
        cfg = self._make_cfg(
            {
                "backend": "fake",
                "color_source": "custom",
                "custom_color": [40, 80, 160],
                "audio_mode": "duotone",
            }
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=500.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)
        mon.active_device_name = "WH-1000XM5 (Bluetooth)"
        mon.is_bluetooth_device = True
        mon.set_active(ts=499.9, mood="Calm")

        with (
            patch("rgb_sync.controller.get_power_status", return_value=(True, 100)),
            self.assertLogs(level="INFO") as cm,
        ):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, app_monitor=None)
            ctrl._tick(clock(), mon)
            clock.advance(2.0)
            ctrl._tick(clock(), mon)

        joined = "\n".join(cm.output)
        self.assertIn("WH-1000XM5 (Bluetooth)", joined)
        self.assertIn("Loopback audio inactive", joined)

    def test_ambient_source_triggers_transition_without_retaining_frames(self) -> None:
        from PIL import Image
        from rgb_sync.ambient_capture import AmbientCaptureConfig, AmbientCaptureEngine

        def make_frame() -> Image.Image:
            img = Image.new("RGB", (64, 36), (240, 30, 30))
            for x in range(32, 64):
                for y in range(36):
                    img.putpixel((x, y), (20, 140, 245))
            return img

        amb_engine = AmbientCaptureEngine(
            frame_provider=make_frame,
            config=AmbientCaptureConfig(enabled=True, poll_interval_s=0.15),
        )
        cfg = self._make_cfg(
            {
                "backend": "fake",
                "color_source": "ambient",
                "ambient_capture_enabled": True,
                "ambient_poll_interval": 0.15,
            }
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=800.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)

        with patch("rgb_sync.controller.get_power_status", return_value=(True, 100)):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, ambient_engine=amb_engine)
            clock.advance(0.2)
            ctrl._tick(clock(), mon)
            self.assertIsNotNone(ctrl._st.ambient_pair)
            self.assertTrue(ctrl._engine.is_transitioning)
            self.assertFalse(hasattr(ctrl._st, "last_frame"))

    def test_bluetooth_audio_adapts_lighting_and_respects_inactivity(self) -> None:
        cfg = self._make_cfg(
            {
                "backend": "fake",
                "color_source": "custom",
                "custom_color": [200, 40, 40],
                "audio_mode": "duotone",
            }
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=900.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)
        mon.active_device_name = "MS-22 Bluetooth"
        mon.is_bluetooth_device = True
        mon.set_active(ts=899.9, mood="Energetic")
        mon.smooth = np.array([0.7, 0.5, 0.4], dtype=np.float32)

        with patch("rgb_sync.controller.get_power_status", return_value=(True, 100)):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, app_monitor=None)
            ctrl._tick(clock(), mon)
            self.assertTrue(ctrl._st.bt_audio_active)
            self.assertIsNotNone(ctrl._st.bt_audio_pair)

            # Past SILENCE_HOLD_SECONDS: inactive loopback clears Bluetooth pulse.
            clock.advance(2.0)
            ctrl._tick(clock(), mon)
            self.assertFalse(ctrl._st.bt_audio_active)
            self.assertFalse(ctrl._st.in_audio)
            # Let the 0.45s revert transition settle before checking idle quiescence.
            clock.advance(1.0)
            ctrl._tick(clock(), mon)
            calls_settled = len(backend.color_calls)
            clock.advance(1.0)
            ctrl._tick(clock(), mon)
            self.assertEqual(len(backend.color_calls), calls_settled)

    def test_custom_bluetooth_accent_and_glow_settings(self) -> None:
        cfg = self._make_cfg(
            {
                "backend": "fake",
                "color_source": "custom",
                "custom_color": [200, 40, 40],
                "audio_mode": "duotone",
                "bluetooth_accent_rgb": [250, 120, 20],
                "bluetooth_secondary_rgb": [180, 50, 220],
                "bluetooth_min_pulse_glow": 0.42,
            }
        )
        backend = _FakeBackend()
        clock = _FakeClock(start=950.0)
        stop = threading.Event()
        mon = _FakeAudioMonitor(stop, cfg)
        mon.active_device_name = "Headphones (MS-22) [Loopback]"
        mon.is_bluetooth_device = True
        mon.set_active(ts=949.9, mood="Energetic")
        mon.smooth = np.array([0.6, 0.4, 0.3], dtype=np.float32)

        with patch("rgb_sync.controller.get_power_status", return_value=(True, 100)):
            ctrl = RGBController(cfg, stop, backend=backend, clock=clock, app_monitor=None)
            ctrl._tick(clock(), mon)
            self.assertTrue(ctrl._st.bt_audio_active)
            self.assertAlmostEqual(ctrl._effective_min_glow(), 0.42, places=2)
            eff_bright = ctrl._resolve_bright(get_effective_brightness(cfg, True))
            expected_pair = ctrl._bluetooth_palette_pair("custom", (200, 40, 40), eff_bright)
            self.assertEqual(ctrl._st.bt_audio_pair, expected_pair)


if __name__ == "__main__":
    unittest.main()
