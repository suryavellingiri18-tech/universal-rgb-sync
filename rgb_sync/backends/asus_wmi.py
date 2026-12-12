import ctypes
from ctypes import c_uint32, c_void_p
import struct
from .base import BackendUnavailableError, KeyboardBackend
from .hid_win32 import (
    FILE_SHARE_READ,
    FILE_SHARE_WRITE,
    GENERIC_READ,
    GENERIC_WRITE,
    INVALID_HANDLE_VALUE,
    OPEN_EXISTING,
    _kernel32,
    close_hid_handle,
    iter_hid_devices,
    open_hid_handle,
    send_feature_report,
)

IOCTL_ATK_ACPI = 0x0022240C
METHOD_DEVS = 0x53564544
METHOD_DSTS = 0x53545344

DEV_TUF_KB = 0x00100056
DEV_TUF_KB2 = 0x0010005A
DEV_TUF_KB_STATE = 0x00100057
DEV_TUF_KB_BRIGHTNESS = 0x00050021

ASUS_VENDOR_ID = 0x0B05
AURA_USAGE_PAGE = 0xFF31

_kernel32.DeviceIoControl.argtypes = [
    c_void_p,
    c_uint32,
    c_void_p,
    c_uint32,
    c_void_p,
    c_uint32,
    ctypes.POINTER(c_uint32),
    c_void_p,
]
_kernel32.DeviceIoControl.restype = ctypes.c_bool


def _open_atkacpi_handle() -> c_void_p | None:
    handle = _kernel32.CreateFileW(
        r"\\.\ATKACPI",
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if not handle or handle == INVALID_HANDLE_VALUE:
        return None
    return handle


def _has_aura_hid_device() -> bool:
    for _path, _pid, caps in iter_hid_devices(ASUS_VENDOR_ID):
        if caps.UsagePage == AURA_USAGE_PAGE and caps.FeatureReportByteLength >= 17:
            return True
    return False


class AsusWMIBackend(KeyboardBackend):
    r"""Direct ASUS TUF (\\.\ATKACPI) and ROG Aura USB HID (0x0B05) keyboard backend."""

    id = "asus"
    name = "ASUS ROG / TUF (ATKACPI & Aura HID)"

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        has_aura = _has_aura_hid_device()
        acpi = _open_atkacpi_handle()
        has_acpi = acpi is not None
        if acpi is not None:
            close_hid_handle(acpi)

        if not has_acpi and not has_aura:
            return (False, False, "ATKACPI and ASUS Aura HID (0x0B05) not found.")
        parts = []
        if has_acpi:
            parts.append("ATKACPI")
        if has_aura:
            parts.append("Aura HID")
        return (True, False, "Detected (" + " + ".join(parts) + ")")

    def __init__(self):
        self._acpi_handle: c_void_p | None = None
        self._has_kb2 = False
        self._aura_handles: list[tuple[c_void_p, int]] = []

        self._init_atkacpi()
        self._init_aura_hid()

        if self._acpi_handle is None and not self._aura_handles:
            raise BackendUnavailableError("ATKACPI and ASUS Aura HID (0x0B05) not found.")

        self.brightness_scale = 1.0
        self.last_rgb: tuple[int, int, int] | None = None
        self.last_sent_sig: tuple | None = None
        self.last_brightness_step: int | None = None

    def _init_atkacpi(self) -> None:
        handle = _open_atkacpi_handle()
        if handle is None:
            return

        self._acpi_handle = handle
        if self._acpi_devs_u32(DEV_TUF_KB_STATE, 0x000A01BD) == 0:
            self._acpi_devs_u32(DEV_TUF_KB_STATE, 0x000A00BD)
        self._has_kb2 = self._acpi_dsts(DEV_TUF_KB2) > 0

    def _init_aura_hid(self) -> None:
        for path, _pid, caps in iter_hid_devices(ASUS_VENDOR_ID):
            if caps.UsagePage == AURA_USAGE_PAGE and caps.FeatureReportByteLength >= 17:
                h = open_hid_handle(path)
                if h is not None:
                    self._aura_handles.append((h, int(caps.FeatureReportByteLength)))

    def _acpi_dsts(self, dev_id: int) -> int:
        if self._acpi_handle is None:
            return 0
        in_buf = struct.pack("<III", METHOD_DSTS, 4, dev_id)
        in_arr = (ctypes.c_ubyte * len(in_buf))(*in_buf)
        out_arr = (ctypes.c_ubyte * 16)()
        returned = c_uint32(0)
        ok = _kernel32.DeviceIoControl(
            self._acpi_handle,
            IOCTL_ATK_ACPI,
            ctypes.byref(in_arr),
            len(in_buf),
            ctypes.byref(out_arr),
            16,
            ctypes.byref(returned),
            None,
        )
        if not ok or returned.value < 4:
            return 0
        return struct.unpack("<I", bytes(out_arr[:4]))[0]

    def _acpi_devs_u32(self, dev_id: int, param: int) -> int:
        if self._acpi_handle is None:
            return 0
        in_buf = struct.pack("<IIII", METHOD_DEVS, 8, dev_id, param)
        in_arr = (ctypes.c_ubyte * len(in_buf))(*in_buf)
        out_arr = (ctypes.c_ubyte * 16)()
        returned = c_uint32(0)
        ok = _kernel32.DeviceIoControl(
            self._acpi_handle,
            IOCTL_ATK_ACPI,
            ctypes.byref(in_arr),
            len(in_buf),
            ctypes.byref(out_arr),
            16,
            ctypes.byref(returned),
            None,
        )
        if not ok or returned.value < 4:
            return 0
        return struct.unpack("<I", bytes(out_arr[:4]))[0]

    def _acpi_devs_bytes(self, dev_id: int, payload: bytes) -> None:
        if self._acpi_handle is None:
            return
        header = struct.pack("<III", METHOD_DEVS, 4 + len(payload), dev_id)
        in_buf = header + payload
        in_arr = (ctypes.c_ubyte * len(in_buf))(*in_buf)
        out_arr = (ctypes.c_ubyte * 16)()
        returned = c_uint32(0)
        _kernel32.DeviceIoControl(
            self._acpi_handle,
            IOCTL_ATK_ACPI,
            ctypes.byref(in_arr),
            len(in_buf),
            ctypes.byref(out_arr),
            16,
            ctypes.byref(returned),
            None,
        )

    def _send_aura_packet(self, cmd: int, r: int = 0, g: int = 0, b: int = 0) -> None:
        for handle, report_len in self._aura_handles:
            pkt = bytearray(report_len)
            pkt[0] = 0x5D
            pkt[1] = cmd
            if cmd == 0xB3 and report_len >= 7:
                pkt[2] = 0x00
                pkt[3] = 0x00
                pkt[4] = r
                pkt[5] = g
                pkt[6] = b
            send_feature_report(handle, bytes(pkt))

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        self.brightness_scale = level / 255.0

        if level == 0:
            step = 0
        elif level <= 95:
            step = 1
        elif level <= 185:
            step = 2
        else:
            step = 3

        if self._acpi_handle is not None and (force or step != self.last_brightness_step):
            self._acpi_devs_u32(DEV_TUF_KB_BRIGHTNESS, step)
            self.last_brightness_step = step

        if self.last_rgb is not None:
            self.set_color(*self.last_rgb, force=force)

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        raw = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        self.last_rgb = raw

        scaled = (
            int(round(raw[0] * self.brightness_scale)),
            int(round(raw[1] * self.brightness_scale)),
            int(round(raw[2] * self.brightness_scale)),
        )
        sig = (raw, scaled)
        if not force and sig == self.last_sent_sig:
            return

        if self._acpi_handle is not None:
            tuf_pkt = bytes((0xB3, 0x00, raw[0], raw[1], raw[2], 0xF5))
            self._acpi_devs_bytes(DEV_TUF_KB, tuf_pkt)
            if self._has_kb2:
                self._acpi_devs_bytes(
                    DEV_TUF_KB2, bytes((0xB4, 0x00, raw[0], raw[1], raw[2], 0xF5))
                )

        if self._aura_handles:
            self._send_aura_packet(0xB3, *scaled)
            self._send_aura_packet(0xB4)

        self.last_sent_sig = sig

    def close(self) -> None:
        if self._acpi_handle is not None:
            close_hid_handle(self._acpi_handle)
            self._acpi_handle = None
        for handle, _ in self._aura_handles:
            close_hid_handle(handle)
        self._aura_handles.clear()
