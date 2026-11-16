import sys
import time
from datetime import date
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from fr_engine import license as lic
from fr_engine import modelcrypt
from fr_engine.store import Vault

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import license_tool  # noqa: E402

pytestmark = pytest.mark.real_license


@pytest.fixture
def vendor(tmp_path, monkeypatch):
    """A vendor key of our own, accepted by the engine for the length of the test."""
    key = Ed25519PrivateKey.generate()
    path = tmp_path / "vendor" / "license_private.pem"
    path.parent.mkdir()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setattr(lic, "PUBLIC_KEYS", (license_tool.public_hex(key),))
    rq = lic.request_private(key).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(lic, "REQUEST_KEYS", (rq.hex(),))
    return str(path)


def manager(tmp_path, virtual=False):
    d = tmp_path / "data"
    d.mkdir(parents=True, exist_ok=True)
    m = lic.LicenseManager(d, Vault(d))
    m.virtual, m._code = virtual, None   # the tests themselves usually run inside a virtual machine
    m.check()
    return m


def test_request_code_is_sealed_for_the_vendor(vendor):
    key = license_tool.load_key(vendor)
    fp = ["a1b2c3d4", "00112233", "deadbeef", lic.MISSING, "01020304", "0a0b0c0d", "11223344", "55667788"]
    a, b = lic.request_code(fp, True, "RECEPTION-PC"), lic.request_code(fp, True, "RECEPTION-PC")
    assert a != b and a.startswith("FRQ2-")                 # a fresh key pair every time: never the same text twice
    for code in (a, b, a.lower().replace("-", " ")):
        got = lic.open_request(code, key)
        assert got["fp"] == fp and got["vm"] is True and got["host"] == "RECEPTION-PC"
    assert "a1b2c3d4" not in a.lower() and "RECEPTION" not in a.upper().replace("-", "")
    for bad in (a[:-6], a[:20] + ("B" if a[20] != "B" else "C") + a[21:], "FRQ2-AAAAA"):
        with pytest.raises(lic.LicenseError):
            lic.open_request(bad, key)
    with pytest.raises(lic.LicenseError):                   # nobody but the vendor can open it
        lic.open_request(a, Ed25519PrivateKey.generate())


def test_fingerprint_uses_the_seed_and_hides_the_hardware(monkeypatch):
    parts = ["uuid-1", "board-1", "sys-1", "cpu", "gpu", "ram", "disk", "model"]
    fp = lic.fingerprint(parts)
    assert len(fp) == 8 and all(len(x) == 8 for x in fp) and fp == lic.fingerprint(parts)
    assert lic.fingerprint(["uuid-1", "", "sys-1", "cpu", "gpu", "ram", "disk", "model"])[1] == lic.MISSING
    monkeypatch.setattr(lic, "SEED", b"another seed" * 3)
    assert all(a != b for a, b in zip(fp, lic.fingerprint(parts)))


def test_same_machine_rules():
    a = ["11111111", "22222222", "33333333", "44444444", "55555555", "66666666", "77777777", "88888888"]
    swap = lambda *idx: [("ffffffff" if i in idx else v) for i, v in enumerate(a)]  # noqa: E731
    assert lic.same_machine(a, a)
    assert lic.same_machine(a, swap(4, 5))            # new graphics card and more memory
    assert lic.same_machine(a, swap(2, 6))            # Windows reinstalled on a new disk
    assert lic.same_machine(a, swap(2, 4, 5))
    assert not lic.same_machine(a, swap(0, 1))        # this disk in another computer of the same model
    assert not lic.same_machine(a, swap(0, 1, 3, 4, 5, 7))
    assert not lic.same_machine(a, swap(2, 3, 4, 5, 6))   # the board is the same but nearly everything else changed
    bare = [lic.MISSING, lic.MISSING, "33333333", "44444444", lic.MISSING, "66666666", lic.MISSING, lic.MISSING]
    assert lic.same_machine(bare, bare)
    assert not lic.same_machine(bare, [lic.MISSING, lic.MISSING, "33333333", "ffffffff", lic.MISSING, "66666666", lic.MISSING, lic.MISSING])


def test_smbios_tables_are_parsed():
    def structure(kind, body, strings):
        return bytes([kind, 4 + len(body), 0, 0]) + body + b"".join(s + b"\x00" for s in strings) + b"\x00"
    uuid = bytes(range(16))
    ram = bytearray(0x1B - 4)
    ram[0x0C - 4:0x0E - 4] = (8192).to_bytes(2, "little")
    ram[0x18 - 4], ram[0x1A - 4] = 1, 2
    data = (structure(0, b"\x01\x02" * 10, [b"BiosCo", b"1.0"]) + structure(1, b"\x01\x02\x03\x04" + uuid + b"\x06", [b"Maker", b"Box"])
            + structure(2, b"\x01\x02\x03\x04", [b"Maker", b"Board", b"X", b"BSN12345"]) + structure(17, bytes(ram), [b"SER1", b"PART9"])
            + bytes([127, 4, 0, 0, 0, 0]))
    got = lic.parse_smbios(data)
    assert got == {"uuid": uuid.hex(), "board": "BSN12345", "maker": "Maker", "product": "Box", "bios": "BiosCo", "ram": ["8192:SER1:PART9"]}


def test_licence_life_cycle(tmp_path, vendor):
    m = manager(tmp_path)
    assert m.state == "none" and not m.valid and m.model_key() is None
    text, payload = license_tool.issue(vendor, m.code, "Hotel Example", "1y", mode="hotel", cameras=4)
    st = m.install(text, "hotel")
    assert st["state"] == "valid" and st["customer"] == "Hotel Example" and st["cameras"] == 4 and 360 <= st["days_left"] <= 366
    assert m.model_key() == lic.model_master_key(license_tool.load_key(vendor))     # the licence carries the key of the models
    assert manager(tmp_path).valid                                                  # still there after a restart
    assert m.check("market") == "wrong_mode" and m.model_key() is None and m.check("hotel") == "valid"
    body = text.split(".")
    with pytest.raises(lic.LicenseError) as e:
        m.install(".".join([body[0], body[1][:-2] + "AA", body[2]]))
    assert e.value.code == "invalid"
    other, _ = license_tool.issue(vendor, lic.request_code(["0a0a0a0a"] * 8, False, "X"), "Other", "1y")
    with pytest.raises(lic.LicenseError) as e:
        m.install(other)
    assert e.value.code == "wrong_machine"
    with pytest.raises(lic.LicenseError) as e:
        m.install(lic.encode(payload, Ed25519PrivateKey.generate()))
    assert e.value.code == "invalid" and m.check("hotel") == "valid"   # a refused licence leaves the good one in place
    # The model key inside a licence only opens with that licence's own identity.
    assert lic.unwrap_model_key({**payload, "id": "ffffffff"}) is None
    assert Path(vendor).with_name("licenses.csv").read_text().count("\n") == 3


def test_virtual_machines_need_the_vendors_consent(tmp_path, vendor):
    m = manager(tmp_path, virtual=True)
    with pytest.raises(ValueError, match="virtual machine"):
        license_tool.issue(vendor, m.code, "C", "1y")
    allowed, _ = license_tool.issue(vendor, m.code, "C", "1y", allow_vm=True)
    assert m.install(allowed)["state"] == "valid"
    # A licence made while the computer was a real one does not run once the disk is moved into a virtual machine.
    real = manager(tmp_path / "b")
    text, _ = license_tool.issue(vendor, real.code, "C", "1y")
    assert real.install(text)["state"] == "valid"
    real.virtual = True
    assert real.check() == "vm" and real.model_key() is None


def test_terms(tmp_path, vendor):
    m = manager(tmp_path)
    day = date(2026, 1, 31)
    ends = {t: license_tool.issue(vendor, m.code, "C", t, today=day)[1]["expires"] for t in license_tool.TERMS}
    assert ends == {"1m": "2026-02-28", "6m": "2026-07-31", "1y": "2027-01-31", "lifetime": None}
    with pytest.raises(ValueError):
        license_tool.issue(vendor, m.code, "C", expires="2020-01-01")


def test_licence_ends_while_the_engine_keeps_running(tmp_path, vendor, monkeypatch):
    m = manager(tmp_path)
    text, _ = license_tool.issue(vendor, m.code, "C", expires=date.today().isoformat())
    assert m.install(text)["state"] == "valid" and m.status()["warn"]
    real, wall = time.monotonic, time.time
    monkeypatch.setattr(time, "monotonic", lambda: real() + 86400 + 600)   # tomorrow, with the engine never restarted
    monkeypatch.setattr(time, "time", lambda: wall() + 86400 + 600)
    assert m.check() == "expired" and m.model_key() is None
    monkeypatch.setattr(time, "time", lambda: wall() - 7 * 86400)          # turning the clock back does not help
    assert m.check() in ("expired", "clock") and not m.valid
    m.clock.tick(force=True)
    monkeypatch.setattr(time, "monotonic", real)
    assert not manager(tmp_path).valid                                      # nor does a restart


def test_clock_turned_back_before_start_and_vendor_reset(tmp_path, vendor, monkeypatch):
    kept = {}
    d = tmp_path / "data"
    d.mkdir()

    def make():
        m = lic.LicenseManager(d, Vault(d), lambda: kept.get("v"), lambda v: kept.update(v=v))
        m.virtual, m._code = False, None
        m.check()
        return m

    m = make()
    text, _ = license_tool.issue(vendor, m.code, "C", "1m")
    m.install(text)
    m.clock.tick(force=True)
    wall = time.time
    monkeypatch.setattr(time, "time", lambda: wall() - 40 * 86400)     # the date is set back 40 days
    assert make().state == "clock"
    (d / "clock.bin").unlink()                                          # deleting the file does not help
    assert make().state == "clock"
    monkeypatch.setattr(time, "time", wall)
    m2 = make()
    m2.clock.mark = wall() + 400 * 86400                                # a clock that was wrong in the future
    assert m2.check() == "clock"
    fresh, _ = license_tool.issue(vendor, m2.code, "C", "1m")
    assert m2.install(fresh)["state"] == "valid"


def test_model_files_open_only_with_the_right_key(tmp_path):
    src = tmp_path / "m.onnx"
    src.write_bytes(b"ONNX" + bytes(range(256)) * 300)
    key = bytes(range(32))
    cid = modelcrypt.encrypt_file(src, tmp_path / "enc" / "m.onnx", key)
    enc = tmp_path / "enc" / "m.onnx"
    assert modelcrypt.is_encrypted(enc) and not modelcrypt.is_encrypted(src) and modelcrypt.content_id(enc) == cid
    assert modelcrypt.decrypt_file(enc, key) == src.read_bytes() and src.read_bytes()[:64] not in enc.read_bytes()
    with pytest.raises(modelcrypt.ModelLocked):
        modelcrypt.decrypt_file(enc, bytes(32))
    damaged = bytearray(enc.read_bytes())
    damaged[200] ^= 1
    enc.write_bytes(bytes(damaged))
    with pytest.raises(modelcrypt.ModelLocked):
        modelcrypt.decrypt_file(enc, key)
    from fr_engine import models

    models.set_key(None)
    with pytest.raises(modelcrypt.ModelLocked):
        models.load_bytes(enc)          # no licence, no key
    with pytest.raises(modelcrypt.ModelLocked):
        models.load_bytes(src)          # a model in the clear is refused
