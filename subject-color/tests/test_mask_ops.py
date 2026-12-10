from __future__ import annotations

import unittest

import numpy as np

from subject_color.mask_ops import (
    border_leak_ratio,
    erode,
    fill_small_holes,
    keep_components,
    morphology,
    postprocess_mask,
)
from tests.helpers import test_config


class TestMaskOps(unittest.TestCase):
    def setUp(self):
        self.cfg = test_config()

    def test_keep_largest_and_ratio_components(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[10:40, 10:40] = True       # 900 px
        mask[70:75, 70:75] = True       # 25 px，低于 900*0.18
        kept, before, count = keep_components(mask, 0.18, 24)
        self.assertEqual(before, 2)
        self.assertEqual(count, 1)
        self.assertTrue(kept[20, 20])
        self.assertFalse(kept[72, 72])

    def test_morphology_removes_single_pixel_noise(self):
        mask = np.zeros((80, 80), dtype=bool)
        mask[20:60, 20:60] = True
        mask[5, 5] = True
        cleaned = morphology(mask, 5, 9)
        self.assertFalse(cleaned[5, 5])
        self.assertTrue(cleaned[40, 40])

    def test_fill_small_hole_but_not_large_hole(self):
        small = np.zeros((100, 100), dtype=bool)
        small[20:80, 20:80] = True
        small[48:52, 48:52] = False  # 16 px = 0.16%
        filled, count = fill_small_holes(small, 0.03)
        self.assertEqual(count, 1)
        self.assertTrue(filled[50, 50])

        large = np.zeros((100, 100), dtype=bool)
        large[10:90, 10:90] = True
        large[35:65, 35:65] = False  # 9%
        not_filled, count = fill_small_holes(large, 0.03)
        self.assertEqual(count, 0)
        self.assertFalse(not_filled[50, 50])

    def test_erode_reduces_area(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[20:80, 20:80] = True
        eroded = erode(mask, 3)
        self.assertLess(eroded.sum(), mask.sum())
        self.assertTrue(eroded[50, 50])

    def test_border_leak(self):
        full = np.ones((100, 100), dtype=bool)
        empty = np.zeros((100, 100), dtype=bool)
        self.assertAlmostEqual(border_leak_ratio(full, 0.04), 1.0)
        self.assertEqual(border_leak_ratio(empty, 0.04), 0.0)
        center = np.zeros((100, 100), dtype=bool)
        center[30:70, 30:70] = True
        self.assertEqual(border_leak_ratio(center, 0.04), 0.0)

    def test_postprocess_success_and_failures(self):
        alpha = np.full((200, 200), 255, dtype=np.uint8)
        ok = np.zeros((200, 200), dtype=bool)
        ok[50:150, 50:150] = True
        result = postprocess_mask(ok, alpha, self.cfg)
        self.assertIsNone(result.failure_reason)
        self.assertGreater(result.area_ratio, 0.1)

        too_large = np.ones((200, 200), dtype=bool)
        result = postprocess_mask(too_large, alpha, self.cfg)
        self.assertIsNotNone(result.failure_reason)
        self.assertTrue(result.failure_reason.startswith("mask_too_large"))

        too_small = np.zeros((200, 200), dtype=bool)
        too_small[80:110, 80:110] = True
        result = postprocess_mask(too_small, alpha, self.cfg)
        self.assertIsNotNone(result.failure_reason)

        empty = np.zeros((200, 200), dtype=bool)
        result = postprocess_mask(empty, alpha, self.cfg)
        self.assertEqual(result.failure_reason, "empty_mask")

    def test_alpha_is_respected(self):
        mask = np.ones((100, 100), dtype=bool)
        alpha = np.zeros((100, 100), dtype=np.uint8)
        alpha[20:80, 20:80] = 255
        result = postprocess_mask(mask, alpha, self.cfg)
        self.assertIsNone(result.failure_reason)
        self.assertLess(result.area_ratio, 0.4)


if __name__ == "__main__":
    unittest.main()
