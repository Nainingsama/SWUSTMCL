from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.synthetic import landscape_rgb, product_rgb, save_rgb

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_cli(args: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "subject_color", *args],
        cwd=PROJECT_ROOT,
        env=env,
        text=True,
        capture_output=True,
        encoding="utf-8",
    )


class TestCli(unittest.TestCase):
    def test_single_image_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = save_rgb(Path(tmp) / "product.png", product_rgb())
            proc = run_cli(
                [
                    str(image),
                    "--compact",
                    "--set",
                    "preprocess.denoise=false",
                    "--log-level",
                    "WARNING",
                ]
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["scene"], "product")
        self.assertEqual(payload["primary"]["role"], "primary")
        self.assertRegex(payload["primary"]["hex"], r"^#[0-9A-F]{6}$")

    def test_single_image_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = save_rgb(Path(tmp) / "product.png", product_rgb())
            out = Path(tmp) / "result.json"
            proc = run_cli(
                [
                    str(image),
                    "--out",
                    str(out),
                    "--set",
                    "preprocess.denoise=false",
                    "--log-level",
                    "ERROR",
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["primary"]["role"], "primary")
            self.assertTrue(out.is_file())

    def test_batch_with_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "images"
            root.mkdir()
            save_rgb(root / "product.png", product_rgb())
            save_rgb(root / "landscape.png", landscape_rgb())
            (root / "broken.png").write_bytes(b"broken")
            proc = run_cli(
                [
                    "--batch",
                    str(root),
                    "--compact",
                    "--set",
                    "preprocess.denoise=false",
                    "--log-level",
                    "ERROR",
                ]
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["summary"]["total"], 3)
            self.assertEqual(payload["summary"]["ok"], 2)
            self.assertEqual(payload["summary"]["failed"], 1)
            self.assertEqual(len(payload["results"]), 2)
            self.assertEqual(len(payload["errors"]), 1)

    def test_batch_recursive_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "images"
            (root / "sub").mkdir(parents=True)
            save_rgb(root / "product.png", product_rgb())
            save_rgb(root / "sub" / "landscape.png", landscape_rgb())
            out_dir = Path(tmp) / "out"
            proc = run_cli(
                [
                    "--batch",
                    str(root),
                    "--recursive",
                    "--out-dir",
                    str(out_dir),
                    "--compact",
                    "--set",
                    "preprocess.denoise=false",
                    "--log-level",
                    "ERROR",
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            files = sorted(out_dir.glob("*.json"))
            self.assertEqual(len(files), 3)  # 2 张图 + _summary.json
            self.assertTrue((out_dir / "_summary.json").is_file())

    def test_missing_image_returns_error_json(self):
        proc = run_cli(["nonexistent-image.png", "--compact", "--log-level", "ERROR"])
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertIn("error", payload)
        self.assertEqual(payload["error"]["type"], "ImageLoadError")

    def test_invalid_config_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "bad.yaml"
            config.write_text("clustering:\n  k_min: 9\n  k_max: 5\n", encoding="utf-8")
            proc = run_cli(["whatever.png", "--config", str(config)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("配置错误", proc.stderr)


if __name__ == "__main__":
    unittest.main()
