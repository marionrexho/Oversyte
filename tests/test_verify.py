"""The AI second opinion: which verdicts reach staff, frame picking, and the engine wiring."""
import json
import time
from types import SimpleNamespace

from oversyte import verify
from oversyte.concealment import Detection
from oversyte.engine import Engine


def test_only_confident_no_is_dropped():
    assert verify.should_alert({"theft": True, "confidence": "high"})
    assert verify.should_alert({"theft": True, "confidence": "low"})
    assert verify.should_alert({"theft": False, "confidence": "low"})        # unsure -> staff decide
    assert not verify.should_alert({"theft": False, "confidence": "medium"})
    assert not verify.should_alert({"theft": False, "confidence": "high"})


def test_errors_and_missing_verdicts_alert():
    assert verify.should_alert(None)
    assert verify.should_alert({"error": "timeout"})


def test_pick_frames_spreads_over_window():
    buffered = [(100 + i / 12, b"jpg") for i in range(-120, 60)]  # 12 fps, 10 s before to 5 s after
    picked = verify.pick_frames(buffered, 100.0)
    assert len(picked) == verify.FRAMES
    offs = [o for o, _ in picked]
    assert offs == sorted(offs) and offs[0] >= -verify.BEFORE and offs[-1] <= verify.AFTER
    assert offs[0] < -3.5 and offs[-1] > 1.5


def test_verifier_disabled_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert not verify.Verifier({"enabled": True, "provider": "openai"}).enabled
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    assert verify.Verifier({"enabled": True, "provider": "openai"}).enabled
    assert not verify.Verifier({"enabled": False}).enabled


class FakeVerifier:
    enabled = True

    def __init__(self, verdict):
        self.verdict, self.calls = verdict, 0

    def check(self, frames):
        self.calls += 1
        return self.verdict


def incident(tmp_path, verdict):
    cfg = {"data_dir": tmp_path, "clips": {"pre_seconds": 6, "post_seconds": 0, "fps": 12},
           "cameras": [], "detection": {}}
    saved, notified = [], []
    store = SimpleNamespace(add_event=saved.append)
    eng = Engine(cfg, store=store, pusher=None)
    eng.verifier = FakeVerifier(verdict)
    eng.notify = notified.append
    now = time.time()
    camera = SimpleNamespace(name="Aisle 1", frames_between=lambda a, b: [(now - 1 + i / 12, b"x") for i in range(12)])
    worker = SimpleNamespace(id="aisle1", store_id=1, camera=camera, annotations=[])
    det = Detection(track_id=1, ts=now - 1, reach_ts=now - 2, score=0.65, region="pocket",
                    hand="left", reason="Reached into shelf, then left hand went to a pocket", box=(0, 0, 1, 1))
    ev = eng._make_incident(worker, det)
    return ev, saved, notified, eng.verifier


def test_confident_no_is_saved_dismissed_without_notifying(tmp_path):
    ev, saved, notified, v = incident(tmp_path, {"theft": False, "confidence": "high", "description": "hand in pocket"})
    assert v.calls == 1 and saved and not notified
    assert ev["status"] == "dismissed" and json.loads(ev["ai"])["description"] == "hand in pocket"


def test_theft_and_errors_notify(tmp_path):
    ev, _, notified, _ = incident(tmp_path, {"theft": True, "confidence": "medium", "description": "pocketed candy"})
    assert notified and "status" not in ev
    _, _, notified, _ = incident(tmp_path, {"error": "network down"})
    assert notified
