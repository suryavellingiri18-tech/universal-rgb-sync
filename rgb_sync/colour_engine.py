import colorsys
from dataclasses import dataclass
from typing import Callable

DEFAULT_TRANSITION_DURATIONS: dict[str, float] = {
    "wallpaper_changed": 1.2,
    "music_changed": 0.9,
    "media_paused": 1.5,
    "app_changed": 0.7,
    "manual_color": 0.25,
    "ambient_changed": 0.45,
    "bluetooth_audio": 0.45,
}

RGB = tuple[int, int, int]


def clamp_rgb(rgb: tuple[int, int, int]) -> RGB:
    """Clamps each channel to integer 0..255."""
    return (
        max(0, min(255, int(rgb[0]))),
        max(0, min(255, int(rgb[1]))),
        max(0, min(255, int(rgb[2]))),
    )


def interpolate_hsv_shortest(c1: RGB, c2: RGB, t: float) -> RGB:
    """Interpolates between two RGB colors using shortest-arc hue wraparound in HSV."""
    p1 = clamp_rgb(c1)
    p2 = clamp_rgb(c2)
    alpha = max(0.0, min(1.0, float(t)))
    if alpha <= 0.0:
        return p1
    if alpha >= 1.0:
        return p2

    h1, s1, v1 = colorsys.rgb_to_hsv(*(ch / 255.0 for ch in p1))
    h2, s2, v2 = colorsys.rgb_to_hsv(*(ch / 255.0 for ch in p2))

    # When either endpoint is achromatic, keep the other hue to avoid 0-hue jumps.
    if s1 <= 1e-4 and s2 > 1e-4:
        h1 = h2
    elif s2 <= 1e-4 and s1 > 1e-4:
        h2 = h1

    delta_h = ((h2 - h1 + 0.5) % 1.0) - 0.5
    h = (h1 + delta_h * alpha) % 1.0
    s = s1 + (s2 - s1) * alpha
    v = v1 + (v2 - v1) * alpha

    r_f, g_f, b_f = colorsys.hsv_to_rgb(h, s, v)
    return clamp_rgb((int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255))))


def _guard_single_color(rgb: RGB, brightness: int, max_val: float) -> RGB:
    clean = clamp_rgb(rgb)
    h, s, v = colorsys.rgb_to_hsv(*(ch / 255.0 for ch in clean))
    bright_factor = max(0.15, min(1.0, brightness / 255.0))
    # Gentle brightness adaptation: avoids harsh glare at 100% and keeps hue readable when dimmed.
    target_v = min(max_val, v * (0.72 + 0.28 * bright_factor))
    guarded_s = min(s, 0.90)
    r_f, g_f, b_f = colorsys.hsv_to_rgb(h, guarded_s, target_v)
    return clamp_rgb((int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255))))


def _hue_distance(h_a: float, h_b: float) -> float:
    return abs(((h_b - h_a + 0.5) % 1.0) - 0.5)


def apply_contrast_guard(
    primary: RGB,
    secondary: RGB | None = None,
    brightness: int = 255,
    max_value: float = 0.88,
    min_hue_delta: float = 0.10,
) -> tuple[RGB, RGB]:
    """Guards against harsh glare and low-contrast zone pairs while preserving hue identity."""
    p_guarded = _guard_single_color(primary, brightness, max_value)
    raw_sec = secondary if secondary is not None else primary
    s_guarded = _guard_single_color(raw_sec, brightness, max_value)

    hp, sp, vp = colorsys.rgb_to_hsv(*(ch / 255.0 for ch in p_guarded))
    hs, ss, vs = colorsys.rgb_to_hsv(*(ch / 255.0 for ch in s_guarded))

    hue_close = _hue_distance(hp, hs) < min_hue_delta and sp > 0.15 and ss > 0.15
    val_close = abs(vp - vs) < 0.16 and abs(sp - ss) < 0.15

    if hue_close or val_close:
        shifted_h = (hp + min_hue_delta) % 1.0
        shifted_v = max(0.25, min(max_value, vp * 0.72 if vp > 0.45 else min(max_value, vp + 0.25)))
        r_f, g_f, b_f = colorsys.hsv_to_rgb(shifted_h, max(ss, 0.55), shifted_v)
        s_guarded = clamp_rgb((int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255))))

    return (p_guarded, s_guarded)


@dataclass
class _ActiveTransition:
    start_pair: tuple[RGB, RGB]
    target_pair: tuple[RGB, RGB]
    start_ts: float
    duration: float


class ColourTransitionEngine:
    """Manages smooth HSV color transitions with event replacement and cancellation."""

    def __init__(
        self,
        initial_pair: tuple[RGB, RGB] = ((52, 167, 220), (36, 118, 178)),
        durations: dict[str, float] | None = None,
    ):
        self._current_pair: tuple[RGB, RGB] = (
            clamp_rgb(initial_pair[0]),
            clamp_rgb(initial_pair[1]),
        )
        self._transition: _ActiveTransition | None = None
        self._durations: dict[str, float] = dict(DEFAULT_TRANSITION_DURATIONS)
        if durations:
            for k, v in durations.items():
                self._durations[str(k)] = max(0.0, float(v))

    @property
    def current_pair(self) -> tuple[RGB, RGB]:
        return self._current_pair

    @property
    def is_transitioning(self) -> bool:
        return self._transition is not None

    def set_durations(self, durations: dict[str, float]) -> None:
        for k, v in durations.items():
            self._durations[str(k)] = max(0.0, float(v))

    def cancel(self, snap_to_current: bool = True) -> tuple[RGB, RGB]:
        """Cancels any active transition; optionally keeps interpolated progress so far."""
        if self._transition is not None and not snap_to_current:
            self._current_pair = self._transition.start_pair
        self._transition = None
        return self._current_pair

    def start_transition(
        self,
        event: str,
        target_primary: RGB,
        target_secondary: RGB | None,
        now: float,
        duration_override: float | None = None,
    ) -> tuple[RGB, RGB]:
        """Starts or replaces an in-flight transition cleanly for a new context event."""
        # Materialize current interpolated value before replacing an active transition.
        current_now = self.update(now)
        t_prim = clamp_rgb(target_primary)
        t_sec = clamp_rgb(target_secondary if target_secondary is not None else target_primary)

        duration = (
            max(0.0, float(duration_override))
            if duration_override is not None
            else self._durations.get(event, 0.8)
        )

        if duration <= 1e-6 or (current_now == (t_prim, t_sec)):
            self._transition = None
            self._current_pair = (t_prim, t_sec)
            return self._current_pair

        self._current_pair = current_now
        self._transition = _ActiveTransition(
            start_pair=current_now,
            target_pair=(t_prim, t_sec),
            start_ts=float(now),
            duration=duration,
        )
        return self._current_pair

    def update(self, now: float) -> tuple[RGB, RGB]:
        """Advances active transition to `now` and returns (primary, secondary)."""
        tr = self._transition
        if tr is None:
            return self._current_pair

        elapsed = max(0.0, float(now) - tr.start_ts)
        if elapsed >= tr.duration:
            self._current_pair = tr.target_pair
            self._transition = None
            return self._current_pair

        progress = elapsed / tr.duration
        p_col = interpolate_hsv_shortest(tr.start_pair[0], tr.target_pair[0], progress)
        s_col = interpolate_hsv_shortest(tr.start_pair[1], tr.target_pair[1], progress)
        self._current_pair = (p_col, s_col)
        return self._current_pair

    def step_with_clock(self, clock: Callable[[], float]) -> tuple[RGB, RGB]:
        """Convenience step helper using an injectable clock callable."""
        return self.update(clock())
