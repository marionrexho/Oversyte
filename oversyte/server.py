"""FastAPI app: accounts, dashboard API, media, live view, push subscriptions.

Many stores share one server. Every request is answered for the signed-in user's store only:
its cameras, incidents, clips, team and phones. Anyone can sign up (accounts.allow_signup), which
creates a new store with them as its owner; the owner adds staff in Settings -> Team.
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import secrets
import shutil
import threading
import time
import zipfile
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import camera_setup, evaluation
from .engine import Engine
from .push import Pusher
from .storage import CONFIDENCE, HOME_STORE, LEVELS, ROLES, STATUSES, VIEWS, Store

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_SECRET = b""
MIN_PASSWORD = 8
DEFAULT_PASSWORD = "change-me"  # the shipped placeholder; never accepted as a real password
log = logging.getLogger("oversyte.server")


def signed_thumb_url(name: str) -> str:
    sig = hmac.new(_SECRET, name.encode(), hashlib.sha256).hexdigest()[:32]
    return f"/media/thumbs/{name}?sig={sig}"


def _check_sig(name: str, sig: str | None) -> bool:
    if not sig:
        return False
    good = hmac.new(_SECRET, name.encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(good, sig)


def _safe_name(name: str) -> str:
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(404)
    return name


def _norm_email(email: str) -> str:
    return email.strip().lower()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, hash_hex = stored.split("$", 2)
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    salt = bytes.fromhex(salt_hex)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return hmac.compare_digest(digest.hex(), hash_hex)


def _check_password(password: str):
    if len(password) < MIN_PASSWORD:
        raise HTTPException(400, f"Use a password of at least {MIN_PASSWORD} characters")


def _public_user(user: dict | None) -> dict | None:
    if not user:
        return None
    return {"id": user["id"], "name": user["name"], "email": user["email"], "role": user.get("role") or "owner"}


class RateLimit:
    """At most `n` hits per key in `per` seconds (in memory; enough for one server)."""

    def __init__(self, n: int, per: float):
        self.n, self.per = n, per
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def full(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.per:
                q.popleft()
            return len(q) >= self.n

    def hit(self, key: str):
        with self._lock:
            self._hits[key].append(time.time())


class LoginBody(BaseModel):
    email: str
    password: str


class SignupBody(BaseModel):
    name: str
    email: str
    password: str
    store_name: str = ""


class NewUserBody(BaseModel):
    name: str
    email: str
    password: str
    role: str = "staff"


class PasswordBody(BaseModel):
    current: str = ""
    password: str


class StoreBody(BaseModel):
    name: str


class ReviewBody(BaseModel):
    status: str | None = None
    notes: str | None = None
    assignee: str | None = None  # "" clears it


class BulkBody(BaseModel):
    ids: list[str]
    status: str | None = None
    assignee: str | None = None


class SubBody(BaseModel):
    subscription: dict
    label: str = ""


class UnsubBody(BaseModel):
    endpoint: str


class ZonesBody(BaseModel):
    shelf: list[list[list[float]]] = []
    ignore: list[list[list[float]]] = []


class TestBody(BaseModel):
    camera_id: str | None = None


class CameraBody(BaseModel):
    """What the Add camera wizard sends. `url` is only used for brand "other"."""
    brand: str
    name: str = ""
    host: str = ""
    port: int | None = None
    username: str = ""
    password: str = ""
    channel: int = 1
    substream: bool = True
    url: str = ""

    def stream_url(self) -> str:
        try:
            return camera_setup.build_url(self.brand, self.host, self.port, self.username,
                                          self.password, self.channel, self.substream, self.url)
        except camera_setup.SetupError as e:
            raise HTTPException(400, str(e))


def create_app(cfg: dict) -> FastAPI:
    global _SECRET
    data_dir: Path = cfg["data_dir"]
    data_dir.mkdir(parents=True, exist_ok=True)
    secret_file = data_dir / "secret.key"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32))
    _SECRET = secret_file.read_text().strip().encode()
    accounts = cfg.get("accounts") or {}
    admin_emails = {_norm_email(e) for e in accounts.get("admin_emails") or []}

    store = Store(data_dir / "oversyte.db")
    store.ensure_home_store(cfg["store_name"])
    pusher = Pusher(data_dir, store, cfg["push_contact"])
    engine = Engine(cfg, store, pusher)
    login_fails = RateLimit(10, 15 * 60)  # per IP
    signups = RateLimit(5, 60 * 60)       # per IP

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not store.has_users():
            log.warning("No accounts yet: the first person to sign up becomes the owner of store 1 "
                        "(this server's own cameras). Do that before sharing the address.")
        log.info("Detection: %s", "every shelf visit is reviewed by the vision AI" if engine.mode == "visits"
                 else "concealment rules (no AI key, or trigger: concealment)")
        engine.start()
        yield
        engine.stop()

    app = FastAPI(title="Oversyte", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(SessionMiddleware, secret_key=_SECRET.decode(), max_age=60 * 60 * 24 * 60,
                       same_site="lax", session_cookie="oversyte",
                       https_only=str(cfg.get("public_url", "")).startswith("https://"))
    app.state.engine, app.state.store = engine, store

    @app.middleware("http")
    async def revalidate_dashboard_files(request: Request, call_next):
        """Make browsers re-check the dashboard's own files on every load, so an update
        shows up after a normal refresh instead of the cached old version."""
        response = await call_next(request)
        path = request.url.path
        if not path.startswith(("/api/", "/media/")) and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        return response

    # ---------- who is asking ----------
    def session_ctx(request: Request) -> dict | None:
        """The signed-in user and their store, or None."""
        if not request.session.get("ok"):
            return None
        uid = request.session.get("user_id")
        if uid is not None:
            user = store.get_user(int(uid))
            if user is None:  # account was removed
                request.session.clear()
                return None
            return {"user": user, "store_id": int(user.get("store_id") or HOME_STORE),
                    "role": user.get("role") or "owner", "email": user["email"]}
        if request.session.get("legacy_ok"):  # the shared password in config.yaml: store 1's owner
            return {"user": None, "store_id": HOME_STORE, "role": "owner", "email": ""}
        return None

    def auth(request: Request) -> dict:
        ctx = session_ctx(request)
        if ctx is None:
            raise HTTPException(401, "Sign in required")
        return ctx

    def owner(ctx: dict = Depends(auth)) -> dict:
        if ctx["role"] != "owner":
            raise HTTPException(403, "Only the store owner can do this")
        return ctx

    def lab_allowed(ctx: dict | None) -> bool:
        """Oversyte staff: the Accuracy lab and test videos."""
        return bool(ctx and cfg.get("team_mode", True)
                    and (ctx["store_id"] == HOME_STORE or ctx["email"] in admin_emails))

    def lab_auth(ctx: dict = Depends(auth)) -> dict:
        if not lab_allowed(ctx):
            raise HTTPException(403, "Not available")
        return ctx

    def worker(cam_id: str, ctx: dict):
        w = engine.workers.get(cam_id)
        if not w or w.store_id != ctx["store_id"]:
            raise HTTPException(404, "Unknown camera")
        return w

    def own_event(eid: str, ctx: dict) -> dict:
        ev = store.get_event(eid, ctx["store_id"])
        if not ev:
            raise HTTPException(404)
        return ev

    def public_event(ev: dict) -> dict:
        ev = dict(ev)
        ev.pop("store_id", None)
        ev["clip_url"] = f"/media/clips/{ev['clip']}" if ev.get("clip") else None
        ev["thumb_url"] = signed_thumb_url(ev["thumb"]) if ev.get("thumb") else None
        try:
            ai = json.loads(ev["ai"]) if ev.get("ai") else None
        except ValueError:
            ai = None
        keys = ("verdict", "theft", "confidence", "method", "item_seen", "description", "error")
        ev["ai"] = {k: ai[k] for k in keys if k in ai} if ai else None  # not token counts
        # TODO: backend: a per-store running number; until then a short form of the id
        ev["event_no"] = "EVT-" + ev["id"][:6].upper()
        ev["confidence"] = next(k for k, (lo, hi) in CONFIDENCE.items() if lo <= float(ev["score"]) < hi)
        # seconds into the clip where the behaviour was detected (shelf visits: 2 s before the first reach)
        ev["detect_offset"] = 2.0 if ai and "verdict" in ai else float(cfg["clips"]["pre_seconds"])
        return ev

    def who(ctx: dict) -> str:
        return (ctx["user"] or {}).get("name") or "Store owner"

    def event_filters(view, camera, since, confidence, behavior) -> dict:
        if view and view not in (*VIEWS, "all"):
            raise HTTPException(400, "Bad view")
        if confidence and confidence not in CONFIDENCE:
            raise HTTPException(400, "Bad confidence")
        return {"view": view if view != "all" else None, "camera_id": camera or None, "since": since,
                "confidence": confidence or None, "region": behavior or None}

    def sign_in(request: Request, user: dict):
        request.session.clear()
        request.session["ok"] = True
        request.session["user_id"] = user["id"]

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    # ---------- session ----------
    @app.get("/api/me")
    def me(request: Request):
        ctx = session_ctx(request)
        st = store.get_store(ctx["store_id"]) if ctx else None
        user = ctx["user"] if ctx else None
        if ctx and user is None:
            user = {"id": 0, "name": "Store owner", "email": "", "role": "owner"}
        lab = lab_allowed(ctx)
        return {"authed": ctx is not None,
                "store_name": st["name"] if st else "Oversyte",
                "cameras": len(engine.store_workers(ctx["store_id"])) if ctx else 0,
                "team_mode": lab,  # the dashboard shows the Accuracy lab and labeling tools
                "lab": lab,
                "role": ctx["role"] if ctx else None,
                "ai_review": engine.mode == "visits",
                "signup_open": bool(accounts.get("allow_signup", True)),
                "user": _public_user(user)}

    def _check_new_user(name: str, email: str, password: str) -> tuple[str, str]:
        name, email = name.strip(), _norm_email(email)
        if len(name) < 2:
            raise HTTPException(400, "Enter a name")
        if "@" not in email or "." not in email.split("@")[-1] or len(email) < 5:
            raise HTTPException(400, "Enter a valid email")
        _check_password(password)
        if store.get_user_by_email(email):
            raise HTTPException(409, "An account already exists for that email")
        return name[:60], email

    @app.post("/api/signup")
    async def signup(body: SignupBody, request: Request):
        if not accounts.get("allow_signup", True):
            raise HTTPException(403, "Sign-up is closed. Ask your store owner to add you.")
        ip = client_ip(request)
        if signups.full(ip):
            raise HTTPException(429, "Too many sign-ups from this network. Try again later.")
        name, email = _check_new_user(body.name, body.email, body.password)
        store_name = body.store_name.strip()[:60]
        if len(store_name) < 2:
            raise HTTPException(400, "Enter your store's name")
        signups.hit(ip)
        if not store.has_users():  # the very first account runs this server's own store
            store.rename_store(HOME_STORE, store_name)
            store_id = HOME_STORE
        else:
            store_id = store.add_store(store_name)["id"]
        user = store.add_user(name, email, _hash_password(body.password), store_id, "owner")
        log.info("new store %s (%s)", store_id, store_name)
        sign_in(request, user)
        return {"ok": True, "user": _public_user(user)}

    @app.post("/api/login")
    async def login(body: LoginBody, request: Request):
        ip = client_ip(request)
        if login_fails.full(ip):
            raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
        email = _norm_email(body.email) if body.email else ""
        password = body.password
        user = store.get_user_by_email(email) if email else None
        if user and _verify_password(password, user["password_hash"]):
            sign_in(request, user)
            return {"ok": True, "user": _public_user(user)}
        # The shared password from config.yaml (older installs, the demo): store 1's owner.
        # Never the shipped default: an install nobody configured must not open with "change-me".
        legacy = str(cfg.get("dashboard_password") or "")
        if (not user and legacy and legacy != DEFAULT_PASSWORD
                and hmac.compare_digest(password.encode(), legacy.encode())):
            request.session.clear()
            request.session["ok"] = True
            request.session["legacy_ok"] = True
            return {"ok": True, "legacy": True}
        login_fails.hit(ip)
        # Same pause for every failure, so guessing is slow and the timing doesn't reveal
        # which emails have accounts.
        await asyncio.sleep(1.0)
        raise HTTPException(401, "Wrong email or password")

    @app.post("/api/logout")
    def logout(request: Request):
        request.session.clear()
        return {"ok": True}

    @app.post("/api/me/password")
    async def change_password(body: PasswordBody, ctx: dict = Depends(auth)):
        user = ctx["user"]
        if user is None:
            raise HTTPException(400, "This sign-in uses the shared password from config.yaml")
        if not _verify_password(body.current, user["password_hash"]):
            await asyncio.sleep(1.0)
            raise HTTPException(400, "Your current password is wrong")
        _check_password(body.password)
        store.set_password(user["id"], _hash_password(body.password))
        return {"ok": True}

    # ---------- store and team ----------
    @app.patch("/api/store")
    def rename_store(body: StoreBody, ctx: dict = Depends(owner)):
        name = body.name.strip()[:60]
        if len(name) < 2:
            raise HTTPException(400, "Enter your store's name")
        store.rename_store(ctx["store_id"], name)
        return {"ok": True, "store_name": name}

    @app.get("/api/users")
    def users(ctx: dict = Depends(auth)):
        return [_public_user(u) | {"created": u["created"]} for u in store.list_users(ctx["store_id"])]

    @app.post("/api/users")
    def add_user(body: NewUserBody, ctx: dict = Depends(owner)):
        if body.role not in ROLES:
            raise HTTPException(400, "Bad role")
        name, email = _check_new_user(body.name, body.email, body.password)
        return _public_user(store.add_user(name, email, _hash_password(body.password), ctx["store_id"], body.role))

    @app.put("/api/users/{user_id}/password")
    def reset_password(user_id: int, body: PasswordBody, ctx: dict = Depends(owner)):
        u = store.get_user(user_id)
        if not u or u.get("store_id") != ctx["store_id"]:
            raise HTTPException(404, "Unknown account")
        _check_password(body.password)
        store.set_password(user_id, _hash_password(body.password))
        return {"ok": True}

    @app.delete("/api/users/{user_id}")
    def remove_user(user_id: int, ctx: dict = Depends(owner)):
        if ctx["user"] and ctx["user"]["id"] == user_id:
            raise HTTPException(400, "You can't remove your own account")
        if not store.delete_user(user_id, ctx["store_id"]):
            raise HTTPException(404, "Unknown account")
        return {"ok": True}

    # ---------- incidents ----------
    def _day_bounds():
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return today.timestamp(), (today - timedelta(days=6)).timestamp()

    @app.get("/api/stats")
    def stats(ctx: dict = Depends(auth)):
        return store.stats(ctx["store_id"], *_day_bounds())

    @app.get("/api/overview")
    def overview(ctx: dict = Depends(auth)):
        """Everything the overview page needs in one call."""
        sid = ctx["store_id"]
        mine = engine.store_workers(sid)
        open_by_cam = store.open_by_camera(sid)
        out = {
            "stats": store.stats(sid, *_day_bounds()),
            "kpis": store.kpis(sid),
            "daily": store.daily(sid, 30),
            "health": [w.status() | {"open": open_by_cam.get(w.id, 0)} for w in mine],
            "cameras": {"total": len(mine),
                        "online": sum(w.camera.connected for w in mine),
                        "no_shelves": sum(not engine.zones.get(w.id)["shelf"] for w in mine),
                        "ai_ready": sum(w.status()["ai_ready"] for w in mine)},
            "devices": len(store.subs(sid)),
            "zones": sum(len(engine.zones.get(w.id)["shelf"]) for w in mine),
            "has_test_alert": store.has_test_alert(sid),
            "ai_review": engine.mode == "visits",
            "accuracy": {"catch_rate": None},
        }
        if lab_allowed(ctx):
            res = lab_results()
            s = res.get("summary") or {}
            vids = evaluation.list_videos(eval_dir) if eval_dir.exists() else []
            labeled = sum(evaluation.load_labels(eval_dir, v.name)["done"] for v in vids)
            out["accuracy"] = {"catch_rate": s.get("catch_rate"), "false_alarms_per_hour": s.get("false_alarms_per_hour"),
                               "videos": len(vids), "labeled": labeled, "run_at": res.get("run_at")}
        return out

    @app.get("/api/events")
    def events(status: str | None = None, before: float | None = None, limit: int = 30,
               level: str | None = None, view: str | None = None, camera: str | None = None,
               since: float | None = None, confidence: str | None = None, behavior: str | None = None,
               ctx: dict = Depends(auth)):
        if status and status not in STATUSES:
            raise HTTPException(400, "Bad status")
        if level and level not in LEVELS:
            raise HTTPException(400, "Bad level")
        f = event_filters(view, camera, since, confidence, behavior)
        return [public_event(e) for e in store.list_events(ctx["store_id"], status, before, min(limit, 200), level, **f)]

    @app.get("/api/events/counts")
    def event_counts(camera: str | None = None, since: float | None = None, confidence: str | None = None,
                     behavior: str | None = None, ctx: dict = Depends(auth)):
        f = event_filters(None, camera, since, confidence, behavior)
        f.pop("view")
        return store.counts(ctx["store_id"], **f)

    @app.post("/api/events/bulk")
    def bulk(body: BulkBody, ctx: dict = Depends(auth)):
        if body.status is not None and body.status not in STATUSES:
            raise HTTPException(400, "Bad status")
        done = 0
        for eid in body.ids[:500]:
            if store.get_event(eid, ctx["store_id"]):
                store.review(eid, body.status, None, who(ctx), body.assignee)
                done += 1
        return {"ok": True, "updated": done}

    @app.get("/api/activity")
    def activity(days: int = 7, ctx: dict = Depends(auth)):
        """Incident times for the heatmap (the browser buckets them in local time)."""
        return {"times": store.event_times(ctx["store_id"], time.time() - min(days, 90) * 86400)}

    @app.get("/api/events/{eid}")
    def event(eid: str, ctx: dict = Depends(auth)):
        return public_event(own_event(eid, ctx))

    @app.patch("/api/events/{eid}")
    def review(eid: str, body: ReviewBody, ctx: dict = Depends(auth)):
        own_event(eid, ctx)
        try:
            store.review(eid, body.status, body.notes, who(ctx), body.assignee)
        except ValueError:
            raise HTTPException(400, "Bad status")
        return public_event(store.get_event(eid))

    @app.delete("/api/events/{eid}")
    def delete(eid: str, ctx: dict = Depends(auth)):
        ev = store.get_event(eid, ctx["store_id"])
        if ev:
            engine.delete_files(ev)
            store.delete_event(eid)
        return {"ok": True}

    @app.post("/api/test-alert")
    def test_alert(body: TestBody, ctx: dict = Depends(auth)):
        if body.camera_id:
            worker(body.camera_id, ctx)
        return public_event(engine.test_alert(ctx["store_id"], body.camera_id))

    @app.get("/api/export.zip")
    def export(ids: str | None = None, ctx: dict = Depends(auth)):
        """Clips + labels: the chosen incidents (ids=a,b,c), or every reviewed one. For police reports,
        insurance, or training a better model later."""
        if ids:
            rows = [e for e in (store.get_event(i, ctx["store_id"]) for i in ids.split(",")[:200]) if e]
        else:
            rows = [e for e in store.list_events(ctx["store_id"], limit=100000) if e["status"] in ("theft", "false_alarm")]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            csvbuf = io.StringIO()
            wr = csv.writer(csvbuf)
            wr.writerow(["id", "label", "camera_id", "time", "score", "region", "reason", "notes", "clip"])
            for e in rows:
                wr.writerow([e["id"], e["status"], e["camera_id"],
                             datetime.fromtimestamp(e["ts"]).isoformat(timespec="seconds"),
                             e["score"], e["region"], e["reason"], e["notes"], e["clip"]])
                if e["clip"] and (engine.clips_dir / e["clip"]).exists():
                    z.write(engine.clips_dir / e["clip"], f"clips/{e['clip']}")
            z.writestr("labels.csv", csvbuf.getvalue())
        return Response(buf.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="oversyte-labels-{int(time.time())}.zip"'})

    # ---------- media (files are named after their incident) ----------
    @app.get("/media/clips/{name}")
    def clip(name: str, ctx: dict = Depends(auth)):
        own_event(Path(_safe_name(name)).stem, ctx)
        p = engine.clips_dir / name
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="video/mp4")

    @app.get("/media/thumbs/{name}")
    def thumb(name: str, request: Request, sig: str | None = None):
        _safe_name(name)
        if not _check_sig(name, sig):  # signed links also work in phone notifications
            ctx = session_ctx(request)
            if ctx is None:
                raise HTTPException(401)
            own_event(Path(name).stem, ctx)
        p = engine.thumbs_dir / name
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    # ---------- cameras ----------
    @app.get("/api/cameras")
    def cameras(ctx: dict = Depends(auth)):
        open_by_cam = store.open_by_camera(ctx["store_id"])
        return [w.status() | {"open": open_by_cam.get(w.id, 0)} for w in engine.store_workers(ctx["store_id"])]

    # Add camera wizard: test a camera's address (returns a snapshot), then save it.
    @app.post("/api/cameras/test")
    async def test_camera(body: CameraBody, ctx: dict = Depends(auth)):
        url = body.stream_url()
        res = await run_in_threadpool(camera_setup.probe, url)
        jpeg = res.pop("jpeg", None)
        if jpeg:
            res["snapshot"] = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
        res["address"] = camera_setup.mask(url)
        return res

    @app.post("/api/cameras")
    def add_camera(body: CameraBody, ctx: dict = Depends(auth)):
        url = body.stream_url()
        mine = engine.store_workers(ctx["store_id"])
        limit = int(accounts.get("max_cameras_per_store") or 0)
        if limit and len(mine) >= limit:
            raise HTTPException(400, f"Your plan includes up to {limit} cameras. Contact us to add more.")
        if any(w.camera.source == url for w in mine):
            raise HTTPException(409, "This camera is already connected")
        return engine.add_camera(ctx["store_id"], body.name, url, body.brand).status()

    @app.delete("/api/cameras/{cam_id}")
    def remove_camera(cam_id: str, ctx: dict = Depends(owner)):
        w = worker(cam_id, ctx)
        if w.added_from != "dashboard":
            raise HTTPException(400, "This camera is set up in config.yaml; remove it there.")
        engine.remove_camera(cam_id)
        return {"ok": True}

    @app.get("/api/cameras/{cam_id}/snapshot.jpg")
    def snapshot(cam_id: str, overlay: int = 0, ctx: dict = Depends(auth)):
        w = worker(cam_id, ctx)
        jpg = w.overlay_jpeg() if overlay else w.camera.latest_jpeg()
        if not jpg:
            raise HTTPException(503, "No video yet")
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/cameras/{cam_id}/live")
    async def live(cam_id: str, request: Request, overlay: int = 1, ctx: dict = Depends(auth)):
        """MJPEG stream; overlay=0 is the plain picture (what store owners see), 1 adds the AI's view."""
        w = worker(cam_id, ctx)
        grab = w.overlay_jpeg if overlay else w.camera.latest_jpeg

        async def gen():
            while not await request.is_disconnected():
                jpg = await run_in_threadpool(grab)
                if jpg:
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                await asyncio.sleep(0.15)

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/cameras/{cam_id}/zones")
    def get_zones(cam_id: str, ctx: dict = Depends(auth)):
        worker(cam_id, ctx)
        return engine.zones.get(cam_id)

    @app.put("/api/cameras/{cam_id}/zones")
    def put_zones(cam_id: str, body: ZonesBody, ctx: dict = Depends(auth)):
        worker(cam_id, ctx)
        engine.zones.set(cam_id, body.model_dump())
        return engine.zones.get(cam_id)

    # ---------- push ----------
    @app.get("/api/push/key")
    def push_key(ctx: dict = Depends(auth)):
        return {"key": pusher.public_key}

    @app.post("/api/push/subscribe")
    def subscribe(body: SubBody, ctx: dict = Depends(auth)):
        if "endpoint" not in body.subscription or "keys" not in body.subscription:
            raise HTTPException(400, "Bad subscription")
        store.add_sub(body.subscription, body.label[:60], ctx["store_id"])
        return {"ok": True}

    @app.post("/api/push/unsubscribe")
    def unsubscribe(body: UnsubBody, ctx: dict = Depends(auth)):
        store.remove_sub(body.endpoint, ctx["store_id"])
        return {"ok": True}

    @app.get("/api/push/devices")
    def devices(ctx: dict = Depends(auth)):
        return [{"label": s["label"] or "Unnamed device", "created": s["created"],
                 "endpoint": s["endpoint"]} for s in store.subs(ctx["store_id"])]

    # ---------- accuracy lab (Oversyte staff: labeling test videos) ----------
    eval_dir: Path = cfg["eval_dir"]

    def lab_video(name: str) -> Path:
        p = evaluation.dirs(eval_dir)["videos"] / _safe_name(name)
        if not p.is_file() or p.suffix.lower() not in evaluation.VIDEO_EXTS:
            raise HTTPException(404, "Unknown video")
        return p

    def lab_results() -> dict:
        p = eval_dir / "results.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except ValueError:
            return {}

    @app.get("/api/lab", dependencies=[Depends(lab_auth)])
    def lab_list():
        res = lab_results()
        vids = []
        for p in evaluation.list_videos(eval_dir):
            lb = evaluation.load_labels(eval_dir, p.name)
            r = res.get("videos", {}).get(p.name)
            vids.append({"name": p.name, **evaluation.video_info(p), "done": lb["done"],
                         "events": len(lb["events"]), "zones": evaluation.zone_count(lb),
                         "angles": len(lb["scenes"]), "labeled_by": lb.get("labeled_by", ""),
                         "quality": res.get("quality", {}).get(p.name),
                         "result": {k: r[k] for k in ("caught", "events", "false_alarms")} if r else None})
        return {"folder": str(evaluation.dirs(eval_dir)["videos"]), "videos": vids,
                "types": evaluation.EVENT_TYPES,
                "results": {k: res.get(k) for k in ("run_at", "threshold", "setup", "summary", "sweep")}
                if res.get("summary") else None}

    @app.get("/api/lab/{name}/playable", dependencies=[Depends(lab_auth)])
    def lab_playable(name: str):
        st = evaluation.preview_status(eval_dir, lab_video(name))
        return {"ready": st["ready"], "error": st.get("error")}

    @app.get("/api/lab/{name}/video", dependencies=[Depends(lab_auth)])
    def lab_file(name: str):
        st = evaluation.preview_status(eval_dir, lab_video(name))
        if not st["ready"]:
            raise HTTPException(409, st.get("error") or "Video is still being prepared")
        p = st["file"]
        return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "video/mp4")

    @app.get("/api/lab/{name}/labels", dependencies=[Depends(lab_auth)])
    def lab_labels(name: str):
        lab_video(name)
        res = lab_results()
        return {"labels": evaluation.load_labels(eval_dir, name),
                "result": res.get("videos", {}).get(name),
                "quality": res.get("quality", {}).get(name)}

    @app.put("/api/lab/{name}/labels", dependencies=[Depends(lab_auth)])
    def lab_save(name: str, body: dict):
        lab_video(name)
        return evaluation.save_labels(eval_dir, name, body)

    @app.get("/api/lab/{name}/cuts", dependencies=[Depends(lab_auth)])
    def lab_cuts(name: str):
        return {"cuts": evaluation.detect_cuts(eval_dir, lab_video(name))}

    @app.post("/api/lab/upload", dependencies=[Depends(lab_auth)])
    def lab_upload(file: UploadFile = File(...)):
        name = Path(file.filename or "").name.replace(" ", "_")
        if Path(name).suffix.lower() not in evaluation.VIDEO_EXTS:
            raise HTTPException(400, "Not a video file (mp4, mov, avi, mkv…)")
        dest = evaluation.dirs(eval_dir)["videos"] / name
        if dest.exists():
            dest = dest.with_name(f"{dest.stem}_{int(time.time())}{dest.suffix}")
        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f, 1024 * 1024)
        return {"name": dest.name}

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    def _auth_page(name: str) -> Response:
        html = (WEB_DIR / "auth" / f"{name}.html").read_text(encoding="utf-8")
        for asset in ("styles.css", "auth/auth.js"):
            v = int((WEB_DIR / asset).stat().st_mtime)
            html = html.replace(f'"/{asset}"', f'"/{asset}?v={v}"')
        return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})

    # ---------- auth pages ----------
    @app.get("/auth", include_in_schema=False)
    @app.get("/auth/", include_in_schema=False)
    @app.get("/auth/login", include_in_schema=False)
    def auth_login(request: Request):
        if session_ctx(request):
            return RedirectResponse("/", status_code=303)
        return _auth_page("login")

    @app.get("/auth/signup", include_in_schema=False)
    def auth_signup(request: Request):
        if session_ctx(request):
            return RedirectResponse("/", status_code=303)
        return _auth_page("signup")

    # ---------- dashboard (PWA) ----------
    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def index(request: Request):
        """The page, with each file's URL stamped by its last-modified time
        (/app.js?v=…), so a browser can never keep running an old copy after an update."""
        if not session_ctx(request):
            return RedirectResponse("/auth/login?next=/", status_code=303)
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        for name in ("app.js", "styles.css"):
            v = int((WEB_DIR / name).stat().st_mtime)
            html = html.replace(f'"/{name}"', f'"/{name}?v={v}"')
        return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/sw.js")
    def sw():
        return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app
