# Detox

A screen-time tracker for macOS that I built to use less of my Mac. It checks which app is in front every 2 seconds, keeps everything in a local SQLite file, and shows it as a small pixel-art island where each app you use is a resident. Rules (blocks, limits, bedtime) are enforced on the Mac itself by quitting the app.

It runs entirely on your Mac by default. If you want to see your data from another browser or your phone, you can pair it with a hosted dashboard you run yourself.

![Python](https://img.shields.io/badge/Python-3.9+-3776ab?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi)
![Flask](https://img.shields.io/badge/Flask-2.0+-000000?logo=flask)
![macOS](https://img.shields.io/badge/macOS-only-999999?logo=apple)
![License](https://img.shields.io/badge/License-MIT-green)

---

## What's in it

The dashboard is an isometric island drawn in SVG. Buildings are the tabs, and you can drag to pan (touch works too; double-click recenters). The sky follows your clock, windows light up at night, and the villager for the app you're using right now glows.

The tabs:

- Residents (Apps): every app you've used and for how long, by day. Search, filter, and set a limit, block or category inline.
- Chronicle (Statistics): pickups, how often you check, your longest break, longest continuous use, first and last pickup, most-used app. The weekly view compares the last 7 days with the 7 before, overall and per app.
- Charter (Goals): a daily total, per-app limits and a bedtime. The bedtime can just remind you, or lock everything except your allowlist until a wake time you choose.
- Rule Board (Blocker): block an app always or after a daily limit, block a whole category, or turn on Focus Mode (only allowlisted apps). Any block can have a schedule: weekdays 9 to 5, evenings, weekends, or your own days and hours.
- Market: a reward loop that only pays out for using your Mac less. Minutes you stay under your goals earn Sunlight; streaks earn Starshards. You spend them on decorations for the island. Refunds are full within 24 hours, half after that.
- Postcards: a 1080x1920 PNG of the day's stats. This needs Pillow, so it only works in the local dashboard.
- Mayor's Study (Settings): idle timeout, Ghost Mode, exports, restoring from an archive, deleting everything, categories and shortcuts. When you're signed in to the cloud dashboard it also lists your paired Macs (with a revoke button) and lets you pin the time zone your days are counted in.

Pausing blocking is deliberately not one click. You pick how long (5 to 60 minutes), type why, and then wait: 30 seconds for the first pause of the day, doubling each time after that, up to 5 minutes. Resuming early is one click. The menu-bar item opens this flow in the dashboard.

Some things are never blocked, whatever the rules say: Finder, Terminal, System Settings, Activity Monitor and the parts of macOS you'd need to undo a rule. If a new rule would close the app you're using right now, the dashboard asks first.

Each tab has a small animation (a wax seal on the Charter, chalk on the Rule Board, a coin flying to the HUD in the Market). They all switch off when macOS has Reduce Motion on.

### Keyboard shortcuts

| Key | Action |
|-----|--------|
| `1`–`8` | Jump to a tab (Isle, Residents, Chronicle, Charter, Rule Board, Market, Postcards, Study) |
| `←` `→` | Previous or next day |
| `/` | Search residents |
| `?` | Help and tour |
| `Esc` | Back to the island, or close what's open |

---

## Install

### A. GitHub release

The release is unsigned for now (I don't have an Apple Developer ID yet), so macOS will complain the first time.

1. Download `Detox-<version>.dmg` from [Releases](https://github.com/mason-cao/detox/releases).
2. Open it and drag `Detox.app` into `/Applications`.
3. Open `Detox.app` once. macOS will block it.
4. Go to System Settings > Privacy & Security, scroll to Security and click Open Anyway.
5. Open `Detox.app` again and confirm.
6. Click the lantern in the menu bar and choose Open Dashboard.

If the DMG gives you trouble, `Detox-<version>.app.zip` works the same way.

### B. From source

```bash
git clone https://github.com/mason-cao/detox.git
cd detox
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m agent
```

That starts the menu-bar app (Pause blocking, Open Dashboard, Open Logs, Launch at Login, Pair this device, Sync now, Sign out). If it won't start, `./start.sh` runs the monitor and dashboard without the menu bar. Only one monitor runs at a time; a second one exits instead of double-counting. More detail in [`docs/source-install.md`](docs/source-install.md).

Your data is in `data/screentime.db`.

### C. With a hosted dashboard (optional)

The Mac still does all the tracking and blocking. The cloud part is storage plus the same dashboard, reachable from any browser where you're signed in. It's meant for your own devices, not as a multi-user product.

When paired:

- Blocks, category blocks, goals and the bedtime lock are edited in the cloud dashboard and reach the Mac within 30 seconds. The Mac's own Rule Board and Charter show them read-only. Focus Mode and pausing stay per-Mac.
- Pairing copies the Mac's existing rules up without overwriting anything the account already has.
- Usage goes up every 5 minutes as per-minute totals, including your history on the first sync.
- You can revoke a Mac from Mayor's Study > Devices. Its token stops working immediately.

To run your own instance, see [`infra/railway/README.md`](infra/railway/README.md) and [`infra/phase-4-smoke.md`](infra/phase-4-smoke.md). Roughly:

1. Create a Supabase project and run the migrations against its Postgres (`cd api && alembic upgrade head`).
2. Create a Railway project with a Redis add-on, set the env vars from [`infra/.env.example`](infra/.env.example) and deploy.
3. Open `/pair.html` on the deployed site to get a 6-character code.
4. On the Mac, run `./scripts/pair-cloud.sh` and paste the code.

The Mac app talks to `https://api-production-ab65.up.railway.app` unless you set `DETOX_CLOUD_API_BASE`.

### Permissions

Detox reads the frontmost app with `lsappinfo`, which needs no permission. If that ever fails it falls back to System Events, which does need Accessibility (System Settings > Privacy & Security > Accessibility, for Detox or for the terminal running it). Without either, the agent runs but records nothing and the menu-bar icon turns to 🚫.

---

## How it works

### On the Mac

```
┌───────────────┐    lsappinfo      ┌────────────────┐
│ macOS         │ ◄──(every 2s)──── │ Monitor        │
│ frontmost app │                   │ (agent/)       │
└───────────────┘                   └────────┬───────┘
                                             │ writes
                                             ▼
                                    ┌────────────────┐
                                    │ SQLite (WAL)   │
                                    │ data/          │
                                    └────────┬───────┘
                                             │ reads
                                             ▼
┌───────────────┐    same origin    ┌────────────────┐
│ Browser       │ ◄──/api/* + web── │ Flask          │
│ localhost     │                   │ (agent/server) │
└───────────────┘                   └────────────────┘
```

- The monitor records one row per poll, detects pickups (unlocking and then using an app), checks the rules and quits a blocked app by sending SIGTERM to its process (falling back to `pkill -x` by name).
- Flask serves the API and the `web/` files on `127.0.0.1:5050`. It only answers requests addressed to localhost, and refuses changes coming from other websites.

### With the cloud

```
YOUR MAC                                RAILWAY                 SUPABASE
┌───────────────────────────┐    ┌─────────────────────┐    ┌────────────┐
│ Monitor (2s poll)         │    │ FastAPI             │    │ Postgres   │
│ ├─ SQLite                 │    │ ├─ /v1/ingest       │    │ + Auth     │
│ ├─ sync every 5 min       │───►│ ├─ /v1/rules (etag) │◄──►│ (RLS per   │
│ └─ rules pull every 30 s  │◄───│ ├─ /api/* dashboard │    │  user)     │
│                           │    │ └─ web/ static      │    └────────────┘
│ Local dashboard still at  │    │ Redis: rate limits, │
│ localhost:5050            │    │ rules etag cache    │
└───────────────────────────┘    └─────────────────────┘
                                          ▲
                                          │ Supabase sign-in
                                 ┌────────┴────────┐
                                 │ Any browser     │
                                 └─────────────────┘
```

- Sync: the agent remembers the last row it sent for each table and sends what's newer, in batches until it's caught up. Usage goes up as one row per app per minute. A row the server rejects is skipped rather than blocking everything behind it.
- Rules: the agent asks for `/v1/rules` every 30 seconds with the last etag, and keeps a local copy that the blocker reads.
- Auth: browsers sign in with Supabase. The API checks those tokens against Supabase's published keys (cached for an hour, refetched when a new key shows up) and checks the issuer. Each Mac gets its own device token at pairing, stored in the Keychain. Device tokens only work on the agent endpoints.
- Isolation: every query runs with `app.current_user_id` set, and Postgres row-level security keeps each account's rows separate.
- Days are counted in your time zone. The Mac reports it on each sync; you can pin a different one in Mayor's Study.

---

## Project layout

```
detox/
├── start.sh / stop.sh       # run the monitor + dashboard without the menu bar
├── requirements.txt         # Flask, Pillow, rumps, PyObjC, keyring, requests
├── railway.toml             # Railway build config (api/Dockerfile)
├── scripts/pair-cloud.sh    # pair this Mac with a deployed instance
├── agent/                   # the macOS side
│   ├── monitor.py           # the 2 s poll loop, pickups, bedtime reminders, blocking
│   ├── frontmost.py         # which app is in front (lsappinfo, System Events fallback)
│   ├── blocker.py           # quit a blocked app and notify
│   ├── database/            # SQLite store: schema.py (tables + migrations), core.py,
│   │                        #   usage, rewards, restrictions, pauses, archive, settings
│   ├── schedules.py         # block schedules (shared with the API)
│   ├── rewards_rules.py     # Sunlight and streak scoring (shared with the API)
│   ├── weekly.py            # week-over-week numbers (shared with the API)
│   ├── server.py            # local Flask API + static files
│   ├── menubar.py           # menu-bar app
│   ├── sync.py / rules.py   # cloud push and rules pull
│   ├── cloud.py / keychain.py
│   ├── cards.py             # postcard PNGs
│   ├── launch_agent.py      # Launch at Login
│   ├── cli/pair.py          # python3 -m agent.cli.pair
│   └── tests/
├── api/                     # the hosted FastAPI service
│   ├── Dockerfile
│   ├── migrations/          # Alembic, 7 migrations
│   ├── app/
│   │   ├── main.py, config.py, auth.py, supabase_auth.py, device_auth.py
│   │   ├── db.py, redis_client.py, rate_limit.py, body.py
│   │   ├── routers/         # /v1/* for agents, /api/* for the dashboard
│   │   └── services/        # the Postgres side of each feature
│   └── tests/
├── web/                     # plain HTML/CSS/JS, served by both Flask and FastAPI
│   ├── index.html, sign-in.html, pair.html
│   ├── css/
│   ├── js/                  # app.js (router, API client), one file per view, isle/world/residents
│   └── tests/
├── infra/                   # docker-compose for dev, Railway notes, release checklists, py2app build
├── docs/                    # privacy policy, terms, source install, ADRs
└── data/                    # created at runtime, not in git
```

---

## Tech

| Part | What |
|---|---|
| Agent | Python 3.9+, Flask, rumps, Pillow |
| Local storage | SQLite in WAL mode |
| Cloud API | FastAPI on Python 3.11, SQLAlchemy 2, Alembic |
| Cloud auth | Supabase Auth (magic link) |
| Cloud database | Supabase Postgres with row-level security |
| Cache | Redis |
| Hosting | Railway (API + Redis), Supabase (Postgres + Auth) |
| Web | Plain HTML/CSS/JS, no build step |
| Charts | Chart.js 4.4.1 from jsDelivr, pinned with an integrity hash |
| Sign-in library | supabase-js 2.120.0 from jsDelivr, pinned with an integrity hash |
| Fonts | Outfit and Pixelify Sans (Google Fonts) |
| App detection | `lsappinfo`, with System Events as a fallback |
| Blocking | SIGTERM to the app's process, `pkill -x` as a fallback |
| Notifications | Notification Center via `osascript` |

---

## Status

The local app, the island redesign, the hosted API with pairing and sync, and the privacy features are all done. The GitHub release is an unsigned DMG (plus a zip). Signed builds, Sparkle updates and a Homebrew cask are waiting on an Apple Developer ID.

Each deployment is effectively open sign-up: anyone with the URL and an email address can make their own separate account. There's no invite gate.

---

## Tests

```bash
python3 -m pytest agent/tests -q
python3 -m pytest api/tests -q
for t in web/tests/*.test.cjs; do node "$t"; done
```

The API tests that need Postgres and Redis are skipped unless `DETOX_TEST_DATABASE_URL` and `DETOX_TEST_REDIS_URL` point at real instances (run migrations first, as the non-superuser `detox` role from `infra/postgres/init-runtime-role.sql`, so row-level security is actually enforced). GitHub Actions runs all three suites on every push, with Postgres and Redis, and also checks that the latest migration can be undone and reapplied.

Things the tests can't cover, like a real app being quit or dragging the map, I check by hand.

---

## Local development

```bash
python3 -m agent                 # menu bar + dashboard + monitor
./start.sh                       # dashboard + monitor, no menu bar
./stop.sh
python3 -m agent.monitor         # just the monitor
python3 -m agent.server          # just the dashboard
./scripts/pair-cloud.sh          # pair with a deployed instance

# The cloud API locally, against docker-compose Postgres + Redis
docker compose -f infra/docker-compose.dev.yml up -d
DETOX_DATABASE_URL=postgresql+psycopg://detox:detox@localhost:5432/detox \
DETOX_REDIS_URL=redis://localhost:6379/0 \
DETOX_AUTH_MODE=local DETOX_DEV_TOKEN=dev DETOX_DEV_USER_ID=$(uuidgen) \
DETOX_DEVICE_JWT_SECRET=$(openssl rand -hex 32) API_DOCS=1 \
  python3 -m uvicorn api.app.main:app --reload --port 8080
```

`API_DOCS=1` turns on `/docs` and `/openapi.json`, which are off by default.

---

## Privacy

- Local only: nothing leaves your Mac. App names, times, pickups, sessions and rewards stay in `data/screentime.db`.
- Paired: the agent sends to your own Railway and Supabase project and nowhere else. The web page loads Chart.js, supabase-js and fonts from public CDNs; the two scripts are pinned to exact files.
- Ghost Mode (in Mayor's Study): the agent replaces app names with `resident-XXXXXXXX` (a salted SHA-256) before anything leaves the Mac. The salt never leaves the Mac, and your local dashboard still shows real names. Because the salt is per Mac, the same app shows up under different names from different Macs.
- Export: Mayor's Study > Data Export > Download Archive gives you every row as one JSON file, locally or from the cloud. Restore from Archive merges one back into a Mac without overwriting anything. Restored usage stays on that Mac and isn't uploaded, so it can't be counted twice.
- Delete: Mayor's Study > Danger Zone > Delete Everything, after typing `DELETE`. In the cloud this removes your user row, and everything else goes with it.
- No telemetry or analytics. Errors go to `data/monitor.log` locally and Railway's logs for the API; the API doesn't put error details in its responses.

Full text: [`docs/privacy.md`](docs/privacy.md) and [`docs/terms.md`](docs/terms.md).

---

## License

MIT
