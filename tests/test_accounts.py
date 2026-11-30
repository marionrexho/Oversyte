"""Accounts: sign-up creates a store, and no store can see or touch another store's data."""
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from oversyte import server as srv
from oversyte.config import DEFAULTS, _merge


@pytest.fixture
def app(tmp_path, monkeypatch):
    async def no_wait(_):
        return None
    monkeypatch.setattr(srv.asyncio, "sleep", no_wait)  # failed logins pause 1 s
    cfg = _merge(DEFAULTS, {"data_dir": tmp_path / "data", "eval_dir": tmp_path / "eval",
                            "store_name": "HQ", "dashboard_password": "change-me"})
    cfg["data_dir"], cfg["eval_dir"] = Path(cfg["data_dir"]), Path(cfg["eval_dir"])
    return srv.create_app(cfg)  # not entered as a context manager: cameras/AI never start


def client(app):
    return TestClient(app)


def signup(c, email, store="Corner Shop", name="Pat Owner", password="password123"):
    r = c.post("/api/signup", json={"name": name, "email": email, "password": password, "store_name": store})
    assert r.status_code == 200, r.text
    return r


def add_event(app, store_id, eid):
    app.state.store.add_event({"id": eid, "store_id": store_id, "camera_id": "c", "camera_name": "Aisle",
                               "ts": time.time(), "score": 0.8, "reason": "test", "clip": f"{eid}.mp4",
                               "thumb": None, "is_test": 0})
    clips = app.state.engine.clips_dir
    clips.mkdir(parents=True, exist_ok=True)
    (clips / f"{eid}.mp4").write_bytes(b"video")


def test_first_signup_runs_home_store_then_each_signup_gets_its_own(app):
    a, b = client(app), client(app)
    signup(a, "first@example.com", store="Oversyte HQ")
    signup(b, "second@example.com", store="Joe's Market")
    me_a, me_b = a.get("/api/me").json(), b.get("/api/me").json()
    assert me_a["store_name"] == "Oversyte HQ" and me_a["lab"] and me_a["role"] == "owner"
    assert me_b["store_name"] == "Joe's Market" and not me_b["lab"] and me_b["role"] == "owner"
    assert b.get("/api/lab").status_code == 403


def test_signup_validation(app):
    c = client(app)
    bad = {"name": "Pat", "email": "pat@example.com", "password": "password123", "store_name": ""}
    assert c.post("/api/signup", json=bad).status_code == 400
    assert c.post("/api/signup", json={**bad, "store_name": "Shop", "password": "short"}).status_code == 400
    signup(c, "pat@example.com")
    assert client(app).post("/api/signup", json={**bad, "store_name": "Shop"}).status_code == 409


def test_stores_cannot_see_each_others_alerts_or_clips(app):
    a, b = client(app), client(app)
    signup(a, "a@example.com", store="Store A")
    signup(b, "b@example.com", store="Store B")
    sid_b = app.state.store.get_user_by_email("b@example.com")["store_id"]
    add_event(app, 1, "aaaa")
    add_event(app, sid_b, "bbbb")
    assert [e["id"] for e in a.get("/api/events").json()] == ["aaaa"]
    assert [e["id"] for e in b.get("/api/events").json()] == ["bbbb"]
    for path in ("/api/events/aaaa", "/media/clips/aaaa.mp4"):
        assert b.get(path).status_code == 404
    assert b.patch("/api/events/aaaa", json={"status": "theft"}).status_code == 404
    b.delete("/api/events/aaaa")
    assert app.state.store.get_event("aaaa") is not None
    assert a.get("/media/clips/aaaa.mp4").status_code == 200
    assert b.get("/api/stats").json()["unreviewed"] == 1


def test_cameras_and_phones_are_per_store(app):
    a, b = client(app), client(app)
    signup(a, "a@example.com", store="Store A")
    signup(b, "b@example.com", store="Store B")
    status = lambda cid: (lambda: {"id": cid, "connected": True, "ai_ready": True})
    app.state.engine.workers = {"cam-a": SimpleNamespace(id="cam-a", store_id=1, status=status("cam-a"))}
    assert [c["id"] for c in a.get("/api/cameras").json()] == ["cam-a"]
    assert b.get("/api/cameras").json() == []
    assert b.get("/api/cameras/cam-a/zones").status_code == 404
    assert b.put("/api/cameras/cam-a/zones", json={"shelf": [], "ignore": []}).status_code == 404
    sub = {"endpoint": "https://push.example/1", "keys": {"p256dh": "x", "auth": "y"}}
    assert a.post("/api/push/subscribe", json={"subscription": sub, "label": "Pat's phone"}).status_code == 200
    assert len(a.get("/api/push/devices").json()) == 1 and b.get("/api/push/devices").json() == []
    b.post("/api/push/unsubscribe", json={"endpoint": sub["endpoint"]})
    assert len(a.get("/api/push/devices").json()) == 1


def test_team_owner_adds_staff_who_cannot_manage_the_team(app):
    owner, other = client(app), client(app)
    signup(owner, "owner@example.com", store="Store A")
    signup(other, "other@example.com", store="Store B")
    r = owner.post("/api/users", json={"name": "Sam Staff", "email": "sam@example.com", "password": "password123"})
    assert r.status_code == 200 and r.json()["role"] == "staff"
    staff = client(app)
    assert staff.post("/api/login", json={"email": "sam@example.com", "password": "password123"}).status_code == 200
    assert staff.get("/api/me").json()["store_name"] == "Store A"
    assert staff.post("/api/users", json={"name": "X Y", "email": "x@example.com", "password": "password123"}).status_code == 403
    assert {u["email"] for u in staff.get("/api/users").json()} == {"owner@example.com", "sam@example.com"}
    sam_id = r.json()["id"]
    assert other.delete(f"/api/users/{sam_id}").status_code == 404           # another store's owner
    assert other.put(f"/api/users/{sam_id}/password", json={"password": "hijacked1"}).status_code == 404
    assert owner.delete(f"/api/users/{sam_id}").status_code == 200
    assert staff.get("/api/me").json()["authed"] is False                    # removed: signed out


def test_password_change_and_store_rename(app):
    c = client(app)
    signup(c, "pat@example.com")
    assert c.post("/api/me/password", json={"current": "wrong-one", "password": "newpassword1"}).status_code == 400
    assert c.post("/api/me/password", json={"current": "password123", "password": "newpassword1"}).status_code == 200
    assert client(app).post("/api/login", json={"email": "pat@example.com", "password": "newpassword1"}).status_code == 200
    assert c.patch("/api/store", json={"name": "Pat's Gas"}).status_code == 200
    assert c.get("/api/me").json()["store_name"] == "Pat's Gas"


def test_repeated_wrong_passwords_are_blocked(app):
    signup(client(app), "pat@example.com")
    c = client(app)
    codes = [c.post("/api/login", json={"email": "pat@example.com", "password": "nope-nope"}).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


def test_dashboard_needs_sign_in(app):
    c = client(app)
    assert c.get("/api/events").status_code == 401
    assert c.get("/", follow_redirects=False).status_code == 303
