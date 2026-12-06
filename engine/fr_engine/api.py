"""HTTP and WebSocket API. Every permission is enforced here, on the server."""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, or_, select

from . import __version__, mrz, rules
from .config import Settings
from .core import Core, EnrollError, event_dict
from .store import (ROLES, ZONE_KINDS, AttendanceDay, Audit, Camera, Event, FaceSample, Person, Session, Shift, User, Zone,
                    hash_password, new_session, user_for_token, utcnow, verify_password)

RANK = {"viewer": 1, "admin": 2, "superadmin": 3}


class SetupIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = ""
    site_mode: str = "hotel"


class LoginIn(BaseModel):
    username: str
    password: str


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = ""
    role: str


class UserPatch(BaseModel):
    display_name: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


class PersonIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=160)
    category: str = ""  # empty: the site's first kind of person (a guest, a customer)
    watchlist: bool = False
    doc_number: str = ""
    nationality: str = ""
    birth_date: str = ""
    sex: str = ""
    room: str = ""
    notes: str = ""
    allowed_zones: list[int] = []
    valid_until: datetime | None = None
    shift_id: int | None = None

    @field_validator("valid_until")
    @classmethod
    def _to_utc(cls, v: datetime | None) -> datetime | None:
        # The console sends local time with its offset; everything is stored and compared in UTC.
        if v is not None and v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v


class CameraIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1)
    enabled: bool = True
    enrollment: bool = False
    zone_id: int | None = None


class ZoneIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    restricted: bool = False
    dwell_limit_s: int = Field(0, ge=0, le=86400)
    kind: str = "normal"

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in ZONE_KINDS:
            raise ValueError("bad_zone_kind")
        return v


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=8, max_length=128)


def create_app(core: Core, ui_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Nobatçy engine", version=__version__, docs_url=None, redoc_url=None)
    # Consoles run from another origin (desktop app, other PCs); auth is a bearer token, not a cookie.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    fails: dict[str, list[float]] = {}
    dummy_hash = hash_password("-")

    # ------------------------------------------------------------- helpers
    def db_dep():
        with core.Session() as db:
            yield db

    def current(authorization: str = Header(default=""), db=Depends(db_dep)) -> User:
        token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
        user = user_for_token(db, token)
        if user is None:
            raise HTTPException(401, "not_authenticated")
        return user

    def need(role: str):
        def dep(user: User = Depends(current)) -> User:
            if RANK[user.role] < RANK[role]:
                raise HTTPException(403, "forbidden")
            return user
        return dep

    viewer, admin, superadmin = need("viewer"), need("admin"), need("superadmin")

    def audit(db, user: User, action: str, detail: str = "") -> None:
        db.add(Audit(username=user.username, action=action, detail=detail))

    def user_out(u: User) -> dict:
        return {"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role,
                "active": u.active, "created_at": u.created_at.isoformat() + "Z"}

    def person_out(p: Person, samples: bool = False) -> dict:
        d = {"id": p.id, "full_name": p.full_name, "category": p.category, "watchlist": p.watchlist,
             "doc_number": p.doc_number, "nationality": p.nationality, "birth_date": p.birth_date,
             "sex": p.sex, "room": p.room, "notes": p.notes, "allowed_zones": p.allowed_zones or [],
             "valid_until": p.valid_until.isoformat() + "Z" if p.valid_until else None,
             "shift_id": p.shift_id, "created_at": p.created_at.isoformat() + "Z"}
        if samples:
            d["samples"] = [{"id": s.id, "quality": round(s.quality, 3), "source": s.source,
                             "created_at": s.created_at.isoformat() + "Z"} for s in p.samples]
        return d

    def camera_out(c: Camera) -> dict:
        w = core.workers.get(c.id)
        return {"id": c.id, "name": c.name, "url": c.url, "enabled": c.enabled, "enrollment": c.enrollment,
                "zone_id": c.zone_id, "status": w.status if w else ("disabled" if not c.enabled else "offline"),
                "fps": round(w.fps, 1) if w else 0.0, "in_view": len(w.tracks_out) if w else 0}

    def decode_image(data: bytes) -> np.ndarray:
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(413, "image_too_large")
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise HTTPException(400, "bad_image")
        return img

    def do_enroll(db, user: User, person_id: int, img: np.ndarray, source: str, force: bool) -> dict:
        try:
            res = core.enroll(person_id, img, source=source, force=force)
        except EnrollError as exc:
            raise HTTPException(422, {"code": exc.code, **exc.extra}) from exc
        audit(db, user, "sample.add", f"person={person_id} source={source} force={force}")
        db.commit()
        return res

    # ---------------------------------------------------- bootstrap & auth
    # ------------------------------------------------------------- licence
    OPEN = ("/api/health", "/api/bootstrap", "/api/license", "/api/tls")
    WHEN_EXPIRED = ("/api/login", "/api/logout", "/api/me", "/api/system/shutdown")

    @app.middleware("http")
    async def licence_gate(request: Request, call_next):
        """Without a valid licence the engine answers only what is needed to install one.

        After a licence has run out, what is stored can still be looked at (reading only), so
        the customer is not locked out of their own records; nothing new is recognised or added.
        """
        path = request.url.path
        if path.startswith("/api/") and not core.licensed and not path.startswith(OPEN):
            reading = core.license.state == "expired" and (request.method == "GET" or path.startswith(WHEN_EXPIRED))
            if not reading and request.method != "OPTIONS":
                return JSONResponse({"detail": "license_required", "license": core.license.state}, status_code=402,
                                    headers={"Access-Control-Allow-Origin": "*"})
        return await call_next(request)

    @app.get("/api/license")
    def license_get():
        return core.license.status()

    @app.post("/api/license")
    def license_post(body: dict):
        """Install a licence. Open to everyone on purpose: only a text signed by the vendor for this computer is accepted."""
        from .license import LicenseError

        try:
            core.license.install(str(body.get("token", ""))[:4000], core.licence_site())
        except LicenseError as exc:
            raise HTTPException(422, f"license_{exc.code}") from exc
        core.license_changed()
        return core.license.status()

    def users_exist() -> bool:
        with core.Session() as db:
            return bool(db.scalar(select(func.count()).select_from(User)))

    @app.get("/api/tls")
    def tls_info():
        """The fingerprint a station compares before it trusts this engine's certificate."""
        if core.tls is None:
            return {"enabled": False}
        return {"enabled": True, "fingerprint": core.tls.fingerprint(), "thumbprint": core.tls.thumbprint()}

    @app.get("/api/tls/ca.cer")
    def tls_ca():
        if core.tls is None:
            raise HTTPException(404, "not_found")
        return Response(core.tls.ca_cert.read_bytes(), media_type="application/pkix-cert",
                        headers={"Content-Disposition": 'attachment; filename="face-recognition-engine.cer"'})

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/bootstrap")
    def bootstrap(db=Depends(db_dep)):
        n = db.scalar(select(func.count()).select_from(User)) or 0
        lic = core.license.status()
        return {"needs_setup": n == 0, "version": __version__, "site_mode": core.settings.site_mode,
                "license": lic["state"], "license_mode": lic["mode"]}

    @app.get("/api/status")
    def status(user: User = Depends(viewer)):
        return {"state": core.state, "error": core.model_error, "reembed": core.reembed_state,
                "profile": core.active_profile}

    @app.post("/api/setup")
    def setup(body: SetupIn, db=Depends(db_dep)):
        """First run only: create the super admin account."""
        if db.scalar(select(func.count()).select_from(User)):
            raise HTTPException(409, "already_set_up")
        if body.site_mode not in rules.SITE_MODES:
            raise HTTPException(422, "bad_site_mode")
        if core.license.status()["mode"] not in ("any", body.site_mode):
            raise HTTPException(422, "license_wrong_mode")
        u = User(username=body.username.strip().lower(), display_name=body.display_name or body.username,
                 pw_hash=hash_password(body.password), role="superadmin")
        db.add(u)
        db.flush()
        token = new_session(db, u.id)
        db.commit()
        s = core.settings.model_copy(update={"site_mode": body.site_mode})
        core.save_settings(s)
        core.license_changed()
        return {"token": token, "user": user_out(u)}

    @app.post("/api/login")
    def login(body: LoginIn, request: Request, db=Depends(db_dep)):
        key = f"{request.client.host if request.client else ''}|{body.username.lower()}"
        recent = [t for t in fails.get(key, []) if time.time() - t < 60]
        if len(recent) >= 5:
            raise HTTPException(429, "too_many_attempts")
        if len(fails) > 10000:  # forget old failures so the table cannot grow without limit
            for k in [k for k, v in fails.items() if not v or time.time() - v[-1] > 60]:
                del fails[k]
        u = db.scalar(select(User).where(User.username == body.username.strip().lower()))
        # An unknown name costs the same time as a wrong password, so names cannot be probed.
        good = verify_password(body.password, u.pw_hash if u else dummy_hash)
        if u is None or not u.active or not good:
            fails[key] = recent + [time.time()]
            raise HTTPException(401, "bad_credentials")
        fails.pop(key, None)
        token = new_session(db, u.id)
        audit(db, u, "login")
        db.commit()
        return {"token": token, "user": user_out(u)}

    @app.post("/api/logout")
    def logout(authorization: str = Header(default=""), user: User = Depends(viewer), db=Depends(db_dep)):
        db.execute(delete(Session).where(Session.token_hash == hashlib.sha256(authorization[7:].encode()).hexdigest()))
        db.commit()
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User = Depends(viewer)):
        return user_out(user)

    @app.get("/api/system/autostart")
    def autostart_get(user: User = Depends(superadmin)):
        from .__main__ import AUTOSTART_OFF

        return {"enabled": not (core.paths.data_dir / AUTOSTART_OFF).exists()}

    @app.put("/api/system/autostart")
    def autostart_set(body: dict, user: User = Depends(superadmin), db=Depends(db_dep)):
        """Whether Windows starts the engine (and with it the cameras) when the computer starts.

        Off: Windows still runs its start-up entry, but the engine leaves at once; opening the
        console starts it. A flag file is used because the start-up entry needs administrator
        rights to change, and the engine runs without them.
        """
        from .__main__ import AUTOSTART_OFF

        flag = core.paths.data_dir / AUTOSTART_OFF
        on = bool(body.get("enabled", True))
        if on:
            flag.unlink(missing_ok=True)
        else:
            flag.write_text("Nobatçy: do not start the engine with Windows\n", encoding="utf-8")
        audit(db, user, "system.autostart", "on" if on else "off")
        db.commit()
        return {"enabled": on}

    @app.post("/api/system/shutdown")
    def system_shutdown(body: dict, request: Request, user: User = Depends(superadmin), db=Depends(db_dep)):
        """Stop the engine: cameras are released and nothing runs until it is started again.

        Only the Super Admin may, and only after typing the account's password again: stopping
        the engine stops the watching for everyone, so a console left signed in is not enough.
        """
        if not verify_password(str(body.get("password", ""))[:200], user.pw_hash):
            audit(db, user, "system.shutdown_refused", "wrong password")
            db.commit()
            raise HTTPException(422, "wrong_password")
        client = request.client.host if request.client else ""
        local = client in ("127.0.0.1", "::1", "localhost")
        audit(db, user, "system.shutdown", "this computer" if local else client)
        db.commit()
        stop = getattr(core, "request_exit", None)
        if stop is not None:
            import threading

            threading.Timer(0.4, stop).start()  # answer first, then stop
        return {"ok": True, "stopping": stop is not None}

    @app.post("/api/me/password")
    def my_password(body: PasswordIn, authorization: str = Header(default=""), user: User = Depends(viewer),
                    db=Depends(db_dep)):
        """Everyone can change their own password; other sign-ins of the account are ended."""
        if not verify_password(body.current, user.pw_hash):
            raise HTTPException(422, "wrong_password")
        u = db.get(User, user.id)
        u.pw_hash = hash_password(body.new)
        mine = hashlib.sha256(authorization[7:].encode()).hexdigest()
        db.execute(delete(Session).where(Session.user_id == u.id, Session.token_hash != mine))
        audit(db, user, "password.change")
        db.commit()
        return {"ok": True}

    @app.get("/api/audit")
    def audit_log(limit: int = 200, before: int | None = None, user: User = Depends(superadmin), db=Depends(db_dep)):
        stmt = select(Audit)
        if before:
            stmt = stmt.where(Audit.id < before)
        return [{"id": a.id, "ts": a.ts.isoformat() + "Z", "username": a.username, "action": a.action, "detail": a.detail}
                for a in db.scalars(stmt.order_by(Audit.id.desc()).limit(min(max(limit, 1), 500)))]

    # ------------------------------------------------ accounts (rank 1 only)
    @app.get("/api/users")
    def users(user: User = Depends(superadmin), db=Depends(db_dep)):
        return [user_out(u) for u in db.scalars(select(User).order_by(User.id))]

    @app.post("/api/users")
    def user_create(body: UserIn, user: User = Depends(superadmin), db=Depends(db_dep)):
        if body.role not in ROLES:
            raise HTTPException(422, "bad_role")
        name = body.username.strip().lower()
        if db.scalar(select(User).where(User.username == name)):
            raise HTTPException(409, "username_taken")
        u = User(username=name, display_name=body.display_name or name, pw_hash=hash_password(body.password),
                 role=body.role)
        db.add(u)
        audit(db, user, "user.create", f"{name} role={body.role}")
        db.commit()
        return user_out(u)

    @app.patch("/api/users/{uid}")
    def user_patch(uid: int, body: UserPatch, user: User = Depends(superadmin), db=Depends(db_dep)):
        u = db.get(User, uid)
        if u is None:
            raise HTTPException(404, "not_found")
        demoting = (body.role is not None and body.role != "superadmin") or body.active is False
        if u.role == "superadmin" and demoting:
            others = db.scalar(select(func.count()).select_from(User).where(
                User.role == "superadmin", User.active.is_(True), User.id != u.id))
            if not others:
                raise HTTPException(409, "last_superadmin")
        if body.role is not None:
            if body.role not in ROLES:
                raise HTTPException(422, "bad_role")
            u.role = body.role
        if body.display_name is not None:
            u.display_name = body.display_name
        if body.active is not None:
            u.active = body.active
        if body.password:
            u.pw_hash = hash_password(body.password)
        if body.password or body.active is False:
            db.execute(delete(Session).where(Session.user_id == u.id))
        audit(db, user, "user.update", u.username)
        db.commit()
        return user_out(u)

    @app.delete("/api/users/{uid}")
    def user_delete(uid: int, user: User = Depends(superadmin), db=Depends(db_dep)):
        u = db.get(User, uid)
        if u is None:
            raise HTTPException(404, "not_found")
        if u.id == user.id:
            raise HTTPException(409, "cannot_delete_self")
        db.execute(delete(Session).where(Session.user_id == u.id))
        db.delete(u)
        audit(db, user, "user.delete", u.username)
        db.commit()
        return {"ok": True}

    # --------------------------------------------------------------- people
    @app.get("/api/persons")
    def persons(q: str = "", category: str = "", limit: int = 200, offset: int = 0,
                user: User = Depends(viewer), db=Depends(db_dep)):
        stmt = select(Person)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Person.full_name.ilike(like), Person.doc_number.ilike(like), Person.room.ilike(like)))
        if category:
            stmt = stmt.where(Person.category == category)
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(stmt.order_by(Person.full_name).limit(min(limit, 500)).offset(offset)).all()
        counts = dict(db.execute(select(FaceSample.person_id, func.count()).group_by(FaceSample.person_id)).all())
        first = dict(db.execute(select(FaceSample.person_id, func.min(FaceSample.id)).group_by(FaceSample.person_id)).all())
        return {"total": total, "items": [{**person_out(p), "sample_count": counts.get(p.id, 0),
                                           "face_sample_id": first.get(p.id)} for p in rows]}

    def check_person(body: PersonIn, db, current: str | None = None) -> None:
        # Each kind of site keeps its own kinds of people; one already stored under another kind may keep it.
        if not body.category:
            body.category = rules.categories_for(core.settings.site_mode)[0]
        if body.category not in rules.categories_for(core.settings.site_mode) and body.category != current:
            raise HTTPException(422, "bad_category")
        if body.shift_id is not None and db.get(Shift, body.shift_id) is None:
            raise HTTPException(422, "bad_shift")
        if body.category not in rules.WORKFORCE:
            body.shift_id = None

    @app.post("/api/persons")
    def person_create(body: PersonIn, user: User = Depends(admin), db=Depends(db_dep)):
        check_person(body, db)
        p = Person(**body.model_dump(), created_by=user.id)
        db.add(p)
        audit(db, user, "person.create", body.full_name)
        db.commit()
        core.refresh_caches()
        return person_out(p, samples=True)

    @app.get("/api/persons/{pid}")
    def person_get(pid: int, user: User = Depends(viewer), db=Depends(db_dep)):
        p = db.get(Person, pid)
        if p is None:
            raise HTTPException(404, "not_found")
        return person_out(p, samples=True)

    @app.patch("/api/persons/{pid}")
    def person_patch(pid: int, body: PersonIn, user: User = Depends(admin), db=Depends(db_dep)):
        p = db.get(Person, pid)
        if p is None:
            raise HTTPException(404, "not_found")
        check_person(body, db, p.category)
        for k, v in body.model_dump().items():
            setattr(p, k, v)
        audit(db, user, "person.update", p.full_name)
        db.commit()
        core.refresh_caches()
        return person_out(p, samples=True)

    @app.delete("/api/persons/{pid}")
    def person_delete(pid: int, user: User = Depends(admin), db=Depends(db_dep)):
        p = db.get(Person, pid)
        if p is None:
            raise HTTPException(404, "not_found")
        audit(db, user, "person.delete", p.full_name)
        db.delete(p)
        db.commit()
        core.gallery.remove_person(pid)
        core.refresh_caches()
        return {"ok": True}

    @app.post("/api/persons/{pid}/samples")
    async def sample_add(pid: int, file: UploadFile = File(...), source: str = Form("upload"),
                         force: bool = Form(False), user: User = Depends(admin), db=Depends(db_dep)):
        img = decode_image(await file.read())
        src = source if source in ("webcam", "upload", "passport") else "upload"
        return await asyncio.to_thread(do_enroll, db, user, pid, img, src, force)

    @app.post("/api/persons/{pid}/samples/from-camera")
    def sample_from_camera(pid: int, camera_id: int, force: bool = False,
                           user: User = Depends(admin), db=Depends(db_dep)):
        w = core.workers.get(camera_id)
        frame = w.raw_frame() if w else None
        if frame is None:
            raise HTTPException(409, "camera_offline")
        return do_enroll(db, user, pid, frame, "camera", force)

    @app.delete("/api/samples/{sid}")
    def sample_delete(sid: int, user: User = Depends(admin), db=Depends(db_dep)):
        s = db.get(FaceSample, sid)
        if s is None:
            raise HTTPException(404, "not_found")
        audit(db, user, "sample.delete", f"person={s.person_id}")
        db.delete(s)
        db.commit()
        core.gallery.remove_sample(sid)
        return {"ok": True}

    @app.get("/api/samples/{sid}/image")
    def sample_image(sid: int, user: User = Depends(viewer), db=Depends(db_dep)):
        s = db.get(FaceSample, sid)
        if s is None:
            raise HTTPException(404, "not_found")
        return Response(core.vault.open(s.image_enc), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/mrz/parse")
    def mrz_parse(body: dict, user: User = Depends(admin)):
        return mrz.parse(str(body.get("text", ""))[:2000])

    # ------------------------------------------------------------ passports
    @app.post("/api/passport/read")
    async def passport_read(file: UploadFile = File(...), user: User = Depends(admin)):
        """Read the MRZ from a picture of a passport or ID card (any camera, scanner or full-page reader)."""
        img = decode_image(await file.read())
        return await asyncio.to_thread(core.passports.read_image, img, "picture")

    @app.get("/api/passport/reads/{rid}/image.jpg")
    def passport_image(rid: int, user: User = Depends(admin)):
        item = core.passports.get(rid)
        if item is None or item["image"] is None:
            raise HTTPException(404, "not_found")
        return Response(item["image"], media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/persons/{pid}/samples/from-passport")
    def sample_from_passport(pid: int, read_id: int, force: bool = False,
                             user: User = Depends(admin), db=Depends(db_dep)):
        """Use the portrait printed in a passport that was just read as a face sample."""
        item = core.passports.get(read_id)
        if item is None or item["image"] is None:
            raise HTTPException(404, "not_found")
        return do_enroll(db, user, pid, decode_image(item["image"]), "passport", force)

    @app.get("/api/passport/status")
    def passport_status(user: User = Depends(admin)):
        from .readers import serial_ports
        return {"ports": serial_ports(), **core.passports.status}

    # -------------------------------------------------------- cameras, zones
    @app.get("/api/cameras")
    def cameras(user: User = Depends(viewer), db=Depends(db_dep)):
        rows = db.scalars(select(Camera).order_by(Camera.id)).all()
        out = [camera_out(c) for c in rows]
        if RANK[user.role] < RANK["admin"]:
            for c in out:
                c["url"] = ""  # stream addresses can contain camera passwords
        return out

    @app.post("/api/cameras")
    def camera_create(body: CameraIn, user: User = Depends(admin), db=Depends(db_dep)):
        limit = core.license.status()["cameras"]
        if limit and body.enabled and db.scalar(select(func.count()).select_from(Camera).where(Camera.enabled)) >= limit:
            raise HTTPException(409, "camera_limit")
        c = Camera(**body.model_dump())
        db.add(c)
        audit(db, user, "camera.create", body.name)
        db.commit()
        core.sync_cameras()
        return camera_out(c)

    @app.patch("/api/cameras/{cid}")
    def camera_patch(cid: int, body: CameraIn, user: User = Depends(admin), db=Depends(db_dep)):
        c = db.get(Camera, cid)
        if c is None:
            raise HTTPException(404, "not_found")
        for k, v in body.model_dump().items():
            setattr(c, k, v)
        audit(db, user, "camera.update", c.name)
        db.commit()
        core.sync_cameras()
        return camera_out(c)

    @app.delete("/api/cameras/{cid}")
    def camera_delete(cid: int, user: User = Depends(admin), db=Depends(db_dep)):
        c = db.get(Camera, cid)
        if c is None:
            raise HTTPException(404, "not_found")
        audit(db, user, "camera.delete", c.name)
        db.delete(c)
        db.commit()
        core.sync_cameras()
        return {"ok": True}

    @app.post("/api/cameras/test")
    def camera_test(body: dict, user: User = Depends(admin)):
        from .pipeline import open_capture

        cap = open_capture(str(body.get("url", "")))
        try:
            ok, frame = cap.read() if cap.isOpened() else (False, None)
            return {"ok": bool(ok), "width": int(frame.shape[1]) if ok else 0, "height": int(frame.shape[0]) if ok else 0}
        finally:
            cap.release()

    @app.get("/api/cameras/{cid}/snapshot.jpg")
    def camera_snapshot(cid: int, user: User = Depends(viewer)):
        w = core.workers.get(cid)
        frame = w.raw_frame() if w else None
        if frame is None:
            raise HTTPException(409, "camera_offline")
        return Response(cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), media_type="image/jpeg")

    @app.get("/api/zones")
    def zones(user: User = Depends(viewer), db=Depends(db_dep)):
        return [{"id": z.id, "name": z.name, "restricted": z.restricted, "dwell_limit_s": z.dwell_limit_s,
                 "kind": z.kind or "normal"} for z in db.scalars(select(Zone).order_by(Zone.id))]

    def zone_checked(body: ZoneIn) -> ZoneIn:
        """A hotel has hotel zones and a market has market zones."""
        if body.kind not in rules.kinds_for(core.settings.site_mode):
            raise HTTPException(422, "bad_zone_kind")
        return body

    @app.post("/api/zones")
    def zone_create(body: ZoneIn, user: User = Depends(admin), db=Depends(db_dep)):
        zone_checked(body)
        z = Zone(**body.model_dump())
        db.add(z)
        audit(db, user, "zone.create", body.name)
        db.commit()
        core.sync_cameras()
        return {"id": z.id, **body.model_dump()}

    @app.patch("/api/zones/{zid}")
    def zone_patch(zid: int, body: ZoneIn, user: User = Depends(admin), db=Depends(db_dep)):
        z = db.get(Zone, zid)
        if z is None:
            raise HTTPException(404, "not_found")
        zone_checked(body)
        for k, v in body.model_dump().items():
            setattr(z, k, v)
        audit(db, user, "zone.update", z.name)
        db.commit()
        core.sync_cameras()
        return {"id": z.id, **body.model_dump()}

    @app.delete("/api/zones/{zid}")
    def zone_delete(zid: int, user: User = Depends(admin), db=Depends(db_dep)):
        z = db.get(Zone, zid)
        if z is None:
            raise HTTPException(404, "not_found")
        audit(db, user, "zone.delete", z.name)
        db.delete(z)
        db.commit()
        core.sync_cameras()
        return {"ok": True}

    # --------------------------------------------------------------- events
    @app.get("/api/events")
    def events(kind: str = "", status: str = "", person_id: int | None = None, camera_id: int | None = None,
               before: int | None = None, limit: int = 100, user: User = Depends(viewer), db=Depends(db_dep)):
        stmt = select(Event)
        if kind:
            stmt = stmt.where(Event.kind == kind)
        # "open": an alert or an unknown person nobody has dealt with yet; "done": one somebody marked as dealt with
        if status == "open":
            stmt = stmt.where(Event.kind != "recognized", Event.ack_by == "")
        elif status == "done":
            stmt = stmt.where(Event.ack_by != "")
        if person_id:
            stmt = stmt.where(Event.person_id == person_id)
        if camera_id:
            stmt = stmt.where(Event.camera_id == camera_id)
        if before:
            stmt = stmt.where(Event.id < before)
        return [event_dict(e) for e in db.scalars(stmt.order_by(Event.id.desc()).limit(min(limit, 500)))]

    @app.get("/api/events/{eid}/snapshot.jpg")
    def event_snapshot(eid: int, user: User = Depends(viewer), db=Depends(db_dep)):
        e = db.get(Event, eid)
        if e is None or e.snapshot_enc is None:
            raise HTTPException(404, "not_found")
        return Response(core.vault.open(e.snapshot_enc), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/events/{eid}/ack")
    def event_ack(eid: int, user: User = Depends(admin), db=Depends(db_dep)):
        e = db.get(Event, eid)
        if e is None:
            raise HTTPException(404, "not_found")
        e.ack_by = user.username
        audit(db, user, "event.ack", f"#{e.id} {e.rule or e.kind} {e.person_name}".strip())
        db.commit()
        return event_dict(e)

    @app.get("/api/stats")
    def stats(user: User = Depends(viewer)):
        return core.stats()

    # ------------------------------------------------------ settings, engine
    # ------------------------------------------------------------ attendance
    from . import attendance as att

    def shift_out(x: Shift) -> dict:
        return {"id": x.id, "name": x.name, "start": x.start, "end": x.end, "days": x.days,
                "grace_min": x.grace_min, "break_min": x.break_min}

    def shift_in(body: dict, x: Shift) -> Shift:
        name = str(body.get("name", "")).strip()[:60]
        start, end, days = str(body.get("start", "")), str(body.get("end", "")), str(body.get("days", ""))
        if not name or not att.valid_hhmm(start) or not att.valid_hhmm(end) or len(days) != 7 or set(days) - {"0", "1"}:
            raise HTTPException(422, "bad_shift")
        x.name, x.start, x.end, x.days = name, start, end, days
        x.grace_min = max(0, min(240, int(body.get("grace_min", 10) or 0)))
        x.break_min = max(0, min(int(att.ShiftInfo(0, "", start, end).length_min) - 1, int(body.get("break_min", 0) or 0)))
        return x

    @app.get("/api/shifts")
    def shifts(user: User = Depends(viewer), db=Depends(db_dep)):
        return [shift_out(x) for x in db.scalars(select(Shift).order_by(Shift.start, Shift.name))]

    @app.post("/api/shifts")
    def shift_create(body: dict, user: User = Depends(admin), db=Depends(db_dep)):
        x = shift_in(body, Shift())
        db.add(x)
        audit(db, user, "shift.create", f"{x.name} {x.start}-{x.end}")
        db.commit()
        core.refresh_caches()
        return shift_out(x)

    @app.put("/api/shifts/{sid}")
    def shift_update(sid: int, body: dict, user: User = Depends(admin), db=Depends(db_dep)):
        x = db.get(Shift, sid)
        if x is None:
            raise HTTPException(404, "not_found")
        shift_in(body, x)
        audit(db, user, "shift.update", f"{x.name} {x.start}-{x.end}")
        db.commit()
        core.refresh_caches()
        return shift_out(x)

    @app.delete("/api/shifts/{sid}")
    def shift_delete(sid: int, user: User = Depends(admin), db=Depends(db_dep)):
        x = db.get(Shift, sid)
        if x is None:
            raise HTTPException(404, "not_found")
        for p in db.scalars(select(Person).where(Person.shift_id == sid)):
            p.shift_id = None
        audit(db, user, "shift.delete", x.name)
        db.delete(x)
        db.commit()
        core.refresh_caches()
        return {"ok": True}

    def month_of(month: str) -> str:
        if not month:
            return datetime.now().strftime("%Y-%m")
        try:
            y, m = (int(v) for v in month.split("-"))
            if not (2000 <= y <= 2100 and 1 <= m <= 12):
                raise ValueError
        except ValueError:
            raise HTTPException(422, "bad_month") from None
        return f"{y:04d}-{m:02d}"

    def workforce_month(db, month: str, pid: int | None = None) -> list[tuple[Person, att.ShiftInfo | None, att.Summary]]:
        stmt = select(Person).where(Person.category.in_(rules.WORKFORCE)).order_by(Person.full_name)
        if pid is not None:
            stmt = select(Person).where(Person.id == pid)
        people = db.scalars(stmt).all()
        rows = db.scalars(select(AttendanceDay).where(AttendanceDay.day.like(f"{month}-%"),
                                                      AttendanceDay.person_id.in_([p.id for p in people]))).all()
        by: dict[int, dict[str, AttendanceDay]] = {}
        for r in rows:
            by.setdefault(r.person_id, {})[r.day] = r
        now = datetime.now()
        offset = datetime.now() - utcnow()  # persons' created_at is stored in UTC
        out = []
        for p in people:
            shift = core.shifts.get(p.shift_id) if p.shift_id else None
            since = (p.created_at + offset).date() if p.created_at else None
            out.append((p, shift, att.summarize(month, shift, by.get(p.id, {}), now, since)))
        return out

    @app.get("/api/attendance")
    def attendance_month(month: str = "", user: User = Depends(admin), db=Depends(db_dep)):
        month = month_of(month)
        return {"month": month, "people": [
            {"person_id": p.id, "name": p.full_name, "category": p.category, "shift_id": p.shift_id,
             "shift": shift.name if shift else "", **s.totals()} for p, shift, s in workforce_month(db, month)]}

    @app.get("/api/attendance/{pid}")
    def attendance_person(pid: int, month: str = "", user: User = Depends(admin), db=Depends(db_dep)):
        month = month_of(month)
        found = workforce_month(db, month, pid)
        if not found:
            raise HTTPException(404, "not_found")
        p, shift, s = found[0]
        return {"month": month, "person_id": p.id, "name": p.full_name, "shift": shift_out_info(shift),
                "totals": s.totals(), "days": [vars(r) for r in s.days]}

    def shift_out_info(shift: att.ShiftInfo | None) -> dict | None:
        return None if shift is None else {"id": shift.id, "name": shift.name, "start": shift.start, "end": shift.end,
                                           "days": shift.days, "grace_min": shift.grace_min, "break_min": shift.break_min}

    @app.put("/api/attendance/{pid}/{day}")
    def attendance_edit(pid: int, day: str, body: dict, user: User = Depends(admin), db=Depends(db_dep)):
        """Correct one working day by hand: arrival and leaving times, or leave / sick / holiday."""
        p = db.get(Person, pid)
        if p is None:
            raise HTTPException(404, "not_found")
        try:
            d = datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(422, "bad_day") from None
        row = db.scalar(select(AttendanceDay).where(AttendanceDay.person_id == pid, AttendanceDay.day == day))
        if body.get("reset"):
            if row is not None:
                db.delete(row)
            audit(db, user, "attendance.reset", f"{p.full_name} {day}")
            db.commit()
            return {"ok": True}
        first, last = str(body.get("first", "") or ""), str(body.get("last", "") or "")
        status = str(body.get("status", "") or "")
        if (first and not att.valid_hhmm(first)) or (last and not att.valid_hhmm(last)) or (last and not first) \
                or status not in ("",) + att.LEAVE_STATUSES:
            raise HTTPException(422, "bad_time")
        shift = core.shifts.get(p.shift_id) if p.shift_id else None
        def at(hhmm: str) -> datetime:
            t = d.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]))
            # A time before the working day began belongs to the next calendar day (a night shift).
            return t if att.minutes(hhmm) >= att.day_start_min(shift) or att.day_start_min(shift) == 0 else t + timedelta(days=1)
        f = at(first) if first else None
        la = at(last) if last else None
        if f is not None and la is not None and la < f:
            la += timedelta(days=1)
        if row is None:
            row = AttendanceDay(person_id=pid, day=day)
            db.add(row)
        row.first_seen, row.last_seen, row.status = f, la, status
        row.note, row.manual, row.edited_by = str(body.get("note", ""))[:200], True, user.username
        audit(db, user, "attendance.edit", f"{p.full_name} {day} {first}-{last} {status}".strip())
        db.commit()
        return {"ok": True}

    @app.get("/api/attendance.xlsx")
    def attendance_xlsx(month: str = "", lang: str = "en", user: User = Depends(admin), db=Depends(db_dep)):
        month = month_of(month)
        data = att.workbook(month, [(p.full_name, s_.name if s_ else "", s) for p, s_, s in workforce_month(db, month)], lang)
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="attendance-{month}.xlsx"',
                                 "Cache-Control": "no-store"})

    @app.get("/api/settings")
    def settings_get(user: User = Depends(viewer)):
        return core.settings.model_dump()

    @app.get("/api/settings/defaults")
    def settings_defaults(user: User = Depends(viewer)):
        """The values the engine ships with: what the console offers as "recommended"."""
        return Settings().model_dump()

    @app.put("/api/settings")
    def settings_put(body: Settings, user: User = Depends(admin), db=Depends(db_dep)):
        # Hotel or market is decided once, when the system is set up. Zones, rules and people are
        # built on that choice, so it cannot be changed afterwards.
        if body.site_mode != core.settings.site_mode:
            raise HTTPException(409, "mode_locked")
        core.save_settings(body)
        audit(db, user, "settings.update")
        db.commit()
        return core.settings.model_dump()

    @app.get("/api/engine")
    def engine(user: User = Depends(viewer)):
        from . import models as m
        from . import nvidia_runtime, probe

        def info(obj, file):
            name = Path(file).name if file else ""
            return {"file": file, "provider": obj.sess.get_providers()[0].replace("ExecutionProvider", "") if obj else "",
                    "report": m.REPORT.get(name, [])}

        files = core.model_files
        recs = files.get("recognizers") or []
        return {
            "version": __version__, "hardware": core.hw.to_dict(), "profile": core.settings.profile,
            "active_profile": core.active_profile, "ready": core.ready, "state": core.state, "error": core.model_error,
            "models": {
                "person": info(core.person, files.get("person")),
                "face": info(core.face, files.get("face")),
                "recognizers": [{**info(e, recs[i] if i < len(recs) else ""), "tag": e.tag}
                                for i, e in enumerate(core.embedders)],
                "liveness": bool(core.spoof), "flip_tta": core.flip_tta,
            },
            "features": {"pose": core.pose is not None, "passport_pictures": not core._ocr_failed},
            "nvidia_runtime": nvidia_runtime.STATUS,
            "provider_tests": list(probe.RESULTS.values()),
            "reembed": core.reembed_state,
            "cameras": [{"id": w.id, "name": w.name, "status": w.status, "fps": round(w.fps, 1)}
                        for w in list(core.workers.values())],
        }

    @app.get("/api/engine/gallery-check")
    def gallery_check(user: User = Depends(admin)):
        return core.gallery_check()

    # ----------------------------------------------------------- websockets
    def token_user(token: str) -> User | None:
        with core.Session() as db:
            return user_for_token(db, token)

    async def ws_auth(ws: WebSocket) -> tuple[User, str] | None:
        await ws.accept()
        try:
            first = await asyncio.wait_for(ws.receive_json(), timeout=10)
            token = str(first.get("token", ""))
        except Exception:  # noqa: BLE001
            await ws.close(4401)
            return None
        user = await asyncio.to_thread(token_user, token)
        if user is None:
            await ws.close(4401)
            return None
        return user, token

    async def still_signed_in(ws: WebSocket, token: str) -> bool:
        """A stream must end when the sign-in ends (sign-out, expiry, account disabled)."""
        if await asyncio.to_thread(token_user, token) is None:
            await ws.close(4401)
            return False
        return True

    @app.websocket("/api/ws/live/{cid}")
    async def ws_live(ws: WebSocket, cid: int):
        auth = await ws_auth(ws)
        if auth is None:
            return
        worker, last, sent, checked = None, -1, 0.0, time.time()
        try:
            while True:
                if not core.licensed:
                    await ws.close(4402)
                    break
                now = time.time()
                if now - checked > 30:
                    checked = now
                    if not await still_signed_in(ws, auth[1]):
                        break
                w = core.workers.get(cid)
                if w is not worker:
                    if worker:
                        worker.viewers -= 1
                    worker, last = w, -1
                    if worker:
                        worker.viewers += 1
                if worker is None:
                    await ws.send_bytes(b"\x00\x00\x00\x14" + b'{"status":"offline"}')
                    await asyncio.sleep(1.0)
                elif worker.seq != last:
                    last, sent = worker.seq, now
                    await ws.send_bytes(worker.packet())
                    await asyncio.sleep(0.03)
                elif now - sent > 1.0:
                    # No new frame (camera offline): still report the state. Sending is also the only
                    # way to notice that the console has gone, so the stream is released.
                    sent = now
                    await ws.send_bytes(worker.packet(image=False))
                else:
                    await asyncio.sleep(0.02)
        except Exception:  # noqa: BLE001 - client went away
            pass
        finally:
            if worker:
                worker.viewers -= 1

    @app.websocket("/api/ws/events")
    async def ws_events(ws: WebSocket):
        auth = await ws_auth(ws)
        if auth is None:
            return
        last, tick, checked = core.event_seq, 0.0, time.time()
        passports, may_enroll = core.passports.seq, RANK[auth[0].role] >= RANK["admin"]
        try:
            while True:
                fresh = [e for e in list(core.events) if e["seq"] > last]
                for e in fresh:
                    last = e["seq"]
                    await ws.send_json({"type": "event", "event": e})
                if may_enroll and core.passports.seq != passports:
                    for r in core.passports.since(passports):
                        passports = r["id"]
                        if r["source"] != "picture":  # a picture's result already went to the console that sent it
                            await ws.send_json({"type": "passport", "read": r})
                    passports = core.passports.seq
                if time.time() - checked > 30:
                    checked = time.time()
                    if not await still_signed_in(ws, auth[1]):
                        break
                if time.time() - tick > 2.0:
                    tick = time.time()
                    stats = await asyncio.to_thread(core.stats)
                    lic = core.license.status()
                    await ws.send_json({"type": "stats", "stats": stats, "reembed": core.reembed_state,
                                        "state": core.state, "error": core.model_error,
                                        "license": {k: lic[k] for k in ("state", "days_left", "warn", "expires")}})
                await asyncio.sleep(0.25)
        except Exception:  # noqa: BLE001
            pass

    ui = ui_dir or (Path(os.environ["FR_UI_DIR"]) if os.environ.get("FR_UI_DIR") else None)
    if ui and ui.is_dir():
        app.mount("/", StaticFiles(directory=str(ui), html=True), name="ui")
    return app
