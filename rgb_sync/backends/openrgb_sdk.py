import socket
from .base import BackendUnavailableError, KeyboardBackend, interpolate_hsv

try:
    from openrgb import OpenRGBClient
    from openrgb.utils import DeviceType, RGBColor

    HAS_OPENRGB = True
except ImportError:
    HAS_OPENRGB = False


def _can_reach_sdk(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class OpenRGBBackend(KeyboardBackend):
    """OpenRGB Local SDK backend (connects to 127.0.0.1:6742)."""

    id = "openrgb"
    name = "OpenRGB Local SDK (127.0.0.1:6742)"
    supports_zones = True

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        if not HAS_OPENRGB:
            return (False, True, "openrgb-python not installed.")
        if not _can_reach_sdk("127.0.0.1", 6742):
            return (False, True, "OpenRGB unreachable at 127.0.0.1:6742")
        return (True, True, "SDK reachable at 127.0.0.1:6742")

    def __init__(self, host: str = "127.0.0.1", port: int = 6742):
        if not HAS_OPENRGB:
            raise BackendUnavailableError("openrgb-python not installed.")
        self.client = self._connect_client(host, port)

        keyboards = [d for d in self.client.devices if d.type == DeviceType.KEYBOARD]
        targets = keyboards if keyboards else list(self.client.devices)
        if not targets:
            self.close()
            raise BackendUnavailableError("OpenRGB connected, but no RGB devices were reported.")

        self._devices = [self._prepare_device(dev) for dev in targets]
        self.supports_zones = any(len(positions) > 1 for _, positions in self._devices)
        self.brightness_scale = 1.0
        self.last_rgb: tuple[int, int, int] | None = None
        self.last_zone_pair: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        self.last_payload_sig: tuple | None = None

    @staticmethod
    def _connect_client(host: str, port: int):
        if not _can_reach_sdk(host, port):
            raise BackendUnavailableError(f"OpenRGB unreachable at {host}:{port}")
        try:
            return OpenRGBClient(host, port, "UniversalRGBSync")
        except Exception as exc:
            raise BackendUnavailableError(f"OpenRGB handshake failed: {exc}") from exc

    @classmethod
    def _prepare_device(cls, dev) -> tuple[object, list[float]]:
        try:
            dev.set_mode("Direct")
        except Exception:
            pass
        return (dev, cls._build_led_positions(dev))

    @staticmethod
    def _build_led_positions(dev) -> list[float]:
        total_leds = len(getattr(dev, "leds", []))
        zones = list(getattr(dev, "zones", []))

        if len(zones) > 1 and total_leds > 1:
            zone_positions: list[float] = []
            num_zones = len(zones)
            for z_idx, zone in enumerate(zones):
                t = z_idx / max(1, num_zones - 1)
                z_leds = len(getattr(zone, "leds", [])) or int(getattr(zone, "leds_count", 0))
                if z_leds > 0:
                    zone_positions.extend([t] * z_leds)
            if len(zone_positions) == total_leds:
                return zone_positions

        return [i / (total_leds - 1) for i in range(total_leds)] if total_leds > 1 else [0.0]

    def _scale(self, rgb: tuple[int, int, int]) -> tuple[int, int, int]:
        return (
            int(round(rgb[0] * self.brightness_scale)),
            int(round(rgb[1] * self.brightness_scale)),
            int(round(rgb[2] * self.brightness_scale)),
        )

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        self.brightness_scale = level / 255.0
        if self.last_zone_pair is not None:
            self.set_zone_colors(*self.last_zone_pair, force=True)
        elif self.last_rgb is not None:
            self.set_color(*self.last_rgb, force=True)

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        raw = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        self.last_rgb = raw
        self.last_zone_pair = None
        scaled = self._scale(raw)
        sig = ("solid", scaled)
        if not force and sig == self.last_payload_sig:
            return

        color = RGBColor(*scaled)
        for dev, _ in self._devices:
            try:
                dev.set_color(color, fast=True)
            except Exception:
                pass
        self.last_payload_sig = sig

    def _write_device_zones(
        self, dev, positions: list[float], c1: tuple[int, int, int], c2: tuple[int, int, int]
    ) -> None:
        fallback = RGBColor(*self._scale(c1))
        try:
            if len(positions) <= 1 or c1 == c2:
                dev.set_color(fallback, fast=True)
                return
            colors = [RGBColor(*self._scale(interpolate_hsv(c1, c2, t))) for t in positions]
            dev.set_colors(colors, fast=True)
        except Exception:
            try:
                dev.set_color(fallback, fast=True)
            except Exception:
                pass

    def set_zone_colors(
        self,
        primary_rgb: tuple[int, int, int],
        secondary_rgb: tuple[int, int, int],
        force: bool = False,
    ) -> None:
        c1 = tuple(max(0, min(255, int(c))) for c in primary_rgb)
        c2 = tuple(max(0, min(255, int(c))) for c in secondary_rgb)
        self.last_zone_pair = (c1, c2)
        self.last_rgb = None
        sig = ("zones", self._scale(c1), self._scale(c2))
        if not force and sig == self.last_payload_sig:
            return

        for dev, positions in self._devices:
            self._write_device_zones(dev, positions, c1, c2)
        self.last_payload_sig = sig

    def close(self) -> None:
        try:
            self.client.disconnect()
        except Exception:
            pass
