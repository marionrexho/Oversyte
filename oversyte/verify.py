"""The vision AI that judges what the cameras saw (OpenAI or Anthropic).

Two jobs:
  - review_visit(): every shelf visit (oversyte/visits.py) is sent as a short clip, each moment shown
    as the full view plus a zoomed crop of the person, and the AI answers theft / suspicious / normal.
    Theft -> phones are alerted; suspicious -> the dashboard's review list; normal -> nothing.
    Measured on the 24 test videos (tools/visit_review.py, Nov 2026): gpt-5-mini at low effort found
    12 of 22 thefts (theft + suspicious) for about $0.004 a visit; 5 of 22 said "theft" outright, with
    1.6 false alarms an hour.
  - check(): the older second opinion on a concealment-rule alert, used when trigger is "concealment".

Frames leave the server for the AI provider: only shelf visits, never the live feed.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from collections import deque

import cv2
import numpy as np

log = logging.getLogger("oversyte.verify")

PROVIDERS = {
    "openai": {"model": "gpt-5-mini", "key": "OPENAI_API_KEY"},
    "anthropic": {"model": "claude-opus-5-5", "key": "ANTHROPIC_API_KEY"},
}

# ---------- shelf-visit review ----------
VISIT_PROMPT_VERSION = "v2-visit"  # tools/visit_review.py keys its saved answers by this
VISIT_SYSTEM = """You review clips from retail store security cameras for a loss-prevention service.
Each request is one shopper visit to a shelf: frames in time order. Each moment is shown twice: the
FULL camera view, then a ZOOMED crop of the person who reached into the shelf (the crop may lag or
miss if the person moves fast; use the full view then).

Decide whether anyone commits theft:
- shoplifting: takes merchandise and hides it (pocket, own bag, waistband, sleeve, under clothing),
  or walks off / out with merchandise without paying;
- employee theft: staff taking cash or goods for themselves (e.g. pocketing money from a till or safe).

NOT theft: putting away one's own phone, wallet or keys; a hand resting in a pocket; picking a product
up and putting it back; carrying products openly, in a store basket or toward the counter; staff
restocking, serving or handling the till normally; paying.

Answer one of:
- "theft": you can see it happen, or the item clearly disappears into clothing/bag.
- "suspicious": behaviour consistent with concealment (item in hand, then hand to pocket/bag/waist and
  item no longer visible) but the footage can't confirm it. Staff would want to look.
- "normal": ordinary shopping or work.
Security footage is low quality; judge from what is visible, and use "suspicious" rather than
guessing either way."""

VISIT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["theft", "suspicious", "normal"]},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "method": {"type": "string", "enum": ["pocket", "bag", "waistband_or_clothing", "walked_out_with_item",
                                              "cash", "other", "none"]},
        "item_seen": {"type": "boolean", "description": "a product or cash was visible in the person's hand"},
        "description": {"type": "string", "description": "one or two sentences: who, what they did, which frames"},
    },
    "required": ["verdict", "confidence", "method", "item_seen", "description"],
    "additionalProperties": False,
}
VISIT_QUESTION = "Does anyone in this visit commit theft? Answer in the required format."
MIN_STEPS, MAX_STEPS, STEP_S = 12, 20, 0.75
CROP_MAX = 512


def visit_times(start: float, end: float) -> list[float]:
    """When to show a moment: every ~0.75 s, 12 to 20 moments."""
    length = max(end - start, 0.1)
    steps = int(min(MAX_STEPS, max(MIN_STEPS, round(length / STEP_S))))
    return [start + i * length / (steps - 1) for i in range(steps)]


def crop_person(frame: np.ndarray, box) -> np.ndarray | None:
    """The person's box with room for arms and a bag, scaled so the longer side is CROP_MAX."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = (float(c) for c in box)
    bw, bh = x2 - x1, y2 - y1
    x1, x2 = max(0, int(x1 - 0.35 * bw)), min(w, int(x2 + 0.35 * bw))
    y1, y2 = max(0, int(y1 - 0.1 * bh)), min(h, int(y2 + 0.1 * bh))
    if x2 - x1 < 16 or y2 - y1 < 16:
        return None
    crop = frame[y1:y2, x1:x2]
    k = CROP_MAX / max(crop.shape[:2])
    return cv2.resize(crop, (int(crop.shape[1] * k), int(crop.shape[0] * k)),
                      interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)


def encode(img: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def visit_evidence(frames: list[tuple[float, bytes]], visit, box_at) -> list[tuple[str, bytes]]:
    """What the AI is shown for a visit: [(caption, jpeg)], the full view and a zoomed crop per moment.

    frames: the camera's clip buffer [(ts, jpeg)]; visit: visits.Visit;
    box_at(track_id, ts) -> the person's box (x1, y1, x2, y2) in the frame's pixels, or None."""
    if not frames:
        return []
    out, last_box = [], None
    stamps = [ts for ts, _ in frames]
    for t in visit_times(visit.start, visit.end):
        i = min(range(len(stamps)), key=lambda j: abs(stamps[j] - t))
        if abs(stamps[i] - t) > 1.0:
            continue
        frame = cv2.imdecode(np.frombuffer(frames[i][1], np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            continue
        rel = f"{t - visit.first:+.1f} s from first reach"
        out.append((f"FULL view, {rel}", frames[i][1]))
        box = box_at(visit.track_at(t), stamps[i]) or last_box
        if box is None:
            continue
        last_box = box
        crop = crop_person(frame, box)
        if crop is not None:
            out.append((f"ZOOM on the person, {rel}", encode(crop)))
    return out


def visit_action(verdict: dict | None) -> str | None:
    """'alert' (phones), 'review' (dashboard list) or None (nothing to show)."""
    if not verdict or "error" in verdict:
        return None
    return {"theft": "alert", "suspicious": "review"}.get(verdict.get("verdict"))


# ---------- second opinion on a concealment-rule alert ----------
FRAMES, BEFORE, AFTER = 12, 4.0, 2.0  # frames from 4 s before to 2 s after the moment

SYSTEM = """You review short clips from retail store security cameras for a loss-prevention service.
Each request shows still frames from one camera, in time order, about half a second apart.

Decide whether anyone in the frames commits shoplifting: takes store merchandise and hides it
(in a pocket, a bag they brought, a waistband, a sleeve or under clothing), or leaves the store
holding merchandise they clearly did not pay for.

These are NOT theft: putting one's own phone, wallet or keys away; touching or resting a hand in a
pocket; picking up a product and putting it back; carrying products openly toward the counter or in
a store basket; staff restocking or working behind the counter; paying at the register.

Security footage is often low quality. Judge from what is actually visible. If a hand moves to a
pocket or waistband but you cannot see whether it holds a product, say so and lower your confidence
rather than guessing."""

SCHEMA = {
    "type": "object",
    "properties": {
        "theft": {"type": "boolean", "description": "true if shoplifting is visible in these frames"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "method": {"type": "string",
                   "enum": ["pocket", "bag", "waistband_or_clothing", "walked_out_with_item", "other", "none"]},
        "description": {"type": "string",
                        "description": "one or two sentences: who (appearance/position), what they did, which frames"},
    },
    "required": ["theft", "confidence", "method", "description"],
    "additionalProperties": False,
}
QUESTION = "Does anyone in these frames shoplift? Answer in the required format."


def _captions(frames):
    """frames: [(caption, jpeg)] or [(seconds from the moment, jpeg)]."""
    n = len(frames)
    return [(c if isinstance(c, str) else f"Frame {i} of {n} ({c:+.1f} s)", jpg)
            for i, (c, jpg) in enumerate(frames, 1)]


def ask_openai(client, model, frames, effort: str, system=SYSTEM, schema=SCHEMA, question=QUESTION) -> dict:
    content = []
    for cap, jpg in _captions(frames):
        content.append({"type": "text", "text": cap})
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.standard_b64encode(jpg).decode(), "detail": "high"}})
    content.append({"type": "text", "text": question})
    resp = client.chat.completions.create(
        model=model,
        max_completion_tokens=16000,
        reasoning_effort={"xhigh": "high", "max": "high"}.get(effort, effort),
        response_format={"type": "json_schema",
                         "json_schema": {"name": "verdict", "strict": True, "schema": schema}},
        messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
    )
    usage = {"in": resp.usage.prompt_tokens, "out": resp.usage.completion_tokens, "model": resp.model}
    msg = resp.choices[0].message
    if getattr(msg, "refusal", None):
        return {"error": f"refused: {msg.refusal}", **usage}
    if not msg.content:
        return {"error": f"no answer (finish_reason={resp.choices[0].finish_reason})", **usage}
    return {**json.loads(msg.content), **usage}


def ask_claude(client, model, frames, effort: str, system=SYSTEM, schema=SCHEMA, question=QUESTION) -> dict:
    content = []
    for cap, jpg in _captions(frames):
        content.append({"type": "text", "text": cap})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(jpg).decode()}})
    content.append({"type": "text", "text": question})
    resp = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # on a safety decline, the API retries on a suitable model
        system=system,
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": content}],
    )
    usage = {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens, "model": resp.model}
    if resp.stop_reason == "refusal":
        return {"error": "refused", **usage}
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        return {"error": f"no answer (stop_reason={resp.stop_reason})", **usage}
    return {**json.loads(text), **usage}


def should_alert(verdict: dict | None) -> bool:
    """Concealment mode: drop only when the AI is confident there was no theft."""
    if not verdict or "error" in verdict:
        return True
    return bool(verdict.get("theft")) or verdict.get("confidence") == "low"


def pick_frames(buffered: list[tuple[float, bytes]], moment: float) -> list[tuple[float, bytes]]:
    """FRAMES evenly spaced frames from the clip buffer [(ts, jpeg)], as offsets from the moment."""
    window = [(ts, j) for ts, j in buffered if moment - BEFORE <= ts <= moment + AFTER]
    if len(window) <= FRAMES:
        return [(ts - moment, j) for ts, j in window]
    step = (len(window) - 1) / (FRAMES - 1)
    return [(window[round(i * step)][0] - moment, window[round(i * step)][1]) for i in range(FRAMES)]


class Verifier:
    """config.yaml -> verification: {enabled, provider, model, effort, max_reviews_per_camera_hour}.
    The API key comes from the provider's environment variable, never from config."""

    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.provider = cfg.get("provider", "openai")
        if self.provider not in PROVIDERS:
            raise ValueError(f"verification.provider must be one of {list(PROVIDERS)}")
        self.model = cfg.get("model") or PROVIDERS[self.provider]["model"]
        self.effort = cfg.get("effort", "low")
        self.key_var = PROVIDERS[self.provider]["key"]
        self.enabled = bool(cfg.get("enabled")) and bool(os.environ.get(self.key_var))
        if cfg.get("enabled") and not self.enabled:
            log.warning("AI review is on in config.yaml but %s isn't set", self.key_var)
        self.per_hour = int(cfg.get("max_reviews_per_camera_hour") or 0)  # 0 = no limit
        self._recent: dict[str, deque] = {}
        self._lock = threading.Lock()
        self._client = None
        self.reviews = self.failures = 0
        self.last_error: str | None = None

    def _connect(self):
        if self._client is None:
            if self.provider == "openai":
                import openai
                self._client = openai.OpenAI(max_retries=2, timeout=120)
            else:
                import anthropic
                self._client = anthropic.Anthropic(max_retries=2, timeout=120)
        return self._client

    def _ask(self, frames, **prompt) -> dict:
        if not frames:
            return {"error": "no frames"}
        try:
            ask = ask_openai if self.provider == "openai" else ask_claude
            out = ask(self._connect(), self.model, frames, self.effort, **prompt)
        except Exception as e:  # network, quota, bad key, unreadable answer
            out = {"error": str(e)[:300]}
        self.reviews += 1
        if "error" in out:
            self.failures += 1
            self.last_error = out["error"]
            log.warning("AI review failed: %s", out["error"])
        else:
            self.last_error = None
        return out

    def allow(self, camera_id: str) -> bool:
        """Spending guard: at most max_reviews_per_camera_hour reviews per camera per hour."""
        if not self.per_hour:
            return True
        now = time.time()
        with self._lock:
            q = self._recent.setdefault(camera_id, deque())
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= self.per_hour:
                return False
            q.append(now)
            return True

    def check(self, frames: list[tuple[float, bytes]]) -> dict:
        """Second opinion on a concealment alert, or {"error": ...}. Never raises."""
        return self._ask(frames)

    def review_visit(self, evidence: list[tuple[str, bytes]]) -> dict:
        """theft / suspicious / normal for one shelf visit, or {"error": ...}. Never raises."""
        return self._ask(evidence, system=VISIT_SYSTEM, schema=VISIT_SCHEMA, question=VISIT_QUESTION)
