"""Second opinion on an alert from a vision AI (OpenAI or Anthropic).

The pose rules flag a suspicious moment; this sends ~12 frames around it to a vision model with
one neutral question. Measured on 59 known clips (tools/vision_check.py, gpt-5, Nov 2026): the
model rejected all 37 false alarms, and said "no theft, low confidence" for half of the real
thefts. So the rule is: drop an alert only when the model is CONFIDENT there was no theft
(medium/high); a theft or an unsure answer still reaches staff. Any error -> the alert goes out.

Frames leave the store PC for the AI provider: only for flagged moments, never the live feed.
"""
from __future__ import annotations

import base64
import json
import logging
import os

log = logging.getLogger("oversyte.verify")

PROVIDERS = {
    "openai": {"model": "gpt-5", "key": "OPENAI_API_KEY"},
    "anthropic": {"model": "claude-opus-5-5", "key": "ANTHROPIC_API_KEY"},
}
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


def ask_openai(client, model, frames, effort: str) -> dict:
    """frames: [(seconds from the moment, jpeg bytes)]"""
    content = []
    for i, (off, jpg) in enumerate(frames, 1):
        content.append({"type": "text", "text": f"Frame {i} of {len(frames)} ({off:+.1f} s)"})
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.standard_b64encode(jpg).decode(), "detail": "high"}})
    content.append({"type": "text", "text": QUESTION})
    resp = client.chat.completions.create(
        model=model,
        max_completion_tokens=16000,
        reasoning_effort={"xhigh": "high", "max": "high"}.get(effort, effort),
        response_format={"type": "json_schema",
                         "json_schema": {"name": "verdict", "strict": True, "schema": SCHEMA}},
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}],
    )
    usage = {"in": resp.usage.prompt_tokens, "out": resp.usage.completion_tokens, "model": resp.model}
    msg = resp.choices[0].message
    if getattr(msg, "refusal", None):
        return {"error": f"refused: {msg.refusal}", **usage}
    if not msg.content:
        return {"error": f"no answer (finish_reason={resp.choices[0].finish_reason})", **usage}
    return {**json.loads(msg.content), **usage}


def ask_claude(client, model, frames, effort: str) -> dict:
    content = []
    for i, (off, jpg) in enumerate(frames, 1):
        content.append({"type": "text", "text": f"Frame {i} of {len(frames)} ({off:+.1f} s)"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(jpg).decode()}})
    content.append({"type": "text", "text": QUESTION})
    resp = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # on a safety decline, the API retries on a suitable model
        system=SYSTEM,
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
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
    """Drop only when the AI is confident there was no theft; errors and unsure answers alert."""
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
    """config.yaml -> verification: {enabled, provider, model, effort}. The API key comes from the
    provider's environment variable (OPENAI_API_KEY / ANTHROPIC_API_KEY), never from config."""

    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.provider = cfg.get("provider", "openai")
        if self.provider not in PROVIDERS:
            raise ValueError(f"verification.provider must be one of {list(PROVIDERS)}")
        self.model = cfg.get("model") or PROVIDERS[self.provider]["model"]
        self.effort = cfg.get("effort", "high")
        self.key_var = PROVIDERS[self.provider]["key"]
        self.enabled = bool(cfg.get("enabled")) and bool(os.environ.get(self.key_var))
        if cfg.get("enabled") and not self.enabled:
            log.warning("AI verification is on in config.yaml but %s isn't set: alerts go out unchecked",
                        self.key_var)
        self._client = None

    def _connect(self):
        if self._client is None:
            if self.provider == "openai":
                import openai
                self._client = openai.OpenAI(max_retries=2, timeout=120)
            else:
                import anthropic
                self._client = anthropic.Anthropic(max_retries=2, timeout=120)
        return self._client

    def check(self, frames: list[tuple[float, bytes]]) -> dict:
        """The AI's verdict on these frames, or {"error": ...}. Never raises."""
        if not frames:
            return {"error": "no frames"}
        try:
            ask = ask_openai if self.provider == "openai" else ask_claude
            return ask(self._connect(), self.model, frames, self.effort)
        except Exception as e:  # network, quota, bad key, unreadable answer: fail open
            log.warning("AI verification failed: %s", e)
            return {"error": str(e)[:300]}
