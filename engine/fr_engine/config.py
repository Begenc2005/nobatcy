"""Runtime paths and the user-editable settings (stored in the database)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


def _default_data_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        return Path(base) / "FaceRecognition"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "face-recognition"


@dataclass
class Paths:
    data_dir: Path
    models_dir: Path

    @classmethod
    def from_env(cls) -> "Paths":
        data = Path(os.environ.get("FR_DATA_DIR") or _default_data_dir())
        models = Path(os.environ.get("FR_MODELS_DIR") or data / "models")
        return cls(data_dir=data, models_dir=models)

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "trt_cache").mkdir(exist_ok=True)

    @property
    def db_url(self) -> str:
        return os.environ.get("FR_DB_URL") or f"sqlite:///{(self.data_dir / 'fr.db').as_posix()}"


Profile = Literal["auto", "cpu", "light", "balanced", "ultra"]
SiteMode = Literal["hotel", "market", "bank"]


class DetectionSettings(BaseModel):
    # Boxes under this confidence never start a new person, but still keep an
    # existing track alive (ByteTrack second association).
    person_conf: float = Field(0.50, ge=0.05, le=0.95)
    track_low_conf: float = Field(0.10, ge=0.01, le=0.5)
    track_lost_seconds: float = Field(2.0, ge=0.2, le=30)
    face_conf: float = Field(0.50, ge=0.1, le=0.95)


class RecognitionSettings(BaseModel):
    quality_min: float = Field(0.35, ge=0.0, le=1.0)
    enroll_quality_min: float = Field(0.50, ge=0.0, le=1.0)
    min_good_frames: int = Field(3, ge=1, le=30)
    accept_similarity: float = Field(0.42, ge=0.05, le=0.95)
    margin: float = Field(0.06, ge=0.0, le=0.5)
    unknown_frames: int = Field(6, ge=1, le=60)
    unknown_similarity: float = Field(0.28, ge=0.0, le=0.9)
    recheck_seconds: float = Field(2.0, ge=0.2, le=60)
    fusion_lvface: float = Field(0.55, ge=0.0, le=1.0)
    event_cooldown_seconds: int = Field(60, ge=0, le=3600)
    liveness_on_enroll: bool = True
    liveness_min: float = Field(0.60, ge=0.0, le=1.0)
    # Pairs of different people closer than this are listed in the gallery check.
    lookalike_similarity: float = Field(0.36, ge=0.05, le=0.95)


class RuleSettings(BaseModel):
    alert_unknown_everywhere: bool = False
    # In a restricted zone, someone who could not be identified within this many seconds raises an alert.
    unidentified_alert_seconds: float = Field(3.0, ge=0.5, le=60)
    alert_sound: bool = True


class MarketSettings(BaseModel):
    # Alert when a visitor seen on the sales floor reaches an exit without having been at a checkout.
    exit_rule: bool = True
    visit_minutes: int = Field(180, ge=10, le=1440)
    # Watch sales-floor cameras for a hand that reaches out and then disappears at the body.
    gesture: bool = True
    gesture_sensitivity: Literal["low", "medium", "high"] = "medium"


class PassportSettings(BaseModel):
    serial_port: str = Field("", max_length=120)   # "COM3", "/dev/ttyUSB0"; empty = no serial reader
    serial_baud: int = Field(9600, ge=300, le=921600)
    watch_folder: str = Field("", max_length=500)  # scans saved here by a reader's own software are picked up


class StorageSettings(BaseModel):
    # Events (with their encrypted snapshots) older than this are deleted automatically.
    retention_days: int = Field(30, ge=1, le=3650)


class Settings(BaseModel):
    site_mode: SiteMode = "hotel"
    profile: Profile = "auto"
    detection: DetectionSettings = DetectionSettings()
    recognition: RecognitionSettings = RecognitionSettings()
    rules: RuleSettings = RuleSettings()
    storage: StorageSettings = StorageSettings()
    market: MarketSettings = MarketSettings()
    passport: PassportSettings = PassportSettings()
