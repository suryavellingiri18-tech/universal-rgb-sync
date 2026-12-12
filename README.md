<div align="center">

<img src="assets/banner.png" alt="Universal RGB Sync banner" width="100%">

# Universal RGB Sync

**Adaptive keyboard lighting for Windows.**
Wallpaper colour. System audio. Media artwork. Application context. Power state.

[![CI](https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml/badge.svg)](https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

</div>

---

## Overview

Universal RGB Sync is a modular Windows application that synchronizes compatible keyboard lighting with the activity and visual character of your desktop.

It combines multiple intelligence sources — wallpaper colours, system audio, media artwork, foreground applications and power state — with a hardware-backend layer that translates the resulting lighting state to supported devices.

The application runs locally. Optional screen-ambient sampling is disabled by default.

## Features

| Capability | What it does |
|---|---|
| **Wallpaper colours** | Reads the active Windows Virtual Desktop wallpaper through the registry, with a fallback to the default transcoded wallpaper, then extracts a vivid colour palette. |
| **Audio-reactive lighting** | Captures system output through WASAPI loopback and analyses low, mid and high frequency bands using FFT processing. |
| **Tempo adaptation** | Uses spectral-change and tempo analysis to classify the response as `Energetic`, `Balanced` or `Soothing`, adapting smoothing and pulse behaviour. |
| **Audio endpoint selection** | Supports automatic default-output selection and a manual endpoint preference. Likely Bluetooth endpoints are identified using device-name markers. |
| **Media artwork** | Reads Windows System Media Transport Controls (SMTC) session information and derives a perceptually separated palette from available artwork. |
| **Application profiles** | Includes default profiles for Blender, VS Code, Photoshop and Adobe Premiere Pro. Custom application rules can override defaults through configuration. |
| **Power awareness** | Adjusts brightness for AC or battery operation and supports inactivity and low-battery shutoff rules. |
| **System tray controls** | Exposes lighting modes, custom colours, brightness, sleep thresholds, minimum glow and backend selection. |
| **Optional ambient sampling** | Screen-colour sampling is opt-in and disabled by default. Frames are processed in memory and are not intentionally saved. |

## Architecture

The controller combines independent sources of system context and sends the resulting state through the colour-transition engine to the selected hardware backend.

```mermaid
flowchart TD
    A["Windows wallpaper"] --> P["Colour sources"]
    B["Media session and artwork"] --> P
    C["Foreground application"] --> P
    D["Optional ambient sampling"] --> P

    E["WASAPI loopback"] --> F["FFT frequency bands"]
    F --> G["Tempo and audio activity"]

    H["AC / battery / idle state"] --> I["Brightness and sleep policy"]

    P --> J["RGB controller"]
    G --> J
    I --> J
    J --> K["Colour transition engine"]
    K --> L["Hardware backend"]
    L --> M["Keyboard lighting"]
```

Audio endpoint handling is independent of the selected colour source.

## Hardware support

The project uses a common backend interface. Availability depends on the exact laptop model, embedded controller, firmware, drivers and device implementation. The model families below are representative targets, not guarantees of compatibility.

| Backend | Target interface / hardware | Lighting scope |
|---|---|---|
| `clevo` | Selected Clevo-based systems, including some Acer ALG, Gigabyte G5 and XMG models using the InsydeDCHU interface | Single-zone |
| `asus` | Compatible ASUS TUF / ROG systems using ATKACPI and Aura USB HID interfaces | Single-zone |
| `lenovo` | Compatible Lenovo Legion / LOQ systems using the supported native HID interface | Four-zone gradient |
| `lamparray` | Compatible Windows Dynamic Lighting devices through the Windows LampArray API | Device-dependent |
| `openrgb` | Devices exposed by a running local OpenRGB SDK server at `127.0.0.1:6742` | Device-dependent |

### Check compatibility

Run the read-only backend probe:

```powershell
python main.py --probe
```

It reports which backends are available on the current machine. The probe does not write lighting state to the hardware.

## Installation

### Requirements

- Windows 11
- Python 3.11 or newer
- A compatible keyboard-lighting controller
- Any required vendor drivers or optional backend services

### Install from source

```powershell
git clone https://github.com/suryavellingiri18-tech/universal-rgb-sync.git
cd universal-rgb-sync

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

python main.py
```

Some backends require additional Python packages, Windows APIs, services or device drivers. Use the compatibility probe to identify the backends available on your system.

## Configuration

Settings are stored locally in `config.json`. The file is created at runtime and is excluded from Git.

Common settings are available through the system tray:

- Enable or disable dynamic RGB synchronization.
- Choose wallpaper-driven or custom static colour.
- Select audio response modes: `duotone`, `analogous`, `pulse`, `spectrum` or `off`.
- Enable or disable adaptive tempo behaviour.
- Adjust brightness and minimum pulse glow.
- Configure inactivity and low-battery shutoff thresholds.
- Select automatic or manual audio endpoint behaviour where configured.
- Choose a hardware backend or use automatic detection.

Optional ambient screen sampling is disabled by default and remains opt-in.

## Command-line options

| Command | Description |
|---|---|
| `python main.py` | Launch the application with the system tray interface. |
| `python main.py --backend auto` | Launch using automatic backend detection. |
| `python main.py --backend clevo` | Select a specific backend. Other choices: `asus`, `lenovo`, `lamparray`, `openrgb`. |
| `python main.py --headless` | Run without the system tray icon. |
| `python main.py --probe` | Perform a read-only probe of available hardware backends. |

## Start with Windows

The repository includes `install.ps1` and `uninstall.ps1` for Task Scheduler-based startup.

Run `install.ps1` from an **Administrator PowerShell** session to register and start the logon task. Run `uninstall.ps1` to remove that task.

A Startup-folder shortcut is an alternative. Use **one startup method only**; enabling both can launch duplicate instances. The Task Scheduler script resolves `pythonw.exe` through `PATH`, so ensure it points to the Python installation containing this project's dependencies.

## Development and testing

Run the test suite:

```powershell
python -m unittest discover -s tests -v
```

Run Ruff lint checks:

```powershell
ruff check .
```

## Privacy and local operation

- Audio analysis uses system-output loopback rather than microphone input.
- Wallpaper and media-artwork colour extraction are performed locally.
- Optional ambient sampling is disabled by default, gated by runtime conditions and designed to process frames in memory without saving them.
- `config.json` and `*.log` are excluded by `.gitignore`; do not commit local logs or personal configuration.
- The local lighting pipeline does not require uploading screen frames or audio.

These statements describe the project's intended local-processing boundaries; they are not a security audit of Windows, third-party drivers or optional dependencies.

## Roadmap

- Broader hardware and firmware coverage.
- More robust device diagnostics and endpoint inspection.
- Further refinement of audio-reactive modes and multi-zone transitions.
- Improved setup guidance and compatibility reporting.

## Contributing

Bug reports and contributions are welcome.

When reporting a hardware issue, include:

1. Windows version and build.
2. Laptop and keyboard model.
3. Selected backend.
4. Output from `python main.py --probe`.
5. Relevant, redacted log excerpts when needed.

Remove personal paths and other sensitive information before sharing logs.

## License

Distributed under the [MIT License](LICENSE).
