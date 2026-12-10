"""配置加载、深度合并、CLI 覆盖与取值校验。"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import ConfigError

_MISSING = object()
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "default.yaml"


def _load_raw(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigError(f"配置文件不存在：{path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"配置文件无法读取：{path}（{exc}）") from exc

    suffix = path.suffix.lower()
    try:
        if suffix in (".yaml", ".yml"):
            try:
                import yaml
            except ImportError as exc:  # pragma: no cover - 依赖缺失时的清晰提示
                raise ConfigError("读取 YAML 需要 PyYAML：pip install PyYAML") from exc
            data = yaml.safe_load(text)
        elif suffix == ".json":
            data = json.loads(text)
        else:
            raise ConfigError(f"不支持的配置文件类型：{suffix}（仅支持 .yaml/.yml/.json）")
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(f"配置文件格式错误：{path}（{exc}）") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"配置文件根节点必须是对象：{path}")
    return data


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """返回新字典，override 覆盖 base；列表整体替换。"""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _deep_merge(dict(out[key]), value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _parse_override_value(text: str) -> Any:
    """--set key=value 的值按 YAML 标量解析，失败则保留字符串。"""
    try:
        import yaml

        return yaml.safe_load(text)
    except Exception:
        return text


class Config:
    """轻量、只读配置访问器。

    缺失键默认抛错，避免业务代码偷偷使用硬编码默认值；
    仅对算法内部常量（如 eps）保留代码内默认。
    """

    def __init__(self, data: Mapping[str, Any], source: Path | None = None):
        self.raw: dict[str, Any] = copy.deepcopy(dict(data))
        self.source = source

    def get(self, dotted: str, default: Any = _MISSING) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, Mapping) or part not in cur:
                if default is _MISSING:
                    raise ConfigError(f"缺少配置项：{dotted}（来源：{self.source or '内存'}）")
                return default
            cur = cur[part]
        return cur

    def section(self, dotted: str) -> dict[str, Any]:
        value = self.get(dotted)
        if not isinstance(value, dict):
            raise ConfigError(f"配置项 {dotted} 应为对象，实际为 {type(value).__name__}")
        return value

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.raw)

    def set(self, dotted: str, value: Any) -> None:
        """仅供 CLI --set 使用；会先确认键存在，避免拼写错误静默生效。"""
        parts = dotted.split(".")
        cur: Any = self.raw
        for part in parts[:-1]:
            if not isinstance(cur, dict) or part not in cur:
                raise ConfigError(f"--set 的目标键不存在：{dotted}")
            cur = cur[part]
        if not isinstance(cur, dict) or parts[-1] not in cur:
            raise ConfigError(f"--set 的目标键不存在：{dotted}")
        cur[parts[-1]] = value


def apply_overrides(config: Config, overrides: Iterable[str]) -> None:
    for item in overrides:
        if "=" not in item:
            raise ConfigError(f"--set 需要 key=value 形式，收到：{item}")
        key, raw_value = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ConfigError(f"--set 的 key 不能为空：{item}")
        config.set(key, _parse_override_value(raw_value.strip()))


def _validate_number(
    cfg: Config,
    path: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    integer: bool = False,
    exclusive_min: bool = False,
) -> None:
    value = cfg.get(path)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"配置项 {path} 必须是数值，实际为 {value!r}")
    if integer and int(value) != value:
        raise ConfigError(f"配置项 {path} 必须是整数，实际为 {value!r}")
    if minimum is not None:
        if exclusive_min and value <= minimum:
            raise ConfigError(f"配置项 {path} 必须 > {minimum}，实际为 {value}")
        if not exclusive_min and value < minimum:
            raise ConfigError(f"配置项 {path} 必须 >= {minimum}，实际为 {value}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"配置项 {path} 必须 <= {maximum}，实际为 {value}")


def _validate_ratio(cfg: Config, path: str, *, allow_zero: bool = True) -> None:
    _validate_number(cfg, path, minimum=0.0 if allow_zero else 0.0, maximum=1.0)
    if not allow_zero and cfg.get(path) == 0:
        raise ConfigError(f"配置项 {path} 必须 > 0")


def _validate_odd_kernel(cfg: Config, path: str) -> None:
    value = cfg.get(path)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value % 2 == 0:
        raise ConfigError(f"配置项 {path} 必须是正奇数，实际为 {value!r}")


def _validate_ranges(cfg: Config, path: str) -> None:
    ranges = cfg.get(path)
    if not isinstance(ranges, list) or not ranges:
        raise ConfigError(f"配置项 {path} 必须是非空区间列表")
    for item in ranges:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or not all(isinstance(v, (int, float)) for v in item)
            or not (0 <= float(item[0]) < 360 and 0 < float(item[1]) <= 360)
        ):
            raise ConfigError(f"配置项 {path} 含非法区间：{item!r}")


def validate_config(cfg: Config) -> None:
    """校验关键配置。未列出的扩展键允许存在。"""
    # 预处理
    _validate_number(cfg, "preprocess.max_side", minimum=128, maximum=4096, integer=True)
    _validate_number(cfg, "preprocess.min_side", minimum=0, maximum=4096, integer=True)
    if cfg.get("preprocess.min_side") > cfg.get("preprocess.max_side"):
        raise ConfigError("preprocess.min_side 不能大于 max_side")
    _validate_number(cfg, "preprocess.min_dimension", minimum=4, maximum=256, integer=True)
    _validate_number(cfg, "preprocess.grayscale_max_channel_diff", minimum=0, maximum=16, integer=True)
    _validate_ratio(cfg, "preprocess.min_opaque_ratio")
    _validate_number(cfg, "preprocess.denoise_h", minimum=0, maximum=30)
    _validate_number(cfg, "preprocess.denoise_h_color", minimum=0, maximum=30)

    # 场景
    _validate_ratio(cfg, "scene.border_width_ratio")
    _validate_ratio(cfg, "scene.corner_patch_ratio")
    _validate_number(cfg, "scene.uniform_deltae", minimum=0)
    _validate_ratio(cfg, "scene.solid_min_uniformity")
    _validate_number(cfg, "scene.solid_max_corner_std", minimum=0)
    _validate_number(cfg, "scene.solid_max_border_std", minimum=0)
    _validate_ratio(cfg, "scene.portrait.min_skin_ratio")
    _validate_ratio(cfg, "scene.portrait.max_skin_ratio")
    if cfg.get("scene.portrait.min_skin_ratio") >= cfg.get("scene.portrait.max_skin_ratio"):
        raise ConfigError("scene.portrait.min_skin_ratio 必须小于 max_skin_ratio")
    _validate_ratio(cfg, "scene.portrait.min_largest_skin_ratio")
    _validate_ratio(cfg, "scene.portrait.face_center_y_max")
    _validate_ratio(cfg, "scene.portrait.face_center_x_min")
    _validate_ratio(cfg, "scene.portrait.face_center_x_max")
    _validate_number(cfg, "scene.portrait.max_face_aspect", minimum=1)
    _validate_ratio(cfg, "scene.portrait.min_face_compactness")
    if not isinstance(cfg.get("scene.portrait.use_mediapipe"), bool):
        raise ConfigError("scene.portrait.use_mediapipe 必须是布尔值")
    _validate_number(cfg, "scene.portrait.mediapipe_model_selection", minimum=0, maximum=1, integer=True)
    _validate_ratio(cfg, "scene.portrait.mediapipe_min_detection_confidence")
    _validate_ratio(cfg, "scene.generic.saliency_top_quantile")
    _validate_ratio(cfg, "scene.generic.saliency_concentration_min")
    _validate_number(cfg, "scene.generic.center_contrast_min", minimum=0)
    _validate_ratio(cfg, "scene.transparent.border_opaque_max")
    _validate_ratio(cfg, "scene.transparent.min_alpha_ratio")
    _validate_ratio(cfg, "scene.transparent.max_alpha_ratio")
    _validate_ratio(cfg, "scene.transparent.confidence")
    if cfg.get("scene.transparent.min_alpha_ratio") >= cfg.get("scene.transparent.max_alpha_ratio"):
        raise ConfigError("scene.transparent.min_alpha_ratio 必须小于 max_alpha_ratio")
    _validate_ratio(cfg, "scene.landscape_confidence")
    for key in (
        "face_base",
        "face_skin_bonus_max",
        "skin_base",
        "skin_ratio_bonus_max",
        "center_bonus",
        "compactness_bonus",
        "max",
    ):
        _validate_ratio(cfg, f"scene.portrait.confidence.{key}")
    _validate_number(
        cfg, "scene.portrait.confidence.skin_ratio_reference", minimum=1e-9, exclusive_min=True
    )
    for key in ("base", "uniformity_weight", "white_bonus", "corner_std_penalty", "max"):
        _validate_ratio(cfg, f"scene.product_confidence.{key}")
    for key in ("base", "concentration_weight", "center_weight", "max"):
        _validate_ratio(cfg, f"scene.generic.confidence.{key}")

    # 分割
    _validate_ratio(cfg, "segmentation.fallback_to_global_if_confidence_below")
    for key in ("area_weight", "border_leak_weight", "saliency_contrast_weight", "background_contrast_weight"):
        _validate_number(cfg, f"segmentation.confidence.{key}", minimum=0)
    _validate_ratio(cfg, "segmentation.confidence.min_area_ratio")
    _validate_ratio(cfg, "segmentation.confidence.max_area_ratio")
    if cfg.get("segmentation.confidence.min_area_ratio") >= cfg.get("segmentation.confidence.max_area_ratio"):
        raise ConfigError("segmentation.confidence.min_area_ratio 必须小于 max_area_ratio")
    _validate_ratio(cfg, "segmentation.confidence.border_leak_max")
    _validate_number(cfg, "segmentation.confidence.saliency_contrast_scale", minimum=1e-9, exclusive_min=True)
    _validate_number(cfg, "segmentation.confidence.bg_contrast_scale", minimum=1e-9, exclusive_min=True)

    if not isinstance(cfg.get("segmentation.optional.enabled"), bool):
        raise ConfigError("segmentation.optional.enabled 必须是布尔值")
    if cfg.get("segmentation.optional.backend") not in ("auto", "rembg"):
        raise ConfigError("segmentation.optional.backend 只能是 auto 或 rembg")
    _validate_ratio(cfg, "segmentation.optional.min_area_ratio")
    _validate_ratio(cfg, "segmentation.optional.max_area_ratio")
    if cfg.get("segmentation.optional.min_area_ratio") >= cfg.get("segmentation.optional.max_area_ratio"):
        raise ConfigError("segmentation.optional.min_area_ratio 必须小于 max_area_ratio")

    _validate_number(cfg, "segmentation.solid.bg_deltae76", minimum=0)
    _validate_ratio(cfg, "segmentation.solid.candidate_min_ratio")
    _validate_ratio(cfg, "segmentation.solid.candidate_max_ratio")
    if cfg.get("segmentation.solid.candidate_min_ratio") >= cfg.get("segmentation.solid.candidate_max_ratio"):
        raise ConfigError("segmentation.solid.candidate_min_ratio 必须小于 candidate_max_ratio")
    _validate_odd_kernel(cfg, "segmentation.solid.open_kernel")
    _validate_odd_kernel(cfg, "segmentation.solid.close_kernel")
    _validate_ratio(cfg, "segmentation.solid.keep_component_ratio")
    _validate_ratio(cfg, "segmentation.solid.saliency_boost_quantile")

    _validate_number(cfg, "segmentation.portrait.grabcut_iterations", minimum=1, maximum=20, integer=True)
    _validate_ratio(cfg, "segmentation.portrait.border_bg_ratio")
    _validate_number(cfg, "segmentation.portrait.skin_probable_dilate", minimum=0, maximum=101, integer=True)
    _validate_ratio(cfg, "segmentation.portrait.torso_center_y")
    _validate_ratio(cfg, "segmentation.portrait.torso_axis_x", allow_zero=False)
    _validate_ratio(cfg, "segmentation.portrait.torso_axis_y", allow_zero=False)
    _validate_ratio(cfg, "segmentation.portrait.face_expand_x")
    _validate_ratio(cfg, "segmentation.portrait.face_expand_bottom")
    _validate_ratio(cfg, "segmentation.portrait.saliency_probable_quantile")
    _validate_number(cfg, "segmentation.portrait.definite_fg_erode", minimum=0, maximum=20, integer=True)

    _validate_number(cfg, "segmentation.generic.grabcut_iterations", minimum=1, maximum=20, integer=True)
    _validate_ratio(cfg, "segmentation.generic.saliency_threshold_quantile")
    _validate_ratio(cfg, "segmentation.generic.saliency_relaxed_quantile")
    _validate_ratio(cfg, "segmentation.generic.min_candidate_ratio")
    _validate_ratio(cfg, "segmentation.generic.max_candidate_ratio")
    _validate_ratio(cfg, "segmentation.generic.border_bg_ratio")
    _validate_number(cfg, "segmentation.generic.definite_bg_deltae76", minimum=0)
    _validate_ratio(cfg, "segmentation.generic.probable_bg_saliency_quantile")
    _validate_ratio(cfg, "segmentation.generic.definite_fg_saliency_quantile")
    _validate_number(cfg, "segmentation.generic.definite_fg_erode", minimum=0, maximum=20, integer=True)

    # 显著性
    _validate_number(cfg, "saliency.max_side", minimum=32, maximum=512, integer=True)
    _validate_number(cfg, "saliency.blur_sigma", minimum=0.1)
    _validate_ratio(cfg, "saliency.center_prior_weight")
    _validate_number(cfg, "saliency.robust_low_percentile", minimum=0, maximum=100)
    _validate_number(cfg, "saliency.robust_high_percentile", minimum=0, maximum=100)
    if cfg.get("saliency.robust_low_percentile") >= cfg.get("saliency.robust_high_percentile"):
        raise ConfigError("saliency.robust_low_percentile 必须小于 robust_high_percentile")
    _validate_ratio(cfg, "saliency.center_fraction", allow_zero=False)
    _validate_ratio(cfg, "saliency.border_fraction", allow_zero=False)
    if cfg.get("saliency.center_fraction") + 2 * cfg.get("saliency.border_fraction") > 1.0:
        raise ConfigError("saliency.center_fraction 与 border_fraction 之和不应超过 1")

    # Mask
    _validate_odd_kernel(cfg, "mask.open_kernel")
    _validate_odd_kernel(cfg, "mask.close_kernel")
    _validate_ratio(cfg, "mask.keep_component_ratio")
    _validate_number(cfg, "mask.min_component_pixels", minimum=0, integer=True)
    _validate_ratio(cfg, "mask.max_hole_ratio")
    _validate_number(cfg, "mask.erode_pixels", minimum=0, maximum=50, integer=True)
    _validate_ratio(cfg, "mask.min_area_ratio")
    _validate_ratio(cfg, "mask.max_area_ratio")
    if cfg.get("mask.min_area_ratio") >= cfg.get("mask.max_area_ratio"):
        raise ConfigError("mask.min_area_ratio 必须小于 mask.max_area_ratio")

    # 采样 / 过滤
    if cfg.get("sampling.method") not in ("grid", "random"):
        raise ConfigError("sampling.method 只能是 grid 或 random")
    _validate_number(cfg, "sampling.max_pixels", minimum=100, maximum=500000, integer=True)
    _validate_ratio(cfg, "filters.value_min")
    _validate_ratio(cfg, "filters.value_max")
    if cfg.get("filters.value_min") >= cfg.get("filters.value_max"):
        raise ConfigError("filters.value_min 必须小于 filters.value_max")
    if cfg.get("filters.saturation.mode") not in ("auto", "on", "off"):
        raise ConfigError("filters.saturation.mode 只能是 auto/on/off")
    _validate_ratio(cfg, "filters.saturation.median_sat_threshold")
    _validate_ratio(cfg, "filters.saturation.low_sat_floor")
    _validate_number(cfg, "filters.background.deltae_threshold", minimum=0, maximum=100)
    _validate_number(cfg, "filters.background.max_samples", minimum=100, integer=True)
    _validate_ratio(cfg, "filters.background.min_outside_ratio")
    _validate_ratio(cfg, "filters.background.uniformity_warn_below")
    _validate_number(cfg, "filters.min_pixels", minimum=1, integer=True)
    _validate_ratio(cfg, "filters.min_ratio_of_samples")

    # 聚类 / 打分
    k_mode = cfg.get("clustering.k_mode")
    if k_mode not in ("fixed", "silhouette"):
        raise ConfigError("clustering.k_mode 只能是 fixed 或 silhouette")
    k = cfg.get("clustering.k")
    if k is not None:
        _validate_number(cfg, "clustering.k", minimum=1, maximum=32, integer=True)
    _validate_number(cfg, "clustering.k_min", minimum=2, maximum=32, integer=True)
    _validate_number(cfg, "clustering.k_max", minimum=2, maximum=32, integer=True)
    if cfg.get("clustering.k_min") > cfg.get("clustering.k_max"):
        raise ConfigError("clustering.k_min 不能大于 k_max")
    _validate_number(cfg, "clustering.random_state", minimum=0, integer=True)
    _validate_number(cfg, "clustering.n_init", minimum=1, maximum=100, integer=True)
    _validate_number(cfg, "clustering.batch_size", minimum=32, integer=True)
    _validate_number(cfg, "clustering.max_iter", minimum=1, integer=True)
    _validate_number(cfg, "clustering.tol", minimum=0)
    _validate_number(cfg, "clustering.min_cluster_size", minimum=2, integer=True)

    weights = cfg.section("scoring.weights")
    weight_sum = 0.0
    for key in ("area", "saliency", "center", "background_contrast", "gray_penalty"):
        value = weights.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ConfigError(f"scoring.weights.{key} 必须是非负数")
        weight_sum += float(value)
    if weight_sum <= 0:
        raise ConfigError("scoring.weights 之和必须大于 0")
    for scene_name, enabled in cfg.section("scoring.gray_penalty_by_scene").items():
        if not isinstance(enabled, bool):
            raise ConfigError(f"scoring.gray_penalty_by_scene.{scene_name} 必须是布尔值")
    _validate_number(cfg, "scoring.background_contrast_scale", minimum=1e-9, exclusive_min=True)
    _validate_number(cfg, "scoring.gray_chroma_threshold", minimum=0)
    _validate_ratio(cfg, "scoring.gray_saturation_threshold")
    _validate_ratio(cfg, "scoring.min_gap")
    _validate_number(cfg, "scoring.gap_reference", minimum=1e-9, exclusive_min=True)
    _validate_number(cfg, "scoring.secondary_max", minimum=0, maximum=8, integer=True)
    _validate_number(cfg, "scoring.merge_deltae", minimum=0)
    _validate_ratio(cfg, "scoring.background_close_confidence_cap")
    _validate_ratio(cfg, "scoring.confidence.high")
    _validate_ratio(cfg, "scoring.confidence.medium")
    _validate_ratio(cfg, "scoring.confidence.max")
    if cfg.get("scoring.confidence.medium") > cfg.get("scoring.confidence.high"):
        raise ConfigError("scoring.confidence.medium 不能大于 high")
    if cfg.get("scoring.confidence.high") > cfg.get("scoring.confidence.max"):
        raise ConfigError("scoring.confidence.high 不能大于 max")
    _validate_ratio(cfg, "scoring.confidence.subject_segmentation_weight")

    # 全局主色
    _validate_number(cfg, "global_tone.max_side", minimum=32, maximum=1024, integer=True)
    _validate_number(cfg, "global_tone.k", minimum=1, maximum=32, integer=True)
    _validate_number(cfg, "global_tone.random_state", minimum=0, integer=True)
    _validate_number(cfg, "global_tone.min_pixels", minimum=1, integer=True)
    _validate_number(cfg, "global_tone.max_pixels", minimum=100, integer=True)
    _validate_ratio(cfg, "global_tone.confidence_cap")
    _validate_ratio(cfg, "global_tone.confidence_base")
    _validate_ratio(cfg, "global_tone.confidence_dominance_weight")
    _validate_ratio(cfg, "global_tone.confidence_non_gray_bonus")
    _validate_ratio(cfg, "global_tone.low_dominance_warn_threshold")

    # 色彩倾向
    _validate_ranges(cfg, "color.warm_ranges")
    _validate_ranges(cfg, "color.cool_ranges")
    _validate_number(cfg, "color.neutral_margin", minimum=0, maximum=180)
    _validate_ratio(cfg, "color.saturation_high")
    _validate_ratio(cfg, "color.saturation_low")
    if cfg.get("color.saturation_low") >= cfg.get("color.saturation_high"):
        raise ConfigError("color.saturation_low 必须小于 saturation_high")
    _validate_ratio(cfg, "color.lightness_high")
    _validate_ratio(cfg, "color.lightness_low")
    if cfg.get("color.lightness_low") >= cfg.get("color.lightness_high"):
        raise ConfigError("color.lightness_low 必须小于 lightness_high")
    families = cfg.get("color.hue_families")
    if not isinstance(families, list) or not families:
        raise ConfigError("color.hue_families 必须是非空列表")
    for family in families:
        if not isinstance(family, dict) or not {"name", "start", "end"} <= set(family):
            raise ConfigError(f"color.hue_families 项格式错误：{family!r}")

    # 输出
    extensions = cfg.get("output.batch_extensions")
    if not isinstance(extensions, list) or not extensions:
        raise ConfigError("output.batch_extensions 必须是非空列表")
    if not all(isinstance(ext, str) and ext.startswith(".") for ext in extensions):
        raise ConfigError("output.batch_extensions 必须以 . 开头的字符串")


def load_config(
    path: str | Path | None = None,
    *,
    overrides: Iterable[str] | None = None,
    validate: bool = True,
) -> Config:
    """按优先级加载配置：显式路径 > 环境变量 > 项目 config/default.yaml。"""
    if path is None:
        env_path = os.environ.get("SUBJECT_COLOR_CONFIG", "").strip()
        if env_path:
            path = env_path
        else:
            path = DEFAULT_CONFIG_PATH
    config_path = Path(path).expanduser().resolve()
    data = _load_raw(config_path)
    # 外部配置只写需要覆盖的键即可：与 default.yaml 深度合并，列表整体替换。
    if config_path != DEFAULT_CONFIG_PATH.resolve() and DEFAULT_CONFIG_PATH.is_file():
        data = _deep_merge(_load_raw(DEFAULT_CONFIG_PATH), data)
    cfg = Config(data, source=config_path)
    if overrides:
        apply_overrides(cfg, overrides)
    if validate:
        validate_config(cfg)
    return cfg
