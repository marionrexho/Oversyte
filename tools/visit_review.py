"""Experiment: send EVERY shelf visit to a vision AI, not only the moments the concealment rules flag.

Today an alert needs the pose rules to see "reach -> carry -> hold at pocket", which they spot in
only a few of the labeled thefts. Here the rules only find *visits* (someone's hand in a shelf zone;
reaches less than MERGE_GAP s apart are one visit) and the AI judges each one, with better evidence
than the product sends today:
  - the whole visit, from just before the first reach until VISIT_AFTER s after the last one
  - more frames (up to MAX_STEPS), each paired with a zoomed crop of the person who reached
  - a three-way answer: theft / suspicious / normal (employee cash theft included)

Scores it end to end against the labels: thefts caught, false alarms per hour, cost per review.

    python tools/visit_review.py --dry-run          # find visits, save frames, estimate cost
    python tools/visit_review.py --limit 5          # ask about 5 visits first
    python tools/visit_review.py                    # the rest (answers are saved; never paid twice)
    python tools/visit_review.py --provider anthropic

Needs eval.py to have run (it uses the cached detections) and OPENAI_API_KEY / ANTHROPIC_API_KEY
set in this terminal. Frames go to eval/vision/visits/<visit>/, answers to
eval/vision/visit_answers_<provider>.json.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from explain_misses import replay  # noqa: E402

from oversyte import evaluation as ev  # noqa: E402
from oversyte import verify  # noqa: E402
from oversyte.config import load_config  # noqa: E402
from oversyte.verify import (VISIT_PROMPT_VERSION as PROMPT_VERSION, VISIT_QUESTION, VISIT_SCHEMA,  # noqa: E402
                             VISIT_SYSTEM)

MERGE_GAP = 10.0      # reaches closer than this are one visit
VISIT_BEFORE = 2.0    # clip starts this long before the first reach
VISIT_AFTER = 10.0    # ...and ends this long after the last one (to see where the item goes)
MAX_SPAN = 18.0       # a visit longer than this is split, so clips stay under ~30 s
COVER_AFTER = 12.0    # a theft counts as "in" a visit if a reach happened up to this long before it
MIN_STEPS, MAX_STEPS, STEP_S = 12, 20, 0.75
FULL_W, CROP_MAX = 960, 512
PROVIDERS = {
    "openai": {"model": "gpt-5", "price": (1.25, 10.00), "key": "OPENAI_API_KEY"},
    "anthropic": {"model": "claude-opus-5-5", "price": (4.00, 20.00), "key": "ANTHROPIC_API_KEY"},
}


# ---------- 1. visits ----------
def find_visits(cfg) -> tuple[list[dict], list[dict], float, list[str]]:
    """(visits, labeled thefts, hours of footage, videos without shelf zones)."""
    eval_dir, det_cfg = cfg["eval_dir"], dict(cfg["detection"])
    visits, thefts, seconds, no_zones = [], [], 0.0, []
    for v in ev.list_videos(eval_dir):
        lb = ev.load_labels(eval_dir, v.name)
        if not lb["done"]:
            continue
        cache = ev.dirs(eval_dir)["cache"] / f"{v.name}.{ev._cache_key(v, det_cfg, cfg['clips'])}.pkl"
        if not cache.exists():
            sys.exit(f"{v.name}: not analysed yet, run eval.py first")
        ex = ev.extract(v, eval_dir, det_cfg, cfg["clips"])
        seconds += ex["seconds"]
        for e in lb["events"]:
            thefts.append({"video": v.name, "t": float(e["t"]), "kind": e["type"]})
        _, trace, _, zones_at = replay(ex, lb, det_cfg)
        if ev.zone_count(lb) == 0:
            no_zones.append(v.name)
        # a reach counts only inside a drawn shelf zone (as in the product: require_shelf_zones)
        reaches = sorted((r[0], r[1]) for r in trace if r[4] and zones_at(r[0]))
        groups = []
        for t, tid in reaches:  # one visit = reaches < MERGE_GAP apart, spanning at most MAX_SPAN
            if groups and t - groups[-1][-1][0] <= MERGE_GAP and t - groups[-1][0][0] <= MAX_SPAN:
                groups[-1].append((t, tid))
            else:
                groups.append([(t, tid)])
        for g in groups:
            lo, hi = max(0.0, g[0][0] - VISIT_BEFORE), min(ex["seconds"], g[-1][0] + VISIT_AFTER)
            visits.append({"id": f"{v.stem}@{lo:.1f}", "video": v.name, "start": lo, "end": hi,
                           "reaches": g, "reach_times": [t for t, _ in g], "ex": ex})
    return visits, thefts, seconds / 3600, no_zones


def covers(visit, theft) -> bool:
    """The visit's clip shows the theft: a reach in the clip up to COVER_AFTER s before it."""
    return (visit["video"] == theft["video"] and visit["start"] <= theft["t"] <= visit["end"]
            and any(theft["t"] - COVER_AFTER <= t <= theft["t"] + 1 for t in visit["reach_times"]))


# ---------- 2. evidence ----------
def person_box(ex, tid, t):
    """The person's box (in the analysed frame's pixels) at the nearest analysed time, or None."""
    best = None
    for ft, persons, _, _ in ex["frames"]:
        if abs(ft - t) > 1.5:
            continue
        for ptid, box, _ in persons:
            if ptid == tid and (best is None or abs(ft - t) < best[0]):
                best = (abs(ft - t), box)
    return None if best is None else best[1]


def build_evidence(path: Path, visit) -> list[tuple[str, bytes]]:
    """[(caption, jpeg)]: for each moment a full view and, when the person is found, a zoomed crop."""
    length = visit["end"] - visit["start"]
    steps = int(min(MAX_STEPS, max(MIN_STEPS, round(length / STEP_S))))
    times = [visit["start"] + i * length / (steps - 1) for i in range(steps)]
    ex, aw = visit["ex"], visit["ex"]["size"][0]
    cap = cv2.VideoCapture(str(path))
    out, last_box = [], None
    first_reach = visit["reach_times"][0]
    for t in times:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        rel = f"{t - first_reach:+.1f} s from first reach"
        full = frame if w <= FULL_W else cv2.resize(frame, (FULL_W, int(h * FULL_W / w)), interpolation=cv2.INTER_AREA)
        out.append((f"FULL view, {rel}", encode(full)))
        tid = min(visit["reaches"], key=lambda r: abs(r[0] - t))[1]  # whoever reached closest in time
        box = person_box(ex, tid, t)
        box = box if box is not None else last_box
        if box is None:
            continue
        last_box = box
        s = w / aw
        x1, y1, x2, y2 = (float(c) * s for c in box)
        bw, bh = x2 - x1, y2 - y1
        x1, x2 = max(0, int(x1 - 0.35 * bw)), min(w, int(x2 + 0.35 * bw))
        y1, y2 = max(0, int(y1 - 0.1 * bh)), min(h, int(y2 + 0.1 * bh))
        if x2 - x1 < 16 or y2 - y1 < 16:
            continue
        crop = frame[y1:y2, x1:x2]
        k = CROP_MAX / max(crop.shape[:2])
        crop = cv2.resize(crop, (int(crop.shape[1] * k), int(crop.shape[0] * k)),
                          interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
        out.append((f"ZOOM on the person, {rel}", encode(crop)))
    cap.release()
    return out


def encode(img) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def image_tokens(jpg) -> int:
    """OpenAI 'high detail' estimate: 170 per 512-px tile + 85."""
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    h, w = img.shape[:2]
    if min(h, w) > 768:
        k = 768 / min(h, w)
        h, w = h * k, w * k
    return 85 + 170 * int(np.ceil(w / 512) * np.ceil(h / 512))


# ---------- 3. ask (the product's prompt, oversyte/verify.py) ----------
def ask_openai(client, model, ev_frames, effort):
    return verify.ask_openai(client, model, ev_frames, effort, VISIT_SYSTEM, VISIT_SCHEMA, VISIT_QUESTION)


def ask_claude(client, model, ev_frames, effort):
    return verify.ask_claude(client, model, ev_frames, effort, VISIT_SYSTEM, VISIT_SCHEMA, VISIT_QUESTION)


# ---------- 4. score ----------
def report(visits, thefts, hours, answers, price_in, price_out):
    done = [v for v in visits if v["id"] in answers]
    if not done:
        return
    print("\n" + "=" * 70)
    print(f"  {len(done)}/{len(visits)} visits reviewed, {hours:.2f} h of footage")
    for name, alerting in (("theft only", {"theft"}), ("theft + suspicious", {"theft", "suspicious"})):
        alerts = [v for v in done if answers[v["id"]]["verdict"] in alerting]
        caught = [t for t in thefts if any(covers(v, t) for v in alerts)]
        reviewable = [t for t in thefts if any(covers(v, t) for v in done)]
        fa = [v for v in alerts if not any(covers(v, t) for t in thefts)]
        print(f"\n  Alert on {name}:")
        print(f"    thefts caught:   {len(caught)}/{len(thefts)}   "
              f"({len(caught)}/{len(reviewable)} of those inside a reviewed visit)")
        print(f"    false alarms:    {len(fa)}  ({len(fa) / hours:.1f} per hour of footage)")
        kinds = sorted({t["kind"] for t in thefts})
        print("    by type:         " + ", ".join(
            f"{k} {sum(t in caught for t in thefts if t['kind'] == k)}/{sum(t['kind'] == k for t in thefts)}"
            for k in kinds))
    cost = sum(answers[v["id"]].get("in", 0) * price_in + answers[v["id"]].get("out", 0) * price_out
               for v in done) / 1e6
    per = cost / len(done)
    print(f"\n  Cost: ${cost:.2f} for {len(done)} reviews = ${per:.3f} per review; at "
          f"{len(visits) / hours:.0f} visits per hour of footage: ${per * len(visits) / hours:.2f} per camera-hour")
    print("=" * 70)
    print("Thefts not caught (theft + suspicious):")
    alerts = [v for v in done if answers[v["id"]]["verdict"] in ("theft", "suspicious")]
    for t in thefts:
        if any(covers(v, t) for v in alerts):
            continue
        vs = [v for v in done if covers(v, t)]
        if not vs:
            why = ("visit not reviewed yet" if any(covers(v, t) for v in visits)
                   else "no shelf visit around it")
            print(f"  {t['video']}@{t['t']:.1f} {t['kind']:<10} {why}")
        for v in vs:
            a = answers[v["id"]]
            print(f"  {t['video']}@{t['t']:.1f} {t['kind']:<10} {v['id']}: {a['verdict']} ({a['confidence']}): "
                  f"{a['description'][:120]}")
    print("False alarms (theft + suspicious):")
    for v in alerts:
        if not any(covers(v, t) for t in thefts):
            a = answers[v["id"]]
            print(f"  {v['id']:<20} {a['verdict']} ({a['confidence']}): {a['description'][:120]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", help="only visits whose id contains this text")
    ap.add_argument("--provider", choices=list(PROVIDERS), default="openai")
    ap.add_argument("--model")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--price-in", type=float)
    ap.add_argument("--price-out", type=float)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    prov = PROVIDERS[args.provider]
    model = args.model or prov["model"]
    price_in = prov["price"][0] if args.price_in is None else args.price_in
    price_out = prov["price"][1] if args.price_out is None else args.price_out

    cfg = load_config(args.config)
    out_dir = cfg["eval_dir"] / "vision"
    answers_path = out_dir / f"visit_answers_{args.provider}.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = json.loads(answers_path.read_text(encoding="utf-8")) if answers_path.exists() else {}
    key = lambda v: f"{PROMPT_VERSION}|{model}|{args.effort}|{v['id']}"

    visits, thefts, hours, no_zones = find_visits(cfg)
    covered = [t for t in thefts if any(covers(v, t) for v in visits)]
    print(f"{len(visits)} shelf visits in {hours:.2f} h ({len(visits) / hours:.0f} per hour); "
          f"they cover {len(covered)}/{len(thefts)} labeled thefts")
    if no_zones:
        print(f"Videos with no shelf zones drawn (no visits possible): {', '.join(no_zones)}")
    for t in thefts:
        if t not in covered:
            print(f"  not covered: {t['video']}@{t['t']:.1f} ({t['kind']})")
    if args.only:
        visits = [v for v in visits if args.only in v["id"]]

    todo, tokens = [], 0
    for v in visits:
        frames = build_evidence(cfg["eval_dir"] / "videos" / v["video"], v)
        d = out_dir / "visits" / v["id"].replace("@", "_at_")
        d.mkdir(parents=True, exist_ok=True)
        for i, (cap_, jpg) in enumerate(frames, 1):
            (d / f"{i:02d}_{cap_.split(',')[0].split()[0].lower()}_{cap_.split(', ')[1].split()[0]}s.jpg").write_bytes(jpg)
        v["frames"] = frames
        if key(v) not in saved:
            todo.append(v)
    answered = len(visits) - len(todo)
    if args.limit:
        todo = todo[:args.limit]
    tokens = sum(sum(image_tokens(j) + 12 for _, j in v["frames"]) + 700 for v in todo)
    est = tokens / 1e6 * price_in + len(todo) * 3000 / 1e6 * price_out
    print(f"Asking about {len(todo)} visits now ({answered} answered before). Estimated cost about ${est:.2f} "
          f"({model}, effort {args.effort}). Frames saved to {out_dir / 'visits'}")
    answers = {v["id"]: saved[key(v)] for v in visits if key(v) in saved}
    if args.dry_run or not todo:
        if args.dry_run:
            print("Dry run: nothing sent.")
        report(visits, thefts, hours, answers, price_in, price_out)
        return
    if not os.environ.get(prov["key"]):
        sys.exit(f"Set {prov['key']} in this terminal first.")
    if args.provider == "openai":
        import openai as sdk
        client, ask = sdk.OpenAI(), ask_openai
    else:
        import anthropic as sdk
        client, ask = sdk.Anthropic(), ask_claude

    def run(v):
        err = ""
        for attempt in range(3):
            try:
                return v, ask(client, model, v["frames"], args.effort)
            except (sdk.RateLimitError, sdk.APIConnectionError, sdk.InternalServerError) as e:
                time.sleep(10 * (attempt + 1))
                err = str(e)
            except sdk.APIStatusError as e:
                return v, {"error": f"API error {e.status_code}: {e.message}"}
            except (ValueError, KeyError) as e:
                return v, {"error": f"unreadable answer: {e}"}
        return v, {"error": err}

    spent = 0.0
    with ThreadPoolExecutor(args.workers) as pool:
        for n, fut in enumerate(as_completed([pool.submit(run, v) for v in todo]), 1):
            v, a = fut.result()
            spent += (a.get("in", 0) * price_in + a.get("out", 0) * price_out) / 1e6
            truth = [t for t in thefts if covers(v, t)]
            if "error" not in a:
                saved[key(v)] = a
                answers[v["id"]] = a
                answers_path.write_text(json.dumps(saved, indent=1), encoding="utf-8")
            said = a.get("error") or f"{a['verdict']} ({a['confidence']})"
            print(f"[{n}/{len(todo)}] {v['id']:<20} truth: {'THEFT' if truth else 'normal':<7} -> {said:<22} "
                  f"(${spent:.2f} so far)", flush=True)
    report(visits, thefts, hours, answers, price_in, price_out)


if __name__ == "__main__":
    main()
