import json
import logging
from pathlib import Path
import threading

DEFAULT_CONFIG = {
    "enabled": True,
    "backend": "auto",  # auto/clevo/asus/lenovo/lamparray/openrgb
    "color_source": "wallpaper",  # "wallpaper" (dynamic) or "custom" (static color)
    "custom_color": [0, 180, 255],  # Saved RGB color for Custom Static Color mode
    "custom_swatches": [16777215] * 16,  # 16 custom swatch slots in Windows Color Picker
    "auto_battery_dim": True,  # True = 100% (255) on AC, 50% (128) on Battery
    "hardware_brightness": 255,  # Fixed brightness (0-255) if auto_dim off
    "audio_mode": "duotone",  # "duotone", "analogous", "pulse", "spectrum", or "off"
    "adaptive_tempo": True,  # Auto-adjust pulse speed to song tempo
    "min_pulse_brightness": 0.35,  # Base minimum glow (0.0 to 1.0) between beats
    "idle_timeout_seconds": 120,  # Turn off after N seconds of inactivity (0 = disabled)
    "low_battery_off_percent": 20,  # Turn off on battery at or below this % (0 = disabled)
}


class ConfigManager:
    """Thread-safe persistent settings backed by config.json."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except Exception as exc:
                logging.warning("Failed to parse %s (%s); using defaults.", self.path.name, exc)
        else:
            self.save()

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except Exception as exc:
            logging.warning("Failed to save %s: %s", self.path.name, exc)

    def get(self, key: str):
        with self.lock:
            return self.data.get(key, DEFAULT_CONFIG.get(key))

    def set(self, key: str, value) -> None:
        with self.lock:
            self.data[key] = value
            self.save()
        logging.info("Setting updated -> %s = %r", key, value)

    def update_many(self, updates: dict) -> None:
        with self.lock:
            self.data.update(updates)
            self.save()
        logging.info("Settings updated -> %r", updates)

    def get_custom_rgb(self) -> tuple[int, int, int]:
        raw = self.get("custom_color")
        if isinstance(raw, (list, tuple)) and len(raw) == 3:
            return (
                max(0, min(255, int(raw[0]))),
                max(0, min(255, int(raw[1]))),
                max(0, min(255, int(raw[2]))),
            )
        return (0, 180, 255)
