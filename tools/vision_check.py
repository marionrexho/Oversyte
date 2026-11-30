"""Can a vision AI tell theft from normal shopping in a short clip?

Builds one case per known moment and asks the AI the same neutral question for each:
  - every labeled theft (from eval/labels)           -> correct answer: theft
  - every false alarm from the last eval.py run      -> correct answer: no theft
then compares its answers with the truth.

    python tools/vision_check.py --dry-run                     # build the clips, estimate cost, send nothing
    python tools/vision_check.py --provider openai --limit 5   # try 5 cases first
    python tools/vision_check.py --provider openai             # all cases (answers are saved; never paid twice)
    python tools/vision_check.py --provider anthropic          # the same test on Claude, to compare

Needs the provider's library and API key in an environment variable:
    anthropic: pip install anthropic, ANTHROPIC_API_KEY (console.anthropic.com)
    openai:    pip install openai,    OPENAI_API_KEY    (platform.openai.com)
Run eval.py first, so eval/results.json lists the false alarms.
Frames for each case are saved to eval/vision/frames/ so you can look at what the AI saw;
answers to eval/vision/answers_<provider>.json.
"""
import argparse
import base64
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from oversyte import evaluation as ev  # noqa: E402
from oversyte.config import load_config  # noqa: E402

# Default model and $ per million input/output tokens. Override with --model / --price-in / --price-out;
# check the provider's pricing page, since prices change.
PROVIDERS = {
    "anthropic": {"model": "claude-opus-5-5", "price": (4.00, 20.00), "key": "ANTHROPIC_API_KEY"},
    "openai": {"model": "gpt-5", "price": (1.25, 10.00), "key": "OPENAI_API_KEY"},
}
FRAMES, BEFORE, AFTER = 12, 4.0, 2.0  # 12 frames from 4 s before to 2 s after the moment
MAX_W = 1280  # full camera resolution for most cameras: hands are small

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


def build_cases(cfg) -> list[dict]:
    eval_dir = cfg["eval_dir"]
    results = json.loads((eval_dir / "results.json").read_text(encoding="utf-8"))["videos"]
    cases = []
    for v in ev.list_videos(eval_dir):
        lb = ev.load_labels(eval_dir, v.name)
        if not lb["done"]:
            continue
        for e in lb["events"]:
            cases.append({"id": f"{v.stem}@{e['t']:.1f}-theft", "video": v.name, "t": float(e["t"]),
                          "truth": True, "kind": e["type"]})
        for d in results.get(v.name, {}).get("detections", []):
            if not d["matched"]:
                cases.append({"id": f"{v.stem}@{d['ts']:.1f}-alarm", "video": v.name, "t": float(d["ts"]) + 0.5,
                              "truth": False, "kind": "false alarm"})
    return cases


def grab_frames(path: Path, t: float) -> list[tuple[float, bytes]]:
    """12 JPEG frames around t (seconds), each with its offset from t."""
    cap = cv2.VideoCapture(str(path))
    duration = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / (cap.get(cv2.CAP_PROP_FPS) or 25)
    out = []
    for i in range(FRAMES):
        ts = t - BEFORE + i * (BEFORE + AFTER) / (FRAMES - 1)
        if ts < 0 or (duration and ts > duration):
            continue
        cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        if w > MAX_W:
            frame = cv2.resize(frame, (MAX_W, int(h * MAX_W / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            out.append((ts - t, buf.tobytes()))
    cap.release()
    return out


def estimate_tokens(frames) -> int:
    """Rough image token estimate (width x height / 750 per image) plus the text."""
    total = 600
    for _, jpg in frames:
        img = cv2.imdecode(__import__("numpy").frombuffer(jpg, "uint8"), cv2.IMREAD_COLOR)
        total += img.shape[0] * img.shape[1] // 750 + 15
    return total


QUESTION = "Does anyone in these frames shoplift? Answer in the required format."


def ask_openai(client, model, frames, effort: str) -> dict:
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--dry-run", action="store_true", help="build clips and estimate cost; send nothing")
    ap.add_argument("--limit", type=int, help="only the first N cases not answered yet")
    ap.add_argument("--only", help="only cases whose id contains this text, e.g. video-05")
    ap.add_argument("--provider", choices=list(PROVIDERS), default="anthropic")
    ap.add_argument("--model", help="model name (default depends on --provider)")
    ap.add_argument("--price-in", type=float, help="$ per million input tokens, for the cost estimate")
    ap.add_argument("--price-out", type=float, help="$ per million output tokens, for the cost estimate")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--fresh", action="store_true", help="ask again even if an answer is saved")
    args = ap.parse_args()
    prov = PROVIDERS[args.provider]
    model = args.model or prov["model"]
    price_in = args.price_in if args.price_in is not None else prov["price"][0]
    price_out = args.price_out if args.price_out is not None else prov["price"][1]

    cfg = load_config(args.config)
    out_dir = cfg["eval_dir"] / "vision"
    frames_dir = out_dir / "frames"
    answers_path = out_dir / f"answers_{args.provider}.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    answers = {} if args.fresh or not answers_path.exists() else json.loads(answers_path.read_text(encoding="utf-8"))

    cases = [c for c in build_cases(cfg) if not args.only or args.only in c["id"]]
    print(f"{len(cases)} cases: {sum(c['truth'] for c in cases)} labeled thefts, "
          f"{sum(not c['truth'] for c in cases)} false alarms")

    todo = []
    for c in cases:
        frames = grab_frames(cfg["eval_dir"] / "videos" / c["video"], c["t"])
        d = frames_dir / c["id"].replace("@", "_at_")
        d.mkdir(parents=True, exist_ok=True)
        for i, (off, jpg) in enumerate(frames, 1):
            (d / f"{i:02d}_{off:+.1f}s.jpg").write_bytes(jpg)
        c["frames"] = frames
        if c["id"] not in answers:
            todo.append(c)
    answered, waiting = len(cases) - len(todo), len(todo)
    if args.limit:
        todo = todo[:args.limit]
    est = sum(estimate_tokens(c["frames"]) for c in todo)
    # thinking + JSON answer: allow ~2,500 output tokens per case at high effort
    est_cost = est / 1e6 * price_in + len(todo) * 2500 / 1e6 * price_out
    print(f"Asking {len(todo)} now ({answered} answered before, {waiting - len(todo)} left for later runs). "
          f"Estimated cost: about ${est_cost:.2f} ({model}, effort {args.effort}; rough, image tokens "
          f"are counted differently by each provider).")
    print(f"Frames saved to {frames_dir}")
    if args.dry_run or not todo:
        if args.dry_run:
            print("Dry run: nothing sent.")
        report(cases, answers)
        return
    if not __import__("os").environ.get(prov["key"]):
        sys.exit(f"Set {prov['key']} in this terminal first (see the top of this file).")

    if args.provider == "openai":
        import openai as sdk
        client, ask = sdk.OpenAI(), ask_openai
    else:
        import anthropic as sdk
        client, ask = sdk.Anthropic(), ask_claude
    spent = 0.0

    def run(c):
        err = ""
        for attempt in range(3):
            try:
                return c, ask(client, model, c["frames"], args.effort)
            except (sdk.RateLimitError, sdk.APIConnectionError, sdk.InternalServerError) as e:
                time.sleep(10 * (attempt + 1))
                err = str(e)
            except sdk.APIStatusError as e:
                return c, {"error": f"API error {e.status_code}: {e.message}"}
            except (ValueError, KeyError) as e:  # answer that isn't valid JSON
                return c, {"error": f"unreadable answer: {e}"}
        return c, {"error": err}

    with ThreadPoolExecutor(args.workers) as pool:
        for n, fut in enumerate(as_completed([pool.submit(run, c) for c in todo]), 1):
            c, a = fut.result()
            spent += a.get("in", 0) / 1e6 * price_in + a.get("out", 0) / 1e6 * price_out
            if "error" not in a:
                answers[c["id"]] = a
                answers_path.write_text(json.dumps(answers, indent=1), encoding="utf-8")
            verdict = a.get("error") or f"{'THEFT' if a['theft'] else 'no theft'} ({a['confidence']})"
            right = "" if "error" in a else ("correct" if a["theft"] == c["truth"] else "WRONG")
            print(f"[{n}/{len(todo)}] {c['id']:<28} truth: {'theft' if c['truth'] else 'no theft':<8} "
                  f"-> {verdict:<20} {right}   (${spent:.2f} so far)", flush=True)
    report(cases, answers)


def report(cases, answers):
    done = [(c, answers[c["id"]]) for c in cases if c["id"] in answers]
    if not done:
        return
    th = [(c, a) for c, a in done if c["truth"]]
    fa = [(c, a) for c, a in done if not c["truth"]]
    caught = sum(a["theft"] for _, a in th)
    rejected = sum(not a["theft"] for _, a in fa)
    print("\n" + "=" * 64)
    print(f"  Real thefts confirmed:     {caught}/{len(th)}")
    print(f"  False alarms rejected:     {rejected}/{len(fa)}")
    print("  By theft type (confirmed / total):")
    for kind in sorted({c["kind"] for c, _ in th}):
        rows = [a for c, a in th if c["kind"] == kind]
        print(f"    {kind:<12} {sum(a['theft'] for a in rows)}/{len(rows)}")
    for conf in ("high", "medium", "low"):
        rows = [(c, a) for c, a in done if a["confidence"] == conf]
        if rows:
            ok = sum(a["theft"] == c["truth"] for c, a in rows)
            print(f"  When '{conf}' confidence: {ok}/{len(rows)} correct")
    print("=" * 64)
    print("Wrong answers (open the frames in eval/vision/frames/ to see why):")
    for c, a in done:
        if a["theft"] != c["truth"]:
            print(f"  {c['id']:<28} said {'THEFT' if a['theft'] else 'no theft'} ({a['confidence']}): "
                  f"{a['description'][:110]}")


if __name__ == "__main__":
    main()
