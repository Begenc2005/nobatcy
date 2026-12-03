"""The engine core: models, gallery, enrolment, re-embedding, events and cameras."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import cv2
import numpy as np
from sqlalchemy import delete, func, select

from . import attendance, hardware, rules, vision
from .config import Paths, Settings
from .gallery import Gallery
from .journey import Visits
from .license import LicenseManager
from .models import Embedder, FaceDetector, Liveness, PersonDetector, set_key as set_model_key
from .readers import PassportHub
from .store import (AttendanceDay, Camera, Embedding, Event, FaceSample, Person, Setting, Shift, User, Vault, Zone, open_db,
                    utcnow)

if TYPE_CHECKING:
    from .pipeline import CameraWorker

log = logging.getLogger(__name__)


class EnrollError(Exception):
    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.code, self.extra = code, extra


class Core:
    def __init__(self, paths: Paths, load_models: bool = True):
        paths.ensure()
        self.paths = paths
        self.Session = open_db(paths.db_url)
        self.vault = Vault(paths.data_dir)
        self.settings = self._load_settings()
        self.license = LicenseManager(paths.data_dir, self.vault, lambda: self._setting("clock"),
                                      lambda v: self._setting("clock", v))
        self.license.check(self.licence_site())
        self.tls = None  # set by the serve command when the engine speaks HTTPS
        self.hw = hardware.detect()
        self.gallery = Gallery()
        self.person: PersonDetector | None = None
        self.face: FaceDetector | None = None
        self.spoof: Liveness | None = None
        self.embedders: list[Embedder] = []
        self.flip_tta = False
        self.active_profile = "cpu"
        self.model_files: dict = {}
        self.model_error = ""
        self.reembed_state = {"running": False, "done": 0, "total": 0}
        self.people: dict[int, rules.PersonInfo] = {}
        self.zones: dict[int, rules.ZoneInfo] = {}
        self.workers: dict[int, "CameraWorker"] = {}
        self.events: deque[dict] = deque(maxlen=500)
        self.event_seq = 0
        self._cooldown: dict[tuple, float] = {}
        self._attendance_at: dict[int, float] = {}
        self.shifts: dict[int, attendance.ShiftInfo] = {}
        self._lock = threading.RLock()
        self._model_lock = threading.RLock()
        self._reembed_lock = threading.Lock()
        self._generation = 0
        self._loaders = 0  # model loads in progress (a profile change can start one while another runs)
        self._unknowns: deque[tuple[float, int, int, dict]] = deque(maxlen=3000)  # (time, camera, id, vectors)
        self.visits = Visits()
        self.pose = None
        self._ocr = None
        self._ocr_failed = False
        self._ocr_lock = threading.Lock()
        self.passports = PassportHub(self)
        self._unknown_seq = 0
        self._stop = threading.Event()
        self._serving = load_models
        self.refresh_caches()
        if load_models:
            # Models load in the background: building TensorRT engines on first start can take many
            # minutes, and the console must be reachable (and show that) in the meantime.
            self._loaders = 1
            self.sync_cameras()
            threading.Thread(target=self.load_models, args=(True,), daemon=True, name="load-models").start()
            threading.Thread(target=self._housekeeping, daemon=True, name="housekeeping").start()
            threading.Thread(target=self._license_watch, daemon=True, name="licence").start()
            self.passports.restart()

    # ------------------------------------------------------------ settings
    def _setting(self, key: str, value=None):
        """Read or write one small value kept next to the settings."""
        with self.Session() as db:
            if value is None:
                row = db.get(Setting, key)
                return row.value if row else None
            db.merge(Setting(key=key, value=value))
            db.commit()
            return value

    @property
    def licensed(self) -> bool:
        return self.license.valid

    def licence_site(self) -> str | None:
        """The site type a licence must fit - none before the first-run setup has chosen one."""
        if not getattr(self, "_set_up", False):
            with self.Session() as db:
                self._set_up = bool(db.scalar(select(func.count()).select_from(User)))
        return self.settings.site_mode if self._set_up else None
    def _license_watch(self) -> None:
        """The licence is judged again every few seconds for as long as the engine runs.

        An engine that is never restarted therefore stops on the day its licence ends, and the
        time it is measured against cannot be turned back (see ``license.Clock``).
        """
        was = self.license.valid
        while not self._stop.wait(15.0):
            try:
                now = self.license.check(self.licence_site()) == "valid"
                if now != was:
                    was = now
                    log.warning("licence is now %s", self.license.state)
                    self._after_licence_change()
            except Exception:  # noqa: BLE001
                log.exception("licence watch failed")

    def license_changed(self) -> None:
        self.license.check(self.licence_site())
        self._after_licence_change()

    def _after_licence_change(self) -> None:
        """A licence that became valid brings the key of the models: load them. One that ended takes it away."""
        if not self.licensed:
            set_model_key(None)
        elif self._serving and not self.ready and not self.loading:
            threading.Thread(target=self.load_models, daemon=True, name="load-models").start()
        self.sync_cameras()

    def _load_settings(self) -> Settings:
        with self.Session() as db:
            row = db.get(Setting, "settings")
            return Settings.model_validate(row.value) if row else Settings()

    def save_settings(self, new: Settings) -> None:
        old = self.settings
        profile_changed = new.profile != old.profile
        self.settings = new
        with self.Session() as db:
            db.merge(Setting(key="settings", value=new.model_dump()))
            db.commit()
        if new.site_mode != old.site_mode:
            self.visits.forget()
        if new.passport != old.passport and self._serving:
            self.passports.restart()
        if profile_changed:
            threading.Thread(target=self.load_models, daemon=True).start()

    # -------------------------------------------------------------- models
    @property
    def ready(self) -> bool:
        return bool(self.person and self.face and self.embedders)

    @property
    def loading(self) -> bool:
        return self._loaders > 0

    @property
    def has_checkout(self) -> bool:
        return any(z.kind == "checkout" for z in self.zones.values())

    def mrz_reader(self):
        """The reader for passport pictures, loaded the first time it is needed."""
        with self._ocr_lock:
            if self._ocr is None and not self._ocr_failed:
                try:
                    from .ocr import MrzReader

                    self._ocr = MrzReader(self.paths.models_dir)
                except Exception:  # noqa: BLE001
                    self._ocr_failed = True
                    log.exception("the passport picture reader could not be loaded")
            return self._ocr

    @property
    def state(self) -> str:
        if not self.licensed:
            return "unlicensed"
        if self.loading or self.reembed_state["running"]:
            return "loading"
        return "ready" if self.ready else "error"

    def weights(self) -> dict[str, float]:
        w = self.settings.recognition.fusion_lvface
        return {e.tag: (w if e.family == "lvface" else 1.0 - w) for e in self.embedders} \
            if len(self.embedders) > 1 else {e.tag: 1.0 for e in self.embedders}

    def load_models(self, counted: bool = False) -> None:
        """(Re)load the models for the selected profile, then bring the gallery in line."""
        if not counted:
            with self._lock:
                self._loaders += 1
        try:
            self._load_models()
        finally:
            with self._lock:
                self._loaders = max(0, self._loaders - 1)

    def _load_models(self) -> None:
        with self._model_lock:
            wanted = self.settings.profile
            profile = hardware.auto_profile(self.hw) if wanted == "auto" else wanted
            files = hardware.resolve(profile, self.paths.models_dir)
            # Let go of the old models before loading new ones so both never sit in (video) memory at once.
            self._generation += 1
            self.person = self.face = self.spoof = None
            self.embedders = []
            person = face = spoof = None
            embedders: list[Embedder] = []
            error = ""
            # The key of the model files comes out of the licence; without a valid licence there is none.
            key = self.license.model_key()
            set_model_key(key)
            if key is None:
                error = "license_required"
            elif not (files["person"] and files["face"] and files["recognizers"]):
                error = "models_missing"
                log.warning("models missing in %s", self.paths.models_dir)
            else:
                chain = hardware.provider_chain(self.hw, profile, self.paths.data_dir / "trt_cache")
                md = self.paths.models_dir
                try:
                    person = PersonDetector(md / files["person"], chain)
                    face = FaceDetector(md / files["face"], chain)
                    embedders = [Embedder(md / r, chain) for r in files["recognizers"]]
                    spoof = Liveness(md / files["spoof"], ["CPUExecutionProvider"]) if files["spoof"] else None
                except Exception as exc:  # noqa: BLE001
                    error = str(exc)[:300]
                    person = face = spoof = None
                    embedders = []
                    log.exception("model load failed")
            # Swap everything at once so the live pipeline never sees a half-loaded profile.
            self._generation += 1
            self.reembed_state = {"running": bool(embedders), "done": 0, "total": 0}
            self.person, self.face, self.embedders, self.spoof = person, face, embedders, spoof
            self.model_files, self.active_profile, self.model_error = files, profile, error
            self.flip_tta = files["flip_tta"]
            for w in list(self.workers.values()):
                w.reset_tracks()
            if self.pose is None:
                try:
                    from .pose import PoseEstimator, find_model

                    path = find_model(self.paths.models_dir)
                    self.pose = PoseEstimator(path) if path else None
                except Exception:  # noqa: BLE001 - the gesture rule is simply not available then
                    log.exception("pose model failed to load")
        self.reembed()

    # ------------------------------------------------------------- gallery
    def refresh_caches(self) -> None:
        with self.Session() as db:
            self.people = {p.id: rules.PersonInfo(p.id, p.full_name, p.category, p.watchlist,
                                                  tuple(p.allowed_zones or ()), p.valid_until, p.shift_id)
                           for p in db.scalars(select(Person))}
            self.shifts = {s.id: attendance.ShiftInfo(s.id, s.name, s.start, s.end, s.days, s.grace_min, s.break_min)
                           for s in db.scalars(select(Shift))}
            self.zones = {z.id: rules.ZoneInfo(z.id, z.name, z.restricted, z.dwell_limit_s, z.kind or "normal")
                          for z in db.scalars(select(Zone))}

    def reembed(self) -> None:
        """Make sure every stored face has a vector from each active model.

        Vectors are recomputed from the stored lossless aligned image, so switching
        profile never requires enrolling people again. Vectors whose model is
        unknown are deleted rather than trusted.
        """
        with self._reembed_lock:
            gen, embedders = self._generation, list(self.embedders)
            if not embedders:
                return
            self.reembed_state = {"running": True, "done": 0, "total": 0}
            try:
                with self.Session() as db:
                    db.execute(delete(Embedding).where(Embedding.model_tag == ""))
                    db.commit()
                    self.gallery.clear()
                    todo: list[tuple[int, int, bytes, list[Embedder]]] = []
                    for s in db.scalars(select(FaceSample)):
                        have = {e.model_tag: e for e in s.embeddings}
                        for emb in embedders:
                            if emb.tag in have:
                                vec = np.frombuffer(self.vault.open(have[emb.tag].vector_enc), np.float32)
                                self.gallery.add(emb.tag, s.id, s.person_id, vec)
                        missing = [e for e in embedders if e.tag not in have]
                        if missing:
                            todo.append((s.id, s.person_id, s.image_enc, missing))
                    self.reembed_state["total"] = len(todo)
                    for sid, pid, enc, missing in todo:
                        if gen != self._generation:  # the profile changed again; the newer run takes over
                            return
                        crop = cv2.imdecode(np.frombuffer(self.vault.open(enc), np.uint8), cv2.IMREAD_COLOR)
                        for emb in missing:
                            vec = emb.embed([crop], flip=True)[0][0]
                            db.add(Embedding(sample_id=sid, model_tag=emb.tag,
                                             vector_enc=self.vault.seal(vec.tobytes())))
                            self.gallery.add(emb.tag, sid, pid, vec)
                        self.reembed_state["done"] += 1
                        db.commit()
            finally:
                if gen == self._generation:
                    self.reembed_state["running"] = False

    def gallery_check(self) -> list[dict]:
        pairs = self.gallery.lookalikes(self.weights(), self.settings.recognition.lookalike_similarity)
        return [{"a": a, "a_name": self.people[a].name if a in self.people else "?",
                 "b": b, "b_name": self.people[b].name if b in self.people else "?",
                 "similarity": round(s, 4)} for a, b, s in pairs[:200]]

    # ------------------------------------------------------------ enrolment
    def enroll(self, person_id: int, bgr: np.ndarray, source: str = "upload", force: bool = False) -> dict:
        """Add one face sample. Raises ``EnrollError`` with a reason the console can explain."""
        if self.loading or self.reembed_state["running"]:
            raise EnrollError("engine_busy")
        if not self.ready:
            raise EnrollError("engine_not_ready")
        cfg = self.settings.recognition
        h0, w0 = bgr.shape[:2]
        if max(h0, w0) > 1920:  # phone photos: keep the work bounded, the face stays large enough
            k = 1920 / max(h0, w0)
            bgr = cv2.resize(bgr, (int(w0 * k), int(h0 * k)), interpolation=cv2.INTER_AREA)
        boxes, scores, kps = self.face(bgr, conf=self.settings.detection.face_conf, size=640)
        if len(boxes) == 0:
            raise EnrollError("no_face")
        if len(boxes) > 1:
            if source != "passport":
                raise EnrollError("multiple_faces", count=int(len(boxes)))
            # A passport page often repeats the photo as a small ghost image: the large one is the portrait.
            i = int(np.argmax((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])))
            boxes, scores, kps = boxes[i:i + 1], scores[i:i + 1], kps[i:i + 1]
        aligned = vision.align(bgr, kps[0])
        ada = next((e for e in self.embedders if e.family == "adaface"), None)
        vecs: dict[str, np.ndarray] = {}
        ada_norm = None
        for emb in self.embedders:
            v, norms = emb.embed([aligned], flip=True)
            vecs[emb.tag] = v[0]
            if emb is ada and norms[0] > 2:
                ada_norm = float(norms[0])
        q = vision.quality(aligned, boxes[0], kps[0], float(scores[0]), ada_norm)
        # A printed portrait is never as sharp as a live face; it is accepted a little below the usual bar.
        q_min = max(cfg.quality_min, cfg.enroll_quality_min - 0.15) if source == "passport" else cfg.enroll_quality_min
        if q < q_min:
            raise EnrollError("low_quality", quality=round(q, 3))
        if source == "webcam" and cfg.liveness_on_enroll and self.spoof is not None:
            live = self.spoof(bgr, boxes[0])
            if live < cfg.liveness_min:
                raise EnrollError("not_live", liveness=round(live, 3))
        m = self.gallery.match(vecs, self.weights(), exclude_person=person_id)
        if not force and m.person_id is not None and m.score >= cfg.accept_similarity:
            raise EnrollError("duplicate", person_id=m.person_id, similarity=round(m.score, 3),
                              name=self.people[m.person_id].name if m.person_id in self.people else "")
        ok, png = cv2.imencode(".png", aligned)  # lossless: recomputed vectors must equal the originals
        with self.Session() as db:
            if db.get(Person, person_id) is None:
                raise EnrollError("person_not_found")
            s = FaceSample(person_id=person_id, image_enc=self.vault.seal(png.tobytes()), quality=q, source=source)
            db.add(s)
            db.flush()
            for tag, v in vecs.items():
                db.add(Embedding(sample_id=s.id, model_tag=tag, vector_enc=self.vault.seal(v.tobytes())))
            db.commit()
            sid = s.id
        for tag, v in vecs.items():
            self.gallery.add(tag, sid, person_id, v)
        return {"sample_id": sid, "quality": round(q, 3)}

    # --------------------------------------------------------------- events
    def cooldown_ok(self, key: tuple, seconds: float) -> bool:
        now = time.time()
        with self._lock:
            if now - self._cooldown.get(key, 0) < seconds:
                return False
            self._cooldown[key] = now
            if len(self._cooldown) > 5000:
                cut = now - 3600
                self._cooldown = {k: v for k, v in self._cooldown.items() if v > cut}
            return True

    def unknown_identity(self, camera_id: int, vecs: dict) -> int:
        """A number for an unknown face, reused while the same face keeps turning up.

        Normally per camera and for a short while (it only stops repeated events). In market
        mode with the exit rule it holds for the whole visit and across cameras, so a visitor
        can be followed from the sales floor to the exit.
        """
        now = time.time()
        window = max(60.0, float(self.settings.recognition.event_cooldown_seconds))
        everywhere = self.settings.site_mode == "market" and self.settings.market.exit_rule
        if everywhere:
            window = self.settings.market.visit_minutes * 60.0
        weights = self.weights()
        total = sum(weights.get(t, 1.0) for t in vecs) or 1.0
        with self._lock:
            if vecs:
                for ts, cam, uid, old in reversed(self._unknowns):
                    if now - ts > window:
                        break
                    if (cam != camera_id and not everywhere) or set(old) != set(vecs):
                        continue
                    sim = sum(weights.get(t, 1.0) * float(old[t] @ vecs[t]) for t in vecs) / total
                    if sim >= self.settings.recognition.accept_similarity:
                        self._unknowns.append((now, camera_id, uid, vecs))
                        return uid
            self._unknown_seq += 1
            self._unknowns.append((now, camera_id, self._unknown_seq, vecs))
            return self._unknown_seq

    def _housekeeping(self) -> None:
        """Hourly: delete events past the retention period and expired sign-in sessions."""
        from .store import Session as SessionRow

        while not self._stop.wait(5.0):
            try:
                self.purge_events(self.settings.storage.retention_days)
                with self.Session() as db:
                    db.execute(delete(SessionRow).where(SessionRow.expires < time.time()))
                    db.commit()
            except Exception:  # noqa: BLE001
                log.exception("housekeeping failed")
            if self._stop.wait(3600.0):
                break

    def record_event(self, kind: str, camera: "CameraWorker", track_id: int, person_id: int | None,
                     score: float, rule: str = "", snapshot: bytes | None = None) -> int:
        p = self.people.get(person_id) if person_id else None
        with self.Session() as db:
            ev = Event(kind=kind, rule=rule, camera_id=camera.id, camera_name=camera.name,
                       zone_name=camera.zone.name, person_id=person_id, person_name=p.name if p else "",
                       score=float(score), track_id=track_id,
                       snapshot_enc=self.vault.seal(snapshot) if snapshot else None)
            db.add(ev)
            db.commit()
            payload = event_dict(ev)
        payload["category"] = p.category if p else ""
        with self._lock:
            self.event_seq += 1
            payload["seq"] = self.event_seq
            self.events.append(payload)
        return int(payload["id"])

    def update_event(self, event_id: int | None, rule: str | None = None, person_id: int | None = None,
                     score: float | None = None, snapshot: bytes | None = None) -> None:
        """Correct an event while the same sighting goes on (a face showed after all, a name was found)."""
        if event_id is None:
            return
        p = self.people.get(person_id) if person_id else None
        with self.Session() as db:
            ev = db.get(Event, event_id)
            if ev is None:
                return
            if rule:
                ev.rule = rule
            if p is not None:
                ev.person_id, ev.person_name = p.id, p.name
            if score is not None:
                ev.score = float(score)
            if snapshot:
                ev.snapshot_enc = self.vault.seal(snapshot)
            db.commit()
            payload = event_dict(ev)
        payload["category"] = p.category if p else ""
        payload["update"] = True
        with self._lock:
            self.event_seq += 1
            payload["seq"] = self.event_seq
            self.events.append(payload)

    def attendance_seen(self, person: rules.PersonInfo) -> None:
        """A member of staff is in view: move their working day's first and last sighting.

        Written at once when it is the first sighting of the day, then at most once a minute.
        """
        if person.category not in rules.WORKFORCE:
            return
        now = datetime.now()
        with self._lock:
            if now.timestamp() - self._attendance_at.get(person.id, 0.0) < 60.0:
                return
            self._attendance_at[person.id] = now.timestamp()
        day = attendance.work_day(self.shifts.get(person.shift_id) if person.shift_id else None, now).isoformat()
        try:
            with self.Session() as db:
                row = db.scalar(select(AttendanceDay).where(AttendanceDay.person_id == person.id, AttendanceDay.day == day))
                if row is None:
                    db.add(AttendanceDay(person_id=person.id, day=day, first_seen=now, last_seen=now))
                elif not row.manual:  # a day corrected by hand is left as the manager set it
                    if row.first_seen is None or now < row.first_seen:
                        row.first_seen = now
                    if row.last_seen is None or now > row.last_seen:
                        row.last_seen = now
                db.commit()
        except Exception:  # noqa: BLE001 - two cameras seeing the same person at once: the other one wrote it
            log.debug("attendance write skipped", exc_info=True)

    def stats(self) -> dict:
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        since = utcnow() - (datetime.now() - midnight)
        with self.Session() as db:
            def n(*where) -> int:
                return db.scalar(select(func.count()).select_from(Event).where(Event.ts >= since, *where)) or 0
            # A sighting that broke a rule is written once, as the alert: it still counts as recognised or unknown.
            unknown_alert = Event.rule.in_((rules.UNKNOWN_RESTRICTED, rules.UNIDENTIFIED_RESTRICTED, rules.UNKNOWN_PERSON))
            return {
                "in_view": sum(len(w.tracks_out) for w in self.workers.values()),
                "recognized_today": n(Event.person_id.is_not(None), Event.kind.in_(("recognized", "alert"))),
                "unknown_today": n(Event.kind == "unknown") + n(Event.kind == "alert", unknown_alert),
                "alerts_today": n(Event.kind == "alert"),
                "enrolled": db.scalar(select(func.count()).select_from(Person)) or 0,
                "cameras_online": sum(1 for w in self.workers.values() if w.status == "online"),
                "cameras_total": db.scalar(select(func.count()).select_from(Camera)) or 0,
            }

    # -------------------------------------------------------------- cameras
    def sync_cameras(self) -> None:
        """Start, stop or restart workers so they mirror the cameras table."""
        from .pipeline import CameraWorker

        self.refresh_caches()
        with self.Session() as db:
            cams = {c.id: c for c in db.scalars(select(Camera).order_by(Camera.id))}
        # Without a valid licence no camera runs; a licence may also limit how many do.
        limit = self.license.status()["cameras"]
        allowed = [cid for cid, c in cams.items() if c.enabled] if self.licensed else []
        allowed = set(allowed[:limit] if limit else allowed)
        for c in cams.values():
            c.enabled = c.id in allowed
        with self._lock:
            for cid in list(self.workers):
                w, c = self.workers[cid], cams.get(cid)
                if c is None or not c.enabled or c.url != w.url:
                    w.stop()
                    del self.workers[cid]
            for cid, c in cams.items():
                zone = self.zones.get(c.zone_id) if c.zone_id else None
                if cid in self.workers:
                    self.workers[cid].name, self.workers[cid].zone = c.name, zone or rules.ZoneInfo()
                elif c.enabled:
                    self.workers[cid] = CameraWorker(self, cid, c.name, c.url, zone or rules.ZoneInfo())
                    self.workers[cid].start()

    def shutdown(self) -> None:
        self._stop.set()
        try:
            self.license.clock.tick(force=True)
        except Exception:  # noqa: BLE001
            log.exception("could not save the clock mark")
        self.passports.stop()
        workers = list(self.workers.values())
        for w in workers:
            w.stop()
        for w in workers:
            w.join()
        self.workers.clear()

    def purge_events(self, days: int) -> int:
        with self.Session() as db:
            res = db.execute(delete(Event).where(Event.ts < utcnow() - timedelta(days=days)))
            db.commit()
            return res.rowcount or 0


def event_dict(ev: Event) -> dict:
    return {"id": ev.id, "ts": ev.ts.isoformat() + "Z", "kind": ev.kind, "rule": ev.rule,
            "camera_id": ev.camera_id, "camera_name": ev.camera_name, "zone_name": ev.zone_name,
            "person_id": ev.person_id, "person_name": ev.person_name, "score": round(ev.score, 4),
            "track_id": ev.track_id, "has_snapshot": ev.snapshot_enc is not None, "ack_by": ev.ack_by}
