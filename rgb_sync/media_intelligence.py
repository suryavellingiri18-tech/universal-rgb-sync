import asyncio
from dataclasses import dataclass
from io import BytesIO
import logging
import math
from pathlib import Path
from PIL import Image

RGB = tuple[int, int, int]
Palette3 = tuple[RGB, RGB, RGB]

DEFAULT_ARTWORK_PALETTE: Palette3 = (
    (52, 167, 220),  # Primary: main keyboard illumination
    (138, 92, 246),  # Secondary: accent zones
    (24, 42, 68),  # Ambient: low-intensity / background tone
)

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _SMTCManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as _SMTCStatus,
    )
    from winrt.windows.storage.streams import (
        Buffer as _WinRTBuffer,
        InputStreamOptions as _StreamOpts,
    )

    HAS_WINRT_SMTC = True
except ImportError:
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as _SMTCManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as _SMTCStatus,
        )
        from winsdk.windows.storage.streams import (
            Buffer as _WinRTBuffer,
            InputStreamOptions as _StreamOpts,
        )

        HAS_WINRT_SMTC = True
    except ImportError:
        _SMTCManager = None
        _SMTCStatus = None
        _WinRTBuffer = None
        _StreamOpts = None
        HAS_WINRT_SMTC = False


@dataclass(frozen=True)
class MediaSessionSnapshot:
    """Immutable snapshot of active Windows SMTC media state and optional artwork."""

    app_id: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    is_playing: bool = False
    artwork_bytes: bytes | None = None


def _clamp_rgb(rgb: tuple[int, int, int]) -> RGB:
    return (
        max(0, min(255, int(rgb[0]))),
        max(0, min(255, int(rgb[1]))),
        max(0, min(255, int(rgb[2]))),
    )


def _srgb_channel_to_xyz(c8: int) -> float:
    c = max(0.0, min(1.0, c8 / 255.0))
    return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else (c / 12.92)


def _lab_f(t: float) -> float:
    delta = 6.0 / 29.0
    if t > delta**3:
        return t ** (1.0 / 3.0)
    return t / (3.0 * delta * delta) + (4.0 / 29.0)


def rgb_to_lab(rgb: RGB) -> tuple[float, float, float]:
    """Converts an sRGB (0..255) triple into CIE L*a*b* (D65 reference white)."""
    r, g, b = _clamp_rgb(rgb)
    rl = _srgb_channel_to_xyz(r) * 100.0
    gl = _srgb_channel_to_xyz(g) * 100.0
    bl = _srgb_channel_to_xyz(b) * 100.0

    x = (rl * 0.4124564 + gl * 0.3575761 + bl * 0.1804375) / 95.047
    y = (rl * 0.2126729 + gl * 0.7151522 + bl * 0.0721750) / 100.000
    z = (rl * 0.0193339 + gl * 0.1191920 + bl * 0.9503041) / 108.883

    fx = _lab_f(x)
    fy = _lab_f(y)
    fz = _lab_f(z)

    l_star = 116.0 * fy - 16.0
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return (l_star, a_star, b_star)


def lab_distance(c1: tuple[float, float, float], c2: tuple[float, float, float]) -> float:
    """Euclidean perceptual distance (delta E) between two CIELAB coordinates."""
    dl = c1[0] - c2[0]
    da = c1[1] - c2[1]
    db = c1[2] - c2[2]
    return math.sqrt(dl * dl + da * da + db * db)


def _iter_image_pixels(img: Image.Image):
    return img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()


def _quantize_candidates(img: Image.Image) -> list[tuple[int, RGB, tuple[float, float, float]]]:
    quant = img.convert("RGB").resize((64, 64)).quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    palette_data = quant.getpalette() or []
    counts = quant.getcolors(maxcolors=64 * 64) or []
    entries: list[tuple[int, RGB, tuple[float, float, float]]] = []

    for count, idx in sorted(counts, key=lambda item: item[0], reverse=True):
        base = idx * 3
        if base + 2 >= len(palette_data):
            continue
        rgb = _clamp_rgb((palette_data[base], palette_data[base + 1], palette_data[base + 2]))
        entries.append((int(count), rgb, rgb_to_lab(rgb)))
    return entries


def _select_distinct_palette(
    candidates: list[tuple[int, RGB, tuple[float, float, float]]],
    min_delta_e: float = 22.0,
) -> Palette3:
    picked_rgb: list[RGB] = []
    picked_lab: list[tuple[float, float, float]] = []

    for _count, rgb, lab in candidates:
        if all(lab_distance(lab, existing) >= min_delta_e for existing in picked_lab):
            picked_rgb.append(rgb)
            picked_lab.append(lab)
            if len(picked_rgb) == 3:
                break

    if not picked_rgb:
        return DEFAULT_ARTWORK_PALETTE

    primary = picked_rgb[0]
    secondary = picked_rgb[1] if len(picked_rgb) >= 2 else DEFAULT_ARTWORK_PALETTE[1]
    if len(picked_rgb) >= 3:
        ambient = picked_rgb[2]
    else:
        ambient = _clamp_rgb(
            (int(primary[0] * 0.35), int(primary[1] * 0.35), int(primary[2] * 0.35))
        )
    return (primary, secondary, ambient)


def extract_artwork_palette(source: bytes | Path | None) -> Palette3:
    """Extracts (primary, secondary, ambient) RGB colors using CIELAB perceptual spacing."""
    if source is None:
        return DEFAULT_ARTWORK_PALETTE
    try:
        if isinstance(source, Path):
            if not source.exists():
                return DEFAULT_ARTWORK_PALETTE
            with Image.open(source) as im:
                candidates = _quantize_candidates(im)
        else:
            if not source:
                return DEFAULT_ARTWORK_PALETTE
            with Image.open(BytesIO(source)) as im:
                candidates = _quantize_candidates(im)
        return _select_distinct_palette(candidates)
    except Exception as exc:
        logging.debug("Artwork palette extraction failed (%s); using fallback.", exc)
        return DEFAULT_ARTWORK_PALETTE


async def _read_thumbnail_bytes(thumbnail_ref) -> bytes | None:
    if thumbnail_ref is None or _WinRTBuffer is None or _StreamOpts is None:
        return None
    stream = await thumbnail_ref.open_read_async()
    size = int(getattr(stream, "size", 0) or 0)
    if size <= 0 or size > 5_000_000:
        return None
    buf = _WinRTBuffer(size)
    await stream.read_async(buf, size, _StreamOpts.NONE)
    return bytes(buf)


async def _read_session_properties(session) -> tuple[str, str, str, bytes | None]:
    props = await session.try_get_media_properties_async()
    if props is None:
        return ("", "", "", None)
    title = str(getattr(props, "title", "") or "")
    artist = str(getattr(props, "artist", "") or "")
    album = str(getattr(props, "album_title", "") or "")
    thumb = getattr(props, "thumbnail", None)
    artwork = await _read_thumbnail_bytes(thumb) if thumb is not None else None
    return (title, artist, album, artwork)


async def _fetch_smtc_snapshot_async() -> MediaSessionSnapshot:
    if not HAS_WINRT_SMTC or _SMTCManager is None:
        return MediaSessionSnapshot()

    manager = await _SMTCManager.request_async()
    session = manager.get_current_session()
    if session is None:
        return MediaSessionSnapshot()

    app_id = str(getattr(session, "source_app_user_model_id", "") or "")
    info = session.get_playback_info()
    status = getattr(info, "playback_status", None) if info is not None else None
    is_playing = bool(_SMTCStatus is not None and status == _SMTCStatus.PLAYING)

    title, artist, album, artwork_bytes = ("", "", "", None)
    try:
        title, artist, album, artwork_bytes = await _read_session_properties(session)
    except Exception as exc:
        logging.debug("SMTC media properties unavailable (%s); keeping partial metadata.", exc)

    return MediaSessionSnapshot(
        app_id=app_id,
        title=title,
        artist=artist,
        album=album,
        is_playing=is_playing,
        artwork_bytes=artwork_bytes,
    )


def _run_coro_safe(coro, timeout: float = 1.5) -> MediaSessionSnapshot:
    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(asyncio.wait_for(coro, timeout=timeout))
        finally:
            loop.close()
    except Exception as exc:
        logging.debug("SMTC query skipped/failed (%s); returning empty snapshot.", exc)
        return MediaSessionSnapshot()


def get_smtc_snapshot() -> MediaSessionSnapshot:
    """Safely retrieves current Windows SMTC playback state, metadata, and artwork bytes."""
    if not HAS_WINRT_SMTC:
        return MediaSessionSnapshot()
    return _run_coro_safe(_fetch_smtc_snapshot_async())
