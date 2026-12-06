"""Build a demo store ("Corner Market") for investor demos and screenshots.

Everything shown is real: the cameras are test videos played on a loop, and every incident is a shelf
visit from those videos that the vision AI actually reviewed (eval/vision/visit_answers_openai.json,
gpt-5-mini), with its real verdict and description. Incidents are spread over the last week; older
ones are already reviewed according to the labels (theft confirmed / dismissed), today's are open.

    python tools/make_demo.py               # creates demo/ (config.yaml + data/); replaces an older one
    python run.py --config demo/config.yaml # then sign in with the login it prints

Needs the eval cache (run eval.py once) and the AI answers (tools/visit_review.py --model gpt-5-mini).
"""
import argparse
import json
import shutil
import sys
import time
import uuid
from pathlib import Path

import cv2
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from visit_review import covers, find_visits  # noqa: E402

from oversyte import evaluation as ev  # noqa: E402
from oversyte.clips import write_clip  # noqa: E402
from oversyte.config import load_config  # noqa: E402
from oversyte.server import _hash_password  # noqa: E402
from oversyte.storage import HOME_STORE, Store  # noqa: E402
from oversyte.verify import VISIT_PROMPT_VERSION  # noqa: E402

STORE = "Corner Market"
CAMERAS = {  # test video -> camera
    "video-20": ("front-counter", "Front counter"),
    "video-13": ("snack-aisle", "Snack aisle"),
    "video-21": ("accessories", "Accessories aisle"),
    "video-11": ("coffee-bar", "Coffee bar"),
    "video-07": ("back-office", "Back office"),
}
OWNER = ("Alex Morgan", "demo@cornermarket.test", "demo-password")
STAFF = ("Dana Lee", "dana@cornermarket.test", "demo-password")
ANSWER_KEY = f"{VISIT_PROMPT_VERSION}|gpt-5-mini|low|"
SCORE = {"high": 0.9, "medium": 0.78, "low": 0.62}


def clip_frames(path: Path, start: float, end: float, t0: float, fps: float = 12, max_w: int = 960):
    """[(absolute ts, jpeg)] for the video between start and end, re-timed so `start` is at t0."""
    cap = cv2.VideoCapture(str(path))
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, start) * 1000)
    out, next_t = [], max(0.0, start)
    while True:
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        ok, frame = cap.read()
        if not ok or t > end:
            break
        if t + 1e-6 < next_t:
            continue
        next_t += 1 / fps
        h, w = frame.shape[:2]
        if w > max_w:
            frame = cv2.resize(frame, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)
        out.append((t0 + (t - start), cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()))
    cap.release()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "demo"))
    ap.add_argument("--port", type=int, default=8100)
    args = ap.parse_args()
    out = Path(args.out)
    marker = out / ".oversyte-demo"
    data = out / "data"
    if data.exists() or (out / "config.yaml").exists():
        if not marker.exists():  # never delete a folder this script didn't make
            sys.exit(f"{out} already has a config.yaml or data/ that this script didn't create. "
                     "Pick another folder with --out, or move those files first.")
        shutil.rmtree(data, ignore_errors=True)
    (data / "clips").mkdir(parents=True)
    marker.write_text("Created by tools/make_demo.py; safe to rebuild.\n")

    real = load_config(ROOT / "config.yaml")
    answers = json.loads((real["eval_dir"] / "vision" / "visit_answers_openai.json").read_text(encoding="utf-8"))
    print("Finding shelf visits in the test videos (uses the eval cache)…")
    visits, thefts, _, _ = find_visits(real)

    picked = []
    for v in visits:
        stem = Path(v["video"]).stem
        a = answers.get(ANSWER_KEY + v["id"])
        if stem in CAMERAS and a and a.get("verdict") in ("theft", "suspicious"):
            picked.append((v, a, any(covers(v, t) for t in thefts)))
    print(f"{len(picked)} real AI-reviewed incidents from {len(CAMERAS)} cameras")
    # round-robin over cameras, so today's open incidents come from different cameras
    by_cam = {}
    for row in picked:
        by_cam.setdefault(Path(row[0]["video"]).stem, []).append(row)
    picked = [r for i in range(max(map(len, by_cam.values()))) for rows in by_cam.values() if i < len(rows) for r in [rows[i]]]

    # spread over the last week in store hours; the newest few stay open
    now = time.time()
    today = [now - m * 60 for m in (14, 47, 96, 158, 231)]
    past = []
    for d in range(1, 7):
        for h in (11.25, 15.5, 19.75):
            day = time.localtime(now - d * 86400)
            past.append(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, int(h), int(h % 1 * 60), 0, 0, 0, -1)))
    slots = today + past

    store = Store(data / "oversyte.db")
    store.ensure_home_store(STORE)
    store.add_user(OWNER[0], OWNER[1], _hash_password(OWNER[2]), HOME_STORE, "owner")
    store.add_user(STAFF[0], STAFF[1], _hash_password(STAFF[2]), HOME_STORE, "staff")

    for i, ((v, a, truth), ts) in enumerate(zip(picked, slots)):
        cam_id, cam_name = CAMERAS[Path(v["video"]).stem]
        first = v["reach_times"][0]
        frames = clip_frames(real["eval_dir"] / "videos" / v["video"], v["start"], v["end"], ts - (first - v["start"]))
        eid = uuid.uuid4().hex
        ok = write_clip(frames, data / "clips" / f"{eid}.mp4", data / "thumbs" / f"{eid}.jpg", 12, ts, None, [], cam_name)
        is_open = i < len(today)
        status = "new" if is_open else ("theft" if truth else "false_alarm")
        method = a.get("method")
        store.add_event({
            "id": eid, "store_id": HOME_STORE, "camera_id": cam_id, "camera_name": cam_name, "ts": ts,
            "score": SCORE.get(a.get("confidence"), 0.62), "region": None if method in (None, "none") else method,
            "reason": a["description"], "clip": f"{eid}.mp4" if ok else None, "thumb": f"{eid}.jpg" if ok else None,
            "is_test": 0, "level": "alert" if a["verdict"] == "theft" else "review",
            "ai": json.dumps({k: a[k] for k in ("verdict", "confidence", "method", "item_seen", "description") if k in a}),
            "status": status, "reviewed_at": None if is_open else ts + 95 + i * 23,
            "reviewed_by": None if is_open else (STAFF[0] if i % 2 else OWNER[0]),
            "assignee": STAFF[0] if i == 1 else None,
        })
        print(f"  {cam_name:<18} {time.strftime('%a %H:%M', time.localtime(ts))}  {a['verdict']:<10} -> {status}")

    zones = {}
    for stem, (cam_id, _) in CAMERAS.items():
        scene = ev.scenes_of(ev.load_labels(real["eval_dir"], f"{stem}.mp4"))[0]
        zones[cam_id] = {"shelf": scene.get("shelf", []), "ignore": scene.get("ignore", [])}
    (data / "zones.json").write_text(json.dumps(zones, indent=1))

    cfg = {
        "store_name": STORE, "team_mode": False, "data_dir": "data", "eval_dir": str(real["eval_dir"]),
        "public_url": f"http://localhost:{args.port}", "dashboard_password": "change-me",
        "server": {"host": "127.0.0.1", "port": args.port},
        "accounts": {"allow_signup": False},
        "detection": {"pose_model": str(ROOT / "models" / "yolo11n-pose.pt"), "object_model": str(ROOT / "models" / "yolo11n.pt"),
                      "analysis_fps": 3, "idle_analysis_fps": 1,
                      # without an AI key the old pose rules would flag the looping videos every few
                      # minutes; the demo only shows incidents the AI reviewed
                      "alert_threshold": 2.0},
        # live AI review only runs if OPENAI_API_KEY is set; otherwise the demo cameras just play
        "verification": {"enabled": True, "max_reviews_per_camera_hour": 30},
        "clips": {"retention_days": 3650},
        "cameras": [{"id": cid, "name": name, "source": str(real["eval_dir"] / "videos" / f"{stem}.mp4"), "loop": True}
                    for stem, (cid, name) in CAMERAS.items()],
    }
    (out / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    print(f"\nDemo store ready in {out}\n  python run.py --config {out / 'config.yaml'}\n"
          f"  open http://localhost:{args.port} and sign in as {OWNER[1]} / {OWNER[2]}")


if __name__ == "__main__":
    main()
