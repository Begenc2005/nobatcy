"""Reading the machine-readable zone from a picture of a passport or ID card.

Any camera or scanner will do: a text detector finds the lines, a recogniser reads them,
and ``mrz.parse_ocr`` repairs and verifies the result with the check digits. This is the
path for full-page readers and scanners that deliver a picture rather than text.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from . import mrz

log = logging.getLogger(__name__)
BUILTIN = Path(__file__).parent / "builtin"
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)
MRZ_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<"
LINE_H, LINE_W = 32, 512
MIN_CHAR_PX = 12.0  # below this many pixels per character the letters of a name are easily confused


def _order(box: np.ndarray) -> np.ndarray:
    """Corners as top-left, top-right, bottom-right, bottom-left."""
    s = box[np.argsort(box[:, 0])]
    left, right = s[:2][np.argsort(s[:2, 1])], s[2:][np.argsort(s[2:, 1])]
    return np.array([left[0], right[0], right[1], left[1]], np.float32)


class MrzReader:
    def __init__(self, models_dir: Path | None = None):
        def find(name: str) -> Path:
            own = (models_dir / "ocr" / name) if models_dir else None
            return own if own and own.exists() else BUILTIN / name

        so = ort.SessionOptions()
        so.log_severity_level = 3
        so.intra_op_num_threads = 2
        cpu = ["CPUExecutionProvider"]  # one document at a time: the GPU stays free for the cameras
        self.det = ort.InferenceSession(str(find("text_det.onnx")), so, providers=cpu)
        self.rec = ort.InferenceSession(str(find("text_rec.onnx")), so, providers=cpu)
        chars = self.rec.get_modelmeta().custom_metadata_map.get("character", "")
        self.chars = [""] + chars.split("\n") + [" "]
        # The general recogniser finds the zone; this small one, trained on the MRZ typeface only
        # (37 characters), reads it. It does not take a filler "<" for a K or a C.
        self.line = ort.InferenceSession(str(find("mrz_rec.onnx")), so, providers=cpu)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ models
    def _detect(self, img: np.ndarray, side: int = 960) -> list[np.ndarray]:
        h, w = img.shape[:2]
        k = side / max(h, w)
        nh, nw = max(32, int(round(h * k / 32)) * 32), max(32, int(round(w * k / 32)) * 32)
        x = (cv2.resize(img, (nw, nh)).astype(np.float32) / 255 - _MEAN) / _STD
        prob = self.det.run(None, {self.det.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
        contours, _ = cv2.findContours((prob > 0.3).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in contours:
            (cx, cy), (rw, rh), ang = cv2.minAreaRect(c)
            if min(rw, rh) < 3 or rw * rh < 40:
                continue
            grow = rw * rh * 1.6 / (2 * (rw + rh))  # the detector marks a shrunken core of each line
            box = cv2.boxPoints(((cx, cy), (rw + 2 * grow, rh + 2 * grow), ang))
            box[:, 0] *= w / nw
            box[:, 1] *= h / nh
            out.append(_order(box))
        return out

    @staticmethod
    def _crop(img: np.ndarray, b: np.ndarray) -> np.ndarray | None:
        w = int(max(np.linalg.norm(b[0] - b[1]), np.linalg.norm(b[3] - b[2])))
        h = int(max(np.linalg.norm(b[0] - b[3]), np.linalg.norm(b[1] - b[2])))
        if w < 8 or h < 4:
            return None
        m = cv2.getPerspectiveTransform(b, np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32))
        return cv2.warpPerspective(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    def _read(self, crop: np.ndarray) -> str:
        h, w = crop.shape[:2]
        nw = int(np.clip(round(48 * w / h), 16, 2400))
        x = (cv2.resize(crop, (nw, 48), interpolation=cv2.INTER_CUBIC).astype(np.float32) / 255 - 0.5) / 0.5
        p = self.rec.run(None, {self.rec.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0]
        idx, out, prev = p.argmax(1), [], 0
        for i in idx:
            if i != 0 and i != prev:
                out.append(self.chars[i])
            prev = i
        return "".join(out)

    def _read_line(self, crop: np.ndarray) -> str:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        big = gray.shape[1] > LINE_W
        x = cv2.resize(gray, (LINE_W, LINE_H), interpolation=cv2.INTER_AREA if big else cv2.INTER_CUBIC)
        logits = self.line.run(None, {"image": (x.astype(np.float32) / 255)[None, None]})[0][0]
        out, prev = [], 0
        for i in logits.argmax(1):
            if i != 0 and i != prev:
                out.append(MRZ_CHARS[i - 1])
            prev = i
        return "".join(out)

    # ------------------------------------------------------------------- logic
    @staticmethod
    def _looks_mrz(text: str) -> bool:
        s = text.upper().replace(" ", "")
        good = sum(c.isalnum() and c.isascii() or c == "<" for c in s)
        return len(s) >= 12 and good >= 0.9 * len(s) and ("<" in s or (len(s) >= 26 and sum(c.isdigit() for c in s) >= 8))

    def _rows(self, img: np.ndarray, boxes: list[np.ndarray]) -> list[np.ndarray]:
        """Full-width line boxes: pieces of one line are joined and every line gets the zone's whole width."""
        if not boxes:
            return []
        u = np.mean([(b[1] - b[0]) / (np.linalg.norm(b[1] - b[0]) + 1e-6) for b in boxes], axis=0)
        u /= np.linalg.norm(u) + 1e-6
        v = np.array([-u[1], u[0]], np.float32)
        info = []
        for b in boxes:
            info.append(((b @ u).min(), (b @ u).max(), float((b @ v).mean()), float(np.ptp(b @ v))))
        lo, hi = min(i[0] for i in info), max(i[1] for i in info)
        height = float(np.median([i[3] for i in info]))
        rows: list[list[float]] = []
        for _, _, y, _ in sorted(info, key=lambda i: i[2]):
            if rows and abs(y - np.mean(rows[-1])) < 0.6 * height:
                rows[-1].append(y)
            else:
                rows.append([y])
        pad = 0.6 * height
        out = []
        for r in rows:
            y, hh = float(np.mean(r)), 0.62 * height
            out.append(np.array([u * (lo - pad) + v * (y - hh), u * (hi + pad) + v * (y - hh),
                                 u * (hi + pad) + v * (y + hh), u * (lo - pad) + v * (y + hh)], np.float32))
        return out

    def _attempt(self, img: np.ndarray) -> dict:
        found, others = [], []
        for b in self._detect(img):
            w, h = np.linalg.norm(b[0] - b[1]), np.linalg.norm(b[0] - b[3])
            if w < 4.5 * h:
                continue
            crop = self._crop(img, b)
            if crop is None:
                continue
            text = self._read(crop)
            (found if self._looks_mrz(text) else others).append((float(b[:, 1].mean()), text, b))
        if not found:
            return {"ok": False, "valid": False, "error": "not_mrz"}
        # The general recogniser may recognise only one line of the zone as MRZ. Lines of the same
        # size right above or below a recognised one belong to the zone as well.
        grown = True
        while grown:
            grown = False
            for cand in list(others):
                y, _, b = cand
                h, x1, x2 = float(np.linalg.norm(b[0] - b[3])), float(b[:, 0].min()), float(b[:, 0].max())
                for ay, _, ab in found:
                    ah, ax1, ax2 = float(np.linalg.norm(ab[0] - ab[3])), float(ab[:, 0].min()), float(ab[:, 0].max())
                    overlap = min(x2, ax2) - max(x1, ax1)
                    if (abs(y - ay) <= 2.3 * ah and 0.6 <= h / ah <= 1.6 and overlap >= 0.5 * (ax2 - ax1)):
                        found.append(cand)
                        others.remove(cand)
                        grown = True
                        break
        found.sort(key=lambda f: f[0])
        # Every line is read again over the zone's full width (the detector may have cut a line short
        # or delivered it in pieces), this time by the MRZ reader.
        widest = max(float(np.linalg.norm(g[2][0] - g[2][1])) for g in found)
        long = [f for f in found if np.linalg.norm(f[2][0] - f[2][1]) >= 0.45 * widest]
        texts = []
        for row in self._rows(img, [b for _, _, b in long]):
            crop = self._crop(img, row)
            if crop is not None:
                texts.append(self._read_line(crop))
        best = self._sized(mrz.parse_ocr(texts), widest)
        if best.get("valid"):
            return best
        # Second opinions: the same reader on the detector's own boxes, then the general recogniser.
        for lines in ([self._read_line(c) for c in (self._crop(img, b) for _, _, b in long) if c is not None],
                      [t for _, t, _ in found]):
            res = self._sized(mrz.parse_ocr(lines), widest)
            if res.get("ok") and (res.get("valid") or not best.get("ok")):
                best = res
            if best.get("valid"):
                break
        return best

    @staticmethod
    def _sized(res: dict, zone_width: float) -> dict:
        """Note how many pixels one character had: names carry no check digit, so a small zone needs a human look."""
        if res.get("ok"):
            res["char_px"] = round(zone_width / len(res["mrz"][0]), 1)
        return res

    def read(self, bgr: np.ndarray) -> dict:
        """MRZ fields of a document picture, in whichever way up it was photographed."""
        h, w = bgr.shape[:2]
        if max(h, w) > 2200:
            k = 2200 / max(h, w)
            bgr = cv2.resize(bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
            h, w = bgr.shape[:2]
        sizes = [bgr]
        if max(h, w) < 1000:  # a small picture is also tried enlarged: the detector separates the lines better
            k = 1000 / max(h, w)
            sizes.append(cv2.resize(bgr, (int(w * k), int(h * k)), interpolation=cv2.INTER_CUBIC))
        best: dict = {"ok": False, "valid": False, "error": "not_mrz"}
        with self._lock:
            for turn, code in ((0, None), (180, cv2.ROTATE_180), (90, cv2.ROTATE_90_CLOCKWISE),
                               (270, cv2.ROTATE_90_COUNTERCLOCKWISE)):
                for sized in sizes:
                    res = self._attempt(sized if code is None else cv2.rotate(sized, code))
                    if res.get("ok"):
                        px = res.pop("char_px", 0.0) * max(h, w) / max(sized.shape[:2])
                        res["sharp"] = px >= MIN_CHAR_PX
                    if res.get("ok") and (res.get("valid") or not best.get("ok")):
                        best = {**res, "rotation": turn}
                    if best.get("valid"):
                        return best
        return best
