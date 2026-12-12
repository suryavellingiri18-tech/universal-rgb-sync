import asyncio
import threading
from .base import BackendUnavailableError, KeyboardBackend, interpolate_hsv

try:
    from winrt.windows.devices.enumeration import DeviceInformation
    from winrt.windows.devices.lights import LampArray, LampArrayKind
    from winrt.windows.ui import Color

    HAS_WINRT_LIGHTS = True
except ImportError:
    try:
        from winsdk.windows.devices.enumeration import DeviceInformation
        from winsdk.windows.devices.lights import LampArray, LampArrayKind
        from winsdk.windows.ui import Color

        HAS_WINRT_LIGHTS = True
    except ImportError:
        HAS_WINRT_LIGHTS = False


def _run_coro_once(coro, timeout: float = 3.0):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(asyncio.wait_for(coro, timeout=timeout))
    finally:
        loop.close()


async def _query_connected_arrays() -> list[tuple[object, bool]]:
    devices = await DeviceInformation.find_all_async(LampArray.get_device_selector())
    found: list[tuple[object, bool]] = []
    for dev in devices:
        arr = await LampArray.from_id_async(dev.id)
        if arr is not None and arr.is_connected:
            is_multi = int(getattr(arr, "lamp_count", 0)) > 1
            found.append((arr, is_multi))
    return found


class WindowsLampArrayBackend(KeyboardBackend):
    """Windows 11 Dynamic Lighting backend via WinRT Windows.Devices.Lights.LampArray."""

    id = "lamparray"
    name = "Windows 11 Dynamic Lighting (LampArray)"

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        if not HAS_WINRT_LIGHTS:
            return (False, False, "WinRT Lights packages not installed.")
        try:
            arrays = _run_coro_once(_query_connected_arrays())
        except Exception as exc:
            return (False, False, f"LampArray read-only query failed: {exc}")
        if not arrays:
            return (False, False, "No Windows Dynamic Lighting (LampArray) devices found.")
        has_zones = any(is_multi for _, is_multi in arrays)
        return (True, has_zones, f"Detected ({len(arrays)} LampArray device(s))")

    def __init__(self):
        if not HAS_WINRT_LIGHTS:
            raise BackendUnavailableError("WinRT Lights packages not installed.")

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        self._devices: list[tuple[object, list[int], list[float]]] = self._submit(
            self._discover_arrays()
        )
        if not self._devices:
            self.close()
            raise BackendUnavailableError("No Windows Dynamic Lighting (LampArray) devices found.")

        self.supports_zones = any(len(indices) > 1 for _, indices, _ in self._devices)
        self.last_rgb: tuple[int, int, int] | None = None
        self.last_zone_pair: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        self.last_brightness: int | None = None

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _submit(self, coro, timeout: float = 3.0):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    @staticmethod
    def _build_lamp_layout(arr) -> tuple[list[int], list[float]]:
        count = int(getattr(arr, "lamp_count", 0))
        if count <= 1:
            return ([0], [0.0])

        indices = list(range(count))
        xs: list[float] = []
        for idx in indices:
            try:
                xs.append(float(arr.get_lamp_info(idx).position.x))
            except Exception:
                xs.append(float(idx))

        span = max(xs) - min(xs)
        min_x = min(xs)
        positions = (
            [(x - min_x) / span for x in xs]
            if span > 1e-6
            else [idx / max(1, count - 1) for idx in indices]
        )
        return (indices, positions)

    async def _discover_arrays(self) -> list[tuple[object, list[int], list[float]]]:
        devices = await DeviceInformation.find_all_async(LampArray.get_device_selector())
        all_entries, keyboard_entries = [], []
        for dev in devices:
            arr = await LampArray.from_id_async(dev.id)
            if arr is not None and arr.is_connected:
                arr.is_enabled = True
                entry = (arr, *self._build_lamp_layout(arr))
                all_entries.append(entry)
                if arr.lamp_array_kind == LampArrayKind.KEYBOARD:
                    keyboard_entries.append(entry)
        return keyboard_entries if keyboard_entries else all_entries

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        if not force and level == self.last_brightness:
            return
        scale = level / 255.0
        for arr, _, _ in self._devices:
            try:
                arr.brightness_level = scale
            except Exception:
                pass
        self.last_brightness = level

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        rgb = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        if not force and self.last_zone_pair is None and rgb == self.last_rgb:
            return
        win_color = Color(a=255, r=rgb[0], g=rgb[1], b=rgb[2])
        for arr, _, _ in self._devices:
            try:
                arr.set_color(win_color)
            except Exception:
                pass
        self.last_rgb = rgb
        self.last_zone_pair = None

    @staticmethod
    def _apply_device_gradient(
        arr,
        indices: list[int],
        positions: list[float],
        c1: tuple[int, int, int],
        c2: tuple[int, int, int],
    ) -> None:
        fallback = Color(a=255, r=c1[0], g=c1[1], b=c1[2])
        try:
            if len(indices) <= 1 or c1 == c2:
                arr.set_color(fallback)
                return
            colors = [Color(a=255, *interpolate_hsv(c1, c2, t)) for t in positions]
            arr.set_colors_for_indices(colors, indices)
        except Exception:
            try:
                arr.set_color(fallback)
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
        if not force and (c1, c2) == self.last_zone_pair:
            return
        for arr, indices, positions in self._devices:
            self._apply_device_gradient(arr, indices, positions, c1, c2)
        self.last_zone_pair = (c1, c2)
        self.last_rgb = None

    def close(self) -> None:
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
