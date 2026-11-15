"""Licences: who may run the engine, on which computer and until when.

A licence is a small signed text. The vendor signs it with a private key that never leaves
the vendor; the engine carries only the public key, so it can verify a licence but nobody
can make or alter one. The licence names the computer it was issued for (a code made from
its hardware), so it is worthless on any other computer.

The licence is checked all the time while the engine runs, not only at start, against a
clock that cannot be turned back: see ``Clock``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

log = logging.getLogger(__name__)

# Ed25519 public keys of the vendor (hex). More than one allows a key to be replaced over time.
PUBLIC_KEYS: tuple[str, ...] = ("1ce30dfb557c2a4c3b087e4602821b267c82c5f48e99755a1a68f4c893526fd1",)
PREFIX = "FRL1"
MISSING = "00000000"  # a part of the computer that could not be read
CLOCK_TOLERANCE_S = 2 * 3600.0
WARN_DAYS = 14


class LicenseError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ------------------------------------------------------------------ this computer
def _registry(path: str, name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


def _smbios() -> tuple[str, str]:
    """System UUID and baseboard serial number from the firmware tables (Windows)."""
    try:
        import ctypes

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.GetSystemFirmwareTable.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        k32.GetSystemFirmwareTable.restype = ctypes.c_uint32
        rsmb = 0x52534D42
        size = k32.GetSystemFirmwareTable(rsmb, 0, None, 0)
        if not size:
            return "", ""
        buf = ctypes.create_string_buffer(size)
        k32.GetSystemFirmwareTable(rsmb, 0, buf, size)
        return parse_smbios(buf.raw[8:])
    except Exception:  # noqa: BLE001
        return "", ""


def parse_smbios(data: bytes) -> tuple[str, str]:
    """Walk the SMBIOS structures: type 1 holds the system UUID, type 2 the baseboard serial."""
    uuid, board, i = "", "", 0
    while i + 4 <= len(data):
        kind, length = data[i], data[i + 1]
        if length < 4:
            break
        end = data.find(b"\x00\x00", i + length)
        if end < 0:
            break
        strings = data[i + length:end].split(b"\x00")
        if kind == 1 and length >= 24:
            raw = data[i + 8:i + 24]
            if raw not in (b"\x00" * 16, b"\xff" * 16):
                uuid = raw.hex()
        elif kind == 2 and length >= 8:
            idx = data[i + 7]
            if 0 < idx <= len(strings):
                board = strings[idx - 1].decode("ascii", "ignore").strip()
        elif kind == 127:
            break
        i = end + 2
    return uuid, board


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except Exception:  # noqa: BLE001
        return ""


_PLACEHOLDERS = {"", "none", "default string", "to be filled by o.e.m.", "system serial number", "not specified",
                 "0", "123456789", "03000200040005000006000700080009", "not applicable", "unknown"}


def components() -> list[str]:
    """Four things that identify this computer: system UUID, OS machine id, processor, board or disk."""
    if os.name == "nt":
        uuid, board = _smbios()
        if not uuid:
            uuid = _registry(r"SYSTEM\HardwareConfig", "LastConfig").strip("{}").replace("-", "")
        machine = _registry(r"SOFTWARE\Microsoft\Cryptography", "MachineGuid")
        cpu = (_registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString") + "|"
               + _registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "Identifier") + "|" + str(os.cpu_count()))
        if board.lower() in _PLACEHOLDERS:
            board = ""
            try:
                import ctypes

                serial = ctypes.c_uint32(0)
                root = os.environ.get("SystemDrive", "C:") + "\\"
                if ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, ctypes.byref(serial), None, None, None, 0):  # type: ignore[attr-defined]
                    board = f"vol:{serial.value:08x}"
            except Exception:  # noqa: BLE001
                pass
    else:
        uuid = _read("/sys/class/dmi/id/product_uuid").replace("-", "")
        machine = _read("/etc/machine-id") or _read("/var/lib/dbus/machine-id")
        model = next((ln.split(":", 1)[1].strip() for ln in _read("/proc/cpuinfo").splitlines()
                      if ln.lower().startswith(("model name", "hardware"))), platform.processor())
        cpu = f"{model}|{platform.machine()}|{os.cpu_count()}"
        board = _read("/sys/class/dmi/id/board_serial")
    parts = [uuid.lower(), machine.lower(), cpu, board]
    return ["" if p.strip().lower() in _PLACEHOLDERS else p.strip() for p in parts]


def fingerprint(parts: list[str] | None = None) -> list[str]:
    """Each part as eight hex digits (a hash, so the code reveals nothing about the hardware)."""
    parts = components() if parts is None else parts
    return [hashlib.sha256(f"fr:{i}:{p}".encode()).hexdigest()[:8] if p else MISSING for i, p in enumerate(parts)]


def machine_code(fp: list[str] | None = None) -> str:
    """The code the customer sends to the vendor: 28 letters and digits in groups of five."""
    raw = bytes.fromhex("".join(fingerprint() if fp is None else fp))
    raw += hashlib.sha256(raw).digest()[:1]  # a check character against typing mistakes
    text = base64.b32encode(raw).decode().rstrip("=")
    return "-".join(text[i:i + 5] for i in range(0, len(text), 5))


def parse_machine_code(code: str) -> list[str]:
    text = re.sub(r"[^A-Z2-7]", "", code.upper())
    try:
        raw = base64.b32decode(text + "=" * (-len(text) % 8))
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("bad_machine_code") from exc
    if len(raw) != 17 or hashlib.sha256(raw[:16]).digest()[:1] != raw[16:]:
        raise LicenseError("bad_machine_code")
    return [raw[i:i + 4].hex() for i in range(0, 16, 4)]


def same_machine(licensed: list[str], here: list[str]) -> bool:
    """Is this the computer the licence was issued for?

    The system UUID belongs to the motherboard: when it matches, one more matching part is
    enough, so a new disk or a reinstalled Windows keeps the licence. Without a usable UUID
    every other part that could be read has to match (at least two). A disk cloned into another computer therefore fails.
    """
    if len(licensed) != 4 or len(here) != 4:
        return False
    hits = [a == b and a != MISSING for a, b in zip(licensed, here)]
    if licensed[0] != MISSING:
        return hits[0] and sum(hits[1:]) >= 1
    rest = [(a, b) for a, b in zip(licensed[1:], here[1:]) if a != MISSING]
    return len(rest) >= 2 and all(a == b for a, b in rest)


# ------------------------------------------------------------------ the signed text
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def encode(payload: dict, private_key: Ed25519PrivateKey) -> str:
    """Sign a licence (vendor side; the engine never does this)."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
    return f"{PREFIX}.{_b64(body)}.{_b64(private_key.sign(body))}"


def decode(token: str) -> dict:
    """The contents of a licence whose signature is genuine."""
    parts = re.sub(r"\s+", "", token or "").split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("invalid")
    try:
        body, sig = _unb64(parts[1]), _unb64(parts[2])
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("invalid") from exc
    for key in PUBLIC_KEYS:
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(sig, body)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise LicenseError("invalid")
    try:
        payload = json.loads(body)
        if payload.get("expires"):
            date.fromisoformat(payload["expires"])
        date.fromisoformat(payload["issued"])
        assert isinstance(payload["machine"], list)
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("invalid") from exc
    return payload


# ------------------------------------------------------------------ time that only moves forward
class Clock:
    """The time a licence is measured against.

    * While the engine runs, time advances with the steady (monotonic) clock: setting the
      computer's clock back changes nothing.
    * The latest time ever seen is kept on disk (encrypted) and in the database. If the
      computer starts with an earlier date than that, the clock was turned back: the latest
      time seen counts, and the licence is refused until the clock is right again.
    """

    def __init__(self, path: Path, vault, db_get=None, db_set=None):
        self.path, self.vault, self._db_get, self._db_set = path, vault, db_get, db_set
        self._wall0, self._mono0 = time.time(), time.monotonic()
        self.mark = max(self._load_file(), self._load_db())
        self._saved = 0.0

    def _load_file(self) -> float:
        try:
            return float(json.loads(self.vault.open(self.path.read_bytes()))["t"])
        except Exception:  # noqa: BLE001 - missing or unreadable: the database copy still counts
            return 0.0

    def _load_db(self) -> float:
        try:
            return float(json.loads(self.vault.open(base64.b64decode(self._db_get() or "")))["t"]) if self._db_get else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def now(self) -> float:
        steady = self._wall0 + (time.monotonic() - self._mono0)
        return max(time.time(), steady - 120.0, self.mark)

    @property
    def turned_back(self) -> bool:
        return time.time() < self.mark - CLOCK_TOLERANCE_S

    def tick(self, force: bool = False) -> None:
        """Remember the latest time seen (written at most every few minutes)."""
        if not self.turned_back:
            self.mark = max(self.mark, self.now())
        if force or time.monotonic() - self._saved > 300:
            self._saved = time.monotonic()
            self._store()

    def reset(self, to: float) -> None:
        """A new licence from the vendor puts a clock that was wrong in the future right again."""
        self.mark = to
        self._wall0, self._mono0 = time.time(), time.monotonic()
        self._store()

    def _store(self) -> None:
        blob = self.vault.seal(json.dumps({"t": self.mark}).encode())
        try:
            self.path.write_bytes(blob)
        except OSError:
            log.exception("could not write %s", self.path)
        if self._db_set:
            try:
                self._db_set(base64.b64encode(blob).decode())
            except Exception:  # noqa: BLE001
                log.exception("could not store the clock mark")


# ------------------------------------------------------------------ the licence of this engine
class LicenseManager:
    def __init__(self, data_dir: Path, vault, db_get=None, db_set=None):
        self.file = data_dir / "license.frlic"
        self.clock = Clock(data_dir / "clock.bin", vault, db_get, db_set)
        self.fp = fingerprint()
        self.code = machine_code(self.fp)
        self._lock = threading.Lock()
        self.payload: dict | None = None
        self.state = "none"
        self.check()

    def _judge(self, payload: dict, site_mode: str | None = None) -> str:
        if not same_machine([str(x) for x in payload.get("machine", [])], self.fp):
            return "wrong_machine"
        if self.clock.turned_back:
            return "clock"
        today = datetime.fromtimestamp(self.clock.now()).date()
        if date.fromisoformat(payload["issued"]) - timedelta(days=1) > today:
            return "clock"  # issued in the future: this computer's date is behind
        if payload.get("expires") and today > date.fromisoformat(payload["expires"]):
            return "expired"
        if site_mode and payload.get("mode", "any") not in ("any", site_mode):
            return "wrong_mode"
        return "valid"

    def check(self, site_mode: str | None = None) -> str:
        """Judge the installed licence again. Called every few seconds while the engine runs."""
        with self._lock:
            self.clock.tick()
            try:
                self.payload = decode(self.file.read_text()) if self.file.exists() else None
                self.state = self._judge(self.payload, site_mode) if self.payload else "none"
            except LicenseError as exc:
                self.payload, self.state = None, exc.code
            except Exception:  # noqa: BLE001
                log.exception("licence check failed")
                self.payload, self.state = None, "invalid"
            return self.state

    @property
    def valid(self) -> bool:
        return self.state == "valid"

    def install(self, token: str, site_mode: str | None = None) -> dict:
        """Accept a licence text if it is genuine and meant for this computer."""
        payload = decode(token)
        with self._lock:
            if not same_machine([str(x) for x in payload.get("machine", [])], self.fp):
                raise LicenseError("wrong_machine")
            new = self.payload is None or payload.get("id") != self.payload.get("id")
            if new and self.clock.turned_back:
                # The vendor issued this licence just now, so its date is a trustworthy "today".
                issued = datetime.combine(date.fromisoformat(payload["issued"]), datetime.min.time()).timestamp()
                self.clock.reset(max(time.time(), issued))
            verdict = self._judge(payload, site_mode)
            if verdict != "valid":
                raise LicenseError(verdict)
            self.file.write_text(re.sub(r"\s+", "", token))
        self.check(site_mode)
        return self.status()

    def status(self) -> dict:
        p = self.payload or {}
        days = None
        if p.get("expires"):
            days = (date.fromisoformat(p["expires"]) - datetime.fromtimestamp(self.clock.now()).date()).days
        return {"state": self.state, "machine_code": self.code, "id": p.get("id", ""), "customer": p.get("customer", ""),
                "issued": p.get("issued", ""), "expires": p.get("expires"), "days_left": days,
                "mode": p.get("mode", "any"), "cameras": int(p.get("cameras", 0) or 0),
                "warn": self.state == "valid" and days is not None and days <= WARN_DAYS}
