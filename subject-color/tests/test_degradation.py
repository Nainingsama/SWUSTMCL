from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from subject_color.errors import ImageLoadError
from subject_color.pipeline import analyze_file, analyze_image
from tests.helpers import assert_color_schema, color_delta, test_config
from tests.synthetic import (
    gray_rgb,
    save_gray,
    save_rgba,
    solid_rgb,
    transparent_circle_rgba,
)


class TestDegradationPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = test_config()

    def test_all_white(self):
        result = analyze_image(solid_rgb((255, 255, 255)), cfg=self.cfg, image_name="white.png")
        self.assertEqual(result["scene"], "global")
        warnings = "\n".join(result["warnings"])
        self.assertIn("all_white_image", warnings)
        self.assertIn("segmentation_downgraded", warnings)
        self.assertEqual(result["primary"]["hex"], result["main_tone"]["hex"])
        self.assertLessEqual(result["confidence"], 0.5)
        self.assertFalse(result["confidence_detail"]["subject_color_clear"])

    def test_all_black(self):
        result = analyze_image(solid_rgb((0, 0, 0)), cfg=self.cfg, image_name="black.png")
        self.assertEqual(result["scene"], "global")
        warnings = "\n".join(result["warnings"])
        self.assertIn("all_black_image", warnings)
        self.assertIn("segmentation_downgraded", warnings)
        self.assertEqual(result["primary"]["hex"], "#000000")

    def test_grayscale_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = save_gray(Path(tmp) / "gray.png", gray_rgb())
            result = analyze_file(path, cfg=self.cfg)
        self.assertIn("grayscale_image", "\n".join(result["warnings"]))
        assert_color_schema(self, result["primary"])
        assert_color_schema(self, result["main_tone"])

    def test_transparent_png_uses_alpha_as_subject(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = save_rgba(Path(tmp) / "alpha.png", transparent_circle_rgba())
            result = analyze_file(path, cfg=self.cfg)
        self.assertEqual(result["scene"], "generic")
        self.assertIn("transparent_background", result["scene_detail"]["reasons"])
        self.assertEqual(result["diagnostics"]["segmentation"]["method"], "transparent_alpha_mask")
        self.assertGreater(result["confidence"], 0.80)
        self.assertLess(color_delta(self, result["primary"], "#C82828"), 12.0)
        self.assertNotIn(
            "primary_close_to_background", "\n".join(result["warnings"])
        )

    def test_fully_transparent_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            rgba = transparent_circle_rgba()
            rgba[..., 3] = 0
            path = save_rgba(Path(tmp) / "empty.png", rgba)
            with self.assertRaises(ImageLoadError):
                analyze_file(path, cfg=self.cfg)

    def test_gray_product_on_white(self):
        import numpy as np
        import cv2

        rgb = np.full((300, 300, 3), 250, dtype=np.uint8)
        cv2.rectangle(rgb, (90, 70), (210, 230), (128, 128, 128), -1)
        result = analyze_image(rgb, cfg=self.cfg, image_name="gray_product.png")
        self.assertEqual(result["scene"], "product")
        self.assertLess(color_delta(self, result["primary"], "#808080"), 10.0)
        self.assertIn("primary_is_grayish", "\n".join(result["warnings"]))

    def test_corrupt_image_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.png"
            path.write_bytes(b"not an image")
            with self.assertRaises(ImageLoadError):
                analyze_file(path, cfg=self.cfg)


if __name__ == "__main__":
    unittest.main()
