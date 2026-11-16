"""Model files are stored encrypted.

The key is not in the program and not on the disk: it arrives inside a valid licence
(``license.LicenseManager.model_key``). A model is decrypted in memory when it is loaded
and never written back in the clear, so removing the licence check from the program does
not make the models usable - without a licence there is nothing to decrypt them with.

File layout: ``FRM1`` | 8 characters naming the content (first 8 hex digits of the SHA-256
of the original file) | chunk size (uint32) | chunks, each ``nonce(12) | length(uint32) |
AES-256-GCM ciphertext``. The header and the chunk number are authenticated with every chunk.
"""
from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"FRM1"
CHUNK = 32 * 1024 * 1024


class ModelLocked(Exception):
    """The model cannot be opened: no key (no licence), a wrong key, or a file that is not an encrypted model."""


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == MAGIC
    except OSError:
        return False


def content_id(path: Path) -> str | None:
    """The eight characters that name the original content, without decrypting anything."""
    with open(path, "rb") as f:
        head = f.read(12)
    return head[4:12].decode("ascii", "ignore") if head[:4] == MAGIC and len(head) == 12 else None


def encrypt_file(src: Path, dst: Path, key: bytes) -> str:
    data = Path(src).read_bytes()
    if data[:4] == MAGIC:
        raise ValueError(f"{src} is already encrypted")
    cid = hashlib.sha256(data).hexdigest()[:8]
    header = MAGIC + cid.encode() + struct.pack(">I", CHUNK)
    aes = AESGCM(key)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as out:
        out.write(header)
        for n, at in enumerate(range(0, max(len(data), 1), CHUNK)):
            nonce = os.urandom(12)
            ct = aes.encrypt(nonce, data[at:at + CHUNK], header + struct.pack(">I", n))
            out.write(nonce + struct.pack(">I", len(ct)) + ct)
    return cid


def decrypt_file(path: Path, key: bytes) -> bytes:
    aes = AESGCM(key)
    parts = []
    try:
        with open(path, "rb") as f:
            header = f.read(16)
            if header[:4] != MAGIC or len(header) != 16:
                raise ModelLocked(f"{Path(path).name} is not an encrypted model file")
            n = 0
            while head := f.read(16):
                size = struct.unpack(">I", head[12:16])[0]
                parts.append(aes.decrypt(head[:12], f.read(size), header + struct.pack(">I", n)))
                n += 1
    except ModelLocked:
        raise
    except Exception as exc:  # noqa: BLE001 - wrong key or a damaged file
        raise ModelLocked(f"{Path(path).name} could not be decrypted with this licence") from exc
    return b"".join(parts)
