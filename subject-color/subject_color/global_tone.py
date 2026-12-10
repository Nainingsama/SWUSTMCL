"""整图主色调：不经过主体 mask，独立聚类，取占比最大的颜色簇。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from .clustering import cluster_lab
from .colors import chroma, lab_to_rgb, rgb_to_hex, rgb_to_hsv, rgb_to_lab
from .config import Config
from .errors import EmptyMaskError
from .scoring import ClusterFeature

log = logging.getLogger("subject_color.global")


@dataclass
class GlobalToneResult:
    main_tone: ClusterFeature
    features: list[ClusterFeature]
    sample_count: int
    dominance: float
    warnings: list[str] = field(default_factory=list)


def _resize(rgb: np.ndarray, alpha: np.ndarray, max_side: int) -> tuple[np.ndarray, np.ndarray]:
    height, width = rgb.shape[:2]
    long_side = max(height, width)
    if long_side <= max_side:
        return rgb, alpha
    scale = max_side / float(long_side)
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    resized_rgb = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)
    resized_alpha = cv2.resize(alpha, (new_w, new_h), interpolation=cv2.INTER_AREA)
    return resized_rgb, np.where(resized_alpha >= 127, 255, 0).astype(np.uint8)


def analyze_global_tone(rgb: np.ndarray, alpha: np.ndarray, cfg: Config) -> GlobalToneResult:
    max_side = int(cfg.get("global_tone.max_side"))
    small_rgb, small_alpha = _resize(rgb, alpha, max_side)
    valid = small_alpha > 0
    flat = np.flatnonzero(valid.reshape(-1))
    if flat.size == 0:
        raise EmptyMaskError("整图分析没有不透明像素")

    max_pixels = int(cfg.get("global_tone.max_pixels"))
    seed = int(cfg.get("global_tone.random_state"))
    warnings: list[str] = []
    if flat.size > max_pixels:
        rng = np.random.default_rng(seed)
        flat = np.sort(rng.choice(flat, size=max_pixels, replace=False))
    pixels = small_rgb.reshape(-1, 3)[flat]
    if pixels.shape[0] < int(cfg.get("global_tone.min_pixels")):
        warnings.append(
            f"global_tone_few_pixels: 整图采样仅 {pixels.shape[0]} 像素，主色统计可能不稳定"
        )

    lab = rgb_to_lab(pixels)
    clusters = cluster_lab(
        lab,
        cfg,
        k_override=int(cfg.get("global_tone.k")),
        random_state=seed,
    )
    total = int(clusters.labels.shape[0])
    features: list[ClusterFeature] = []
    gray_chroma = float(cfg.get("scoring.gray_chroma_threshold"))
    gray_sat = float(cfg.get("scoring.gray_saturation_threshold"))
    for idx in range(clusters.centers_lab.shape[0]):
        member = clusters.labels == idx
        count = int(np.count_nonzero(member))
        if count == 0:
            continue
        mean_lab = np.mean(lab[member], axis=0)
        color_rgb = lab_to_rgb(mean_lab)[0]
        hsv = rgb_to_hsv(color_rgb)[0]
        ratio = count / float(max(1, total))
        grayish = bool(chroma(mean_lab) <= gray_chroma or hsv[1] <= gray_sat)
        features.append(
            ClusterFeature(
                index=idx,
                hex=rgb_to_hex(color_rgb),
                rgb=np.asarray(color_rgb, dtype=np.uint8),
                hsv=np.asarray(hsv, dtype=np.float64),
                lab=np.asarray(mean_lab, dtype=np.float64),
                ratio=float(ratio),
                score=float(ratio),
                count=count,
                mean_saturation=float(np.mean(rgb_to_hsv(pixels[member])[:, 1])),
                saliency=None,
                center_distance=0.0,
                delta_e_background=None,
                grayish=grayish,
            )
        )

    features.sort(key=lambda f: (-f.ratio, -f.score, f.hex))
    if not features:
        raise EmptyMaskError("整图聚类没有得到颜色簇")
    main = features[0]
    main.role = "main_tone"
    dominance = float(main.ratio)
    if main.grayish:
        warnings.append("main_tone_is_grayish: 整图主色调接近灰白")
    if len(features) == 1:
        warnings.append("global_tone_single_cluster: 全图颜色高度单一")
    if dominance < float(cfg.get("global_tone.low_dominance_warn_threshold")):
        warnings.append(f"low_tone_dominance: 最大颜色簇仅占 {dominance:.1%}")

    log.info(
        "整图主色：%s ratio=%.3f，簇数=%d，采样=%d",
        main.hex,
        dominance,
        len(features),
        pixels.shape[0],
    )
    return GlobalToneResult(
        main_tone=main,
        features=features,
        sample_count=int(pixels.shape[0]),
        dominance=dominance,
        warnings=warnings,
    )
