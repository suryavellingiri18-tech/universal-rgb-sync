import ctypes
from ctypes import c_int, c_ubyte
import os
from pathlib import Path
from .base import BackendUnavailableError, KeyboardBackend


def _find_dchu_dll() -> Path:
    candidates = [
        Path(r"C:\Program Files (x86)\ControlCenter\InsydeDCHU.dll"),
        Path(r"C:\Windows\System32\InsydeDCHU.dll"),
        Path(r"C:\Program Files\ControlCenter\InsydeDCHU.dll"),
    ]
    for path in candidates:
        if path.exists():
            return path
    for root in (r"C:\Program Files (x86)", r"C:\Program Files"):
        if Path(root).exists():
            for match in Path(root).rglob("InsydeDCHU.dll"):
                return match
    raise BackendUnavailableError("InsydeDCHU.dll not found.")


class ClevoDCHUBackend(KeyboardBackend):
    """Clevo / Acer ALG ODM backend via InsydeDCHU.dll (ACPI command 0x67)."""

    id = "clevo"
    name = "Clevo / Acer ALG (InsydeDCHU)"

    def __init__(self):
        dll_path = _find_dchu_dll()
        try:
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(dll_path.parent))
            self.dll = ctypes.WinDLL(str(dll_path), winmode=0)
            self.dll.SetDCHU_Data.argtypes = [c_int, ctypes.POINTER(c_ubyte), c_int]
            self.dll.SetDCHU_Data.restype = c_int
        except Exception as exc:
            raise BackendUnavailableError(f"Failed to load {dll_path}: {exc}") from exc

        self.last_rgb: tuple[int, int, int] | None = None
        self.last_brightness: int | None = None

        probe = (c_ubyte * 4)(255, 0x00, 0x00, 0xF4)
        rc = self.dll.SetDCHU_Data(0x67, probe, 4)
        if rc < 0:
            raise BackendUnavailableError(f"SetDCHU_Data(0x67) probe failed with rc={rc}")
        self.last_brightness = 255

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        if not force and level == self.last_brightness:
            return
        payload = (c_ubyte * 4)(level, 0x00, 0x00, 0xF4)
        self.dll.SetDCHU_Data(0x67, payload, 4)
        self.last_brightness = level

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        rgb = (
            max(0, min(255, int(r))),
            max(0, min(255, int(g))),
            max(0, min(255, int(b))),
        )
        if not force and rgb == self.last_rgb:
            return
        # CLV0001 firmware expects GRB byte order followed by 0xF0
        payload = (c_ubyte * 4)(rgb[1], rgb[0], rgb[2], 0xF0)
        self.dll.SetDCHU_Data(0x67, payload, 4)
        self.last_rgb = rgb
