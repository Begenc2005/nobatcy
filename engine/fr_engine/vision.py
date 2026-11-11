"""Step 4 of the chain: alignment to the standard 112x112 crop and the quality gate."""
from __future__ import annotations

import cv2
import numpy as np

# Where the five landmarks sit in the standard 112x112 crop (ArcFace convention).
TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                     [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


def similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Least-squares rotation + uniform scale + translation (Umeyama), 2x3 matrix."""
    src, dst = src.astype(np.float64), dst.astype(np.float64)
    mu_s, mu_d = src.mean(0), dst.mean(0)
    s, d = src - mu_s, dst - mu_d
    cov = d.T @ s / len(src)
    u, sv, vt = np.linalg.svd(cov)
    sign = np.ones(2)
    if np.linalg.det(cov) < 0:
        sign[1] = -1
    r = u @ np.diag(sign) @ vt
    scale = (sv * sign).sum() / (s.var(0).sum() + 1e-12)
    m = np.zeros((2, 3))
    m[:, :2] = scale * r
    m[:, 2] = mu_d - scale * r @ mu_s
    return m.astype(np.float32)


def align(bgr: np.ndarray, kps: np.ndarray) -> np.ndarray:
    m = similarity_transform(kps, TEMPLATE)
    return cv2.warpAffine(bgr, m, (112, 112), flags=cv2.INTER_LINEAR, borderValue=0)


def yaw_score(kps: np.ndarray) -> float:
    """1.0 for a frontal face, falling to 0 as the head turns sideways."""
    le, re, nose = kps[0], kps[1], kps[2]
    eye_dist = float(np.linalg.norm(re - le)) + 1e-6
    offset = abs(float(nose[0] - (le[0] + re[0]) / 2)) / eye_dist  # ~0 frontal, ~0.5+ profile
    # The eye line collapses in a profile view; penalise that as well.
    mouth_y = (kps[3][1] + kps[4][1]) / 2
    face_h = abs(float(mouth_y - (le[1] + re[1]) / 2)) + 1e-6
    ratio = eye_dist / face_h  # ~1.0 frontal, small when turned
    return float(np.clip(1.0 - offset / 0.5, 0, 1) * np.clip((ratio - 0.3) / 0.4, 0, 1))


def quality(aligned: np.ndarray, box: np.ndarray, kps: np.ndarray, det_score: float,
            ada_norm: float | None = None) -> float:
    """Quality in 0..1 from size, sharpness, head pose and detector confidence."""
    side = float(min(box[2] - box[0], box[3] - box[1]))
    size_s = float(np.clip((side - 24.0) / (90.0 - 24.0), 0, 1))
    gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    sharp_s = float(np.clip(cv2.Laplacian(gray, cv2.CV_64F).var() / 120.0, 0, 1))
    pose_s = yaw_score(kps)
    det_s = float(np.clip((det_score - 0.4) / 0.5, 0, 1))
    q = (max(size_s, 1e-3) ** 0.30) * (max(sharp_s, 1e-3) ** 0.25) * \
        (max(pose_s, 1e-3) ** 0.30) * (max(det_s, 1e-3) ** 0.15)
    if ada_norm is not None:
        # AdaFace's feature norm rises with image quality; blend it in as a second opinion.
        q = 0.8 * q + 0.2 * float(np.clip((ada_norm - 12.0) / 14.0, 0, 1))
    return float(np.clip(q, 0, 1))


def head_region(box: np.ndarray, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
    """Upper part of a person box where the head can be, slightly widened."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    head_h = min(h * 0.45, max(w * 1.3, h * 0.25))
    hx1 = int(max(0, x1 - 0.10 * w))
    hx2 = int(min(frame_w, x2 + 0.10 * w))
    hy1 = int(max(0, y1 - 0.06 * h))
    hy2 = int(min(frame_h, y1 + head_h))
    return hx1, hy1, hx2, hy2
