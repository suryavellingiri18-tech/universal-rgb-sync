from collections import deque
import colorsys
import math
import numpy as np


def scale_rgb(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    """Scales an RGB tuple by a 0..1 brightness factor."""
    f = max(0.0, min(1.0, float(factor)))
    return (int(round(rgb[0] * f)), int(round(rgb[1] * f)), int(round(rgb[2] * f)))


def effective_min_glow(base_min_glow: float, tempo_score: float | None) -> float:
    """Adjusts resting brightness floor based on detected song energy."""
    if tempo_score is None:
        return base_min_glow
    if tempo_score >= 0.5:
        t = (tempo_score - 0.5) * 2.0
        energetic_floor = min(base_min_glow, 0.16)
        return base_min_glow + (energetic_floor - base_min_glow) * t
    t = (0.5 - tempo_score) * 2.0
    soothing_floor = max(base_min_glow, 0.58)
    return base_min_glow + (soothing_floor - base_min_glow) * t


def compute_duotone_pulse(
    primary_rgb: tuple[int, int, int],
    secondary_rgb: tuple[int, int, int],
    smooth: np.ndarray,
    min_glow: float,
    tempo_score: float | None = None,
    now: float = 0.0,
) -> tuple[int, int, int]:
    """Blends primary and secondary colors using bass/treble balance and tempo."""
    h1, s1, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in primary_rgb))
    h2, s2, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in secondary_rgb))

    total = float(smooth[0] + smooth[1] + smooth[2])
    if total > 1e-4:
        high_ratio = (0.45 * smooth[1] + 0.55 * smooth[2]) / total
        t = float(np.clip((high_ratio - 0.25) / 0.50, 0.0, 1.0))
    else:
        t = 0.0
    energy = float(min(1.0, 0.65 * smooth[0] + 0.25 * smooth[1] + 0.10 * smooth[2]))

    if tempo_score is not None and tempo_score < 0.35:
        cw = (0.35 - tempo_score) / 0.35
        t = (1.0 - 0.65 * cw) * t + (0.65 * cw) * (0.5 + 0.5 * math.sin(now * 1.15))
        energy = (1.0 - 0.45 * cw) * energy + (0.45 * cw) * (0.5 + 0.5 * math.sin(now * 1.6))

    diff = (h2 - h1 + 0.5) % 1.0 - 0.5
    h = (h1 + diff * t) % 1.0
    s = max(s1 + (s2 - s1) * t, 0.75)

    floor = effective_min_glow(min_glow, tempo_score)
    v = floor + (1.0 - floor) * energy
    r_f, g_f, b_f = colorsys.hsv_to_rgb(h, s, v)
    return (int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))


def compute_analogous_pulse(
    base_rgb: tuple[int, int, int],
    smooth: np.ndarray,
    min_glow: float,
    tempo_score: float | None = None,
    now: float = 0.0,
) -> tuple[int, int, int]:
    """Shifts hue gently around the base color in response to bass/high balance."""
    h0, s0, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in base_rgb))
    balance = float(np.clip(smooth[2] - smooth[0], -1.0, 1.0))
    if tempo_score is not None and tempo_score < 0.35:
        cw = (0.35 - tempo_score) / 0.35
        balance = (1.0 - 0.7 * cw) * balance + (0.7 * cw) * math.sin(now * 1.1)

    h = (h0 + balance * (40.0 / 360.0)) % 1.0
    s = max(s0, 0.78) if s0 > 0.15 else s0
    floor = effective_min_glow(min_glow, tempo_score)
    energy = float(min(1.0, 0.65 * smooth[0] + 0.25 * smooth[1] + 0.10 * smooth[2]))
    v = floor + (1.0 - floor) * energy
    r_f, g_f, b_f = colorsys.hsv_to_rgb(h, s, v)
    return (int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))


def compute_zone_duotone(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    smooth: np.ndarray,
    floor: float,
    tempo: float | None,
    now: float,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Computes independent left/right zone colors for multi-zone keyboards."""
    bass_e = float(min(1.0, smooth[0]))
    high_e = float(min(1.0, 0.45 * smooth[1] + 0.55 * smooth[2]))
    if tempo is not None and tempo < 0.35:
        cw = (0.35 - tempo) / 0.35
        bass_e = (1.0 - 0.5 * cw) * bass_e + (0.5 * cw) * (0.5 + 0.5 * math.sin(now * 1.4))
        high_e = (1.0 - 0.5 * cw) * high_e + (0.5 * cw) * (0.5 + 0.5 * math.sin(now * 1.4 + 1.6))
    return (
        scale_rgb(c1, floor + (1.0 - floor) * bass_e),
        scale_rgb(c2, floor + (1.0 - floor) * high_e),
    )


def render_audio_frame(
    backend,
    pair: tuple[tuple[int, int, int], tuple[int, int, int]],
    mode: str,
    smooth: np.ndarray,
    min_glow: float,
    tempo: float | None,
    now: float,
) -> None:
    """Dispatches one audio-reactive frame to a single-zone or multi-zone backend."""
    c1, c2 = pair
    floor = effective_min_glow(min_glow, tempo)
    if mode == "duotone" and backend.supports_zones:
        left, right = compute_zone_duotone(c1, c2, smooth, floor, tempo, now)
        backend.set_zone_colors(left, right)
    elif mode == "duotone":
        backend.set_color(*compute_duotone_pulse(c1, c2, smooth, min_glow, tempo, now))
    elif mode == "analogous":
        backend.set_color(*compute_analogous_pulse(c1, smooth, min_glow, tempo, now))
    elif mode == "pulse":
        backend.set_color(*scale_rgb(c1, floor + (1.0 - floor) * float(min(1.0, smooth[0]))))
    else:
        r, g, b = (smooth * 255).astype(int)
        backend.set_color(r, g, b)


class TempoEstimator:
    """Tracks spectral flux, onset density, and dynamic crest for song mood."""

    def __init__(self):
        self.prev_spectrum: np.ndarray | None = None
        self.flux_history: deque[float] = deque(maxlen=96)
        self.rms_history: deque[float] = deque(maxlen=96)
        self.onset_times: deque[float] = deque(maxlen=48)
        self.last_onset_time = 0.0
        self.score = 0.50

    def reset(self) -> None:
        self.prev_spectrum = None
        self.flux_history.clear()
        self.rms_history.clear()
        self.onset_times.clear()
        self.score = 0.50

    @property
    def mood(self) -> str:
        if self.score >= 0.62:
            return "Energetic"
        if self.score >= 0.32:
            return "Balanced"
        return "Soothing"

    def update(self, spectrum: np.ndarray, rms: float, t_now: float) -> float:
        prev = self.prev_spectrum
        self.prev_spectrum = spectrum
        if prev is None or prev.shape != spectrum.shape:
            return self.score

        flux_num = float(np.sum(np.maximum(0.0, spectrum - prev)))
        norm_flux = flux_num / (float(np.sum(spectrum)) + 1e-5)
        self.flux_history.append(norm_flux)
        self.rms_history.append(rms)
        if len(self.flux_history) < 12:
            return self.score

        mean_flux = float(np.mean(self.flux_history))
        is_onset = (
            norm_flux > (mean_flux * 1.38)
            and norm_flux > 0.16
            and (t_now - self.last_onset_time) > 0.14
        )
        if is_onset:
            self.onset_times.append(t_now)
            self.last_onset_time = t_now

        while self.onset_times and (t_now - self.onset_times[0]) > 2.5:
            self.onset_times.popleft()

        onsets_per_sec = len(self.onset_times) / 2.5
        p95 = float(np.percentile(self.rms_history, 95))
        crest_ratio = p95 / (float(np.mean(self.rms_history)) + 1e-5)

        flux_comp = float(np.clip((mean_flux - 0.13) / 0.25, 0.0, 1.0))
        onset_comp = float(np.clip((onsets_per_sec - 0.7) / 2.5, 0.0, 1.0))
        crest_comp = float(np.clip((crest_ratio - 1.20) / 1.25, 0.0, 1.0))

        raw_tempo = 0.45 * flux_comp + 0.35 * onset_comp + 0.20 * crest_comp
        self.score = 0.045 * raw_tempo + 0.955 * self.score
        return self.score
