"""可复现的合成测试图（不依赖外部素材）。

这些图不是“算法特判”，而是覆盖四类场景的典型构图：
- 白底商品：大面积纯白背景 + 中心高饱和商品
- 人像：复杂墙面背景 + 肤色人脸/手臂 + 大面积衣服
- 通用物体：杂乱彩色背景 + 中心蓝色物体
- 风景：平滑渐变、低对比、无明确主体
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def product_rgb(size: int = 480) -> np.ndarray:
    height = width = size
    rgb = np.full((height, width, 3), 248, dtype=np.uint8)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    vignette = ((xx - width / 2) ** 2 + (yy - height / 2) ** 2) / (
        (width / 2) ** 2 + (height / 2) ** 2
    )
    rgb = np.clip(rgb.astype(np.float32) - vignette[..., None] * 6.0, 0, 255).astype(np.uint8)
    cv2.rectangle(rgb, (150, 110), (330, 350), (190, 30, 40), -1)
    cv2.circle(rgb, (240, 210), 55, (210, 50, 60), -1)
    cv2.ellipse(rgb, (215, 180), (24, 40), -25, 0, 360, (245, 200, 200), -1)
    return rgb


def portrait_rgb(size: int = 480) -> np.ndarray:
    height = width = size
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    rgb[..., 0] = 50 + 40 * (xx / width) + 10 * (yy / height)
    rgb[..., 1] = 75 + 35 * (yy / height)
    rgb[..., 2] = 105 + 30 * (1 - xx / width)
    rgb += rng.normal(0, 4, rgb.shape).astype(np.float32)

    # 墙上的画框，制造非纯色背景
    cv2.rectangle(rgb, (40, 55), (135, 160), (120, 90, 55), -1)
    cv2.rectangle(rgb, (50, 65), (125, 150), (80, 110, 130), -1)
    # 衣服（主体色应为橙色）
    cv2.rectangle(rgb, (155, 235), (325, 430), (225, 110, 35), -1)
    cv2.ellipse(rgb, (240, 240), (88, 40), 0, 0, 180, (225, 110, 35), -1)
    # 脖子 / 脸 / 头发 / 五官
    cv2.rectangle(rgb, (225, 195), (255, 245), (210, 155, 125), -1)
    cv2.ellipse(rgb, (240, 145), (52, 66), 0, 0, 360, (224, 172, 140), -1)
    cv2.ellipse(rgb, (240, 128), (56, 50), 0, 180, 360, (55, 35, 28), -1)
    cv2.circle(rgb, (220, 145), 5, (40, 30, 30), -1)
    cv2.circle(rgb, (260, 145), 5, (40, 30, 30), -1)
    cv2.ellipse(rgb, (240, 175), (14, 8), 0, 0, 180, (150, 80, 75), 2)
    # 手臂肤色
    cv2.rectangle(rgb, (140, 265), (160, 370), (210, 155, 125), -1)
    cv2.rectangle(rgb, (320, 265), (340, 370), (210, 155, 125), -1)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def generic_rgb(size: int = 480) -> np.ndarray:
    height = width = size
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    rgb[..., 0] = 80 + 60 * (xx / width)
    rgb[..., 1] = 90 + 50 * (yy / height)
    rgb[..., 2] = 70 + 40 * ((xx + yy) / (2 * width))
    rgb += rng.normal(0, 18, rgb.shape).astype(np.float32)
    for _ in range(25):
        color = (
            int(rng.integers(40, 200)),
            int(rng.integers(40, 200)),
            int(rng.integers(40, 200)),
        )
        cv2.circle(
            rgb,
            (int(rng.integers(0, width)), int(rng.integers(0, height))),
            int(rng.integers(10, 35)),
            color,
            -1,
        )
    rgb = cv2.GaussianBlur(rgb, (0, 0), 1.2)
    cv2.rectangle(rgb, (205, 165), (275, 315), (40, 90, 210), -1)
    cv2.circle(rgb, (240, 165), 35, (40, 90, 210), -1)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def landscape_rgb(size: int = 480) -> np.ndarray:
    height = width = size
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    rgb[..., 0] = 95 + 80 * (yy / height)
    rgb[..., 1] = 130 + 70 * (yy / height)
    rgb[..., 2] = 205 - 45 * (yy / height)
    for index, (base_y, amplitude, color) in enumerate(
        [(300, 26, (70, 105, 95)), (360, 20, (55, 90, 70))]
    ):
        mask = (yy >= base_y + amplitude * np.sin(xx / 95 + index)).astype(np.float32)
        alpha = cv2.GaussianBlur(mask, (0, 0), 18)[..., None]
        rgb = rgb * (1 - alpha) + np.array(color, np.float32) * alpha
    rgb = cv2.GaussianBlur(rgb, (0, 0), 2)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def solid_rgb(color: tuple[int, int, int], size: int = 240) -> np.ndarray:
    return np.full((size, size, 3), color, dtype=np.uint8)


def gray_rgb(size: int = 240) -> np.ndarray:
    row = np.linspace(40, 210, size, dtype=np.uint8)
    return np.tile(row[None, :, None], (size, 1, 3))


def transparent_circle_rgba(size: int = 320) -> np.ndarray:
    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    cv2.circle(rgba, (size // 2, size // 2), size // 5, (200, 40, 40, 255), -1)
    return rgba


def save_rgb(path: Path, rgb: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb, "RGB").save(path)
    return path


def save_rgba(path: Path, rgba: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, "RGBA").save(path)
    return path


def save_gray(path: Path, gray: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if gray.ndim == 3:
        gray = gray[..., 0]
    Image.fromarray(gray, "L").save(path)
    return path
