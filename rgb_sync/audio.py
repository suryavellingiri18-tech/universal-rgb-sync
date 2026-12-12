import logging
import threading
import time
import numpy as np
import pyaudiowpatch as pyaudio
from .dsp import TempoEstimator

DEFAULT_SMOOTHING = 0.48
SILENCE_THRESHOLD = 90.0


def get_default_loopback(p: pyaudio.PyAudio) -> dict:
    """Finds the active Windows WASAPI loopback device for the default output."""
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


class AudioMonitor(threading.Thread):
    def record_output_device(self, device_name: str | None) -> None:
        """Logs when the active audio output device changes, highlighting Bluetooth."""
        clean, is_bt = classify_output_device(device_name)
        with self.lock:
            changed = (clean != self.active_device_name) or (is_bt != self.is_bluetooth_device)
            self.active_device_name = clean
            self.is_bluetooth_device = is_bt
        if changed:
            route_tag = "Bluetooth" if is_bt else "Standard"
            logging.info("Audio output device -> '%s' [%s]", clean, route_tag)

    def mark_loopback_active(self, active: bool) -> None:
        """Logs once when loopback audio transitions between active and inactive."""
        with self.lock:
            changed = active != self.loopback_active
            self.loopback_active = active
            dev = self.active_device_name
            is_bt = self.is_bluetooth_device
        if not changed:
            return
        if active:
            logging.info("Loopback audio active on '%s' (bluetooth=%s)", dev, is_bt)
        else:
            logging.info("Loopback audio inactive on '%s' (bluetooth=%s)", dev, is_bt)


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

    @staticmethod
    def _sync_device(p: pyaudio.PyAudio, stream, active_name: str, chunk: int):
        try:
            dev = get_default_loopback(p)
            if dev["name"] == active_name and stream is not None:
                return (stream, active_name, None)
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            rate = int(dev["defaultSampleRate"])
            channels = int(dev["maxInputChannels"])
            freqs = np.fft.rfftfreq(chunk, d=1.0 / rate)
            masks = (
                (freqs >= 20) & (freqs < 150),
                (freqs >= 150) & (freqs < 2000),
                (freqs >= 2000) & (freqs <= 16000),
            )
            dsp = (channels, np.hanning(chunk).astype(np.float32), masks)
            new_stream = p.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=dev["index"],
                frames_per_buffer=chunk,
            )
            logging.info("Attached to audio output: %s (%d Hz)", dev["name"], rate)
            return (new_stream, dev["name"], dsp)
        except Exception:
            return (None, "", None)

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
        self.active_device_name = "Unknown Output"
        self.is_bluetooth_device = False
        self.loopback_active = False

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
        stream, active_name, dsp, last_check = None, "", None, 0.0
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
                    stream, active_name, new_dsp = self._sync_device(p, stream, active_name, 1024)
                    if new_dsp is not None:
                        dsp = new_dsp
                        state["tempo"].prev_spectrum = None
                    last_check = now
                if stream is None or dsp is None:
                    time.sleep(0.5)
                    continue
                try:
                    self._step_stream(stream, 1024, dsp, state)
                except Exception as exc:
                    logging.warning("Audio stream interrupted (%s); reconnecting.", exc)
                    stream, active_name = None, ""
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            p.terminate()


BLUETOOTH_MARKERS = ("bluetooth", "hands-free", "headset", "buds", "airpods", "bt ")


def classify_output_device(device_name: str | None) -> tuple[str, bool]:
    """Normalizes an audio output device label and flags likely Bluetooth endpoints."""
    clean = " ".join(str(device_name or "").split()).strip()
    if not clean:
        return ("Unknown Output", False)
    lower = clean.lower()
    is_bt = any(marker in lower for marker in BLUETOOTH_MARKERS) or lower.endswith(" bt")
    return (clean, is_bt)
