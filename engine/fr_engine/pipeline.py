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
from .gesture import GestureWatch
from .store import utcnow
from .tracker import ByteTracker, iou_matrix
from .voting import ANALYZING, RECOGNIZED, UNIDENTIFIED, UNKNOWN, TrackVote

log = logging.getLogger(__name__)
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

FACES_PER_FRAME = {"cpu": 2, "light": 4, "balanced": 8, "ultra": 12}


def open_capture(url: str) -> cv2.VideoCapture:
    """RTSP/HTTP streams, video files, or a local camera given as its index ("0", "1", ...)."""
    if url.strip().isdigit():
        idx = int(url)
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(idx)
        if os.name == "nt" and not cap.isOpened():  # some cameras only answer through Media Foundation
            cap.release()
            cap = cv2.VideoCapture(idx)
    else:
        try:
            # Without these a dead network camera can block the reader for minutes.
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000,
                                                         cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000])
        except Exception:  # noqa: BLE001 - older OpenCV builds do not take open parameters
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


@dataclass
class TrackState:
    vote: TrackVote = field(default_factory=TrackVote)
    first_seen: float = 0.0
    best_q: float = -1.0
    snapshot: bytes | None = None
    best_vecs: dict = field(default_factory=dict)  # face vectors of the best frame (to tell unknown people apart)
    unknown_id: int = 0
    announced: tuple = ()  # (state, person_id) last turned into an event
    alerted: set = field(default_factory=set)
    alerts: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)  # market alerts shown on the live view until this time
    journey_at: float = 0.0
    gesture: GestureWatch = field(default_factory=GestureWatch)
    pose_at: float = 0.0
    hits: int = 0               # frames the person was detected in
    glimpses: int = 0           # frames a face was found in, good enough to recognise or not
    glimpse_q: float = -1.0
    glimpse_snap: bytes | None = None  # the person when a face was last best seen, if no good frame came
    body_area: float = 0.0
    body_snap: bytes | None = None     # the person at their largest, for someone whose face never showed
    alert_event: int | None = None     # the one event this sighting raised, updated as more is learned
    alert_rule: str = ""
    finished: bool = False

    def evidence(self) -> bytes | None:
        """The best picture of this sighting: a good face, else any face, else the whole person."""
        return self.snapshot or self.glimpse_snap or self.body_snap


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

    def join(self, timeout: float = 5.0) -> None:
        """Wait for the camera's threads; they must not be inside a model when the program exits."""
        for t in self._threads:
            if t.is_alive():
                t.join(timeout)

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
        if not core.licensed:  # the licence ended while this camera was running
            return
        cfg = core.settings
        h, w = frame.shape[:2]
        now = time.time()
        tracks = []
        person = core.person  # one reference for the whole frame: a profile switch may clear it meanwhile
        if person is not None:
            det = cfg.detection
            if self._tracker is None or self._reset:
                self._tracker = ByteTracker(det.person_conf, det.track_low_conf, det.track_lost_seconds)
                self._states.clear()
                self._reset = False
            self._tracker.high, self._tracker.low = det.person_conf, det.track_low_conf
            self._tracker.lost_seconds = det.track_lost_seconds
            boxes, scores = person(frame, low=det.track_low_conf)
            tracks = self._tracker.update(boxes, scores, now)
            alive = {t.id for t in self._tracker.tracks}
            for tid in [k for k in self._states if k not in alive]:
                st = self._states.pop(tid)
                if core.state == "ready":
                    self._finish(tid, st, now)
            if core.state == "ready":
                self._recognise(frame, tracks, now)
                self._keep_body(frame, tracks)
                if cfg.site_mode == "market" and cfg.market.gesture and self.zone.kind == "sales" and core.pose is not None:
                    self._gestures(frame, tracks, now)
        out = []
        for t in tracks:
            st = self._states.get(t.id)
            d = st.vote.decision if st else None
            p = core.people.get(d.person_id) if d and d.person_id else None
            b = t.box
            out.append({
                "id": t.id,
                "box": [round(min(max(float(b[0] / w), 0.0), 1.0), 4), round(min(max(float(b[1] / h), 0.0), 1.0), 4),
                        round(min(max(float(b[2] / w), 0.0), 1.0), 4), round(min(max(float(b[3] / h), 0.0), 1.0), 4)],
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
        face, embedders = core.face, core.embedders
        if face is None or not embedders:
            return
        ada = next((e for e in embedders if e.family == "adaface"), None)
        weights = core.weights()
        face_conf = core.settings.detection.face_conf

        # 1) Find each due person's own face: the one nearest to where their head should be.
        found = []
        for t in due[:FACES_PER_FRAME.get(core.active_profile, 4)]:
            st = self._states[t.id]
            st.vote.last_analysis = now
            x1, y1, x2, y2 = vision.head_region(t.box, w, h)
            if x2 - x1 < 12 or y2 - y1 < 12:
                continue
            fb, fs, fk = face(frame[y1:y2, x1:x2], conf=face_conf, size=face.crop_size)
            if len(fb) == 0:
                continue
            bx = t.box
            bw = max(float(bx[2] - bx[0]), 1.0)
            head = np.array([(bx[0] + bx[2]) / 2, bx[1] + 0.12 * (bx[3] - bx[1])], np.float32)
            centers = (fb[:, :2] + fb[:, 2:]) / 2 + np.array([x1, y1], np.float32)
            dist = np.linalg.norm(centers - head, axis=1) / bw
            i = int(np.argmin(dist))
            if dist[i] > 0.6:  # a neighbour's face inside this person's box
                continue
            found.append((float(dist[i]), t, st, fb[i] + np.array([x1, y1, x1, y1], np.float32),
                          fk[i] + np.array([x1, y1], np.float32), float(fs[i])))
        # 2) In a crowd two person boxes can contain the same face; it belongs to the nearer person only.
        found.sort(key=lambda c: c[0])
        taken: list[np.ndarray] = []
        for _, t, st, box, kps, score in found:
            if any(iou_matrix(box[None], other[None])[0, 0] > 0.5 for other in taken):
                continue
            taken.append(box)
            st.glimpses += 1
            if st.snapshot is None and score > st.glimpse_q:
                # Even a face too blurred or turned to recognise is evidence: keep the person as seen then.
                st.glimpse_q = score
                st.glimpse_snap = self._crop(frame, t.box) or st.glimpse_snap
            aligned = vision.align(frame, kps)
            # A cheap first look at quality avoids running the big models on hopeless frames.
            if vision.quality(aligned, box, kps, score) < rec.quality_min * 0.7:
                continue
            vecs, ada_norm = {}, None
            for emb in embedders:
                v, norms = emb.embed([aligned], flip=core.flip_tta)
                vecs[emb.tag] = v[0]
                if emb is ada and norms[0] > 2:
                    ada_norm = float(norms[0])
            q = vision.quality(aligned, box, kps, score, ada_norm)
            if q < rec.quality_min:
                continue
            if st.vote.add(q, core.gallery.match(vecs, weights), rec):
                # The track now shows a different person: their pictures must not be mixed.
                st.best_q, st.snapshot, st.best_vecs, st.unknown_id = -1.0, None, {}, 0
            if q > st.best_q:
                st.best_q, st.best_vecs = q, vecs
                st.snapshot = self._crop(frame, t.box) or st.snapshot
            st.vote.decide(rec)
        for t in tracks:
            st = self._states[t.id]
            st.hits = t.hits
            self._after_decision(t.id, st, now)

    @staticmethod
    def _crop(frame: np.ndarray, bx) -> bytes | None:
        h, w = frame.shape[:2]
        mx, my = 0.08 * (bx[2] - bx[0]), 0.05 * (bx[3] - bx[1])
        snap = frame[int(max(0, bx[1] - my)):int(min(h, bx[3] + my)), int(max(0, bx[0] - mx)):int(min(w, bx[2] + mx))]
        if not snap.size:
            return None
        return cv2.imencode(".jpg", snap, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()

    def _keep_body(self, frame: np.ndarray, tracks: list) -> None:
        """For people not yet named, keep a picture of them at their largest (a face may never show)."""
        for t in tracks:
            st = self._states.get(t.id)
            if st is None or st.snapshot is not None or st.vote.decision.state == RECOGNIZED:
                continue
            bx = t.box
            area = float((bx[2] - bx[0]) * (bx[3] - bx[1]))
            if area > st.body_area * 1.2:
                st.body_area = area
                st.body_snap = self._crop(frame, bx) or st.body_snap

    def _finish(self, tid: int, st: TrackState, now: float) -> None:
        """The person has left the view. If no decision was reached, decide now from what was seen."""
        if st.finished or st.hits < 2 or st.vote.decision.state != ANALYZING:
            return
        st.finished = True
        st.vote.final(self.core.settings.recognition)
        self._after_decision(tid, st, now, final=True)

    def _after_decision(self, tid: int, st: TrackState, now: float, final: bool = False) -> None:
        core = self.core
        rec = core.settings.recognition
        d = st.vote.decision
        if d.person_id and d.person_id not in core.people:
            # The person was deleted while in view: forget the name and look again.
            st.vote = TrackVote()
            st.alerts = []
            return
        key = (d.state, d.person_id)
        state = d.state
        if (state == ANALYZING and st.hits >= 2 and rules.entry_rule(core.settings.site_mode, self.zone) is not None
                and now - st.first_seen >= core.settings.rules.unidentified_alert_seconds):
            # In a closed zone nobody may stay unidentified: hiding the face must not keep someone off the record.
            state = UNIDENTIFIED
        if d.state == UNKNOWN and not st.unknown_id:
            # The same unknown person gets one identity even if the tracker loses and finds them again.
            st.unknown_id = core.unknown_identity(self.id, st.best_vecs)
        person = core.people.get(d.person_id) if d.person_id else None
        if d.state == RECOGNIZED and person is not None:
            core.attendance_seen(person)
        found = rules.evaluate(core.settings.site_mode, state, person, self.zone, now - st.first_seen,
                               utcnow(), core.settings.rules.alert_unknown_everywhere)
        left = False if final else self._journey(tid, st, person, now)
        st.alerts = found + [r for r, until in st.flags.items() if until > now and r not in found]
        fresh = [r for r in found if (r, d.person_id) not in st.alerted]
        st.alerted.update((r, d.person_id) for r in fresh)
        # One sighting is one event: the most serious rule it breaks, or else the plain "recognised" / "unknown".
        top = rules.most_serious(fresh)
        if top is not None and st.alert_event is not None and st.alert_rule == rules.UNIDENTIFIED_RESTRICTED:
            # The same sighting, now known better (a face showed after all): correct its event, do not add one.
            core.update_event(st.alert_event, rule=top, person_id=d.person_id, score=d.score, snapshot=st.evidence())
            st.alert_rule = top
        elif top is not None:
            # Someone not yet identified is one "anonymous" per camera: a track that breaks up (bad light,
            # people crossing) must not turn one intruder into a new alert every few seconds.
            who = d.person_id if d.person_id else (f"u{st.unknown_id}" if st.unknown_id else "anon")
            if core.cooldown_ok(("alert", top, who, self.id), rec.event_cooldown_seconds):
                st.alert_event = core.record_event("alert", self, tid, d.person_id, d.score, rule=top, snapshot=st.evidence())
                st.alert_rule = top
        elif (st.alert_rule == rules.UNIDENTIFIED_RESTRICTED and d.state == RECOGNIZED and d.person_id
              and st.announced != key):
            # Turned out to be someone allowed here: say who it was on the alert that was raised.
            core.update_event(st.alert_event, person_id=d.person_id, score=d.score, snapshot=st.evidence())
        if d.state != ANALYZING and key != st.announced:
            st.announced = key
            if top is not None or left or st.alert_event is not None:
                pass  # already written as an alert: one sighting, one event
            elif d.state == RECOGNIZED:
                if core.cooldown_ok(("rec", d.person_id, self.id), rec.event_cooldown_seconds):
                    core.record_event("recognized", self, tid, d.person_id, d.score, snapshot=st.evidence())
            elif d.state == UNKNOWN:
                if core.cooldown_ok(("unknown", st.unknown_id, self.id), rec.event_cooldown_seconds):
                    core.record_event("unknown", self, tid, None, d.score, snapshot=st.evidence())
            elif d.state == UNIDENTIFIED and st.glimpses and st.vote.peak < rec.accept_similarity - 0.04:
                # Gone before a clear look: a face was seen and it looked like nobody enrolled. Keep the record.
                if core.cooldown_ok(("unknown", "anon", self.id), rec.event_cooldown_seconds):
                    core.record_event("unknown", self, tid, None, d.score, snapshot=st.evidence())

    def _journey(self, tid: int, st: TrackState, person, now: float) -> bool:
        """Market: note where this visitor is, and alert when they leave without having been at a checkout."""
        core = self.core
        market, kind = core.settings.market, self.zone.kind
        if core.settings.site_mode != "market" or not market.exit_rule or kind == "normal" or now - st.journey_at < 1.0:
            return False
        d = st.vote.decision
        if d.state == RECOGNIZED and person is not None:
            if person.category in rules.WORKFORCE:
                return False
            who = f"p{person.id}"
        else:
            # Someone passing an exit may be gone before the vote says "unknown". A few good frames that
            # resemble nobody enrolled are enough to follow them; a face still on its way to being
            # recognised is left alone until it has a name.
            rec = core.settings.recognition
            settled = d.state == UNKNOWN or (len(st.vote.obs) >= 3 and d.score < rec.unknown_similarity)
            if not st.unknown_id and st.best_vecs and settled:
                st.unknown_id = core.unknown_identity(self.id, st.best_vecs)
            if not st.unknown_id:
                return False
            who = f"u{st.unknown_id}"
        st.journey_at = now
        if core.visits.seen(who, kind, now, market.visit_minutes, core.has_checkout):
            st.flags[rules.EXIT_NO_CHECKOUT] = now + 15
            core.record_event("alert", self, tid, d.person_id if d.state == RECOGNIZED else None, d.score,
                              rule=rules.EXIT_NO_CHECKOUT, snapshot=st.evidence())
            return True
        return False

    def _gestures(self, frame: np.ndarray, tracks: list, now: float) -> None:
        """Market, sales floor: watch a few people per frame for a hand that reaches out and is then hidden."""
        core = self.core
        h, w = frame.shape[:2]
        due = [t for t in tracks if t.id in self._states and now - self._states[t.id].pose_at >= 0.12]
        due.sort(key=lambda t: self._states[t.id].pose_at)
        for t in due[:FACES_PER_FRAME.get(core.active_profile, 4)]:
            st = self._states[t.id]
            st.pose_at = now
            d = st.vote.decision
            p = core.people.get(d.person_id) if d.person_id else None
            if p is not None and p.category in rules.WORKFORCE:
                continue
            bx = t.box
            if bx[3] - bx[1] < 80:  # too far away to see hands
                continue
            pts, conf = core.pose(frame, bx)
            if st.gesture.update(pts, conf, now, core.settings.market.gesture_sensitivity):
                st.flags[rules.CONCEALMENT] = now + 15
                mx, my = 0.15 * (bx[2] - bx[0]), 0.05 * (bx[3] - bx[1])
                snap = frame[int(max(0, bx[1] - my)):int(min(h, bx[3] + my)), int(max(0, bx[0] - mx)):int(min(w, bx[2] + mx))]
                jpg = cv2.imencode(".jpg", snap, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes() if snap.size else None
                core.record_event("alert", self, t.id, d.person_id if d.state == RECOGNIZED else None, d.score,
                                  rule=rules.CONCEALMENT, snapshot=jpg)

    def packet(self, image: bool = True) -> bytes:
        """Tracks as JSON plus the JPEG frame, in one binary message for the console."""
        online = self.status == "online"
        meta = json.dumps({"seq": self.seq, "status": self.status, "fps": round(self.fps, 1) if online else 0.0,
                           "w": self.size[0], "h": self.size[1], "tracks": self.tracks_out if online else []}).encode()
        return len(meta).to_bytes(4, "big") + meta + ((self.jpeg or b"") if image else b"")
