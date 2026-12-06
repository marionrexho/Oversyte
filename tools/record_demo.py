"""Record the investor demo video (1920x1080 MP4) of the Corner Market demo store.

    python tools/make_demo.py      # once: builds demo/ from real footage and real AI answers
    python tools/record_demo.py    # starts the demo server, records, writes demo/oversyte-demo.mp4

Set OPENAI_API_KEY in the terminal first so the dashboard shows AI review as on (live shelf visits are
then really reviewed; a few cents). Needs Google Chrome and `pip install playwright`.
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
LOGIN = ("demo@cornermarket.test", "demo-password")

CURSOR = r"""
window.addEventListener('DOMContentLoaded', () => {
  const c = document.createElement('div');
  c.id = 'demo-cursor';
  c.style.cssText = 'position:fixed;z-index:2147483647;width:22px;height:22px;left:-50px;top:-50px;pointer-events:none;transition:transform .08s;' +
    "background:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M4 2l15 9.5-6.6 1.4L16 21l-3 1.3-3.6-8L4 18z' fill='%23111' stroke='white' stroke-width='1.5'/%3E%3C/svg%3E\") no-repeat;";
  document.body.appendChild(c);
  document.addEventListener('mousemove', (e) => { c.style.left = e.clientX - 3 + 'px'; c.style.top = e.clientY - 2 + 'px'; }, true);
  document.addEventListener('mousedown', () => (c.style.transform = 'scale(.82)'), true);
  document.addEventListener('mouseup', () => (c.style.transform = ''), true);
});
"""

OVERLAY_JS = r"""
([kind, title, sub]) => {
  document.getElementById('demo-cap')?.remove();
  document.getElementById('demo-card')?.remove();
  const cur = document.getElementById('demo-cursor');
  if (cur) cur.style.visibility = kind === 'card' ? 'hidden' : 'visible';
  if (kind === 'none') return;
  if (kind === 'card') {
    const d = document.createElement('div');
    d.id = 'demo-card';
    d.style.cssText = 'position:fixed;inset:0;z-index:2147483646;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px;background:#fafafa;font-family:Inter,system-ui,sans-serif;color:#18181b;';
    d.innerHTML = `<img src="/brand/oversyte-logo.png" style="height:44px">` +
      `<div style="font-size:34px;font-weight:600;letter-spacing:-.02em;text-align:center;max-width:1200px">${title}</div>` +
      (sub ? `<div style="font-size:18px;color:#52525b;text-align:center;max-width:1000px">${sub}</div>` : '');
    document.body.appendChild(d);
    return;
  }
  const c = document.createElement('div');
  c.id = 'demo-cap';
  c.style.cssText = 'position:fixed;left:50%;bottom:34px;transform:translateX(-50%);z-index:2147483646;max-width:900px;padding:16px 26px;border-radius:8px;' +
    'background:rgba(17,17,19,.92);color:#fff;font:500 20px/1.35 Inter,system-ui,sans-serif;text-align:center;box-shadow:0 12px 40px rgba(0,0,0,.3);';
  c.innerHTML = title + (sub ? `<div style="font-size:15px;color:#a1a1aa;margin-top:4px;font-weight:400">${sub}</div>` : '');
  document.body.appendChild(c);
}
"""


def wait_up(url, seconds=90):
    for _ in range(seconds):
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:
            time.sleep(1)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--out", default=str(DEMO / "oversyte-demo.mp4"))
    ap.add_argument("--theme", default="light", choices=["light", "dark"])
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    if not os.environ.get("OPENAI_API_KEY"):
        print("Note: OPENAI_API_KEY isn't set, so the dashboard will show AI review as off.")
    # every take starts from the same fresh demo store (the walkthrough confirms an incident)
    print("Rebuilding the demo store…", flush=True)
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_demo.py"), "--port", str(args.port)],
                   cwd=ROOT, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for old in (DEMO / "recording").glob("*.webm"):
        old.unlink(missing_ok=True)
    print("Recording (about 70 seconds)…", flush=True)

    server = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--config", str(DEMO / "config.yaml")],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_up(base + "/api/me"):
            sys.exit("The demo server didn't start.")
        time.sleep(6)  # cameras connect, first frames arrive
        rec_dir = DEMO / "recording"
        rec_dir.mkdir(exist_ok=True)
        with sync_playwright() as p:
            br = p.chromium.launch(channel="chrome", headless=True)
            ctx = br.new_context(viewport={"width": 1440, "height": 810}, device_scale_factor=1,
                                 record_video_dir=str(rec_dir), record_video_size={"width": 1440, "height": 810})
            ctx.add_init_script(CURSOR)
            ctx.add_init_script(f"try {{ localStorage.setItem('oversyte-theme', '{args.theme}'); }} catch (e) {{}}")
            pg = ctx.new_page()
            cap = lambda title, sub=None: pg.evaluate(OVERLAY_JS, ["cap", title, sub])
            card = lambda title, sub=None: pg.evaluate(OVERLAY_JS, ["card", title, sub])
            clear = lambda: pg.evaluate(OVERLAY_JS, ["none", "", ""])

            def glide(selector, click=False, wait=0.6):
                box = pg.locator(selector).first.bounding_box()
                x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                pg.mouse.move(x, y, steps=28)
                time.sleep(wait)
                if click:
                    pg.mouse.click(x, y)

            # 1. title
            pg.goto(base + "/auth/login")
            pg.wait_for_load_state("networkidle")
            card("Stop theft the moment it happens.", "Oversyte watches the cameras a store already has and flags theft as it happens.")
            time.sleep(3.5)
            clear()

            # 2. sign in
            cap("Store managers sign in from any browser.")
            pg.mouse.move(720, 405)
            glide("input[name=email]", click=True, wait=0.2)
            pg.keyboard.type(LOGIN[0], delay=35)
            glide("input[name=password]", click=True, wait=0.2)
            pg.keyboard.type(LOGIN[1], delay=35)
            glide("button[type=submit]", wait=0.4)
            pg.click("button[type=submit]")
            pg.wait_for_url(base + "/", timeout=20000)
            time.sleep(3.5)

            # 3. overview
            cap("One screen for the whole store.", "Open incidents, every camera, activity and system health.")
            pg.mouse.move(520, 120, steps=30)
            time.sleep(3)
            glide(".kstrip .kc:nth-child(1)", wait=0.5)
            cap("Today's numbers at a glance.", "Open incidents, trends, and how fast the team reviews them.")
            for i in (2, 3, 5):
                glide(f".kstrip .kc:nth-child({i})", wait=0.7)
            time.sleep(1)
            glide(".ops-side .pnl:nth-child(1)", wait=0.4)
            cap("Every camera, live.", "Each shows its status and how many incidents are waiting.")
            time.sleep(2.5)
            glide(".ops-side .pnl:nth-child(2)", wait=0.4)
            cap("When it happens: incidents by hour over the last week.")
            time.sleep(2.5)

            # 4. the queue
            glide(".qrow[data-id] .qthumb", wait=0.3)
            cap("The incident queue: video evidence first.", "Hover to play the clip. Exact time, camera, behavior and confidence on every row.")
            time.sleep(4)

            # 5. one incident
            glide(".qrow[data-id] .c-cam", click=True, wait=0.3)
            time.sleep(1.2)
            cap("Oversyte's AI reviewed this shelf visit and explains what it saw.",
                "The red marker shows the moment it was detected. Key frames below.")
            time.sleep(5)
            glide(".frames .frame.key", wait=0.4)
            time.sleep(1)
            pg.mouse.wheel(0, 420)
            glide(".dr-sec p", wait=0.4)
            cap("Every incident comes with the AI's reasoning, notes and an audit trail.")
            time.sleep(4)
            glide(".dr-foot [data-act=theft]", wait=0.6)
            cap("One click, or one key, to confirm or dismiss. The next incident opens.")
            pg.keyboard.press("c")
            time.sleep(3.5)
            pg.keyboard.press("Escape")
            time.sleep(1)

            # 6. live view
            glide('.nav a[data-nav="live"]', click=True, wait=0.3)
            cap("Live view of every camera.", "Oversyte watches them all, 24/7. Nobody has to.")
            time.sleep(5)

            # 7. reports
            glide('.nav a[data-nav="reports"]', click=True, wait=0.3)
            cap("Reports show where and when losses happen.")
            time.sleep(4)

            # 8. close
            card("See more. Lose less.", "oversyteai.com")
            time.sleep(4)
            video = pg.video.path()
            ctx.close()
            br.close()

        out = Path(args.out)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", video, "-vf", "scale=1920:1080:flags=lanczos", "-c:v", "libx264",
                        "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], check=True)
        Path(video).unlink(missing_ok=True)
        print(f"Demo video: {out}")
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    main()
