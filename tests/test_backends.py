import unittest
from unittest.mock import patch
import rgb_sync.backends as backends
from rgb_sync.backends.base import BackendUnavailableError, KeyboardBackend, interpolate_hsv


class _MockBackendA(KeyboardBackend):
    id = "mock_a"
    name = "Mock Backend A"
    instantiated = False

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        return (True, False, "Ready")

    def __init__(self):
        type(self).instantiated = True

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        pass

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        pass


class _MockBackendFail(KeyboardBackend):
    id = "mock_fail"
    name = "Mock Failing Backend"
    instantiated = False

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        return (False, False, "Simulated hardware missing")

    def __init__(self):
        type(self).instantiated = True
        raise BackendUnavailableError("Simulated hardware missing")

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        pass

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        pass


class TestBackends(unittest.TestCase):
    def setUp(self) -> None:
        _MockBackendA.instantiated = False
        _MockBackendFail.instantiated = False

    def test_interpolate_hsv_endpoints_and_midpoint(self) -> None:
        self.assertEqual(interpolate_hsv((255, 0, 0), (0, 0, 255), 0.0), (255, 0, 0))
        self.assertEqual(interpolate_hsv((255, 0, 0), (0, 0, 255), 1.0), (0, 0, 255))
        mid = interpolate_hsv((255, 0, 0), (0, 0, 255), 0.5)
        self.assertEqual(len(mid), 3)
        self.assertTrue(all(0 <= c <= 255 for c in mid))

    def test_probe_backends_is_read_only_and_does_not_instantiate(self) -> None:
        fake_map = {"clevo": _MockBackendFail, "asus": _MockBackendA}
        with (
            patch.object(backends, "BACKEND_CLASSES", fake_map),
            patch.object(backends, "AUTO_ORDER", ("clevo", "asus")),
        ):
            res = backends.probe_backends()

        self.assertEqual(len(res), 2)
        self.assertFalse(res[0]["available"])
        self.assertTrue(res[1]["available"])
        self.assertFalse(_MockBackendFail.instantiated)
        self.assertFalse(_MockBackendA.instantiated)

    def test_detect_backend_falls_back_to_available_driver(self) -> None:
        fake_map = {"clevo": _MockBackendFail, "asus": _MockBackendA}
        with (
            patch.object(backends, "BACKEND_CLASSES", fake_map),
            patch.object(backends, "AUTO_ORDER", ("clevo", "asus")),
        ):
            detected = backends.detect_backend("clevo")
            self.assertIsInstance(detected, _MockBackendA)
            self.assertFalse(_MockBackendFail.instantiated)
            self.assertTrue(_MockBackendA.instantiated)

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
