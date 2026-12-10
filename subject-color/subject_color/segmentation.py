"""主体分割：纯色底阈值、人像 GrabCut、通用显著性 + GrabCut。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from .background import border_mask
from .colors import delta_e_2000, delta_e_76, rgb_to_lab
from .config import Config
from .mask_ops import border_leak_ratio, ensure_binary, erode, keep_components, morphology
from .saliency import SaliencyResult, compute_saliency
from .scene_router import SceneDecision

log = logging.getLogger("subject_color.segment")


@dataclass
class SegmentationResult:
    mask: np.ndarray
    scene: str
    confidence: float
    saliency: np.ndarray | None
    background_lab: np.ndarray | None
    reason: str
    metrics: dict[str, Any] = field(default_factory=dict)


def _valid_area_ratio(mask: np.ndarray, alpha: np.ndarray) -> float:
    valid = int(np.count_nonzero(alpha > 0))
    return float(np.count_nonzero(mask & (alpha > 0)) / max(1, valid))


def _sample_mask_pixels(
    rgb: np.ndarray, mask: np.ndarray, limit: int, rng: np.random.Generator
) -> np.ndarray:
    flat = np.flatnonzero(mask.reshape(-1))
    if flat.size > limit:
        flat = rng.choice(flat, size=limit, replace=False)
    return rgb.reshape(-1, 3)[flat]


def _confidence(
    mask: np.ndarray,
    rgb: np.ndarray,
    alpha: np.ndarray,
    saliency: np.ndarray | None,
    background_lab: np.ndarray | None,
    cfg: Config,
) -> tuple[float, dict[str, Any]]:
    mask = ensure_binary(mask) & (alpha > 0)
    area = _valid_area_ratio(mask, alpha)
    min_area = float(cfg.get("segmentation.confidence.min_area_ratio"))
    max_area = float(cfg.get("segmentation.confidence.max_area_ratio"))
    if area < min_area:
        area_score = area / max(min_area, 1e-9)
    elif area > max_area:
        area_score = max(0.0, (1.0 - area) / max(1.0 - max_area, 1e-9))
    else:
        area_score = 1.0

    leak = border_leak_ratio(mask, float(cfg.get("segmentation.confidence.border_width_ratio")))
    leak_max = float(cfg.get("segmentation.confidence.border_leak_max"))
    border_score = float(np.clip(1.0 - leak / max(leak_max, 1e-9), 0.0, 1.0))

    weights = {
        "area": float(cfg.get("segmentation.confidence.area_weight")),
        "border": float(cfg.get("segmentation.confidence.border_leak_weight")),
        "saliency": float(cfg.get("segmentation.confidence.saliency_contrast_weight")),
        "background": float(cfg.get("segmentation.confidence.background_contrast_weight")),
    }

    rng = np.random.default_rng(20240601)
    if saliency is not None and mask.any():
        inside = saliency[mask]
        outside_mask = (~mask) & (alpha > 0)
        outside = saliency[outside_mask]
        inside_mean = float(np.mean(inside)) if inside.size else 0.0
        outside_mean = float(np.mean(outside)) if outside.size else 0.0
        scale = float(cfg.get("segmentation.confidence.saliency_contrast_scale"))
        saliency_score = float(np.clip(0.5 + (inside_mean - outside_mean) / (2.0 * scale), 0.0, 1.0))
        saliency_metrics = {
            "inside": round(inside_mean, 4),
            "outside": round(outside_mean, 4),
            "diff": round(inside_mean - outside_mean, 4),
        }
    else:
        saliency_score = None
        saliency_metrics = None
        weights["area"] += weights.pop("saliency")

    if background_lab is not None and mask.any():
        pixels = _sample_mask_pixels(rgb, mask, 2000, rng)
        if pixels.size:
            deltas = np.asarray(delta_e_2000(rgb_to_lab(pixels), np.asarray(background_lab)), dtype=np.float64)
            bg_delta = float(np.mean(deltas))
        else:
            bg_delta = 0.0
        bg_score = float(np.clip(bg_delta / float(cfg.get("segmentation.confidence.bg_contrast_scale")), 0.0, 1.0))
    else:
        bg_delta = 0.0
        bg_score = 0.5

    total_weight = sum(weights.values())
    if total_weight <= 0:
        confidence = 0.0
    else:
        confidence = (
            weights["area"] * area_score
            + weights["border"] * border_score
            + weights.get("saliency", 0.0) * (saliency_score or 0.0)
            + weights["background"] * bg_score
        ) / total_weight

    metrics = {
        "area_ratio": round(area, 4),
        "area_score": round(area_score, 4),
        "border_leak": round(leak, 4),
        "border_score": round(border_score, 4),
        "saliency_score": round(saliency_score, 4) if saliency_score is not None else None,
        "saliency": saliency_metrics,
        "background_delta_e": round(bg_delta, 3),
        "background_score": round(bg_score, 4),
    }
    return float(np.clip(confidence, 0.0, 1.0)), metrics


def _saliency_map(decision: SceneDecision, rgb: np.ndarray, cfg: Config) -> SaliencyResult | None:
    if decision.saliency is not None:
        return decision.saliency
    if decision.scene in ("portrait", "generic"):
        return compute_saliency(rgb, cfg)
    return None


def _candidate_with_saliency(
    rgb: np.ndarray,
    alpha: np.ndarray,
    cfg: Config,
    prefix: str,
    quantile_key: str,
    relaxed_key: str,
    min_key: str,
    max_key: str,
) -> tuple[np.ndarray, SaliencyResult]:
    sal = compute_saliency(rgb, cfg)
    q = float(cfg.get(f"{prefix}.{quantile_key}"))
    valid_count = max(1, int(np.count_nonzero(alpha > 0)))
    candidate = (sal.map >= float(np.quantile(sal.map, q))) & (alpha > 0)
    ratio = float(np.count_nonzero(candidate) / valid_count)
    if ratio < float(cfg.get(f"{prefix}.{min_key}")):
        q = float(cfg.get(f"{prefix}.{relaxed_key}"))
        candidate = (sal.map >= float(np.quantile(sal.map, q))) & (alpha > 0)
    # 候选过大则继续提高阈值
    max_ratio = float(cfg.get(f"{prefix}.{max_key}"))
    guard = 0
    while float(np.count_nonzero(candidate) / valid_count) > max_ratio and q < 0.99 and guard < 10:
        q = min(0.99, q + 0.03)
        candidate = (sal.map >= float(np.quantile(sal.map, q))) & (alpha > 0)
        guard += 1
    return candidate, sal


def _segment_solid(
    rgb: np.ndarray, alpha: np.ndarray, decision: SceneDecision, cfg: Config
) -> SegmentationResult:
    assert decision.background is not None
    bg_lab = decision.background.lab
    lab_map = rgb_to_lab(rgb)
    dist = np.asarray(delta_e_76(lab_map, bg_lab), dtype=np.float64)
    candidate = (dist > float(cfg.get("segmentation.solid.bg_deltae76"))) & (alpha > 0)
    valid_count = max(1, int(np.count_nonzero(alpha > 0)))
    ratio = float(np.count_nonzero(candidate) / valid_count)
    sal: SaliencyResult | None = None

    if ratio < float(cfg.get("segmentation.solid.candidate_min_ratio")) and cfg.get(
        "segmentation.solid.use_saliency_boost"
    ):
        sal = compute_saliency(rgb, cfg)
        q = float(cfg.get("segmentation.solid.saliency_boost_quantile"))
        boost = (sal.map >= float(np.quantile(sal.map, q))) & (alpha > 0)
        candidate = candidate | boost
        ratio = float(np.count_nonzero(candidate) / valid_count)
        log.info("纯色底候选过小，显著性补强后面积占比 %.3f", ratio)

    candidate = morphology(
        candidate,
        int(cfg.get("segmentation.solid.open_kernel")),
        int(cfg.get("segmentation.solid.close_kernel")),
    )
    candidate, before, kept = keep_components(
        candidate,
        float(cfg.get("segmentation.solid.keep_component_ratio")),
        int(cfg.get("mask.min_component_pixels")),
    )
    confidence, conf_metrics = _confidence(candidate, rgb, alpha, sal.map if sal else None, bg_lab, cfg)
    conf_metrics.update({"components": before, "components_kept": kept, "candidate_ratio": round(ratio, 4)})
    return SegmentationResult(
        mask=candidate,
        scene="product",
        confidence=confidence,
        saliency=sal.map if sal else None,
        background_lab=bg_lab,
        reason="solid_background_threshold",
        metrics=conf_metrics,
    )


def _dilate(mask: np.ndarray, size: int) -> np.ndarray:
    if size <= 1:
        return ensure_binary(mask)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    return cv2.dilate(ensure_binary(mask).astype(np.uint8) * 255, kernel) > 0


def _segment_portrait(
    rgb: np.ndarray, alpha: np.ndarray, decision: SceneDecision, cfg: Config
) -> SegmentationResult:
    height, width = rgb.shape[:2]
    bg_lab = decision.background.lab if decision.background else None
    sal = _saliency_map(decision, rgb, cfg)
    if sal is None:
        sal = compute_saliency(rgb, cfg)

    gc_mask = np.full((height, width), cv2.GC_PR_BGD, dtype=np.uint8)
    bmask = border_mask((height, width), float(cfg.get("segmentation.portrait.border_bg_ratio")))
    gc_mask[bmask & (alpha > 0)] = cv2.GC_BGD

    skin = decision.skin_mask
    if skin is not None:
        dilated = _dilate(skin, int(cfg.get("segmentation.portrait.skin_probable_dilate")))
        gc_mask[dilated & (alpha > 0)] = cv2.GC_PR_FGD
        core = erode(skin, int(cfg.get("segmentation.portrait.definite_fg_erode")))
        gc_mask[core & (alpha > 0)] = cv2.GC_FGD

    if decision.faces:
        x, y, w, h = max(decision.faces, key=lambda box: box[2] * box[3])
        expand_x = float(cfg.get("segmentation.portrait.face_expand_x")) * width
        x0 = max(0, int(x - expand_x))
        x1 = min(width, int(x + w + expand_x))
        y1 = min(height, int(y + h + float(cfg.get("segmentation.portrait.face_expand_bottom")) * height))
        gc_mask[int(y) : y1, x0:x1] = np.where(
            alpha[int(y) : y1, x0:x1] > 0,
            cv2.GC_PR_FGD,
            gc_mask[int(y) : y1, x0:x1],
        )

    if cfg.get("segmentation.portrait.use_torso_prior"):
        torso = np.zeros((height, width), dtype=np.uint8)
        center = (int(round(width * 0.5)), int(round(height * float(cfg.get("segmentation.portrait.torso_center_y")))))
        axes = (
            max(2, int(round(width * float(cfg.get("segmentation.portrait.torso_axis_x"))))),
            max(2, int(round(height * float(cfg.get("segmentation.portrait.torso_axis_y"))))),
        )
        cv2.ellipse(torso, center, axes, 0, 0, 360, 255, -1)
        gc_mask[(torso > 0) & (alpha > 0)] = cv2.GC_PR_FGD

    q = float(cfg.get("segmentation.portrait.saliency_probable_quantile"))
    salient = sal.map >= float(np.quantile(sal.map, q))
    central = np.zeros((height, width), dtype=bool)
    central[int(height * 0.03) : int(height * 0.995), int(width * 0.05) : int(width * 0.95)] = True
    gc_mask[salient & central & (alpha > 0)] = cv2.GC_PR_FGD

    mask = np.zeros((height, width), dtype=bool)
    used_grabcut = False
    try:
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        bgd_model = np.zeros((1, 65), dtype=np.float64)
        fgd_model = np.zeros((1, 65), dtype=np.float64)
        cv2.grabCut(
            bgr,
            gc_mask,
            None,
            bgd_model,
            fgd_model,
            int(cfg.get("segmentation.portrait.grabcut_iterations")),
            cv2.GC_INIT_WITH_MASK,
        )
        mask = ((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)) & (alpha > 0)
        used_grabcut = True
    except Exception as exc:
        log.warning("人像 GrabCut 失败，回退到先验 mask：%s", exc)
        mask = ((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)) & (alpha > 0)

    confidence, conf_metrics = _confidence(mask, rgb, alpha, sal.map, bg_lab, cfg)
    conf_metrics["used_grabcut"] = used_grabcut
    conf_metrics["faces"] = len(decision.faces)
    conf_metrics["skin_prior"] = decision.skin_stats is not None
    result = SegmentationResult(
        mask=mask,
        scene="portrait",
        confidence=confidence,
        saliency=sal.map,
        background_lab=bg_lab,
        reason="portrait_skin_torso_grabcut" if used_grabcut else "portrait_prior_only",
        metrics=conf_metrics,
    )

    area = _valid_area_ratio(mask, alpha)
    if cfg.get("segmentation.portrait.fallback_to_generic") and (
        area < float(cfg.get("segmentation.generic.min_candidate_ratio"))
        or area > float(cfg.get("segmentation.generic.max_candidate_ratio"))
        or confidence < float(cfg.get("segmentation.fallback_to_global_if_confidence_below"))
    ):
        log.info("人像 mask 面积/置信度异常（area=%.3f conf=%.3f），回退通用分割", area, confidence)
        generic = _segment_generic(rgb, alpha, decision, cfg)
        if generic.confidence > confidence:
            generic.metrics["portrait_fallback"] = True
            generic.reason = "portrait_fallback_to_generic"
            return generic
    return result


def _segment_generic(
    rgb: np.ndarray, alpha: np.ndarray, decision: SceneDecision, cfg: Config
) -> SegmentationResult:
    height, width = rgb.shape[:2]
    bg_lab = decision.background.lab if decision.background else None
    candidate, sal = _candidate_with_saliency(
        rgb,
        alpha,
        cfg,
        "segmentation.generic",
        "saliency_threshold_quantile",
        "saliency_relaxed_quantile",
        "min_candidate_ratio",
        "max_candidate_ratio",
    )
    valid_count = max(1, int(np.count_nonzero(alpha > 0)))
    candidate_ratio = float(np.count_nonzero(candidate) / valid_count)

    gc_used = False
    mask = candidate.copy()
    if cfg.get("segmentation.generic.use_grabcut") and candidate.any():
        try:
            gc_mask = np.full((height, width), cv2.GC_PR_BGD, dtype=np.uint8)
            bmask = border_mask((height, width), float(cfg.get("segmentation.generic.border_bg_ratio")))
            gc_mask[bmask & (alpha > 0)] = cv2.GC_BGD

            if bg_lab is not None:
                lab_map = rgb_to_lab(rgb)
                bg_dist = np.asarray(delta_e_76(lab_map, bg_lab), dtype=np.float64)
                definite_bg = bg_dist < float(cfg.get("segmentation.generic.definite_bg_deltae76"))
                gc_mask[definite_bg & (alpha > 0)] = cv2.GC_BGD

            probable_bg_q = float(cfg.get("segmentation.generic.probable_bg_saliency_quantile"))
            low_sal = sal.map < float(np.quantile(sal.map, probable_bg_q))
            gc_mask[low_sal & (alpha > 0) & (gc_mask != cv2.GC_BGD)] = cv2.GC_PR_BGD

            gc_mask[candidate & (alpha > 0)] = cv2.GC_PR_FGD
            core_q = float(cfg.get("segmentation.generic.definite_fg_saliency_quantile"))
            core = candidate & (sal.map >= float(np.quantile(sal.map, core_q)))
            core = erode(core, int(cfg.get("segmentation.generic.definite_fg_erode")))
            gc_mask[core & (alpha > 0)] = cv2.GC_FGD

            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            bgd_model = np.zeros((1, 65), dtype=np.float64)
            fgd_model = np.zeros((1, 65), dtype=np.float64)
            cv2.grabCut(
                bgr,
                gc_mask,
                None,
                bgd_model,
                fgd_model,
                int(cfg.get("segmentation.generic.grabcut_iterations")),
                cv2.GC_INIT_WITH_MASK,
            )
            gc_mask_fg = ((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)) & (alpha > 0)
            gc_ratio = float(np.count_nonzero(gc_mask_fg) / valid_count)
            if (
                gc_ratio >= float(cfg.get("segmentation.generic.min_candidate_ratio"))
                and gc_ratio <= float(cfg.get("segmentation.generic.max_candidate_ratio"))
            ):
                mask = gc_mask_fg
                gc_used = True
        except Exception as exc:
            log.warning("通用 GrabCut 失败，使用显著性候选 mask：%s", exc)

    if not gc_used:
        mask = morphology(
            mask,
            int(cfg.get("segmentation.solid.open_kernel")),
            int(cfg.get("segmentation.solid.close_kernel")),
        )
        mask, _, _ = keep_components(
            mask,
            float(cfg.get("segmentation.solid.keep_component_ratio")),
            int(cfg.get("mask.min_component_pixels")),
        )

    confidence, conf_metrics = _confidence(mask, rgb, alpha, sal.map, bg_lab, cfg)
    conf_metrics.update(
        {
            "candidate_ratio": round(candidate_ratio, 4),
            "used_grabcut": gc_used,
        }
    )
    return SegmentationResult(
        mask=mask,
        scene="generic",
        confidence=confidence,
        saliency=sal.map,
        background_lab=bg_lab,
        reason="saliency_grabcut" if gc_used else "saliency_threshold",
        metrics=conf_metrics,
    )


_REMBG_SESSIONS: dict[str, Any] = {}


def _segment_optional(
    rgb: np.ndarray,
    alpha: np.ndarray,
    decision: SceneDecision,
    cfg: Config,
) -> SegmentationResult | None:
    """可选 rembg 分割。未安装/失败/面积异常时返回 None，由启发式接管。"""
    if not cfg.get("segmentation.optional.enabled"):
        return None
    if str(cfg.get("segmentation.optional.backend")) not in ("auto", "rembg"):
        return None
    try:
        import rembg
    except Exception:
        log.warning("segmentation.optional.enabled=true，但未安装 rembg，回退启发式分割")
        return None

    model = str(cfg.get("segmentation.optional.rembg_model"))
    try:
        session = _REMBG_SESSIONS.get(model)
        if session is None:
            session = rembg.new_session(model)
            _REMBG_SESSIONS[model] = session
        result = rembg.remove(
            rgb,
            session=session,
            only_mask=True,
            post_process_mask=True,
        )
        raw = np.asarray(result)
        if raw.ndim == 3:
            raw = raw[..., 0]
        mask = (raw > 127) & (alpha > 0)
        area = _valid_area_ratio(mask, alpha)
        min_area = float(cfg.get("segmentation.optional.min_area_ratio"))
        max_area = float(cfg.get("segmentation.optional.max_area_ratio"))
        if not mask.any() or area < min_area or area > max_area:
            log.info("rembg mask 面积异常（area=%.3f），回退启发式", area)
            return None
        sal = _saliency_map(decision, rgb, cfg)
        if sal is None:
            sal = compute_saliency(rgb, cfg)
        bg_lab = decision.background.lab if decision.background else None
        confidence, metrics = _confidence(mask, rgb, alpha, sal.map, bg_lab, cfg)
        metrics.update({"backend": "rembg", "model": model, "area_ratio": round(area, 4)})
        return SegmentationResult(
            mask=mask,
            scene=decision.scene if decision.scene in ("portrait", "generic") else "generic",
            confidence=confidence,
            saliency=sal.map,
            background_lab=bg_lab,
            reason="rembg_optional",
            metrics=metrics,
        )
    except Exception as exc:
        log.warning("rembg 分割失败，回退启发式：%s", exc)
        return None


def segment(
    rgb: np.ndarray,
    alpha: np.ndarray,
    decision: SceneDecision,
    cfg: Config,
) -> SegmentationResult:
    if "transparent_background" in decision.reasons:
        mask = alpha > 0
        area = _valid_area_ratio(mask, alpha)
        return SegmentationResult(
            mask=mask,
            scene="generic",
            confidence=1.0,
            saliency=None,
            background_lab=None,
            reason="transparent_alpha_mask",
            metrics={"area_ratio": round(area, 4), "method": "alpha"},
        )
    if decision.scene in ("portrait", "generic"):
        optional = _segment_optional(rgb, alpha, decision, cfg)
        if optional is not None:
            return optional
    if decision.scene == "portrait":
        return _segment_portrait(rgb, alpha, decision, cfg)
    if decision.scene == "product":
        return _segment_solid(rgb, alpha, decision, cfg)
    if decision.scene == "generic":
        return _segment_generic(rgb, alpha, decision, cfg)
    # landscape / global：不猜主体，直接返回空 mask，由上层全局分析
    return SegmentationResult(
        mask=np.zeros(rgb.shape[:2], dtype=bool),
        scene="global",
        confidence=0.0,
        saliency=decision.saliency.map if decision.saliency else None,
        background_lab=decision.background.lab if decision.background else None,
        reason="scene_router_no_subject",
        metrics={},
    )
