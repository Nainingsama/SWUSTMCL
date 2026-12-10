from __future__ import annotations

import unittest

from subject_color.colors import hex_to_rgb, rgb_to_lab, delta_e_2000
from subject_color.pipeline import analyze_image
from tests.helpers import assert_color_schema, assert_hue_near, color_delta, test_config
from tests.synthetic import generic_rgb, landscape_rgb, portrait_rgb, product_rgb


class TestPipelineScenes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = test_config()
        cls.product = analyze_image(product_rgb(), cfg=cls.cfg, image_name="product.png")
        cls.portrait = analyze_image(portrait_rgb(), cfg=cls.cfg, image_name="portrait.png")
        cls.generic = analyze_image(generic_rgb(), cfg=cls.cfg, image_name="generic.png")
        cls.landscape = analyze_image(landscape_rgb(), cfg=cls.cfg, image_name="landscape.png")

    def test_product_uses_product_color_not_white_background(self):
        result = self.product
        self.assertEqual(result["scene"], "product")
        self.assertEqual(result["scene_detail"]["detected"], "product")
        self.assertFalse(result["scene_detail"]["downgraded"])
        primary = result["primary"]
        assert_color_schema(self, primary)
        self.assertEqual(primary["role"], "primary")
        # 商品是红色：R 通道占优，不能是白/灰背景
        r, g, b = primary["rgb"]
        self.assertGreater(r, g + 60)
        self.assertGreater(r, b + 60)
        self.assertGreater(primary["hsv"][1], 0.45)
        self.assertGreater(primary["ratio"], 0.30)
        self.assertGreater(result["confidence"], 0.65)
        # 整图主色仍应是白色背景，证明“主体色”和“整图主色”是两套结果
        self.assertLess(
            float(
                delta_e_2000(
                    rgb_to_lab(hex_to_rgb(result["main_tone"]["hex"])).reshape(3),
                    rgb_to_lab([246, 246, 246]).reshape(3),
                )
            ),
            8.0,
        )
        for secondary in result["secondary"]:
            assert_color_schema(self, secondary)
            self.assertEqual(secondary["role"], "secondary")
        assert_color_schema(self, result["main_tone"])
        self.assertEqual(result["main_tone"]["role"], "main_tone")
        self.assertEqual(result["color_tendency"]["hue_family"], "红色系")
        self.assertEqual(result["color_tendency"]["temperature"], "暖")

    def test_portrait_not_dominated_by_background(self):
        result = self.portrait
        self.assertEqual(result["scene"], "portrait")
        self.assertEqual(result["scene_detail"]["detected"], "portrait")
        primary = result["primary"]
        assert_color_schema(self, primary)
        # 衣服是橙色；背景是蓝灰色，不能被背景带偏
        self.assertLess(color_delta(self, primary, "#E16E23"), 20.0)
        assert_hue_near(self, primary, 28.0, 18.0)
        self.assertGreater(primary["ratio"], 0.30)
        self.assertGreater(result["confidence"], 0.50)
        self.assertGreater(primary["delta_e_background"], 15.0)

    def test_generic_subject_on_cluttered_background(self):
        result = self.generic
        self.assertEqual(result["scene"], "generic")
        self.assertEqual(result["scene_detail"]["detected"], "generic")
        primary = result["primary"]
        assert_color_schema(self, primary)
        self.assertLess(color_delta(self, primary, "#285AD2"), 20.0)
        assert_hue_near(self, primary, 220.0, 20.0)
        self.assertGreater(primary["ratio"], 0.25)
        self.assertGreater(result["confidence"], 0.50)

    def test_landscape_downgrades_to_global_tone(self):
        result = self.landscape
        self.assertEqual(result["scene"], "global")
        self.assertTrue(result["scene_detail"]["downgraded"])
        self.assertEqual(result["scene_detail"]["downgrade_reason"], "scene_router_no_subject")
        warnings = "\n".join(result["warnings"])
        self.assertIn("no_clear_subject", warnings)
        self.assertIn("segmentation_downgraded", warnings)
        self.assertFalse(result["confidence_detail"]["subject_color_clear"])
        self.assertLessEqual(result["confidence"], 0.5)
        assert_color_schema(self, result["primary"])
        assert_color_schema(self, result["main_tone"])
        # 降级时 primary 即整图主色
        self.assertEqual(result["primary"]["hex"], result["main_tone"]["hex"])
        self.assertEqual(result["primary"]["role"], "primary")
        self.assertEqual(result["main_tone"]["role"], "main_tone")

    def test_kmeans_reproducible(self):
        again = analyze_image(product_rgb(), cfg=test_config(), image_name="product.png")
        self.assertEqual(again["primary"]["hex"], self.product["primary"]["hex"])
        self.assertEqual(again["primary"]["score"], self.product["primary"]["score"])
        self.assertEqual(
            [c["hex"] for c in again["secondary"]],
            [c["hex"] for c in self.product["secondary"]],
        )
        self.assertEqual(
            [c["score"] for c in again["diagnostics"]["clusters"]],
            [c["score"] for c in self.product["diagnostics"]["clusters"]],
        )

    def test_json_structure_and_tendency(self):
        for result in (self.product, self.portrait, self.generic, self.landscape):
            with self.subTest(scene=result["scene"]):
                self.assertIn("primary", result)
                self.assertIn("secondary", result)
                self.assertIn("main_tone", result)
                self.assertIn("color_tendency", result)
                self.assertIn("confidence", result)
                self.assertIn("warnings", result)
                self.assertIsInstance(result["warnings"], list)
                tendency = result["color_tendency"]
                for key in ("hue_family", "temperature", "saturation_level", "lightness_level", "description"):
                    self.assertIn(key, tendency)
                self.assertIn(tendency["temperature"], ("暖", "冷", "中性"))


if __name__ == "__main__":
    unittest.main()
