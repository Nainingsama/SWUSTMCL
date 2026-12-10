"""Mask 内像素采样。保留坐标，供显著性与居中程度计算。"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .config import Config
from .errors import EmptyMaskError
from .mask_ops import ensure_binary


@dataclass
class SampleSet:
    rgb: np.ndarray          # (N,3) uint8
    coords: np.ndarray       # (N,2) int，顺序为 (y, x)
    saliency: np.ndarray | None
    total_mask_pixels: int
    method: str


def _limits(total: int, max_pixels: int, rng: np.random.Generator) -> np.ndarray:
    if total <= max_pixels:
        return np.arange(total)
    return np.sort(rng.choice(total, size=max_pixels, replace=False))


def sample_mask(
    rgb: np.ndarray,
    mask: np.ndarray,
    saliency: np.ndarray | None,
    cfg: Config,
    *,
    alpha: np.ndarray | None = None,
) -> SampleSet:
    binary = ensure_binary(mask)
    if alpha is not None:
        binary = binary & (alpha > 0)
    total_mask_pixels = int(np.count_nonzero(binary))
    if total_mask_pixels == 0:
        raise EmptyMaskError("mask 内没有可采样像素")

    height, width = binary.shape[:2]
    max_pixels = int(cfg.get("sampling.max_pixels"))
    method = str(cfg.get("sampling.method"))
    rng = np.random.default_rng(int(cfg.get("sampling.random_seed")))

    if method == "random":
        flat = np.flatnonzero(binary.reshape(-1))
        chosen = _limits(flat.size, max_pixels, rng)
        flat = flat[chosen]
        ys, xs = np.divmod(flat, width)
    else:
        step = max(1, int(math.ceil(math.sqrt(total_mask_pixels / float(max_pixels)))))
        offset = step // 2
        ys_grid = np.arange(offset, height, step, dtype=np.int32)
        xs_grid = np.arange(offset, width, step, dtype=np.int32)
        yy, xx = np.meshgrid(ys_grid, xs_grid, indexing="ij")
        ys = yy.reshape(-1)
        xs = xx.reshape(-1)
        selected = binary[ys, xs]
        ys = ys[selected]
        xs = xs[selected]
        if ys.size > max_pixels:
            chosen = _limits(ys.size, max_pixels, rng)
            ys, xs = ys[chosen], xs[chosen]

    if ys.size == 0:
        raise EmptyMaskError("网格采样没有命中 mask（mask 可能过小），请改用 sampling.method=random")

    coords = np.stack([ys, xs], axis=1).astype(np.int32)
    pixels = rgb[ys, xs].astype(np.uint8)
    sal_values = saliency[ys, xs].astype(np.float32) if saliency is not None else None
    return SampleSet(
        rgb=pixels,
        coords=coords,
        saliency=sal_values,
        total_mask_pixels=total_mask_pixels,
        method=method,
    )
