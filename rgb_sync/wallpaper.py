import colorsys
import logging
import os
from pathlib import Path
import uuid
import winreg
from PIL import Image


def _lookup_registry_desktop_wallpaper(vd_base: str) -> tuple[str, Path] | None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, vd_base) as vd_key:
        raw_guid, _ = winreg.QueryValueEx(vd_key, "CurrentVirtualDesktop")
        active_guid = f"{{{uuid.UUID(bytes_le=raw_guid)}}}".lower()

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{vd_base}\\Desktops") as desktops_key:
        idx = 0
        while True:
            try:
                sub_guid = winreg.EnumKey(desktops_key, idx)
            except OSError:
                break
            desktop_num = idx + 1
            idx += 1
            if sub_guid.lower() == active_guid:
                with winreg.OpenKey(desktops_key, sub_guid) as d_key:
                    wp_str, _ = winreg.QueryValueEx(d_key, "Wallpaper")
                    if wp_str and Path(wp_str).exists():
                        return (f"Desktop {desktop_num}", Path(wp_str))
    return None


def get_active_desktop_wallpaper() -> tuple[str, Path]:
    """Resolves the active Windows 11 Virtual Desktop wallpaper path from the Registry."""
    vd_base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
    try:
        resolved = _lookup_registry_desktop_wallpaper(vd_base)
        if resolved is not None:
            return resolved
        logging.debug(
            "No per-desktop Wallpaper entry matched; falling back to TranscodedWallpaper."
        )
    except OSError as exc:
        logging.debug("VirtualDesktops registry lookup unavailable (%s); falling back.", exc)

    fallback = Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Themes\TranscodedWallpaper"
    return ("Default Desktop", fallback)


def _get_pixels(img: Image.Image):
    return img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()


def _normalize_vivid(r: float, g: float, b: float) -> tuple[int, int, int]:
    peak = max(r, g, b, 1.0)
    scale = 255.0 / peak if peak < 255.0 else 1.0
    return (
        max(0, min(255, int(round(r * scale)))),
        max(0, min(255, int(round(g * scale)))),
        max(0, min(255, int(round(b * scale)))),
    )


def _accumulate_hue_bins(rgb_img: Image.Image, bins: int = 24):
    hsv_img = rgb_img.convert("HSV")
    weights = [0.0] * bins
    r_sums = [0.0] * bins
    g_sums = [0.0] * bins
    b_sums = [0.0] * bins

    for (r, g, b), (h, s, v) in zip(_get_pixels(rgb_img), _get_pixels(hsv_img)):
        if s > 45 and v > 40:
            b_idx = (h * bins) // 256
            w = ((s / 255.0) ** 1.5) * (v / 255.0)
            weights[b_idx] += w
            r_sums[b_idx] += r * w
            g_sums[b_idx] += g * w
            b_sums[b_idx] += b * w
    return (weights, r_sums, g_sums, b_sums)


def _pick_secondary(
    weights: list[float],
    r_sums: list[float],
    g_sums: list[float],
    b_sums: list[float],
    best1: int,
    max_w1: float,
    primary: tuple[int, int, int],
) -> tuple[int, int, int]:
    bins = len(weights)
    best2 = -1
    max_w2 = 0.0
    for idx, w in enumerate(weights):
        dist = min(abs(idx - best1), bins - abs(idx - best1))
        if dist >= 2 and w > max_w2:
            max_w2 = w
            best2 = idx

    if best2 != -1 and max_w2 >= (max_w1 * 0.08):
        return _normalize_vivid(
            r_sums[best2] / max_w2, g_sums[best2] / max_w2, b_sums[best2] / max_w2
        )

    h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in primary))
    r_f, g_f, b_f = colorsys.hsv_to_rgb((h + 35.0 / 360.0) % 1.0, max(s, 0.75), v)
    return (int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))


def extract_top_two_colors(
    image_path: Path,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Extracts the primary and secondary vivid hue clusters from a wallpaper image."""
    rgb_img = Image.open(image_path).convert("RGB").resize((150, 150))
    weights, r_sums, g_sums, b_sums = _accumulate_hue_bins(rgb_img, bins=24)

    max_w1 = max(weights)
    if max_w1 <= 0:
        return ((220, 230, 255), (140, 190, 255))

    best1 = weights.index(max_w1)
    primary = _normalize_vivid(
        r_sums[best1] / max_w1, g_sums[best1] / max_w1, b_sums[best1] / max_w1
    )
    secondary = _pick_secondary(weights, r_sums, g_sums, b_sums, best1, max_w1, primary)
    return (primary, secondary)
