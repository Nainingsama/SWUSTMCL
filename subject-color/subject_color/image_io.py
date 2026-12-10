"""图片读取：EXIF 方向、ICC -> sRGB、透明通道、灰度/异常图片。"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from .config import Config
from .errors import ImageLoadError

_GRAY_MODES = {"1", "L", "LA", "I", "I;16", "I;16B", "I;16L", "F"}


@dataclass
class LoadedImage:
    rgb: np.ndarray
    alpha: np.ndarray
    original_size: tuple[int, int]  # (width, height)，已应用 EXIF 方向
    mode: str
    grayscale: bool
    has_alpha: bool
    icc_converted: bool
    warnings: list[str] = field(default_factory=list)


def _convert_icc_to_srgb(im: Image.Image) -> tuple[Image.Image, bool, str | None]:
    icc = im.info.get("icc_profile")
    if not icc:
        return im, False, None
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        srgb = ImageCms.createProfile("sRGB")
        converted = ImageCms.profileToProfile(im.convert("RGB"), profile, srgb, outputMode="RGB")
        return converted, True, None
    except Exception as exc:  # 坏 ICC 很常见，降级继续
        return im, False, f"icc_conversion_failed: {exc}"


def load_image(path: str | Path, cfg: Config) -> LoadedImage:
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise ImageLoadError(f"图片不存在或不是文件：{file_path}")

    warnings: list[str] = []
    try:
        with Image.open(file_path) as opened:
            try:
                opened.seek(0)  # GIF / APNG 取第一帧
            except EOFError:
                pass
            im = ImageOps.exif_transpose(opened)
            mode = im.mode
            width, height = im.size
            min_dim = int(cfg.get("preprocess.min_dimension"))
            if width < min_dim or height < min_dim:
                raise ImageLoadError(f"图片尺寸过小：{width}x{height}（最小 {min_dim}px）")

            # ICC 转换会丢掉 alpha，先把 alpha 单独保存下来
            alpha_arr: np.ndarray | None = None
            if "A" in im.getbands():
                alpha_arr = np.asarray(im.getchannel("A"), dtype=np.uint8).copy()
            elif "transparency" in im.info:
                alpha_arr = np.asarray(im.convert("RGBA"), dtype=np.uint8)[..., 3].copy()

            if cfg.get("preprocess.convert_icc_to_srgb"):
                im, icc_done, icc_warning = _convert_icc_to_srgb(im)
                if icc_warning:
                    warnings.append(icc_warning)
            else:
                icc_done = False

            has_alpha = alpha_arr is not None
            if has_alpha:
                rgba = im.convert("RGB")
                rgba.putalpha(Image.fromarray(alpha_arr))
                alpha = alpha_arr
                # 透明区域统一铺白，方便后续 Lab/HSV 计算；真正取样时用 alpha 排除
                white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                composited = Image.alpha_composite(white, rgba).convert("RGB")
                rgb = np.asarray(composited, dtype=np.uint8).copy()
            else:
                rgb = np.asarray(im.convert("RGB"), dtype=np.uint8).copy()
                alpha = np.full(rgb.shape[:2], 255, dtype=np.uint8)

            grayscale = mode in _GRAY_MODES
            if not grayscale and rgb.size:
                # 近似检测“RGB 里装灰度图”：抽样避免大图全量开销
                sample = rgb[:: max(1, height // 64), :: max(1, width // 64)].astype(np.int16)
                max_diff = int(np.max(sample) - np.min(sample)) if sample.size else 0
                grayscale = max_diff <= int(cfg.get("preprocess.grayscale_max_channel_diff"))
            if grayscale:
                warnings.append("grayscale_image: 输入为灰度图，颜色结果仅具有明度信息")

            return LoadedImage(
                rgb=rgb,
                alpha=alpha,
                original_size=(width, height),
                mode=mode,
                grayscale=grayscale,
                has_alpha=has_alpha,
                icc_converted=icc_done,
                warnings=warnings,
            )
    except ImageLoadError:
        raise
    except UnidentifiedImageError as exc:
        raise ImageLoadError(f"无法识别的图片格式：{file_path}") from exc
    except Image.DecompressionBombError as exc:
        raise ImageLoadError(f"图片像素数超过安全上限：{file_path}") from exc
    except OSError as exc:
        raise ImageLoadError(f"图片读取失败：{file_path}（{exc}）") from exc
    except Exception as exc:
        raise ImageLoadError(f"图片处理失败：{file_path}（{exc}）") from exc
