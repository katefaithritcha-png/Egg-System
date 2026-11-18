# Egg System

Flutter farm UI + farm-PC detection origin, published through **Cloudflare only**.

## Public URLs

- UI: https://egg-system.paghasianjustine.workers.dev
- Farm API / camera: https://egg-farm.eggsorting.site

Clients never use `localhost:8000` or FastAPI `/docs`. Detection (OpenCV / TF / GATE)
stays on the farm PC behind the Cloudflare Tunnel.

## Daily start

Named tunnel runs as Windows service `cloudflared` (boot-time) — install once:

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\cloudflare\install-tunnel-service.ps1
```

Backend origin (camera / classify) when needed:

```bat
start-egg-farm.bat
```

See `deploy/cloudflare/README.md` and `backend/README.md`.

## Flutter routes

Primary: `/auth`, `/dashboard`, `/production`, `/inventory`, `/reports`, `/profile`.
`/grading` redirects to `/production` (QC is embedded there).
