"""场景路由：纯色底商品图 / 人像 / 通用主体 / 无明确主体。

路由只决定“用哪种分割策略”，最终是否降级由分割置信度与 mask 后处理决定。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .background import BorderBackground, border_mask, estimate_border_background
from .colors import rgb_to_hex
from .config import Config
from .saliency import SaliencyResult, compute_saliency
from .skin import ComponentStats, detect_faces, largest_component_stats, skin_mask

log = logging.getLogger("subject_color.scene")


@dataclass
class SceneDecision:
    scene: str                  # portrait | product | generic | landscape
    confidence: float
    expect_subject: bool
    reasons: list[str]
    metrics: dict[str, Any] = field(default_factory=dict)
    background: BorderBackground | None = None
    skin_mask: np.ndarray | None = None
    skin_stats: ComponentStats | None = None
    faces: list[tuple[int, int, int, int]] = field(default_factory=list)
    saliency: SaliencyResult | None = None


def _portrait_confidence(
    skin_ratio: float,
    stats: ComponentStats | None,
    face_count: int,
    cfg: Config,
) -> float:
    prefix = "scene.portrait.confidence."
    reference = max(float(cfg.get(prefix + "skin_ratio_reference")), 1e-9)
    ratio_score = min(1.0, skin_ratio / reference)
    if face_count > 0:
        base = float(cfg.get(prefix + "face_base")) + float(
            cfg.get(prefix + "face_skin_bonus_max")
        ) * ratio_score
    else:
        base = float(cfg.get(prefix + "skin_base")) + float(
            cfg.get(prefix + "skin_ratio_bonus_max")
        ) * ratio_score
        if stats is not None:
            base += float(cfg.get(prefix + "center_bonus")) * (1.0 - min(1.0, stats.centroid[1]))
            base += float(cfg.get(prefix + "compactness_bonus")) * min(1.0, stats.compactness)
    return float(np.clip(base, 0.0, float(cfg.get(prefix + "max"))))


def route_scene(rgb: np.ndarray, alpha: np.ndarray, cfg: Config) -> SceneDecision:
    background = estimate_border_background(rgb, alpha, cfg)
    if not background.valid:
        return SceneDecision(
            scene="global",
            confidence=0.0,
            expect_subject=False,
            reasons=["no_valid_pixels"],
            metrics={},
            background=background,
        )

    height, width = rgb.shape[:2]
    metrics: dict[str, Any] = {
        "border": {
            "uniformity": round(background.uniformity, 4),
            "border_std": round(background.border_std, 3),
            "corner_std": round(background.corner_std, 3),
            "white_like": background.white_like,
            "is_solid": background.is_solid,
            "bg_hex": rgb_to_hex(background.rgb),
            "width_px": background.width_px,
        }
    }

    # ---------------- 透明背景：alpha 本身就是最可靠的主体 mask ----------------
    if bool(np.any(alpha < 255)):
        bmask = border_mask((height, width), float(cfg.get("scene.border_width_ratio")))
        border_total = int(np.count_nonzero(bmask))
        border_opaque = (
            float(np.count_nonzero(bmask & (alpha > 0)) / border_total) if border_total else 1.0
        )
        alpha_ratio = float(np.count_nonzero(alpha > 0) / max(1, height * width))
        metrics["transparency"] = {
            "border_opaque_ratio": round(border_opaque, 4),
            "alpha_ratio": round(alpha_ratio, 4),
        }
        if (
            border_opaque <= float(cfg.get("scene.transparent.border_opaque_max"))
            and float(cfg.get("scene.transparent.min_alpha_ratio"))
            <= alpha_ratio
            <= float(cfg.get("scene.transparent.max_alpha_ratio"))
        ):
            decision = SceneDecision(
                scene="generic",
                confidence=float(cfg.get("scene.transparent.confidence")),
                expect_subject=True,
                reasons=["transparent_background"],
                metrics=metrics,
                background=background,
            )
            log.info(
                "场景=generic（透明背景） conf=0.95 border_opaque=%.2f alpha=%.2f",
                border_opaque,
                alpha_ratio,
            )
            return decision

    # ---------------- 人像优先：白底证件照也应走人像策略 ----------------
    skin = skin_mask(rgb, cfg)
    skin_ratio = float(np.count_nonzero(skin) / max(1, np.count_nonzero(alpha > 0)))
    skin_stats = largest_component_stats(skin)
    faces = detect_faces(rgb, cfg)

    face_ok = False
    if faces:
        face_area = max(w * h for _, _, w, h in faces) / float(max(1, height * width))
        face_ok = face_area >= float(cfg.get("scene.portrait.min_largest_skin_ratio"))

    skin_ok = False
    if skin_stats is not None:
        skin_ok = (
            float(cfg.get("scene.portrait.min_skin_ratio")) <= skin_ratio <= float(cfg.get("scene.portrait.max_skin_ratio"))
            and skin_stats.area_ratio >= float(cfg.get("scene.portrait.min_largest_skin_ratio"))
            and skin_stats.centroid[1] <= float(cfg.get("scene.portrait.face_center_y_max"))
            and float(cfg.get("scene.portrait.face_center_x_min"))
            <= skin_stats.centroid[0]
            <= float(cfg.get("scene.portrait.face_center_x_max"))
            and skin_stats.aspect <= float(cfg.get("scene.portrait.max_face_aspect"))
            and skin_stats.compactness >= float(cfg.get("scene.portrait.min_face_compactness"))
        )

    metrics["skin"] = {
        "ratio": round(skin_ratio, 4),
        "largest_area_ratio": round(skin_stats.area_ratio, 4) if skin_stats else 0.0,
        "largest_centroid": [round(v, 4) for v in skin_stats.centroid] if skin_stats else None,
        "largest_aspect": round(skin_stats.aspect, 3) if skin_stats else None,
        "largest_compactness": round(skin_stats.compactness, 3) if skin_stats else None,
        "face_count": len(faces),
    }

    # 纯色底上的红色/肤色商品很容易被肤色阈值误判成人像；没有真实人脸时，
    # 纯色底优先按商品图处理（其背景阈值分割同样能切出人物）。
    portrait_evidence = face_ok or (skin_ok and not background.is_solid)
    if portrait_evidence:
        reasons = ["portrait_face_detected"] if face_ok else ["portrait_skin_heuristic"]
        if face_ok and skin_ok:
            reasons.append("skin_support")
        decision = SceneDecision(
            scene="portrait",
            confidence=_portrait_confidence(skin_ratio, skin_stats, len(faces), cfg),
            expect_subject=True,
            reasons=reasons,
            metrics=metrics,
            background=background,
            skin_mask=skin,
            skin_stats=skin_stats,
            faces=faces,
        )
        log.info(
            "场景=portrait conf=%.2f reasons=%s skin_ratio=%.3f faces=%d",
            decision.confidence,
            ",".join(reasons),
            skin_ratio,
            len(faces),
        )
        return decision

    # ---------------- 白底 / 纯色底商品 ----------------
    if background.is_solid:
        reasons = ["solid_border_background"]
        if background.white_like:
            reasons.append("white_like_background")
        confidence = float(
            np.clip(
                float(cfg.get("scene.product_confidence.base"))
                + float(cfg.get("scene.product_confidence.uniformity_weight")) * background.uniformity
                + (
                    float(cfg.get("scene.product_confidence.white_bonus"))
                    if background.white_like
                    else 0.0
                )
                - float(cfg.get("scene.product_confidence.corner_std_penalty"))
                * background.corner_std,
                0.0,
                float(cfg.get("scene.product_confidence.max")),
            )
        )
        decision = SceneDecision(
            scene="product",
            confidence=confidence,
            expect_subject=True,
            reasons=reasons,
            metrics=metrics,
            background=background,
            skin_mask=skin,
            skin_stats=skin_stats,
            faces=faces,
        )
        log.info(
            "场景=product conf=%.2f uniformity=%.2f corner_std=%.2f white=%s",
            confidence,
            background.uniformity,
            background.corner_std,
            background.white_like,
        )
        return decision

    # ---------------- 通用主体 vs 无明确主体 ----------------
    sal = compute_saliency(rgb, cfg)
    metrics["saliency"] = {
        "concentration": round(sal.concentration, 4),
        "center_contrast": round(sal.center_contrast, 4),
    }
    concentration_min = float(cfg.get("scene.generic.saliency_concentration_min"))
    center_min = float(cfg.get("scene.generic.center_contrast_min"))
    has_subject = sal.concentration >= concentration_min and sal.center_contrast >= center_min

    if not has_subject:
        decision = SceneDecision(
            scene="landscape",
            confidence=float(cfg.get("scene.landscape_confidence")),
            expect_subject=False,
            reasons=["no_clear_subject"],
            metrics=metrics,
            background=background,
            skin_mask=skin,
            skin_stats=skin_stats,
            faces=faces,
            saliency=sal,
        )
        log.info(
            "场景=landscape conf=0.18（显著性集中度 %.3f < %.3f 或中心对比 %.2f < %.2f）",
            sal.concentration,
            concentration_min,
            sal.center_contrast,
            center_min,
        )
        return decision

    confidence = float(
        np.clip(
            float(cfg.get("scene.generic.confidence.base"))
            + float(cfg.get("scene.generic.confidence.concentration_weight"))
            * min(1.0, sal.concentration)
            + float(cfg.get("scene.generic.confidence.center_weight"))
            * min(1.0, (sal.center_contrast - center_min) / max(center_min, 1e-6)),
            0.0,
            float(cfg.get("scene.generic.confidence.max")),
        )
    )
    decision = SceneDecision(
        scene="generic",
        confidence=confidence,
        expect_subject=True,
        reasons=["generic_salient_subject"],
        metrics=metrics,
        background=background,
        skin_mask=skin,
        skin_stats=skin_stats,
        faces=faces,
        saliency=sal,
    )
    log.info(
        "场景=generic conf=%.2f concentration=%.3f center_contrast=%.2f",
        confidence,
        sal.concentration,
        sal.center_contrast,
    )
    return decision
