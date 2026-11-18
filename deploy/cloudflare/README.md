# Cloudflare — Egg System public backend

Cloudflare is the **only client-facing backend**. Detection (OpenCV / TensorFlow)
stays on the farm PC behind the tunnel. Clients never use localhost FastAPI or
`:8000` docs.

```
Flutter UI / ESP32  →  Worker (workers.dev) and/or Tunnel (egg-farm.eggsorting.site)
                    →  Farm PC threaded origin :8000  (private)
                    →  Inner uvicorn :8001            (helper only)
```

## Public URLs

| Role | URL |
|------|-----|
| Hosted UI | `https://egg-system.paghasianjustine.workers.dev` |
| Farm API / camera | `https://egg-farm.eggsorting.site` |
| Same-origin API from hosted UI | `/metrics`, `/live.jpg`, `/farm/*` (Worker proxies to `FARM_ORIGIN`) |

Do **not** bookmark `http://127.0.0.1:8000`, FastAPI `/docs`, or `*.trycloudflare.com`.

## Stable tunnel

Tunnel name: `egg-farm-backend`  
Tunnel ID: `596c500f-08b4-44e8-980e-156aed033469`  
Hostname: `https://egg-farm.eggsorting.site` → `http://127.0.0.1:8000` (threaded front door)

### One-time DNS

See `DNS-SETUP.txt`. Domain `eggsorting.site` must be Active in Cloudflare, then add:

- CNAME `egg-farm` → `596c500f-08b4-44e8-980e-156aed033469.cfargotunnel.com` (Proxied)

Until DNS works, `start-egg-tunnel-smart.bat` falls back to a quick tunnel and
auto-updates `FARM_ORIGIN`.

### Tunnel as Windows service (recommended)

The named tunnel should run as a **Windows service** so `egg-farm.eggsorting.site`
stays reachable after reboot without `start-egg-farm.bat`:

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\cloudflare\install-tunnel-service.ps1
```

(UAC / Administrator required once.) This installs `cloudflared` as Automatic,
with `http2` + IPv4 flags. Uninstall: same script with `-Uninstall`.

`start-egg-farm.bat` still starts the **local Python origin** on `:8000`. The
tunnel bridge itself no longer depends on that bat once the service is installed.

### Daily use

1. Tunnel: Windows service `cloudflared` (boot-time)  
2. Backend origin: `c:\Egg System\start-egg-farm.bat` when detection/camera is needed  
3. Open only: `https://egg-system.paghasianjustine.workers.dev`
4. ESP32 `FARM_BACKEND_URL` = `https://egg-farm.eggsorting.site`

### Deploy Flutter web + Worker

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\cloudflare\deploy.ps1
```

Worker `src/worker.js` serves assets and proxies `/farm/*`, `/api/*`, `/metrics`,
`/live.jpg`, `/weight`, `/records`, `/health`, etc. to `FARM_ORIGIN`.

### Secrets

```bat
cd deploy\cloudflare
echo https://egg-farm.eggsorting.site| npx wrangler secret put FARM_ORIGIN
```

## What “backend” means

- **Public backend** = Cloudflare Tunnel + Worker
- **Farm origin** = local Python process (camera classify + GATE), not a user URL
- Inner FastAPI/uvicorn on `:8001` is an implementation detail — not for browsers
