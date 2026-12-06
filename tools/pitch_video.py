"""The pitch video: a theft on camera, Oversyte flagging it, the store speaker warning him, the owner's phone,
then a guided tour of the dashboard, one part at a time.

What's real and what isn't:
  real   the footage (test video-23, one fixed camera, no zoom), Oversyte's tracking box for it (eval cache),
         and the verdict text (GPT-5-mini's actual answer for that shelf visit), and the dashboard itself.
  staged the speaker warning (a planned feature; the voice is Windows text-to-speech unless --voice is given),
         his reaction (his own movement played in reverse, labeled "Dramatization" on screen),
         and the phone alert (planned; not built yet).

    python tools/pitch_video.py                      # -> demo/oversyte-pitch.mp4 (about 2 minutes, 1080p, sound)
    python tools/pitch_video.py --voice my-voice.wav # use a recorded announcement instead of the synthetic voice

Needs: the eval cache and AI answers, Google Chrome, `pip install playwright`, Windows (for the synthetic voice).
"""
import argparse
import array
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
import wave
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from make_demo import OWNER, clip_frames  # noqa: E402
from record_demo import CURSOR, OVERLAY_JS  # noqa: E402
from visit_review import find_visits  # noqa: E402

from oversyte import evaluation as ev  # noqa: E402
from oversyte.clips import write_clip  # noqa: E402
from oversyte.config import load_config  # noqa: E402
from oversyte.storage import HOME_STORE, Store  # noqa: E402
from oversyte.verify import VISIT_PROMPT_VERSION  # noqa: E402

DEMO = ROOT / "demo"
STAGE = DEMO / "pitch"
HERO_VIDEO, HERO_VISIT, HERO_TRACK = "video-23.mp4", "video-23@34.0", 10
# the steady stretch of the hero footage (the source cuts to other cameras outside it)
SEG_A, SEG_F = 45.35, 50.95              # played forward: the theft, the warning, and him looking up at the camera
SEG_B, SEG_R = 49.6, 46.3                # then reversed: him putting the item back (dramatized)
REACH, FREEZE = 46.45, 48.6              # he reaches into the display; the picture freezes for the AI verdict
LOOK, LOOK_HOLD = 50.1, 50.8             # he lifts his head to the camera; the picture holds on his face
CROP = 0.065                              # trims the screen-recorder watermarks at the edges
VOICE_LINES = ["You are being watched."]
PORT = 8100
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
RATE = 44100

# The brand name is written OVERSYTE throughout the video, including any dashboard text the tour shows.
BRAND_CAPS = r"""
addEventListener('DOMContentLoaded', () => {
  const fix = (root) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) if (n.nodeValue.includes('Oversyte')) n.nodeValue = n.nodeValue.replace(/Oversyte/g, 'OVERSYTE');
  };
  fix(document.body);
  new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => (n.nodeType === 3 ? fix(n.parentNode || document.body) : n.nodeType === 1 && fix(n)))))
    .observe(document.body, { childList: true, subtree: true, characterData: false });
});
"""

# A spotlight for the dashboard tour: dims everything but one part, with a label beside it. It glides from part
# to part; nothing zooms.
SPOT_JS = r"""
([sel, eyebrow, title, sub]) => {
  let s = document.getElementById('demo-spot'), c = document.getElementById('demo-spotcap');
  const ease = 'cubic-bezier(.2,.8,.2,1)';
  if (!s) {
    s = document.createElement('div'); s.id = 'demo-spot';
    s.style.cssText = `position:fixed;z-index:2147483645;pointer-events:none;border-radius:12px;opacity:0;` +
      `box-shadow:0 0 0 2px rgba(255,255,255,.95),0 0 0 9999px rgba(9,9,11,.6);` +
      `transition:left .6s ${ease},top .6s ${ease},width .6s ${ease},height .6s ${ease},opacity .4s;`;
    c = document.createElement('div'); c.id = 'demo-spotcap';
    c.style.cssText = `position:fixed;z-index:2147483646;pointer-events:none;width:440px;padding:18px 22px;border-radius:12px;opacity:0;` +
      `background:#111113;color:#fff;font:400 15px/1.45 Inter,system-ui,sans-serif;box-shadow:0 18px 60px rgba(0,0,0,.45);` +
      `transition:left .6s ${ease},top .6s ${ease},opacity .35s;`;
    document.body.append(s, c);
    const loop = () => {
      const els = window.__spotEls;
      if (els && els.length) {
        const vw = innerWidth, vh = innerHeight, rs = els.map((e) => e.getBoundingClientRect());
        let L = Math.min(...rs.map((r) => r.left)) - 6, T = Math.min(...rs.map((r) => r.top)) - 6;
        let R = Math.max(...rs.map((r) => r.right)) + 6, B = Math.max(...rs.map((r) => r.bottom)) + 6;
        T = Math.max(T, 6); B = Math.min(B, vh - 6); L = Math.max(L, 6); R = Math.min(R, vw - 6);
        Object.assign(s.style, { left: L + 'px', top: T + 'px', width: (R - L) + 'px', height: Math.max(40, B - T) + 'px' });
        const cw = c.offsetWidth, ch = c.offsetHeight, gap = 22;
        let x, y;
        if (vw - R >= cw + gap + 10) { x = R + gap; y = T; }
        else if (L >= cw + gap + 10) { x = L - gap - cw; y = T; }
        else if (vh - B >= ch + gap + 10) { x = L; y = B + gap; }
        else if (T >= ch + gap + 10) { x = L; y = T - gap - ch; }
        else { x = R - cw - 18; y = B - ch - 18; }
        x = Math.max(12, Math.min(x, vw - cw - 12)); y = Math.max(12, Math.min(y, vh - ch - 12));
        c.style.left = x + 'px'; c.style.top = y + 'px';
      }
      requestAnimationFrame(loop);
    };
    loop();
  }
  if (!sel) { s.style.opacity = 0; c.style.opacity = 0; return; }
  const els = sel.split('||').map((q) => document.querySelector(q)).filter(Boolean);
  if (!els.length) return;
  const r = els[0].getBoundingClientRect();
  if (r.top < 0 || r.bottom > innerHeight) els[0].scrollIntoView({ block: 'center', behavior: 'smooth' });
  window.__spotEls = els;
  c.innerHTML = `<div style="font:600 11px 'JetBrains Mono',monospace;letter-spacing:.16em;color:#f87171;margin-bottom:8px">${eyebrow}</div>` +
    `<div style="font-size:22px;font-weight:650;letter-spacing:-.015em;line-height:1.25">${title}</div>` +
    (sub ? `<div style="margin-top:8px;color:#a1a1aa">${sub}</div>` : '');
  s.style.opacity = 1; c.style.opacity = 1;
}
"""


def ff(*args):
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *args], check=True)


def seconds(path) -> float:
    return imageio_ffmpeg.count_frames_and_secs(str(path))[1]


# ---------- sound ----------
def tone(freqs, dur, vol=0.35, decay=6.0):
    n = int(dur * RATE)
    return [vol * math.exp(-decay * i / RATE) * sum(math.sin(2 * math.pi * f * i / RATE) for f in freqs) / len(freqs)
            for i in range(n)]


def read_wav(path: Path) -> list[float]:
    with wave.open(str(path)) as w:
        return [s / 32768 for s in array.array("h", w.readframes(w.getnframes()))]


def soundtrack(total: float, cues: list[tuple[float, list[float]]], path: Path):
    buf = [0.0] * int(total * RATE)
    for at, samples in cues:
        start = int(at * RATE)
        for i, s in enumerate(samples):
            if 0 <= start + i < len(buf):
                buf[start + i] += s
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(array.array("h", (int(max(-1, min(1, s)) * 32000) for s in buf)).tobytes())


def make_voice(out: Path, recorded: str | None) -> float:
    """The store-speaker announcement as 44.1 kHz mono, filtered to sound like a ceiling speaker. Returns seconds."""
    raw = out.with_name("voice_raw.wav")
    if recorded:
        shutil.copy(recorded, raw)
    else:
        text = " ".join(VOICE_LINES).replace("'", "''")
        ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "try { $s.SelectVoice('Microsoft David Desktop') } catch {}; $s.Rate = -2; "
              f"$s.SetOutputToWaveFile('{raw}'); $s.Speak('{text}'); $s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    ff("-i", str(raw), "-af", "silenceremove=start_periods=1:start_threshold=-45dB,highpass=f=320,lowpass=f=3600,"
       "aecho=0.8:0.55:70:0.28,volume=1.5", "-ar", str(RATE), "-ac", "1", "-sample_fmt", "s16", str(out))
    raw.unlink(missing_ok=True)
    return seconds_audio(out)


def seconds_audio(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--voice", help="a recorded announcement (any audio file ffmpeg reads) to use instead of the synthetic voice")
    args = ap.parse_args()
    real = load_config(ROOT / "config.yaml")
    eval_dir = real["eval_dir"]
    src_video = eval_dir / "videos" / HERO_VIDEO

    # 1. fresh demo store, plus the hero incident (this theft attempt, confirmed from the phone)
    print("Building the demo store…", flush=True)
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_demo.py"), "--port", str(PORT)], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    answers = json.loads((eval_dir / "vision" / "visit_answers_openai.json").read_text(encoding="utf-8"))
    answer = answers[f"{VISIT_PROMPT_VERSION}|gpt-5-mini|low|{HERO_VISIT}"]
    print("Finding the shelf visit…", flush=True)
    visits, _, _, _ = find_visits(real)
    visit = next(v for v in visits if v["id"] == HERO_VISIT)
    conceal = ev.load_labels(eval_dir, HERO_VIDEO)["events"][0]["t"]
    theft_ts = time.time() - 150  # the story happens a couple of minutes before the dashboard scene

    store = Store(DEMO / "data" / "oversyte.db")
    eid = uuid.uuid4().hex
    clip_lo, clip_hi = SEG_A - 0.2, 51.2
    frames = clip_frames(src_video, clip_lo, clip_hi, theft_ts - (conceal - clip_lo))
    write_clip(frames, DEMO / "data" / "clips" / f"{eid}.mp4", DEMO / "data" / "thumbs" / f"{eid}.jpg", 12,
               theft_ts, None, [], "Snack aisle")
    store.add_event({
        "id": eid, "store_id": HOME_STORE, "camera_id": "snack-aisle", "camera_name": "Snack aisle",
        "ts": theft_ts - (conceal - REACH), "score": 0.91, "region": answer.get("method"),
        "reason": answer["description"], "clip": f"{eid}.mp4", "thumb": f"{eid}.jpg", "is_test": 0, "level": "alert",
        "ai": json.dumps({k: answer[k] for k in ("verdict", "confidence", "method", "item_seen", "description")}),
        "status": "theft", "reviewed_at": theft_ts + 34, "reviewed_by": OWNER[0], "assignee": OWNER[0],
        "notes": "Store speaker played \"You are being watched.\" He looked up at the camera and put the item back. Nothing lost.",
    })

    # 2. stage assets: the steady footage (forward, then reversed), Oversyte's real boxes for it, the AI's words, the voice
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "pitch" / "stage.html", STAGE / "stage.html")
    shutil.copy(ROOT / "web" / "brand" / "oversyte-logo.png", STAGE / "logo.png")
    shutil.copy(ROOT / "web" / "brand" / "oversyte-mark.png", STAGE / "mark.png")
    crop = f"crop=iw*{1 - 2 * CROP}:ih*{1 - 2 * CROP},scale=-2:1080:flags=lanczos"
    ff("-i", str(src_video), "-filter_complex",
       f"[0:v]trim={SEG_A}:{SEG_F},setpts=PTS-STARTPTS,{crop}[f];"
       f"[0:v]trim={SEG_R}:{SEG_B},setpts=PTS-STARTPTS,reverse,{crop}[r];[f][r]concat=n=2:v=1[o]",
       "-map", "[o]", "-an", "-r", "30", "-c:v", "libx264", "-crf", "16", "-g", "10", "-pix_fmt", "yuv420p",
       "-movflags", "+faststart", str(STAGE / "cctv.mp4"))
    ex = visit["ex"]
    w, h = ex["size"]
    norm = lambda c, d: round((c / d - CROP) / (1 - 2 * CROP), 4)
    boxes = [[round(t, 3), *(norm(c, d) for c, d in zip(box, (w, h, w, h)))]
             for t, persons, _, _ in ex["frames"] if SEG_A - 0.5 <= t <= SEG_F + 0.5
             for tid, box, *_ in persons if tid == HERO_TRACK]
    hb = next(b for b in boxes if b[0] >= LOOK + 0.3)
    cx, bw = (hb[1] + hb[3]) / 2, (hb[3] - hb[1]) * 1.3
    ph = bw * 1.25 * w / h  # 380x475 inset in the frame's own (non-square) normalized units
    pip = [round(cx - bw / 2, 4), round(max(0.0, hb[2] - 0.03), 4), round(cx + bw / 2, 4), round(max(0.0, hb[2] - 0.03) + ph, 4)]
    # the AI's own words up to the semicolon (the rest describes him leaving, which in this story he doesn't
    # with the item), minus its "(+9s to +12s)" timing notes
    first = answer["description"].split(";")[0]
    desc = re.sub(r"\s+", " ", re.sub(r"\s*\([^)]*\)", "", first)).strip().rstrip(".") + "."
    voice_wav = STAGE / "voice.wav"
    vdur = make_voice(voice_wav, args.voice)
    chars = [len(s) for s in VOICE_LINES]
    starts = [round(vdur * sum(chars[:i]) / sum(chars), 2) for i in range(len(chars))]
    data = {"aspect": round(w * (1 - 2 * CROP) / (h * (1 - 2 * CROP)), 4), "seg": {"a": SEG_A, "f": SEG_F, "b": SEG_B, "r": SEG_R}, "look": LOOK, "lookHold": LOOK_HOLD, "pip": pip,
            "boxes": boxes, "reach": REACH, "conceal": conceal, "freeze": FREEZE, "theftTs": theft_ts, "desc": desc,
            "short": "A man in a gray cap pocketed an item. OVERSYTE told him he was being watched, and he put it back.",
            "voice": {"lines": [[t, s] for t, s in zip(VOICE_LINES, starts)], "dur": vdur}}
    (STAGE / "data.js").write_text("window.DATA = " + json.dumps(data) + ";", encoding="utf-8")

    rec = STAGE / "rec"
    rec.mkdir()
    server = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--config", str(DEMO / "config.yaml")],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])

            def stage(part):
                ctx = br.new_context(viewport={"width": 1920, "height": 1080}, record_video_dir=str(rec / part),
                                     record_video_size={"width": 1920, "height": 1080})
                pg = ctx.new_page()
                pg.goto((STAGE / "stage.html").as_uri())
                pg.wait_for_function("document.fonts.ready.then(() => true)")
                pg.wait_for_function("document.getElementById('v').readyState >= 3")
                # marks are performance.now() seconds; the recording starts at about time-origin
                t_run = pg.evaluate("performance.now() / 1000")
                pg.evaluate(f"window.run('{part}')")
                pg.wait_for_function("window.__done === true", timeout=180000, polling=200)
                marks = pg.evaluate("window.__marks")
                path = pg.video.path()
                ctx.close()
                return Path(path), t_run, marks

            print("Recording the story…", flush=True)
            a_raw, a_lead, marks = stage("intro")
            print("Recording the ending…", flush=True)
            c_raw, c_lead, _ = stage("end")

            # 3. the real dashboard, part by part
            print("Recording the dashboard tour…", flush=True)
            for _ in range(90):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/me", timeout=2)
                    break
                except Exception:
                    time.sleep(1)
            time.sleep(5)
            login = br.new_context()
            lp = login.new_page()
            lp.goto(f"http://127.0.0.1:{PORT}/auth/login")
            lp.fill("input[name=email]", OWNER[1]); lp.fill("input[name=password]", OWNER[2]); lp.click("button[type=submit]")
            lp.wait_for_url(f"http://127.0.0.1:{PORT}/", timeout=20000)
            state = login.storage_state()
            login.close()
            ctx = br.new_context(viewport={"width": 1440, "height": 810}, storage_state=state,
                                 record_video_dir=str(rec / "dash"), record_video_size={"width": 1440, "height": 810})
            ctx.add_init_script("try { localStorage.setItem('oversyte-theme', 'light'); } catch (e) {}")
            if not os.environ.get("OPENAI_API_KEY"):  # the demo server has no AI key; don't show "AI review off"
                ctx.add_init_script("addEventListener('DOMContentLoaded', () => { const s = document.createElement('style');"
                                    " s.textContent = '#ai-state{visibility:hidden}'; document.head.append(s); });")
            ctx.add_init_script(CURSOR)
            ctx.add_init_script(BRAND_CAPS)
            pg = ctx.new_page()
            t_open = time.time()
            pg.goto(f"http://127.0.0.1:{PORT}/")
            pg.wait_for_selector(".qrow[data-id]", timeout=20000)
            pg.wait_for_selector("#tiles .ctile, #tiles [data-cam], #tiles > *:not(.sk)", timeout=20000)
            time.sleep(2)
            d_lead = time.time() - t_open
            dashboard_tour(pg)
            dash_raw = Path(pg.video.path())
            ctx.close()
            br.close()
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()

    # 4. trim the loading frames, scale everything to 1080p30, join, add sound
    print("Editing…", flush=True)
    parts = []
    for i, (raw, lead, vf) in enumerate([(a_raw, a_lead, "scale=1920:1080"), (dash_raw, d_lead, "scale=1920:1080:flags=lanczos"),
                                         (c_raw, c_lead, "scale=1920:1080")]):
        out = rec / f"part{i}.mp4"
        ff("-ss", f"{lead:.2f}", "-i", str(raw), "-vf", f"{vf},fps=30", "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", str(out))
        parts.append(out)
    listing = rec / "parts.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    joined = rec / "joined.mp4"
    ff("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined))

    total = sum(seconds(p) for p in parts)
    at = lambda k: marks[k] - a_lead if k in marks else None
    cues = []
    if at("reach") is not None:
        cues.append((at("reach"), tone([880.0], 0.18, 0.18, 14.0)))
    if at("verdict") is not None:
        cues += [(at("verdict"), tone([440.0, 554.4], 0.35, 0.22, 9.0)), (at("verdict") + 0.18, tone([659.3, 830.6], 0.5, 0.22, 7.0))]
    if at("pa") is not None:  # the store PA's two-note chime before the announcement
        cues += [(at("pa"), tone([659.3, 1318.5], 0.9, 0.28, 3.0)), (at("pa") + 0.45, tone([523.3, 1046.5], 1.1, 0.28, 2.6))]
    if at("voice") is not None:
        cues.append((at("voice"), read_wav(voice_wav)))
    if at("look") is not None:
        cues += [(at("look"), tone([196.0, 293.7], 0.9, 0.3, 3.5)), (at("look"), tone([1174.7], 0.25, 0.12, 12.0))]
    if at("returned") is not None:
        cues += [(at("returned"), tone([523.3, 659.3], 0.4, 0.2, 7.0)), (at("returned") + 0.14, tone([784.0, 1046.5], 0.7, 0.2, 5.0))]
    if at("notify") is not None:
        cues += [(at("notify"), tone([1318.5, 1975.5], 0.9, 0.32, 4.5)), (at("notify") + 0.16, tone([1760.0, 2637.0], 0.7, 0.25, 5.0))]
    for k in ("tap1", "tap2"):
        if at(k) is not None:
            cues.append((at(k), tone([2200.0], 0.05, 0.25, 60.0)))
    wav = rec / "sound.wav"
    soundtrack(total + 0.5, cues, wav)
    out = DEMO / "oversyte-pitch.mp4"
    ff("-i", str(joined), "-i", str(wav), "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out))
    shutil.rmtree(rec, ignore_errors=True)
    print(f"Pitch video: {out}  ({total:.0f} s)")


def dashboard_tour(pg):
    """About 70 seconds: each part of the dashboard in turn, spotlighted and explained."""
    cap = lambda t, s=None: pg.evaluate(OVERLAY_JS, ["cap", t, s])
    clear = lambda: pg.evaluate(OVERLAY_JS, ["none", "", ""])
    spot = lambda sel, eb, title, sub=None: pg.evaluate(SPOT_JS, [sel, eb, title, sub])

    def glide(sel, click=False, pause=0.5, steps=26):
        b = pg.locator(sel).first.bounding_box()
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        pg.mouse.move(x, y, steps=steps)
        time.sleep(pause)
        if click:
            pg.mouse.click(x, y)

    cap("This is what Alex sees: the OVERSYTE dashboard.", "One screen for the whole store, from any browser.")
    pg.mouse.move(700, 300, steps=20)
    time.sleep(2.8)
    clear()

    spot(".kstrip", "AT A GLANCE", "Today's numbers.",
         "Open incidents, the last 24 hours and 7 days, thefts confirmed this month, and how fast the team reviews them.")
    time.sleep(1)
    for i in (1, 2, 4):
        glide(f".kstrip .kc:nth-child({i})", pause=0.9)
    time.sleep(1.5)

    spot(".ops > .pnl", "INCIDENT QUEUE", "Every alert, with its video.",
         "Time, camera, behavior and the AI's confidence on every row. Hover a row to play the clip.")
    time.sleep(1.2)
    glide(".qrow[data-id] .qthumb", pause=3.8)

    spot(".ops-side .pnl:nth-child(1)", "LIVE CAMERAS", "Every camera, live.",
         "Each one shows whether it's connected and how many incidents are waiting on it.")
    time.sleep(1)
    glide(".ops-side .pnl:nth-child(1) .pnl-h", pause=2.8)

    spot(".ops-side .pnl:nth-child(2)", "ACTIVITY", "When theft happens.",
         "Incidents by hour of the day over the last week, so the owner knows when to staff up.")
    time.sleep(4.0)

    spot(".ops-side .pnl:nth-child(3)", "SYSTEM HEALTH", "Always watching.",
         "Every camera's connection and uptime, so the owner knows nothing is being missed.")
    time.sleep(4.0)

    # the incident from the story
    spot(None, "", "")
    pg.evaluate("document.querySelector('.ops > .pnl').scrollIntoView({block: 'start', behavior: 'smooth'})")
    time.sleep(0.8)
    cap("Here's the theft attempt from tonight.")
    glide('.seg.tabs [data-view="confirmed"]', click=True)
    time.sleep(1.4)
    glide(".qrow[data-id] .c-cam", click=True)
    time.sleep(1.8)
    clear()
    spot(".drawer .dr-player||.drawer .tl-legend", "THE EVIDENCE", "The clip, and the exact moment.",
         "The red marker on the timeline is where OVERSYTE detected the concealment.")
    time.sleep(4.4)
    spot(".drawer .frames", "KEY FRAMES", "The whole visit at a glance.",
         "The frames around the detection, without scrubbing through video.")
    time.sleep(3.6)
    spot(".drawer .meta", "DETAILS", "Everything about the incident.",
         "Event ID, time, camera, zone, behavior, AI confidence and who it's assigned to.")
    time.sleep(4.0)
    spot(".drawer .dr-sec", "AI REASONING", "What the AI saw, in plain English.",
         "Every alert explains itself, so the owner can trust it, or dismiss it in a second.")
    time.sleep(4.4)
    spot(".drawer .dr-sec:nth-of-type(2)||.drawer .audit", "AUDIT TRAIL", "Notes, and who confirmed it.",
         "Every decision is recorded with a name and a time. Ready for the police or the insurer.")
    time.sleep(4.4)
    spot(".drawer .dr-foot", "ONE-KEY REVIEW", "Confirm, dismiss or escalate.",
         "One click or one key, and the next incident opens.")
    time.sleep(3.2)
    spot(None, "", "")
    pg.keyboard.press("Escape")
    time.sleep(1)

    glide('.nav a[data-nav="live"]', click=True, pause=0.3)
    time.sleep(1.8)
    spot("#wall", "LIVE VIEW", "Every camera, from anywhere.",
         "The same cameras the store already has. OVERSYTE watches all of them, around the clock.")
    time.sleep(4.4)
    spot(None, "", "")

    glide('.nav a[data-nav="reports"]', click=True, pause=0.3)
    time.sleep(2)
    spot(".rgrid .pnl.span2", "REPORTS", "Incidents, day by day.",
         "The last 30 days, so the owner can see whether losses are going down.")
    time.sleep(4.0)
    spot(".rgrid .pnl:nth-child(2)||.rgrid .pnl:nth-child(3)", "WHERE AND HOW", "Which cameras, which behaviors.",
         "Where theft happens in the store, and how: pockets, bags, walking out.")
    time.sleep(4.4)
    spot(None, "", "")
    time.sleep(1)


if __name__ == "__main__":
    main()
