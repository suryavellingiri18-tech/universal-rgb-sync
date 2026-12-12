import unittest
from unittest.mock import patch
import rgb_sync.backends as backends
from rgb_sync.backends.base import BackendUnavailableError, KeyboardBackend, interpolate_hsv


class _MockBackendA(KeyboardBackend):
    id = "mock_a"
    name = "Mock Backend A"

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        pass

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        pass


class _MockBackendFail(KeyboardBackend):
    id = "mock_fail"
    name = "Mock Failing Backend"

    def __init__(self):
        raise BackendUnavailableError("Simulated hardware missing")

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        pass

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        pass


class TestBackends(unittest.TestCase):
    def test_interpolate_hsv_endpoints_and_midpoint(self) -> None:
        self.assertEqual(interpolate_hsv((255, 0, 0), (0, 0, 255), 0.0), (255, 0, 0))
        self.assertEqual(interpolate_hsv((255, 0, 0), (0, 0, 255), 1.0), (0, 0, 255))
        mid = interpolate_hsv((255, 0, 0), (0, 0, 255), 0.5)
        self.assertEqual(len(mid), 3)
        self.assertTrue(all(0 <= c <= 255 for c in mid))

    def test_detect_backend_falls_back_to_available_driver(self) -> None:
        fake_map = {"clevo": _MockBackendFail, "asus": _MockBackendA}
        with (
            patch.object(backends, "BACKEND_CLASSES", fake_map),
            patch.object(backends, "AUTO_ORDER", ("clevo", "asus")),
        ):
            detected = backends.detect_backend("clevo")
            self.assertIsInstance(detected, _MockBackendA)

    def test_detect_backend_raises_when_all_unavailable(self) -> None:
        fake_map = {"clevo": _MockBackendFail, "asus": _MockBackendFail}
        with (
            patch.object(backends, "BACKEND_CLASSES", fake_map),
            patch.object(backends, "AUTO_ORDER", ("clevo", "asus")),
        ):
            with self.assertRaises(BackendUnavailableError):
                backends.detect_backend("auto")


if __name__ == "__main__":
    unittest.main()
