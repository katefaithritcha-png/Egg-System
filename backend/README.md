# Farm PC origin (Cloudflare tunnel target)

This process runs **on the farm PC only**. It is not the public product API.

Clients (Flutter + ESP32) talk to Cloudflare:

- UI: `https://egg-system.paghasianjustine.workers.dev`
- API / camera: `https://egg-farm.eggsorting.site`

cloudflared forwards HTTPS to the **threaded front door on `:8000`**. Inner uvicorn
on `:8001` is a private helper. Do not open FastAPI `/docs` for normal operation.

## Run

From the repo root (only starter bat):

```bat
start-egg-farm.bat
```

That runs `backend\safe-restart-farm.ps1` and starts:

1. Threaded HTTP front on `0.0.0.0:8000` — `/live.jpg`, `/api/frame`, `/api/status`,
   `/api/gate-cue`, `/metrics`, `/records`, `/weight`, `/reset`, `/health`, `/auth/*`
2. Inner uvicorn on `127.0.0.1:8001` — remaining helper routes
3. Cloudflare tunnel + watchdog

## Auth-only (no camera stack)

```bash
python backend/auth_server.py
```

Copy `backend/.env.example` to `backend/.env` and set seed passwords plus SMTP if you have it.

**Storage:** Firebase Firestore for auth/sessions/ledger and `egg_readings`. Set
`FIREBASE_PROJECT_ID` and `FIREBASE_WEB_API_KEY` in `.env`.

## Inspection endpoints (via tunnel / Worker)

- `GET /health`, `GET /metrics`, `GET /records`
- `GET /live.jpg`, `POST /api/frame`
- `POST /api/status`, `GET /api/gate-cue`
- `POST /weight`, `POST /reset`
- Auth under `/auth/*`

## What this is not

- Not a public FastAPI docs site
- Not a Cloudflare Worker replacement for OpenCV / YOLO / GATE
