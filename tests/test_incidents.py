"""Incident queue API: tabs and counts, filters, bulk actions, audit trail, overview numbers."""
import time

from test_accounts import add_event, app, client, signup  # noqa: F401  (app is a pytest fixture)


def seed(app, store_id=1):
    now = time.time()
    rows = [("e1", "new", 0.9, "pocket", now - 60), ("e2", "theft", 0.75, "bag", now - 3600),
            ("e3", "false_alarm", 0.6, None, now - 2 * 86400), ("e4", "escalated", 0.88, "pocket", now - 120)]
    for eid, status, score, region, ts in rows:
        app.state.store.add_event({"id": eid, "store_id": store_id, "camera_id": "aisle", "camera_name": "Aisle",
                                   "ts": ts, "score": score, "region": region, "reason": "r", "clip": None,
                                   "thumb": None, "is_test": 0, "status": status})


def test_tabs_counts_and_filters(app):
    c = client(app)
    signup(c, "owner@example.com", store="Store A")
    seed(app)
    assert c.get("/api/events/counts").json() == {"open": 2, "confirmed": 1, "dismissed": 1, "all": 4}
    assert {e["id"] for e in c.get("/api/events?view=open").json()} == {"e1", "e4"}
    assert [e["id"] for e in c.get("/api/events?confidence=high").json()] == ["e1", "e4"]
    assert [e["id"] for e in c.get("/api/events?behavior=bag").json()] == ["e2"]
    assert [e["id"] for e in c.get(f"/api/events?since={time.time() - 600}").json()] == ["e1", "e4"]
    ev = c.get("/api/events/e1").json()
    assert ev["event_no"] == "EVT-E1" and ev["confidence"] == "high" and ev["detect_offset"] > 0
    assert c.get("/api/events?view=bogus").status_code == 400


def test_bulk_actions_record_who_and_stay_in_the_store(app):
    a, b = client(app), client(app)
    signup(a, "a@example.com", name="Pat Owner", store="Store A")
    signup(b, "b@example.com", name="Bo Other", store="Store B")
    seed(app)
    assert b.post("/api/events/bulk", json={"ids": ["e1", "e4"], "status": "theft"}).json()["updated"] == 0
    r = a.post("/api/events/bulk", json={"ids": ["e1", "e4", "nope"], "status": "theft", "assignee": "Pat Owner"})
    assert r.json()["updated"] == 2
    ev = a.get("/api/events/e1").json()
    assert ev["status"] == "theft" and ev["reviewed_by"] == "Pat Owner" and ev["assignee"] == "Pat Owner"
    a.patch("/api/events/e1", json={"assignee": ""})
    assert a.get("/api/events/e1").json()["assignee"] is None


def test_overview_numbers(app):
    c = client(app)
    signup(c, "owner@example.com", store="Store A")
    seed(app)
    k = c.get("/api/overview").json()["kpis"]
    assert k["open"] == 2 and k["last_24h"] == 3 and k["last_7d"] == 4 and k["theft_30d"] == 1
    assert c.get("/api/activity?days=7").json()["times"]
