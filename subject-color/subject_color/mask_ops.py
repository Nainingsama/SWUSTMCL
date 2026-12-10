"""Mask 后处理：二值化、形态学、连通域、填洞、边缘腐蚀、面积校验。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .background import border_mask
from .config import Config


def ensure_binary(mask: np.ndarray) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.dtype == np.bool_:
        return arr
    return arr > 0


def _kernel(size: int) -> np.ndarray | None:
    if size <= 1:
        return None
    if size % 2 == 0:
        size += 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))


def morphology(mask: np.ndarray, open_kernel: int, close_kernel: int) -> np.ndarray:
    binary = ensure_binary(mask).astype(np.uint8) * 255
    kernel = _kernel(open_kernel)
    if kernel is not None:
        binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    kernel = _kernel(close_kernel)
    if kernel is not None:
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    return binary > 0


def keep_components(
    mask: np.ndarray,
    keep_ratio: float,
    min_pixels: int,
    max_components: int | None = None,
) -> tuple[np.ndarray, int, int]:
    """保留最大连通域 + 面积达到最大连通域 keep_ratio 的连通域。

    返回 (mask, 原始连通域数, 保留连通域数)。
    """
    binary = ensure_binary(mask).astype(np.uint8)
    if binary.sum() == 0:
        return np.zeros_like(binary, dtype=bool), 0, 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if count <= 1:
        return np.zeros_like(binary, dtype=bool), 0, 0

    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.int64)
    largest = int(np.max(areas))
    min_keep = max(int(min_pixels), int(round(largest * float(keep_ratio))))
    order = np.argsort(-areas)
    selected: list[int] = []
    for idx in order:
        area = int(areas[idx])
        if area < min_keep:
            continue
        if max_components is not None and len(selected) >= max_components:
            break
        selected.append(int(idx) + 1)

    out = np.isin(labels, selected)
    return out, int(len(areas)), int(len(selected))


def fill_small_holes(mask: np.ndarray, max_hole_ratio: float) -> tuple[np.ndarray, int]:
    binary = ensure_binary(mask).astype(np.uint8)
    if binary.sum() == 0:
        return binary.astype(bool), 0
    inverted = (1 - binary).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(inverted, connectivity=4)
    if count <= 1:
        return binary.astype(bool), 0

    height, width = binary.shape[:2]
    total = height * width
    max_hole_px = int(round(total * float(max_hole_ratio)))
    out = binary.copy()
    filled = 0
    border_labels = set(labels[0, :].tolist()) | set(labels[-1, :].tolist())
    border_labels |= set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())

    for idx in range(1, count):
        if idx in border_labels:
            continue
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area <= max_hole_px:
            out[labels == idx] = 1
            filled += 1
    return out.astype(bool), filled


def erode(mask: np.ndarray, pixels: int) -> np.ndarray:
    binary = ensure_binary(mask).astype(np.uint8) * 255
    pixels = int(pixels)
    if pixels <= 0:
        return binary > 0
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    return cv2.erode(binary, kernel, iterations=pixels) > 0


def border_leak_ratio(mask: np.ndarray, ratio: float) -> float:
    bmask = border_mask(mask.shape[:2], ratio)
    border_total = int(np.count_nonzero(bmask))
    if border_total == 0:
        return 0.0
    return float(np.count_nonzero(ensure_binary(mask) & bmask) / border_total)


@dataclass
class MaskPostResult:
    mask: np.ndarray
    area_ratio: float
    valid_area_ratio: float
    failure_reason: str | None
    metrics: dict[str, float | int | str | None] = field(default_factory=dict)


def postprocess_mask(mask: np.ndarray, alpha: np.ndarray, cfg: Config) -> MaskPostResult:
    binary = ensure_binary(mask)
    metrics: dict[str, float | int | str | None] = {}

    binary = morphology(
        binary,
        int(cfg.get("mask.open_kernel")),
        int(cfg.get("mask.close_kernel")),
    )

    kept, components_before, components_kept = keep_components(
        binary,
        float(cfg.get("mask.keep_component_ratio")),
        int(cfg.get("mask.min_component_pixels")),
    )
    metrics["components_before"] = components_before
    metrics["components_kept"] = components_kept
    metrics["largest_component_ratio"] = (
        float(np.count_nonzero(kept) / max(1, kept.size)) if kept.any() else 0.0
    )

    if cfg.get("mask.fill_holes"):
        kept, holes_filled = fill_small_holes(kept, float(cfg.get("mask.max_hole_ratio")))
        metrics["holes_filled"] = holes_filled

    eroded_pixels = int(cfg.get("mask.erode_pixels"))
    kept = erode(kept, eroded_pixels)
    metrics["eroded_pixels"] = eroded_pixels

    # 透明区域永远不算主体
    kept = kept & (alpha > 0)
    if kept.any():
        # 腐蚀后可能出现碎片，再做一次连通域收缩，但不再填洞
        kept, _, kept_components = keep_components(
            kept,
            float(cfg.get("mask.keep_component_ratio")),
            int(cfg.get("mask.min_component_pixels")),
        )
        metrics["components_after_erode"] = kept_components

    total = kept.size
    valid_total = int(np.count_nonzero(alpha > 0))
    area_ratio = float(np.count_nonzero(kept) / max(1, total))
    valid_area_ratio = float(np.count_nonzero(kept) / max(1, valid_total))
    metrics["area_ratio"] = area_ratio
    metrics["valid_area_ratio"] = valid_area_ratio
    metrics["border_leak"] = border_leak_ratio(
        kept, float(cfg.get("segmentation.confidence.border_width_ratio"))
    )

    failure: str | None = None
    if not kept.any():
        failure = "empty_mask"
    elif area_ratio < float(cfg.get("mask.min_area_ratio")):
        failure = (
            f"mask_too_small: area_ratio={area_ratio:.4f} < "
            f"{float(cfg.get('mask.min_area_ratio')):.4f}"
        )
    elif area_ratio > float(cfg.get("mask.max_area_ratio")):
        failure = (
            f"mask_too_large: area_ratio={area_ratio:.4f} > "
            f"{float(cfg.get('mask.max_area_ratio')):.4f}"
        )

    metrics["failure_reason"] = failure
    return MaskPostResult(
        mask=kept,
        area_ratio=area_ratio,
        valid_area_ratio=valid_area_ratio,
        failure_reason=failure,
        metrics=metrics,
    )
