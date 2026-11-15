import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from fr_engine import license as lic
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
    return str(path)


def manager(tmp_path):
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    return lic.LicenseManager(d, Vault(d))


def test_machine_code_round_trip_and_typing_mistakes():
    fp = ["a1b2c3d4", "00112233", "deadbeef", lic.MISSING]
    code = lic.machine_code(fp)
    assert lic.parse_machine_code(code) == fp and lic.parse_machine_code(code.lower().replace("-", " ")) == fp
    wrong = code[:7] + ("B" if code[7] != "B" else "C") + code[8:]
    with pytest.raises(lic.LicenseError):
        lic.parse_machine_code(wrong)


def test_same_machine_rules():
    a = ["11111111", "22222222", "33333333", "44444444"]
    assert lic.same_machine(a, a)
    assert lic.same_machine(a, ["11111111", "99999999", "33333333", "88888888"])       # new disk, Windows reinstalled
    assert not lic.same_machine(a, ["99999999", "22222222", "33333333", "44444444"])   # disk cloned into another computer
    assert not lic.same_machine(a, ["11111111", "99999999", "88888888", "77777777"])
    no_uuid = [lic.MISSING, "22222222", "33333333", lic.MISSING]
    assert lic.same_machine(no_uuid, no_uuid) and not lic.same_machine(no_uuid, [lic.MISSING, "22222222", "99999999", lic.MISSING])
    assert not lic.same_machine([lic.MISSING, "22222222", lic.MISSING, lic.MISSING], [lic.MISSING, "22222222", lic.MISSING, lic.MISSING])


def test_smbios_tables_are_parsed():
    def structure(kind, body, strings):
        return bytes([kind, 4 + len(body), 0, 0]) + body + b"".join(s + b"\x00" for s in strings) + b"\x00"
    uuid = bytes(range(16))
    data = (structure(0, b"\x01\x02" * 10, [b"Vendor", b"1.0"]) + structure(1, b"\x01\x02\x03\x04" + uuid + b"\x06", [b"Maker", b"Box"])
            + structure(2, b"\x01\x02\x03\x04", [b"Maker", b"Board", b"X", b"BSN12345"]) + bytes([127, 4, 0, 0, 0, 0]))
    assert lic.parse_smbios(data) == (uuid.hex(), "BSN12345")


def test_licence_life_cycle(tmp_path, vendor):
    m = manager(tmp_path)
    assert m.state == "none" and not m.valid
    text, payload = license_tool.issue(vendor, m.code, "Hotel Example", "1y", mode="hotel", cameras=4)
    st = m.install(text, "hotel")
    assert st["state"] == "valid" and st["customer"] == "Hotel Example" and st["cameras"] == 4 and 360 <= st["days_left"] <= 366
    assert manager(tmp_path).valid                                     # still there after a restart
    assert m.check("market") == "wrong_mode" and m.check("hotel") == "valid"
    # Altered text, a licence for another computer, a licence signed by someone else.
    body = text.split(".")
    with pytest.raises(lic.LicenseError) as e:
        m.install(".".join([body[0], body[1][:-2] + "AA", body[2]]))
    assert e.value.code == "invalid"
    other, _ = license_tool.issue(vendor, lic.machine_code(["0a0a0a0a", "0b0b0b0b", "0c0c0c0c", "0d0d0d0d"]), "Other", "1y")
    with pytest.raises(lic.LicenseError) as e:
        m.install(other)
    assert e.value.code == "wrong_machine"
    forged = lic.encode(payload, Ed25519PrivateKey.generate())
    with pytest.raises(lic.LicenseError) as e:
        m.install(forged)
    assert e.value.code == "invalid" and m.check("hotel") == "valid"   # a refused licence leaves the good one in place
    assert Path(vendor).with_name("licenses.csv").read_text().count("\n") == 3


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
    # Tomorrow, with the engine never restarted: the steady clock has moved on by a day.
    real, wall = time.monotonic, time.time
    monkeypatch.setattr(time, "monotonic", lambda: real() + 86400 + 600)
    monkeypatch.setattr(time, "time", lambda: wall() + 86400 + 600)
    assert m.check() == "expired"
    # Turning the computer's clock back a week does not bring the licence back ...
    monkeypatch.setattr(time, "time", lambda: wall() - 7 * 86400)
    assert m.check() in ("expired", "clock") and not m.valid
    m.clock.tick(force=True)
    # ... not after a restart either, and not when the clock file is deleted (the database copy counts).
    monkeypatch.setattr(time, "monotonic", real)
    again = manager(tmp_path)
    assert again.state in ("expired", "clock") and not again.valid


def test_clock_turned_back_before_start_and_vendor_reset(tmp_path, vendor, monkeypatch):
    kept = {}
    d = tmp_path / "data"
    d.mkdir()
    make = lambda: lic.LicenseManager(d, Vault(d), lambda: kept.get("v"), lambda v: kept.update(v=v))  # noqa: E731
    m = make()
    text, _ = license_tool.issue(vendor, m.code, "C", "1m")
    m.install(text)
    m.clock.tick(force=True)
    wall = time.time
    monkeypatch.setattr(time, "time", lambda: wall() - 40 * 86400)     # the date is set back 40 days
    assert make().state == "clock"
    (d / "clock.bin").unlink()                                          # deleting the file does not help
    assert make().state == "clock"
    # A wrong (future) clock that was put right: a fresh licence from the vendor clears the lock.
    monkeypatch.setattr(time, "time", wall)
    m2 = make()
    m2.clock.mark = wall() + 400 * 86400
    assert m2.check() == "clock"
    fresh, _ = license_tool.issue(vendor, m2.code, "C", "1m")
    assert m2.install(fresh)["state"] == "valid"
