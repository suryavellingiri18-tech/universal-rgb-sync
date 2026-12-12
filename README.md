```{=html}
<p align="center">
```
`<img src="assets/banner.png" alt="Universal RGB Sync — adaptive keyboard lighting for Windows" width="100%" />`{=html}
```{=html}
</p>
```
```{=html}
<h1 align="center">
```
Universal RGB Sync
```{=html}
</h1>
```
```{=html}
<p align="center">
```
`<strong>`{=html}System Intelligence. Synchronized
Lighting.`</strong>`{=html}
```{=html}
</p>
```
```{=html}
<p align="center">
```
`<a href="https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml">`{=html}
`<img alt="CI" src="https://github.com/suryavellingiri18-tech/universal-rgb-sync/actions/workflows/ci.yml/badge.svg" />`{=html}
`</a>`{=html}
`<img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue" />`{=html}
`<img alt="Windows 11" src="https://img.shields.io/badge/platform-Windows%2011-informational" />`{=html}
`<img alt="MIT License" src="https://img.shields.io/badge/license-MIT-green" />`{=html}
```{=html}
</p>
```
Universal RGB Sync is a modular Windows 11 keyboard-lighting controller
that adapts RGB backlighting to desktop wallpaper colors, system audio,
media artwork, foreground applications, and power state.

It combines color selection, audio-reactive effects, power-aware
behavior, and hardware-specific backends in one local application.

------------------------------------------------------------------------

## At a glance

-   **Wallpaper-aware colors** --- reads the active Windows Virtual
    Desktop wallpaper from the registry and extracts vivid primary and
    secondary colors.
-   **Audio-reactive lighting** --- captures system output through
    WASAPI loopback, analyzes FFT frequency bands, and uses tempo
    estimation to adapt lighting response.
-   **Media-aware palettes** --- reads Windows media-session information
    and can derive a palette from available album artwork.
-   **Application profiles** --- recognizes configured foreground
    applications and applies context-specific lighting profiles.
-   **Power-aware behavior** --- adjusts brightness for AC or battery
    operation and can turn lighting off according to inactivity and
    low-battery rules.
-   **Hardware abstraction** --- supports multiple keyboard-lighting
    backends through a common controller.
-   **System tray controls** --- provides lighting modes, brightness
    settings, backend selection, and a native Windows color picker.

## How it works

``` mermaid
flowchart TD
    A[Windows Virtual Desktop Wallpaper] --> P[Color Sources]
    B[Media Session and Artwork] --> P
    C[Foreground Application Profile] --> P
    D[Optional Ambient Sampling] --> P

    E[WASAPI Loopback] --> F[FFT Frequency Bands]
    F --> G[Tempo and Audio Activity]

    H[AC / Battery / Idle State] --> I[Brightness and Sleep Policy]

    P --> J[RGB Controller]
    G --> J
    I --> J
    J --> K[Color Transition Engine]
    K --> L[Hardware Backend]
    L --> M[Keyboard Lighting]
```

The controller coordinates color sources, audio activity, power policy,
and hardware output. Audio endpoint changes are handled independently
from the selected color source.

## Feature details

  -----------------------------------------------------------------------
  Area                                Behavior
  ----------------------------------- -----------------------------------
  **Virtual Desktop wallpaper**       Resolves the active Windows 11
                                      Virtual Desktop wallpaper through
                                      the registry, with a fallback to
                                      the default transcoded wallpaper.
                                      Extracts vivid color clusters for
                                      the lighting palette.

  **Audio analysis**                  Uses Windows WASAPI loopback
                                      through `pyaudiowpatch`; analyzes
                                      low, mid, and high frequency bands
                                      using FFT processing.

  **Tempo adaptation**                Uses spectral-change/tempo analysis
                                      to classify the current response as
                                      `Energetic`, `Balanced`, or
                                      `Soothing`, and adapts smoothing
                                      and pulse behavior.

  **Audio endpoints**                 Supports automatic default-output
                                      selection and a manual endpoint
                                      preference. Likely Bluetooth
                                      endpoints are identified from their
                                      device names.

  **Media intelligence**              Reads Windows System Media
                                      Transport Controls (SMTC) session
                                      state and extracts a perceptually
                                      separated palette from available
                                      artwork.

  **Application intelligence**        Includes default profiles for
                                      Blender, VS Code, Photoshop, and
                                      Adobe Premiere Pro. Custom
                                      application rules can override
                                      defaults through configuration.

  **Ambient sampling**                Optional screen-color sampling is
                                      disabled by default. Sampling is
                                      gated by configuration and
                                      power/activity conditions; frames
                                      are processed in memory and are not
                                      intentionally saved.

  **Power management**                Supports AC/battery brightness
                                      behavior, inactivity shutoff, and
                                      low-battery shutoff.

  **Tray interface**                  Exposes lighting modes, custom
                                      color selection, brightness, sleep
                                      thresholds, minimum glow, and
                                      hardware backend selection.
  -----------------------------------------------------------------------

## Hardware backends

  -----------------------------------------------------------------------
  Backend                 Target hardware /       Lighting scope
                          interface
  ----------------------- ----------------------- -----------------------
  `clevo`                 Selected Clevo-based    Single-zone
                          systems, including some
                          Acer ALG, Gigabyte G5,
                          and XMG models;
                          InsydeDCHU interface

  `asus`                  Compatible ASUS TUF /   Single-zone
                          ROG systems using
                          ATKACPI and Aura USB
                          HID interfaces

  `lenovo`                Compatible Lenovo       Four-zone gradient
                          Legion / LOQ systems
                          using the supported
                          native HID interface

  `lamparray`             Compatible Windows      Multi-zone / per-key,
                          Dynamic Lighting        device-dependent
                          devices through the
                          Windows LampArray API

  `openrgb`               Devices exposed by a    Multi-zone / per-key,
                          running local OpenRGB   device-dependent
                          SDK server at
                          `127.0.0.1:6742`
  -----------------------------------------------------------------------

> **Compatibility note:** Backend availability depends on the exact
> laptop model, embedded controller, firmware, drivers, and device
> implementation. The model families above are representative targets,
> not guarantees that every configuration is supported.

### Check hardware compatibility

Run the read-only backend probe:

``` powershell
python main.py --probe
```

The probe reports which backends are available on the current machine.
It does not write lighting state to the hardware.

## Installation

### Requirements

-   Windows 11
-   Python 3.11 or newer
-   A compatible keyboard-lighting controller and any required vendor
    drivers

### Clone and install

``` powershell
git clone https://github.com/suryavellingiri18-tech/universal-rgb-sync.git
cd universal-rgb-sync

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

python main.py
```

Some backends are optional and require their corresponding Python
packages, Windows APIs, services, or device drivers. The backend probe
helps identify what is available.

## Configuration

Settings are stored locally in `config.json`. The file is created at
runtime and is excluded from Git.

The system tray provides access to common settings, including:

-   Enable or disable dynamic RGB synchronization.
-   Choose wallpaper-driven or custom static color.
-   Select audio response modes: `duotone`, `analogous`, `pulse`,
    `spectrum`, or `off`.
-   Enable or disable adaptive tempo behavior.
-   Adjust brightness and minimum pulse glow.
-   Configure inactivity and low-battery shutoff thresholds.
-   Select automatic or manual audio endpoint behavior where configured.
-   Choose the hardware backend or use automatic detection.

Optional ambient screen sampling is off by default and should remain
opt-in.

## Command-line reference

  -----------------------------------------------------------------------
  Command                             Description
  ----------------------------------- -----------------------------------
  `python main.py`                    Launch the application with the
                                      system tray interface.

  `python main.py --backend auto`     Launch using automatic backend
                                      detection.

  `python main.py --backend clevo`    Select a specific backend. Other
                                      choices: `asus`, `lenovo`,
                                      `lamparray`, `openrgb`.

  `python main.py --headless`         Run without the system tray icon.

  `python main.py --probe`            Perform a read-only probe of the
                                      available hardware backends.
  -----------------------------------------------------------------------

## Start with Windows

The repository includes `install.ps1` and `uninstall.ps1` for Task
Scheduler-based startup.

Run `install.ps1` from an **Administrator PowerShell** session to
register and start the logon task. Run `uninstall.ps1` to remove that
task.

A Startup-folder shortcut is another option. Use **one startup method
only**; enabling both can launch duplicate instances.

The Task Scheduler script locates `pythonw.exe` through `PATH`. Make
sure it resolves to the Python installation that has the project
dependencies installed before registering the task.

## Development and testing

Run the test suite:

``` powershell
python -m unittest discover -s tests -v
```

Run Ruff lint checks:

``` powershell
ruff check .
```

## Privacy and local operation

-   Audio analysis uses system-output loopback rather than microphone
    input.
-   Wallpaper and media-artwork color extraction are performed locally.
-   Optional ambient sampling is disabled by default, subject to runtime
    gates, and designed to process frames in memory without saving them.
-   `config.json` and `*.log` are excluded by `.gitignore`; do not
    commit local logs or personal configuration.
-   The application does not need to upload screen frames or audio to
    operate its local lighting pipeline.

These statements describe the project's intended local processing
boundaries; they are not a security audit of Windows, third-party
drivers, or optional dependencies.

## Roadmap

Areas for future development include:

-   Broader hardware and firmware coverage.
-   More robust device diagnostics and endpoint inspection.
-   Further refinement of audio-reactive modes and multi-zone
    transitions.
-   Improved setup guidance and compatibility reporting.

## Contributing

Bug reports and contributions are welcome.

When reporting a hardware issue, include:

1.  Windows version/build.
2.  Laptop and keyboard model.
3.  Selected backend.
4.  Output from `python main.py --probe`.
5.  Relevant, redacted log excerpts when needed.

Please remove personal paths or other sensitive information before
sharing logs.

## License

Distributed under the [MIT License](LICENSE).
