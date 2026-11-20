"""Database schema, encryption at rest, passwords and sessions."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint,
                        create_engine, event, inspect, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

ROLES = ("superadmin", "admin", "viewer")
ZONE_KINDS = ("normal", "sales", "checkout", "exit", "guests", "vip", "staff", "vault")  # every kind of every site (rules.kinds_for)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    pw_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Session(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires: Mapped[float] = mapped_column(Float)


class Zone(Base):
    __tablename__ = "zones"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    restricted: Mapped[bool] = mapped_column(Boolean, default=False)
    dwell_limit_s: Mapped[int] = mapped_column(Integer, default=0)  # 0 = no dwell rule
    # What the cameras of this zone look at; the market rules follow a visitor from one kind to the next.
    kind: Mapped[str] = mapped_column(String(16), default="normal")  # see rules.MARKET_KINDS / rules.HOTEL_KINDS


class Camera(Base):
    __tablename__ = "cameras"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(Text)  # rtsp://, http://, file path, or a local index like "0"
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    enrollment: Mapped[bool] = mapped_column(Boolean, default=False)  # assigned for enrolling people
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zones.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Person(Base):
    __tablename__ = "persons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(160), index=True)
    category: Mapped[str] = mapped_column(String(16), default="guest")
    watchlist: Mapped[bool] = mapped_column(Boolean, default=False)
    doc_number: Mapped[str] = mapped_column(String(64), default="")
    nationality: Mapped[str] = mapped_column(String(8), default="")
    birth_date: Mapped[str] = mapped_column(String(10), default="")
    sex: Mapped[str] = mapped_column(String(1), default="")
    room: Mapped[str] = mapped_column(String(32), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    allowed_zones: Mapped[list] = mapped_column(JSON, default=list)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    shift_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # staff: the shift they are expected to work
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    samples: Mapped[list["FaceSample"]] = relationship(back_populates="person", cascade="all, delete-orphan")


class Shift(Base):
    """A working shift staff are expected to keep, e.g. 08:00-17:00 Monday to Friday, or a night 20:00-08:00."""
    __tablename__ = "shifts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    start: Mapped[str] = mapped_column(String(5), default="09:00")  # local time, HH:MM
    end: Mapped[str] = mapped_column(String(5), default="18:00")    # earlier than start: the shift ends the next day
    days: Mapped[str] = mapped_column(String(7), default="1111100")  # Monday..Sunday, 1 = a working day
    grace_min: Mapped[int] = mapped_column(Integer, default=10)     # this late or early still counts as on time
    break_min: Mapped[int] = mapped_column(Integer, default=60)     # unpaid break inside the shift


class AttendanceDay(Base):
    """One member of staff on one working day: first and last time a camera recognised them.

    Kept apart from events (which are deleted after the retention period) so monthly reports
    stay complete. A manager can correct a day by hand or mark it as leave.
    """
    __tablename__ = "attendance"
    __table_args__ = (UniqueConstraint("person_id", "day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # the working day, YYYY-MM-DD (a night shift belongs to the evening it began)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # local time
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="")  # "" | leave | sick | holiday
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # times typed in by a manager
    note: Mapped[str] = mapped_column(String(200), default="")
    edited_by: Mapped[str] = mapped_column(String(64), default="")


class FaceSample(Base):
    __tablename__ = "face_samples"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    image_enc: Mapped[bytes] = mapped_column(LargeBinary)  # encrypted lossless PNG, aligned 112x112
    quality: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(16), default="upload")  # webcam | upload | camera | passport
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    person: Mapped[Person] = relationship(back_populates="samples")
    embeddings: Mapped[list["Embedding"]] = relationship(cascade="all, delete-orphan")


class Embedding(Base):
    __tablename__ = "embeddings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sample_id: Mapped[int] = mapped_column(ForeignKey("face_samples.id", ondelete="CASCADE"), index=True)
    model_tag: Mapped[str] = mapped_column(String(64), index=True)  # never empty: untagged vectors are not trusted
    vector_enc: Mapped[bytes] = mapped_column(LargeBinary)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # recognized | unknown | alert
    rule: Mapped[str] = mapped_column(String(32), default="")
    camera_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    camera_name: Mapped[str] = mapped_column(String(120), default="")
    zone_name: Mapped[str] = mapped_column(String(120), default="")
    person_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    person_name: Mapped[str] = mapped_column(String(160), default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    track_id: Mapped[int] = mapped_column(Integer, default=0)
    snapshot_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ack_by: Mapped[str] = mapped_column(String(64), default="")


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    username: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text, default="")


def open_db(url: str):
    engine = create_engine(url, future=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragma(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _add_missing_columns(engine) -> None:
    """A database made by an older version gains the columns newer versions added, with their defaults."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
                value = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                if isinstance(value, bool):
                    ddl += f" DEFAULT {int(value)}"
                elif isinstance(value, (int, float)):
                    ddl += f" DEFAULT {value}"
                elif isinstance(value, str):
                    ddl += " DEFAULT '" + value.replace("'", "''") + "'"
                conn.execute(text(ddl))


# ---------------------------------------------------------------- encryption
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Wrap the master key with Windows DPAPI (machine scope) so the key file alone is useless elsewhere."""
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = _Blob(len(data), buf), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x4, ctypes.byref(dst)):
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        kernel32.LocalFree(dst.pbData)


class Vault:
    """AES-256-GCM for face images, snapshots and embeddings."""

    def __init__(self, data_dir: Path):
        path = data_dir / "master.key"
        if path.exists():
            raw = base64.b64decode(path.read_bytes())
            key = _dpapi(raw, False) if os.name == "nt" else raw
        else:
            key = AESGCM.generate_key(256)
            raw = _dpapi(key, True) if os.name == "nt" else key
            path.write_bytes(base64.b64encode(raw))
            if os.name != "nt":
                os.chmod(path, 0o600)
        self._aes = AESGCM(key)

    def seal(self, data: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self._aes.encrypt(nonce, data, None)

    def open(self, blob: bytes) -> bytes:
        return self._aes.decrypt(blob[:12], blob[12:], None)


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=128 * 1024 * 1024, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_b64, dk_b64 = stored.split("$")
        salt, dk = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        test = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=128 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(dk, test)
    except Exception:  # noqa: BLE001
        return False


SESSION_HOURS = 12


def new_session(db, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.add(Session(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user_id,
                   expires=time.time() + SESSION_HOURS * 3600))
    return token


def user_for_token(db, token: str) -> User | None:
    if not token:
        return None
    s = db.get(Session, hashlib.sha256(token.encode()).hexdigest())
    if s is None or s.expires < time.time():
        return None
    u = db.get(User, s.user_id)
    return u if u and u.active else None
