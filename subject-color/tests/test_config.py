from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

import yaml

from subject_color.config import Config, apply_overrides, load_config, validate_config
from subject_color.errors import ConfigError


class TestConfig(unittest.TestCase):
    def test_load_default(self):
        cfg = load_config()
        self.assertGreaterEqual(cfg.get("clustering.k"), 1)
        self.assertEqual(cfg.get("filters.saturation.mode"), "auto")

    def test_override(self):
        cfg = load_config(overrides=["clustering.k=7", "filters.background.deltae_threshold=14.5"])
        self.assertEqual(cfg.get("clustering.k"), 7)
        self.assertAlmostEqual(cfg.get("filters.background.deltae_threshold"), 14.5)

    def test_unknown_override_rejected(self):
        with self.assertRaises(ConfigError):
            load_config(overrides=["clustering.nonexistent=1"])

    def test_invalid_k_range_rejected(self):
        cfg = load_config()
        data = copy.deepcopy(cfg.to_dict())
        data["clustering"]["k_min"] = 9
        data["clustering"]["k_max"] = 5
        with self.assertRaises(ConfigError):
            validate_config(Config(data))

    def test_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.yaml"
            path.write_text("clustering:\n  k_min: 9\n  k_max: 5\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_config("definitely-not-here.yaml")

    def test_apply_overrides_bad_syntax(self):
        cfg = load_config()
        with self.assertRaises(ConfigError):
            apply_overrides(cfg, ["no_equals_sign"])

    def test_partial_config_merges_with_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "partial.yaml"
            path.write_text("clustering:\n  k: 7\n", encoding="utf-8")
            cfg = load_config(path)
        self.assertEqual(cfg.get("clustering.k"), 7)
        self.assertTrue(cfg.get("preprocess.denoise"))
        self.assertEqual(cfg.get("mask.erode_pixels"), 3)

    def test_yaml_roundtrip(self):
        cfg = load_config()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "copy.yaml"
            path.write_text(yaml.safe_dump(cfg.to_dict(), allow_unicode=True), encoding="utf-8")
            again = load_config(path)
            self.assertEqual(again.get("mask.erode_pixels"), cfg.get("mask.erode_pixels"))


if __name__ == "__main__":
    unittest.main()
