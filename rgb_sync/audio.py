import logging
import threading
import time
import numpy as np
import pyaudiowpatch as pyaudio
from .dsp import TempoEstimator

DEFAULT_SMOOTHING = 0.48
SILENCE_THRESHOLD = 90.0

BLUETOOTH_MARKERS = (
    "bluetooth",
    "hands-free",
    "headset",
    "airpods",
    "galaxy buds",
    "buds",
    "wh-",
    "wf-",
    "bose",
    "jbl",
    "beats",
    "ms-22",
    "ms22",
)


def classify_output_device(device_name: str | None) -> tuple[str, bool]:
    """Normalizes an audio output device label and flags likely Bluetooth endpoints."""
    clean = " ".join(str(device_name or "").split()).strip()
    if not clean:
        return ("Unknown Output", False)
    lower = clean.lower()
    is_bt = any(marker in lower for marker in BLUETOOTH_MARKERS) or lower.endswith(" bt")
    return (clean, is_bt)


def _endpoint_key(dev: dict | None) -> tuple[int | None, str]:
    if not isinstance(dev, dict):
        return (None, "")
    idx = dev.get("index")
    norm_idx = int(idx) if idx is not None else None
    name = str(dev.get("name") or "").strip()
    return (norm_idx, name)


def _find_manual_loopback(p: pyaudio.PyAudio, target_name: str) -> dict | None:
    target_clean = " ".join(target_name.split()).strip().lower()
    if not target_clean:
        return None
    for loopback in p.get_loopback_device_info_generator():
        cand = str(loopback.get("name") or "").strip()
        cand_lower = cand.lower()
        if cand_lower == target_clean or target_clean in cand_lower:
            return loopback
    return None


def _resolve_auto_loopback(p: pyaudio.PyAudio) -> dict:
    if hasattr(p, "get_default_wasapi_loopback"):
        return p.get_default_wasapi_loopback()
    wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    default_speakers = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
    if default_speakers.get("isLoopbackDevice"):
        return default_speakers
    for loopback in p.get_loopback_device_info_generator():
        if default_speakers["name"] in loopback["name"]:
            return loopback
    raise RuntimeError("No WASAPI loopback device found.")


def get_default_loopback(p: pyaudio.PyAudio, cfg=None) -> dict:
    """Finds the active Windows WASAPI loopback device for the selected or default output."""
    if cfg and str(cfg.get("audio_endpoint_mode") or "auto").strip().lower() == "manual":
        preferred = str(cfg.get("audio_endpoint_name") or "").strip()
        manual_dev = _find_manual_loopback(p, preferred)
        if manual_dev is not None:
            return manual_dev
    return _resolve_auto_loopback(p)


def _smooth_bands(
    target: np.ndarray,
    current: np.ndarray,
    adaptive: bool,
    score: float,
) -> np.ndarray:
    if not adaptive:
        return DEFAULT_SMOOTHING * target + (1.0 - DEFAULT_SMOOTHING) * current
    attack = 0.09 + 0.68 * (score**1.2)
    release = 0.05 + 0.42 * (score**1.2)
    alpha = np.where(target >= current, attack, release).astype(np.float32)
    return alpha * target + (1.0 - alpha) * current


def _band_means(spectrum: np.ndarray, masks: tuple) -> np.ndarray:
    return np.array(
        [np.mean(spectrum[m]) if np.any(m) else 0.0 for m in masks],
        dtype=np.float32,
    )


def _reset_dsp_state(state: dict) -> None:
    state["peaks"] = np.array([500.0, 300.0, 150.0], dtype=np.float32)
    state["smooth"] = np.zeros(3, dtype=np.float32)
    state["tempo"].reset()
    state["active"] = 0
    state["silent"] = 0


def _build_loopback_stream(p: pyaudio.PyAudio, dev: dict, chunk: int):
    rate = int(dev["defaultSampleRate"])
    channels = int(dev["maxInputChannels"])
    freqs = np.fft.rfftfreq(chunk, d=1.0 / rate)
    masks = (
        (freqs >= 20) & (freqs < 150),
        (freqs >= 150) & (freqs < 2000),
        (freqs >= 2000) & (freqs <= 16000),
    )
    dsp = (channels, np.hanning(chunk).astype(np.float32), masks)
    stream = p.open(
        format=pyaudio.paInt16,
        channels=channels,
        rate=rate,
        input=True,
        input_device_index=dev["index"],
        frames_per_buffer=chunk,
    )
    return stream, dsp, rate


class AudioMonitor(threading.Thread):
    """Non-blocking WASAPI loopback FFT capture thread."""

    def __init__(self, stop_event: threading.Event, cfg=None):
        super().__init__(daemon=True)
        self.stop_event = stop_event
        self.cfg = cfg
        self.lock = threading.Lock()
        self.last_active = 0.0
        self.smooth = np.zeros(3, dtype=np.float32)
        self.tempo_score = 0.50
        self.mood_label = "Balanced"
        self.active_device_name = "Unknown Output"
        self.is_bluetooth_device = False
        self.loopback_active = False
        self._current_device_name = ""
        self._current_endpoint_key: tuple[int | None, str] = (None, "")

    def _set_endpoint_metadata(
        self, device_name: str, endpoint_key: tuple[int | None, str]
    ) -> None:
        clean_name, is_bt = classify_output_device(device_name)
        with self.lock:
            self._current_device_name = clean_name
            self._current_endpoint_key = endpoint_key
            self.active_device_name = clean_name
            self.is_bluetooth_device = is_bt
            if not clean_name or clean_name == "Unknown Output":
                self.loopback_active = False

    def _sync_device(
        self,
        p: pyaudio.PyAudio,
        stream,
        active_key: tuple[int | None, str],
        chunk: int,
    ):
        try:
            dev = get_default_loopback(p, self.cfg)
            key = _endpoint_key(dev)
            if key == active_key and stream is not None:
                return (stream, key, str(dev.get("name") or ""), None)
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            new_stream, dsp, rate = _build_loopback_stream(p, dev, chunk)
            dev_name = str(dev.get("name") or "")
            logging.info("Attached to audio output: %s (%d Hz)", dev_name, rate)
            return (new_stream, key, dev_name, dsp)
        except Exception:
            return (None, (None, ""), "", None)

    def _publish(
        self,
        smooth: np.ndarray,
        tempo: TempoEstimator,
        active_ts: float | None = None,
    ) -> None:
        with self.lock:
            if active_ts is not None:
                self.last_active = active_ts
            self.smooth = smooth.copy()
            self.tempo_score = tempo.score
            self.mood_label = tempo.mood
            self.loopback_active = active_ts is not None
            if self._current_device_name:
                clean_name, is_bt = classify_output_device(self._current_device_name)
                self.active_device_name = clean_name
                self.is_bluetooth_device = is_bt

    def _handle_silence(self, state: dict, adaptive: bool) -> None:
        tempo: TempoEstimator = state["tempo"]
        state["active"] = 0
        state["silent"] += 1
        decay = 0.88 if (adaptive and tempo.score < 0.35) else 0.78
        state["smooth"] *= decay
        if state["silent"] >= 75:
            tempo.reset()
        self._publish(state["smooth"], tempo)

    def _step_stream(self, stream, chunk: int, dsp, state: dict) -> None:
        channels, window, masks = dsp
        adaptive = bool(self.cfg.get("adaptive_tempo")) if self.cfg is not None else True

        raw = stream.read(chunk, exception_on_overflow=False)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)

        rms = float(np.sqrt(np.mean(samples**2)))
        if rms < SILENCE_THRESHOLD:
            self._handle_silence(state, adaptive)
            return

        state["silent"] = 0
        state["active"] += 1
        if state["active"] < 3:
            return

        t_now = time.perf_counter()
        spectrum = np.abs(np.fft.rfft(samples * window))
        tempo: TempoEstimator = state["tempo"]
        score = tempo.update(spectrum, rms, t_now)
        bands = _band_means(spectrum, masks)
        state["peaks"] = np.maximum(np.maximum(bands, state["peaks"] * 0.992), 100.0)
        target = np.clip(bands / state["peaks"], 0.0, 1.0) ** 1.35
        state["smooth"] = _smooth_bands(target, state["smooth"], adaptive, score)
        self._publish(state["smooth"], tempo, active_ts=t_now)

    def run(self) -> None:
        p = pyaudio.PyAudio()
        stream, active_key, dsp, last_check = None, (None, ""), None, 0.0
        state = {
            "peaks": np.array([500.0, 300.0, 150.0], dtype=np.float32),
            "smooth": np.zeros(3, dtype=np.float32),
            "tempo": TempoEstimator(),
            "active": 0,
            "silent": 0,
        }
        try:
            while not self.stop_event.is_set():
                now = time.perf_counter()
                if now - last_check >= 2.5 or stream is None:
                    stream, active_key, dev_name, new_dsp = self._sync_device(
                        p, stream, active_key, 1024
                    )
                    self._set_endpoint_metadata(dev_name, active_key)
                    if new_dsp is not None:
                        dsp = new_dsp
                        state["tempo"].prev_spectrum = None
                    last_check = now
                if stream is None or dsp is None:
                    time.sleep(0.35)
                    continue
                try:
                    self._step_stream(stream, 1024, dsp, state)
                except Exception as exc:
                    logging.warning("Audio stream interrupted (%s); reconnecting.", exc)
                    stream, active_key, dsp = None, (None, ""), None
                    self._set_endpoint_metadata("", (None, ""))
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            p.terminate()
