"""簇特征、加权打分、主/辅助色选择与置信度。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .clustering import ClusterResult
from .colors import chroma, delta_e_2000, hue_distance, lab_to_rgb, rgb_to_hex, rgb_to_hsv
from .config import Config
from .pixel_filter import FilteredSamples

log = logging.getLogger("subject_color.score")


@dataclass
class ClusterFeature:
    index: int
    hex: str
    rgb: np.ndarray
    hsv: np.ndarray
    lab: np.ndarray
    ratio: float
    score: float
    count: int
    mean_saturation: float
    saliency: float | None
    center_distance: float
    delta_e_background: float | None
    grayish: bool
    role: str = "candidate"

    def color_dict(self) -> dict[str, Any]:
        return {
            "cluster_index": int(self.index),
            "hex": self.hex,
            "rgb": [int(v) for v in self.rgb],
            "hsv": [
                round(float(self.hsv[0]), 1),
                round(float(self.hsv[1]), 4),
                round(float(self.hsv[2]), 4),
            ],
            "ratio": round(float(self.ratio), 4),
            "score": round(float(self.score), 4),
            "role": self.role,
            "lab": [round(float(v), 2) for v in self.lab],
            "mean_saturation": round(float(self.mean_saturation), 4),
            "saliency": round(float(self.saliency), 4) if self.saliency is not None else None,
            "center_distance": round(float(self.center_distance), 4),
            "delta_e_background": round(float(self.delta_e_background), 3)
            if self.delta_e_background is not None
            else None,
            "grayish": bool(self.grayish),
            "pixel_count": int(self.count),
        }


@dataclass
class SelectionResult:
    primary: ClusterFeature | None
    secondary: list[ClusterFeature]
    features: list[ClusterFeature]
    confidence: float
    confidence_detail: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def _center_distance(coords: np.ndarray, image_shape: tuple[int, int]) -> float:
    height, width = image_shape
    cy = float(np.mean(coords[:, 0])) / max(1.0, height - 1.0)
    cx = float(np.mean(coords[:, 1])) / max(1.0, width - 1.0)
    dy = (cy - 0.5) / 0.5
    dx = (cx - 0.5) / 0.5
    return float(np.clip(np.hypot(dx, dy) / np.sqrt(2.0), 0.0, 1.0))


def build_features(
    clusters: ClusterResult,
    samples: FilteredSamples,
    image_shape: tuple[int, int],
    background_lab: np.ndarray | None,
    scene: str,
    cfg: Config,
) -> list[ClusterFeature]:
    total = int(clusters.labels.shape[0])
    weights = cfg.section("scoring.weights")
    positive_weights = {
        "area": float(weights.get("area", 0.0)),
        "saliency": float(weights.get("saliency", 0.0)),
        "center": float(weights.get("center", 0.0)),
        "background": float(weights.get("background_contrast", 0.0)),
    }
    has_saliency = samples.saliency is not None
    if not has_saliency:
        positive_weights["area"] += positive_weights["saliency"]
        positive_weights["saliency"] = 0.0
    weight_sum = sum(positive_weights.values())
    if weight_sum <= 0:
        weight_sum = 1.0
    normalized = {k: v / weight_sum for k, v in positive_weights.items()}

    penalty_enabled = bool(cfg.get("scoring.gray_penalty_by_scene").get(scene, True))
    gray_penalty = float(weights.get("gray_penalty", 0.0)) if penalty_enabled else 0.0
    bg_scale = float(cfg.get("scoring.background_contrast_scale"))
    gray_chroma = float(cfg.get("scoring.gray_chroma_threshold"))
    gray_sat = float(cfg.get("scoring.gray_saturation_threshold"))

    features: list[ClusterFeature] = []
    for idx in range(clusters.centers_lab.shape[0]):
        member = clusters.labels == idx
        count = int(np.count_nonzero(member))
        if count == 0:
            continue
        ratio = count / float(max(1, total))
        mean_lab = np.mean(samples.lab[member], axis=0)
        rgb = lab_to_rgb(mean_lab)[0]
        hsv = rgb_to_hsv(rgb)[0]
        mean_sat = float(np.mean(samples.hsv[member, 1]))
        sal_mean = float(np.mean(samples.saliency[member])) if has_saliency else None
        center_dist = _center_distance(samples.coords[member], image_shape)
        if background_lab is not None:
            delta_bg = float(delta_e_2000(mean_lab, np.asarray(background_lab)))
        else:
            delta_bg = None
        grayish = bool(
            float(chroma(mean_lab)) <= gray_chroma or float(hsv[1]) <= gray_sat
        )

        bg_score = (
            float(np.clip(delta_bg / max(bg_scale, 1e-9), 0.0, 1.0))
            if delta_bg is not None
            else 0.5
        )
        score = (
            normalized["area"] * ratio
            + normalized["saliency"] * (sal_mean if sal_mean is not None else 0.0)
            + normalized["center"] * (1.0 - center_dist)
            + normalized["background"] * bg_score
        )
        if grayish and gray_penalty:
            score -= gray_penalty
        score = float(np.clip(score, 0.0, 1.0))

        features.append(
            ClusterFeature(
                index=idx,
                hex=rgb_to_hex(rgb),
                rgb=np.asarray(rgb, dtype=np.uint8),
                hsv=np.asarray(hsv, dtype=np.float64),
                lab=np.asarray(mean_lab, dtype=np.float64),
                ratio=float(ratio),
                score=score,
                count=count,
                mean_saturation=mean_sat,
                saliency=sal_mean,
                center_distance=center_dist,
                delta_e_background=delta_bg,
                grayish=grayish,
            )
        )

    features.sort(key=lambda f: (-f.score, -f.ratio, f.hex))
    for rank, feature in enumerate(features, start=1):
        log.info(
            "簇 #%d %s ratio=%.3f score=%.3f gray=%s sal=%.3f center=%.2f dE_bg=%s",
            rank,
            feature.hex,
            feature.ratio,
            feature.score,
            feature.grayish,
            feature.saliency if feature.saliency is not None else -1.0,
            feature.center_distance,
            f"{feature.delta_e_background:.1f}" if feature.delta_e_background is not None else "n/a",
        )
    return features


def _level(score: float, cfg: Config) -> str:
    if score >= float(cfg.get("scoring.confidence.high")):
        return "high"
    if score >= float(cfg.get("scoring.confidence.medium")):
        return "medium"
    return "low"


def select_subject_colors(
    features: list[ClusterFeature],
    segmentation_confidence: float,
    scene: str,
    cfg: Config,
) -> SelectionResult:
    if not features:
        return SelectionResult(
            primary=None,
            secondary=[],
            features=[],
            confidence=0.0,
            confidence_detail={"level": "low", "gap": 0.0, "reason": "no_clusters"},
            warnings=["no_clusters: 聚类后没有可用颜色簇"],
        )

    primary = features[0]
    primary.role = "primary"
    secondary: list[ClusterFeature] = []
    merge_deltae = float(cfg.get("scoring.merge_deltae"))
    max_secondary = int(cfg.get("scoring.secondary_max"))
    for candidate in features[1:]:
        if len(secondary) >= max_secondary:
            break
        if hue_distance(candidate.hsv[0], primary.hsv[0]) < 1e-6 and delta_e_2000(candidate.lab, primary.lab) < merge_deltae:
            continue
        if any(delta_e_2000(candidate.lab, chosen.lab) < merge_deltae for chosen in secondary):
            continue
        candidate.role = "secondary"
        secondary.append(candidate)

    runner_up = features[1] if len(features) > 1 else None
    gap = float(primary.score - runner_up.score) if runner_up is not None else float(primary.score)
    gap_reference = float(cfg.get("scoring.gap_reference"))
    if runner_up is None:
        gap_conf = 1.0 if primary.ratio >= 0.5 else 0.6
    else:
        gap_conf = float(np.clip(gap / max(gap_reference, 1e-9), 0.0, 1.0))

    seg_weight = float(cfg.get("scoring.confidence.subject_segmentation_weight"))
    seg_factor = seg_weight + (1.0 - seg_weight) * float(np.clip(segmentation_confidence, 0.0, 1.0))
    confidence = float(
        np.clip(gap_conf * seg_factor, 0.0, float(cfg.get("scoring.confidence.max")))
    )
    warnings: list[str] = []
    min_gap = float(cfg.get("scoring.min_gap"))
    if runner_up is not None and gap < min_gap:
        warnings.append(
            f"ambiguous_subject_color: Top1 与 Top2 得分仅差 {gap:.3f}（阈值 {min_gap:.3f}），主体色不明确"
        )
    if primary.grayish:
        warnings.append("primary_is_grayish: 主体色接近灰白，可能是白底/金属/阴影")

    detail = {
        "mode": "subject",
        "level": _level(confidence, cfg),
        "gap": round(gap, 4),
        "gap_reference": gap_reference,
        "gap_confidence": round(gap_conf, 4),
        "segmentation_confidence": round(float(segmentation_confidence), 4),
        "segmentation_factor": round(seg_factor, 4),
        "subject_color_clear": bool(gap >= min_gap),
        "scene": scene,
        "cluster_count": len(features),
    }
    log.info(
        "选择：primary=%s score=%.3f，secondary=%s，gap=%.3f，confidence=%.3f(%s)",
        primary.hex,
        primary.score,
        [s.hex for s in secondary],
        gap,
        confidence,
        detail["level"],
    )
    return SelectionResult(
        primary=primary,
        secondary=secondary,
        features=features,
        confidence=confidence,
        confidence_detail=detail,
        warnings=warnings,
    )
