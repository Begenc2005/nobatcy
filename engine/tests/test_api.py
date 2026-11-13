"""API tests: the three ranks, accounts, people and settings. No model files needed."""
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
    assert client.get("/api/bootstrap").json() == {"needs_setup": False, "version": "0.2.2", "site_mode": "market"}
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
    person = {"full_name": "Elif Kaya", "category": "guest", "room": "207"}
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
