"""One worker per camera: grabs frames and runs the full chain on them."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import rules, vision
from .store import utcnow
from .tracker import ByteTracker
from .voting import ANALYZING, RECOGNIZED, UNKNOWN, TrackVote

log = logging.getLogger(__name__)
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;5000000")

FACES_PER_FRAME = {"cpu": 2, "light": 4, "balanced": 8, "ultra": 12}


def open_capture(url: str) -> cv2.VideoCapture:
    """RTSP/HTTP streams, video files, or a local camera given as its index ("0", "1", ...)."""
    if url.strip().isdigit():
        idx = int(url)
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(idx)
    else:
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


@dataclass
class TrackState:
    vote: TrackVote = field(default_factory=TrackVote)
    first_seen: float = 0.0
    best_q: float = -1.0
    snapshot: bytes | None = None
    announced: tuple = ()  # (state, person_id) last turned into an event
    alerted: set = field(default_factory=set)
    alerts: list = field(default_factory=list)


class CameraWorker:
    def __init__(self, core, cam_id: int, name: str, url: str, zone: rules.ZoneInfo):
        self.core, self.id, self.name, self.url, self.zone = core, cam_id, name, url, zone
        self.status = "connecting"
        self.fps = 0.0
        self.viewers = 0
        self.seq = 0
        self.jpeg: bytes | None = None
        self.tracks_out: list[dict] = []
        self.size = (0, 0)
        self._frame: np.ndarray | None = None
        self._frame_id = 0
        self._flock = threading.Lock()
        self._stop = threading.Event()
        self._tracker: ByteTracker | None = None
        self._states: dict[int, TrackState] = {}
        self._reset = False
        self._threads = [threading.Thread(target=self._grab, daemon=True, name=f"grab-{cam_id}"),
                         threading.Thread(target=self._process, daemon=True, name=f"proc-{cam_id}")]

    def start(self) -> None:
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()

    def reset_tracks(self) -> None:
        self._reset = True

    def raw_frame(self) -> np.ndarray | None:
        with self._flock:
            return None if self._frame is None else self._frame.copy()

    # ------------------------------------------------------------- grabbing
    def _grab(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            cap = open_capture(self.url)
            if not cap.isOpened():
                self.status = "offline"
                cap.release()
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 15)
                continue
            backoff, fails = 1.0, 0
            is_file = not self.url.strip().isdigit() and "://" not in self.url
            delay = 1.0 / (cap.get(cv2.CAP_PROP_FPS) or 25) if is_file else 0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    fails += 1
                    if is_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # loop recorded video
                        if fails > 3:
                            break
                        continue
                    if fails > 20:
                        break
                    time.sleep(0.05)
                    continue
                fails = 0
                self.status = "online"
                with self._flock:
                    self._frame, self._frame_id = frame, self._frame_id + 1
                if delay:
                    time.sleep(delay)
            cap.release()
            self.status = "offline"
            self._stop.wait(1.0)

    # ----------------------------------------------------------- processing
    def _process(self) -> None:
        last_id, t_prev = -1, time.time()
        while not self._stop.is_set():
            with self._flock:
                frame, fid = self._frame, self._frame_id
            if frame is None or fid == last_id:
                time.sleep(0.005)
                continue
            last_id = fid
            try:
                self._step(frame)
            except Exception:  # noqa: BLE001 - one bad frame must not kill the camera
                log.exception("camera %s frame failed", self.name)
                time.sleep(0.2)
            now = time.time()
            self.fps = 0.9 * self.fps + 0.1 * (1.0 / max(now - t_prev, 1e-3))
            t_prev = now

    def _step(self, frame: np.ndarray) -> None:
        core = self.core
        cfg = core.settings
        h, w = frame.shape[:2]
        now = time.time()
        tracks = []
        if core.person is not None:
            det = cfg.detection
            if self._tracker is None or self._reset:
                self._tracker = ByteTracker(det.person_conf, det.track_low_conf, det.track_lost_seconds)
                self._states.clear()
                self._reset = False
            self._tracker.high, self._tracker.low = det.person_conf, det.track_low_conf
            boxes, scores = core.person(frame, low=det.track_low_conf)
            tracks = self._tracker.update(boxes, scores, now)
            alive = {t.id for t in self._tracker.tracks}
            for tid in [k for k in self._states if k not in alive]:
                del self._states[tid]
            if core.ready and not core.reembed_state["running"]:
                self._recognise(frame, tracks, now)
        out = []
        for t in tracks:
            st = self._states.get(t.id)
            d = st.vote.decision if st else None
            p = core.people.get(d.person_id) if d and d.person_id else None
            b = t.box
            out.append({
                "id": t.id,
                "box": [round(float(b[0] / w), 4), round(float(b[1] / h), 4),
                        round(float(b[2] / w), 4), round(float(b[3] / h), 4)],
                "state": d.state if d else ANALYZING,
                "person_id": p.id if p else None,
                "name": p.name if p else "",
                "category": p.category if p else "",
                "score": round(d.score, 3) if d else 0.0,
                "alerts": st.alerts if st else [],
            })
        jpeg = self.jpeg
        if self.viewers > 0:
            view = frame if w <= 1280 else cv2.resize(frame, (1280, int(h * 1280 / w)))
            ok, buf = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 72])
            jpeg = buf.tobytes() if ok else None
        self.size = (w, h)
        self.tracks_out, self.jpeg = out, jpeg
        self.seq += 1

    def _recognise(self, frame: np.ndarray, tracks: list, now: float) -> None:
        core = self.core
        rec = core.settings.recognition
        h, w = frame.shape[:2]
        for t in tracks:
            if t.id not in self._states:
                self._states[t.id] = TrackState(first_seen=now)
        due = [t for t in tracks if self._states[t.id].vote.due(now, rec)]
        due.sort(key=lambda t: self._states[t.id].vote.last_analysis)
        ada = next((e for e in core.embedders if e.family == "adaface"), None)
        weights = core.weights()
        for t in due[:FACES_PER_FRAME.get(core.active_profile, 4)]:
            st = self._states[t.id]
            st.vote.last_analysis = now
            x1, y1, x2, y2 = vision.head_region(t.box, w, h)
            if x2 - x1 < 12 or y2 - y1 < 12:
                continue
            crop = frame[y1:y2, x1:x2]
            fb, fs, fk = core.face(crop, conf=core.settings.detection.face_conf, size=320)
            if len(fb) == 0:
                continue
            i = int(np.argmax(fs * (fb[:, 2] - fb[:, 0]) * (fb[:, 3] - fb[:, 1])))
            box = fb[i] + np.array([x1, y1, x1, y1], np.float32)
            kps = fk[i] + np.array([x1, y1], np.float32)
            aligned = vision.align(frame, kps)
            vecs, ada_norm = {}, None
            # A cheap first look at quality avoids running the big models on hopeless frames.
            if vision.quality(aligned, box, kps, float(fs[i])) < rec.quality_min * 0.7:
                continue
            for emb in core.embedders:
                v, norms = emb.embed([aligned], flip=core.flip_tta)
                vecs[emb.tag] = v[0]
                if emb is ada and norms[0] > 2:
                    ada_norm = float(norms[0])
            q = vision.quality(aligned, box, kps, float(fs[i]), ada_norm)
            if q < rec.quality_min:
                continue
            st.vote.add(q, core.gallery.match(vecs, weights))
            if q > st.best_q:
                st.best_q = q
                bx = t.box
                mx, my = 0.08 * (bx[2] - bx[0]), 0.05 * (bx[3] - bx[1])
                snap = frame[int(max(0, bx[1] - my)):int(min(h, bx[3] + my)),
                             int(max(0, bx[0] - mx)):int(min(w, bx[2] + mx))]
                if snap.size:
                    st.snapshot = cv2.imencode(".jpg", snap, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
            st.vote.decide(rec)
        for t in tracks:
            self._after_decision(t, self._states[t.id], now)

    def _after_decision(self, t, st: TrackState, now: float) -> None:
        core = self.core
        rec = core.settings.recognition
        d = st.vote.decision
        key = (d.state, d.person_id)
        if d.state != ANALYZING and key != st.announced:
            st.announced = key
            if d.state == RECOGNIZED:
                if core.cooldown_ok(("rec", d.person_id, self.id), rec.event_cooldown_seconds):
                    core.record_event("recognized", self, t.id, d.person_id, d.score, snapshot=st.snapshot)
            elif d.state == UNKNOWN:
                core.record_event("unknown", self, t.id, None, d.score, snapshot=st.snapshot)
        person = core.people.get(d.person_id) if d.person_id else None
        found = rules.evaluate(core.settings.site_mode, d.state, person, self.zone, now - st.first_seen,
                               utcnow(), core.settings.rules.alert_unknown_everywhere)
        st.alerts = found
        for rule in found:
            if rule in st.alerted:
                continue
            st.alerted.add(rule)
            who = d.person_id if d.person_id else f"t{t.id}"
            if core.cooldown_ok(("alert", rule, who, self.id), rec.event_cooldown_seconds):
                core.record_event("alert", self, t.id, d.person_id, d.score, rule=rule, snapshot=st.snapshot)

    def packet(self) -> bytes:
        """Tracks as JSON plus the JPEG frame, in one binary message for the console."""
        meta = json.dumps({"seq": self.seq, "status": self.status, "fps": round(self.fps, 1),
                           "w": self.size[0], "h": self.size[1], "tracks": self.tracks_out}).encode()
        return len(meta).to_bytes(4, "big") + meta + (self.jpeg or b"")
