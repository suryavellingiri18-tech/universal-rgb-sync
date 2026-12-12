from abc import ABC, abstractmethod
import colorsys


class BackendUnavailableError(RuntimeError):
    """Raised when a hardware RGB backend is unsupported or unreachable on this machine."""


def interpolate_hsv(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    """Interpolates smoothly between two RGB colors along the shortest HSV hue path."""
    t_clamped = max(0.0, min(1.0, float(t)))
    if t_clamped <= 0.0:
        return c1
    if t_clamped >= 1.0:
        return c2

    h1, s1, v1 = colorsys.rgb_to_hsv(*(c / 255.0 for c in c1))
    h2, s2, v2 = colorsys.rgb_to_hsv(*(c / 255.0 for c in c2))

    diff = (h2 - h1 + 0.5) % 1.0 - 0.5
    h = (h1 + diff * t_clamped) % 1.0
    s = s1 + (s2 - s1) * t_clamped
    v = v1 + (v2 - v1) * t_clamped

    r_f, g_f, b_f = colorsys.hsv_to_rgb(h, s, v)
    return (int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))


class KeyboardBackend(ABC):
    id: str = "unknown"
    name: str = "Unknown Backend"
    supports_zones: bool = False

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        """Read-only capability check returning (available, supports_zones, detail)."""
        return (False, bool(cls.supports_zones), "Read-only probe not implemented.")

    @abstractmethod
    def set_brightness(self, brightness: int, force: bool = False) -> None:
        """Sets hardware brightness on a 0..255 scale."""

    @abstractmethod
    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        """Sets a uniform keyboard RGB color (0..255 per channel)."""

    def set_zone_colors(
        self,
        primary_rgb: tuple[int, int, int],
        secondary_rgb: tuple[int, int, int],
        force: bool = False,
    ) -> None:
        """Sets Primary and Secondary zone colors (falls back to Primary on 1-zone)."""
        self.set_color(*primary_rgb, force=force)

    def turn_off(self) -> None:
        self.set_color(0, 0, 0, force=True)
        self.set_brightness(0, force=True)

    def close(self) -> None:
        """Releases any open handles or network sockets."""
