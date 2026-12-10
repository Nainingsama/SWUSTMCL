"""颜色空间转换与色差计算（全部 numpy 向量化，sRGB / D65）。

约定：
- RGB 输入可以是 uint8 0-255，也可以是 float 0-1；函数会自动识别。
- HSV 输出 H ∈ [0, 360)，S/V ∈ [0, 1]。
- Lab 使用 CIE L*a*b* (D65)。
- ΔE2000 使用 Sharma 等人的标准实现。
"""

from __future__ import annotations

import numpy as np

_EPS = 1e-12
_D65 = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)
_RGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_XYZ_TO_RGB = np.array(
    [
        [3.2404542, -1.5371385, -0.4985314],
        [-0.9692660, 1.8760108, 0.0415560],
        [0.0556434, -0.2040259, 1.0572252],
    ],
    dtype=np.float64,
)


def as_rgb_float(rgb: np.ndarray | list | tuple) -> np.ndarray:
    """把任意 0-255 / 0-1 的 RGB 转成 float [0,1]，形状保持 (..., 3)。"""
    arr = np.asarray(rgb, dtype=np.float64)
    if arr.shape == (3,):
        arr = arr.reshape(1, 3)
    if arr.ndim < 2 or arr.shape[-1] != 3:
        raise ValueError(f"RGB 数组最后一维必须是 3，实际形状：{arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("RGB 含 NaN/Inf")
    if float(np.max(arr)) > 1.5:
        arr = arr / 255.0
    return np.clip(arr, 0.0, 1.0)


def _srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(rgb: np.ndarray) -> np.ndarray:
    return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(np.maximum(rgb, 0.0), 1.0 / 2.4) - 0.055)


def rgb_to_lab(rgb: np.ndarray | list | tuple) -> np.ndarray:
    arr = as_rgb_float(rgb)
    linear = _srgb_to_linear(arr)
    xyz = linear @ _RGB_TO_XYZ.T
    xyz = xyz / _D65
    delta = 6.0 / 29.0
    delta3 = delta**3
    f = np.where(xyz > delta3, np.cbrt(xyz), xyz / (3 * delta**2) + 4.0 / 29.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_rgb(lab: np.ndarray | list | tuple) -> np.ndarray:
    """Lab -> sRGB uint8。越界色会被裁剪到 sRGB 色域。"""
    arr = np.asarray(lab, dtype=np.float64)
    if arr.shape == (3,):
        arr = arr.reshape(1, 3)
    if arr.ndim < 2 or arr.shape[-1] != 3:
        raise ValueError(f"Lab 数组最后一维必须是 3，实际形状：{arr.shape}")
    L = arr[..., 0]
    a = arr[..., 1]
    b = arr[..., 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    delta = 6.0 / 29.0
    delta3 = delta**3

    def inv_f(t: np.ndarray) -> np.ndarray:
        return np.where(t > delta, t**3, 3 * delta**2 * (t - 4.0 / 29.0))

    xyz = np.stack([inv_f(fx), inv_f(fy), inv_f(fz)], axis=-1) * _D65
    linear = xyz @ _XYZ_TO_RGB.T
    srgb = np.clip(_linear_to_srgb(np.clip(linear, 0.0, 1.0)), 0.0, 1.0)
    return np.round(srgb * 255.0).astype(np.uint8)


def rgb_to_hsv(rgb: np.ndarray | list | tuple) -> np.ndarray:
    arr = as_rgb_float(rgb)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    maxc = np.max(arr, axis=-1)
    minc = np.min(arr, axis=-1)
    delta = maxc - minc
    hue = np.zeros_like(maxc)

    nonzero = delta > _EPS
    rmask = (maxc == r) & nonzero
    gmask = (maxc == g) & nonzero & ~rmask
    bmask = (maxc == b) & nonzero & ~rmask & ~gmask
    hue = np.where(rmask, ((g - b) / np.where(delta == 0, 1, delta)) % 6.0, hue)
    hue = np.where(gmask, (b - r) / np.where(delta == 0, 1, delta) + 2.0, hue)
    hue = np.where(bmask, (r - g) / np.where(delta == 0, 1, delta) + 4.0, hue)
    hue = (hue * 60.0) % 360.0
    sat = np.where(maxc > _EPS, delta / np.where(maxc == 0, 1, maxc), 0.0)
    out = np.stack([hue, np.clip(sat, 0, 1), np.clip(maxc, 0, 1)], axis=-1)
    return out


def hsv_to_rgb(hsv: np.ndarray | list | tuple) -> np.ndarray:
    """HSV(H 0-360, S/V 0-1) -> sRGB uint8。"""
    arr = np.asarray(hsv, dtype=np.float64)
    if arr.shape == (3,):
        arr = arr.reshape(1, 3)
    if arr.ndim < 2 or arr.shape[-1] != 3:
        raise ValueError(f"HSV 数组最后一维必须是 3，实际形状：{arr.shape}")
    h = np.mod(arr[..., 0], 360.0)
    s = np.clip(arr[..., 1], 0.0, 1.0)
    v = np.clip(arr[..., 2], 0.0, 1.0)
    c = v * s
    x = c * (1.0 - np.abs((h / 60.0) % 2.0 - 1.0))
    m = v - c
    seg = np.floor(h / 60.0).astype(int) % 6
    r = np.choose(seg, [c, x, 0 * c, 0 * c, x, c])
    g = np.choose(seg, [x, c, c, x, 0 * c, 0 * c])
    b = np.choose(seg, [0 * c, 0 * c, x, c, c, x])
    rgb = np.stack([r + m, g + m, b + m], axis=-1)
    return np.round(np.clip(rgb, 0, 1) * 255.0).astype(np.uint8)


def delta_e_76(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray | float:
    a = np.asarray(lab1, dtype=np.float64)
    b = np.asarray(lab2, dtype=np.float64)
    d = np.sqrt(np.sum((a - b) ** 2, axis=-1))
    return float(d) if np.ndim(d) == 0 else d


def delta_e_2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray | float:
    """CIEDE2000；支持逐像素或标量。"""
    a = np.asarray(lab1, dtype=np.float64)
    b = np.asarray(lab2, dtype=np.float64)
    a, b = np.broadcast_arrays(a, b)
    L1, a1, b1 = a[..., 0], a[..., 1], a[..., 2]
    L2, a2, b2 = b[..., 0], b[..., 1], b[..., 2]

    C1 = np.hypot(a1, b1)
    C2 = np.hypot(a2, b2)
    Cbar = (C1 + C2) / 2.0
    G = 0.5 * (1.0 - np.sqrt(Cbar**7 / (Cbar**7 + 25.0**7 + _EPS)))

    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = np.hypot(a1p, b1)
    C2p = np.hypot(a2p, b2)

    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0
    h1p = np.where(C1p < _EPS, 0.0, h1p)
    h2p = np.where(C2p < _EPS, 0.0, h2p)

    dLp = L2 - L1
    dCp = C2p - C1p
    dhp_raw = h2p - h1p
    dhp = np.where(dhp_raw > 180.0, dhp_raw - 360.0, dhp_raw)
    dhp = np.where(dhp < -180.0, dhp + 360.0, dhp)
    dhp = np.where((C1p * C2p) < _EPS, 0.0, dhp)
    dHp = 2.0 * np.sqrt(C1p * C2p) * np.sin(np.radians(dhp) / 2.0)

    Lbarp = (L1 + L2) / 2.0
    Cbarp = (C1p + C2p) / 2.0
    hsum = h1p + h2p
    hbarp = np.where(
        (C1p * C2p) < _EPS,
        hsum,
        np.where(
            np.abs(h1p - h2p) <= 180.0,
            hsum / 2.0,
            np.where(hsum < 360.0, (hsum + 360.0) / 2.0, (hsum - 360.0) / 2.0),
        ),
    )

    T = (
        1.0
        - 0.17 * np.cos(np.radians(hbarp - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * hbarp))
        + 0.32 * np.cos(np.radians(3.0 * hbarp + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * hbarp - 63.0))
    )
    d_theta = 30.0 * np.exp(-(((hbarp - 275.0) / 25.0) ** 2))
    Rc = 2.0 * np.sqrt(Cbarp**7 / (Cbarp**7 + 25.0**7 + _EPS))
    Sl = 1.0 + (0.015 * (Lbarp - 50.0) ** 2) / np.sqrt(20.0 + (Lbarp - 50.0) ** 2)
    Sc = 1.0 + 0.045 * Cbarp
    Sh = 1.0 + 0.015 * Cbarp * T
    Rt = -np.sin(np.radians(2.0 * d_theta)) * Rc

    dl = dLp / Sl
    dc = dCp / Sc
    dh = dHp / Sh
    out = np.sqrt(np.maximum(dl**2 + dc**2 + dh**2 + Rt * dc * dh, 0.0))
    return float(out) if np.ndim(out) == 0 else out


def rgb_to_hex(rgb: np.ndarray | list | tuple) -> str:
    arr = np.asarray(rgb).reshape(-1)[:3].astype(np.float64)
    if float(np.max(arr)) <= 1.5:
        arr = arr * 255.0
    vals = np.clip(np.round(arr), 0, 255).astype(int)
    return "#{:02X}{:02X}{:02X}".format(*vals)


def hex_to_rgb(value: str) -> np.ndarray:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"非法 HEX：{value}")
    return np.array([int(text[i : i + 2], 16) for i in (0, 2, 4)], dtype=np.uint8)


def hue_distance(h1: float, h2: float) -> float:
    d = abs((float(h1) - float(h2)) % 360.0)
    return min(d, 360.0 - d)


def chroma(lab: np.ndarray) -> np.ndarray | float:
    arr = np.asarray(lab, dtype=np.float64)
    c = np.hypot(arr[..., 1], arr[..., 2])
    return float(c) if np.ndim(c) == 0 else c


def relative_luminance(rgb: np.ndarray | list | tuple) -> np.ndarray | float:
    """WCAG 相对亮度，用于判断壁纸整体明暗。"""
    arr = as_rgb_float(rgb)
    linear = _srgb_to_linear(arr)
    lum = 0.2126 * linear[..., 0] + 0.7152 * linear[..., 1] + 0.0722 * linear[..., 2]
    return float(lum) if np.ndim(lum) == 0 else lum
