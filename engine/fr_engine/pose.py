"""Body keypoints of one person (RTMPose, 17 COCO points)."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

BUILTIN = Path(__file__).parent / "builtin"
_MEAN = np.array([123.675, 116.28, 103.53], np.float32)
_STD = np.array([58.395, 57.12, 57.375], np.float32)
L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST, L_HIP, R_HIP = 5, 6, 7, 8, 9, 10, 11, 12


def find_model(models_dir: Path | None) -> Path | None:
    for p in ([models_dir / "pose" / "rtmpose.onnx"] if models_dir else []) + [BUILTIN / "rtmpose_s.onnx"]:
        if p.exists():
            return p
    return None


class PoseEstimator:
    W, H = 192, 256

    def __init__(self, path: Path):
        so = ort.SessionOptions()
        so.log_severity_level = 3
        so.intra_op_num_threads = 2
        # A small model run for a few people a few times per second: the CPU is enough and always works.
        self.sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
        self.name = self.sess.get_inputs()[0].name

    def __call__(self, frame: np.ndarray, box) -> tuple[np.ndarray, np.ndarray]:
        """Keypoints [17, 2] in frame pixels and their confidences [17]."""
        x1, y1, x2, y2 = (float(v) for v in box[:4])
        cx, cy, w, h = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) * 1.25, (y2 - y1) * 1.25
        if w > h * self.W / self.H:
            h = w * self.H / self.W
        else:
            w = h * self.W / self.H
        src = np.array([[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx - w / 2, cy + h / 2]], np.float32)
        dst = np.array([[0, 0], [self.W, 0], [0, self.H]], np.float32)
        crop = cv2.warpAffine(frame, cv2.getAffineTransform(src, dst), (self.W, self.H), flags=cv2.INTER_LINEAR)
        x = ((crop[:, :, ::-1].astype(np.float32) - _MEAN) / _STD).transpose(2, 0, 1)[None]
        sx, sy = self.sess.run(None, {self.name: np.ascontiguousarray(x)})
        sx, sy = sx[0], sy[0]
        px, py = sx.argmax(1) / 2.0, sy.argmax(1) / 2.0
        score = np.minimum(sx.max(1), sy.max(1))
        pts = np.stack([px * (w / self.W) + cx - w / 2, py * (h / self.H) + cy - h / 2], 1).astype(np.float32)
        return pts, score.astype(np.float32)
