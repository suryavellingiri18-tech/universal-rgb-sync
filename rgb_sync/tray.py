import logging
import os
from pathlib import Path
import threading
import time
from PIL import Image, ImageDraw
from .color_picker import open_native_color_picker
from .config import ConfigManager
from .controller import RGBController

try:
    import pystray

    HAS_PYSTRAY = True
except ImportError:
    pystray = None
    HAS_PYSTRAY = False


def render_tray_icon(accent_rgb: tuple[int, int, int], enabled: bool = True) -> Image.Image:
    """Renders a 64x64 rounded keycap icon tinted to the active RGB color."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    ring_color = (*accent_rgb, 255) if enabled else (110, 115, 125, 255)
    core_color = (22, 25, 32, 245)

    draw.rounded_rectangle([4, 4, 60, 60], radius=14, fill=ring_color)
    draw.rounded_rectangle([10, 10, 54, 54], radius=10, fill=core_color)
    draw.rounded_rectangle([18, 27, 46, 37], radius=5, fill=ring_color)
    return img


class TrayApp:
    """Manages the Windows system tray icon and live configuration menu."""

    def __init__(
        self,
        cfg: ConfigManager,
        controller: RGBController,
        log_path: Path,
        stop_event: threading.Event,
    ):
        self.cfg = cfg
        self.controller = controller
        self.log_path = log_path
        self.stop_event = stop_event
        self.picker_lock = threading.Lock()
        self.icon = None

    def update_icon(self, rgb: tuple[int, int, int], enabled: bool) -> None:
        if self.icon is not None:
            try:
                self.icon.icon = render_tray_icon(rgb, enabled)
            except Exception:
                pass

    def _radio_item(self, label: str, key: str, value):
        def _on_click(icon, item):
            self.cfg.set(key, value)
            icon.update_menu()

        return pystray.MenuItem(
            label,
            _on_click,
            checked=lambda item: self.cfg.get(key) == value,
            radio=True,
        )

    def _toggle_opt(self, key: str):
        def _on_click(icon, item):
            new_val = not bool(self.cfg.get(key))
            self.cfg.set(key, new_val)
            if key == "enabled":
                icon.icon = render_tray_icon(self.controller.active_accent, new_val)
            icon.update_menu()

        return _on_click

    def _use_wallpaper(self, icon, item) -> None:
        self.cfg.set("color_source", "wallpaper")
        icon.icon = render_tray_icon(
            self.controller.wallpaper_accent, bool(self.cfg.get("enabled"))
        )
        icon.update_menu()

    def _use_custom(self, icon, item) -> None:
        self.cfg.set("color_source", "custom")
        icon.icon = render_tray_icon(self.cfg.get_custom_rgb(), bool(self.cfg.get("enabled")))
        icon.update_menu()

    def _run_color_dialog(self, icon) -> None:
        try:
            picked, swatches = open_native_color_picker(
                self.cfg.get_custom_rgb(), self.cfg.get("custom_swatches")
            )
            if picked is not None:
                self.cfg.update_many(
                    {
                        "color_source": "custom",
                        "custom_color": list(picked),
                        "custom_swatches": swatches,
                    }
                )
                icon.icon = render_tray_icon(picked, bool(self.cfg.get("enabled")))
            else:
                self.cfg.set("custom_swatches", swatches)
            icon.update_menu()
        except Exception as exc:
            logging.exception("Color picker dialog failed: %s", exc)
        finally:
            self.picker_lock.release()

    def _pick_custom_color(self, icon, item) -> None:
        if self.picker_lock.acquire(blocking=False):
            threading.Thread(target=self._run_color_dialog, args=(icon,), daemon=True).start()

    def _fixed_brightness_item(self, label: str, level: int):
        def _on_click(icon, item):
            self.cfg.update_many({"auto_battery_dim": False, "hardware_brightness": level})
            icon.update_menu()

        def _is_checked(item) -> bool:
            return (not bool(self.cfg.get("auto_battery_dim"))) and int(
                self.cfg.get("hardware_brightness")
            ) == level

        return pystray.MenuItem(label, _on_click, checked=_is_checked, radio=True)

    def _glow_item(self, label: str, value: float):
        def _on_click(icon, item):
            self.cfg.set("min_pulse_brightness", value)
            icon.update_menu()

        def _is_checked(item) -> bool:
            return abs(float(self.cfg.get("min_pulse_brightness")) - value) < 0.01

        return pystray.MenuItem(label, _on_click, checked=_is_checked, radio=True)

    def _custom_label(self, item) -> str:
        r, g, b = self.cfg.get_custom_rgb()
        return f"Custom Static Color (#{r:02X}{g:02X}{b:02X})"

    def _open_log(self, icon, item) -> None:
        if self.log_path.exists():
            os.startfile(str(self.log_path))

    def _quit(self, icon, item) -> None:
        logging.info("Quit requested from system tray.")
        self.stop_event.set()
        self.controller.join(timeout=1.5)
        icon.stop()

    def _build_audio_menu(self):
        return pystray.Menu(
            self._radio_item("Duotone (Top 2 Wallpaper Colors)", "audio_mode", "duotone"),
            self._radio_item("Analogous (Neighboring Hues)", "audio_mode", "analogous"),
            self._radio_item("Single-Color Pulse", "audio_mode", "pulse"),
            self._radio_item("Full RGB Spectrum", "audio_mode", "spectrum"),
            self._radio_item("Wallpaper Only (Audio Sync Off)", "audio_mode", "off"),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Adaptive Song Tempo / Mood",
                self._toggle_opt("adaptive_tempo"),
                checked=lambda item: bool(self.cfg.get("adaptive_tempo")),
            ),
        )

    def _build_brightness_menu(self):
        return pystray.Menu(
            self._radio_item("Auto (100% AC / 50% Battery)", "auto_battery_dim", True),
            pystray.Menu.SEPARATOR,
            self._fixed_brightness_item("100% (Fixed)", 255),
            self._fixed_brightness_item("75% (Fixed)", 190),
            self._fixed_brightness_item("50% (Fixed)", 128),
            self._fixed_brightness_item("25% (Fixed)", 64),
        )

    def _build_backend_menu(self):
        return pystray.Menu(
            self._radio_item("Auto-Detect", "backend", "auto"),
            self._radio_item("Clevo / Acer ALG (InsydeDCHU)", "backend", "clevo"),
            self._radio_item("ASUS ROG / TUF (ATKACPI & Aura HID)", "backend", "asus"),
            self._radio_item("Lenovo Legion / LOQ (4-Zone HID)", "backend", "lenovo"),
            self._radio_item("Windows 11 Dynamic Lighting (LampArray)", "backend", "lamparray"),
            self._radio_item("OpenRGB Local SDK (127.0.0.1:6742)", "backend", "openrgb"),
        )

    def build_menu(self):
        idle_menu = pystray.Menu(
            self._radio_item("1 Minute", "idle_timeout_seconds", 60),
            self._radio_item("2 Minutes", "idle_timeout_seconds", 120),
            self._radio_item("5 Minutes", "idle_timeout_seconds", 300),
            self._radio_item("Never (Disabled)", "idle_timeout_seconds", 0),
        )
        bat_menu = pystray.Menu(
            self._radio_item("At 15% Battery", "low_battery_off_percent", 15),
            self._radio_item("At 20% Battery", "low_battery_off_percent", 20),
            self._radio_item("At 30% Battery", "low_battery_off_percent", 30),
            self._radio_item("Disabled", "low_battery_off_percent", 0),
        )
        glow_menu = pystray.Menu(
            self._glow_item("Bright Floor (45%)", 0.45),
            self._glow_item("Balanced Floor (35%)", 0.35),
            self._glow_item("Deep Contrast (15%)", 0.15),
        )
        return pystray.Menu(
            pystray.MenuItem(lambda item: self.controller.status_text, None, enabled=False),
            pystray.MenuItem(
                "Enable Dynamic RGB Sync",
                self._toggle_opt("enabled"),
                checked=lambda item: bool(self.cfg.get("enabled")),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Wallpaper Sync (Dynamic)",
                self._use_wallpaper,
                checked=lambda item: self.cfg.get("color_source") == "wallpaper",
                radio=True,
            ),
            pystray.MenuItem(
                self._custom_label,
                self._use_custom,
                checked=lambda item: self.cfg.get("color_source") == "custom",
                radio=True,
            ),
            pystray.MenuItem("Pick Custom Color...", self._pick_custom_color),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Audio Sync Mode", self._build_audio_menu()),
            pystray.MenuItem("Brightness", self._build_brightness_menu()),
            pystray.MenuItem("Inactivity Auto-Off", idle_menu),
            pystray.MenuItem("Low-Battery Shutoff", bat_menu),
            pystray.MenuItem("Beat Minimum Glow", glow_menu),
            pystray.MenuItem("Hardware Backend", self._build_backend_menu()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open Log File", self._open_log),
            pystray.MenuItem("Quit", self._quit),
        )


def run_app(cfg: ConfigManager, log_path: Path, headless: bool = False) -> None:
    """Starts the controller thread and either the system tray UI or a headless loop."""
    stop_event = threading.Event()
    tray_ref: list[TrayApp | None] = [None]

    def on_visual_change(rgb: tuple[int, int, int], enabled: bool) -> None:
        if tray_ref[0] is not None:
            tray_ref[0].update_icon(rgb, enabled)

    controller = RGBController(cfg, stop_event, on_visual_change=on_visual_change)
    controller.start()

    if headless or not HAS_PYSTRAY:
        if not HAS_PYSTRAY and not headless:
            logging.warning("pystray not installed; running headless.")
        try:
            while not stop_event.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            stop_event.set()
            controller.join(timeout=1.5)
        return

    app = TrayApp(cfg, controller, log_path, stop_event)
    tray_ref[0] = app
    app.icon = pystray.Icon(
        "UniversalRGBSync",
        render_tray_icon(controller.active_accent, bool(cfg.get("enabled"))),
        "Universal RGB Sync",
        app.build_menu(),
    )
    app.icon.run()
