from __future__ import annotations

import unittest

import numpy as np

from subject_color.colors import (
    delta_e_2000,
    hex_to_rgb,
    hsv_to_rgb,
    lab_to_rgb,
    rgb_to_hex,
    rgb_to_hsv,
    rgb_to_lab,
)


class TestDeltaE2000(unittest.TestCase):
    def test_sharma_reference_pairs(self):
        pairs = [
            ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
            ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
            ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
            ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0000),
            ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
        ]
        for lab1, lab2, expected in pairs:
            with self.subTest(lab1=lab1, lab2=lab2):
                self.assertAlmostEqual(float(delta_e_2000(lab1, lab2)), expected, places=3)

    def test_vectorized(self):
        a = np.array([[50.0, 2.6772, -79.7751], [50.0, 0.0, 0.0]])
        b = np.array([[50.0, 0.0, -82.7485], [50.0, -1.0, 2.0]])
        values = np.asarray(delta_e_2000(a, b))
        np.testing.assert_allclose(values, [2.0425, 2.3669], atol=1e-3)


class TestColorConversions(unittest.TestCase):
    def test_red_lab_and_roundtrip(self):
        lab = rgb_to_lab([255, 0, 0])
        np.testing.assert_allclose(lab.reshape(3), [53.2408, 80.0925, 67.2032], atol=1e-3)
        np.testing.assert_array_equal(lab_to_rgb(lab), [[255, 0, 0]])

    def test_roundtrip_sample_colors(self):
        colors = [
            (255, 255, 255),
            (0, 0, 0),
            (128, 128, 128),
            (12, 200, 99),
            (40, 90, 210),
            (225, 110, 35),
        ]
        for rgb in colors:
            with self.subTest(rgb=rgb):
                out = lab_to_rgb(rgb_to_lab([rgb]))[0]
                np.testing.assert_allclose(out, rgb, atol=2)

    def test_hsv_known(self):
        np.testing.assert_allclose(rgb_to_hsv([255, 0, 0])[0], [0, 1, 1], atol=1e-6)
        np.testing.assert_allclose(rgb_to_hsv([0, 255, 0])[0], [120, 1, 1], atol=1e-6)
        np.testing.assert_allclose(rgb_to_hsv([0, 0, 255])[0], [240, 1, 1], atol=1e-6)
        np.testing.assert_allclose(rgb_to_hsv([128, 128, 128])[0], [0, 0, 128 / 255], atol=1e-6)
        np.testing.assert_array_equal(hsv_to_rgb([240, 1, 1]), [[0, 0, 255]])

    def test_hex(self):
        self.assertEqual(rgb_to_hex([0, 0, 0]), "#000000")
        self.assertEqual(rgb_to_hex([255, 255, 255]), "#FFFFFF")
        self.assertEqual(rgb_to_hex([1, 2, 3]), "#010203")
        np.testing.assert_array_equal(hex_to_rgb("#0f56bb"), [15, 86, 187])

    def test_gray_has_no_hue(self):
        np.testing.assert_allclose(rgb_to_hsv([90, 90, 90])[0, 1:], [0, 90 / 255], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
