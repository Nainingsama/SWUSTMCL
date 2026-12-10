"""显著性：谱残差（Spectral Residual）+ 可选中心先验。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import Config


@dataclass
class SaliencyResult:
    map: np.ndarray          # 全尺寸、融合中心先验后的 [0,1]
    raw: np.ndarray          # 全尺寸、未融合的 [0,1]
    concentration: float     # 前 (1-q) 比例像素占全部能量
    center_contrast: float   # 中心区域均值 / 边缘区域均值


def _normalize_robust(values: np.ndarray, low_p: float, high_p: float) -> np.ndarray:
    lo = float(np.percentile(values, low_p))
    hi = float(np.percentile(values, high_p))
    if hi - lo < 1e-12:
        return np.zeros_like(values, dtype=np.float32)
    return np.clip((values - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


def _center_prior(shape: tuple[int, int]) -> np.ndarray:
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    cx = (width - 1) / 2.0
    cy = (height - 1) / 2.0
    max_dist = float(np.hypot(cx, cy)) or 1.0
    dist = np.hypot(xx - cx, yy - cy) / max_dist
    return np.clip(1.0 - dist, 0.0, 1.0)


def _region_metrics(saliency: np.ndarray, cfg: Config) -> tuple[float, float]:
    height, width = saliency.shape
    q = float(cfg.get("scene.generic.saliency_top_quantile"))
    threshold = float(np.quantile(saliency, q))
    top = saliency >= threshold
    total = float(np.sum(saliency))
    concentration = float(np.sum(saliency[top]) / total) if total > 1e-12 else 0.0

    center_fraction = float(cfg.get("saliency.center_fraction"))
    border_fraction = float(cfg.get("saliency.border_fraction"))
    cy0 = int(round(height * (0.5 - center_fraction / 2)))
    cy1 = int(round(height * (0.5 + center_fraction / 2)))
    cx0 = int(round(width * (0.5 - center_fraction / 2)))
    cx1 = int(round(width * (0.5 + center_fraction / 2)))
    center = saliency[cy0:cy1, cx0:cx1]
    center_mean = float(np.mean(center)) if center.size else 0.0

    margin_y = max(1, int(round(height * border_fraction)))
    margin_x = max(1, int(round(width * border_fraction)))
    border_values = np.concatenate(
        [
            saliency[:margin_y, :].reshape(-1),
            saliency[-margin_y:, :].reshape(-1),
            saliency[:, :margin_x].reshape(-1),
            saliency[:, -margin_x:].reshape(-1),
        ]
    )
    border_mean = float(np.mean(border_values)) if border_values.size else 0.0
    center_contrast = center_mean / max(border_mean, 1e-6)
    return concentration, center_contrast


def compute_saliency(rgb: np.ndarray, cfg: Config) -> SaliencyResult:
    height, width = rgb.shape[:2]
    max_side = int(cfg.get("saliency.max_side"))
    scale = min(1.0, max_side / float(max(height, width)))
    small_w = max(8, int(round(width * scale)))
    small_h = max(8, int(round(height * scale)))

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    if (small_w, small_h) != (width, height):
        gray = cv2.resize(gray, (small_w, small_h), interpolation=cv2.INTER_AREA)

    spectrum = np.fft.fft2(gray)
    amplitude = np.abs(spectrum)
    phase = np.angle(spectrum)
    log_amplitude = np.log(amplitude + 1e-8)
    avg_log = cv2.blur(log_amplitude, (3, 3))
    residual = log_amplitude - avg_log
    sal = np.abs(np.fft.ifft2(np.exp(residual + 1j * phase))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), float(cfg.get("saliency.blur_sigma")))
    raw_small = _normalize_robust(
        sal,
        float(cfg.get("saliency.robust_low_percentile")),
        float(cfg.get("saliency.robust_high_percentile")),
    )

    concentration, center_contrast = _region_metrics(raw_small, cfg)

    prior_small = _center_prior((small_h, small_w))
    weight = float(cfg.get("saliency.center_prior_weight"))
    fused_small = np.clip((1.0 - weight) * raw_small + weight * prior_small, 0.0, 1.0)

    raw = cv2.resize(raw_small, (width, height), interpolation=cv2.INTER_CUBIC)
    fused = cv2.resize(fused_small, (width, height), interpolation=cv2.INTER_CUBIC)
    return SaliencyResult(
        map=np.clip(fused, 0.0, 1.0).astype(np.float32),
        raw=np.clip(raw, 0.0, 1.0).astype(np.float32),
        concentration=float(concentration),
        center_contrast=float(center_contrast),
    )
