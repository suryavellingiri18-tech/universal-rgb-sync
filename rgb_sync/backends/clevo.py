import ctypes
from ctypes import c_ubyte, c_uint32
from pathlib import Path
from .base import BackendUnavailableError, KeyboardBackend


def _find_dchu_dll() -> Path | None:
    for candidate in (
        Path(r"C:\Program Files (x86)\ControlCenter\InsydeDCHU.dll"),
        Path(r"C:\Program Files (x86)\ControlCenter\DCHU\InsydeDCHU.dll"),
        Path(r"C:\Program Files (x86)\ControlCenter\AppInstall\InsydeDCHU.dll"),
        Path(r"C:\Program Files\OEM\InsydeDCHU\x64\InsydeDCHU.dll"),
        Path(r"C:\Program Files (x86)\OEM\InsydeDCHU\x64\InsydeDCHU.dll"),
        Path(r"C:\Windows\System32\InsydeDCHU.dll"),
    ):
        if candidate.exists():
            return candidate
    return None


def _load_dchu_dll(dll_path: Path):
    dll = ctypes.WinDLL(str(dll_path))
    dll.SetDCHU_Data.argtypes = [c_uint32, ctypes.POINTER(c_ubyte), c_uint32]
    dll.SetDCHU_Data.restype = ctypes.c_long
    return dll


class ClevoDCHUBackend(KeyboardBackend):
    """Direct Clevo / Acer ALG keyboard RGB controller via InsydeDCHU.dll (0x67)."""

    id = "clevo"
    name = "Clevo / Acer ALG (InsydeDCHU)"

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        dll_path = _find_dchu_dll()
        if dll_path is None:
            return (False, False, "InsydeDCHU.dll not found.")
        try:
            _load_dchu_dll(dll_path)
        except Exception as exc:
            return (False, False, f"InsydeDCHU.dll load check failed: {exc}")
        return (True, False, f"Detected ({dll_path.name})")

    def __init__(self):
        dll_path = _find_dchu_dll()
        if dll_path is None:
            raise BackendUnavailableError("InsydeDCHU.dll not found.")
        try:
            self.dll = _load_dchu_dll(dll_path)
        except Exception as exc:
            raise BackendUnavailableError(f"Failed loading InsydeDCHU.dll: {exc}") from exc

        self.last_brightness = 255
        self.last_rgb: tuple[int, int, int] | None = None

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        if not force and level == self.last_brightness:
            return
        self.last_brightness = level
        if self.last_rgb is not None:
            self.set_color(*self.last_rgb, force=True)

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        rgb = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        if not force and rgb == self.last_rgb:
            return
        scale = self.last_brightness / 255.0
        sr = int(round(rgb[0] * scale))
        sg = int(round(rgb[1] * scale))
        sb = int(round(rgb[2] * scale))
        payload = (c_ubyte * 4)(sg, sr, sb, 0xF0)
        self.dll.SetDCHU_Data(0x67, payload, 4)
        self.last_rgb = rgb
