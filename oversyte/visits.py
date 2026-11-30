"""Shelf visits: the moments worth showing to the vision AI.

A visit is someone's hand in a shelf zone. Reaches less than `visit_merge_gap_seconds` apart are one
visit; a visit longer than `visit_max_span_seconds` is split, so every clip stays short enough to
send with dense frames. A visit is handed out once its clip is complete: `visit_after_seconds` after
the last reach, so the AI also sees where the item went.

Measured on the 24 test videos (tools/visit_review.py, Nov 2026): shelf visits contain 19 of the 22
labeled thefts, against 2 for the concealment rules alone.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .concealment import KPT_CONF, L_WRIST, R_WRIST, Person, in_polygons

DEFAULTS = {
    "visit_merge_gap_seconds": 10.0,
    "visit_max_span_seconds": 18.0,
    "visit_before_seconds": 2.0,
    "visit_after_seconds": 10.0,
}


@dataclass
class Visit:
    reaches: list[tuple[float, int]] = field(default_factory=list)  # (time, track id) of each frame with a hand in a shelf
    before: float = 2.0
    after: float = 10.0

    @property
    def first(self) -> float:
        return self.reaches[0][0]

    @property
    def last(self) -> float:
        return self.reaches[-1][0]

    @property
    def start(self) -> float:
        return self.first - self.before

    @property
    def end(self) -> float:
        return self.last + self.after

    def track_at(self, t: float) -> int:
        """The person who reached closest in time to t: the one to zoom in on."""
        return min(self.reaches, key=lambda r: abs(r[0] - t))[1]

    def main_track(self) -> int:
        ids = [tid for _, tid in self.reaches]
        return max(set(ids), key=ids.count)


class VisitTracker:
    """Per camera. Feed it every analysed frame; it returns visits whose clip is complete."""

    def __init__(self, cfg: dict | None = None):
        c = {**DEFAULTS, **(cfg or {})}
        self.gap = float(c["visit_merge_gap_seconds"])
        self.span = float(c["visit_max_span_seconds"])
        self.before = float(c["visit_before_seconds"])
        self.after = float(c["visit_after_seconds"])
        self.open: Visit | None = None
        self.closed: list[Visit] = []  # waiting for the end of their clip

    def busy(self) -> bool:
        return self.open is not None or bool(self.closed)

    def update(self, ts: float, persons: list[Person], shelf_polys=(), ignore_polys=()) -> list[Visit]:
        tid = self._reaching(persons, shelf_polys, ignore_polys)
        if tid is not None:
            v = self.open
            if v is not None and ts - v.last <= self.gap and ts - v.first <= self.span:
                v.reaches.append((ts, tid))
            else:
                if v is not None:
                    self.closed.append(v)
                self.open = Visit([(ts, tid)], self.before, self.after)
        elif self.open is not None and ts - self.open.last > self.gap:
            self.closed.append(self.open)
            self.open = None
        done = [v for v in self.closed if ts >= v.end]
        self.closed = [v for v in self.closed if ts < v.end]
        return done

    def flush(self) -> list[Visit]:
        """Everything still open (camera stopping)."""
        out = self.closed + ([self.open] if self.open else [])
        self.open, self.closed = None, []
        return out

    @staticmethod
    def _reaching(persons, shelf_polys, ignore_polys) -> int | None:
        """Track id of someone with a wrist in a shelf zone, or None. No zones, no reaches."""
        if not shelf_polys:
            return None
        for p in persons:
            if ignore_polys and in_polygons(((p.box[0] + p.box[2]) / 2, p.box[3]), ignore_polys):
                continue  # e.g. staff behind the counter
            for idx in (L_WRIST, R_WRIST):
                k = p.kpts[idx]
                if k[2] >= KPT_CONF and in_polygons((k[0], k[1]), shelf_polys):
                    return p.track_id
        return None
