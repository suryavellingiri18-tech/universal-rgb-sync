import logging
from .asus_wmi import AsusWMIBackend
from .base import BackendUnavailableError, KeyboardBackend
from .clevo import ClevoDCHUBackend
from .lamparray import WindowsLampArrayBackend
from .lenovo_hid import LenovoHIDBackend
from .openrgb_sdk import OpenRGBBackend

BACKEND_CLASSES: dict[str, type[KeyboardBackend]] = {
    "clevo": ClevoDCHUBackend,
    "asus": AsusWMIBackend,
    "lenovo": LenovoHIDBackend,
    "lamparray": WindowsLampArrayBackend,
    "openrgb": OpenRGBBackend,
}

AUTO_ORDER = ("clevo", "asus", "lenovo", "lamparray", "openrgb")


def _check_backend_read_only(cls: type[KeyboardBackend]) -> tuple[bool, bool, str]:
    if (
        hasattr(cls, "probe_read_only")
        and cls.probe_read_only is not KeyboardBackend.probe_read_only
    ):
        return cls.probe_read_only()

    # Fallback for custom test subclasses that only implement __init__/close without writing.
    backend = cls()
    try:
        return (True, bool(backend.supports_zones), "Detected")
    finally:
        backend.close()


def probe_backends() -> list[dict[str, object]]:
    """Read-only probe of all registered hardware backends without mutating hardware state."""
    results: list[dict[str, object]] = []
    for key in AUTO_ORDER:
        cls = BACKEND_CLASSES[key]
        try:
            available, zones, detail = _check_backend_read_only(cls)
            results.append(
                {
                    "id": key,
                    "name": cls.name,
                    "available": bool(available),
                    "zones": bool(zones),
                    "detail": detail,
                }
            )
        except BackendUnavailableError as exc:
            results.append(
                {
                    "id": key,
                    "name": cls.name,
                    "available": False,
                    "zones": False,
                    "detail": str(exc),
                }
            )
        except Exception as exc:
            results.append(
                {
                    "id": key,
                    "name": cls.name,
                    "available": False,
                    "zones": False,
                    "detail": f"Unexpected error: {exc}",
                }
            )
    return results


def _build_candidate_order(preferred: str) -> list[str]:
    pref = (preferred or "auto").lower().strip()
    order: list[str] = []
    if pref in BACKEND_CLASSES:
        order.append(pref)
    for key in AUTO_ORDER:
        if key not in order:
            order.append(key)
    return order


def detect_backend(preferred: str = "auto") -> KeyboardBackend:
    """Probes read-only first, then instantiates only the selected/first available backend."""
    pref = (preferred or "auto").lower().strip()
    order = _build_candidate_order(pref)
    errors: list[str] = []

    for key in order:
        cls = BACKEND_CLASSES[key]
        try:
            available, _zones, detail = _check_backend_read_only(cls)
            if not available:
                errors.append(f"{key}: {detail}")
                continue
            backend = cls()
            if pref != "auto" and key != pref:
                logging.warning("Requested backend '%s' unavailable; fell back to '%s'.", pref, key)
            return backend
        except BackendUnavailableError as exc:
            errors.append(f"{key}: {exc}")
        except Exception as exc:
            errors.append(f"{key}: unexpected error ({exc})")

    raise BackendUnavailableError("No compatible RGB backend detected -> " + " | ".join(errors))


__all__ = [
    "AUTO_ORDER",
    "AsusWMIBackend",
    "BACKEND_CLASSES",
    "BackendUnavailableError",
    "ClevoDCHUBackend",
    "KeyboardBackend",
    "LenovoHIDBackend",
    "OpenRGBBackend",
    "WindowsLampArrayBackend",
    "detect_backend",
    "probe_backends",
]
