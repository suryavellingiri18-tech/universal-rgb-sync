import argparse
import logging
from pathlib import Path
from rgb_sync.backends import probe_backends
from rgb_sync.config import ConfigManager
from rgb_sync.tray import run_app

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "universal_rgb_sync.log"


def parse_args() -> argparse.Namespace:
    """Parses CLI flags for backend overrides, headless mode, and hardware probing."""
    parser = argparse.ArgumentParser(description="Universal Windows 11 Dynamic Keyboard RGB Sync")
    parser.add_argument(
        "--backend",
        choices=("auto", "clevo", "asus", "lenovo", "lamparray", "openrgb"),
        default=None,
        help="Override hardware backend (auto, clevo, asus, lenovo, lamparray, openrgb)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run without the Windows system tray icon",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Read-only probe of all 5 hardware backends without writing hardware state",
    )
    return parser.parse_args()


def _print_probe_entry(entry: dict[str, object]) -> None:
    if entry["available"]:
        zone_tag = "multi-zone" if entry["zones"] else "single-zone"
        print(f"[OK] {entry['id']:<10} {entry['name']} [{zone_tag}] ({entry['detail']})")
        return
    print(f"[--] {entry['id']:<10} {entry['name']}")
    print(f"               Reason: {entry['detail']}")


def run_probe() -> int:
    """Runs read-only hardware backend checks and prints a detection report."""
    results = probe_backends()
    detected = [str(r["id"]) for r in results if r["available"]]
    total = len(results)

    print("Universal RGB Sync - Read-Only Hardware Backend Probe\n")
    for entry in results:
        _print_probe_entry(entry)

    if detected:
        print(f"\nAuto-detect would select: {detected[0]} ({len(detected)}/{total} available)")
        return 0

    print(f"\nNo compatible RGB keyboard controller detected (0/{total} available).")
    return 1


def main() -> None:
    """Entry point for CLI probe mode or the background RGB sync service."""
    args = parse_args()
    if args.probe:
        raise SystemExit(run_probe())

    logging.basicConfig(
        filename=str(LOG_PATH),
        filemode="w",
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    cfg = ConfigManager(CONFIG_PATH)
    if args.backend is not None:
        cfg.set("backend", args.backend)

    run_app(cfg, LOG_PATH, headless=args.headless)


if __name__ == "__main__":
    main()
