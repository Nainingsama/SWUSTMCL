from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from subject_color.errors import ImageLoadError
from subject_color.image_io import load_image
from tests.helpers import test_config


class TestImageIO(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = test_config()

    def test_exif_orientation(self):
        with tempfile.TemporaryDirectory() as tmp:
            rgb = np.zeros((80, 120, 3), dtype=np.uint8)
            rgb[:, :60] = (255, 0, 0)
            rgb[:, 60:] = (0, 0, 255)
            image = Image.fromarray(rgb, "RGB")
            exif = Image.Exif()
            exif[274] = 6  # Rotate 90 CW
            path = Path(tmp) / "oriented.jpg"
            image.save(path, exif=exif, quality=95)
            loaded = load_image(path, self.cfg)
        self.assertEqual(loaded.original_size, (80, 120))

    def test_grayscale_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            arr = np.tile(np.linspace(0, 255, 64, dtype=np.uint8)[None, :], (64, 1))
            path = Path(tmp) / "gray.png"
            Image.fromarray(arr, "L").save(path)
            loaded = load_image(path, self.cfg)
        self.assertTrue(loaded.grayscale)
        self.assertIn("grayscale_image", "\n".join(loaded.warnings))

    def test_alpha_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            rgba = np.zeros((64, 64, 4), dtype=np.uint8)
            rgba[16:48, 16:48] = (255, 0, 0, 255)
            path = Path(tmp) / "alpha.png"
            Image.fromarray(rgba, "RGBA").save(path)
            loaded = load_image(path, self.cfg)
        self.assertTrue(loaded.has_alpha)
        self.assertEqual(int((loaded.alpha > 0).sum()), 32 * 32)
        self.assertTrue(np.all(loaded.rgb[loaded.alpha == 0] == 255))

    def test_too_small(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tiny.png"
            Image.fromarray(np.zeros((8, 8, 3), dtype=np.uint8), "RGB").save(path)
            with self.assertRaises(ImageLoadError):
                load_image(path, self.cfg)

    def test_missing_file(self):
        with self.assertRaises(ImageLoadError):
            load_image("no-such-file.png", self.cfg)


if __name__ == "__main__":
    unittest.main()
