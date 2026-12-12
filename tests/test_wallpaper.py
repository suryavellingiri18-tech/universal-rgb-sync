from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from rgb_sync.wallpaper import extract_top_two_colors, get_active_desktop_wallpaper


class TestWallpaperExtraction(unittest.TestCase):
    def _save_temp_image(self, img: Image.Image) -> Path:
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        path = Path(tmp.name)
        img.save(path)
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return path

    def test_two_tone_wallpaper_extracts_distinct_colors(self) -> None:
        img = Image.new("RGB", (100, 100), (220, 30, 30))
        for x in range(60, 100):
            for y in range(100):
                img.putpixel((x, y), (20, 90, 230))
        path = self._save_temp_image(img)

        primary, secondary = extract_top_two_colors(path)
        self.assertGreater(primary[0], 200)
        self.assertGreater(secondary[2], 200)
        self.assertNotEqual(primary, secondary)

    def test_single_color_wallpaper_synthesizes_secondary(self) -> None:
        img = Image.new("RGB", (80, 80), (0, 180, 255))
        path = self._save_temp_image(img)

        primary, secondary = extract_top_two_colors(path)
        self.assertGreater(primary[2], 200)
        self.assertNotEqual(primary, secondary)

    def test_dark_grayscale_wallpaper_uses_safe_fallback(self) -> None:
        img = Image.new("RGB", (60, 60), (15, 15, 15))
        path = self._save_temp_image(img)

        primary, secondary = extract_top_two_colors(path)
        self.assertEqual(primary, (220, 230, 255))
        self.assertEqual(secondary, (140, 190, 255))

    def test_desktop_label_is_one_based_when_matched(self) -> None:
        wp = self._save_temp_image(Image.new("RGB", (20, 20), (10, 200, 100)))
        with patch(
            "rgb_sync.wallpaper._lookup_registry_desktop_wallpaper",
            return_value=("Desktop 2", wp),
        ):
            label, resolved_path = get_active_desktop_wallpaper()
        self.assertEqual(label, "Desktop 2")
        self.assertEqual(resolved_path, wp)


if __name__ == "__main__":
    unittest.main()
