from dataclasses import dataclass
import logging
from typing import Protocol
from PIL import Image
from .colour_engine import apply_contrast_guard
from .media_intelligence import _quantize_candidates, _select_distinct_palette

RGB = tuple[int, int, int]
ColorPair = tuple[RGB, RGB]


class ScreenFrameProvider(Protocol):
    """Injectable screen frame source returning a short-lived PIL Image or None."""

    def __call__(self) -> Image.Image | None:
        """Captures a single in-memory frame without persisting to disk."""


@dataclass(frozen=True)
class AmbientCaptureConfig:
    """Opt-in configuration and lifecycle guardrails for screen ambient sampling."""

    enabled: bool = False
    poll_interval_s: float = 0.15
    sample_width: int = 64
    sample_height: int = 36
    pause_on_battery_saver: bool = True
    min_battery_percent: int = 20


@dataclass(frozen=True)
class AmbientGateState:
    """Controller/power state evaluated before invoking ScreenFrameProvider."""

    color_source: str = "wallpaper"
    active: bool = True
    sleeping: bool = False
    suspended: bool = False
    battery_saver: bool = False
    on_ac: bool = True
    battery_percent: int = 100
    brightness: int = 200


def _is_capture_permitted(cfg: AmbientCaptureConfig, gate: AmbientGateState) -> bool:
    if not cfg.enabled or gate.color_source != "ambient":
        return False
    if not gate.active or gate.sleeping or gate.suspended:
        return False
    if cfg.pause_on_battery_saver and gate.battery_saver:
        return False
    if not gate.on_ac and gate.battery_percent < cfg.min_battery_percent:
        return False
    return True


def _extract_guarded_pair(
    frame: Image.Image, width: int, height: int, brightness: int
) -> ColorPair | None:
    w = max(8, int(width))
    h = max(8, int(height))
    try:
        resized = frame.convert("RGB").resize((w, h), Image.Resampling.BILINEAR)
        try:
            candidates = _quantize_candidates(resized)
            primary, secondary, _ambient = _select_distinct_palette(candidates)
            return apply_contrast_guard(primary, secondary, brightness=brightness)
        finally:
            resized.close()
    finally:
        frame.close()


class AmbientCaptureEngine:
    """Opt-in, rate-limited ambient palette generator with strict privacy boundaries."""

    def __init__(
        self,
        frame_provider: ScreenFrameProvider | None = None,
        config: AmbientCaptureConfig | None = None,
    ):
        self._provider = frame_provider
        self._config = config if config is not None else AmbientCaptureConfig()
        self._last_poll_ts: float | None = None
        self._last_pair: ColorPair | None = None

    @property
    def config(self) -> AmbientCaptureConfig:
        return self._config

    @property
    def last_pair(self) -> ColorPair | None:
        return self._last_pair

    def configure(self, config: AmbientCaptureConfig) -> None:
        self._config = config

    def reset_schedule(self, now: float | None = None) -> None:
        """Resets poll anchor on resume so inactive/sleep gaps never cause burst captures."""
        self._last_poll_ts = float(now) if now is not None else None

    def poll(self, now: float, gate: AmbientGateState) -> ColorPair | None:
        """Returns a new guarded (primary, secondary) pair on `ambient_changed`, else None."""
        if not _is_capture_permitted(self._config, gate) or self._provider is None:
            self.reset_schedule(now)
            return None

        ts = float(now)
        interval = max(0.05, float(self._config.poll_interval_s))
        if self._last_poll_ts is not None and (ts - self._last_poll_ts) < interval:
            return None
        self._last_poll_ts = ts

        try:
            frame = self._provider()
        except Exception as exc:
            logging.debug("Ambient frame capture skipped (%s).", exc)
            return None

        if frame is None:
            return None

        try:
            pair = _extract_guarded_pair(
                frame,
                self._config.sample_width,
                self._config.sample_height,
                gate.brightness,
            )
        except Exception as exc:
            logging.debug("Ambient palette extraction skipped (%s).", exc)
            return None

        if pair is None or pair == self._last_pair:
            return None
        self._last_pair = pair
        return pair
