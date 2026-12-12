from dataclasses import dataclass
import logging
import threading
import time
from typing import Callable
from .audio import AudioMonitor
from .backends import KeyboardBackend, detect_backend
from .config import ConfigManager
from .dsp import render_audio_frame
from .power import (
    evaluate_sleep_reason,
    format_status_text,
    get_effective_brightness,
    get_power_status,
)
from .wallpaper import extract_top_two_colors, get_active_desktop_wallpaper

TARGET_FPS = 30
SILENCE_HOLD_SECONDS = 0.8
DESKTOP_POLL_SECONDS = 0.15


@dataclass
class _LoopState:
    """Mutable runtime state tracked across controller ticks."""

    on_ac: bool = True
    bat_pct: int = 100
    desktop_ts: float = -10.0
    power_ts: float = -10.0
    send_ts: float = -10.0
    last_source: str = "wallpaper"
    last_custom: tuple[int, int, int] | None = None
    in_audio: bool = False
    paused: bool = False
    is_off: bool = False
    off_category: str = ""


class RGBController(threading.Thread):
    """Coordinates virtual desktop wallpapers, audio sync, power rules, and RGB hardware."""

    def __init__(
        self,
        cfg: ConfigManager,
        stop_event: threading.Event,
        on_visual_change=None,
        backend: KeyboardBackend | None = None,
        clock: Callable[[], float] | None = None,
        audio_monitor_factory: Callable[[threading.Event, ConfigManager], object] | None = None,
    ):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.stop_event = stop_event
        self.on_visual_change = on_visual_change
        self._clock: Callable[[], float] = clock if clock is not None else time.perf_counter
        self._audio_factory = (
            audio_monitor_factory
            if audio_monitor_factory is not None
            else (lambda ev, c: AudioMonitor(ev, cfg=c))
        )

        preferred = str(cfg.get("backend"))
        self.backend: KeyboardBackend = (
            backend if backend is not None else detect_backend(preferred)
        )
        self.active_backend_pref = preferred
        self.status_text = "Starting..."
        self.wallpaper_accent = (52, 167, 220)
        is_custom = cfg.get("color_source") == "custom"
        self.active_accent = cfg.get_custom_rgb() if is_custom else self.wallpaper_accent
        self._wp_cache: dict[
            tuple[str, int], tuple[tuple[int, int, int], tuple[int, int, int]]
        ] = {}
        self._pair: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        self._applied_bright: int | None = None
        self._st = _LoopState()

    def _notify_visual(self, rgb: tuple[int, int, int], enabled: bool) -> None:
        self.active_accent = rgb
        if self.on_visual_change:
            self.on_visual_change(rgb, enabled)

    def _apply_static(
        self,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int | None = None,
        force: bool = False,
    ) -> None:
        """Applies hardware brightness and static single-zone or multi-zone colors."""
        if bright is not None:
            self.backend.set_brightness(bright, force=True)
            self._applied_bright = bright
        if source == "wallpaper" and self._pair is not None:
            if self.backend.supports_zones:
                self.backend.set_zone_colors(self._pair[0], self._pair[1], force=force)
                return
            self.backend.set_color(*self._pair[0], force=force)
            return
        self.backend.set_color(*base_rgb, force=force)

    def _poll_desktop_once(self, source: str, enabled: bool, bright: int) -> None:
        name, path = get_active_desktop_wallpaper()
        if not path.exists():
            return
        key = (str(path), path.stat().st_mtime_ns)
        if key not in self._wp_cache:
            self._wp_cache[key] = extract_top_two_colors(path)
        if self._wp_cache[key] == self._pair:
            return

        self._pair = self._wp_cache[key]
        primary, secondary = self._pair
        self.wallpaper_accent = primary
        if source != "wallpaper":
            return

        self._notify_visual(primary, enabled)
        if enabled and not self._st.is_off:
            self._apply_static("wallpaper", primary, bright=bright, force=True)
            logging.info(
                "Desktop switched -> [%s] Primary=RGB%s, Secondary=RGB%s",
                name,
                primary,
                secondary,
            )

    def _poll_desktop(self, source: str, enabled: bool, bright: int) -> None:
        """Safely polls active wallpaper colors while preserving last valid state on error."""
        try:
            self._poll_desktop_once(source, enabled, bright)
        except Exception as exc:
            logging.warning("Wallpaper poll failed (%s); keeping previous palette.", exc)

    def _refresh_polls(self, now: float, source: str, enabled: bool) -> int:
        st = self._st
        if now - st.desktop_ts >= DESKTOP_POLL_SECONDS:
            self._poll_desktop(source, enabled, get_effective_brightness(self.cfg, st.on_ac))
            st.desktop_ts = now
        if now - st.power_ts >= 1.0:
            try:
                new_ac, new_bat = get_power_status()
                if new_ac != st.on_ac:
                    logging.info(
                        "Power state changed -> Charger=%s (Battery=%d%%)", new_ac, new_bat
                    )
                st.on_ac, st.bat_pct = new_ac, new_bat
            except Exception as exc:
                logging.warning("Power status poll failed (%s); keeping last state.", exc)
            st.power_ts = now
        return get_effective_brightness(self.cfg, st.on_ac)

    def _maybe_switch_backend(
        self, bright: int, source: str, base_rgb: tuple[int, int, int]
    ) -> None:
        """Hot-swaps the hardware backend when the user selects a new driver in the tray."""
        desired = str(self.cfg.get("backend"))
        if desired == self.active_backend_pref:
            return
        try:
            new_backend = detect_backend(desired)
            self.backend.close()
            self.backend = new_backend
            self._apply_static(source, base_rgb, bright=bright, force=True)
            logging.info(
                "Switched backend -> %s (zones=%s)", self.backend.id, self.backend.supports_zones
            )
        except Exception as exc:
            logging.warning("Backend switch to '%s' failed: %s", desired, exc)
        self.active_backend_pref = desired

    def _sync_source_and_pause(
        self,
        enabled: bool,
        source: str,
        custom_rgb: tuple[int, int, int],
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> bool:
        """Handles color-source switches and tray Pause/Resume toggles."""
        st = self._st
        if source != st.last_source or (source == "custom" and custom_rgb != st.last_custom):
            st.last_source, st.last_custom, st.in_audio = source, custom_rgb, False
            self._notify_visual(base_rgb, enabled)
            if enabled and not st.is_off:
                self._apply_static(source, base_rgb, bright=bright, force=True)

        if not enabled:
            self.status_text = f"Paused | {self.backend.id.upper()}"
            if not st.paused:
                st.paused, st.in_audio, st.is_off, st.off_category = True, False, False, ""
                self._apply_static(source, base_rgb, bright=bright, force=True)
            return False

        if st.paused:
            st.paused = False
            self._apply_static(source, base_rgb, bright=bright, force=True)
        return True

    def _sync_brightness(
        self, bright: int, in_audio: bool, source: str, base_rgb: tuple[int, int, int]
    ) -> None:
        if self._st.is_off or self._applied_bright == bright:
            return
        self.backend.set_brightness(bright, force=True)
        self._applied_bright = bright
        if not in_audio:
            self._apply_static(source, base_rgb, force=True)

    def _handle_sleep(
        self,
        in_audio: bool,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> bool:
        """Turns LEDs off on idle/low-battery and restores them on activity."""
        st = self._st
        outcome = evaluate_sleep_reason(
            st.on_ac,
            st.bat_pct,
            in_audio,
            int(self.cfg.get("idle_timeout_seconds")),
            int(self.cfg.get("low_battery_off_percent")),
        )
        if outcome is not None:
            category, reason = outcome
            self.status_text = f"Sleep ({reason})"
            if not st.is_off or category != st.off_category:
                st.is_off, st.off_category, st.in_audio = True, category, False
                self._applied_bright = 0
                self.backend.turn_off()
                logging.info("Backlight OFF -> %s", reason)
            return True

        if st.is_off:
            st.is_off, st.off_category = False, ""
            self._apply_static(source, base_rgb, bright=bright, force=True)
            logging.info(
                "Backlight ON -> Activity restored (AC=%s, Bat=%d%%)", st.on_ac, st.bat_pct
            )
        return False

    @staticmethod
    def _read_audio_state(audio, now: float, mode: str, adaptive: bool):
        with audio.lock:
            last_audio, smooth = audio.last_active, audio.smooth.copy()
            tempo = audio.tempo_score if adaptive else None
            mood = audio.mood_label
        in_audio = (mode != "off") and ((now - last_audio) < SILENCE_HOLD_SECONDS)
        return (in_audio, smooth, tempo, mood)

    def _update_output(
        self,
        now: float,
        in_audio: bool,
        audio_mode: str,
        smooth,
        tempo: float | None,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> None:
        st = self._st
        try:
            if in_audio and source == "wallpaper" and self._pair is not None:
                st.in_audio = True
                if now - st.send_ts >= (1.0 / TARGET_FPS):
                    min_glow = float(self.cfg.get("min_pulse_brightness"))
                    render_audio_frame(
                        self.backend, self._pair, audio_mode, smooth, min_glow, tempo, now
                    )
                    st.send_ts = now
                return

            force = st.in_audio
            st.in_audio = False
            self._apply_static(source, base_rgb, bright=(bright if force else None), force=force)
        except Exception as exc:
            logging.warning("Hardware output update failed (%s); continuing.", exc)

    def _tick(self, now: float, audio) -> float:
        """Executes one controller iteration and returns the sleep interval in seconds."""
        enabled = bool(self.cfg.get("enabled"))
        source = str(self.cfg.get("color_source"))
        custom_rgb = self.cfg.get_custom_rgb()
        bright = self._refresh_polls(now, source, enabled)
        wp_primary = self._pair[0] if self._pair else self.wallpaper_accent
        base_rgb = custom_rgb if source == "custom" else wp_primary
        self._maybe_switch_backend(bright, source, base_rgb)

        if not self._sync_source_and_pause(enabled, source, custom_rgb, base_rgb, bright):
            return 0.05

        audio_mode = str(self.cfg.get("audio_mode"))
        adaptive = bool(self.cfg.get("adaptive_tempo"))
        in_audio, smooth, tempo, mood = self._read_audio_state(audio, now, audio_mode, adaptive)
        self._sync_brightness(bright, in_audio, source, base_rgb)
        if self._handle_sleep(in_audio, source, base_rgb, bright):
            return 0.05

        self.status_text = format_status_text(
            source,
            custom_rgb,
            audio_mode,
            in_audio,
            adaptive,
            mood,
            self._st.on_ac,
            self._st.bat_pct,
            bright,
            self.backend.id,
        )
        self._update_output(now, in_audio, audio_mode, smooth, tempo, source, base_rgb, bright)
        return 0.02

    def _shutdown(self) -> None:
        try:
            ac_exit, _ = get_power_status()
            src = str(self.cfg.get("color_source"))
            rgb = self.cfg.get_custom_rgb() if src == "custom" else self.wallpaper_accent
            bright = get_effective_brightness(self.cfg, ac_exit)
            self._apply_static(src, rgb, bright=bright, force=True)
            self.backend.close()
        except Exception:
            pass

    def run(self) -> None:
        """Starts audio monitoring and drives the controller loop until stop_event is set."""
        on_ac, bat_pct = get_power_status()
        init_bright = get_effective_brightness(self.cfg, on_ac)
        self.backend.set_brightness(init_bright, force=True)
        self._applied_bright = init_bright
        self._st = _LoopState(
            on_ac=on_ac,
            bat_pct=bat_pct,
            last_source=str(self.cfg.get("color_source")),
        )
        logging.info(
            "Started Universal RGB Sync [backend=%s, zones=%s, ac=%s, bat=%s%%]",
            self.backend.id,
            self.backend.supports_zones,
            on_ac,
            bat_pct,
        )
        audio = self._audio_factory(self.stop_event, self.cfg)
        audio.start()

        try:
            while not self.stop_event.is_set():
                try:
                    sleep_s = self._tick(self._clock(), audio)
                except Exception as exc:
                    logging.warning("Tick error recovered (%s); continuing loop.", exc)
                    sleep_s = 0.05
                self.stop_event.wait(timeout=sleep_s)
        finally:
            self._shutdown()
