"""Why did Oversyte miss a theft, or raise a false alarm? Replays the saved AI output (from
eval.py's cache, so it takes seconds) through the theft rules and reports, for every labeled
theft, how far each nearby person's hands got:

    reach a shelf -> carry -> conceal (pocket / waistband / bag) -> score above the threshold

    python tools/explain_misses.py                 # every finished video (run eval.py first)
    python tools/explain_misses.py --only video-05
    python tools/explain_misses.py --all           # also list thefts that were caught
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

from oversyte import evaluation as ev  # noqa: E402
from oversyte.concealment import (KPT_CONF, L_WRIST, R_WRIST, ConcealmentDetector, Person,  # noqa: E402
                                  arm_extended, body_geometry, conceal_region, in_polygons)
from oversyte.config import load_config  # noqa: E402

PHASES = ["idle", "reaching", "carrying", "concealing"]


class TracingDetector(ConcealmentDetector):
    """The real theft rules, plus a record of what every hand was doing on every frame."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.trace = []        # (t, track_id, hand, visible, on_shelf, region, phase)
        self.near_misses = []  # sequences that completed but scored below the threshold

    def update(self, ts, persons, items=(), bags=(), shelf_polys=(), ignore_polys=()):
        before = {id(d) for d in self.below_threshold}
        out = super().update(ts, persons, items, bags, shelf_polys, ignore_polys)
        self.near_misses += [d for d in self.below_threshold if id(d) not in before]
        for p in persons:
            st = self.tracks.get(p.track_id)
            g = body_geometry(p.kpts, p.box)
            for hand, idx in (("left", L_WRIST), ("right", R_WRIST)):
                w = p.kpts[idx]
                vis = bool(w[2] >= KPT_CONF and g is not None and st is not None)
                pt = (float(w[0]), float(w[1]))
                on_shelf = vis and (in_polygons(pt, shelf_polys) if shelf_polys else arm_extended(pt, g))
                region = conceal_region(pt, g, bags) if vis else None
                phase = st.hands[hand].phase if st else "ignored"
                self.trace.append((ts, p.track_id, hand, vis, on_shelf, region, phase))
        return out


def replay(extracted, labels, det_cfg):
    """evaluation.replay with tracing; returns (alerts, trace, near misses, angle of each time)."""
    w, h = extracted["size"]
    to_px = lambda polys: [np.array([[x * w, y * h] for x, y in p], np.float32) for p in polys]
    scenes = [(s["start"], to_px(s.get("shelf", [])), to_px(s.get("ignore", []))) for s in ev.scenes_of(labels)]
    si, (_, shelf, ignore) = 0, scenes[0]
    det = TracingDetector(det_cfg)
    alerts, trace, near = [], [], []
    for t, persons, items, bags in extracted["frames"]:
        if si + 1 < len(scenes) and t >= scenes[si + 1][0]:
            while si + 1 < len(scenes) and t >= scenes[si + 1][0]:
                si += 1
            _, shelf, ignore = scenes[si]
            trace += det.trace
            near += det.near_misses
            det = TracingDetector(det_cfg)
        busy = det.busy()
        ps = [Person(tid, box, k) for tid, box, k in persons]
        alerts += det.update(t, ps, items if busy else [], bags if busy else [], shelf, ignore)
    trace += det.trace
    near += det.near_misses
    zones_at = lambda t: len(scenes[max(i for i, s in enumerate(scenes) if s[0] <= t)][1])
    return alerts, trace, near, zones_at


def diagnose(t, trace, near, zones, before=8.0, after=4.0, threshold=0.6, theft_type=""):
    """How far the theft sequence got around labeled time t, and the most likely reason."""
    if theft_type == "grab_run":
        return "NO RULE", "grab-and-run isn't detected yet (Oversyte only looks for concealment)", []
    win = [r for r in trace if t - before <= r[0] <= t + after]
    if not win:
        return "NO PERSON", "nobody was detected around this moment (blocked view, too small, or off-camera)", []
    hands = defaultdict(list)
    for r in win:
        hands[(r[1], r[2])].append(r)
    best, lines, stuck_on_shelf, cooled = -1, [], False, False
    for (tid, hand), rows in sorted(hands.items()):
        if any(r[6] == "concealing" for r in rows):
            cooled = True  # got all the way, yet no alert: the person's 30 s alert cooldown
        if not any(r[6] in ("carrying", "concealing") for r in rows) and sum(r[4] for r in rows) >= 3:
            stuck_on_shelf = True
        vis = sum(r[3] for r in rows) / len(rows)
        shelf = sum(r[4] for r in rows)
        regions = sorted({r[5] for r in rows if r[5] and r[6] in ("carrying", "concealing")})
        top = max((PHASES.index(r[6]) for r in rows if r[6] in PHASES), default=0)
        best = max(best, top)
        lines.append(f"person #{tid} {hand:5s}: wrist visible {vis:4.0%}, on shelf {shelf} frame(s), "
                     f"furthest step: {PHASES[top]}" + (f", concealment spots: {', '.join(regions)}" if regions else ""))
    nm = [d for d in near if t - before <= d.ts <= t + after]
    if nm:
        d = max(nm, key=lambda d: d.score)
        return ("SCORED TOO LOW", f"the full sequence happened ({d.region}) but scored {d.score:.2f}, "
                f"below the {threshold} threshold: {d.reason}", lines)
    if max((r[3] for r in win), default=False) is False:
        return "WRIST NOT SEEN", "people were detected but their wrists never were (blocked, back to camera)", lines
    if best <= 0 or (best == 1 and not any(r[4] for r in win)):
        why = ("no shelf zones are drawn for this camera angle, and the 'arm stretched out' fallback "
               "never fired" if not zones else "the hand never entered a drawn shelf zone (zones may not "
               "cover where the item was taken from)")
        return "NO REACH", why, lines
    if best == 1 and stuck_on_shelf:
        return ("NEVER LEFT SHELF", "the hand was inside a shelf zone but never left it (the zone may also cover "
                "where people stand or carry items)", lines)
    if best == 1:
        return "REACH TOO SHORT", "the hand touched the shelf but left within the minimum reach time", lines
    if best == 2:
        return ("NOT CONCEALED", "the hand left the shelf but never stayed at a pocket, waistband or bag long "
                "enough (or did so more than the allowed seconds after the reach)", lines)
    if cooled:
        return ("COOLDOWN", "the full sequence happened, but this person had alerted in the last 30 s, so it "
                "was suppressed (an earlier false alarm used up the alert, or the label's time is off)", lines)
    return "OTHER", "the sequence reached the concealing step but produced no alert", lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--only", help="only videos whose file name contains this text")
    ap.add_argument("--tolerance", type=float, default=4.0)
    ap.add_argument("--all", action="store_true", help="also show thefts that were caught")
    args = ap.parse_args()

    cfg = load_config(args.config)
    det_cfg, eval_dir = dict(cfg["detection"]), cfg["eval_dir"]
    tally, fa_tally, miss_count = defaultdict(int), defaultdict(int), 0
    for v in ev.list_videos(eval_dir):
        if args.only and args.only not in v.name:
            continue
        lb = ev.load_labels(eval_dir, v.name)
        if not lb["done"]:
            continue
        cache = ev.dirs(eval_dir)["cache"] / f"{v.name}.{ev._cache_key(v, det_cfg, cfg['clips'])}.pkl"
        if not cache.exists():
            print(f"{v.name}: not analysed yet, run eval.py first")
            continue
        ex = ev.extract(v, eval_dir, det_cfg, cfg["clips"])
        alerts, trace, near, zones_at = replay(ex, lb, det_cfg)
        pairs, missed, fas = ev.match(alerts, lb["events"], args.tolerance, args.tolerance)
        shown = [(e, True) for e, _ in pairs] if args.all else []
        if not (missed or fas or shown):
            continue
        print(f"\n=== {v.name} ===  {len(pairs)}/{len(lb['events'])} caught, {len(fas)} false alarm(s)"
              + (f"   notes: {lb.get('notes')}" if lb.get("notes") else ""))
        for e in sorted(missed, key=lambda e: e["t"]):
            miss_count += 1
            kind, why, lines = diagnose(e["t"], trace, near, zones_at(e["t"]),
                                        threshold=det_cfg["alert_threshold"], theft_type=e["type"])
            tally[kind] += 1
            print(f"  MISSED  {e['t']:6.1f}s  {e['type']:<10} -> {kind}: {why}")
            for ln in lines[:6]:
                print(f"            {ln}")
        for e, _ in shown:
            print(f"  caught  {e['t']:6.1f}s  {e['type']}")
        for d in fas:
            near_label = min((abs(d.ts - e["t"]) for e in lb["events"]), default=None)
            hint = (f"; a labeled theft is {near_label:.1f}s away (timing?)"
                    if near_label is not None and near_label <= 10 else "")
            fallback = d.reason.startswith("Reached out")
            fa_tally["no shelf zones (arm-out fallback)" if fallback else f"{d.region} after a shelf reach"] += 1
            print(f"  FALSE   {d.ts:6.1f}s  score {d.score:.2f}  {d.reason}{hint}")

    if miss_count or fa_tally:
        print("\n=== Summary ===")
        print("Missed thefts, by where the sequence broke down:")
        for k, n in sorted(tally.items(), key=lambda x: -x[1]):
            print(f"  {n:3d}  {k}")
        print("False alarms, by kind:")
        for k, n in sorted(fa_tally.items(), key=lambda x: -x[1]):
            print(f"  {n:3d}  {k}")


if __name__ == "__main__":
    main()
