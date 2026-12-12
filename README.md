# Universal RGB Sync (Windows 11)

[![CI](https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml/badge.svg)](https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml)

A lightweight, modular Windows 11 keyboard backlight controller that synchronizes RGB lighting with per-virtual-desktop wallpapers, real-time system audio, and AC/battery power states.

## Features
- **Per-Virtual-Desktop Wallpaper Sync:** Tracks the active Windows 11 Virtual Desktop via the Registry and extracts the top two vivid wallpaper colors.
- **Adaptive Audio Visualizer:** Uses WASAPI loopback FFT with real-time spectral-flux tempo detection (`Energetic`, `Balanced`, `Soothing`) to snap sharply on fast beats and breathe smoothly on calm tracks.
- **Multi-Zone & Per-Key Gradients:** Maps Primary -> Secondary colors across 4-zone and per-key keyboards (`Lenovo HID`, `LampArray`, `OpenRGB`).
- **Power-Aware Brightness & Sleep:** Auto-dims to 50% on battery (100% on AC), turns off on inactivity or low battery, and keeps lights on while media plays on AC.
- **System Tray UI & Native Color Picker:** Live tray menu for modes, brightness, backend switching, and Windows' native `ChooseColorW` dialog.

## Supported Hardware Backends

| Backend | Target Laptops / Devices | Driver Bridge | Zones |
| :--- | :--- | :--- | :--- |
| `clevo` | Acer ALG, Gigabyte G5, XMG (Clevo ODM) | `InsydeDCHU.dll` (`0x67`) | Single-zone |
| `asus` | ASUS TUF Gaming & ROG Strix / Zephyrus | `\\.\ATKACPI` & Aura USB HID (`0x0B05`) | Single-zone |
| `lenovo` | Lenovo Legion & LOQ | Native Win32 HID (`0x048D`, Report `0xCC`) | 4-zone gradient |
| `lamparray` | Windows 11 Dynamic Lighting keyboards | WinRT `Windows.Devices.Lights.LampArray` | Multi-zone / Per-key |
| `openrgb` | Any OpenRGB-supported device | OpenRGB Local SDK (`127.0.0.1:6742`) | Multi-zone / Per-key |

## Quick Start

    pip install -r requirements.txt
    python main.py

Optional CLI flags:

    python main.py --backend auto
    python main.py --headless

## Silent Startup (Task Scheduler)

Run `install.ps1` in an Administrator PowerShell window to register a windowless `pythonw.exe` background task at logon. Run `uninstall.ps1` to remove it.

## Development & Testing

    python -m unittest discover -s tests -v
    ruff check .