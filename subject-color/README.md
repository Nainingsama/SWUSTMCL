# 照片主体色 / 整图主色调分析

一个完整、可运行、可配置的 Python 取色程序。输入照片，输出：

1. **主体色**：视觉主体物体的代表色；
2. **辅助色**：2～3 个主体区域辅助色；
3. **整图主色调**：全图占比最大的颜色倾向；
4. **色彩属性**：色相族、冷暖、饱和度、明度；
5. **置信度**：主体色是否明确；
6. 每个颜色都带 `HEX / RGB / HSV / 面积占比 / 得分 / 角色`。

它同时解决启动器壁纸取色的一个典型问题：**整图平均/最大占比取色会被大面积背景带偏**。
白底商品会取到白色、蓝墙人像会取到蓝色；本程序先用场景路由和主体分割把背景压掉，再在 Lab 空间聚类打分。项目内还提供了同思路的运行时 JS 版本（见 [与启动器的集成](#与启动器的集成)）。

---

## 目录

- [功能与验收点](#功能与验收点)
- [项目结构](#项目结构)
- [安装](#安装)
- [快速开始](#快速开始)
- [输出格式](#输出格式)
- [配置说明](#配置说明)
- [算法流水线](#算法流水线)
- [场景路由与降级](#场景路由与降级)
- [测试](#测试)
- [异常处理](#异常处理)
- [与启动器的集成](#与启动器的集成)
- [可选依赖](#可选依赖)
- [性能与限制](#性能与限制)

---

## 功能与验收点

| 验收点 | 实现 |
| --- | --- |
| 白底商品主体色来自商品而非背景 | 纯色底检测 + 背景 ΔE 阈值 + mask 外背景过滤 |
| 人像主体色来自衣服/显著区域 | 肤色/人脸证据 + 躯干先验 + GrabCut + 背景抑制 |
| 无明确主体风景降级并告警 | 显著性路由 → `scene=global`，输出整图主色调 + warning |
| 颜色包含 HEX/RGB/HSV/占比 | 每个颜色对象都包含 `hex/rgb/hsv/ratio/score/role` |
| 置信度反映主体是否明确 | Top1/Top2 得分差 × 分割置信度，并给出 high/medium/low |
| CLI 可直接运行 | `python -m subject_color IMAGE` |
| 关键参数可调 | `config/default.yaml` 全量配置，支持 `--set key=value` |
| 测试覆盖降级路径 | 47 个 `unittest`，覆盖四类场景与全黑/全白/透明/灰度/损坏图 |

---

## 项目结构

```text
subject-color/
├── config/
│   └── default.yaml          # 所有阈值、权重、K 值、采样上限、缩放尺寸
├── subject_color/
│   ├── __init__.py           # analyze_file / analyze_image 公共 API
│   ├── __main__.py           # python -m subject_color
│   ├── cli.py                # 单图 / 批量目录 CLI
│   ├── config.py             # 配置加载、深度合并、--set 覆盖、校验
│   ├── errors.py             # 领域异常
│   ├── logging_utils.py      # stderr / 文件日志
│   ├── image_io.py           # EXIF、ICC→sRGB、alpha、灰度/损坏图
│   ├── preprocess.py         # 长边缩放、可选降噪、低信息图诊断
│   ├── background.py         # 边框背景 / mask 外背景估计
│   ├── scene_router.py       # 商品 / 人像 / 通用 / 无主体 路由
│   ├── skin.py               # YCrCb+HSV 肤色、Haar/MediaPipe 人脸（可选）
│   ├── saliency.py           # 谱残差 + 中心先验
│   ├── segmentation.py       # 纯色底阈值 / 人像 GrabCut / 通用显著性
│   ├── mask_ops.py           # 二值化、开闭运算、连通域、填洞、腐蚀、面积校验
│   ├── sampling.py           # 网格/随机采样，保留坐标
│   ├── pixel_filter.py       # 明度/自适应饱和度/背景 ΔE/肤色过滤 + 渐进回退
│   ├── clustering.py         # Lab MiniBatchKMeans，固定随机种子
│   ├── scoring.py            # 簇特征、加权打分、Top1/Top2、置信度
│   ├── global_tone.py        # 整图独立聚类主色调
│   ├── tendency.py           # 色相族 / 冷暖 / 饱和度 / 明度
│   ├── pipeline.py           # 主流程与 JSON 组装
│   └── output.py             # numpy 安全 JSON
├── tests/
│   ├── synthetic.py          # 可复现的白底商品/人像/通用/风景合成图
│   ├── test_colors.py        # ΔE2000 标准参考对、Lab/HSV/HEX
│   ├── test_config.py        # 配置覆盖与非法配置
│   ├── test_io.py            # EXIF、灰度、透明、过小图
│   ├── test_mask_ops.py      # 形态学/连通域/填洞/面积失败
│   ├── test_pipeline_scenes.py
│   ├── test_degradation.py   # 全黑/全白/透明/灰度/损坏
│   └── test_cli.py           # 单图、批量、错误码、out-dir
├── requirements.txt
├── requirements-optional.txt
└── README.md
```

运行时 JS 版本在启动器主进程：

```text
SMCL/main/core/palette.js     # 前景优先加权 K-means，无 Electron 依赖，可单测
SMCL/main/core/wallpaper.js   # 缩到 96×96 后调用 palette.analyzeBGRA()
SMCL/test/palette.test.js     # 商品/人像/灰度/风景/透明/复现性测试
```

---

## 安装

要求 Python 3.10+。

```bash
cd subject-color
python -m venv .venv
# Windows PowerShell / Git Bash
source .venv/Scripts/activate
pip install -r requirements.txt
```

核心依赖：`numpy`、`opencv-python-headless`、`Pillow`、`scikit-learn`、`PyYAML`。

不需要 `pytest`，测试使用标准库 `unittest`。

---

## 快速开始

### 单图，打印 JSON

```bash
python -m subject_color photo.jpg --pretty
```

日志走 stderr，stdout 只输出 JSON，方便管道：

```bash
python -m subject_color photo.jpg --compact > result.json
```

### 单图，写文件 + 调试图

```bash
python -m subject_color photo.jpg --out result.json --debug-dir debug/
```

`debug/` 会生成：

- `photo.mask.png`：最终主体 mask；
- `photo.overlay.png`：主体轮廓叠加；
- `photo.samples.png`：实际参与聚类的采样点；
- `photo.saliency.png`：显著性图（仅人像/通用等使用显著性的场景生成）。

### 批量目录

```bash
python -m subject_color --batch ./photos --recursive --out results.json
```

每张图一个 JSON：

```bash
python -m subject_color --batch ./photos --out-dir out/
```

`out/` 内含每张图的 JSON 和 `_summary.json`。单张失败不会中断整个批次（除非 `--fail-fast`）。

### 临时覆盖配置

```bash
python -m subject_color photo.jpg \
  --set preprocess.denoise=false \
  --set clustering.k=7 \
  --set filters.background.deltae_threshold=12
```

### 程序内调用

```python
from subject_color import analyze_file, analyze_image, load_config

cfg = load_config("config/default.yaml")
result = analyze_file("photo.jpg", cfg=cfg)

# 也可以直接传 numpy RGB（uint8 或 0-1 float）
result = analyze_image(rgb_array, cfg=cfg, image_name="in-memory.png")

print(result["primary"]["hex"], result["main_tone"]["hex"], result["confidence"])
```

---

## 输出格式

顶层字段：

```json
{
  "schema_version": "1.0",
  "image": {
    "path": "D:\\photos\\product.png",
    "width": 640,
    "height": 640,
    "working_width": 640,
    "working_height": 640,
    "scale": 1.0,
    "grayscale": false,
    "has_alpha": false
  },
  "scene": "product",
  "scene_detail": {
    "detected": "product",
    "final": "product",
    "confidence": 0.93,
    "reasons": ["solid_border_background", "white_like_background"],
    "downgraded": false,
    "downgrade_reason": null,
    "segmentation_method": "solid_background_threshold",
    "segmentation_confidence": 0.99,
    "mask_metrics": { "area_ratio": 0.18, "failure_reason": null }
  },
  "primary": {
    "hex": "#BE1E28",
    "rgb": [190, 30, 40],
    "hsv": [356.3, 0.8421, 0.7451],
    "ratio": 0.7529,
    "score": 0.8455,
    "role": "primary",
    "lab": [40.8, 62.1, 43.0],
    "mean_saturation": 0.84,
    "saliency": null,
    "center_distance": 0.12,
    "delta_e_background": 86.4,
    "grayish": false,
    "pixel_count": 7822
  },
  "secondary": [
    {
      "hex": "#D2323C",
      "rgb": [210, 50, 60],
      "hsv": [356.3, 0.7619, 0.8235],
      "ratio": 0.2243,
      "score": 0.6365,
      "role": "secondary"
    }
  ],
  "main_tone": {
    "hex": "#F6F6F6",
    "rgb": [246, 246, 246],
    "hsv": [0.0, 0.0, 0.9647],
    "ratio": 0.5923,
    "score": 0.5923,
    "role": "main_tone",
    "grayish": true
  },
  "color_tendency": {
    "basis": "primary",
    "hex": "#BE1E28",
    "hue_family": "红色系",
    "hue_degrees": 356.3,
    "temperature": "暖",
    "saturation_level": "高",
    "lightness_level": "中",
    "description": "暖色 · 高饱和 · 中明度（红色系）",
    "hsv": [356.3, 0.8421, 0.7451],
    "lab": [40.8, 62.1, 43.0],
    "grayish": false
  },
  "confidence": 0.95,
  "confidence_detail": {
    "mode": "subject",
    "level": "high",
    "gap": 0.209,
    "gap_confidence": 1.0,
    "segmentation_confidence": 0.99,
    "segmentation_factor": 0.995,
    "subject_color_clear": true,
    "scene": "product",
    "cluster_count": 2
  },
  "warnings": [],
  "diagnostics": {
    "timing_ms": { "scene_route_ms": 12.1, "segmentation_ms": 44.2, "total_ms": 180.5 },
    "scene_routing": {},
    "segmentation": {},
    "mask": {},
    "sampling": { "method": "grid", "count": 10384, "mask_pixels": 10452 },
    "filters": {},
    "clusters": [],
    "global_tone": {}
  }
}
```

约定：

- `hsv` 为 `[H, S, V]`，H ∈ `[0, 360)`，S/V ∈ `[0, 1]`；
- `ratio`：主体色/辅助色是**过滤后主体采样像素中的占比**；`main_tone` 是**整图有效采样像素中的占比**；
- `score`：加权得分（0～1）；`main_tone` 的 score 等于其占比；
- `role`：`primary / secondary / main_tone`；
- `confidence` 为 0～1 数值，`confidence_detail.level` 为 `high/medium/low`；
- `warnings` 为稳定 ASCII 前缀 + 中文说明，便于程序匹配。

### 降级输出

当场景无主体或 mask 失败时：

```json
{
  "scene": "global",
  "scene_detail": {
    "detected": "landscape",
    "final": "global",
    "downgraded": true,
    "downgrade_reason": "scene_router_no_subject"
  },
  "primary": { "...": "整图主色", "role": "primary" },
  "main_tone": { "...": "整图主色", "role": "main_tone" },
  "confidence": 0.31,
  "confidence_detail": { "subject_color_clear": false },
  "warnings": [
    "no_clear_subject: 场景判定无明确主体，降级为整图主色调分析",
    "segmentation_downgraded: scene_router_no_subject",
    "primary_fell_back_to_main_tone: 主体色不可用，primary 使用整图主色"
  ]
}
```

---

## 配置说明

主配置：[`config/default.yaml`](config/default.yaml)。程序启动时会做类型/范围校验，非法配置直接报 `ConfigError`，不会静默使用硬编码值。

| 区段 | 关键项 | 作用 |
| --- | --- | --- |
| `preprocess` | `max_side`、`denoise*`、`min_opaque_ratio` | 长边缩放、降噪、透明图下限 |
| `scene` | `border_*`、`solid_*`、`uniform_deltae` | 纯色底/白底判断 |
| `scene.portrait` | 肤色范围、人脸位置、`confidence` | 人像路由 |
| `scene.generic` | `saliency_concentration_min`、`center_contrast_min` | 通用/风景区分 |
| `scene.transparent` | 边框透明比例、alpha 面积 | 透明 PNG 直接用 alpha 当 mask |
| `segmentation.solid` | 背景 ΔE76、候选面积、形态学核 | 商品图分割 |
| `segmentation.portrait` | GrabCut 迭代、肤色/躯干先验 | 人像分割 |
| `segmentation.generic` | 显著性分位、GrabCut 预验 | 通用主体分割 |
| `segmentation.confidence` | 四项权重、面积上下限、border leak | 分割置信度 |
| `segmentation.optional` | `enabled`、`backend`、`rembg_model` | 可选 rembg 后端 |
| `mask` | 开闭核、连通域比例、填洞、腐蚀、面积上下限 | Mask 后处理 |
| `sampling` | `method`、`max_pixels`、`random_seed` | 采样方式与上限（默认 4 万） |
| `filters` | 明度、自适应饱和度、背景 ΔE、肤色开关、回退 | 像素过滤 |
| `clustering` | `k`、`k_mode`、`k_min/k_max`、`random_state` | Lab 聚类与复现性 |
| `scoring` | 五项权重、灰白惩罚场景开关、gap 阈值 | 主体色打分 |
| `global_tone` | 缩放、K、采样上限、conf cap | 整图主色调 |
| `color` | 冷暖区间、饱和/明度分级、色相族 | 色彩属性描述 |
| `output` | 批量扩展名、pretty、debug dir | 输出 |

几个常用调节：

```yaml
# 背景抑制更强（商品图背景有渐变时可调大）
filters:
  background:
    deltae_threshold: 12.0

# 主体更碎时降低最小面积，或让连通域保留更多
mask:
  min_area_ratio: 0.04
  keep_component_ratio: 0.10

# 商品图本身是灰白色：关闭低饱和过滤
filters:
  saturation:
    mode: off

# 人像希望剔除肤色，只保留衣服
filters:
  skin:
    enabled: true

# 开启可选 rembg（需安装依赖）
segmentation:
  optional:
    enabled: true
    backend: rembg
    rembg_model: u2net

# 自动选 K（5～8，silhouette）
clustering:
  k_mode: silhouette
```

> 注意：`--config` 指定的外部配置会与 `config/default.yaml` 深度合并，只写要覆盖的键即可；列表整体替换。`--set` 只能覆盖已存在的键，拼错会报错。

---

## 算法流水线

严格按以下顺序执行：

1. **读取/预处理**：EXIF 方向、ICC→sRGB、长边缩放到 512～768（`min_side=512`、`max_side=768`；小图放大、大图缩小）、可选轻度降噪；透明 PNG 保留 alpha。
2. **场景路由**：
   - 透明背景（边框几乎全透明）→ 直接用 alpha 当主体 mask；
   - 人像：Haar/MediaPipe 人脸或“肤色连通域位于上半部、紧凑、居中”；
   - 纯色底/白底：边框均匀度、四角方差；
   - 通用/无主体：谱残差显著性的集中度 + 中心/边缘对比。
3. **主体分割**：
   - 商品：与边框中位背景的 Lab ΔE76 阈值 + 连通域；
   - 人像：肤色/人脸/躯干椭圆先验 + GrabCut；
   - 通用：显著性阈值 + GrabCut；
   - 风景：不猜主体，直接降级。
4. **Mask 后处理**：开运算、闭运算、保留最大/按比例连通域、只填小洞、腐蚀 2～3px、与 alpha 相交、面积 5%～85% 校验。
5. **采样**：网格（默认）或随机，上限 `max_pixels`（默认 40000），保留 `(y,x)` 坐标。
6. **颜色空间与过滤**：Lab 聚类、HSV 过滤；过暗/过亮；自适应低饱和；mask 外中位背景 ΔE2000；可选肤色；过滤过狠时按配置渐进回退。
7. **聚类**：Lab 空间 MiniBatchKMeans，固定 `random_state`，K 默认 6，可固定或 silhouette 自动选择 5～8。
8. **簇特征**：占比、平均 Lab→sRGB、平均饱和度、显著性均值、质心到画面中心距离、与背景 ΔE2000、是否灰白。
9. **打分排序**：面积、显著性、居中、背景差异加权；灰白惩罚按场景开关；无显著性图时把显著性权重并入面积。Top1 主体色，Top2～Top3 辅助色。
10. **整图主色**：独立对全图采样聚类，取占比最大的簇，不经过主体 mask。
11. **置信度**：Top1 与 Top2 得分差 / `gap_reference`，再乘分割置信度因子；差值过小输出 `ambiguous_subject_color`。
12. **输出/日志/调试图**：JSON + 每个簇的得分日志。

### 显著性

使用谱残差（Spectral Residual）在缩略灰度图上计算，再与中心先验融合。无 OpenCV contrib 也能运行。若通用场景判定“无主体”，直接降级，不强行猜。

### 背景过滤

两处背景估计：

1. **边框背景**：用于场景路由和纯色底分割；
2. **mask 外中位色**：用于像素过滤与簇的 `delta_e_background`。

如果 mask 外几乎没有像素（透明抠图、主体占满画面），背景过滤自动禁用并记录 warning，而不是拿主体自身当背景。

---

## 场景路由与降级

| 路由结果 | 触发条件（可配置） | 分割策略 |
| --- | --- | --- |
| `transparent`→`generic` | 图片有 alpha、边框不透明比例低、alpha 面积 2%～90% | 直接 alpha mask |
| `portrait` | 人脸检测命中，或肤色连通域满足面积/位置/紧凑度 | 肤色+躯干先验 + GrabCut |
| `product` | 边框均匀、四角方差小 | 背景 ΔE 阈值 + 连通域 |
| `generic` | 显著性集中度和中心对比达到阈值 | 显著性 + GrabCut |
| `landscape` | 显著性分散且中心不突出 | 不分割，直接 global |

降级路径：

- 路由 `landscape` / `expect_subject=false`；
- 分割置信度 < `segmentation.fallback_to_global_if_confidence_below`；
- mask 为空 / 面积 < 5% / > 85%；
- 过滤 + 聚类后没有可用簇；
- 全黑 / 全白低信息图。

降级后：

- `scene=global`；
- `primary` 使用整图主色，`main_tone` 同样是整图主色；
- `confidence_detail.subject_color_clear=false`；
- `warnings` 包含 `segmentation_downgraded: ...` 和 `primary_fell_back_to_main_tone`。

---

## 测试

```bash
cd subject-color
python -m unittest discover -s tests -t . -v
```

当前 47 个测试，覆盖：

- CIEDE2000 标准参考对（Sharma 数据）；
- Lab/HSV/HEX 转换；
- 白底商品：主体色红、整图主色白；
- 人像：主体色橙（衣服）、不被蓝墙带偏；
- 通用物体：杂乱背景中取到蓝色物体；
- 风景：降级 `global` + warning + 主色调；
- K-means 复现性；
- 全黑、全白、灰度、透明 PNG、完全透明、损坏图、过小图；
- mask 形态学/连通域/填洞/面积失败；
- CLI 单图、输出文件、批量、部分失败、递归 + out-dir、错误码。

`tests/synthetic.py` 中的合成图是**构图测试**，不是按颜色特判：商品图检查背景阈值，人像检查肤色/人脸证据，风景检查显著性分散。

### 启动器运行时测试

```bash
cd SMCL
npm test
```

或只跑取色：

```bash
ELECTRON_RUN_AS_NODE=1 ./node_modules/electron/dist/electron.exe test/palette.test.js
```

（Windows 下若 `node` 不在 PATH，可用 Electron 自带 Node，如上。）

---

## 异常处理

| 情况 | 行为 |
| --- | --- |
| 文件不存在 / 损坏 / 非图片 | `ImageLoadError`，CLI 返回 1，输出结构化错误 JSON |
| 图片过小 | `ImageLoadError`（默认最小 16px） |
| 完全透明 | `ImageLoadError` |
| 部分透明 | 保留 alpha，透明像素不参与分析；边框透明时 alpha 当主体 mask |
| 灰度图 | 正常分析，warning `grayscale_image`；饱和度过滤自动关闭 |
| 全黑 / 全白 | 低信息降级 `global`，warning `all_black_image` / `all_white_image` |
| mask 为空 / 太小 / 太大 | 降级 `global`，warning 记录具体面积 |
| 过滤后像素过少 | 按配置依次关闭背景/饱和/明度过滤，最后使用全部采样，并 warning |
| 背景不可估计 | 关闭背景过滤，warning，不把主体当背景 |
| K 大于样本可支持数 | 自动降低 K / 退化为单簇，日志记录 |
| 配置文件非法 | `ConfigError`，CLI 返回 2，不启动分析 |
| 批量中单张失败 | 记录到 `errors`，继续处理（除非 `--fail-fast`） |

日志会记录：场景判断、mask 面积、降级原因、采样数、过滤保留率、每个簇的 `hex/ratio/score/gray/dE_bg`、最终选择与置信度。

---

## 与启动器的集成

启动器原来的 `main/core/wallpaper.js` 把整张壁纸缩到 48×48，过滤近黑/近白/灰后做“饱和度加权色相圆周平均”。只要背景面积大，结果就必然是背景色——白底商品取白、蓝墙人像取蓝，这就是“跟随壁纸取色”偏色的根因。

现已接入同思路的运行时版本：

- `main/core/palette.js`
  - 边框背景中位色；
  - 与背景的 Lab 色差 + 居中程度 + 饱和度构造前景权重；
  - 纯色底直接压掉与背景接近的像素；
  - Lab 加权 K-means（固定种子 20240601）；
  - 按面积/前景显著性/居中/背景差打分；
  - 主体色不可用时回退整图主色；
  - 纯灰图返回 `sampled=false`，上层继续回落校徽蓝。
- `main/core/wallpaper.js`
  - 缩到 96×96（比 48×48 更能保住小主体）；
  - `sample()` 调用 `palette.analyzeBGRA()`；
  - `theme()` 的色相/饱和度来自前景优先取色；
  - 返回值新增 `scene / confidence / primary / main_tone / theme_source / fallback_used`，旧字段 `sampled/hue/sat/lum/dark/light` 保持不变，渲染层无需改动。
- `test/palette.test.js`
  - 白底红色商品 → 红，不是白；
  - 蓝墙橙色衣服人像 → 橙，不是蓝；
  - 灰度图 → `sampled=false`；
  - 风景 → 不崩溃，使用主色；
  - 透明 PNG → alpha 主体；
  - 相同输入结果可复现。

截图里的“跟随壁纸取色”现在会优先取主体色；没有明确主体时使用整图主色；纯灰图仍自动回落校徽蓝。设置页文案也同步改为“从壁纸提取主体色……”。

Python 版本适合离线批量分析、调参、生成报告；JS 版本适合启动器运行时即时取色。两者参数独立（Python 全量 YAML，JS 使用 `palette.js` 顶部默认值与 `analyzeBGRA` 的 `overrides`），但打分结构一致。

---

## 可选依赖

```bash
pip install -r requirements-optional.txt
```

- `rembg`：启用 `segmentation.optional.enabled=true` 后，人像/通用场景优先用 rembg 分割；未安装或面积异常自动回退启发式。首次运行可能联网下载模型。
- `mediapipe`：启用 `scene.portrait.use_mediapipe=true` 且 Haar 没检出人脸时，用 MediaPipe Face Detection 补充。
- OpenCV contrib / SAM 不是必需：程序自带谱残差显著性，不依赖 `cv2.saliency`；GrabCut 来自主包。

不安装任何可选依赖，默认功能完整可用。

---

## 性能与限制

- 默认长边 768、最大 4 万采样点；单张 480～768px 图片通常 0.2～2 秒（含 GrabCut）。
- `preprocess.denoise=true` 会明显变慢；批量时可 `--set preprocess.denoise=false`。
- 没有深度学习分割时，人像/通用分割依赖肤色、显著性和 GrabCut，复杂遮挡、极小主体、主体与背景同色时可能降级或置信度偏低；此时看 `warnings` 和 `diagnostics`，并考虑开启 rembg。
- 整图主色调按“占比最大”定义，白底商品图的主色就是白色，这是预期行为，不要把它当成主体色。
- `ratio` 是采样占比，不是物理面积；同一张图改变 `sampling.max_pixels` 会有小幅波动，但排序与 HEX 通常稳定。
- 极端宽高比、主体贴边、半透明羽化边缘会影响腐蚀后的面积；可调整 `mask.erode_pixels` / `mask.min_area_ratio`。
- 所有阈值都在 YAML 中；如果换数据集，建议先用 `--debug-dir` 看 mask，再调场景/分割阈值。
