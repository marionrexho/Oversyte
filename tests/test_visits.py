"""Shelf visits: when one starts and ends, and what the AI's answer does with it."""
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np

from oversyte.concealment import Person
from oversyte.engine import Engine
from oversyte.verify import visit_action, visit_evidence
from oversyte.visits import Visit, VisitTracker

SHELF = [np.array([[0, 0], [100, 0], [100, 100], [0, 100]], np.float32)]
COUNTER = [np.array([[200, 0], [300, 0], [300, 300], [200, 300]], np.float32)]


def person(tid, wrist, box=(40, 20, 160, 280)):
    k = np.zeros((17, 3), np.float32)
    k[9] = (*wrist, 0.9)
    return Person(tid, box, k)


def run(tracker, frames):
    out = []
    for ts, persons in frames:
        out += tracker.update(ts, persons, SHELF, COUNTER)
    return out


def test_reaches_close_together_are_one_visit_handed_out_after_the_clip():
    tr = VisitTracker()
    frames = [(t, [person(1, (50, 50))]) for t in (0, 0.5, 6)]      # reaches, 5.5 s apart
    frames += [(t, [person(1, (150, 150))]) for t in range(7, 16)]  # hand away from the shelf
    assert run(tr, frames) == []                                    # clip ends 10 s after the last reach
    done = run(tr, [(16.1, [])])
    assert len(done) == 1 and done[0].first == 0 and done[0].last == 6
    assert done[0].start == -2 and done[0].end == 16


def test_a_long_pause_starts_a_new_visit_and_long_visits_are_split():
    tr = VisitTracker()
    done = run(tr, [(0, [person(1, (50, 50))]), (11, [person(1, (50, 50))]), (25, [])])
    assert [v.first for v in done] == [0, 11]
    tr = VisitTracker()
    done = run(tr, [(t, [person(1, (50, 50))]) for t in range(0, 25, 2)] + [(60, [])])
    assert [v.first for v in done] == [0, 20]                       # 18 s at most per visit


def test_no_shelf_zones_or_staff_behind_counter_means_no_visits():
    tr = VisitTracker()
    assert tr.update(0, [person(1, (50, 50))], [], []) == [] and not tr.busy()
    behind = person(2, (50, 50), box=(220, 20, 280, 280))          # feet inside the counter zone
    assert run(tr, [(0, [behind]), (30, [])]) == []


def test_answers_map_to_actions():
    assert visit_action({"verdict": "theft"}) == "alert"
    assert visit_action({"verdict": "suspicious"}) == "review"
    assert visit_action({"verdict": "normal"}) is None
    assert visit_action({"error": "timeout"}) is None and visit_action(None) is None


def jpeg(color):
    img = np.full((240, 320, 3), color, np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_evidence_pairs_full_view_with_a_zoom_on_the_person():
    now = 1000.0
    frames = [(now + i / 12, jpeg(i % 255)) for i in range(-30, 150)]
    visit = Visit([(now, 7), (now + 3, 7)])
    ev = visit_evidence(frames, visit, lambda tid, ts: (100, 50, 160, 200) if tid == 7 else None)
    caps = [c for c, _ in ev]
    assert caps[0].startswith("FULL") and caps[1].startswith("ZOOM")
    assert sum(c.startswith("FULL") for c in caps) == sum(c.startswith("ZOOM") for c in caps) >= 12


class FakeVerifier:
    enabled = True
    last_error = None

    def __init__(self, verdict):
        self.verdict = verdict

    def allow(self, cam):
        return True

    def review_visit(self, evidence):
        assert evidence
        return dict(self.verdict)


def review(tmp_path, verdict):
    cfg = {"data_dir": tmp_path, "clips": {"pre_seconds": 6, "post_seconds": 0, "fps": 12},
           "cameras": [], "detection": {}}
    saved, notified = [], []
    eng = Engine(cfg, store=SimpleNamespace(add_event=saved.append), pusher=None)
    eng.verifier = FakeVerifier(verdict)
    eng.notify = notified.append
    now = time.time() - 20
    frames = [(now - 2 + i / 12, jpeg(80)) for i in range(12 * 14)]
    camera = SimpleNamespace(name="Aisle 1", frames_between=lambda a, b: [f for f in frames if a <= f[0] <= b])
    worker = SimpleNamespace(id="aisle1", store_id=7, camera=camera, annotations=[],
                             box_at=lambda tid, ts: (100, 50, 160, 200))
    ev = eng._review_visit(worker, Visit([(now, 3), (now + 1, 3)]))
    return ev, saved, notified


def test_theft_alerts_phones_suspicious_goes_to_review_normal_is_dropped(tmp_path):
    ev, saved, notified = review(tmp_path, {"verdict": "theft", "confidence": "high", "method": "pocket",
                                            "item_seen": True, "description": "Man pockets candy"})
    assert ev["level"] == "alert" and ev["store_id"] == 7 and notified and saved
    assert ev["reason"] == "Man pockets candy" and json.loads(ev["ai"])["verdict"] == "theft" and ev["clip"]
    ev, saved, notified = review(tmp_path, {"verdict": "suspicious", "confidence": "medium", "method": "bag",
                                            "item_seen": True, "description": "Hand to bag"})
    assert ev["level"] == "review" and saved and not notified
    ev, saved, notified = review(tmp_path, {"verdict": "normal", "confidence": "high", "method": "none",
                                            "item_seen": False, "description": "Shopping"})
    assert ev is None and not saved and not notified
