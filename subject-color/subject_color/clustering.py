"""Lab 空间 MiniBatchKMeans 聚类，固定随机种子保证可复现。"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
from sklearn.cluster import MiniBatchKMeans
from sklearn.metrics import silhouette_score

from .config import Config

log = logging.getLogger("subject_color.cluster")


@dataclass
class ClusterResult:
    labels: np.ndarray          # (N,) 0..k-1（已重映射为连续标签）
    centers_lab: np.ndarray     # (k,3)
    counts: np.ndarray          # (k,)
    k: int
    inertia: float
    selection_score: float | None = None


def _fit(labels_source: np.ndarray, k: int, cfg: Config, seed: int) -> tuple[np.ndarray, np.ndarray, float]:
    n = labels_source.shape[0]
    batch_size = min(int(cfg.get("clustering.batch_size")), max(32, n))
    model = MiniBatchKMeans(
        n_clusters=k,
        random_state=seed,
        n_init=int(cfg.get("clustering.n_init")),
        batch_size=batch_size,
        max_iter=int(cfg.get("clustering.max_iter")),
        tol=float(cfg.get("clustering.tol")),
    )
    labels = model.fit_predict(labels_source)
    return labels, np.asarray(model.cluster_centers_, dtype=np.float64), float(model.inertia_)


def _compact(labels: np.ndarray, centers: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    present = np.unique(labels)
    if present.size == labels.max() + 1 and np.all(present == np.arange(present.size)):
        counts = np.bincount(labels, minlength=present.size).astype(np.int64)
        return labels.astype(np.int64), centers.astype(np.float64), counts
    remap = {int(old): new for new, old in enumerate(present)}
    new_labels = np.array([remap[int(v)] for v in labels], dtype=np.int64)
    new_centers = centers[present]
    counts = np.bincount(new_labels, minlength=present.size).astype(np.int64)
    return new_labels, new_centers.astype(np.float64), counts


def cluster_lab(
    pixels_lab: np.ndarray,
    cfg: Config,
    *,
    k_override: int | None = None,
    random_state: int | None = None,
) -> ClusterResult:
    pixels = np.asarray(pixels_lab, dtype=np.float64)
    if pixels.ndim != 2 or pixels.shape[1] != 3:
        raise ValueError(f"聚类输入必须是 (N,3) Lab，实际：{pixels.shape}")
    n = int(pixels.shape[0])
    if n == 0:
        raise ValueError("聚类输入为空")
    seed = int(random_state if random_state is not None else cfg.get("clustering.random_state"))
    min_size = int(cfg.get("clustering.min_cluster_size"))

    if k_override is not None:
        requested = int(k_override)
        select_score = None
    elif str(cfg.get("clustering.k_mode")) == "silhouette":
        requested = -1
        select_score = None
    else:
        requested = int(cfg.get("clustering.k") or cfg.get("clustering.k_min"))
        select_score = None

    max_possible = max(1, n // max(1, min_size))
    if requested > 0:
        k = max(1, min(requested, max_possible))
    else:
        k_min = int(cfg.get("clustering.k_min"))
        k_max = int(cfg.get("clustering.k_max"))
        k_max = max(1, min(k_max, max_possible))
        k_min_eff = max(1, min(k_min, k_max))
        best_k = k_min_eff
        best_score = -1.0
        found = False
        sample_limit = int(cfg.get("clustering.auto_silhouette_samples"))
        idx: np.ndarray | None = None
        if n > sample_limit:
            rng = np.random.default_rng(seed)
            idx = rng.choice(n, size=sample_limit, replace=False)
            sample = pixels[idx]
        else:
            sample = pixels
        for candidate_k in range(k_min_eff, k_max + 1):
            labels, centers, _ = _fit(pixels, candidate_k, cfg, seed)
            labels, centers, _ = _compact(labels, centers)
            sample_labels = labels[idx] if idx is not None else labels
            if np.unique(sample_labels).size < 2:
                continue
            try:
                score = float(silhouette_score(sample, sample_labels, random_state=seed))
            except Exception:
                score = -1.0
            if score > best_score:
                best_score = score
                best_k = candidate_k
                found = True
        if not found:
            best_k = max(1, min(k_min_eff, max_possible))
        k = best_k
        select_score = best_score if found else None

    if n < 2 or k <= 1:
        labels = np.zeros(n, dtype=np.int64)
        center = np.mean(pixels, axis=0, keepdims=True)
        return ClusterResult(
            labels=labels,
            centers_lab=center,
            counts=np.array([n], dtype=np.int64),
            k=1,
            inertia=float(np.sum((pixels - center) ** 2)),
            selection_score=select_score,
        )

    labels, centers, inertia = _fit(pixels, k, cfg, seed)
    labels, centers, counts = _compact(labels, centers)
    actual_k = int(centers.shape[0])
    log.info(
        "K-means: 请求 k=%s，实际 k=%d，样本=%d，inertia=%.2f%s",
        requested if requested > 0 else f"auto->{k}",
        actual_k,
        n,
        inertia,
        f"，silhouette={select_score:.4f}" if select_score is not None else "",
    )
    return ClusterResult(
        labels=labels,
        centers_lab=centers,
        counts=counts,
        k=actual_k,
        inertia=float(inertia),
        selection_score=select_score,
    )
