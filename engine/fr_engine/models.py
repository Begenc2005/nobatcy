"""ONNX Runtime wrappers for the four AI models of the chain (plus liveness)."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np
from . import modelcrypt

log = logging.getLogger(__name__)


# What happened when each model was loaded; shown in Settings -> Engine and by ``fr-engine selftest``.
REPORT: dict[str, list[dict]] = {}


@contextlib.contextmanager
def native_stderr():
    """Capture what native libraries print to stderr (the reason a GPU provider failed to load)."""
    box = {"text": ""}
    tmp = saved = None
    try:
        tmp = tempfile.TemporaryFile()
        try:
            saved = os.dup(2)
        except OSError:
            saved = None
        os.dup2(tmp.fileno(), 2)
    except Exception:  # noqa: BLE001 - diagnostics only
        tmp = None
    try:
        yield box
    finally:
        if tmp is not None:
            try:
                if saved is not None:
                    os.dup2(saved, 2)
                    os.close(saved)
                else:
                    null = os.open(os.devnull, os.O_WRONLY)
                    os.dup2(null, 2)
                    os.close(null)
                tmp.seek(0)
                raw = tmp.read()
                wide = raw.count(b"\x00") > len(raw) // 4  # Windows libraries may write UTF-16
                text = raw.decode("utf-16-le" if wide else "utf-8", errors="replace")
                box["text"] = re.sub(r"\x1b\[[0-9;]*m", "", text).strip()[-700:]
                tmp.close()
            except Exception:  # noqa: BLE001
                pass


def _name(entry) -> str:
    return entry if isinstance(entry, str) else entry[0]


def _probe_input(sess, fixed: dict[int, int]) -> dict[str, np.ndarray]:
    """A deterministic, image-like test input for comparing two builds of the same model."""
    inp = sess.get_inputs()[0]
    shape = [d if isinstance(d, int) else fixed.get(i, 1) for i, d in enumerate(inp.shape)]
    rng = np.random.default_rng(7)
    low = rng.uniform(-1, 1, (shape[1], 14, 14)).astype(np.float32)
    img = np.stack([cv2.resize(c, (shape[3], shape[2]), interpolation=cv2.INTER_CUBIC) for c in low])
    return {inp.name: np.ascontiguousarray(np.broadcast_to(img, shape)).astype(np.float32)}


def _flat(outs: list) -> np.ndarray:
    return np.concatenate([np.asarray(o, np.float64).ravel() for o in outs if np.asarray(o).dtype.kind == "f"])


_KEY: bytes | None = None


def set_key(key: bytes | None) -> None:
    """The key the model files are decrypted with; it comes out of the licence."""
    global _KEY
    _KEY = key


def load_bytes(path: Path) -> bytes:
    """A model file, decrypted in memory. Nothing is ever written back in the clear."""
    if not modelcrypt.is_encrypted(path):
        raise modelcrypt.ModelLocked(f"{path.name} is not an encrypted model file")
    if _KEY is None:
        raise modelcrypt.ModelLocked("the models need a valid licence")
    return modelcrypt.decrypt_file(path, _KEY)


def make_session(path: Path, providers: list, fixed: dict[int, int] | None = None, guard: float = 0.0):
    """Create a session on the strongest provider that loads *and* agrees with the CPU result.

    ``fixed`` gives the size to use for dynamic input dimensions (index -> size); TensorRT builds
    its engine for exactly that shape so it never rebuilds in the middle of live video.
    ``guard`` is the minimum cosine similarity to the CPU output on a test input. A GPU build that
    drifts (for example FP16 overflow) is rejected and the next provider is tried.
    """
    import onnxruntime as ort

    fixed = fixed or {}
    report: list[dict] = []
    REPORT[path.name] = report
    blob = load_bytes(path)
    reference = None
    last: Exception | None = None
    i = 0
    while i < len(providers):
        name = _name(providers[i])
        entry = providers[i]
        if name == "TensorrtExecutionProvider" and not isinstance(entry, str) and entry[1].get("trt_engine_cache_path"):
            # A model loaded from memory has no file name TensorRT could name its engine after:
            # every model gets a cache folder of its own, so engines can never be mixed up.
            own = Path(entry[1]["trt_engine_cache_path"]) / model_tag(path).replace("@", "_")
            own.mkdir(parents=True, exist_ok=True)
            entry = (name, {**entry[1], "trt_engine_cache_path": str(own)})
        so = ort.SessionOptions()
        so.log_severity_level = 3
        if name == "DmlExecutionProvider":  # DirectML needs both of these
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        if name == "TensorrtExecutionProvider" and fixed:
            probe = reference or ort.InferenceSession(blob, _plain_options(ort), providers=["CPUExecutionProvider"])
            reference = probe
            inp = probe.get_inputs()[0]
            if any(not isinstance(d, int) for d in inp.shape):
                dims = "x".join(str(d if isinstance(d, int) else fixed.get(k, 1)) for k, d in enumerate(inp.shape))
                opts = dict(entry[1]) if not isinstance(entry, str) else {}
                for key in ("trt_profile_min_shapes", "trt_profile_opt_shapes", "trt_profile_max_shapes"):
                    opts[key] = f"{inp.name}:{dims}"
                entry = (name, opts)
        try:
            said = io.StringIO()
            with native_stderr() as err, contextlib.redirect_stdout(said):
                lower = [p for p in providers[i + 1:] if _name(p) != name]  # for nodes this provider cannot run
                sess = ort.InferenceSession(blob, so, providers=[entry, *lower])
            err["text"] = (said.getvalue().strip() + " " + err["text"]).strip()[-700:]
        except Exception as exc:  # noqa: BLE001 - try the next provider
            last = exc
            report.append({"provider": name, "ok": False, "detail": str(exc).strip()[-400:]})
            log.warning("%s failed on %s: %s", path.name, name, str(exc).splitlines()[0][:200])
            i += 1
            continue
        actual = sess.get_providers()[0]
        if actual != name:
            # ONNX Runtime fell back by itself: the requested provider could not be created.
            last = RuntimeError(f"{name} could not be created")
            report.append({"provider": name, "ok": False, "detail": err["text"] or "provider could not be created"})
            log.warning("%s: %s is not usable here", path.name, name)
            i += 1
            continue
        if guard > 0 and name != "CPUExecutionProvider":
            try:
                if reference is None:
                    reference = ort.InferenceSession(blob, _plain_options(ort), providers=["CPUExecutionProvider"])
                feed = _probe_input(reference, fixed)
                want = _flat(reference.run(None, feed))
                got = _flat(sess.run(None, feed))
                sim = float(want @ got / (np.linalg.norm(want) * np.linalg.norm(got) + 1e-12))
            except Exception as exc:  # noqa: BLE001 - a provider that cannot run the model is no use
                last = exc
                report.append({"provider": name, "ok": False, "detail": f"test run failed: {str(exc).strip()[-300:]}"})
                log.warning("%s: test run on %s failed: %s", path.name, name, str(exc).splitlines()[0][:200])
                i += 1
                continue
            if not np.isfinite(sim) or sim < guard:
                last = RuntimeError(f"{name} output differs from the CPU result (similarity {sim:.4f})")
                report.append({"provider": name, "ok": False, "detail": f"rejected: similarity to CPU result {sim:.4f} < {guard}"})
                log.warning("%s: %s rejected, similarity to CPU %.4f", path.name, name, sim)
                i += 1
                continue
            report.append({"provider": name, "ok": True, "detail": f"matches CPU result ({sim:.4f})"})
        else:
            report.append({"provider": name, "ok": True, "detail": ""})
        log.info("%s -> %s", path.name, name)
        return sess
    raise RuntimeError(f"cannot load {path.name}: {last}")


def _plain_options(ort):
    so = ort.SessionOptions()
    so.log_severity_level = 3
    return so


def model_tag(path: Path) -> str:
    """Stable identity of a weights file, e.g. ``lvface_b@3f9a1c2e``.

    Embeddings are only ever compared with embeddings carrying the same tag.
    """
    cid = modelcrypt.content_id(path)
    if cid:  # an encrypted file names its content in its header
        return f"{path.stem}@{cid}"
    side = path.with_suffix(path.suffix + ".tag")
    st = path.stat()
    try:
        cached = json.loads(side.read_text())
        if cached["size"] == st.st_size and cached["mtime"] == int(st.st_mtime):
            return cached["tag"]
    except Exception:  # noqa: BLE001
        pass
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    tag = f"{path.stem}@{h.hexdigest()[:8]}"
    try:
        side.write_text(json.dumps({"size": st.st_size, "mtime": int(st.st_mtime), "tag": tag}))
    except OSError:
        pass
    return tag


class PersonDetector:
    """RF-DETR. Returns every person box above ``low`` so the tracker can use weak ones."""

    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)
    PERSON_CLASS = 1  # COCO id inside the 91-way logits

    def __init__(self, path: Path, providers: list):
        self.sess = make_session(path, providers, guard=0.95)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])
        self.lock = threading.Lock()
        self.name = path.stem

    def __call__(self, bgr: np.ndarray, low: float = 0.1) -> tuple[np.ndarray, np.ndarray]:
        h, w = bgr.shape[:2]
        img = cv2.resize(bgr, (self.size, self.size), interpolation=cv2.INTER_LINEAR)
        x = (cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - self.MEAN) / self.STD
        x = np.ascontiguousarray(x.transpose(2, 0, 1)[None])
        with self.lock:
            dets, logits = self.sess.run(None, {self.input_name: x})[:2]
        scores = 1.0 / (1.0 + np.exp(-logits[0, :, self.PERSON_CLASS]))
        keep = scores >= low
        b = dets[0][keep]
        cx, cy, bw, bh = b[:, 0] * w, b[:, 1] * h, b[:, 2] * w, b[:, 3] * h
        boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], 1)
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w - 1)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h - 1)
        boxes, scores = boxes.astype(np.float32), scores[keep].astype(np.float32)
        keep = nms(boxes, scores, 0.7)  # DETR is NMS-free; this only removes rare exact duplicates
        return boxes[keep], scores[keep]


def nms(boxes: np.ndarray, scores: np.ndarray, thr: float) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        xx1, yy1 = np.maximum(x1[i], x1[order[1:]]), np.maximum(y1[i], y1[order[1:]])
        xx2, yy2 = np.minimum(x2[i], x2[order[1:]]), np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= thr]
    return keep


class FaceDetector:
    """SCRFD-10G with 5 landmarks (eyes, nose tip, mouth corners)."""

    STRIDES = (8, 16, 32)
    ANCHORS = 2

    def __init__(self, path: Path, providers: list):
        self.sess = make_session(path, providers, fixed={2: 640, 3: 640}, guard=0.95)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.outputs = [o.name for o in self.sess.get_outputs()]
        # Some exports have a fixed spatial size; honour it.
        self.fixed = int(inp.shape[2]) if isinstance(inp.shape[2], int) else None
        # On a GPU one fixed 640 input is both faster to set up and better for small faces;
        # on the CPU head crops use 320 to save time.
        self.on_gpu = self.sess.get_providers()[0] != "CPUExecutionProvider"
        self.crop_size = 640 if self.on_gpu else 320
        self.lock = threading.Lock()
        self._centers: dict[tuple[int, int, int], np.ndarray] = {}

    def _anchor_centers(self, hh: int, ww: int, stride: int) -> np.ndarray:
        key = (hh, ww, stride)
        if key not in self._centers:
            ys, xs = np.mgrid[:hh, :ww]
            c = (np.stack([xs, ys], -1).astype(np.float32) * stride).reshape(-1, 2)
            self._centers[key] = np.repeat(c, self.ANCHORS, axis=0)
        return self._centers[key]

    def __call__(self, bgr: np.ndarray, conf: float = 0.5, size: int = 640):
        """Return (boxes[N,4], scores[N], kps[N,5,2]) in the coordinates of ``bgr``."""
        size = self.fixed or (640 if self.on_gpu else size)
        h, w = bgr.shape[:2]
        scale = min(size / h, size / w)
        nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
        canvas = np.zeros((size, size, 3), np.uint8)
        canvas[:nh, :nw] = cv2.resize(bgr, (nw, nh))
        x = (cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) - 127.5) / 128.0
        x = np.ascontiguousarray(x.transpose(2, 0, 1)[None])
        with self.lock:
            outs = self.sess.run(self.outputs, {self.input_name: x})
        n = len(self.STRIDES)
        boxes_all, scores_all, kps_all = [], [], []
        for i, stride in enumerate(self.STRIDES):
            sc = outs[i].reshape(-1)
            bb = outs[i + n].reshape(-1, 4) * stride
            kp = outs[i + 2 * n].reshape(-1, 10) * stride
            centers = self._anchor_centers(size // stride, size // stride, stride)
            idx = np.where(sc >= conf)[0]
            if not len(idx):
                continue
            c = centers[idx]
            b = bb[idx]
            boxes_all.append(np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1],
                                       c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], 1))
            scores_all.append(sc[idx])
            kps_all.append((kp[idx].reshape(-1, 5, 2) + c[:, None, :]))
        if not boxes_all:
            return np.zeros((0, 4), np.float32), np.zeros((0,), np.float32), np.zeros((0, 5, 2), np.float32)
        boxes = np.concatenate(boxes_all) / scale
        scores = np.concatenate(scores_all)
        kps = np.concatenate(kps_all) / scale
        keep = nms(boxes, scores, 0.4)
        return boxes[keep].astype(np.float32), scores[keep].astype(np.float32), kps[keep].astype(np.float32)


class Embedder:
    """A face recognition model: aligned 112x112 BGR crop -> unit 512-d vector."""

    def __init__(self, path: Path, providers: list):
        self.sess = make_session(path, providers, fixed={0: 1}, guard=0.98)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.tag = model_tag(path)
        self.key = path.stem  # e.g. lvface_b, adaface_ir101
        self.family = "adaface" if "adaface" in self.key else "lvface"
        # AdaFace was trained on BGR input, LVFace on RGB.
        self.rgb = self.family != "adaface"
        self.lock = threading.Lock()

    def raw(self, crops: list[np.ndarray]) -> np.ndarray:
        x = np.stack(crops).astype(np.float32)
        if self.rgb:
            x = x[..., ::-1]
        x = np.ascontiguousarray((x / 255.0 - 0.5) / 0.5).transpose(0, 3, 1, 2)
        out = []
        with self.lock:
            for i in range(len(x)):  # one face per run keeps the input shape fixed for every provider
                out.append(self.sess.run(None, {self.input_name: np.ascontiguousarray(x[i:i + 1])})[0])
        return np.concatenate(out)

    def embed(self, crops: list[np.ndarray], flip: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """Return (unit vectors[N,512], raw norms[N]). ``flip`` adds the mirrored pass."""
        f = self.raw(crops)
        norms = np.linalg.norm(f, axis=1)
        if flip:
            f = f / (norms[:, None] + 1e-9)
            g = self.raw([c[:, ::-1] for c in crops])
            f = f + g / (np.linalg.norm(g, axis=1, keepdims=True) + 1e-9)
        f = f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-9)
        return f.astype(np.float32), norms.astype(np.float32)


class Liveness:
    """MiniFASNetV2: probability that the face is a real person, not a photo or a screen."""

    SCALE = 2.7

    def __init__(self, path: Path, providers: list):
        self.sess = make_session(path, providers)
        self.input_name = self.sess.get_inputs()[0].name
        self.lock = threading.Lock()

    def __call__(self, bgr: np.ndarray, box: np.ndarray) -> float:
        h, w = bgr.shape[:2]
        bw, bh = box[2] - box[0], box[3] - box[1]
        scale = min((h - 1) / bh, (w - 1) / bw, self.SCALE)
        nw, nh = bw * scale, bh * scale
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        x1, y1 = cx - nw / 2, cy - nh / 2
        x1 = min(max(x1, 0), w - 1 - nw)
        y1 = min(max(y1, 0), h - 1 - nh)
        crop = bgr[int(y1):int(y1 + nh) + 1, int(x1):int(x1 + nw) + 1]
        if crop.size == 0:
            return 0.0
        x = cv2.resize(crop, (80, 80)).astype(np.float32).transpose(2, 0, 1)[None]
        with self.lock:
            logits = self.sess.run(None, {self.input_name: np.ascontiguousarray(x)})[0][0]
        e = np.exp(logits - logits.max())
        return float((e / e.sum())[1])
