"""色彩属性描述：色相族、冷暖、饱和度、明度。"""

from __future__ import annotations

from typing import Any

from .config import Config
from .scoring import ClusterFeature


def _in_ranges(hue: float, ranges: list) -> bool:
    for start, end in ranges:
        if start <= end:
            if start <= hue < end:
                return True
        elif hue >= start or hue < end:
            return True
    return False


def _distance_to_ranges(hue: float, ranges: list) -> float:
    best = 360.0
    for start, end in ranges:
        if start <= end:
            if start <= hue <= end:
                return 0.0
            best = min(best, abs(hue - start), abs(hue - end))
        else:
            if hue >= start or hue <= end:
                return 0.0
            best = min(best, abs(hue - start), abs(hue - end))
    return best


def _hue_family(hue: float, grayish: bool, cfg: Config) -> str:
    if grayish:
        return str(cfg.get("color.gray_label"))
    for family in cfg.get("color.hue_families"):
        start = float(family["start"])
        end = float(family["end"])
        if start <= end:
            if start <= hue < end:
                return str(family["name"])
        elif hue >= start or hue < end:
            return str(family["name"])
    return "未知色系"


def _temperature(hue: float, grayish: bool, saturation: float, cfg: Config) -> str:
    if grayish:
        return "中性"
    warm = cfg.get("color.warm_ranges")
    cool = cfg.get("color.cool_ranges")
    margin = float(cfg.get("color.neutral_margin"))
    if _in_ranges(hue, warm):
        return "暖"
    if _in_ranges(hue, cool):
        return "冷"
    if _distance_to_ranges(hue, warm) <= margin:
        return "暖"
    if _distance_to_ranges(hue, cool) <= margin:
        return "冷"
    if saturation < float(cfg.get("color.saturation_low")):
        return "中性"
    return "中性"


def _level(value: float, low: float, high: float) -> str:
    if value >= high:
        return "高"
    if value <= low:
        return "低"
    return "中"


def describe_color(feature: ClusterFeature, cfg: Config, basis: str = "primary") -> dict[str, Any]:
    hue, saturation, value = (float(v) for v in feature.hsv)
    family = _hue_family(hue, feature.grayish, cfg)
    temperature = _temperature(hue, feature.grayish, saturation, cfg)
    sat_level = _level(
        saturation,
        float(cfg.get("color.saturation_low")),
        float(cfg.get("color.saturation_high")),
    )
    light_level = _level(
        value,
        float(cfg.get("color.lightness_low")),
        float(cfg.get("color.lightness_high")),
    )
    description = f"{temperature}色 · {sat_level}饱和 · {light_level}明度（{family}）"
    return {
        "basis": basis,
        "hex": feature.hex,
        "hue_family": family,
        "hue_degrees": round(hue, 1),
        "temperature": temperature,
        "saturation_level": sat_level,
        "lightness_level": light_level,
        "description": description,
        "hsv": [
            round(hue, 1),
            round(saturation, 4),
            round(value, 4),
        ],
        "lab": [round(float(v), 2) for v in feature.lab],
        "grayish": bool(feature.grayish),
    }
