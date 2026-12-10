"""图像预处理：长边缩放、可选降噪、有效性检查、异常图诊断。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import Config
from .errors import ImageLoadError
from .image_io import LoadedImage


@dataclass
class WorkingImage:
    rgb: np.ndarray
    alpha: np.ndarray
    original_size: tuple[int, int]
    working_size: tuple[int, int]
    scale: float
    grayscale: bool
    has_alpha: bool
    warnings: list[str] = field(default_factory=list)


def _resize_rgb(rgb: np.ndarray, width: int, height: int) -> np.ndarray:
    if (rgb.shape[1], rgb.shape[0]) == (width, height):
        return rgb
    return cv2.resize(rgb, (width, height), interpolation=cv2.INTER_AREA)


def _resize_alpha(alpha: np.ndarray, width: int, height: int) -> np.ndarray:
    if (alpha.shape[1], alpha.shape[0]) == (width, height):
        return alpha
    resized = cv2.resize(alpha, (width, height), interpolation=cv2.INTER_AREA)
    return np.where(resized >= 127, 255, 0).astype(np.uint8)


def preprocess(image: LoadedImage, cfg: Config) -> WorkingImage:
    rgb = image.rgb
    alpha = image.alpha
    height, width = rgb.shape[:2]
    warnings = list(image.warnings)

    max_side = int(cfg.get("preprocess.max_side"))
    min_side = int(cfg.get("preprocess.min_side"))
    upscale_small = bool(cfg.get("preprocess.upscale_small"))
    long_side = max(width, height)
    target_long = long_side
    if long_side > max_side:
        target_long = max_side
    elif min_side and long_side < min_side and upscale_small:
        target_long = min_side

    if target_long != long_side:
        scale = target_long / float(long_side)
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        rgb = _resize_rgb(rgb, new_w, new_h)
        alpha = _resize_alpha(alpha, new_w, new_h)
    else:
        scale = 1.0

    valid = alpha > 0
    valid_ratio = float(valid.mean()) if valid.size else 0.0
    min_opaque = float(cfg.get("preprocess.min_opaque_ratio"))
    if valid_ratio <= 0.0:
        raise ImageLoadError("图片完全透明，没有可分析的像素")
    if valid_ratio < min_opaque:
        warnings.append(
            f"mostly_transparent: 不透明像素仅 {valid_ratio:.2%}，少于阈值 {min_opaque:.2%}"
        )

    if cfg.get("preprocess.denoise") and min(rgb.shape[:2]) >= 32:
        h = float(cfg.get("preprocess.denoise_h"))
        h_color = float(cfg.get("preprocess.denoise_h_color"))
        template = int(cfg.get("preprocess.denoise_template_window"))
        search = int(cfg.get("preprocess.denoise_search_window"))
        try:
            rgb = cv2.fastNlMeansDenoisingColored(rgb, None, h, h_color, template, search)
        except Exception as exc:  # 降噪失败不影响主流程
            warnings.append(f"denoise_failed: {exc}")

    # 全黑 / 全白 / 低对比度诊断：只告警，不在这里中断（主体分割会降级）
    valid_pixels = rgb[valid]
    if valid_pixels.size:
        mean = float(valid_pixels.mean())
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)[valid]
        std = float(gray.std())
        black_mean = float(cfg.get("diagnostics.all_black_mean"))
        white_mean = float(cfg.get("diagnostics.all_white_mean"))
        low_std = float(cfg.get("diagnostics.low_contrast_std"))
        if mean <= black_mean:
            warnings.append("all_black_image: 图片几乎全黑")
        elif mean >= white_mean:
            warnings.append("all_white_image: 图片几乎全白")
        elif std <= low_std:
            warnings.append(f"low_contrast_image: 灰度标准差仅 {std:.2f}")

    return WorkingImage(
        rgb=rgb,
        alpha=alpha,
        original_size=image.original_size,
        working_size=(rgb.shape[1], rgb.shape[0]),
        scale=scale,
        grayscale=image.grayscale,
        has_alpha=image.has_alpha,
        warnings=warnings,
    )
