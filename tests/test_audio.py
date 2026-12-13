import threading
import unittest
from unittest.mock import patch

import numpy as np

from rgb_sync import audio as audio_mod


class _FakeStream:
    def __init__(self, dev_name: str, active: bool = True, callback=None):
        self.dev_name = dev_name
        self._active = active
        self.callback = callback
        self.closed = False

    def is_active(self) -> bool:
        return self._active and not self.closed

    def push_silence(self, chunk: int = 1024) -> None:
        if self.callback is not None:
            self.callback(np.zeros(chunk * 2, dtype=np.int16).tobytes(), chunk, {}, 0)

    def stop_stream(self) -> None:
        self._active = False

    def close(self) -> None:
        self.closed = True
        self._active = False


class _FakeOSAudioEnv:
    """Simulates Windows WASAPI where each PyAudio() snapshots devices at init time."""

    def __init__(self, initial_default: dict, initial_ep_id: str):
        self.current_default = dict(initial_default)
        self.current_ep_id = initial_ep_id
        self.fail_open_for_names: set[str] = set()
        self.inactive_for_names: set[str] = set()
        self.silent_no_frames_for_names: set[str] = set()
        self.pyaudio_inits = 0
        self.opened_streams: list[_FakeStream] = []

    def make_pyaudio(self):
        self.pyaudio_inits += 1
        snapshot = dict(self.current_default) if self.current_default is not None else None
        env = self

        class _SnapshotPyAudio:
            def __init__(self):
                self._snapshot = snapshot
                self.terminated = False

            def get_default_wasapi_loopback(self):
                if self._snapshot is None:
                    raise RuntimeError("No WASAPI loopback device found.")
                return dict(self._snapshot)

            def open(self, **kwargs):
                dev_name = self._snapshot["name"]
                if dev_name in env.fail_open_for_names:
                    raise OSError(f"Cannot open loopback for {dev_name}")
                cb = kwargs.get("stream_callback")
                active = dev_name not in env.inactive_for_names
                stream = _FakeStream(dev_name, active=active, callback=cb)
                if dev_name not in env.silent_no_frames_for_names and active:
                    stream.push_silence()
                env.opened_streams.append(stream)
                return stream

            def terminate(self):
                self.terminated = True

        return _SnapshotPyAudio()


REALTEK = {
    "index": 1,
    "name": "Speakers (Realtek(R) Audio) [Loopback]",
    "defaultSampleRate": 48000.0,
    "maxInputChannels": 2,
    "isLoopbackDevice": True,
}
MS22 = {
    "index": 5,
    "name": "Headphones (MS-22) [Loopback]",
    "defaultSampleRate": 44100.0,
    "maxInputChannels": 2,
    "isLoopbackDevice": True,
}


class TestAudioEndpointRecovery(unittest.TestCase):
    def _run_monitor(self, env: _FakeOSAudioEnv, clock_fn):
        stop = threading.Event()
        mon = audio_mod.AudioMonitor(stop, cfg=None)
        with (
            patch.object(audio_mod.pyaudio, "PyAudio", side_effect=env.make_pyaudio),
            patch.object(
                audio_mod,
                "get_default_render_endpoint_id",
                side_effect=lambda: env.current_ep_id,
            ),
            patch.object(audio_mod.time, "perf_counter", side_effect=lambda: clock_fn(stop)),
            patch.object(audio_mod.time, "sleep", return_value=None),
        ):
            mon.run()
        return mon

    def test_laptop_speakers_active_attaches_realtek(self) -> None:
        env = _FakeOSAudioEnv(REALTEK, "ep-realtek")
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if calls[0] >= 3:
                stop.set()
            return calls[0] * 0.5

        mon = self._run_monitor(env, clock_fn)
        self.assertEqual(mon.active_device_name, REALTEK["name"])
        self.assertFalse(mon.is_bluetooth_device)
        self.assertEqual(len(env.opened_streams), 1)

    def test_bluetooth_connected_before_launch_attaches_ms22(self) -> None:
        env = _FakeOSAudioEnv(MS22, "ep-ms22")
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if calls[0] >= 3:
                stop.set()
            return calls[0] * 0.5

        mon = self._run_monitor(env, clock_fn)
        self.assertEqual(mon.active_device_name, MS22["name"])
        self.assertTrue(mon.is_bluetooth_device)
        self.assertEqual(len(env.opened_streams), 1)

    def test_silent_realtek_stream_still_switches_to_bluetooth(self) -> None:
        """Even when Realtek delivers zero loopback frames, run() switches to MS-22."""
        env = _FakeOSAudioEnv(REALTEK, "ep-realtek")
        env.silent_no_frames_for_names.add(REALTEK["name"])
        ticks = iter([0.0, 0.2, 3.0, 3.2, 6.0])
        now_val = [0.0]

        def clock_fn(stop: threading.Event) -> float:
            try:
                now_val[0] = next(ticks)
            except StopIteration:
                stop.set()
            if len(env.opened_streams) == 1 and env.current_ep_id == "ep-realtek":
                env.current_default = dict(MS22)
                env.current_ep_id = "ep-ms22"
            if len(env.opened_streams) >= 2:
                stop.set()
            return now_val[0]

        mon = self._run_monitor(env, clock_fn)
        self.assertEqual(mon.active_device_name, MS22["name"])
        self.assertTrue(mon.is_bluetooth_device)
        self.assertGreaterEqual(env.pyaudio_inits, 2)

    def test_bluetooth_disconnects_and_reconnects_recovers_both_ways(self) -> None:
        env = _FakeOSAudioEnv(MS22, "ep-ms22")
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if calls[0] == 2:
                env.current_default = dict(REALTEK)
                env.current_ep_id = "ep-realtek"
            elif calls[0] == 3:
                env.current_default = dict(MS22)
                env.current_ep_id = "ep-ms22"
            elif calls[0] >= 4:
                stop.set()
            return calls[0] * 3.0

        mon = self._run_monitor(env, clock_fn)
        attached = [s.dev_name for s in env.opened_streams]
        self.assertEqual(attached, [MS22["name"], REALTEK["name"], MS22["name"]])
        self.assertEqual(mon.active_device_name, MS22["name"])
        self.assertTrue(mon.is_bluetooth_device)

    def test_inactive_stream_recovers_to_new_default_endpoint(self) -> None:
        env = _FakeOSAudioEnv(MS22, "ep-ms22")
        env.inactive_for_names.add(MS22["name"])
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if len(env.opened_streams) == 1:
                env.current_default = dict(REALTEK)
                env.current_ep_id = "ep-realtek"
            if len(env.opened_streams) >= 2 and calls[0] >= 3:
                stop.set()
            return calls[0] * 0.5

        with self.assertLogs(level="WARNING"):
            mon = self._run_monitor(env, clock_fn)

        self.assertTrue(env.opened_streams[0].closed)
        self.assertEqual(mon.active_device_name, REALTEK["name"])
        self.assertFalse(mon.is_bluetooth_device)

    def test_bluetooth_open_failure_does_not_keep_capturing_realtek(self) -> None:
        env = _FakeOSAudioEnv(REALTEK, "ep-realtek")
        env.fail_open_for_names.add(MS22["name"])
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if calls[0] == 2:
                env.current_default = dict(MS22)
                env.current_ep_id = "ep-ms22"
            if calls[0] >= 5:
                stop.set()
            return calls[0] * 3.0

        with self.assertLogs(level="ERROR") as logs:
            mon = self._run_monitor(env, clock_fn)

        self.assertTrue(any("Failed to resolve or attach" in msg for msg in logs.output))
        self.assertTrue(env.opened_streams[0].closed)
        self.assertEqual(mon.active_device_name, "Unknown Output")
        self.assertFalse(mon.is_bluetooth_device)

    def test_silence_keeps_monitor_operational_and_metadata_intact(self) -> None:
        env = _FakeOSAudioEnv(MS22, "ep-ms22")
        env.silent_no_frames_for_names.add(MS22["name"])
        calls = [0]

        def clock_fn(stop: threading.Event) -> float:
            calls[0] += 1
            if calls[0] >= 3:
                stop.set()
            return calls[0] * 0.2

        mon = self._run_monitor(env, clock_fn)
        self.assertEqual(mon.active_device_name, MS22["name"])
        self.assertTrue(mon.is_bluetooth_device)
        self.assertFalse(mon.loopback_active)


if __name__ == "__main__":
    unittest.main()
