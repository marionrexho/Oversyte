# Running Oversyte as a website

One server runs the whole service: the website where store owners sign up, the AI that watches
every store's cameras, and the phone alerts. A `g4dn.xlarge` GPU server handles about 20 cameras
(measured with sub-streams; see `tools/benchmark_capacity.py`).

You need:
- an AWS account with the G-instance vCPU quota (already approved for Oversyte),
- a domain name you control, e.g. `app.oversyte.com`,
- an OpenAI API key for the AI review (platform.openai.com → API keys). **Create a new one for the
  server; never paste keys into chat, email or code.**

## 1. Launch the server

EC2 → Launch instance:
- **AMI:** Deep Learning OSS Nvidia Driver AMI GPU PyTorch (Ubuntu)
- **Instance type:** g4dn.xlarge
- **Storage:** 100 GB gp3 (clips and the database live here)
- **Security group:** allow **80** and **443** from anywhere (the website), and **22** (SSH) from *My IP* only
- Then EC2 → Elastic IPs → Allocate, and associate it with the instance, so the address never changes.

At your domain registrar, add an **A record**: `app` → the Elastic IP.

## 2. Install Oversyte

SSH in (`ssh -i your-key.pem ubuntu@app.oversyte.com`), then:

```bash
sudo apt-get update && sudo apt-get install -y git libgl1 libglib2.0-0
git clone https://github.com/marionrexho/Oversyte.git ~/oversyte
cd ~/oversyte
python3 -m venv .venv --system-site-packages     # reuses the AMI's GPU PyTorch
.venv/bin/pip install -r requirements.txt
cp config.example.yaml config.yaml
```

Edit `config.yaml` (`nano config.yaml`):

```yaml
team_mode: true
public_url: "https://app.oversyte.com"           # your domain; needed for phone alerts
push_contact: "mailto:support@oversyte.com"
dashboard_password: "change-me"                   # leave as is: shared-password sign-in stays off
accounts:
  allow_signup: true
  max_cameras_per_store: 16
  admin_emails: ["you@oversyte.com"]             # who else may see the Accuracy lab
server:
  host: 127.0.0.1                                 # only Caddy (below) talks to it
  port: 8000
detection:
  device: 0                                       # the GPU
  trigger: visits
cameras: []                                       # customers add theirs from the website
```

Put the OpenAI key in a file only root can read:

```bash
sudo install -m 600 /dev/null /etc/oversyte.env
sudo nano /etc/oversyte.env          # one line: OPENAI_API_KEY=sk-...
```

## 3. Run it as a service

```bash
sudo cp deploy/oversyte.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now oversyte
journalctl -u oversyte -f            # logs; look for "every shelf visit is reviewed by the vision AI"
```

It restarts by itself after a crash or reboot.

## 4. HTTPS with Caddy

Browsers only allow phone alerts and camera passwords over HTTPS. Caddy gets and renews the
certificate automatically:

```bash
sudo apt-get install -y caddy
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile       # replace app.oversyte.com with your domain
sudo systemctl reload caddy
```

Open `https://app.oversyte.com`. **Create the first account right away**: it becomes store 1,
Oversyte's own account (with the Accuracy lab). Every account created after that is a customer store.

## 5. Updating

```bash
cd ~/oversyte && git pull && .venv/bin/pip install -r requirements.txt && sudo systemctl restart oversyte
```

The database upgrades itself on start. Cameras reconnect within a few seconds.

## 6. Backups

Everything a store owns is in `~/oversyte/data/` (database, clips, push keys, `secret.key`).
Copy it to S3 nightly:

```bash
crontab -e
# add:  0 4 * * * aws s3 sync /home/ubuntu/oversyte/data s3://YOUR-BUCKET/oversyte-data --exclude "*.tmp"
```

Losing `secret.key` signs everyone out; losing `vapid_private.pem` means every phone must turn
alerts on again.

## Costs to plan for (Nov 2026 estimates)

| | Per month |
|---|---|
| g4dn.xlarge on-demand, 24/7 | ~$380 (≈ $19 per camera at 20 cameras) |
| AI review, gpt-5-mini low effort | ~$0.004 per shelf visit: ~$30 per camera at 20 visits/hour, 12 h/day |
| Storage, bandwidth, domain | a few dollars |

Watch AI spending in the OpenAI dashboard and set a monthly limit there.
`verification.max_reviews_per_camera_hour` (default 120) caps how many visits one camera can send.

## What customers need

The server connects to each store's cameras over the internet, so each camera or recorder must
be reachable from outside the store: the store's public IP or a DDNS name, with the router
forwarding the RTSP port (usually 554). The Add camera page explains this; for Hikvision, the
camera guide covers it step by step.
