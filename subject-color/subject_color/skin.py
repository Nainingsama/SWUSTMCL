"""肤色检测（YCrCb + HSV）与可选 Haar 人脸检测。

肤色只作为人像场景的“证据”和分割先验，不会被无条件当作主体。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .colors import rgb_to_hsv
from .config import Config


def _raw_skin_mask(rgb: np.ndarray, cfg: Config) -> np.ndarray:
    """不做形态学的逐像素肤色布尔 mask。"""
    arr = np.asarray(rgb, dtype=np.uint8)
    if arr.ndim == 2:
        arr = arr[:, :, None]
    if arr.ndim == 3 and arr.shape[-1] == 3:
        ycrcb = cv2.cvtColor(arr, cv2.COLOR_RGB2YCrCb)
        Y, Cr, Cb = ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]
    else:
        raise ValueError(f"肤色检测需要 RGB 图像，实际形状：{arr.shape}")

    hsv = rgb_to_hsv(arr.reshape(-1, 3) if arr.ndim == 3 and arr.shape[0] == 1 else arr)
    h = hsv[..., 0]
    s = hsv[..., 1]
    v = hsv[..., 2] * 255.0

    prefix = "scene.portrait.skin."
    ycrcb_mask = (
        (Cr >= float(cfg.get(prefix + "ycrcb_cr_min")))
        & (Cr <= float(cfg.get(prefix + "ycrcb_cr_max")))
        & (Cb >= float(cfg.get(prefix + "ycrcb_cb_min")))
        & (Cb <= float(cfg.get(prefix + "ycrcb_cb_max")))
        & (v >= float(cfg.get(prefix + "min_value")))
    )
    hsv_mask = (
        (((h <= float(cfg.get(prefix + "hsv_h_max"))) | (h >= float(cfg.get(prefix + "hsv_h_wrap_min")))))
        & (s >= float(cfg.get(prefix + "hsv_s_min")))
        & (s <= float(cfg.get(prefix + "hsv_s_max")))
        & (v >= float(cfg.get(prefix + "min_value")))
    )
    return (ycrcb_mask & hsv_mask).astype(bool)


def skin_mask(rgb: np.ndarray, cfg: Config) -> np.ndarray:
    mask = _raw_skin_mask(rgb, cfg).astype(np.uint8) * 255
    open_k = int(cfg.get("scene.portrait.skin.open_kernel"))
    close_k = int(cfg.get("scene.portrait.skin.close_kernel"))
    if open_k > 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (open_k, open_k))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    if close_k > 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close_k, close_k))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return (mask > 0).astype(np.uint8) * 255


def skin_mask_at_points(rgb_points: np.ndarray, cfg: Config) -> np.ndarray:
    """供像素过滤使用：点数组 (N,3)，返回 (N,) bool。"""
    points = np.asarray(rgb_points, dtype=np.uint8).reshape(1, -1, 3)
    return _raw_skin_mask(points, cfg).reshape(-1)


@dataclass
class ComponentStats:
    area: int
    area_ratio: float
    bbox: tuple[int, int, int, int]  # x, y, w, h
    centroid: tuple[float, float]    # 归一化 (cx, cy)
    aspect: float
    compactness: float


def largest_component_stats(mask: np.ndarray) -> ComponentStats | None:
    binary = (mask > 0).astype(np.uint8)
    if binary.sum() == 0:
        return None
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if count <= 1:
        return None
    idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h, area = (
        int(stats[idx, cv2.CC_STAT_LEFT]),
        int(stats[idx, cv2.CC_STAT_TOP]),
        int(stats[idx, cv2.CC_STAT_WIDTH]),
        int(stats[idx, cv2.CC_STAT_HEIGHT]),
        int(stats[idx, cv2.CC_STAT_AREA]),
    )
    height, width = binary.shape[:2]
    aspect = max(w, h) / max(1, min(w, h))
    compactness = area / max(1, w * h)
    cx, cy = centroids[idx]
    return ComponentStats(
        area=area,
        area_ratio=area / float(max(1, height * width)),
        bbox=(x, y, w, h),
        centroid=(float(cx) / max(1, width), float(cy) / max(1, height)),
        aspect=float(aspect),
        compactness=float(compactness),
    )


def _haar_faces(rgb: np.ndarray, cfg: Config) -> list[tuple[int, int, int, int]]:
    configured = str(cfg.get("scene.portrait.haar_cascade") or "").strip()
    if configured:
        cascade_path = Path(configured).expanduser()
    else:
        try:
            cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        except Exception:
            return []
    if not cascade_path.is_file():
        return []
    try:
        cascade = cv2.CascadeClassifier(str(cascade_path))
        if cascade.empty():
            return []
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        height, width = gray.shape
        min_size = max(
            16,
            int(round(min(height, width) * float(cfg.get("scene.portrait.haar_min_size_ratio")))),
        )
        faces = cascade.detectMultiScale(
            gray,
            scaleFactor=float(cfg.get("scene.portrait.haar_scale_factor")),
            minNeighbors=int(cfg.get("scene.portrait.haar_min_neighbors")),
            minSize=(min_size, min_size),
        )
        return [tuple(int(v) for v in face) for face in faces]
    except Exception:
        return []


def _mediapipe_faces(rgb: np.ndarray, cfg: Config) -> list[tuple[int, int, int, int]]:
    try:
        import mediapipe as mp
    except Exception:
        return []
    try:
        height, width = rgb.shape[:2]
        with mp.solutions.face_detection.FaceDetection(
            model_selection=int(cfg.get("scene.portrait.mediapipe_model_selection")),
            min_detection_confidence=float(
                cfg.get("scene.portrait.mediapipe_min_detection_confidence")
            ),
        ) as detector:
            result = detector.process(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        boxes: list[tuple[int, int, int, int]] = []
        for detection in getattr(result, "detections", None) or []:
            bbox = detection.location_data.relative_bounding_box
            x = max(0, int(round(bbox.xmin * width)))
            y = max(0, int(round(bbox.ymin * height)))
            w = max(1, min(width - x, int(round(bbox.width * width))))
            h = max(1, min(height - y, int(round(bbox.height * height))))
            if w > 1 and h > 1:
                boxes.append((x, y, w, h))
        return sorted(boxes, key=lambda box: box[2] * box[3], reverse=True)
    except Exception:
        return []


def detect_faces(rgb: np.ndarray, cfg: Config) -> list[tuple[int, int, int, int]]:
    """人脸检测：优先 Haar；没有结果且启用时尝试 MediaPipe。

    级联文件/可选依赖缺失都返回空列表，由肤色启发式或通用分割接管。
    """
    faces = _haar_faces(rgb, cfg)
    if not faces and cfg.get("scene.portrait.use_mediapipe"):
        faces = _mediapipe_faces(rgb, cfg)
    return faces
