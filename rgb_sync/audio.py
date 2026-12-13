import ctypes
import logging
import queue
import sys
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


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_CLSID_MMDEVICE_ENUMERATOR = _GUID(
    0xBCDE0395, 0xE52F, 0x467C, (ctypes.c_ubyte * 8)(0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E)
)
_IID_IMMDEVICE_ENUMERATOR = _GUID(
    0xA95664D2, 0x9614, 0x4F35, (ctypes.c_ubyte * 8)(0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6)
)


def _release_com(ptr: ctypes.c_void_p) -> None:
    if not ptr or not ptr.value:
        return
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
    release_fn(ptr)


def _query_default_render_endpoint_id_win32() -> str | None:
    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, 0x0)
    should_uninit = hr_init in (0, 1)
    enum_ptr = ctypes.c_void_p()
    dev_ptr = ctypes.c_void_p()
    id_ptr = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDEVICE_ENUMERATOR),
            None,
            0x17,  # CLSCTX_ALL
            ctypes.byref(_IID_IMMDEVICE_ENUMERATOR),
            ctypes.byref(enum_ptr),
        )
        if hr != 0 or not enum_ptr.value:
            return None
        enum_vt = ctypes.cast(enum_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_default = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
        )(enum_vt[4])
        if get_default(enum_ptr, 0, 0, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
            return None
        dev_vt = ctypes.cast(dev_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_id = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )(dev_vt[5])
        if get_id(dev_ptr, ctypes.byref(id_ptr)) != 0 or not id_ptr.value:
            return None
        return ctypes.wstring_at(id_ptr.value)
    finally:
        if id_ptr.value:
            ole32.CoTaskMemFree(id_ptr)
        _release_com(dev_ptr)
        _release_com(enum_ptr)
        if should_uninit:
            ole32.CoUninitialize()


def get_default_render_endpoint_id() -> str | None:
    """Returns the live Windows WASAPI default render endpoint ID, or None if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        return _query_default_render_endpoint_id_win32()
    except Exception:
        return None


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


def _close_stream(stream) -> None:
    if stream is None:
        return
    try:
        stream.stop_stream()
        stream.close()
    except Exception:
        pass


def _terminate_pyaudio(p) -> None:
    if p is None:
        return
    try:
        p.terminate()
    except Exception:
        pass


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


def _enqueue_frame(frame_queue: queue.Queue, in_data: bytes) -> None:
    if not in_data:
        return
    try:
        frame_queue.put_nowait(in_data)
    except queue.Full:
        try:
            frame_queue.get_nowait()
        except queue.Empty:
            pass
        try:
            frame_queue.put_nowait(in_data)
        except queue.Full:
            pass


def _build_loopback_stream(p: pyaudio.PyAudio, dev: dict, chunk: int):
    rate = int(dev["defaultSampleRate"])
    channels = int(dev["maxInputChannels"])
    freqs = np.fft.rfftfreq(chunk, d=1.0 / rate)
    masks = (
        (freqs >= 20) & (freqs < 150),
        (freqs >= 150) & (freqs < 2000),
        (freqs >= 2000) & (freqs <= 16000),
    )
    frame_queue: queue.Queue[bytes] = queue.Queue(maxsize=4)

    def _on_audio(in_data, _frame_count, _time_info, _status):
        _enqueue_frame(frame_queue, in_data)
        return (None, pyaudio.paContinue)

    dsp = (channels, np.hanning(chunk).astype(np.float32), masks, frame_queue)
    stream = p.open(
        format=pyaudio.paInt16,
        channels=channels,
        rate=rate,
        input=True,
        input_device_index=dev["index"],
        frames_per_buffer=chunk,
        stream_callback=_on_audio,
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
            _close_stream(stream)
            new_stream, dsp, rate = _build_loopback_stream(p, dev, chunk)
            dev_name = str(dev.get("name") or "")
            logging.info("Attached to audio output: %s (%d Hz)", dev_name, rate)
            return (new_stream, key, dev_name, dsp)
        except Exception:
            logging.exception("Failed to resolve or attach WASAPI loopback device.")
            return (None, (None, ""), "", None)

    def _refresh_endpoint(self, p, stream, active_key, active_ep_id, dsp, state: dict):
        live_ep_id = get_default_render_endpoint_id()
        ep_changed = live_ep_id is not None and live_ep_id != active_ep_id
        if p is None or stream is None or ep_changed:
            _close_stream(stream)
            stream = None
            active_key = (None, "")
            _terminate_pyaudio(p)
            p = pyaudio.PyAudio()

        stream, active_key, dev_name, new_dsp = self._sync_device(p, stream, active_key, 1024)
        if stream is None:
            self._set_endpoint_metadata("", (None, ""))
            return (p, None, (None, ""), None, None)

        self._set_endpoint_metadata(dev_name, active_key)
        if new_dsp is not None:
            dsp = new_dsp
            _reset_dsp_state(state)
        return (p, stream, active_key, live_ep_id, dsp)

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
        channels, window, masks, frame_queue = dsp
        adaptive = bool(self.cfg.get("adaptive_tempo")) if self.cfg is not None else True

        try:
            raw = frame_queue.get(timeout=0.1)
        except queue.Empty:
            if hasattr(stream, "is_active") and not stream.is_active():
                raise OSError("Audio loopback stream is no longer active.")
            self._handle_silence(state, adaptive)
            return

        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        if len(samples) != chunk:
            return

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
        p = None
        stream, active_key, active_ep_id, dsp, last_check = None, (None, ""), None, None, 0.0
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
                    p, stream, active_key, active_ep_id, dsp = self._refresh_endpoint(
                        p, stream, active_key, active_ep_id, dsp, state
                    )
                    last_check = now
                if stream is None or dsp is None:
                    time.sleep(0.35)
                    continue
                try:
                    self._step_stream(stream, 1024, dsp, state)
                except Exception as exc:
                    logging.warning("Audio stream interrupted (%s); reconnecting.", exc)
                    _close_stream(stream)
                    stream, active_key, active_ep_id, dsp = None, (None, ""), None, None
                    self._set_endpoint_metadata("", (None, ""))
        finally:
            _close_stream(stream)
            _terminate_pyaudio(p)
