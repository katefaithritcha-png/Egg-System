# Egg camera models

ESP32-CAM pushes JPEG only. Classification runs on the laptop via a **local relay**.

| File / folder | Role |
|---------------|------|
| `weight1.tflite` | Latest trained export (installed 2026-11-16) |
| `weight.tflite` | **Source of truth** — same bytes as current `weight1.tflite` |
| `egg_quality_detection.tflite` | **LIVE** copy used by relay `:8090` (same bytes as `weight.tflite`) |
| `egg_quality_detection.labels.txt` | Class order: `clean`, `crack`, `dirty` |
| `savedmodel/` | Empty / presence helper (optional) |

Legacy Ultralytics `.pt` egg weights (`egg_quality.pt`, `best.pt`, `cleanegg.pt`, etc.) were removed. Live grading is TFLite-only (`QUALITY_ENGINE=tflite_relay`).

## Live stream paint (matches Roboflow train)

Two independent conditions:

1. **Surface (whole egg)** — **Clean** = purple envelope, **Dirty** = red envelope  
2. **Crack (localized)** — sky-blue line on the crack region only — **never** a whole-egg envelope  

When both apply you see e.g. purple/red whole-egg + sky-blue crack spot (`Clean+Crack` / `Dirty+Crack`).

## Relay

Started by `start-egg-farm.bat` / `backend\start-egg-quality-relay.ps1`:

- Health: `http://127.0.0.1:8090/health`  
- Classify: `POST http://127.0.0.1:8090/classify` (raw JPEG body)
