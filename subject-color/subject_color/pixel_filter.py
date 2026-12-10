"""像素过滤：过暗/过亮、自适应低饱和、背景色 ΔE2000、可选肤色。

过滤过狠时会按配置渐进回退，并记录 warning，避免整张图直接失败。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .background import MaskBackground, estimate_mask_background
from .colors import delta_e_2000, rgb_to_hsv, rgb_to_lab
from .config import Config
from .sampling import SampleSet
from .skin import skin_mask_at_points

log = logging.getLogger("subject_color.filter")


@dataclass
class FilteredSamples:
    rgb: np.ndarray
    lab: np.ndarray
    hsv: np.ndarray
    coords: np.ndarray
    saliency: np.ndarray | None
    background: MaskBackground
    total: int
    kept: int
    rejection: dict[str, int] = field(default_factory=dict)
    median_saturation: float = 0.0
    saturation_filter_active: bool = False
    relaxed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _build_mask(
    rgb: np.ndarray,
    lab: np.ndarray,
    hsv: np.ndarray,
    background: MaskBackground,
    cfg: Config,
    scene: str,
    *,
    apply_value: bool,
    apply_saturation: bool,
    apply_background: bool,
    apply_skin: bool,
) -> tuple[np.ndarray, dict[str, int]]:
    total = lab.shape[0]
    keep = np.ones(total, dtype=bool)
    rejection = {"value": 0, "saturation": 0, "background": 0, "skin": 0}

    if apply_value:
        value = hsv[:, 2]
        value_mask = (value >= float(cfg.get("filters.value_min"))) & (
            value <= float(cfg.get("filters.value_max"))
        )
        rejection["value"] = int(np.count_nonzero(~value_mask))
        keep &= value_mask

    if apply_saturation:
        floor = float(cfg.get("filters.saturation.low_sat_floor"))
        sat_mask = hsv[:, 1] >= floor
        rejection["saturation"] = int(np.count_nonzero(~sat_mask))
        keep &= sat_mask

    if apply_background and background.valid and background.lab is not None:
        delta = np.asarray(delta_e_2000(lab, background.lab), dtype=np.float64)
        bg_mask = delta >= float(cfg.get("filters.background.deltae_threshold"))
        rejection["background"] = int(np.count_nonzero(~bg_mask))
        keep &= bg_mask

    if apply_skin and scene == "portrait":
        skin = skin_mask_at_points(rgb, cfg)
        skin_mask_keep = ~skin
        rejection["skin"] = int(np.count_nonzero(~skin_mask_keep))
        keep &= skin_mask_keep

    return keep, rejection


def filter_pixels(
    samples: SampleSet,
    mask: np.ndarray,
    full_rgb: np.ndarray,
    alpha: np.ndarray,
    scene: str,
    cfg: Config,
    fallback_background_lab: np.ndarray | None = None,
    use_background_filter: bool = True,
) -> FilteredSamples:
    background = (
        estimate_mask_background(full_rgb, mask, alpha, cfg)
        if use_background_filter
        else MaskBackground(
            lab=None,
            rgb=None,
            uniformity=0.0,
            sample_count=0,
            outside_ratio=0.0,
            valid=False,
            warning=None,
        )
    )
    if not background.valid and fallback_background_lab is not None:
        background = MaskBackground(
            lab=np.asarray(fallback_background_lab, dtype=np.float64),
            rgb=None,
            uniformity=0.0,
            sample_count=0,
            outside_ratio=0.0,
            valid=True,
            warning=background.warning,
        )

    lab = rgb_to_lab(samples.rgb)
    hsv = rgb_to_hsv(samples.rgb)
    median_saturation = float(np.median(hsv[:, 1])) if hsv.shape[0] else 0.0
    mode = str(cfg.get("filters.saturation.mode"))
    if mode == "on":
        sat_active = True
    elif mode == "off":
        sat_active = False
    else:
        sat_active = median_saturation >= float(cfg.get("filters.saturation.median_sat_threshold"))

    apply_skin = bool(cfg.get("filters.skin.enabled")) and scene == "portrait"
    total = int(lab.shape[0])
    min_pixels = int(cfg.get("filters.min_pixels"))
    min_ratio = float(cfg.get("filters.min_ratio_of_samples"))
    warnings: list[str] = []
    if background.warning:
        warnings.append(background.warning)

    relaxed: list[str] = []
    apply_value = True
    apply_sat = sat_active
    apply_bg = bool(cfg.get("filters.background.enabled")) and background.valid
    if use_background_filter and cfg.get("filters.background.enabled") and not background.valid:
        warnings.append("background_filter_disabled: 无法估计 mask 外背景色")

    keep, rejection = _build_mask(
        samples.rgb,
        lab,
        hsv,
        background,
        cfg,
        scene,
        apply_value=apply_value,
        apply_saturation=apply_sat,
        apply_background=apply_bg,
        apply_skin=apply_skin,
    )

    def too_few(k: np.ndarray) -> bool:
        count = int(np.count_nonzero(k))
        return count < min_pixels or count < int(np.ceil(total * min_ratio))

    fallback = cfg.section("filters.fallback")
    if too_few(keep) and fallback.get("relax_background") and apply_bg:
        apply_bg = False
        relaxed.append("background")
        log.warning("过滤后像素过少，回退：关闭背景色过滤")
        keep, rejection = _build_mask(
            samples.rgb, lab, hsv, background, cfg, scene,
            apply_value=apply_value, apply_saturation=apply_sat,
            apply_background=apply_bg, apply_skin=apply_skin,
        )
    if too_few(keep) and fallback.get("relax_saturation") and apply_sat:
        apply_sat = False
        relaxed.append("saturation")
        log.warning("过滤后像素过少，回退：关闭低饱和过滤")
        keep, rejection = _build_mask(
            samples.rgb, lab, hsv, background, cfg, scene,
            apply_value=apply_value, apply_saturation=apply_sat,
            apply_background=apply_bg, apply_skin=apply_skin,
        )
    if too_few(keep) and fallback.get("relax_value"):
        apply_value = False
        relaxed.append("value")
        log.warning("过滤后像素过少，回退：关闭明度过滤")
        keep, rejection = _build_mask(
            samples.rgb, lab, hsv, background, cfg, scene,
            apply_value=apply_value, apply_saturation=apply_sat,
            apply_background=apply_bg, apply_skin=apply_skin,
        )
    if too_few(keep) and fallback.get("use_all_if_needed"):
        relaxed.append("all")
        keep = np.ones(total, dtype=bool)
        rejection = {"value": 0, "saturation": 0, "background": 0, "skin": 0}
        log.warning("过滤后像素过少，回退：使用全部 mask 内采样像素")
        warnings.append("filters_fully_relaxed: 像素过滤全部回退，主体色可能受背景/阴影影响")

    kept_count = int(np.count_nonzero(keep))
    if kept_count == 0:
        # 理论上 use_all 后不会发生；保留防御
        keep = np.ones(total, dtype=bool)
        kept_count = total
        relaxed.append("all")
        warnings.append("filters_fully_relaxed: 过滤结果为空，已退回全部采样像素")

    if relaxed:
        warnings.append(f"filters_relaxed: {','.join(relaxed)}")

    metrics: dict[str, Any] = {
        "total_samples": total,
        "kept": kept_count,
        "kept_ratio": round(kept_count / max(1, total), 4),
        "rejected": rejection,
        "median_saturation": round(median_saturation, 4),
        "saturation_filter_active": sat_active,
        "background_uniformity": round(background.uniformity, 4),
        "background_samples": background.sample_count,
    }
    log.info(
        "过滤：采样 %d，保留 %d（%.1f%%），拒绝 %s，S中位=%.2f，低饱和过滤=%s",
        total,
        kept_count,
        100.0 * kept_count / max(1, total),
        rejection,
        median_saturation,
        sat_active,
    )

    return FilteredSamples(
        rgb=samples.rgb[keep],
        lab=lab[keep],
        hsv=hsv[keep],
        coords=samples.coords[keep],
        saliency=samples.saliency[keep] if samples.saliency is not None else None,
        background=background,
        total=total,
        kept=kept_count,
        rejection=rejection,
        median_saturation=median_saturation,
        saturation_filter_active=sat_active,
        relaxed=relaxed,
        warnings=warnings,
    )
