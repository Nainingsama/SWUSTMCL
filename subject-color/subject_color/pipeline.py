"""主体色分析主流程与 JSON 结果组装。"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .clustering import cluster_lab
from .colors import delta_e_2000, as_rgb_float
from .config import Config, load_config
from .errors import EmptyMaskError, ImageLoadError, ProcessingError
from .global_tone import GlobalToneResult, analyze_global_tone
from .image_io import LoadedImage, load_image
from .mask_ops import postprocess_mask
from .pixel_filter import FilteredSamples, filter_pixels
from .preprocess import WorkingImage, preprocess
from .sampling import SampleSet, sample_mask
from .scene_router import SceneDecision, route_scene
from .scoring import ClusterFeature, SelectionResult, build_features, select_subject_colors
from .segmentation import SegmentationResult, segment
from .tendency import describe_color

log = logging.getLogger("subject_color.pipeline")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _level(score: float, cfg: Config) -> str:
    if score >= float(cfg.get("scoring.confidence.high")):
        return "high"
    if score >= float(cfg.get("scoring.confidence.medium")):
        return "medium"
    return "low"


def _color_with_role(feature: ClusterFeature, role: str) -> dict[str, Any]:
    data = feature.color_dict()
    data["role"] = role
    return data


def _global_fallback(
    global_tone: GlobalToneResult,
    cfg: Config,
    downgrade_reason: str,
) -> tuple[ClusterFeature, list[ClusterFeature], float, dict[str, Any]]:
    features = sorted(global_tone.features, key=lambda f: (-f.ratio, f.hex))
    if not features:
        raise ProcessingError("降级到整图分析后仍没有颜色簇")
    primary = features[0]
    secondary: list[ClusterFeature] = []
    merge_deltae = float(cfg.get("scoring.merge_deltae"))
    max_secondary = int(cfg.get("scoring.secondary_max"))
    for candidate in features[1:]:
        if len(secondary) >= max_secondary:
            break
        if delta_e_2000(candidate.lab, primary.lab) < merge_deltae:
            continue
        if any(delta_e_2000(candidate.lab, chosen.lab) < merge_deltae for chosen in secondary):
            continue
        secondary.append(candidate)

    dominance = float(primary.ratio)
    cap = float(cfg.get("global_tone.confidence_cap"))
    confidence = float(
        min(
            cap,
            float(cfg.get("global_tone.confidence_base"))
            + float(cfg.get("global_tone.confidence_dominance_weight")) * dominance
            + (
                float(cfg.get("global_tone.confidence_non_gray_bonus"))
                if not primary.grayish
                else 0.0
            ),
        )
    )
    detail = {
        "level": _level(confidence, cfg),
        "mode": "global_fallback",
        "subject_color_clear": False,
        "downgrade_reason": downgrade_reason,
        "segmentation_confidence": 0.0,
        "global_dominance": round(dominance, 4),
        "gap": round(dominance - (secondary[0].ratio if secondary else 0.0), 4),
        "cluster_count": len(features),
    }
    return primary, secondary, confidence, detail


def _build_scene_detail(
    decision: SceneDecision,
    seg: SegmentationResult | None,
    post_metrics: dict[str, Any] | None,
    downgrade_reason: str | None,
    final_scene: str,
) -> dict[str, Any]:
    return {
        "detected": decision.scene,
        "final": final_scene,
        "confidence": round(float(decision.confidence), 4),
        "reasons": list(decision.reasons),
        "expect_subject": bool(decision.expect_subject),
        "downgraded": downgrade_reason is not None,
        "downgrade_reason": downgrade_reason,
        "segmentation_method": seg.reason if seg else None,
        "segmentation_confidence": round(float(seg.confidence), 4) if seg else 0.0,
        "mask_metrics": post_metrics or {},
        "metrics": decision.metrics,
    }


def _save_debug(
    debug_dir: str | Path,
    stem: str,
    work: WorkingImage,
    decision: SceneDecision,
    seg: SegmentationResult | None,
    post_mask: np.ndarray | None,
    samples: SampleSet | None,
    filtered: FilteredSamples | None,
) -> list[str]:
    warnings: list[str] = []
    path = Path(debug_dir).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [f"debug_write_failed: {exc}"]
    safe = re.sub(r"[^\w.-]+", "_", stem)[:80] or "image"
    rgb = work.rgb
    height, width = rgb.shape[:2]

    mask = post_mask if post_mask is not None else np.zeros((height, width), dtype=bool)
    cv2.imwrite(str(path / f"{safe}.mask.png"), np.where(mask, 255, 0).astype(np.uint8))

    sal = None
    if seg is not None and seg.saliency is not None:
        sal = seg.saliency
    elif decision.saliency is not None:
        sal = decision.saliency.map
    if sal is not None:
        cv2.imwrite(
            str(path / f"{safe}.saliency.png"),
            np.clip(sal * 255.0, 0, 255).astype(np.uint8),
        )

    overlay = rgb.copy()
    if mask.any():
        overlay[mask] = np.clip(
            0.55 * overlay[mask].astype(np.float32) + 0.45 * np.array([0, 200, 80], dtype=np.float32),
            0,
            255,
        ).astype(np.uint8)
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(overlay, contours, -1, (255, 60, 60), 2)
    cv2.imwrite(str(path / f"{safe}.overlay.png"), cv2.cvtColor(overlay, cv2.COLOR_RGB2BGR))

    if filtered is not None and filtered.coords.size:
        sample_img = rgb.copy()
        coords = filtered.coords
        stride = max(1, coords.shape[0] // 2500)
        for y, x in coords[::stride]:
            cv2.circle(sample_img, (int(x), int(y)), 1, (255, 255, 0), -1)
        cv2.imwrite(str(path / f"{safe}.samples.png"), cv2.cvtColor(sample_img, cv2.COLOR_RGB2BGR))
    return warnings


def _analyze_working(
    work: WorkingImage,
    cfg: Config,
    *,
    image_path: Path | None,
    image_name: str,
    debug_dir: str | Path | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    timings: dict[str, float] = {}
    warnings: list[str] = list(work.warnings)

    t = time.perf_counter()
    decision = route_scene(work.rgb, work.alpha, cfg)
    timings["scene_route_ms"] = round((time.perf_counter() - t) * 1000.0, 2)

    seg: SegmentationResult | None = None
    post = None
    downgrade_reason: str | None = None
    low_info_warning = next(
        (
            warning
            for warning in work.warnings
            if warning.startswith("all_white_image") or warning.startswith("all_black_image")
        ),
        None,
    )
    if low_info_warning is not None:
        downgrade_reason = f"low_information_image: {low_info_warning}"
        warnings.append("no_clear_subject: 图片几乎全黑/全白，降级为整图主色调分析")
        warnings.append(f"segmentation_downgraded: {downgrade_reason}")
        log.warning("降级：低信息图片（%s）", low_info_warning)
    elif not decision.expect_subject or decision.scene == "landscape":
        downgrade_reason = "scene_router_no_subject"
        warnings.append("no_clear_subject: 场景判定无明确主体，降级为整图主色调分析")
        warnings.append("segmentation_downgraded: scene_router_no_subject")
        log.warning("降级：场景路由判定无明确主体（scene=%s）", decision.scene)
    else:
        t = time.perf_counter()
        try:
            seg = segment(work.rgb, work.alpha, decision, cfg)
        except Exception as exc:
            log.exception("分割失败")
            warnings.append(f"segmentation_failed: {exc}")
            downgrade_reason = f"segmentation_failed: {exc}"
            seg = None
        timings["segmentation_ms"] = round((time.perf_counter() - t) * 1000.0, 2)

        if seg is not None:
            t = time.perf_counter()
            post = postprocess_mask(seg.mask, work.alpha, cfg)
            timings["mask_postprocess_ms"] = round((time.perf_counter() - t) * 1000.0, 2)
            log.info(
                "Mask 后处理：area_ratio=%.3f valid=%.3f components=%s border_leak=%.3f failure=%s",
                post.area_ratio,
                post.valid_area_ratio,
                post.metrics.get("components_before"),
                float(post.metrics.get("border_leak", 0.0)),
                post.failure_reason,
            )
            if post.failure_reason:
                downgrade_reason = post.failure_reason
                warnings.append(f"segmentation_downgraded: {post.failure_reason}")
                log.warning("降级：%s", post.failure_reason)
            elif seg.confidence < float(cfg.get("segmentation.fallback_to_global_if_confidence_below")):
                downgrade_reason = (
                    f"segmentation_confidence_low: {seg.confidence:.3f} < "
                    f"{float(cfg.get('segmentation.fallback_to_global_if_confidence_below')):.3f}"
                )
                warnings.append(f"segmentation_downgraded: {downgrade_reason}")
                log.warning("降级：分割置信度过低 %.3f", seg.confidence)

    samples: SampleSet | None = None
    filtered: FilteredSamples | None = None
    selection: SelectionResult | None = None
    features: list[ClusterFeature] = []
    final_scene = "global" if downgrade_reason else (seg.scene if seg else decision.scene)

    if downgrade_reason is None and seg is not None and post is not None:
        try:
            t = time.perf_counter()
            samples = sample_mask(work.rgb, post.mask, seg.saliency, cfg, alpha=work.alpha)
            timings["sampling_ms"] = round((time.perf_counter() - t) * 1000.0, 2)
            log.info("采样：%d 像素（mask 内 %d）", samples.rgb.shape[0], samples.total_mask_pixels)

            t = time.perf_counter()
            filtered = filter_pixels(
                samples,
                post.mask,
                work.rgb,
                work.alpha,
                seg.scene,
                cfg,
                fallback_background_lab=seg.background_lab,
                use_background_filter="transparent_background" not in decision.reasons,
            )
            timings["filter_ms"] = round((time.perf_counter() - t) * 1000.0, 2)
            warnings.extend(filtered.warnings)

            t = time.perf_counter()
            clusters = cluster_lab(filtered.lab, cfg)
            features = build_features(
                clusters,
                filtered,
                work.rgb.shape[:2],
                filtered.background.lab if filtered.background.valid else seg.background_lab,
                seg.scene,
                cfg,
            )
            timings["clustering_scoring_ms"] = round((time.perf_counter() - t) * 1000.0, 2)
            if not features:
                raise EmptyMaskError("聚类后没有颜色簇")
            selection = select_subject_colors(features, seg.confidence, seg.scene, cfg)
            warnings.extend(selection.warnings)
            if selection.primary is None:
                raise EmptyMaskError("没有选出主体色")
            if (
                selection.primary.delta_e_background is not None
                and selection.primary.delta_e_background
                < float(cfg.get("filters.background.deltae_threshold"))
            ):
                warnings.append(
                    "primary_close_to_background: 主体色与背景色过近，结果可能受背景影响"
                )
                selection.confidence = min(
                    selection.confidence,
                    float(cfg.get("scoring.background_close_confidence_cap")),
                )
                selection.confidence_detail["subject_color_clear"] = False
                selection.confidence_detail["level"] = _level(selection.confidence, cfg)
        except Exception as exc:
            log.warning("主体色阶段失败，降级整图：%s", exc)
            downgrade_reason = f"subject_pipeline_failed: {exc}"
            warnings.append(f"segmentation_downgraded: {downgrade_reason}")
            final_scene = "global"
            selection = None
            features = []
            samples = None
            filtered = None

    t = time.perf_counter()
    try:
        global_tone = analyze_global_tone(work.rgb, work.alpha, cfg)
    except Exception as exc:
        raise ProcessingError(f"整图主色调分析失败：{exc}") from exc
    timings["global_tone_ms"] = round((time.perf_counter() - t) * 1000.0, 2)

    if downgrade_reason is not None or selection is None:
        final_scene = "global"
        primary, secondary, confidence, confidence_detail = _global_fallback(
            global_tone, cfg, downgrade_reason or "subject_pipeline_unavailable"
        )
    else:
        primary = selection.primary
        secondary = selection.secondary
        confidence = selection.confidence
        confidence_detail = dict(selection.confidence_detail)

    tendency = describe_color(primary, cfg, basis="primary")
    warnings = _dedupe(warnings)
    if downgrade_reason is not None:
        warnings.append("primary_fell_back_to_main_tone: 主体色不可用，primary 使用整图主色")
        warnings = _dedupe(warnings)

    timings["total_ms"] = round((time.perf_counter() - started) * 1000.0, 2)

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "image": {
            "path": str(image_path.resolve()) if image_path is not None else None,
            "name": image_name,
            "width": int(work.original_size[0]),
            "height": int(work.original_size[1]),
            "working_width": int(work.working_size[0]),
            "working_height": int(work.working_size[1]),
            "scale": round(float(work.scale), 4),
            "grayscale": bool(work.grayscale),
            "has_alpha": bool(work.has_alpha),
        },
        "scene": final_scene,
        "scene_detail": _build_scene_detail(
            decision,
            seg,
            post.metrics if post is not None else None,
            downgrade_reason,
            final_scene,
        ),
        "primary": _color_with_role(primary, "primary"),
        "secondary": [_color_with_role(item, "secondary") for item in secondary],
        "main_tone": _color_with_role(global_tone.main_tone, "main_tone"),
        "color_tendency": tendency,
        "confidence": round(float(confidence), 4),
        "confidence_detail": confidence_detail,
        "warnings": warnings,
        "diagnostics": {
            "config_source": str(cfg.source) if cfg.source else None,
            "timing_ms": timings,
            "scene_routing": decision.metrics,
            "segmentation": {
                "method": seg.reason if seg else None,
                "confidence": round(float(seg.confidence), 4) if seg else 0.0,
                "metrics": seg.metrics if seg else {},
            },
            "mask": post.metrics if post is not None else {},
            "sampling": {
                "method": samples.method if samples else None,
                "count": int(samples.rgb.shape[0]) if samples else 0,
                "mask_pixels": int(samples.total_mask_pixels) if samples else 0,
            },
            "filters": {
                "total": filtered.total if filtered else 0,
                "kept": filtered.kept if filtered else 0,
                "rejection": filtered.rejection if filtered else {},
                "median_saturation": round(filtered.median_saturation, 4) if filtered else None,
                "saturation_filter_active": filtered.saturation_filter_active if filtered else None,
                "background_uniformity": round(filtered.background.uniformity, 4) if filtered else None,
                "relaxed": filtered.relaxed if filtered else [],
            },
            "clusters": [feature.color_dict() for feature in features],
            "global_tone": {
                "sample_count": global_tone.sample_count,
                "dominance": round(global_tone.dominance, 4),
                "warnings": global_tone.warnings,
                "clusters": [feature.color_dict() for feature in global_tone.features],
            },
        },
    }

    if debug_dir is None:
        configured = str(cfg.get("output.debug_dir") or "").strip()
        debug_dir = configured or None
    if debug_dir:
        stem = Path(image_name).stem or "image"
        debug_warnings = _save_debug(
            debug_dir,
            stem,
            work,
            decision,
            seg,
            post.mask if post is not None else None,
            samples,
            filtered,
        )
        if debug_warnings:
            result["warnings"] = _dedupe(result["warnings"] + debug_warnings)

    log.info(
        "完成：scene=%s primary=%s main_tone=%s confidence=%.3f warnings=%d",
        final_scene,
        result["primary"]["hex"],
        result["main_tone"]["hex"],
        result["confidence"],
        len(result["warnings"]),
    )
    return result


def analyze_file(
    path: str | Path,
    *,
    cfg: Config | None = None,
    config_path: str | Path | None = None,
    overrides: list[str] | None = None,
    debug_dir: str | Path | None = None,
) -> dict[str, Any]:
    if cfg is None:
        cfg = load_config(config_path, overrides=overrides)
    image_path = Path(path).expanduser()
    loaded = load_image(image_path, cfg)
    work = preprocess(loaded, cfg)
    return _analyze_working(
        work,
        cfg,
        image_path=image_path,
        image_name=image_path.name,
        debug_dir=debug_dir,
    )


def analyze_image(
    rgb: np.ndarray,
    alpha: np.ndarray | None = None,
    *,
    cfg: Config | None = None,
    config_path: str | Path | None = None,
    overrides: list[str] | None = None,
    image_name: str = "<array>",
    debug_dir: str | Path | None = None,
) -> dict[str, Any]:
    """供程序调用的内存图像入口。rgb 支持 uint8 或 0-1 float。"""
    if cfg is None:
        cfg = load_config(config_path, overrides=overrides)
    arr = as_rgb_float(rgb)
    rgb_u8 = np.round(arr * 255.0).astype(np.uint8)
    height, width = rgb_u8.shape[:2]
    if alpha is None:
        alpha_u8 = np.full((height, width), 255, dtype=np.uint8)
    else:
        alpha_arr = np.asarray(alpha)
        if alpha_arr.shape[:2] != (height, width):
            raise ImageLoadError(f"alpha 尺寸与 RGB 不一致：{alpha_arr.shape} vs {(height, width)}")
        if alpha_arr.dtype != np.uint8:
            a = alpha_arr.astype(np.float64)
            if a.max(initial=0) <= 1.0:
                a = a * 255.0
            alpha_u8 = np.clip(np.round(a), 0, 255).astype(np.uint8)
        else:
            alpha_u8 = alpha_arr.copy()
    loaded = LoadedImage(
        rgb=rgb_u8,
        alpha=alpha_u8,
        original_size=(width, height),
        mode="RGB",
        grayscale=False,
        has_alpha=bool(np.any(alpha_u8 < 255)),
        icc_converted=False,
        warnings=[],
    )
    work = preprocess(loaded, cfg)
    return _analyze_working(
        work,
        cfg,
        image_path=None,
        image_name=image_name,
        debug_dir=debug_dir,
    )
