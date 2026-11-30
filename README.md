# Oversyte

**Stop theft the moment it happens.** Oversyte watches a store's existing security cameras.
Every time someone reaches into a shelf, a vision AI watches what they do next. A theft pushes a
phone alert with the video clip to the owner and staff; something suspicious goes to the
dashboard's review list. A person watches the clip and decides what to do.

It's a website: a store owner signs up, connects their cameras and draws where the shelves are.
One server (a GPU server for ~20 cameras) runs many stores, each seeing only its own data.

```
 store cameras (RTSP)          Oversyte server (cloud)                                    phones
 ──────────────────▶ capture ─▶ pose + tracking ─▶ shelf visit ─▶ vision AI ─▶ theft ─────▶ web push 📱
                     rolling     YOLO11n-pose        hand in a      full view +   suspicious ▶ dashboard
                     buffer                          shelf zone     zoomed crop   normal ────▶ (nothing)
```



## Quick start (Windows, macOS or Linux, Python 3.10+)

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
pip install -r requirements.txt
python run.py                     # first run creates config.yaml, then downloads the AI models (~12 MB)
```
Open [http://localhost:8000](http://localhost:8000) and **create an account**. The first account owns store 1
(the cameras in `config.yaml`); everyone who signs up after that gets their own store.

For the AI review, set your OpenAI key in the terminal before `python run.py` (never in a file):
`$env:OPENAI_API_KEY = "sk-..."` (PowerShell) or `export OPENAI_API_KEY=sk-...` (macOS/Linux).
Without it, Oversyte uses the concealment rules only.

To run it as a website for real stores, see [deploy/SERVER.md](deploy/SERVER.md).

The example config uses webcam `0`, so you can try it right away: stand in front of the
laptop camera, reach out to the side, then put your hand in your front pocket for half a
second. Use **Cameras → Send a test alert** to see the full alert flow without acting
anything out.

## Connecting store cameras

Add each camera to `config.yaml`:

```yaml
cameras:
  - id: aisle1
    name: "Aisle 1 (snacks)"
    source: "rtsp://USER:PASS@192.168.1.64:554/Streaming/Channels/102"
  - id: register
    name: "Register"
    source: "rtsp://USER:PASS@192.168.1.65:554/cam/realmonitor?channel=1&subtype=1"
```

- Nearly every IP camera and NVR/DVR exposes **RTSP**. Common URL formats:
Hikvision `/Streaming/Channels/102`, Dahua/Amcrest `/cam/realmonitor?channel=1&subtype=1`,
Reolink `/h264Preview_01_sub`, Uniview `/unicast/c1/s1/live`.
- Use the camera's **sub-stream** (lower resolution). It's plenty for detection and much
lighter on CPU.
- A video file also works as a source (`loop: true` replays it), which is handy for demos and testing.

Then open **Cameras → (camera) → Edit zones** and draw:

- **Shelf zones** over each shelf face the camera sees. This is the biggest accuracy
improvement: a "reach" only counts when the hand enters a shelf zone.
- **Ignore zones** over areas like behind the counter, so staff aren't flagged.

The live view colours each person by state: grey idle, yellow reaching, orange holding an item, red concealing.

## Phone alerts

Alerts are standard Web Push notifications from the dashboard, so there's no app store and no fees.

1. Phones need to reach the dashboard over **HTTPS** (browsers only allow push on secure sites).
  The easiest option is a free [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/):
   `cloudflared tunnel --url http://localhost:8000` gives a public `https://…` address
   (use a named tunnel for a permanent one). Tailscale Funnel works too.
   Set `public_url` in `config.yaml` to that address.
2. On each owner/staff phone, open that address and sign in.
  - **iPhone (iOS 16.4+):** Share → **Add to Home Screen**, open Oversyte from the home screen,
   then Settings → **Turn on theft alerts**.
  - **Android:** Settings → **Turn on theft alerts** (optionally "Install app" from the browser menu).
3. Press **Send a test alert**. Tapping the notification opens the clip.



## How detection works

**Shelf visits + vision AI (default, `trigger: visits`).** `oversyte/visits.py` notices whenever a
wrist enters a shelf zone; reaches less than 10 s apart are one visit. When the visit's clip is
complete (10 s after the last reach), `oversyte/verify.py` sends ~20 moments to the vision AI, each
as the full view plus a zoomed crop of the person, and asks: theft, suspicious or normal?

| Answer     | What happens                                             |
| ---------- | -------------------------------------------------------- |
| theft      | saved with its clip, and every phone in the store is alerted |
| suspicious | saved with its clip in the dashboard's **Suspicious** list; no phone alert |
| normal     | nothing is saved                                         |

On the 24 labeled test videos (`tools/visit_review.py`, gpt-5-mini, low effort): 12 of 22 thefts
found (theft + suspicious), 5 of 22 as "theft" with 1.6 false phone alerts per hour; about $0.004 per
visit. The concealment rules alone caught 2 of 22.

**Concealment rules (`trigger: concealment`, or no AI key).** `oversyte/concealment.py` runs a
per-person, per-hand state machine on pose keypoints (also shown in the live view):


| Step    | Signal                                                                                                                                        |
| ------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| Reach   | wrist inside a shelf zone for ≥ `reach_min_seconds` (no zones drawn: arm extended away from the body)                                         |
| Carry   | wrist leaves the shelf                                                                                                                        |
| Conceal | within `conceal_window_seconds`, wrist goes to a **pocket** (hip level), **waistband**, or **into a bag** and stays ≥ `conceal_dwell_seconds` |
| Score   | bag 0.75 · pocket 0.60 · waistband 0.45, +0.10 if a product was seen in the hand, +0.15 more if it's gone afterwards                          |


An alert fires when the score reaches `alert_threshold` (default 0.6). Each person can trigger
at most one alert per `person_cooldown_seconds`. Normal shopping (picking up an item, reading
it at chest height, carrying it with the arm hanging) does not alert. See `tests/test_concealment.py`.

**Tuning:** too many false alarms → draw tighter shelf zones, add ignore zones, or raise
`alert_threshold` to 0.7. Missed events → lower it to 0.5 (waistband concealment then alerts
without needing to see the item).

**Performance:** on a laptop CPU, one camera takes about 120–250 ms per analysed frame at
`imgsz: 640` (3–6 fps per camera). Bag/item detection only runs while someone is mid-reach.
For a 4–8 camera store, use a mini-PC with a recent Intel/AMD CPU, or an NVIDIA GPU
(`device: 0`), or lower `analysis_fps` / `imgsz: 480`.

## Measuring accuracy (Accuracy lab)

1. **Add test videos:** dashboard → Settings → **Accuracy lab** → *Upload videos*, or copy files into
  `eval/videos/`. Recorder exports in H.265 are converted for the browser automatically.
2. **Label each one:** mark the moment every item disappears (keys `1`–`5`, Space plays and pauses,
  ←/→ jump 2 s, Shift+←/→ step a little), draw the shelf zones, then tick **Finished labeling**.
   Videos with no theft are just as important, because they measure false alarms.
3. **Score:** `python eval.py`. It prints the catch rate, false alarms per hour, a table of what each
  `alert_threshold` would give, and every miss and false alarm. Open a video in the lab to see the
   results on its timeline.

The first run analyses each video at roughly real time. After that the AI output is cached in  
`eval/cache/`, so trying new thresholds, zones or rule changes re-scores in seconds.

## Project layout

```
run.py                  start everything
config.example.yaml     copied to config.yaml on first run
oversyte/
  camera.py             capture thread per camera, reconnects, rolling JPEG buffer
  detector.py           YOLO11n-pose + ByteTrack, bag/item detection
  concealment.py        the theft-pattern state machine (pure logic, unit tested)
  visits.py             shelf visits: when to ask the vision AI
  verify.py             the vision AI review (OpenAI / Anthropic)
  engine.py             ties it together: incidents, clips, alerts, zones, retention
  clips.py              H.264 MP4 + thumbnail with the suspect boxed
  push.py               Web Push (VAPID keys auto-generated in data/)
  storage.py            SQLite: stores, users, cameras, incidents, push subscriptions
  server.py             FastAPI: accounts, API (each store sees only its own data), media, live view
web/                    dashboard PWA (vanilla JS, no build step) + service worker
tests/                  pytest scenarios for the detection logic
data/                   created at runtime: database, clips, keys (don't commit)
```

Run tests with `pytest`.

## Privacy & data

Camera video goes to the Oversyte server. Frames of each shelf visit (not the live feed) are sent
to the AI provider (OpenAI by default) for review; tell stores this in your terms. Clips are only
shown to signed-in members of that store, and are deleted after `retention_days` (30) unless
marked **Theft**, which are kept as evidence. Check local rules on video surveillance signage and
retention for your state.