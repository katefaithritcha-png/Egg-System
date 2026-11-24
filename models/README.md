# Egg camera models

ESP32-CAM pushes JPEG only. Classification runs on the laptop via a **local relay**.

| File / folder | Role |
|---------------|------|
| `egg_quality_detection.tflite` | **LIVE** model used by relay `:8090` |
| `egg_quality_detection.labels.txt` | Class order: `clean`, `crack`, `dirty` |
| `savedmodel/` | Boot presence helper for farm start |

Duplicate `weight.tflite` / `weight1.tflite` copies were removed (same bytes as live; not loaded by the relay). Live grading is TFLite-only (`QUALITY_ENGINE=tflite_relay`).

## Live stream paint (matches Roboflow train)

Two independent conditions:

1. **Surface (whole egg)** — **Clean** = purple envelope, **Dirty** = red envelope  
2. **Crack (localized)** — sky-blue line on the crack region only — **never** a whole-egg envelope  

When both apply you see e.g. purple/red whole-egg + sky-blue crack spot (`Clean+Crack` / `Dirty+Crack`).

## Relay

Started by `start-egg-farm.bat` / `backend\start-egg-quality-relay.ps1`:

- Health: `http://127.0.0.1:8090/health` — **200 only when the model is actually loaded** (503 while warming/failed). Also publishes `confMinPct`, `crackConfMinPct`, `crackMarginPct` so the backend never guesses the relay's grading floors.  
- Classify: `POST http://127.0.0.1:8090/classify` (raw JPEG body) — returns `label` / `surface` / `hasCrack` plus the same thresholds. The backend uses this verdict directly; the TF sidecar forwards it (and the polygons) to the Live Camera HUD.
