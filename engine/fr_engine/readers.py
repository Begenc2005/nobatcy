"""Passport readers.

Readers differ in how they hand over what they read, so every generic way is supported:

* keyboard readers type the MRZ - the console catches that itself;
* serial readers (a COM port, also USB "virtual COM") send the MRZ as text - read here;
* full-page readers and scanners save a picture - their folder is watched here and the
  MRZ is read from the picture; the console can also send a picture from any camera.

Whatever arrives is published as a "passport read"; the consoles of admins show it and
fill the new-person form with it.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from . import mrz

log = logging.getLogger(__name__)
IMAGES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
KEEP_SECONDS = 900


def serial_ports() -> list[dict]:
    try:
        from serial.tools import list_ports
    except Exception:  # noqa: BLE001 - pyserial missing
        return []
    return [{"port": p.device, "name": p.description or p.device} for p in sorted(list_ports.comports())]


class PassportHub:
    def __init__(self, core):
        self.core = core
        self.reads: deque[dict] = deque(maxlen=12)
        self.seq = 0
        self.status = {"serial": {"state": "off", "error": ""}, "folder": {"state": "off", "error": ""}}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # --------------------------------------------------------------- reads
    def publish(self, fields: dict, source: str, image: np.ndarray | None = None) -> dict:
        """Remember one read (for a few minutes, in memory only) and announce it."""
        face = False
        if image is not None and self.core.face is not None:
            try:
                boxes, _, _ = self.core.face(image, conf=self.core.settings.detection.face_conf, size=640)
                face = len(boxes) > 0
            except Exception:  # noqa: BLE001
                log.exception("face search on a document failed")
        # Kept compressed: a dozen full-size scans would otherwise take hundreds of megabytes.
        jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes() if image is not None else None
        with self._lock:
            self.seq += 1
            item = {"id": self.seq, "ts": time.time(), "source": source, "fields": fields, "face": face, "image": jpeg}
            self.reads.append(item)
            while self.reads and time.time() - self.reads[0]["ts"] > KEEP_SECONDS:
                self.reads.popleft()
        return self.public(item)

    @staticmethod
    def public(item: dict) -> dict:
        return {"id": item["id"], "source": item["source"], "face": item["face"],
                "has_image": item["image"] is not None, **item["fields"]}

    def get(self, read_id: int) -> dict | None:
        with self._lock:
            for item in self.reads:
                if item["id"] == read_id and time.time() - item["ts"] <= KEEP_SECONDS:
                    return item
        return None

    def since(self, seq: int) -> list[dict]:
        with self._lock:
            return [self.public(i) for i in self.reads if i["id"] > seq]

    def read_image(self, image: np.ndarray, source: str) -> dict:
        ocr = self.core.mrz_reader()
        if ocr is None:
            return {"ok": False, "valid": False, "error": "ocr_unavailable"}
        fields = ocr.read(image)
        if not fields.get("ok"):
            return fields
        return self.publish(fields, source, image)

    # -------------------------------------------------------------- devices
    def restart(self) -> None:
        """(Re)start the device threads after the settings changed."""
        self.stop()
        self._stop = threading.Event()
        cfg = self.core.settings.passport
        self.status = {"serial": {"state": "off", "error": ""}, "folder": {"state": "off", "error": ""}}
        if cfg.serial_port.strip():
            self._threads.append(threading.Thread(target=self._serial, args=(cfg.serial_port.strip(), cfg.serial_baud, self._stop),
                                                  daemon=True, name="passport-serial"))
        if cfg.watch_folder.strip():
            self._threads.append(threading.Thread(target=self._folder, args=(Path(cfg.watch_folder.strip()), self._stop),
                                                  daemon=True, name="passport-folder"))
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(3.0)
        self._threads = []

    def _serial(self, port: str, baud: int, stop: threading.Event) -> None:
        st = self.status["serial"]
        try:
            import serial
        except Exception:  # noqa: BLE001
            st.update(state="error", error="pyserial_missing")
            return
        while not stop.is_set():
            try:
                with serial.Serial(port, baud, timeout=0.3) as dev:
                    st.update(state="open", error="")
                    buf, last = b"", 0.0
                    while not stop.is_set():
                        chunk = dev.read(256)
                        now = time.time()
                        if chunk:
                            buf, last = (buf + chunk)[-4000:], now
                        elif buf and now - last > 0.4:  # the reader has finished sending
                            self._text(buf.decode("ascii", "ignore"), "serial")
                            buf = b""
            except Exception as exc:  # noqa: BLE001 - unplugged, busy, wrong name
                st.update(state="error", error=str(exc)[:200])
                stop.wait(3.0)
        st.update(state="off")

    def _text(self, text: str, source: str) -> None:
        fields = mrz.parse(text)
        if fields.get("ok"):
            self.publish(fields, source)

    def _folder(self, folder: Path, stop: threading.Event) -> None:
        st = self.status["folder"]
        done: dict[str, float] = {}
        sizes: dict[str, tuple[int, float]] = {}
        first = True
        while not stop.is_set():
            try:
                if not folder.is_dir():
                    raise FileNotFoundError("folder_not_found")
                st.update(state="open", error="")
                if first:
                    # What is already in the folder is old; only files that arrive from now on are read.
                    done = {e.name: e.stat().st_mtime for e in os.scandir(folder) if e.is_file()}
                    first = False
                for entry in os.scandir(folder):
                    ext = os.path.splitext(entry.name)[1].lower()
                    if not entry.is_file() or ext not in IMAGES | {".txt"}:
                        continue
                    info = entry.stat()
                    if done.get(entry.name) == info.st_mtime:
                        continue  # each file once (again only if it is replaced)
                    # Wait until the file has stopped growing: the scanner may still be writing it.
                    if sizes.get(entry.name) != (info.st_size, info.st_mtime):
                        sizes[entry.name] = (info.st_size, info.st_mtime)
                        continue
                    done[entry.name] = info.st_mtime
                    sizes.pop(entry.name, None)
                    try:
                        if ext == ".txt":
                            self._text(Path(entry.path).read_text("ascii", "ignore")[:4000], "folder")
                        elif info.st_size <= 40 * 1024 * 1024:
                            img = cv2.imdecode(np.fromfile(entry.path, np.uint8), cv2.IMREAD_COLOR)
                            if img is not None:
                                self.read_image(img, "folder")
                    except Exception:  # noqa: BLE001
                        log.exception("passport file %s failed", entry.name)
                if len(done) > 20000:  # a folder nobody ever empties: start over with what is there now
                    first = True
            except Exception as exc:  # noqa: BLE001
                st.update(state="error", error=str(exc)[:200])
            stop.wait(1.0)
        st.update(state="off")
