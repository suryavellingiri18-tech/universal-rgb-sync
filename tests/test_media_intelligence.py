from io import BytesIO
import unittest
from unittest.mock import patch
from PIL import Image
from rgb_sync.media_intelligence import (
    DEFAULT_ARTWORK_PALETTE,
    MediaSessionSnapshot,
    extract_artwork_palette,
    get_smtc_snapshot,
    lab_distance,
    rgb_to_lab,
)


def _png_bytes_from_tri_band(
    c1: tuple[int, int, int], c2: tuple[int, int, int], c3: tuple[int, int, int]
) -> bytes:
    img = Image.new("RGB", (90, 30))
    for x in range(90):
        col = c1 if x < 30 else (c2 if x < 60 else c3)
        for y in range(30):
            img.putpixel((x, y), col)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestMediaIntelligence(unittest.TestCase):
    def test_extract_artwork_palette_returns_three_distinct_colors(self) -> None:
        raw = _png_bytes_from_tri_band((230, 45, 45), (30, 140, 235), (235, 190, 35))
        primary, secondary, ambient = extract_artwork_palette(raw)

        self.assertEqual(len({primary, secondary, ambient}), 3)
        d12 = lab_distance(rgb_to_lab(primary), rgb_to_lab(secondary))
        d13 = lab_distance(rgb_to_lab(primary), rgb_to_lab(ambient))
        self.assertGreater(d12, 20.0)
        self.assertGreater(d13, 20.0)

    def test_extract_artwork_palette_fallback_on_invalid_or_missing_bytes(self) -> None:
        self.assertEqual(extract_artwork_palette(None), DEFAULT_ARTWORK_PALETTE)
        self.assertEqual(extract_artwork_palette(b"corrupt-image-bytes"), DEFAULT_ARTWORK_PALETTE)

    def test_get_smtc_snapshot_graceful_when_winrt_missing(self) -> None:
        with patch("rgb_sync.media_intelligence.HAS_WINRT_SMTC", False):
            snap = get_smtc_snapshot()
        self.assertEqual(snap, MediaSessionSnapshot())
        self.assertFalse(snap.is_playing)


if __name__ == "__main__":
    unittest.main()
