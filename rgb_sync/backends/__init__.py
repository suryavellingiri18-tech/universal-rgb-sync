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


def probe_backends() -> list[dict[str, object]]:
    """Tests all registered hardware backends and reports detection status."""
    results: list[dict[str, object]] = []
    for key in AUTO_ORDER:
        cls = BACKEND_CLASSES[key]
        try:
            backend = cls()
            try:
                results.append(
                    {
                        "id": key,
                        "name": backend.name,
                        "available": True,
                        "zones": bool(backend.supports_zones),
                        "detail": "Detected",
                    }
                )
            finally:
                backend.close()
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


def detect_backend(preferred: str = "auto") -> KeyboardBackend:
    """Instantiates the requested backend or auto-detects the first available driver."""
    pref = (preferred or "auto").lower().strip()
    order: list[str] = []
    if pref in BACKEND_CLASSES:
        order.append(pref)
    for key in AUTO_ORDER:
        if key not in order:
            order.append(key)

    errors: list[str] = []
    for key in order:
        cls = BACKEND_CLASSES[key]
        try:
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
