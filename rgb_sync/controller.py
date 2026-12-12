from dataclasses import dataclass
import logging
import threading
import time
from typing import Callable
from .ambient_capture import (
    AmbientCaptureConfig,
    AmbientCaptureEngine,
    AmbientGateState,
    ColorPair,
)
from .app_intelligence import ApplicationMonitor, LightingProfile
from .audio import AudioMonitor
from .backends import KeyboardBackend, detect_backend
from .colour_engine import (
    ColourTransitionEngine,
    apply_contrast_guard,
    interpolate_hsv_shortest,
)
from .config import ConfigManager
from .dsp import render_audio_frame
from .media_intelligence import MediaSessionSnapshot, extract_artwork_palette, get_smtc_snapshot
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
MEDIA_POLL_SECONDS = 0.75
APP_POLL_SECONDS = 0.50
AMBIENT_POLL_SECONDS = 0.15
BLUETOOTH_ACCENT_RGB: tuple[int, int, int] = (56, 189, 248)
BLUETOOTH_SECONDARY_RGB: tuple[int, int, int] = (129, 140, 248)


@dataclass
class _LoopState:
    """Mutable runtime state tracked across controller ticks."""

    on_ac: bool = True
    bat_pct: int = 100
    desktop_ts: float = -10.0
    power_ts: float = -10.0
    media_ts: float = -10.0
    app_ts: float = -10.0
    ambient_ts: float = -10.0
    send_ts: float = -10.0
    last_source: str = "wallpaper"
    last_custom: tuple[int, int, int] | None = None
    last_track_key: tuple[str, str, str, str] | None = None
    app_profile: LightingProfile | None = None
    ambient_pair: ColorPair | None = None
    bt_audio_pair: ColorPair | None = None
    bt_audio_active: bool = False
    media_active: bool = False
    in_audio: bool = False
    paused: bool = False
    is_off: bool = False
    off_category: str = ""


class RGBController(threading.Thread):
    """Coordinates wallpapers, SMTC media, app profiles, ambient, audio, power, and RGB."""

    def __init__(
        self,
        cfg: ConfigManager,
        stop_event: threading.Event,
        on_visual_change=None,
        backend: KeyboardBackend | None = None,
        clock: Callable[[], float] | None = None,
        audio_monitor_factory: Callable[[threading.Event, ConfigManager], object] | None = None,
        smtc_fetcher: Callable[[], MediaSessionSnapshot] | None = None,
        app_monitor: ApplicationMonitor | None = None,
        ambient_engine: AmbientCaptureEngine | None = None,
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
        self._smtc_fetcher: Callable[[], MediaSessionSnapshot] = (
            smtc_fetcher if smtc_fetcher is not None else get_smtc_snapshot
        )
        raw_app_rules = cfg.get("app_profiles")
        custom_rules = raw_app_rules if isinstance(raw_app_rules, dict) else None
        self._app_monitor: ApplicationMonitor = (
            app_monitor
            if app_monitor is not None
            else ApplicationMonitor(custom_rules=custom_rules)
        )
        self._ambient_engine: AmbientCaptureEngine = (
            ambient_engine if ambient_engine is not None else AmbientCaptureEngine()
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
        self._media_pair: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        self._app_pair: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        self._applied_bright: int | None = None
        self._engine = ColourTransitionEngine(durations=cfg.get("transition_durations"))
        self._st = _LoopState()
        self._last_loopback_active: bool | None = None
        self._last_audio_device: str | None = None

    def _notify_visual(self, rgb: tuple[int, int, int], enabled: bool) -> None:
        self.active_accent = rgb
        if self.on_visual_change:
            self.on_visual_change(rgb, enabled)

    def _base_source_pair(
        self, source: str, base_rgb: tuple[int, int, int]
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        if self._st.media_active and self._media_pair is not None:
            return self._media_pair
        if source == "ambient" and self._st.ambient_pair is not None:
            return self._st.ambient_pair
        if self._st.app_profile is not None and self._app_pair is not None:
            return self._app_pair
        if source == "wallpaper" and self._pair is not None:
            return self._pair
        return (base_rgb, base_rgb)

    def _effective_pair(
        self, source: str, base_rgb: tuple[int, int, int]
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        if self._st.bt_audio_active and self._st.bt_audio_pair is not None:
            return self._st.bt_audio_pair
        return self._base_source_pair(source, base_rgb)

    def _apply_static(
        self,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int | None = None,
        force: bool = False,
        pair_override: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None,
    ) -> None:
        """Applies hardware brightness and static single-zone or multi-zone colors."""
        if bright is not None:
            self.backend.set_brightness(bright, force=True)
            self._applied_bright = bright
        active_pair = (
            pair_override if pair_override is not None else self._effective_pair(source, base_rgb)
        )
        if self.backend.supports_zones:
            self.backend.set_zone_colors(active_pair[0], active_pair[1], force=force)
            return
        self.backend.set_color(*active_pair[0], force=force)

    def _commit_palette_event(
        self,
        event: str,
        pair: tuple[tuple[int, int, int], tuple[int, int, int]],
        now: float,
        source: str,
        enabled: bool,
        bright: int,
    ) -> None:
        self._engine.start_transition(event, pair[0], pair[1], now=now)
        self._notify_visual(pair[0], enabled)
        if enabled and not self._st.is_off:
            self._apply_static(source, pair[0], bright=bright, force=True, pair_override=pair)

    def _poll_desktop_once(self, now: float, source: str, enabled: bool, bright: int) -> None:
        name, path = get_active_desktop_wallpaper()
        if not path.exists():
            return
        key = (str(path), path.stat().st_mtime_ns)
        if key not in self._wp_cache:
            raw_p, raw_s = extract_top_two_colors(path)
            self._wp_cache[key] = apply_contrast_guard(raw_p, raw_s, brightness=bright)
        if self._wp_cache[key] == self._pair:
            return

        self._pair = self._wp_cache[key]
        primary, secondary = self._pair
        self.wallpaper_accent = primary
        if source != "wallpaper":
            return

        if not self._st.media_active and self._st.app_profile is None:
            self._commit_palette_event(
                "wallpaper_changed", (primary, secondary), now, source, enabled, bright
            )
            logging.info(
                "Desktop switched -> [%s] Primary=RGB%s, Secondary=RGB%s",
                name,
                primary,
                secondary,
            )

    def _poll_desktop(self, now: float, source: str, enabled: bool, bright: int) -> None:
        """Safely polls active wallpaper colors while preserving last valid state on error."""
        try:
            self._poll_desktop_once(now, source, enabled, bright)
        except Exception as exc:
            logging.warning("Wallpaper poll failed (%s); keeping previous palette.", exc)

    def _handle_media_stopped(self, now: float, source: str, enabled: bool, bright: int) -> None:
        if not self._st.media_active:
            return
        self._st.media_active = False
        self._st.last_track_key = None
        self._media_pair = None
        fb = self._effective_pair(source, self.active_accent)
        self._commit_palette_event("media_paused", fb, now, source, enabled, bright)

    def _poll_media_once(self, now: float, source: str, enabled: bool, bright: int) -> None:
        snap = self._smtc_fetcher()
        if not snap.is_playing:
            self._handle_media_stopped(now, source, enabled, bright)
            return

        track_key = (snap.app_id, snap.title, snap.artist, snap.album)
        if (
            not self._st.media_active
            or track_key != self._st.last_track_key
            or self._media_pair is None
        ):
            art_p, art_s, _art_amb = extract_artwork_palette(snap.artwork_bytes)
            guarded = apply_contrast_guard(art_p, art_s, brightness=bright)
            self._st.media_active = True
            self._st.last_track_key = track_key
            self._media_pair = guarded
            self._commit_palette_event("music_changed", guarded, now, source, enabled, bright)

    def _poll_media(self, now: float, source: str, enabled: bool, bright: int) -> None:
        """Safely polls SMTC playback/artwork without interrupting controller stability."""
        try:
            self._poll_media_once(now, source, enabled, bright)
        except Exception as exc:
            logging.debug("Media intelligence poll skipped (%s); continuing.", exc)

    def _poll_app_once(self, now: float, source: str, enabled: bool, bright: int) -> None:
        _exe, profile, changed = self._app_monitor.poll()
        if not changed:
            return

        self._st.app_profile = profile
        if profile is not None:
            eff_bright = profile.brightness if profile.brightness is not None else bright
            guarded = apply_contrast_guard(
                profile.primary_rgb, profile.secondary_rgb, brightness=eff_bright
            )
            self._app_pair = guarded
            if not self._st.media_active and source != "ambient":
                self._commit_palette_event("app_changed", guarded, now, source, enabled, eff_bright)
            return

        self._app_pair = None
        if not self._st.media_active and source != "ambient":
            fb = self._effective_pair(source, self.active_accent)
            self._commit_palette_event("app_changed", fb, now, source, enabled, bright)

    def _poll_app(self, now: float, source: str, enabled: bool, bright: int) -> None:
        """Safely polls foreground application profiles without coupling Win32 into controller."""
        try:
            self._poll_app_once(now, source, enabled, bright)
        except Exception as exc:
            logging.debug("Application intelligence poll skipped (%s); continuing.", exc)

    def _build_ambient_config(self) -> AmbientCaptureConfig:
        raw_enabled = self.cfg.get("ambient_capture_enabled")
        enabled_flag = bool(raw_enabled) if raw_enabled is not None else False
        raw_interval = self.cfg.get("ambient_poll_interval")
        interval_val = float(raw_interval) if raw_interval is not None else AMBIENT_POLL_SECONDS
        raw_saver = self.cfg.get("ambient_pause_on_battery_saver")
        pause_saver = bool(raw_saver) if raw_saver is not None else True
        raw_min_bat = self.cfg.get("ambient_min_battery_percent")
        min_bat = int(raw_min_bat) if raw_min_bat is not None else 20
        return AmbientCaptureConfig(
            enabled=enabled_flag,
            poll_interval_s=interval_val,
            pause_on_battery_saver=pause_saver,
            min_battery_percent=min_bat,
        )

    def _poll_ambient_once(self, now: float, source: str, enabled: bool, bright: int) -> None:
        st = self._st
        self._ambient_engine.configure(self._build_ambient_config())
        gate = AmbientGateState(
            color_source=source,
            active=enabled,
            sleeping=st.is_off,
            suspended=st.paused,
            battery_saver=False,
            on_ac=st.on_ac,
            battery_percent=st.bat_pct,
            brightness=bright,
        )
        pair = self._ambient_engine.poll(now, gate)
        if pair is None:
            return
        st.ambient_pair = pair
        if not st.media_active:
            self._commit_palette_event("ambient_changed", pair, now, source, enabled, bright)

    def _poll_ambient(self, now: float, source: str, enabled: bool, bright: int) -> None:
        """Safely polls opt-in ambient engine without retaining screen frame data."""
        try:
            self._poll_ambient_once(now, source, enabled, bright)
        except Exception as exc:
            logging.debug("Ambient capture poll skipped (%s); continuing.", exc)

    def _resolve_bright(self, base_bright: int) -> int:
        if (
            not self._st.media_active
            and self._st.app_profile is not None
            and self._st.app_profile.brightness is not None
        ):
            return max(0, min(255, int(self._st.app_profile.brightness)))
        return base_bright

    def _refresh_polls(self, now: float, source: str, enabled: bool) -> int:
        st = self._st
        base_bright = get_effective_brightness(self.cfg, st.on_ac)
        if now - st.desktop_ts >= DESKTOP_POLL_SECONDS:
            self._poll_desktop(now, source, enabled, base_bright)
            st.desktop_ts = now
        if now - st.media_ts >= MEDIA_POLL_SECONDS:
            self._poll_media(now, source, enabled, base_bright)
            st.media_ts = now
        if now - st.app_ts >= APP_POLL_SECONDS:
            self._poll_app(now, source, enabled, base_bright)
            st.app_ts = now
        if now - st.ambient_ts >= AMBIENT_POLL_SECONDS:
            self._poll_ambient(now, source, enabled, base_bright)
            st.ambient_ts = now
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
        return self._resolve_bright(get_effective_brightness(self.cfg, st.on_ac))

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

    def _sync_pause_state(
        self,
        enabled: bool,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> bool:
        st = self._st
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

    def _sync_source_and_pause(
        self,
        now: float,
        enabled: bool,
        source: str,
        custom_rgb: tuple[int, int, int],
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> bool:
        """Handles color-source switches and tray Pause/Resume toggles."""
        st = self._st
        source_changed = source != st.last_source or (
            source == "custom" and custom_rgb != st.last_custom
        )
        if source_changed:
            st.last_source, st.last_custom, st.in_audio = source, custom_rgb, False
            if not st.media_active and st.app_profile is None and source != "ambient":
                self._engine.start_transition("manual_color", base_rgb, base_rgb, now=now)
            self._notify_visual(base_rgb, enabled)
            if enabled and not st.is_off:
                self._apply_static(source, base_rgb, bright=bright, force=True)
        return self._sync_pause_state(enabled, source, base_rgb, bright)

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

    def _log_audio_routing_state(self, audio, in_audio: bool, mode: str) -> None:
        dev_name = getattr(audio, "active_device_name", None)
        is_bt = bool(getattr(audio, "is_bluetooth_device", False))
        if dev_name is not None and dev_name != self._last_audio_device:
            self._last_audio_device = dev_name
            route = "Bluetooth" if is_bt else "Local/Loopback"
            logging.info("Audio routing -> device='%s' (%s)", dev_name, route)

        if mode == "off" or in_audio == self._last_loopback_active:
            return
        self._last_loopback_active = in_audio
        if in_audio:
            logging.info(
                "Loopback audio active -> device='%s' (bluetooth=%s)",
                dev_name or "default",
                is_bt,
            )
        else:
            logging.info(
                "Loopback audio inactive -> device='%s' (bluetooth=%s); pausing pulse.",
                dev_name or "default",
                is_bt,
            )

    @staticmethod
    def _parse_bt_rgb(raw_val, default_rgb: tuple[int, int, int]) -> tuple[int, int, int]:
        if isinstance(raw_val, (list, tuple)) and len(raw_val) == 3:
            try:
                return tuple(max(0, min(255, int(c))) for c in raw_val)  # type: ignore[return-value]
            except (TypeError, ValueError):
                return default_rgb
        return default_rgb

    def _bluetooth_palette_pair(
        self, source: str, base_rgb: tuple[int, int, int], bright: int
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        underlying_p, underlying_s = self._base_source_pair(source, base_rgb)
        acc_p = self._parse_bt_rgb(self.cfg.get("bluetooth_accent_rgb"), BLUETOOTH_ACCENT_RGB)
        acc_s = self._parse_bt_rgb(self.cfg.get("bluetooth_secondary_rgb"), BLUETOOTH_SECONDARY_RGB)
        blended_p = interpolate_hsv_shortest(underlying_p, acc_p, 0.45)
        blended_s = interpolate_hsv_shortest(underlying_s, acc_s, 0.45)
        return apply_contrast_guard(blended_p, blended_s, brightness=bright)

    def _effective_min_glow(self) -> float:
        base_glow = float(self.cfg.get("min_pulse_brightness"))
        if not self._st.bt_audio_active:
            return max(0.0, min(0.85, base_glow))
        raw_bt_glow = self.cfg.get("bluetooth_min_pulse_glow")
        try:
            bt_glow = float(raw_bt_glow) if raw_bt_glow is not None else 0.16
        except (TypeError, ValueError):
            bt_glow = 0.16
        return max(0.0, min(0.85, max(base_glow, bt_glow)))

    def _sync_bluetooth_audio_state(
        self,
        now: float,
        audio,
        in_audio: bool,
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> None:
        is_bt = bool(getattr(audio, "is_bluetooth_device", False))
        should_be_active = bool(in_audio and is_bt)
        st = self._st
        if not should_be_active:
            if st.bt_audio_active:
                st.bt_audio_active = False
                st.bt_audio_pair = None
                fallback = self._base_source_pair(source, base_rgb)
                self._engine.start_transition("bluetooth_audio", fallback[0], fallback[1], now=now)
                self._notify_visual(fallback[0], bool(self.cfg.get("enabled")))
            return

        guarded_pair = self._bluetooth_palette_pair(source, base_rgb, bright)
        if not st.bt_audio_active or guarded_pair != st.bt_audio_pair:
            st.bt_audio_active = True
            st.bt_audio_pair = guarded_pair
            self._engine.start_transition(
                "bluetooth_audio", guarded_pair[0], guarded_pair[1], now=now
            )
            self._notify_visual(guarded_pair[0], bool(self.cfg.get("enabled")))

    def _read_audio_state(self, audio, now: float, mode: str, adaptive: bool):
        with audio.lock:
            last_audio, smooth = audio.last_active, audio.smooth.copy()
            tempo = audio.tempo_score if adaptive else None
            mood = audio.mood_label
        in_audio = (mode != "off") and ((now - last_audio) < SILENCE_HOLD_SECONDS)
        self._log_audio_routing_state(audio, in_audio, mode)
        return (in_audio, smooth, tempo, mood)

    def _emit_pulse_frame(
        self,
        now: float,
        palette_pair: tuple[tuple[int, int, int], tuple[int, int, int]],
        audio_mode: str,
        smooth,
        tempo: float | None,
    ) -> None:
        self._st.in_audio = True
        if now - self._st.send_ts >= (1.0 / TARGET_FPS):
            min_glow = self._effective_min_glow()
            render_audio_frame(self.backend, palette_pair, audio_mode, smooth, min_glow, tempo, now)
            self._st.send_ts = now

    def _apply_non_pulse_output(
        self,
        now: float,
        transitioning: bool,
        palette_pair: tuple[tuple[int, int, int], tuple[int, int, int]],
        source: str,
        base_rgb: tuple[int, int, int],
        bright: int,
    ) -> None:
        st = self._st
        force = st.in_audio or transitioning
        st.in_audio = False
        if force and (now - st.send_ts >= (1.0 / TARGET_FPS) or transitioning):
            self._apply_static(
                source,
                base_rgb,
                bright=(bright if force else None),
                force=force,
                pair_override=palette_pair,
            )
            st.send_ts = now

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
            transitioning = self._engine.is_transitioning
            palette_pair = self._engine.update(now)
            can_pulse = in_audio and (
                source == "wallpaper" or st.media_active or st.bt_audio_active
            )
            if can_pulse:
                self._emit_pulse_frame(now, palette_pair, audio_mode, smooth, tempo)
                return
            self._apply_non_pulse_output(now, transitioning, palette_pair, source, base_rgb, bright)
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

        if not self._sync_source_and_pause(now, enabled, source, custom_rgb, base_rgb, bright):
            return 0.05

        audio_mode = str(self.cfg.get("audio_mode"))
        adaptive = bool(self.cfg.get("adaptive_tempo"))
        in_audio, smooth, tempo, mood = self._read_audio_state(audio, now, audio_mode, adaptive)
        self._sync_bluetooth_audio_state(now, audio, in_audio, source, base_rgb, bright)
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
