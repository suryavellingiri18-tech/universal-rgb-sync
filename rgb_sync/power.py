import ctypes
from ctypes import c_ubyte, c_uint32
from .config import ConfigManager


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", c_uint32), ("dwTime", c_uint32)]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", c_ubyte),
        ("BatteryFlag", c_ubyte),
        ("BatteryLifePercent", c_ubyte),
        ("SystemStatusFlag", c_ubyte),
        ("BatteryLifeTime", c_uint32),
        ("BatteryFullLifeTime", c_uint32),
    ]


def get_idle_seconds() -> float:
    """Returns seconds elapsed since the last global keyboard or mouse event."""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        now_ms = ctypes.windll.kernel32.GetTickCount()
        elapsed_ms = (now_ms - lii.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 1000.0
    return 0.0


def get_power_status() -> tuple[bool, int]:
    """Returns (is_charger_connected, battery_percent) from Windows power status."""
    sps = SYSTEM_POWER_STATUS()
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        on_ac = sps.ACLineStatus == 1
        pct = min(100, int(sps.BatteryLifePercent))
        return (on_ac, pct)
    return (True, 100)


def get_effective_brightness(cfg: ConfigManager, on_ac: bool) -> int:
    """Computes target hardware brightness (0..255) for the current power state."""
    if bool(cfg.get("auto_battery_dim")):
        return 255 if on_ac else 128
    return max(0, min(255, int(cfg.get("hardware_brightness"))))


def evaluate_sleep_reason(
    on_ac: bool,
    bat_pct: int,
    in_audio: bool,
    idle_lim: int,
    low_bat: int,
) -> tuple[str, str] | None:
    """Returns (category_key, display_reason) when battery or inactivity rules trigger."""
    if not on_ac and low_bat > 0 and bat_pct <= low_bat:
        return ("low_battery", f"Battery low ({bat_pct}% <= {low_bat}%)")
    if idle_lim <= 0:
        return None
    idle_sec = get_idle_seconds()
    if idle_sec < idle_lim:
        return None
    if on_ac:
        return None if in_audio else ("ac_idle", f"AC idle {idle_sec:.0f}s (no media)")
    return ("bat_idle", f"Battery idle {idle_sec:.0f}s")


def format_status_text(
    source: str,
    custom_rgb: tuple[int, int, int],
    audio_mode: str,
    in_audio: bool,
    adaptive: bool,
    mood: str,
    on_ac: bool,
    bat_pct: int,
    bright: int,
    backend_id: str,
) -> str:
    """Formats the compact status header displayed in the system tray menu."""
    b_pct = round(bright * 100 / 255)
    pwr = f"AC {b_pct}%" if on_ac else f"Bat {bat_pct}% ({b_pct}%)"
    if source == "custom":
        lbl = f"Custom #{custom_rgb[0]:02X}{custom_rgb[1]:02X}{custom_rgb[2]:02X}"
    elif in_audio and adaptive:
        lbl = f"{audio_mode.title()} ({mood})"
    else:
        lbl = audio_mode.title()
    return f"{lbl} | {pwr} [{backend_id}]"
