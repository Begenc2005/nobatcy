"""API tests: the three ranks, accounts, people and settings. No model files needed."""
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from fr_engine.api import create_app
from fr_engine.config import Paths
from fr_engine.core import Core


@pytest.fixture()
def client(tmp_path):
    core = Core(Paths(data_dir=tmp_path, models_dir=tmp_path / "models"), load_models=False)
    with TestClient(create_app(core)) as c:
        c.core = core
        yield c


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def setup(client):
    assert client.get("/api/bootstrap").json()["needs_setup"] is True
    r = client.post("/api/setup", json={"username": "Owner", "password": "correct-horse", "site_mode": "market"})
    assert r.status_code == 200
    root = r.json()["token"]
    tokens = {"superadmin": root}
    for role in ("admin", "viewer"):
        r = client.post("/api/users", headers=auth(root),
                        json={"username": role, "password": "password-123", "role": role})
        assert r.status_code == 200
        tokens[role] = client.post("/api/login", json={"username": role, "password": "password-123"}).json()["token"]
    return tokens


def test_setup_only_once_and_login(client):
    t = setup(client)
    assert client.get("/api/bootstrap").json() == {"needs_setup": False, "version": "0.6.3", "site_mode": "market",
                                                   "license": "valid", "license_mode": "any"}
    assert client.post("/api/setup", json={"username": "again", "password": "password-123"}).status_code == 409
    assert client.post("/api/login", json={"username": "owner", "password": "wrong-pass"}).status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=auth(t["superadmin"])).json()["role"] == "superadmin"


def test_only_superadmin_sees_and_creates_accounts(client):
    t = setup(client)
    for role in ("admin", "viewer"):
        assert client.get("/api/users", headers=auth(t[role])).status_code == 403
        r = client.post("/api/users", headers=auth(t[role]),
                        json={"username": "sneaky", "password": "password-123", "role": "superadmin"})
        assert r.status_code == 403
    assert len(client.get("/api/users", headers=auth(t["superadmin"])).json()) == 3


def test_admin_manages_people_and_cameras_viewer_only_watches(client):
    t = setup(client)
    person = {"full_name": "Elif Kaya", "category": "customer", "room": "207"}
    assert client.post("/api/persons", headers=auth(t["viewer"]), json=person).status_code == 403
    r = client.post("/api/persons", headers=auth(t["admin"]), json=person)
    assert r.status_code == 200
    pid = r.json()["id"]
    assert client.get("/api/persons", headers=auth(t["viewer"])).json()["total"] == 1
    assert client.delete(f"/api/persons/{pid}", headers=auth(t["viewer"])).status_code == 403
    cam = {"name": "Lobby", "url": "rtsp://user:secret@10.0.0.5/stream", "enabled": False}
    assert client.post("/api/cameras", headers=auth(t["viewer"]), json=cam).status_code == 403
    assert client.post("/api/cameras", headers=auth(t["admin"]), json=cam).status_code == 200
    # viewers can list cameras but never see the stream address (it may hold a password)
    assert client.get("/api/cameras", headers=auth(t["viewer"])).json()[0]["url"] == ""
    assert "secret" in client.get("/api/cameras", headers=auth(t["admin"])).json()[0]["url"]
    s = client.get("/api/settings", headers=auth(t["viewer"])).json()
    assert client.put("/api/settings", headers=auth(t["viewer"]), json=s).status_code == 403
    s["recognition"]["margin"] = 0.08
    assert client.put("/api/settings", headers=auth(t["admin"]), json=s).json()["recognition"]["margin"] == 0.08
    assert client.delete(f"/api/persons/{pid}", headers=auth(t["admin"])).status_code == 200


def test_last_superadmin_cannot_be_removed_and_disabled_accounts_lose_access(client):
    t = setup(client)
    root = auth(t["superadmin"])
    users = {u["username"]: u["id"] for u in client.get("/api/users", headers=root).json()}
    assert client.patch(f"/api/users/{users['owner']}", headers=root, json={"role": "viewer"}).status_code == 409
    assert client.delete(f"/api/users/{users['owner']}", headers=root).status_code == 409
    assert client.patch(f"/api/users/{users['viewer']}", headers=root, json={"active": False}).status_code == 200
    assert client.get("/api/me", headers=auth(t["viewer"])).status_code == 401


def test_enroll_without_models_is_refused_cleanly(client):
    t = setup(client)
    pid = client.post("/api/persons", headers=auth(t["admin"]), json={"full_name": "A"}).json()["id"]
    import cv2
    import numpy as np

    png = cv2.imencode(".png", np.zeros((64, 64, 3), np.uint8))[1].tobytes()
    r = client.post(f"/api/persons/{pid}/samples", headers=auth(t["admin"]), files={"file": ("a.png", png)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "engine_not_ready"


def test_access_end_time_is_stored_in_utc(client):
    t = setup(client)
    body = {"full_name": "Guest", "valid_until": "2026-11-12T15:00:00+05:00"}
    r = client.post("/api/persons", headers=auth(t["admin"]), json=body).json()
    assert r["valid_until"] == "2026-11-12T10:00:00Z"
    assert client.core.people[r["id"]].valid_until.hour == 10


def test_engine_reports_its_state(client):
    t = setup(client)
    e = client.get("/api/engine", headers=auth(t["viewer"])).json()
    assert e["state"] == "error" and e["ready"] is False and e["models"]["person"]["report"] == []
    assert client.get("/api/status", headers=auth(t["viewer"])).json()["state"] == "error"


def test_mrz_endpoint_and_events_socket(client):
    t = setup(client)
    r = client.post("/api/mrz/parse", headers=auth(t["admin"]), json={
        "text": "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10"})
    assert r.json()["full_name"] == "Anna Maria Eriksson"
    with client.websocket_connect("/api/ws/events") as ws:
        ws.send_json({"token": t["viewer"]})
        assert ws.receive_json()["type"] == "stats"


def test_zone_kind_own_password_and_audit(client):
    c, tokens = client, setup(client)
    h = auth(tokens["superadmin"])
    assert c.post("/api/zones", json={"name": "Door", "kind": "exit"}, headers=h).json()["kind"] == "exit"
    assert c.post("/api/zones", json={"name": "Bad", "kind": "moon"}, headers=h).status_code == 422
    # This site was set up as a market: hotel zone types do not belong here, and the site type is fixed.
    assert c.post("/api/zones", json={"name": "Floor 2", "kind": "guests"}, headers=h).json()["detail"] == "bad_zone_kind"
    s = c.get("/api/settings", headers=h).json()
    assert c.put("/api/settings", json={**s, "site_mode": "hotel"}, headers=h).json()["detail"] == "mode_locked"
    assert c.put("/api/settings", json=s, headers=h).status_code == 200
    assert c.get("/api/settings", headers=h).json()["site_mode"] == "market"
    assert any(z["kind"] == "exit" for z in c.get("/api/zones", headers=h).json())
    assert c.post("/api/me/password", json={"current": "wrong", "new": "another-pass-1"}, headers=h).status_code == 422
    assert c.get("/api/audit", headers=h).status_code == 200
    assert c.get("/api/audit", headers=auth(tokens["admin"])).status_code == 403
    assert c.post("/api/passport/read", files={"file": ("p.jpg", b"x", "image/jpeg")}, headers=auth(tokens["viewer"])).status_code == 403
    ok = c.post("/api/me/password", json={"current": "password-123", "new": "another-pass-1"}, headers=auth(tokens["viewer"]))
    assert ok.status_code == 200
    assert c.post("/api/login", json={"username": "viewer", "password": "another-pass-1"}).status_code == 200


def test_passport_picture_is_read_and_folder_and_serial_readers_work(client, tmp_path):
    import os
    import time
    from pathlib import Path

    c, tokens = client, setup(client)
    h, core = auth(tokens["admin"]), client.core
    page = (Path(__file__).parent / "data" / "specimen_td3.jpg").read_bytes()
    r = c.post("/api/passport/read", files={"file": ("p.jpg", page, "image/jpeg")}, headers=h).json()
    assert r["ok"] and r["valid"], r
    assert r["full_name"] == "Anna Maria Specimen" and r["doc_number"] == "X1234567" and r["birth_date"] == "1985-04-12"
    assert c.get(f"/api/passport/reads/{r['id']}/image.jpg", headers=h).status_code == 200
    assert c.get("/api/passport/reads/9999/image.jpg", headers=h).status_code == 404
    upside_down = c.post("/api/passport/read", files={"file": ("p.jpg", _rotated(page), "image/jpeg")}, headers=h).json()
    assert upside_down["valid"] and upside_down["rotation"] == 180

    # A reader's own software saves scans into a folder; a serial reader sends text.
    if not hasattr(os, "openpty"):
        return
    folder = tmp_path / "scans"
    folder.mkdir()
    master, slave = os.openpty()
    s = core.settings.model_copy(deep=True)
    s.passport.watch_folder, s.passport.serial_port = str(folder), os.ttyname(slave)
    core._serving = True
    core.save_settings(s)
    try:
        time.sleep(0.5)
        before = core.passports.seq
        (folder / "scan1.jpg").write_bytes(page)
        (folder / "scan2.txt").write_text("P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10\n")
        os.write(master, b"I<UTOD231458907<<<<<<<<<<<<<<<\r7408122F1204159UTO<<<<<<<<<<<6\rERIKSSON<<ANNA<MARIA<<<<<<<<<<\r")
        deadline = time.time() + 30
        while time.time() < deadline and core.passports.seq < before + 3:
            time.sleep(0.2)
        got = {x["source"]: x for x in core.passports.since(before)}
        assert set(got) == {"folder", "serial"} or len(core.passports.since(before)) == 3, core.passports.status
        assert got["serial"]["doc_number"] == "D23145890" and got["serial"]["valid"]
        st = c.get("/api/passport/status", headers=h).json()
        assert st["serial"]["state"] == "open" and st["folder"]["state"] == "open"
    finally:
        core.passports.stop()
        os.close(master)
        os.close(slave)


def _rotated(jpeg: bytes) -> bytes:
    import cv2
    import numpy as np

    img = cv2.rotate(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR), cv2.ROTATE_180)
    return cv2.imencode(".jpg", img)[1].tobytes()


@pytest.mark.real_license
def test_without_a_licence_only_the_licence_can_be_installed(client, tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from fr_engine import license as lic

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import license_tool

    c, core = client, client.core
    assert c.get("/api/bootstrap").json()["license"] == "none"
    assert c.get("/api/license").json()["machine_code"].startswith("FRQ2-")
    # Nothing works: no setup, no sign-in, no data.
    for method, path in (("post", "/api/setup"), ("post", "/api/login"), ("get", "/api/persons"), ("get", "/api/cameras")):
        r = getattr(c, method)(path, json={}) if method == "post" else getattr(c, method)(path)
        assert r.status_code == 402 and r.json()["detail"] == "license_required", path
    assert c.post("/api/license", json={"token": "FRL1.e30.AAAA"}).json()["detail"] == "license_invalid"
    key = Ed25519PrivateKey.generate()
    pem = tmp_path / "license_private.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setattr(lic, "PUBLIC_KEYS", (license_tool.public_hex(key),))
    rq = lic.request_private(key).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(lic, "REQUEST_KEYS", (rq.hex(),))
    core.license.virtual, core.license._code = False, None
    code = c.get("/api/license").json()["machine_code"]
    text, _ = license_tool.issue(str(pem), code, "Market Example", "6m", mode="market", cameras=1)
    assert c.post("/api/license", json={"token": text}).json()["state"] == "valid"
    # A market licence does not set up a hotel.
    assert c.post("/api/setup", json={"username": "owner", "password": "correct-horse", "site_mode": "hotel"}).json()["detail"] == "license_wrong_mode"
    tok = c.post("/api/setup", json={"username": "owner", "password": "correct-horse", "site_mode": "market"}).json()["token"]
    h = auth(tok)
    assert core.state != "unlicensed"
    # The licence allows one camera.
    cam = {"name": "A", "url": "rtsp://127.0.0.1:1/x", "zone_id": None, "enabled": True}
    assert c.post("/api/cameras", json=cam, headers=h).status_code == 200
    assert c.post("/api/cameras", json={**cam, "name": "B"}, headers=h).json()["detail"] == "camera_limit"
    assert len(core.workers) == 1
    # The licence runs out while the engine is running: cameras stop, records stay readable, nothing can be added.
    ended, _ = license_tool.issue(str(pem), code, "Market Example", expires=__import__("datetime").date.today().isoformat(), mode="market")
    c.post("/api/license", json={"token": ended})
    real, wall = time.monotonic, time.time
    monkeypatch.setattr(time, "monotonic", lambda: real() + 2 * 86400)
    monkeypatch.setattr(time, "time", lambda: wall() + 2 * 86400)
    core.license_changed()
    assert core.state == "unlicensed" and core.license.state == "expired" and len(core.workers) == 0
    h = auth(c.post("/api/login", json={"username": "owner", "password": "correct-horse"}).json()["token"])  # two days on
    assert c.get("/api/persons", headers=h).status_code == 200
    assert c.post("/api/persons", json={"full_name": "X", "category": "guest"}, headers=h).status_code == 402
    renewed, _ = license_tool.issue(str(pem), code, "Market Example", "1y", mode="market")  # "today" is two days on
    got = c.post("/api/license", json={"token": renewed}).json()
    assert got.get("state") == "valid", got
    assert core.state != "unlicensed" and len(core.workers) == 1


def test_stop_button(client):
    c, tokens = client, setup(client)
    stopped = []
    client.core.request_exit = lambda: stopped.append(True)
    try:
        assert c.post("/api/system/shutdown", json={"password": "password-123"}, headers=auth(tokens["viewer"])).status_code == 403
        # Only the Super Admin, and only with the account's password typed again.
        assert c.post("/api/system/shutdown", json={"password": "password-123"}, headers=auth(tokens["admin"])).status_code == 403
        r = c.post("/api/system/shutdown", json={"password": "wrong-one"}, headers=auth(tokens["superadmin"]))
        assert r.status_code == 422 and r.json()["detail"] == "wrong_password" and stopped == []
        r = c.post("/api/system/shutdown", json={"password": "correct-horse"}, headers=auth(tokens["superadmin"])).json()
        assert r == {"ok": True, "stopping": True}
        time.sleep(0.8)
        assert stopped == [True]
        assert any(a["action"] == "system.shutdown" for a in c.get("/api/audit", headers=auth(tokens["superadmin"])).json())
    finally:
        client.core.request_exit = None


def test_events_waiting_and_handled_filters(client):
    from fr_engine.store import Event

    t = setup(client)
    with client.core.Session() as db:
        db.add_all([Event(kind="recognized", rule="", camera_name="A"), Event(kind="alert", rule="watchlist", camera_name="A"),
                    Event(kind="unknown", rule="", camera_name="A"), Event(kind="alert", rule="restricted", camera_name="A")])
        db.commit()
    ids = lambda q: [e["id"] for e in client.get(f"/api/events?{q}", headers=auth(t["viewer"])).json()]  # noqa: E731
    assert ids("status=open") == [4, 3, 2]
    assert ids("status=done") == []
    assert client.post("/api/events/2/ack", headers=auth(t["admin"])).status_code == 200
    assert ids("status=open") == [4, 3]
    assert ids("status=done") == [2]
    assert ids("status=open&kind=alert") == [4]
    assert len(ids("")) == 4


def test_recommended_settings(client):
    t = setup(client)
    d = client.get("/api/settings/defaults", headers=auth(t["viewer"])).json()
    assert d["recognition"]["accept_similarity"] == 0.42 and d["detection"]["person_conf"] == 0.5


def test_staff_attendance_shifts_report_and_corrections(client):
    from fr_engine.store import AttendanceDay

    t = setup(client)  # a market
    a = auth(t["admin"])
    assert client.post("/api/shifts", json={"name": "Day", "start": "8:00", "end": "17:00", "days": "1111100"}, headers=a).status_code == 422
    shift = client.post("/api/shifts", json={"name": "Day", "start": "08:00", "end": "17:00", "days": "1111100",
                                             "grace_min": 10, "break_min": 60}, headers=a).json()
    assert client.post("/api/persons", json={"full_name": "G", "category": "guest"}, headers=a).status_code == 422  # no guests in a market
    staff = client.post("/api/persons", json={"full_name": "Aýna", "category": "staff", "shift_id": shift["id"]}, headers=a).json()
    shopper = client.post("/api/persons", json={"full_name": "Nur", "category": "customer", "shift_id": shift["id"]}, headers=a).json()
    assert staff["shift_id"] == shift["id"] and shopper["shift_id"] is None  # only staff keep a shift
    core = client.core
    core.attendance_seen(core.people[staff["id"]])
    core.attendance_seen(core.people[shopper["id"]])
    with core.Session() as db:
        rows = db.query(AttendanceDay).all()
        assert [r.person_id for r in rows] == [staff["id"]]
    month = datetime.now().strftime("%Y-%m")
    assert client.get(f"/api/attendance?month={month}", headers=auth(t["viewer"])).status_code == 403
    rep = client.get(f"/api/attendance?month={month}", headers=a).json()
    assert [p["name"] for p in rep["people"]] == ["Aýna"] and rep["people"][0]["present_days"] == 1
    day = f"{month}-01"
    r = client.put(f"/api/attendance/{staff['id']}/{day}", json={"first": "08:05", "last": "16:30", "note": "doctor"}, headers=a)
    assert r.status_code == 200
    one = client.get(f"/api/attendance/{staff['id']}?month={month}", headers=a).json()
    first_day = one["days"][0]
    assert first_day["first"] == "08:05" and first_day["last"] == "16:30" and first_day["manual"]
    assert client.put(f"/api/attendance/{staff['id']}/{day}", json={"status": "sick"}, headers=a).status_code == 200
    assert client.get(f"/api/attendance/{staff['id']}?month={month}", headers=a).json()["days"][0]["status"] == "sick"
    x = client.get(f"/api/attendance.xlsx?month={month}&lang=tr", headers=a)
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert client.delete(f"/api/shifts/{shift['id']}", headers=a).status_code == 200
    assert client.get(f"/api/persons/{staff['id']}", headers=a).json()["shift_id"] is None


def test_bank_site(client):
    r = client.post("/api/setup", json={"username": "Owner", "password": "correct-horse", "site_mode": "bank"})
    assert r.status_code == 200
    h = auth(r.json()["token"])
    assert client.post("/api/zones", json={"name": "Vault", "kind": "vault"}, headers=h).status_code == 200
    assert client.post("/api/zones", json={"name": "Till", "kind": "checkout"}, headers=h).status_code == 422
    assert client.post("/api/persons", json={"full_name": "Guard", "category": "security"}, headers=h).status_code == 200
    assert client.post("/api/persons", json={"full_name": "Guest", "category": "guest"}, headers=h).status_code == 422


def test_starting_with_windows_can_be_turned_off(client, tmp_path):
    from fr_engine.__main__ import AUTOSTART_OFF, main

    c, tokens = client, setup(client)
    assert c.get("/api/system/autostart", headers=auth(tokens["admin"])).status_code == 403
    root = auth(tokens["superadmin"])
    assert c.get("/api/system/autostart", headers=root).json() == {"enabled": True}
    assert c.put("/api/system/autostart", json={"enabled": False}, headers=root).json() == {"enabled": False}
    assert (tmp_path / AUTOSTART_OFF).exists()
    # Windows' start-up entry passes --autostart: the engine leaves at once instead of serving
    assert main(["--data", str(tmp_path), "--models", str(tmp_path / "models"), "serve", "--autostart"]) == 0
    assert c.put("/api/system/autostart", json={"enabled": True}, headers=root).json() == {"enabled": True}
    assert not (tmp_path / AUTOSTART_OFF).exists()
