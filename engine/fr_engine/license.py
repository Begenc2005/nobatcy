"""Licences: who may run the engine, on which computer and until when.

A licence is a small signed text. The vendor signs it with a private key that never leaves
the vendor; the engine carries only public keys, so it can verify a licence but nobody can
make or alter one. A licence names the computer it was issued for and carries the key the
model files are decrypted with, so it is worthless on any other computer and the models
are worthless without it.

How a computer identifies itself (the "request code" the customer sends to the vendor):

1. Eight things are read from the hardware and the system: motherboard UUID, board serial,
   system id, processor, graphics card(s), memory modules, system disk, and make and model.
2. Each one is mixed with a secret seed and run through scrypt (a deliberately slow, memory
   hungry function); only four bytes of each result are kept. Nothing about the hardware
   can be read back from them, and they cannot be computed without the seed.
3. The eight results, a virtual-machine mark, the time and the computer's name are encrypted
   for the vendor alone: a fresh X25519 key pair is made, combined with the vendor's public
   key (ECDH), stretched with HKDF-SHA256, and used once with ChaCha20-Poly1305.
4. The result is written in base32. Because of the fresh key pair it looks different every
   time, and only the vendor's private key can open it.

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
import socket
import struct
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

log = logging.getLogger(__name__)

# Ed25519 public keys of the vendor (hex). More than one allows a key to be replaced over time.
PUBLIC_KEYS: tuple[str, ...] = ("1ce30dfb557c2a4c3b087e4602821b267c82c5f48e99755a1a68f4c893526fd1",)
# X25519 public keys of the vendor: request codes are encrypted for the first one.
REQUEST_KEYS: tuple[str, ...] = ("011dde2df94c71412eb44e2d95e297142f4a123bfb48eafecc5e7cb54f815b29",)
# The seed every hardware reading is mixed with before it is hashed.
SEED = bytes.fromhex("525e5635d227241f128a0e2bfa7d4326a9564edd425eb8cd7d0b890c3e705432")
PREFIX, REQUEST_PREFIX = "FRL2", "FRQ2"
MISSING = "00000000"  # a part of the computer that could not be read
PARTS = ("uuid", "board", "system", "cpu", "gpu", "ram", "disk", "model")
WEIGHTS = (4, 3, 2, 2, 1, 1, 2, 1)
CLOCK_TOLERANCE_S = 2 * 3600.0
WARN_DAYS = 14


class LicenseError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ------------------------------------------------------------------ reading this computer
def _registry(path: str, name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
    except Exception:  # noqa: BLE001
        return ""


def _smbios_raw() -> bytes:
    try:
        import ctypes

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.GetSystemFirmwareTable.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        k32.GetSystemFirmwareTable.restype = ctypes.c_uint32
        rsmb = 0x52534D42
        size = k32.GetSystemFirmwareTable(rsmb, 0, None, 0)
        if not size:
            return b""
        buf = ctypes.create_string_buffer(size)
        k32.GetSystemFirmwareTable(rsmb, 0, buf, size)
        return buf.raw[8:]
    except Exception:  # noqa: BLE001
        return b""


def parse_smbios(data: bytes) -> dict:
    """Walk the firmware (SMBIOS) structures: BIOS, system, baseboard and memory modules."""
    out = {"uuid": "", "board": "", "maker": "", "product": "", "bios": "", "ram": []}
    i = 0
    while i + 4 <= len(data):
        kind, length = data[i], data[i + 1]
        if length < 4:
            break
        end = data.find(b"\x00\x00", i + length)
        if end < 0:
            break
        strings = data[i + length:end].split(b"\x00")

        def text(offset: int) -> str:
            idx = data[i + offset] if offset < length else 0
            return strings[idx - 1].decode("ascii", "ignore").strip() if 0 < idx <= len(strings) else ""

        if kind == 0:
            out["bios"] = text(4)
        elif kind == 1:
            out["maker"], out["product"] = text(4), text(5)
            raw = data[i + 8:i + 24] if length >= 24 else b""
            if raw and raw not in (b"\x00" * 16, b"\xff" * 16):
                out["uuid"] = raw.hex()
        elif kind == 2:
            out["board"] = text(7)
        elif kind == 17 and length >= 0x1B:
            size = struct.unpack_from("<H", data, i + 0x0C)[0]
            if size not in (0, 0xFFFF):
                out["ram"].append(f"{size}:{text(0x18)}:{text(0x1A)}")
        elif kind == 127:
            break
        i = end + 2
    return out


def _disk_serial() -> str:
    """Model and serial number of the first physical disk (Windows; needs no special rights)."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.CreateFileW(r"\\.\PhysicalDrive0", 0, 3, None, 3, 0, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            return ""
        query, buf, got = struct.pack("<III", 0, 0, 0), ctypes.create_string_buffer(1024), wintypes.DWORD(0)
        ok = k32.DeviceIoControl(handle, 0x2D1400, query, len(query), buf, 1024, ctypes.byref(got), None)
        k32.CloseHandle(handle)
        if not ok:
            return ""
        _, product, _, serial = struct.unpack_from("<IIII", buf.raw, 12)

        def text(off: int) -> str:
            return buf.raw[off:].split(b"\x00", 1)[0].decode("ascii", "ignore").strip() if 0 < off < got.value else ""

        return f"{text(product)}|{text(serial)}".strip("|")
    except Exception:  # noqa: BLE001
        return ""


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except Exception:  # noqa: BLE001
        return ""


_PLACEHOLDERS = {"", "none", "default string", "to be filled by o.e.m.", "system serial number", "not specified",
                 "0", "123456789", "03000200040005000006000700080009", "not applicable", "unknown", "|", "n/a"}
_VM_WORDS = ("vmware", "virtualbox", "vbox", "qemu", "kvm", "xen", "parallels", "bochs", "innotek", "virtual machine",
             "hyper-v", "bhyve", "virtio", "amazon ec2", "google compute", "openstack", "red hat", "virtual disk",
             "virtual hd", "svga", "qxl", "standard pc")


def components() -> tuple[list[str], bool]:
    """Eight readings that identify this computer (in the order of ``PARTS``), and whether it is a virtual machine."""
    hint = ""
    if os.name == "nt":
        sm = parse_smbios(_smbios_raw())
        uuid = sm["uuid"] or _registry(r"SYSTEM\HardwareConfig", "LastConfig").strip("{}").replace("-", "")
        cpu = (_registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString") + "|"
               + _registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "Identifier") + "|" + str(os.cpu_count()))
        cards = []
        for n in range(16):
            key = rf"SYSTEM\CurrentControlSet\Control\Class\{{4d36e968-e325-11ce-bfc1-08002be10318}}\{n:04d}"
            dev, name = _registry(key, "MatchingDeviceId").lower(), _registry(key, "DriverDesc")
            hint += " " + name
            if dev.startswith("pci\\"):
                cards.append(f"{dev}|{name}")
        try:
            import ctypes

            kb = ctypes.c_ulonglong(0)
            ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb))  # type: ignore[attr-defined]
            total = str(kb.value // (1024 * 1024))
        except Exception:  # noqa: BLE001
            total = ""
        ram = "|".join(sorted(sm["ram"]) + [total]).strip("|")
        disk = _disk_serial()
        maker = sm["maker"] or _registry(r"HARDWARE\DESCRIPTION\System\BIOS", "SystemManufacturer")
        product = sm["product"] or _registry(r"HARDWARE\DESCRIPTION\System\BIOS", "SystemProductName")
        model = f"{maker}|{product}|{sm['bios']}".strip("|")
        parts = [uuid, sm["board"], _registry(r"SOFTWARE\Microsoft\Cryptography", "MachineGuid"), cpu,
                 "|".join(sorted(cards)), ram, disk, model]
        hint += f" {model} {disk}"
        virtual = False
    else:
        info = _read("/proc/cpuinfo")
        name = next((ln.split(":", 1)[1].strip() for ln in info.splitlines()
                     if ln.lower().startswith(("model name", "hardware"))), platform.processor())
        cards = []
        for dev in sorted(Path("/sys/bus/pci/devices").glob("*")) if Path("/sys/bus/pci/devices").is_dir() else []:
            if _read(str(dev / "class")).startswith("0x03"):
                cards.append(_read(str(dev / "vendor")) + ":" + _read(str(dev / "device")))
        mem = next((ln.split()[1] for ln in _read("/proc/meminfo").splitlines() if ln.startswith("MemTotal")), "")
        disk = ""
        for blk in sorted(Path("/sys/block").glob("*")) if Path("/sys/block").is_dir() else []:
            if blk.name.startswith(("sd", "nvme", "vd", "hd", "mmcblk")):
                disk = (_read(str(blk / "device/model")) + "|" + (_read(str(blk / "device/serial")) or _read(str(blk / "device/wwid")))).strip("|")
                if disk:
                    break
        model = (_read("/sys/class/dmi/id/sys_vendor") + "|" + _read("/sys/class/dmi/id/product_name")).strip("|")
        parts = [_read("/sys/class/dmi/id/product_uuid").replace("-", ""), _read("/sys/class/dmi/id/board_serial"),
                 _read("/etc/machine-id") or _read("/var/lib/dbus/machine-id"), f"{name}|{platform.machine()}|{os.cpu_count()}",
                 "|".join(cards), str(int(mem) // (1024 * 1024)) if mem.isdigit() else "", disk, model]
        hint = f"{model} {disk}"
        virtual = any(" hypervisor" in ln for ln in info.splitlines() if ln.startswith("flags"))
    virtual = virtual or any(w in hint.lower() for w in _VM_WORDS)
    return ["" if p.strip().lower() in _PLACEHOLDERS else p.strip().lower() for p in parts], virtual


def fingerprint(parts: list[str] | None = None) -> list[str]:
    """Each reading mixed with the seed and run through scrypt; four bytes of each result are kept."""
    parts = components()[0] if parts is None else parts
    return [hashlib.scrypt(p.encode(), salt=SEED + bytes([i]), n=1 << 12, r=8, p=1, dklen=4).hex() if p else MISSING
            for i, p in enumerate(parts)]


def same_machine(licensed: list[str], here: list[str]) -> bool:
    """Is this the computer the licence was issued for?

    Every reading has a weight; the motherboard (UUID, board serial) weighs most. At least 70 %
    of the weight must match and the motherboard must be the same, so adding memory, changing
    the graphics card or reinstalling Windows on a new disk keeps the licence, while another
    computer - or this disk cloned into another computer - does not match.
    """
    if len(licensed) != len(PARTS) or len(here) != len(PARTS):
        return False
    present = [i for i in range(len(PARTS)) if licensed[i] != MISSING]
    total = sum(WEIGHTS[i] for i in present)
    got = sum(WEIGHTS[i] for i in present if licensed[i] == here[i])
    anchors = [i for i in (0, 1) if licensed[i] != MISSING]
    if anchors:
        return any(licensed[i] == here[i] for i in anchors) and got >= 0.7 * total
    return total >= 4 and got >= 0.9 * total  # no motherboard identity available: nearly everything must match


# ------------------------------------------------------------------ the request code
def _b32(data: bytes) -> str:
    text = base64.b32encode(data).decode().rstrip("=")
    return "-".join(text[i:i + 5] for i in range(0, len(text), 5))


def _seal_key(shared: bytes, eph: bytes, vendor: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=eph + vendor, info=b"fr-request-v2").derive(shared)


def request_code(fp: list[str], virtual: bool, host: str = "") -> str:
    """What the customer sends to the vendor: this computer's identity, readable by the vendor only."""
    body = bytes([2, 1 if virtual else 0]) + struct.pack(">I", int(time.time()) // 60) + bytes.fromhex("".join(fp))
    body += host.encode("utf-8", "ignore")[:24]
    vendor = bytes.fromhex(REQUEST_KEYS[0])
    eph = X25519PrivateKey.generate()
    pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = _seal_key(eph.exchange(X25519PublicKey.from_public_bytes(vendor)), pub, vendor)
    return f"{REQUEST_PREFIX}-" + _b32(pub + ChaCha20Poly1305(key).encrypt(b"\x00" * 12, body, REQUEST_PREFIX.encode()))


def derive(private_key: Ed25519PrivateKey, purpose: bytes) -> bytes:
    """The vendor's other secrets all come out of the one private key file."""
    raw = private_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return HKDF(hashes.SHA256(), 32, salt=None, info=purpose).derive(raw)


def request_private(private_key: Ed25519PrivateKey) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(derive(private_key, b"fr-request-key-v1"))


def model_master_key(private_key: Ed25519PrivateKey) -> bytes:
    return derive(private_key, b"fr-model-key-v1")


def open_request(code: str, private_key: Ed25519PrivateKey) -> dict:
    """Vendor side: open a request code."""
    text = re.sub(r"[^A-Z2-7]", "", code.upper().replace(REQUEST_PREFIX, "", 1))
    try:
        raw = base64.b32decode(text + "=" * (-len(text) % 8))
        mine = request_private(private_key)
        vendor = mine.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        key = _seal_key(mine.exchange(X25519PublicKey.from_public_bytes(raw[:32])), raw[:32], vendor)
        body = ChaCha20Poly1305(key).decrypt(b"\x00" * 12, raw[32:], REQUEST_PREFIX.encode())
        assert body[0] == 2 and len(body) >= 38
    except Exception as exc:  # noqa: BLE001 - mistyped, cut short, or made for another vendor key
        raise LicenseError("bad_request_code") from exc
    return {"fp": [body[6 + 4 * i:10 + 4 * i].hex() for i in range(len(PARTS))], "vm": bool(body[1] & 1),
            "created": datetime.fromtimestamp(struct.unpack(">I", body[2:6])[0] * 60).isoformat(timespec="minutes"),
            "host": body[38:].decode("utf-8", "ignore")}


# ------------------------------------------------------------------ the key of the models
def _wrap_key(lic_id: str, fp: list[str]) -> bytes:
    return hashlib.sha256(SEED + b"|models|" + lic_id.encode() + b"|" + "".join(fp).encode()).digest()


def wrap_model_key(master: bytes, lic_id: str, fp: list[str]) -> str:
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_wrap_key(lic_id, fp)).encrypt(nonce, master, b"FRMK")).decode()


def unwrap_model_key(payload: dict) -> bytes | None:
    try:
        raw = base64.b64decode(payload["mk"])
        return AESGCM(_wrap_key(payload["id"], payload["fp"])).decrypt(raw[:12], raw[12:], b"FRMK")
    except Exception:  # noqa: BLE001
        return None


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
        assert isinstance(payload["fp"], list) and isinstance(payload["id"], str)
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
        parts, self.virtual = components()
        self.fp = fingerprint(parts)
        self.readable = sum(p != MISSING for p in self.fp)
        self._code: str | None = None
        self._lock = threading.Lock()
        self.payload: dict | None = None
        self.state = "none"
        self.check()

    def _judge(self, payload: dict, site_mode: str | None = None) -> str:
        if not same_machine([str(x) for x in payload.get("fp", [])], self.fp):
            return "wrong_machine"
        if self.virtual and not payload.get("vm"):
            return "vm"  # a copy of a virtual machine is the same computer to every check: not without the vendor's consent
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

    @property
    def code(self) -> str:
        """The request code of this computer (made once per start; every one opens to the same identity)."""
        if self._code is None:
            self._code = request_code(self.fp, self.virtual, socket.gethostname())
        return self._code
    def model_key(self) -> bytes | None:
        """The key of the model files - there is one only while the licence is valid."""
        return unwrap_model_key(self.payload) if self.valid and self.payload else None

    def install(self, token: str, site_mode: str | None = None) -> dict:
        """Accept a licence text if it is genuine and meant for this computer."""
        payload = decode(token)
        with self._lock:
            if not same_machine([str(x) for x in payload.get("fp", [])], self.fp):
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
                "mode": p.get("mode", "any"), "cameras": int(p.get("cameras", 0) or 0), "virtual": self.virtual,
                "warn": self.state == "valid" and days is not None and days <= WARN_DAYS}
