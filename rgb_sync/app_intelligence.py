import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import logging
from pathlib import Path
import sys

RGB = tuple[int, int, int]

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class LightingProfile:
    """Resolved lighting preferences for an application context."""

    profile_name: str
    primary_rgb: RGB
    secondary_rgb: RGB
    brightness: int | None = None
    audio_mode: str | None = None


DEFAULT_APP_RULES: dict[str, LightingProfile] = {
    "blender.exe": LightingProfile(
        profile_name="Focus",
        primary_rgb=(245, 158, 11),
        secondary_rgb=(56, 189, 248),
        brightness=210,
        audio_mode="off",
    ),
    "code.exe": LightingProfile(
        profile_name="Development",
        primary_rgb=(59, 130, 246),
        secondary_rgb=(34, 211, 238),
        brightness=180,
    ),
    "photoshop.exe": LightingProfile(
        profile_name="Creative",
        primary_rgb=(168, 85, 247),
        secondary_rgb=(236, 72, 153),
        brightness=200,
    ),
    "adobe premiere pro.exe": LightingProfile(
        profile_name="Cinematic",
        primary_rgb=(239, 68, 68),
        secondary_rgb=(99, 102, 241),
        brightness=120,
    ),
}


def _query_win32_foreground_exe() -> str:
    if sys.platform != "win32" or not hasattr(ctypes, "windll"):
        return ""

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""

    try:
        buf_len = wintypes.DWORD(260)
        buf = ctypes.create_unicode_buffer(260)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len))
        if not ok or not buf.value:
            return ""
        return Path(buf.value).name.lower().strip()
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_process_name() -> str:
    """Returns the lowercase executable name of the active foreground window, or ''."""
    try:
        return _query_win32_foreground_exe()
    except Exception as exc:
        logging.debug("Foreground process lookup skipped (%s); falling back.", exc)
        return ""


def _parse_custom_rule(exe_key: str, raw_rule: object) -> LightingProfile | None:
    if not isinstance(raw_rule, dict):
        return None
    raw_primary = raw_rule.get("primary_rgb")
    if not (isinstance(raw_primary, (list, tuple)) and len(raw_primary) == 3):
        return None

    primary: RGB = (
        max(0, min(255, int(raw_primary[0]))),
        max(0, min(255, int(raw_primary[1]))),
        max(0, min(255, int(raw_primary[2]))),
    )
    raw_secondary = raw_rule.get("secondary_rgb")
    if isinstance(raw_secondary, (list, tuple)) and len(raw_secondary) == 3:
        secondary: RGB = (
            max(0, min(255, int(raw_secondary[0]))),
            max(0, min(255, int(raw_secondary[1]))),
            max(0, min(255, int(raw_secondary[2]))),
        )
    else:
        secondary = primary

    raw_bright = raw_rule.get("brightness")
    brightness = max(0, min(255, int(raw_bright))) if raw_bright is not None else None
    raw_mode = raw_rule.get("audio_mode")
    audio_mode = str(raw_mode) if raw_mode is not None else None
    profile_name = str(raw_rule.get("profile_name") or exe_key)

    return LightingProfile(
        profile_name=profile_name,
        primary_rgb=primary,
        secondary_rgb=secondary,
        brightness=brightness,
        audio_mode=audio_mode,
    )


def resolve_app_profile(
    process_name: str,
    custom_rules: dict[str, object] | None = None,
) -> LightingProfile | None:
    """Resolves a LightingProfile for `process_name`, checking custom rules before defaults."""
    exe = (process_name or "").lower().strip()
    if not exe:
        return None

    if isinstance(custom_rules, dict):
        matched_custom = {str(k).lower().strip(): v for k, v in custom_rules.items()}
        if exe in matched_custom:
            parsed = _parse_custom_rule(exe, matched_custom[exe])
            if parsed is not None:
                return parsed

    return DEFAULT_APP_RULES.get(exe)


class ApplicationMonitor:
    """Tracks foreground application changes and resolves active lighting profiles."""

    def __init__(
        self,
        custom_rules: dict[str, object] | None = None,
        process_provider=None,
    ):
        self._custom_rules = custom_rules or {}
        self._process_provider = (
            process_provider if process_provider is not None else get_foreground_process_name
        )
        self.current_process: str = ""
        self.active_profile: LightingProfile | None = None

    def set_custom_rules(self, custom_rules: dict[str, object] | None) -> None:
        self._custom_rules = custom_rules or {}
        self.active_profile = resolve_app_profile(self.current_process, self._custom_rules)

    def poll(self) -> tuple[str, LightingProfile | None, bool]:
        """Polls the active process and returns (process_name, profile, changed)."""
        exe = (self._process_provider() or "").lower().strip()
        changed = exe != self.current_process
        self.current_process = exe
        self.active_profile = resolve_app_profile(exe, self._custom_rules)
        return (self.current_process, self.active_profile, changed)
