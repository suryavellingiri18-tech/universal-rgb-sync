from ctypes import c_void_p
from .base import BackendUnavailableError, KeyboardBackend, interpolate_hsv
from .hid_win32 import close_hid_handle, iter_hid_devices, open_hid_handle, send_feature_report

LENOVO_ITE_VID = 0x048D
LEGION_USAGE_PAGE = 0xFF89
LEGION_REPORT_ID = 0xCC
LEGION_REPORT_LEN = 33


def _matches_legion_caps(caps) -> bool:
    return caps.FeatureReportByteLength == LEGION_REPORT_LEN and (
        caps.UsagePage == LEGION_USAGE_PAGE or caps.Usage == LEGION_REPORT_ID
    )


class LenovoHIDBackend(KeyboardBackend):
    """Direct Lenovo Legion / LOQ 4-zone RGB HID backend (ITE 0x048D, Report 0xCC)."""

    id = "lenovo"
    name = "Lenovo Legion / LOQ (4-Zone HID)"
    supports_zones = True

    @classmethod
    def probe_read_only(cls) -> tuple[bool, bool, str]:
        count = sum(
            1
            for _path, _pid, caps in iter_hid_devices(LENOVO_ITE_VID)
            if _matches_legion_caps(caps)
        )
        if count == 0:
            return (False, True, "No Lenovo Legion 4-zone RGB HID device (0x048D) found.")
        return (True, True, f"Detected ({count} HID interface(s))")

    def __init__(self):
        self._handles: list[c_void_p] = []

        for path, _pid, caps in iter_hid_devices(LENOVO_ITE_VID):
            if _matches_legion_caps(caps):
                h = open_hid_handle(path)
                if h is not None:
                    self._handles.append(h)

        if not self._handles:
            raise BackendUnavailableError("No Lenovo Legion 4-zone RGB HID device (0x048D) found.")

        self.hw_brightness = 2
        self.last_zones: (
            tuple[
                tuple[int, int, int],
                tuple[int, int, int],
                tuple[int, int, int],
                tuple[int, int, int],
            ]
            | None
        ) = None
        self.last_sig: tuple | None = None

    def _send_4zones(
        self,
        zones: tuple[
            tuple[int, int, int],
            tuple[int, int, int],
            tuple[int, int, int],
            tuple[int, int, int],
        ],
        force: bool = False,
    ) -> None:
        self.last_zones = zones
        sig = (self.hw_brightness, zones)
        if not force and sig == self.last_sig:
            return

        pkt = bytearray(LEGION_REPORT_LEN)
        pkt[0] = LEGION_REPORT_ID
        pkt[1] = 0x16
        pkt[2] = 0x00 if self.hw_brightness == 0 else 0x01
        pkt[3] = 0x01
        pkt[4] = self.hw_brightness

        for z_idx, (r, g, b) in enumerate(zones):
            offset = 5 + (z_idx * 3)
            pkt[offset] = r
            pkt[offset + 1] = g
            pkt[offset + 2] = b

        raw_bytes = bytes(pkt)
        sent_ok = [bool(send_feature_report(handle, raw_bytes)) for handle in self._handles]
        if sent_ok and all(sent_ok):
            self.last_sig = sig

    def set_brightness(self, brightness: int, force: bool = False) -> None:
        level = max(0, min(255, int(brightness)))
        if level == 0:
            self.hw_brightness = 0
        elif level <= 160:
            self.hw_brightness = 1
        else:
            self.hw_brightness = 2

        if self.last_zones is not None:
            self._send_4zones(self.last_zones, force=force)

    def set_color(self, r: int, g: int, b: int, force: bool = False) -> None:
        c = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        self._send_4zones((c, c, c, c), force=force)

    def set_zone_colors(
        self,
        primary_rgb: tuple[int, int, int],
        secondary_rgb: tuple[int, int, int],
        force: bool = False,
    ) -> None:
        c1 = tuple(max(0, min(255, int(c))) for c in primary_rgb)
        c2 = tuple(max(0, min(255, int(c))) for c in secondary_rgb)
        z1 = c1
        z2 = interpolate_hsv(c1, c2, 1.0 / 3.0)
        z3 = interpolate_hsv(c1, c2, 2.0 / 3.0)
        z4 = c2
        self._send_4zones((z1, z2, z3, z4), force=force)

    def close(self) -> None:
        for handle in self._handles:
            close_hid_handle(handle)
        self._handles.clear()
