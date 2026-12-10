"""背景估计：边框背景（场景路由/纯色底分割）与 mask 外背景（像素过滤）。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .colors import delta_e_2000, rgb_to_hsv, rgb_to_lab
from .config import Config


@dataclass
class BorderBackground:
    lab: np.ndarray
    rgb: np.ndarray
    uniformity: float
    border_std: float
    corner_std: float
    width_px: int
    sample_count: int
    white_like: bool
    is_solid: bool
    valid: bool


def border_mask(shape: tuple[int, int], ratio: float) -> np.ndarray:
    height, width = shape[:2]
    width_px = max(1, int(round(min(height, width) * float(ratio))))
    mask = np.zeros((height, width), dtype=bool)
    mask[:width_px, :] = True
    mask[-width_px:, :] = True
    mask[:, :width_px] = True
    mask[:, -width_px:] = True
    return mask


def estimate_border_background(rgb: np.ndarray, alpha: np.ndarray, cfg: Config) -> BorderBackground:
    height, width = rgb.shape[:2]
    ratio = float(cfg.get("scene.border_width_ratio"))
    bmask = border_mask((height, width), ratio)
    valid = bmask & (alpha > 0)
    if not np.any(valid):
        # 几乎全透明时退化为全图有效像素
        valid = alpha > 0
    if not np.any(valid):
        empty = np.zeros(3, dtype=np.float64)
        return BorderBackground(empty, np.zeros(3, dtype=np.uint8), 0.0, 0.0, 0.0, 0, 0, False, False, False)

    pixels = rgb[valid]
    lab = rgb_to_lab(pixels)
    median_lab = np.median(lab, axis=0)
    median_rgb = np.median(pixels, axis=0).astype(np.uint8)

    delta = delta_e_2000(lab, median_lab)
    delta = np.asarray(delta, dtype=np.float64)
    uniform_deltae = float(cfg.get("scene.uniform_deltae"))
    uniformity = float(np.mean(delta <= uniform_deltae))

    border_std = float(np.max(np.std(lab, axis=0)))

    patch_ratio = float(cfg.get("scene.corner_patch_ratio"))
    patch = max(4, int(round(min(height, width) * patch_ratio)))
    patch = min(patch, height // 2, width // 2)
    corner_stds: list[float] = []
    for y0, x0 in ((0, 0), (0, width - patch), (height - patch, 0), (height - patch, width - patch)):
        patch_rgb = rgb[y0 : y0 + patch, x0 : x0 + patch]
        patch_alpha = alpha[y0 : y0 + patch, x0 : x0 + patch] > 0
        values = patch_rgb[patch_alpha]
        if values.size < 3:
            continue
        corner_stds.append(float(np.max(np.std(rgb_to_lab(values), axis=0))))
    corner_std = max(corner_stds) if corner_stds else 0.0

    hsv = rgb_to_hsv(median_rgb.reshape(1, 3))[0]
    white_like = bool(
        hsv[2] >= float(cfg.get("scene.white_like_v_min"))
        and hsv[1] <= float(cfg.get("scene.white_like_s_max"))
    )
    is_solid = bool(
        uniformity >= float(cfg.get("scene.solid_min_uniformity"))
        and corner_std <= float(cfg.get("scene.solid_max_corner_std"))
        and border_std <= float(cfg.get("scene.solid_max_border_std"))
    )
    return BorderBackground(
        lab=median_lab,
        rgb=median_rgb,
        uniformity=uniformity,
        border_std=border_std,
        corner_std=corner_std,
        width_px=max(1, int(round(min(height, width) * ratio))),
        sample_count=int(np.count_nonzero(valid)),
        white_like=white_like,
        is_solid=is_solid,
        valid=True,
    )


@dataclass
class MaskBackground:
    lab: np.ndarray | None
    rgb: np.ndarray | None
    uniformity: float
    sample_count: int
    outside_ratio: float
    valid: bool
    warning: str | None = None


def _evenly_spaced_indices(total: int, limit: int) -> np.ndarray:
    if total <= limit:
        return np.arange(total)
    return np.linspace(0, total - 1, num=limit, dtype=np.int64)


def estimate_mask_background(
    rgb: np.ndarray,
    mask: np.ndarray,
    alpha: np.ndarray,
    cfg: Config,
) -> MaskBackground:
    outside = (mask == 0) & (alpha > 0)
    outside_ratio = float(np.count_nonzero(outside) / max(1, np.count_nonzero(alpha > 0)))
    total = int(np.count_nonzero(outside))
    min_ratio = float(cfg.get("filters.background.min_outside_ratio"))
    if total == 0 or outside_ratio < min_ratio:
        return MaskBackground(
            lab=None,
            rgb=None,
            uniformity=0.0,
            sample_count=0,
            outside_ratio=outside_ratio,
            valid=False,
            warning=f"background_estimate_unavailable: mask 外有效像素仅 {outside_ratio:.2%}",
        )

    max_samples = int(cfg.get("filters.background.max_samples"))
    flat_idx = np.flatnonzero(outside.reshape(-1))
    if flat_idx.size > max_samples:
        flat_idx = flat_idx[_evenly_spaced_indices(flat_idx.size, max_samples)]
    pixels = rgb.reshape(-1, 3)[flat_idx]
    lab = rgb_to_lab(pixels)
    median_lab = np.median(lab, axis=0)
    median_rgb = np.median(pixels, axis=0).astype(np.uint8)
    delta = np.asarray(delta_e_2000(lab, median_lab), dtype=np.float64)
    uniformity = float(np.mean(delta <= float(cfg.get("scene.uniform_deltae"))))
    warning = None
    if uniformity < float(cfg.get("filters.background.uniformity_warn_below")):
        warning = f"background_not_uniform: mask 外背景均匀度仅 {uniformity:.2f}"
    return MaskBackground(
        lab=median_lab,
        rgb=median_rgb,
        uniformity=uniformity,
        sample_count=int(pixels.shape[0]),
        outside_ratio=outside_ratio,
        valid=True,
        warning=warning,
    )
