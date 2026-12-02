"""SQLite storage: stores (customer accounts), their users, cameras, incidents and push devices.

Every store's data is kept apart by store_id. Store 1 is the operator's own store: cameras from
config.yaml belong to it, and databases from before stores existed are migrated into it.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

STATUSES = ("new", "escalated", "theft", "false_alarm", "dismissed")
# Incident queue tabs -> statuses
VIEWS = {"open": ("new", "escalated"), "confirmed": ("theft",), "dismissed": ("false_alarm", "dismissed")}
# confidence label -> score range [lo, hi)
CONFIDENCE = {"high": (0.85, 9.0), "medium": (0.7, 0.85), "low": (0.0, 0.7)}
LEVELS = ("alert", "review")  # alert: phones were notified; review: the AI found it suspicious, dashboard only
ROLES = ("owner", "staff")
HOME_STORE = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    camera_id TEXT NOT NULL,
    camera_name TEXT NOT NULL,
    ts REAL NOT NULL,
    score REAL NOT NULL,
    region TEXT,
    reason TEXT,
    clip TEXT,
    thumb TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT NOT NULL DEFAULT '',
    reviewed_at REAL,
    is_test INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts DESC);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subs (
    endpoint TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cameras (
    id TEXT PRIMARY KEY,
    store_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    brand TEXT,
    added REAL NOT NULL
);
"""

# columns added after the first release: (table, column, definition)
MIGRATIONS = [
    ("events", "ai", "TEXT"),                       # the vision AI's verdict (JSON)
    ("events", "store_id", "INTEGER"),
    ("events", "level", "TEXT NOT NULL DEFAULT 'alert'"),
    ("users", "store_id", "INTEGER"),
    ("users", "role", "TEXT NOT NULL DEFAULT 'owner'"),
    ("push_subs", "store_id", "INTEGER"),
    ("events", "reviewed_by", "TEXT"),   # who last changed the status (audit trail)
    ("events", "assignee", "TEXT"),      # team member the incident is assigned to
]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            for table, col, definition in MIGRATIONS:
                cols = {r[1] for r in self._db.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
            self._db.execute("CREATE INDEX IF NOT EXISTS events_store_ts ON events(store_id, ts DESC)")
            self._db.commit()

    def ensure_home_store(self, name: str):
        """Store 1 always exists. Rows from before stores existed belong to it."""
        with self._lock:
            if not self._db.execute("SELECT 1 FROM stores WHERE id = ?", (HOME_STORE,)).fetchone():
                self._db.execute("INSERT INTO stores (id, name, created) VALUES (?, ?, ?)",
                                 (HOME_STORE, name, time.time()))
            for table in ("users", "events", "push_subs"):
                self._db.execute(f"UPDATE {table} SET store_id = ? WHERE store_id IS NULL", (HOME_STORE,))
            self._db.commit()

    def _exec(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql, args=()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ---- stores ----
    def add_store(self, name: str) -> dict:
        cur = self._exec("INSERT INTO stores (name, created) VALUES (?, ?)", (name, time.time()))
        return self.get_store(int(cur.lastrowid))

    def get_store(self, store_id: int) -> dict | None:
        return self._one("SELECT * FROM stores WHERE id = ?", (store_id,))

    def rename_store(self, store_id: int, name: str):
        self._exec("UPDATE stores SET name = ? WHERE id = ?", (name, store_id))

    # ---- cameras added from the dashboard (config.yaml cameras aren't stored here) ----
    def add_camera(self, store_id: int, name: str, source: str, brand: str | None,
                   cam_id: str | None = None) -> dict:
        name = (name or "").strip()[:60] or "Camera"
        if not cam_id:  # ids are global (they key zones and live-view URLs): add a random part
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "camera"
            cam_id = f"{base}-{uuid.uuid4().hex[:6]}"
        self._exec("INSERT INTO cameras (id, store_id, name, source, brand, added) VALUES (?, ?, ?, ?, ?, ?)",
                   (cam_id, store_id, name, source, brand, time.time()))
        return self.get_camera(cam_id)

    def get_camera(self, cam_id: str) -> dict | None:
        return self._one("SELECT * FROM cameras WHERE id = ?", (cam_id,))

    def list_cameras(self, store_id: int | None = None) -> list[dict]:
        if store_id is None:
            return self._all("SELECT * FROM cameras ORDER BY added")
        return self._all("SELECT * FROM cameras WHERE store_id = ? ORDER BY added", (store_id,))

    def delete_camera(self, cam_id: str) -> bool:
        return self._exec("DELETE FROM cameras WHERE id = ?", (cam_id,)).rowcount > 0

    # ---- events ----
    def add_event(self, ev: dict):
        cols = ", ".join(ev)
        marks = ", ".join("?" for _ in ev)
        self._exec(f"INSERT INTO events ({cols}) VALUES ({marks})", tuple(ev.values()))

    def get_event(self, eid: str, store_id: int | None = None) -> dict | None:
        """One event; with store_id, only if it belongs to that store."""
        ev = self._one("SELECT * FROM events WHERE id = ?", (eid,))
        if ev and store_id is not None and ev.get("store_id") != store_id:
            return None
        return ev

    @staticmethod
    def _where(store_id, status=None, level=None, before=None, view=None, camera_id=None, since=None,
               confidence=None, region=None):
        sql, args = " WHERE 1=1", []
        if store_id is not None:
            sql += " AND store_id = ?"
            args.append(store_id)
        if level:
            sql += " AND level = ?"
            args.append(level)
        if status:
            sql += " AND status = ?"
            args.append(status)
        if view in VIEWS:
            sql += f" AND status IN ({','.join('?' * len(VIEWS[view]))})"
            args += list(VIEWS[view])
        if before:
            sql += " AND ts < ?"
            args.append(before)
        if since:
            sql += " AND ts >= ?"
            args.append(since)
        if camera_id:
            sql += " AND camera_id = ?"
            args.append(camera_id)
        if confidence in CONFIDENCE:
            sql += " AND score >= ? AND score < ?"
            args += list(CONFIDENCE[confidence])
        if region:
            sql += " AND region = ?" if region != "none" else " AND region IS NULL"
            if region != "none":
                args.append(region)
        return sql, args

    def list_events(self, store_id: int | None, status: str | None = None, before: float | None = None,
                    limit: int = 50, level: str | None = None, **filters) -> list[dict]:
        where, args = self._where(store_id, status, level, before, **filters)
        return self._all(f"SELECT * FROM events{where} ORDER BY ts DESC LIMIT ?", [*args, limit])

    def counts(self, store_id: int, **filters) -> dict:
        """Incident queue tab counts (open / confirmed / dismissed / all) under the same filters."""
        out = {}
        for view in (*VIEWS, "all"):
            where, args = self._where(store_id, view=view if view != "all" else None, **filters)
            out[view] = self._one(f"SELECT COUNT(*) n FROM events{where} AND is_test = 0", args)["n"]
        return out

    def kpis(self, store_id: int, now: float | None = None) -> dict:
        """Numbers for the overview strip, each with the previous period for comparison."""
        now = now or time.time()
        day, week, month = 86400, 7 * 86400, 30 * 86400

        def n(where, *args):
            return self._one(f"SELECT COUNT(*) n FROM events WHERE store_id = ? AND is_test = 0 AND {where}",
                             (store_id, *args))["n"]

        def avg_review(t0, t1):
            r = self._one("SELECT AVG(reviewed_at - ts) a FROM events WHERE store_id = ? AND is_test = 0 "
                          "AND reviewed_at IS NOT NULL AND status != 'new' AND ts >= ? AND ts < ?", (store_id, t0, t1))
            return round(r["a"]) if r and r["a"] is not None else None

        return {
            "open": n("status IN ('new', 'escalated')"),
            "last_24h": n("ts >= ?", now - day), "prev_24h": n("ts >= ? AND ts < ?", now - 2 * day, now - day),
            "last_7d": n("ts >= ?", now - week), "prev_7d": n("ts >= ? AND ts < ?", now - 2 * week, now - week),
            "theft_30d": n("status = 'theft' AND ts >= ?", now - month),
            "prev_theft_30d": n("status = 'theft' AND ts >= ? AND ts < ?", now - 2 * month, now - month),
            "avg_review_s": avg_review(now - month, now), "prev_avg_review_s": avg_review(now - 2 * month, now - month),
        }

    def open_by_camera(self, store_id: int) -> dict:
        rows = self._all("SELECT camera_id, COUNT(*) n FROM events WHERE store_id = ? AND is_test = 0 "
                         "AND status IN ('new', 'escalated') GROUP BY camera_id", (store_id,))
        return {r["camera_id"]: r["n"] for r in rows}

    def event_times(self, store_id: int, since: float) -> list[float]:
        return [r["ts"] for r in self._all("SELECT ts FROM events WHERE store_id = ? AND is_test = 0 AND ts >= ?",
                                           (store_id, since))]

    def review(self, eid: str, status: str | None, notes: str | None, by: str | None = None,
               assignee: str | None = None):
        if status is not None:
            if status not in STATUSES:
                raise ValueError("bad status")
            self._exec("UPDATE events SET status = ?, reviewed_at = ?, reviewed_by = ? WHERE id = ?",
                       (status, time.time(), by, eid))
        if notes is not None:
            self._exec("UPDATE events SET notes = ? WHERE id = ?", (notes, eid))
        if assignee is not None:
            self._exec("UPDATE events SET assignee = ? WHERE id = ?", (assignee or None, eid))

    def delete_event(self, eid: str):
        self._exec("DELETE FROM events WHERE id = ?", (eid,))

    def expired_events(self, older_than: float) -> list[dict]:
        return self._all("SELECT * FROM events WHERE ts < ? AND status != 'theft'", (older_than,))

    def stats(self, store_id: int, since_day: float, since_week: float) -> dict:
        with self._lock:
            def q(where, *args):
                return self._db.execute(f"SELECT COUNT(*) FROM events WHERE store_id = ? AND {where}",
                                        (store_id, *args)).fetchone()[0]
            today = q("ts >= ? AND is_test = 0", since_day)
            week = q("ts >= ? AND is_test = 0", since_week)
            unreviewed = q("status = 'new' AND is_test = 0")
            suspicious = q("status = 'new' AND is_test = 0 AND level = 'review'")
            theft = q("status = 'theft' AND ts >= ?", since_week)
            fa = q("status = 'false_alarm' AND ts >= ?", since_week)
        return {"today": today, "week": week, "unreviewed": unreviewed, "suspicious": suspicious,
                "theft_week": theft, "false_alarm_week": fa}

    def daily(self, store_id: int, days: int = 14) -> list[dict]:
        """Real (non-test) alerts per local day for the last `days` days, oldest first."""
        import datetime as dt
        today = dt.date.today()
        start = dt.datetime.combine(today - dt.timedelta(days=days - 1), dt.time()).timestamp()
        rows = self._all(
            "SELECT date(ts, 'unixepoch', 'localtime') AS d, COUNT(*) AS alerts, "
            "SUM(status = 'theft') AS theft, SUM(status = 'false_alarm') AS false_alarm, "
            "SUM(status = 'new') AS open FROM events WHERE store_id = ? AND is_test = 0 AND ts >= ? GROUP BY d",
            (store_id, start))
        by_day = {r["d"]: r for r in rows}
        out = []
        for i in range(days):
            d = (today - dt.timedelta(days=days - 1 - i)).isoformat()
            r = by_day.get(d, {})
            out.append({"date": d, "alerts": r.get("alerts", 0) or 0, "theft": r.get("theft", 0) or 0,
                        "false_alarm": r.get("false_alarm", 0) or 0, "open": r.get("open", 0) or 0})
        return out

    def has_test_alert(self, store_id: int) -> bool:
        return bool(self._all("SELECT 1 FROM events WHERE store_id = ? AND is_test = 1 LIMIT 1", (store_id,)))

    # ---- users ----
    def add_user(self, name: str, email: str, password_hash: str, store_id: int = HOME_STORE,
                 role: str = "owner") -> dict:
        if role not in ROLES:
            raise ValueError("bad role")
        cur = self._exec(
            "INSERT INTO users (name, email, password_hash, created, store_id, role) VALUES (?, ?, ?, ?, ?, ?)",
            (name, email, password_hash, time.time(), store_id, role),
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to create user")
        user = self.get_user(int(cur.lastrowid))
        if user is None:
            raise RuntimeError("failed to load created user")
        return user

    def get_user(self, user_id: int) -> dict | None:
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def get_user_by_email(self, email: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE email = ?", (email,))

    def has_users(self, store_id: int | None = None) -> bool:
        if store_id is None:
            return bool(self._all("SELECT 1 FROM users LIMIT 1"))
        return bool(self._all("SELECT 1 FROM users WHERE store_id = ? LIMIT 1", (store_id,)))

    def list_users(self, store_id: int) -> list[dict]:
        return self._all("SELECT * FROM users WHERE store_id = ? ORDER BY created", (store_id,))

    def delete_user(self, user_id: int, store_id: int) -> bool:
        return self._exec("DELETE FROM users WHERE id = ? AND store_id = ?", (user_id, store_id)).rowcount > 0

    def set_password(self, user_id: int, password_hash: str):
        self._exec("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    # ---- push subscriptions ----
    def add_sub(self, sub: dict, label: str, store_id: int):
        self._exec("INSERT OR REPLACE INTO push_subs (endpoint, data, label, created, store_id) "
                   "VALUES (?, ?, ?, ?, ?)", (sub["endpoint"], json.dumps(sub), label, time.time(), store_id))

    def remove_sub(self, endpoint: str, store_id: int | None = None):
        if store_id is None:  # the push service said this device is gone
            self._exec("DELETE FROM push_subs WHERE endpoint = ?", (endpoint,))
        else:
            self._exec("DELETE FROM push_subs WHERE endpoint = ? AND store_id = ?", (endpoint, store_id))

    def subs(self, store_id: int) -> list[dict]:
        return self._all("SELECT * FROM push_subs WHERE store_id = ? ORDER BY created", (store_id,))
