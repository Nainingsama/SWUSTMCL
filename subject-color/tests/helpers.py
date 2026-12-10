"""测试辅助：配置、颜色断言。"""

from __future__ import annotations

import unittest

from subject_color.colors import delta_e_2000, hex_to_rgb, hue_distance, rgb_to_lab


def test_config():
    from subject_color.config import load_config

    return load_config(
        overrides=[
            "preprocess.denoise=false",
            "preprocess.max_side=480",
            "preprocess.min_side=0",
        ]
    )


def assert_color_schema(case: unittest.TestCase, color: dict) -> None:
    for key in ("hex", "rgb", "hsv", "ratio", "score", "role"):
        case.assertIn(key, color)
    case.assertRegex(color["hex"], r"^#[0-9A-F]{6}$")
    case.assertIsInstance(color["rgb"], list)
    case.assertEqual(len(color["rgb"]), 3)
    case.assertTrue(all(isinstance(v, int) and 0 <= v <= 255 for v in color["rgb"]))
    case.assertIsInstance(color["hsv"], list)
    case.assertEqual(len(color["hsv"]), 3)
    case.assertTrue(0 <= color["hsv"][0] < 360)
    case.assertTrue(0 <= color["hsv"][1] <= 1)
    case.assertTrue(0 <= color["hsv"][2] <= 1)
    case.assertTrue(0 <= color["ratio"] <= 1)
    case.assertTrue(0 <= color["score"] <= 1)
    case.assertIsInstance(color["role"], str)
    case.assertTrue(color["role"])


def color_delta(case: unittest.TestCase, color: dict, expected_hex: str) -> float:
    actual = rgb_to_lab(hex_to_rgb(color["hex"])).reshape(3)
    expected = rgb_to_lab(hex_to_rgb(expected_hex)).reshape(3)
    return float(delta_e_2000(actual, expected))


def assert_hue_near(case: unittest.TestCase, color: dict, expected_hue: float, tolerance: float = 25.0) -> None:
    distance = hue_distance(color["hsv"][0], expected_hue)
    case.assertLessEqual(distance, tolerance, f"hue {color['hsv'][0]} 与期望 {expected_hue} 相差 {distance}")


