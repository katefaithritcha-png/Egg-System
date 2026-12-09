from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import asyncio
import hmac
import ipaddress
import json
import multiprocessing as mp
import os
import queue as queue_mod
import random
import socket
import sys
import threading
import time

# Mirror the visible backend console to backend/logs/farm-backend.log.
# This Python uses python311._pth, so the script directory is not on sys.path.
try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from runtime_log import enable_file_log
    enable_file_log('farm-backend')
except Exception:
    pass

from dotenv import load_dotenv

# Load backend/.env before auth/Firebase imports. Ignore a leaked AUTH_TESTING=1
# from a parent test shell unless .env intentionally enables it.
_BACKEND_DIR_BOOT = Path(__file__).resolve().parent
_ENV_PATH = _BACKEND_DIR_BOOT / '.env'
_testing_in_dotenv = False
if _ENV_PATH.is_file():
    for _line in _ENV_PATH.read_text(encoding='utf-8').splitlines():
        _stripped = _line.strip()
        if _stripped and not _stripped.startswith('#') and _stripped.startswith('AUTH_TESTING='):
            _testing_in_dotenv = _stripped.split('=', 1)[1].strip().strip('"\'') == '1'
            break
load_dotenv(_ENV_PATH)
if not _testing_in_dotenv:
    os.environ.pop('AUTH_TESTING', None)

import cv2
import numpy as np
import requests
import mimetypes
from flask import Flask
from requests.adapters import HTTPAdapter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from auth import (
    get_shared_farm_snapshot,
    get_user_from_authorization,
    init_auth,
    put_shared_farm_snapshot,
)
from egg_sync import (
    attach_weight_to_egg,
    delete_eggs_for_utc_day,
    firestore_patch_egg,
    get_store,
    ingest_body,
    remember_sorted_egg,
    sorting_result_for,
)
import uuid
from roboflow_egg import infer_bgr_frame
from security_http import cors_origins, farm_device_token

# ESP32-CAM serves still JPEGs on port 82 (/jpg). Port 81 is mjpeg/HTML only.
ESP32_STREAM_URL = (os.environ.get('ESP32_STREAM_URL') or '').strip() or 'http://192.168.11.236:82/jpg'
# Legacy GC2145 adaptive exposure loop — disabled by default for OV5640 (hardware AEC/AGC).
CAM_AEC_ENABLE = os.environ.get('CAM_AEC_ENABLE', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# Floor for empty-pad / normal eggs. True shell washout may still go to 0.
CAM_AEC_MIN = int(float(os.environ.get('CAM_AEC_MIN', '2')))
CAM_AEC_MAX = int(float(os.environ.get('CAM_AEC_MAX', '14')))
# Day/night baseline — high enough that morning eggs are not crushed dark.
CAM_AEC_DEFAULT = int(float(os.environ.get('CAM_AEC_DEFAULT', '6')))
# Target shell brightness (0..255). ~118 keeps dirt visible morning + night.
CAM_AEC_TARGET_LUMA = float(os.environ.get('CAM_AEC_TARGET_LUMA', '118'))
# USB-serial CAM keepalive. Opening the CAM's FTDI/CH340 port toggles DTR/RTS,
# which hard-resets the ESP32. If that adapter stays plugged in (e.g. right
# after flashing), the pulse can reboot a booting CAM forever. Set 0 to disable.
CAM_SERIAL_WAKE = os.environ.get('CAM_SERIAL_WAKE', '1').strip().lower() not in (
    '0', 'false', 'no',
)
# Soft highlight roll-off for detect/classify (live MJPEG stays raw JPEG).
CAM_DEGLARE_ENABLE = os.environ.get('CAM_DEGLARE_ENABLE', '1').strip().lower() not in (
    '0', 'false', 'no',
)
_cam_aec_lock = threading.Lock()
_cam_aec_value = CAM_AEC_DEFAULT
_cam_aec_last_push = 0.0
_cam_aec_last_log = 0.0
_cam_aec_busy = False
# LIVE: Empty SavedModel + Ultralytics Clean/Crack/Dirty .pt
_BACKEND_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _BACKEND_DIR.parent
# Flutter web UI — served via named tunnel when Worker is rate-limited (1027/429).
_WEB_ROOT = _PROJECT_ROOT / 'build' / 'web'
SAVEDMODEL_DIR = _PROJECT_ROOT / 'models' / 'savedmodel'
LABELS_PATH = _PROJECT_ROOT / 'models' / 'labels.txt'
# Kept for older call sites that still print MODEL_DIR.
MODEL_DIR = SAVEDMODEL_DIR
# Option A: local TFLite relay grades Clean/Crack/Dirty (preferred).
QUALITY_ENGINE = os.environ.get('QUALITY_ENGINE', 'tflite_relay').strip().lower()
QUALITY_RELAY_URL = os.environ.get(
    'QUALITY_RELAY_URL', 'http://127.0.0.1:8090',
).rstrip('/')
QUALITY_RELAY = os.environ.get('QUALITY_RELAY', '1').strip().lower() not in (
    '0', 'false', 'no',
)
TFLITE_QUALITY = _PROJECT_ROOT / 'models' / 'egg_quality_detection.tflite'
# Legacy Ultralytics .pt (only when QUALITY_ENGINE != tflite_relay).
COMBINED_PT = _PROJECT_ROOT / 'models' / 'egg_quality.pt'
COMBINED_PT_ALT = _PROJECT_ROOT / 'egg_quality.pt'
CLEAN_PT = _PROJECT_ROOT / 'models' / 'cleanegg.pt'
CRACK_PT = _PROJECT_ROOT / 'models' / 'crack_exp2.pt'
DIRTY_PT = _PROJECT_ROOT / 'models' / 'dirty_exp.pt'
CLEAN_PT_ALT = _PROJECT_ROOT / 'cleanegg.pt'
CRACK_PT_ALT = _PROJECT_ROOT / 'exp-2.pt'
DIRTY_PT_ALT = _PROJECT_ROOT / 'exp.pt'
# Ultralytics Seoul dedicated endpoints (optional cloud; local .pt is primary).
# exp-2-seoul = Crack ; exp-seoul = Dirty
CRACK_CLOUD_URL = os.environ.get(
    'CRACK_CLOUD_URL',
    'https://predict-6af080f7a6dda91f156bffc1-dproatj77a-du.a.run.app/predict',
).strip()
DIRTY_CLOUD_URL = os.environ.get(
    'DIRTY_CLOUD_URL',
    'https://predict-6af08158a6dda91f156bffc3-dproatj77a-du.a.run.app/predict',
).strip()
YOLO_CLOUD = os.environ.get('YOLO_CLOUD', '0').strip().lower() not in (
    '0', 'false', 'no', 'off',
)
ULTRALYTICS_API_KEY = (
    os.environ.get('ULTRALYTICS_API_KEY') or os.environ.get('ULTRA_API_KEY') or ''
).strip()

CONFIDENCE_THRESHOLD = 55.0
# Balanced Clean / Crack / Dirty — ONE shared proof bar (no class favored).
# Raise floor so mid YOLO noise cannot invent a grade; both defects share it.
DEFECT_SCORE_MIN = float(os.environ.get('DEFECT_SCORE_MIN', '68.0'))
CRACK_SCORE_MIN = float(os.environ.get('CRACK_SCORE_MIN', str(DEFECT_SCORE_MIN)))
DIRTY_SCORE_MIN = float(os.environ.get('DIRTY_SCORE_MIN', str(DEFECT_SCORE_MIN)))
# Same margin both ways — winner must clearly beat the other defect.
DEFECT_MARGIN = float(os.environ.get('DEFECT_MARGIN', '12.0'))
CRACK_OVER_DIRTY = float(os.environ.get('CRACK_OVER_DIRTY', str(DEFECT_MARGIN)))
DIRTY_OVER_CRACK = float(os.environ.get('DIRTY_OVER_CRACK', str(DEFECT_MARGIN)))
# Sustained SCAN averages — same bar for Crack and Dirty.
DEFECT_AVG_MIN = float(os.environ.get('DEFECT_AVG_MIN', '58.0'))
CRACK_AVG_MIN = float(os.environ.get('CRACK_AVG_MIN', str(DEFECT_AVG_MIN)))
DIRTY_AVG_MIN = float(os.environ.get('DIRTY_AVG_MIN', str(DEFECT_AVG_MIN)))
# Shell CV alone never invents a defect — model must already be in this band.
SHELL_CONFIRM_MIN = float(os.environ.get('SHELL_CONFIRM_MIN', '42.0'))
REJECT_MARGIN = 6.0
# 320 keeps Crack/Dirty under ~1–2s/CPU; 640 was 12–17s and SCAN locked Clean first.
YOLO_IMG_SIZE = int(os.environ.get('YOLO_IMG_SIZE', '320') or 320)
# cleanegg.pt needs 640 — at 320 it scores ~0 on tunnel JPEG and Clean never wins.
CLEAN_YOLO_IMG_SIZE = int(os.environ.get('CLEAN_YOLO_IMG_SIZE', '640') or 640)
YOLO_CONF_MIN = float(os.environ.get('YOLO_CONF_MIN', '0.25'))
YOLO_MAX_DET = int(os.environ.get('YOLO_MAX_DET', '5') or 5)
INSPECT_WINDOW_SEC = 2.5
# Short camera watch, then commit Clean/Crack. Early-exit when votes are clear
# so a moving egg is not stuck on DETECTING while it leaves the FOV.
# Weight stays pending until the same egg (Clean/Crack/Dirty) hits the HX711.
# Full camera watch before Clean / Crack / Dirty is locked.
SCAN_SEC = max(3.0, float(os.environ.get('SCAN_SEC', '5.0')))
# Early declare when votes are already clear (GATE/QUALITY sooner).
SCAN_EARLY_SEC = float(os.environ.get('SCAN_EARLY_SEC', '5.0'))
SCAN_EARLY_SEC = max(1.0, min(SCAN_EARLY_SEC, SCAN_SEC))
INSPECT_GIVE_UP_SEC = 6.0
ROBOFLOW_TIMEOUT_SEC = 1.0
# 0 = off for live speed. Roboflow was stacking with /jpg pulls and lagging the CAM.
ROBOFLOW_EVERY_N = int(os.environ.get('ROBOFLOW_EVERY_N', '0'))
GRAB_SLEEP_SEC = 0.01
# Vision ticks must stay near-zero sleep — any pause here delays tracker vs live.
CLASSIFY_SLEEP_SEC = float(os.environ.get('CLASSIFY_SLEEP_SEC', '0.01'))
CLASSIFY_HEAVY_SLEEP_SEC = float(os.environ.get('CLASSIFY_HEAVY_SLEEP_SEC', '0.08'))
# Empty SavedModel + Clean/Crack/Dirty .pt + shell CV. Set CLASSIFY_TF=0 for track-only debug.
CLASSIFY_TF = os.environ.get('CLASSIFY_TF', '1').strip().lower() not in (
    '0', 'false', 'no',
)
# Clear sticky Clean→scale wait so the next egg can detect (was 120s).
AWAIT_WEIGHT_TIMEOUT_SEC = float(os.environ.get('AWAIT_WEIGHT_TIMEOUT_SEC', '20'))
# After a count, ignore re-locks until the egg has left FOV this long.
# Keep short so the next egg on the belt still gets its own 5s SCAN.
FOV_CLEAR_SEC = float(os.environ.get('FOV_CLEAR_SEC', '0.45'))
# After a grade, empty pad this long → unlock so the NEXT egg can SCAN.
FOV_CLEAR_AFTER_RESULT_SEC = float(
    os.environ.get('FOV_CLEAR_AFTER_RESULT_SEC', '0.25')
)
# Anti double-count on the SAME egg flicker only — not a gap between eggs.
COUNT_COOLDOWN_SEC = float(os.environ.get('COUNT_COOLDOWN_SEC', '1.2'))
# HUD confidence floor when a scan result is held (not a fake class score).
# Floor for display/commit only — 0 means use the trained-model confidence as-is.
# (Old default 1.0 was treated as a 0–1 fraction and painted as fake "100%".)
SCAN_RESULT_CONF = float(os.environ.get('SCAN_RESULT_CONF', '0'))
# Extra YOLO wait after SCAN_SEC when all peaks are still empty.
SCAN_YOLO_WAIT_SEC = float(os.environ.get('SCAN_YOLO_WAIT_SEC', '0.5'))
# After Clean/Crack/Dirty, keep eggSeen+cleanEgg/rejectEgg for DevKit GATE swing
# through belt travel (camera → gate). Must outlast one flaky HB gap.
# DevKit HB over tunnel can lag — keep Clean/Crack/Dirty GATE cues long enough
# for at least one successful /api/gate-cue fetch after camera commit.
# Hold Clean long enough for belt travel to the pad (DevKit weigh path).
GATE_HOLD_SEC = float(os.environ.get('GATE_HOLD_SEC', '12.0'))
# Dirty/Crack only need ~3s GATE+QUALITY on DevKit — long sticky reject blocked
# the next Dirty/Crack until a hard web refresh cleared FOV lock.
REJECT_GATE_HOLD_SEC = float(os.environ.get('REJECT_GATE_HOLD_SEC', '4.0'))
# Live display scale vs full CAM frame (sensor zoom is a no-op on this board).
# 100 = full native FOV (required for smooth conveyor motion — zoom re-encodes lag).
# 70 = 70% size centered (zoom out). >100 = zoom in.
LIVE_ZOOM_PCT = float(os.environ.get('LIVE_ZOOM_PCT', '100'))
# Live gain OFF by default — stock ESP32 JPEG (set LIVE_DARKEN_* only if needed).
LIVE_DARKEN_ALPHA = float(os.environ.get('LIVE_DARKEN_ALPHA', '1.0'))
LIVE_DARKEN_BETA = int(float(os.environ.get('LIVE_DARKEN_BETA', '0')))
LIVE_SHELL_RECOVER = os.environ.get('LIVE_SHELL_RECOVER', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# Off by default — specular paint made live look flat/cartoon.
LIVE_SPECULAR_ROLL = os.environ.get('LIVE_SPECULAR_ROLL', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# Off by default — stock live picture. Set LIVE_FIX_CHROMA=1 only if olive glitch returns.
LIVE_FIX_CHROMA = os.environ.get('LIVE_FIX_CHROMA', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# Prefer untouched CAM JPEG on Live (skip mushy motion/preview re-encode).
LIVE_RAW_ONLY = os.environ.get('LIVE_RAW_ONLY', '1').strip().lower() not in (
    '0', 'false', 'no',
)
# Human-facing shell detail (legacy GC2145 320x240 enhancement): OFF by default
# for OV5640 5MP so crisp hardware JPEGs stream untouched with zero OpenCV lag.
LIVE_SHELL_DETAIL = os.environ.get('LIVE_SHELL_DETAIL', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# LED glare: compress specular cores AFTER brightness gain so +40% cannot clip
# them back to white. Lower knee / smaller strength = more glare suppression.
LIVE_GLARE_KNEE = float(os.environ.get('LIVE_GLARE_KNEE', '188.0'))
LIVE_GLARE_STRENGTH = float(os.environ.get('LIVE_GLARE_STRENGTH', '0.18'))
# Digital pan/zoom on Live. OFF by default — crop+reencode stole CPU from
# detect/SCAN and made Live crashy/laggy; tracker oval paints on full FOV.
LIVE_FOLLOW_EGG = os.environ.get('LIVE_FOLLOW_EGG', '0').strip().lower() not in (
    '0', 'false', 'no',
)
# Fraction of the frame kept around the egg while following (lower = closer zoom).
# Keep near 1.0 — aggressive crop looked pixelated and lagged on Live.
LIVE_FOLLOW_KEEP = float(os.environ.get('LIVE_FOLLOW_KEEP', '0.92'))
LIVE_FOLLOW_KEEP = max(0.70, min(1.0, LIVE_FOLLOW_KEEP))
# How many frames ahead to lead the pan (rolling eggs need more lead).
LIVE_FOLLOW_LEAD = float(os.environ.get('LIVE_FOLLOW_LEAD', '2.0'))
LIVE_FOLLOW_LEAD = max(0.0, min(8.0, LIVE_FOLLOW_LEAD))

# How many recent detection records to keep for the /records endpoint.
MAX_RECORDS = 200

_auth_flask = Flask('egg-auth')
init_auth(_auth_flask)


class _PrependAuthPath:
    """Starlette strips /auth on mount; Flask routes still expect /auth/..."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO') or ''
        if not path.startswith('/auth'):
            environ['PATH_INFO'] = '/auth' + (path if path.startswith('/') else '/' + path)
        return self.wsgi_app(environ, start_response)


# Front door serves /auth on its own threads so TF/GIL stuck uvicorn cannot 502 Account Management.
_auth_wsgi = _PrependAuthPath(_auth_flask)


def _is_private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split('%')[0])
        return bool(addr.is_private or addr.is_loopback)
    except ValueError:
        return False

metrics = {
    'goodEggs': 0,
    'crackedEggs': 0,
    'dirtyEggs': 0,
    'status': 'Running — waiting for ESP32-CAM',
    'lastLabel': 'N/A',
    'lastConfidence': 0.0,
    'lastWeightGrams': 0.0,
    'lastSizeClass': 'N/A',
    'lastMeasurementStatus': 'uncalibrated',
    'connected': False,
}

# Chronological log of every confirmed detection (egg present, above threshold).
# Each entry: { timestamp, label, confidence, category, weightGrams, sizeClass }
detection_records: deque = deque(maxlen=MAX_RECORDS)
_RECORDS_LOCK = threading.RLock()
_RECORDS_PATH = _BACKEND_DIR / 'data' / 'live_detections.json'
# Per-egg detection EVIDENCE stills (tracker + final class). One JPEG per graded egg.
SNAPSHOT_DIR = Path(
    os.environ.get('DETECTION_SNAPSHOT_DIR', str(_BACKEND_DIR / 'data' / 'detection_snapshots'))
)
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
_snapshot_lock = threading.Lock()
_last_snapshot_path = ''
_last_snapshot_meta: dict = {}
_snapshot_evidence_tid = 0
_snapshot_live_at = 0.0
# Save one evidence JPEG per egg when Clean/Crack/Dirty is committed.
SNAPSHOT_EVERY_EGG = os.environ.get('SNAPSHOT_EVERY_EGG', '1').strip().lower() not in (
    '0', 'false', 'no',
)
# Preview-only refresh of latest.jpg while tracking (does NOT create evidence files).
SNAPSHOT_LIVE_SEC = float(os.environ.get('SNAPSHOT_LIVE_SEC', '0.50'))

# Exact live-stream stills for training (same bytes as /live.jpg).
STREAM_SNAP_DIR = Path(
    os.environ.get('STREAM_SNAP_DIR', str(_BACKEND_DIR / 'data' / 'stream_snaps'))
)
STREAM_SNAP_LABELS = ('crack', 'clean', 'dirty', 'dirty_crack', 'unlabeled')
for _snap_lbl in STREAM_SNAP_LABELS:
    (STREAM_SNAP_DIR / _snap_lbl).mkdir(parents=True, exist_ok=True)
_stream_snap_lock = threading.Lock()
_last_stream_snap: dict = {}
# Exact JPEG content hashes already saved this session (Roboflow dup guard).
_stream_snap_hashes: set[str] = set()
_stream_snap_last_hash = ''
_stream_snap_last_seq = -1
_stream_snap_seq_counter = 0


_force_empty_records_save = False  # True only during POST /reset


def _save_live_detections() -> None:
    """Persist Live Inspection rows to Firebase (source of truth)."""
    global _force_empty_records_save
    with _RECORDS_LOCK:
        try:
            import farm_store
            # Never clobber a non-empty Firebase board with an empty in-memory board
            # (restart race / bg save). Only Reset may write empty on purpose.
            if not detection_records and not _force_empty_records_save:
                try:
                    remote = farm_store.load_live_board()
                    if remote and remote.get('records'):
                        print(
                            '[records] skip empty save — Firebase still has '
                            f'{len(remote.get("records") or [])} row(s)',
                            flush=True,
                        )
                        return
                except Exception:
                    pass
            payload = {
                'goodEggs': int(metrics.get('goodEggs') or 0),
                'crackedEggs': int(metrics.get('crackedEggs') or 0),
                'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
                'records': list(detection_records),
                'savedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
            }
            farm_store.save_live_board(payload)
        except Exception as exc:
            print(f'[records] Firebase save failed: {exc}', flush=True)
        finally:
            _force_empty_records_save = False


def _save_live_detections_bg() -> None:
    """Firebase save off the classify path so /records updates feel instant after the 5s scan."""
    threading.Thread(target=_save_live_detections, daemon=True, name='save-live').start()



def _detection_is_reject(rec: dict | None) -> bool:
    """Crack/Dirty rows finish at camera — never wait for the scale."""
    if not isinstance(rec, dict):
        return False
    cat = str(rec.get('category') or '')
    lab = str(rec.get('label') or '').lower()
    return (
        cat in ('crackedEggs', 'dirtyEggs')
        or ('crack' in lab and 'no crack' not in lab)
        or 'dirty' in lab
        or 'soil' in lab
        or 'stain' in lab
    )


def _apply_live_board_payload(data: dict) -> None:
    rows = data.get('records') or []
    detection_records.clear()
    for row in rows:
        if isinstance(row, dict) and row.get('id'):
            detection_records.append(row)
    metrics['goodEggs'] = int(data.get('goodEggs') or 0)
    metrics['crackedEggs'] = int(data.get('crackedEggs') or 0)
    metrics['dirtyEggs'] = int(data.get('dirtyEggs') or 0)
    good_n = 0
    crack_n = 0
    dirty_n = 0
    for row in detection_records:
        cat = str(row.get('category') or '').lower()
        lab = str(row.get('label') or '').lower()
        if cat == 'crackedeggs' or ('crack' in lab and 'no crack' not in lab):
            crack_n += 1
        elif cat == 'dirtyeggs' or 'dirty' in lab or 'soil' in lab or 'stain' in lab:
            dirty_n += 1
        else:
            good_n += 1
    if good_n > int(metrics.get('goodEggs') or 0):
        metrics['goodEggs'] = good_n
    if crack_n > int(metrics.get('crackedEggs') or 0):
        metrics['crackedEggs'] = crack_n
    if dirty_n > int(metrics.get('dirtyEggs') or 0):
        metrics['dirtyEggs'] = dirty_n
    if detection_records:
        last = detection_records[-1]
        lab = str(last.get('label') or '')
        if lab:
            metrics['lastLabel'] = (
                lab if 'egg' in lab.lower() else f'{lab} Egg'
            )
        try:
            metrics['lastConfidence'] = float(last.get('confidence') or 0)
        except (TypeError, ValueError):
            pass
        if last.get('awaitingWeight'):
            metrics['status'] = f'{lab or "Clean"} recorded — waiting for weight'
            metrics['lastSizeClass'] = 'pending'
            metrics['lastWeightGrams'] = 0.0
        elif isinstance(last.get('weightGrams'), (int, float)) and float(last['weightGrams']) >= 5.0:
            metrics['lastWeightGrams'] = float(last['weightGrams'])
            metrics['lastSizeClass'] = str(last.get('sizeClass') or 'N/A')
            metrics['status'] = 'Running'
        elif _detection_is_reject(last):
            metrics['lastWeightGrams'] = 0.0
            metrics['lastSizeClass'] = 'N/A'
            metrics['lastMeasurementStatus'] = 'reject'
            metrics['lastIsReject'] = True
            metrics['weightDisplay'] = 'Reject'
            metrics['status'] = f'{lab or "Crack"} recorded — Reject (no scale)'


def _load_live_detections() -> None:
    """Restore today's live board from Firebase after process restart."""
    try:
        import farm_store
        data = farm_store.load_live_board()
        if not data:
            # One-time migrate from legacy local JSON if present.
            if _RECORDS_PATH.exists():
                legacy = json.loads(_RECORDS_PATH.read_text(encoding='utf-8'))
                if legacy.get('records'):
                    _apply_live_board_payload(legacy)
                    farm_store.save_live_board({
                        'goodEggs': int(metrics.get('goodEggs') or 0),
                        'crackedEggs': int(metrics.get('crackedEggs') or 0),
                        'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
                        'records': list(detection_records),
                        'savedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
                    })
                    print(
                        f'[records] migrated {len(detection_records)} '
                        'detection(s) from disk → Firebase',
                        flush=True,
                    )
                    try:
                        _RECORDS_PATH.unlink(missing_ok=True)
                    except Exception:
                        pass
            return
        _apply_live_board_payload(data)
        print(
            f'[records] restored {len(detection_records)} detection(s) from Firebase',
            flush=True,
        )
    except Exception as exc:
        print(f'[records] Firebase load failed: {exc}', flush=True)


_load_live_detections()
# Ensure Firebase board doc exists even when empty (refresh-safe).
if not detection_records:
    try:
        import farm_store
        if farm_store.load_live_board() is None:
            _save_live_detections()
    except Exception:
        pass

labels = []
signature = None
input_name = None
input_shape = (224, 224, 3)
_thread_started = False
_thread_lock = threading.Lock()

debug_info = {
    'rawScores': [],
    'topClasses': [],
    'lastFrameTimestamp': '',
    'frameCount': 0,
}

# ── Weight state ───────────────────────────────────────────────────────────
# Holds the most recent weight pushed by a physical scale via POST /weight.
# Clean eggs await this; Crack/Dirty never wait for the scale.
# If no scale is connected the stream_worker simulates a plausible value.
_weight_lock = threading.Lock()
_pending_weight: float | None = None   # set by POST /weight, consumed once
_last_live_weight_at = 0.0  # monotonic time of last non-empty scale reading
_LIVE_WEIGHT_HOLD_SEC = 0.4  # drop stale grams fast so empty belt is not an egg

# One camera egg → one system record. Clean waits for the scale; Crack/Dirty do not.
_egg_pipe_lock = threading.RLock()
_egg_pipe = {
    'id': '',
    'camera': '',          # Clean | Crack | Dirty
    'category': '',        # goodEggs | crackedEggs | dirtyEggs
    'awaiting_weight': False,
    'weighed': False,
    'opened_at': 0.0,
    'left_fov_at': 0.0,
}

_heartbeat_lock = threading.RLock()
_esp32_last_seen = 0.0
_clean_hold_until = 0.0
_reject_hold_until = 0.0
_gate_seq = 0  # increments on every camera Clean/Crack/Dirty commit

# ESP32 stops the belt at the IR, then asks for one decision on this egg.
_inspect_lock = threading.RLock()
_inspect = {
    'waiting': False,
    'ready': False,
    'reject': False,
    'label': '',
    'asked_at': 0.0,
    'best_good': 0.0,
    'best_crack': 0.0,
    'best_dirty': 0.0,
}
_esp32_device = 'ESP32-CAM'
_last_hardware_ip = ''
# Sensor identity reported by the CAM heartbeat (tunnel mode skips local :81/:82).
_cam_sensor_info = {}
_stream_url_lock = threading.Lock()
_stream_url_epoch = 0
HEARTBEAT_TTL_SECONDS = 30.0  # tolerate brief Wi‑Fi blips — CAM keep-alive recovers
_pending_servo_test = False
_pending_servo_lock = threading.Lock()
_pending_cam_reboot = False
_pending_cam_reboot_lock = threading.Lock()
_cam_reboot_sent_at = 0.0
_jpeg_lock = threading.Lock()
_last_jpeg = b''
_last_jpeg_at = 0.0
_raw_lock = threading.Lock()
_frame_cond = threading.Condition(_raw_lock)
_last_raw = b''
_last_raw_at = 0.0
_raw_seq = 0
_preview = b''
_preview_at = 0.0
_src_wh = (640, 480)
# Instant /watch cache: always the newest JPEG (raw or lightly painted). Never queues.
_view_lock = threading.Lock()
_view_jpeg = b''
_view_seq = 0
_view_at = 0.0
_stream_tick = 0  # bumps on raw + painted so MJPEG pushes overlay frames
# Last tracker HUD — re-painted onto every new CAM JPEG so MJPEG shows the box.
_hud_lock = threading.Lock()
_hud_box = None
_hud_label = ''
_hud_conf = 0.0
_hud_id = 0
_hud_egg_poly: list | None = None
_hud_crack_poly: list | None = None
_hud_crack_box = None  # model crack box — real detect place (not center fake)
# Line-1 surface grade for paint: Clean|Dirty (whole-egg). Crack is line-2 only.
_hud_surface = ''
_hud_paint_busy = False
_hud_hold_until = 0.0  # keep oval on through brief detect misses (no blink)
_hud_pending_jpg: bytes | None = None
_hud_pending_seq = 0
# Latest relay polygons for Live Camera paint (Roboflow-style colors).
_relay_det_lock = threading.Lock()
_relay_last_dets: list = []
_relay_last_predictions: list = []
_relay_last_at = 0.0
# The relay already decides Clean/Crack/Dirty from the trained model. Keep its
# verdict here so the backend does not re-derive (and contradict) it.
_relay_last_verdict: dict | None = None
_relay_http_local = threading.local()
_relay_fail_n = 0
_relay_last_error = ''
# Relay publishes its grading floors on every response; keep them in sync.
_relay_conf_floor = 22.0
_relay_crack_floor = 32.0
_relay_crack_margin = 0.0


def _relay_http():
    """Thread-local keep-alive session for the local relay (one handshake, many SCAN ticks)."""
    session = getattr(_relay_http_local, 'session', None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        session.headers.update({'User-Agent': 'egg-farm-backend/1.0'})
        _relay_http_local.session = session
    return session


def _relay_verdict(max_age_s: float = 1.5) -> dict | None:
    """Latest relay Clean/Crack/Dirty verdict, only if it belongs to this frame."""
    with _relay_det_lock:
        verdict = _relay_last_verdict
    if not verdict:
        return None
    if (time.monotonic() - float(verdict.get('at') or 0.0)) > max_age_s:
        return None
    return dict(verdict)


def _relay_payload() -> dict:
    """Relay verdict + polygons, packed for the TF sidecar → parent hop."""
    with _relay_det_lock:
        return {
            'verdict': dict(_relay_last_verdict) if _relay_last_verdict else None,
            'dets': list(_relay_last_dets or []),
            'preds': list(_relay_last_predictions or []),
        }


def _sync_relay_thresholds(data: dict) -> None:
    """Use the relay's published Crack floor/margin instead of local guesses."""
    global _relay_conf_floor, _relay_crack_floor, _relay_crack_margin
    if not isinstance(data, dict):
        return
    try:
        if data.get('confMinPct') is not None:
            _relay_conf_floor = float(data['confMinPct'])
        if data.get('crackConfMinPct') is not None:
            _relay_crack_floor = float(data['crackConfMinPct'])
        if data.get('crackMarginPct') is not None:
            _relay_crack_margin = float(data['crackMarginPct'])
    except (TypeError, ValueError):
        pass


def _accept_relay_payload(msg) -> None:
    """Parent side of the sidecar hop: keep Live paint + HUD on the relay verdict."""
    global _relay_last_dets, _relay_last_predictions, _relay_last_at, _relay_last_verdict
    if not msg or len(msg) < 5 or not isinstance(msg[4], dict):
        return
    payload = msg[4]
    verdict = payload.get('verdict')
    if not isinstance(verdict, dict):
        return
    with _relay_det_lock:
        prev = _relay_last_verdict
        if prev and float(prev.get('at') or 0.0) > float(verdict.get('at') or 0.0):
            return  # a newer direct call already landed in this process
        _relay_last_verdict = dict(verdict)
        _relay_last_dets = list(payload.get('dets') or [])
        _relay_last_predictions = list(payload.get('preds') or [])
        _relay_last_at = time.monotonic()


_track_fail_streak = 0  # consecutive non-egg gate fails before drop
_ann_at = 0.0
_ann_jpeg = b''
_classify_n = 0
_live_lock = threading.RLock()
_live = {'label': '', 'good': 0.0, 'crack': 0.0, 'dirty': 0.0}
_rf_pool = ThreadPoolExecutor(max_workers=1)
_rf_tick = 0
_rf_busy = False
_rf_busy_lock = threading.Lock()
_rf_last = None
_rf_last_lock = threading.Lock()


def _hardware_online() -> bool:
    with _heartbeat_lock:
        hb_ok = (
            _esp32_last_seen > 0
            and (time.monotonic() - _esp32_last_seen) < HEARTBEAT_TTL_SECONDS
        )
    if hb_ok:
        return True
    # CAM /api/frame push proves the station is up even when /api/status lags.
    with _raw_lock:
        raw_at = _last_raw_at
    return bool(raw_at and (time.monotonic() - raw_at) < HEARTBEAT_TTL_SECONDS)


def _quick_jpg_alive(jpg_url: str) -> bool:
    """True only if the URL returns a real JPEG (rejects DevKit 'nojpeg' stubs)."""
    try:
        r = _jpg_session.get(
            jpg_url, timeout=(0.35, 0.8), headers={'Connection': 'close'},
        )
        ok = (
            r.status_code == 200
            and len(r.content) >= 500
            and r.content[:2] == b'\xff\xd8'
        )
        r.close()
        return ok
    except Exception:
        return False


def _adopt_cam_jpg(jpg: str, reason: str = '') -> bool:
    """Switch the puller to jpg only when it actually serves frames."""
    global ESP32_STREAM_URL, _stream_url_epoch, _cam_pick, _direct_jpg
    jpg = _jpg_url((jpg or '').strip())
    if not jpg.startswith('http') or ':8000' in jpg or '127.0.0.1' in jpg:
        return False
    with _stream_url_lock:
        cur = _direct_jpg or ESP32_STREAM_URL
    if cur == jpg:
        return True
    # Trust CAM heartbeats for URL changes — probing :82 here fought the puller
    # and left /watch stuck on "waiting for JPEG".
    with _stream_url_lock:
        ESP32_STREAM_URL = jpg
        _direct_jpg = jpg
        _stream_url_epoch += 1
        _cam_pick = 0
    print(f'[heartbeat] camera JPEG set to {jpg}{(" (" + reason + ")") if reason else ""}', flush=True)
    return True


_cam_hb_jpg = -1  # last JPEG byte count reported by CAM heartbeat (-1 = unknown)
_cam_hb_jpg_lock = threading.Lock()
_hb_pull_lock = threading.Lock()
_hb_pull_busy = False


def _note_heartbeat(device: str, stream_url: str = '') -> None:
    global _esp32_last_seen, _esp32_device
    name = (device or 'ESP32-CAM').strip() or 'ESP32-CAM'
    with _heartbeat_lock:
        _esp32_last_seen = time.monotonic()
        # Prefer remembering the real station name; don't let a mis-flashed
        # DevKit (reporting as ESP32-CAM) erase DevKit presence forever.
        if 'devkit' in name.lower() or 'cam' in name.lower():
            _esp32_device = name
    # Camera URL adoption happens in /api/status after a live JPEG probe.
    print(f'[heartbeat] {name} ONLINE', flush=True)


_hb_lan_miss_until = 0.0


def _pull_once_from_url(jpg_url: str) -> bool:
    """One short :82 pull — backup when CAM push is stalled on this Wi‑Fi."""
    jpg_url = _jpg_url((jpg_url or '').strip())
    if not jpg_url.startswith('http'):
        return False
    try:
        # Tiny timeout — extender isolation must not stall HB / motion.
        r = _jpg_session.get(
            jpg_url, timeout=(0.15, 0.40), headers={'Connection': 'close'},
        )
        body = r.content or b''
        r.close()
        if r.status_code == 200 and len(body) >= 200 and body[:2] == b'\xff\xd8':
            _store_live_jpeg(body)
            print(f'[live] HB-pull JPEG {len(body)}B from {jpg_url}', flush=True)
            return True
    except Exception as exc:
        print(f'[live] HB-pull miss: {exc}', flush=True)
    return False


def _maybe_pull_on_heartbeat(jpg_url: str, cam_jpg: int) -> None:
    """If CAM says it has a picture but laptop has none, try pull immediately."""
    global _hb_pull_busy, _hb_lan_miss_until
    with _raw_lock:
        raw_age = (time.monotonic() - _last_raw_at) if _last_raw_at else 999.0
    # Known zero encode → don't waste pulls. Unknown (-1, old flash) still try.
    if 0 <= cam_jpg < 200:
        return
    # Pull sooner — tunnel CAM POSTs often arrive 1–3s late.
    if raw_age < 0.45:
        return
    # Extender: after LAN fails, skip HB-pull for a while (tunnel push only).
    if time.monotonic() < _hb_lan_miss_until:
        return
    if not jpg_url:
        with _stream_url_lock:
            jpg_url = _direct_jpg or ESP32_STREAM_URL
    if not jpg_url:
        return
    with _hb_pull_lock:
        if _hb_pull_busy:
            return
        _hb_pull_busy = True

    def _run() -> None:
        global _hb_pull_busy, _hb_lan_miss_until
        try:
            if _pull_once_from_url(jpg_url):
                return
            for alt in _grab_urls()[:2]:
                if alt != jpg_url and _pull_once_from_url(alt):
                    return
            # LAN dead — cool down so HB path stops blocking / spam.
            _hb_lan_miss_until = time.monotonic() + 45.0
        finally:
            with _hb_pull_lock:
                _hb_pull_busy = False

    threading.Thread(target=_run, name='hb-pull', daemon=True).start()


def _detection_grams(rec: dict | None) -> float:
    """Real load-cell grams, or 0 when missing/placeholder."""
    if not isinstance(rec, dict):
        return 0.0
    try:
        return float(rec.get('weightGrams') or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _detection_needs_weight(rec: dict | None) -> bool:
    """True when this Clean board row still needs a real scale attach (≥5 g)."""
    if not isinstance(rec, dict):
        return False
    if _detection_grams(rec) >= 5.0:
        return False
    if _detection_is_reject(rec):
        return False
    cat = str(rec.get('category') or '')
    lab = str(rec.get('label') or '').lower()
    if cat not in ('goodEggs', 'crackedEggs', 'dirtyEggs'):
        # Label-only rows (older restores) — Clean only.
        if not ('clean' in lab or 'good' in lab or 'no crack' in lab):
            return False
    size_raw = str(rec.get('sizeClass') or '').strip().lower()
    # Finalized / reject N/A — never reopen for pad grams.
    if size_raw in ('n/a', 'na'):
        return False
    # Prefer explicit awaiting flag; also reopen Clean orphans still pending.
    if rec.get('awaitingWeight'):
        return True
    if size_raw in ('pending', 'unsized', ''):
        return True
    return False


def _oldest_pending_clean() -> dict | None:
    """FIFO: oldest Clean still waiting for ≥5 g (pad attach order)."""
    for rec in list(detection_records):
        if _detection_is_reject(rec):
            continue
        if not _detection_needs_weight(rec):
            continue
        cat = str(rec.get('category') or '')
        lab = str(rec.get('label') or '').lower()
        if cat == 'goodEggs' or 'clean' in lab or 'good' in lab or 'no crack' in lab:
            return rec
    return None


def _latest_pending_detection() -> dict | None:
    """Newest camera record still flagged awaitingWeight for the scale pipe/HUD.

    Do NOT revive finalized Clean rows (awaitingWeight=False) — that sticky
    "Clean recorded — waiting for weight" banner hid live SCAN forever and
    made a visible egg look like scanning had already finished.
    Late pad grams attach via FIFO (_oldest_pending_clean) without re-arming HUD.
    """
    for rec in reversed(list(detection_records)):
        if rec.get('awaitingWeight') and _detection_needs_weight(rec):
            return rec
    return None


def _arm_pipe_for_detection(rec: dict) -> None:
    """Point the scale pipe at a board row so attach uses that egg id."""
    if not isinstance(rec, dict) or not rec.get('id'):
        return
    cam_raw = str(rec.get('label') or 'Clean')
    low = cam_raw.lower()
    if 'dirty' in low or 'soil' in low or 'stain' in low:
        pipe_cam = 'Dirty'
    elif 'crack' in low and 'no crack' not in low:
        pipe_cam = 'Crack'
    else:
        pipe_cam = 'Clean'
    with _egg_pipe_lock:
        _egg_pipe['id'] = str(rec.get('id'))
        _egg_pipe['camera'] = pipe_cam
        _egg_pipe['category'] = str(rec.get('category') or 'goodEggs')
        _egg_pipe['awaiting_weight'] = True
        _egg_pipe['weighed'] = False
        # Travel already happened for orphan / FIFO rows.
        _egg_pipe['opened_at'] = time.monotonic() - 6.0


def _upgrade_board_to_reject(rid: str, *, cat: str, cam: str, confidence: float) -> bool:
    """Mutate the same Clean board/Firestore row into Crack/Dirty (no 2nd egg)."""
    if not rid or cat not in ('crackedEggs', 'dirtyEggs'):
        return False
    changed = False
    prev_cat = ''
    for rec in detection_records:
        if str(rec.get('id') or '') != rid:
            continue
        prev_cat = str(rec.get('category') or '')
        rec['label'] = cam
        rec['category'] = cat
        rec['confidence'] = round(float(confidence or SCAN_RESULT_CONF), 1)
        rec['awaitingWeight'] = False
        rec['sizeClass'] = 'N/A'
        if rec.get('weightGrams') is None:
            rec['weightGrams'] = None
        changed = True
        break
    if not changed:
        return False
    # Move live counters: was Clean → now reject.
    if prev_cat == 'goodEggs':
        metrics['goodEggs'] = max(0, int(metrics.get('goodEggs') or 0) - 1)
    elif prev_cat == 'crackedEggs' and cat != 'crackedEggs':
        metrics['crackedEggs'] = max(0, int(metrics.get('crackedEggs') or 0) - 1)
    elif prev_cat == 'dirtyEggs' and cat != 'dirtyEggs':
        metrics['dirtyEggs'] = max(0, int(metrics.get('dirtyEggs') or 0) - 1)
    if prev_cat != cat:
        metrics[cat] = int(metrics.get(cat) or 0) + 1
    metrics['lastLabel'] = 'Dirty Egg' if cat == 'dirtyEggs' else 'Crack Egg'
    metrics['lastSizeClass'] = 'N/A'
    metrics['lastWeightGrams'] = 0.0
    metrics['lastMeasurementStatus'] = 'reject'
    metrics['lastIsReject'] = True
    metrics['weightDisplay'] = 'Reject'
    metrics['status'] = f'{cam} recorded — Reject (no scale)'
    # Patch Firebase camera/sorting so cloud matches the board.
    try:
        store = get_store()
        with store._lock:
            row = store._rows.get(rid)
            if row is not None:
                row['camera_result'] = cam
                row['sorting_result'] = sorting_result_for(cat)
                row['size_class'] = 'N/A'
                row['weight'] = 0.01
                row['sync_status'] = 'pending'
                row['attempts'] = 0
                row['next_attempt_at'] = float(store.clock())
                snapshot = dict(row)
            else:
                snapshot = None
        if snapshot is not None:
            try:
                if firestore_patch_egg(snapshot):
                    store.mark_synced(rid)
            except Exception:
                pass
    except Exception as exc:
        print(f'[egg] reject upgrade sync skip: {exc}', flush=True)
    _save_live_detections_bg()
    print(
        f'[egg] upgraded {prev_cat or "?"}→{cam} id={rid[:8]}... '
        f'(cleared weight wait)',
        flush=True,
    )
    return True


def _label_from_camera(cam: str) -> str:
    low = (cam or '').lower()
    if ('dirty' in low and 'crack' in low) or 'dirty-crack' in low or 'dirty_crack' in low:
        return 'Dirty-Crack Egg'
    if 'crack' in low and 'no crack' not in low:
        return 'Crack Egg'
    if 'dirty' in low or 'soil' in low or 'stain' in low:
        return 'Dirty Egg'
    if 'clean' in low or 'good' in low or 'no crack' in low:
        return 'Clean Egg'
    if cam and 'egg' in low:
        return cam
    return f'{cam} Egg' if cam else 'Clean Egg'


def _clear_stale_weight_wait(*, why: str = 'stale') -> None:
    """Drop sticky Clean→scale wait so Live HUD can show Scanning again."""
    global _fov_egg_committed, _one_detection_lock, _fov_visit_active
    global _scan_track_id, _scan_anchor_box
    with _egg_pipe_lock:
        if not _egg_pipe.get('awaiting_weight'):
            return
        timed_id = str(_egg_pipe.get('id') or '')
        _egg_pipe['awaiting_weight'] = False
        _egg_pipe['id'] = ''
        _egg_pipe['left_fov_at'] = 0.0
        _egg_pipe['camera'] = ''
        _egg_pipe['category'] = ''
    _fov_egg_committed = False
    _one_detection_lock = False
    _fov_visit_active = False
    _scan_track_id = 0
    _scan_anchor_box = None
    if timed_id:
        _finalize_unweighed(timed_id, reason=why)
    print(f'[egg] cleared weight-wait ({why}) — SCAN HUD free', flush=True)


def _restore_pipe_from_pending() -> None:
    """Keep scale pipe aligned with camera records (pending vs weighed)."""
    now = time.monotonic()
    with _egg_pipe_lock:
        rid = str(_egg_pipe.get('id') or '')
        awaiting = bool(_egg_pipe.get('awaiting_weight'))
        opened_at = float(_egg_pipe.get('opened_at') or 0.0)
        left_fov_at = float(_egg_pipe.get('left_fov_at') or 0.0)
    if rid and awaiting:
        for rec in detection_records:
            if str(rec.get('id') or '') != rid:
                continue
            # Weight already attached OR row finalized — clear sticky HUD wait.
            if not rec.get('awaitingWeight'):
                with _egg_pipe_lock:
                    if str(_egg_pipe.get('id') or '') == rid:
                        _egg_pipe['awaiting_weight'] = False
                        _egg_pipe['weighed'] = True
                        _egg_pipe['camera'] = ''
                return
            return
        # Pipe id not found / timed out — do not keep forever.
        wait_from = left_fov_at if left_fov_at > 0 else opened_at
        if wait_from > 0 and (now - wait_from) > AWAIT_WEIGHT_TIMEOUT_SEC:
            _clear_stale_weight_wait(why=f'timeout-{AWAIT_WEIGHT_TIMEOUT_SEC:.0f}s')
            return
    # Never re-arm a pad wait while a new egg is mid-SCAN / in FOV.
    with _scan_lock:
        mid_scan = bool(_scan.get('start', 0.0) > 0.0 and not _scan.get('decided'))
    if mid_scan or _egg_in_view:
        return
    rec = _latest_pending_detection()
    if not rec:
        # No live awaitingWeight row — clear sticky pipe so SCAN is visible.
        if awaiting:
            _clear_stale_weight_wait(why='no-pending-row')
        return
    new_id = str(rec.get('id') or '')
    if not new_id:
        return
    with _egg_pipe_lock:
        if _egg_pipe.get('awaiting_weight') and _egg_pipe.get('id'):
            return
        cam = str(rec.get('label') or 'Clean')
        cat = str(rec.get('category') or 'goodEggs')
        _egg_pipe['id'] = new_id
        _egg_pipe['camera'] = cam if cam in ('Clean', 'Crack', 'Dirty') else (
            'Dirty' if 'dirty' in cam.lower() else (
                'Crack' if 'crack' in cam.lower() else 'Clean'
            )
        )
        _egg_pipe['category'] = cat
        _egg_pipe['awaiting_weight'] = True
        _egg_pipe['weighed'] = False
        # Orphan restore: egg already traveled camera→pad. Stamp left_fov so
        # AWAIT timeout can clear and the next egg SCAN is not blocked forever.
        _egg_pipe['opened_at'] = time.monotonic() - 6.0
        if float(_egg_pipe.get('left_fov_at') or 0.0) <= 0.0:
            _egg_pipe['left_fov_at'] = time.monotonic() - 1.0


def _public_metrics() -> dict:
    hardware = _hardware_online()
    # Re-arm weigh pipe from orphan pending camera rows (timeout / FOV clear).
    _restore_pipe_from_pending()
    payload = dict(metrics)
    with _raw_lock:
        raw_at = _last_raw_at
        has_raw = bool(_last_raw)
    now_m = time.monotonic()
    frame_age = (now_m - raw_at) if raw_at else 999.0
    frame_live = bool(has_raw and frame_age <= LIVE_VIEW_MAX_AGE_SEC)
    # Stay "camera online" through slow tunnel gaps if we still have a held frame
    # or a recent successful LAN :82 pull — internet speed must not offline CAM.
    lan_recent = bool(_cam_lan_ok_at and (now_m - _cam_lan_ok_at) <= 30.0)
    camera_online = bool(
        frame_live
        or (has_raw and frame_age <= LIVE_VIEW_HOLD_SEC)
        or lan_recent
    )
    payload['hardwareOnline'] = hardware
    payload['hardwareDevice'] = _esp32_device
    payload['lastHardwareIp'] = _last_hardware_ip
    payload['sensor'] = dict(_cam_sensor_info)
    payload['connected'] = camera_online
    payload['cameraConnected'] = camera_online
    payload['frameLive'] = frame_live
    payload['frameAgeMs'] = int(round(min(frame_age, 999.0) * 1000))
    metrics['connected'] = camera_online
    if camera_online and not frame_live:
        payload['status'] = 'Camera online — holding last frame (slow link)'
    elif hardware and not camera_online:
        payload['status'] = (
            f'{_esp32_device} on Wi-Fi — waiting for camera LAN frames'
        )
    elif not hardware and not camera_online:
        payload['status'] = 'Running — waiting for ESP32-CAM'
    with _egg_pipe_lock:
        awaiting = bool(_egg_pipe.get('awaiting_weight'))
        pipe_cam = str(_egg_pipe.get('camera') or '')
        pending_id = str(_egg_pipe.get('id') or '')
    scanning_now, scan_left = _scan_active()
    # Active SCAN wins the HUD. Keep showing Scanning even if FOV flickers
    # briefly — requiring egg_in_view here hid the grade when the oval blinked.
    show_scan = bool(scanning_now)
    # Do not invent a weight-wait from old board rows while Scanning / egg in FOV.
    pending_rec = None
    if not awaiting and not show_scan and not _egg_in_view:
        pending_rec = _latest_pending_detection()
        if pending_rec is not None:
            awaiting = True
            pipe_cam = str(pending_rec.get('label') or pipe_cam or 'Clean')
            pending_id = str(pending_rec.get('id') or pending_id)
    payload['awaitingWeight'] = awaiting
    payload['pendingEggId'] = pending_id
    payload['pipeCamera'] = pipe_cam
    payload['scanning'] = show_scan
    payload['scanLeft'] = float(scan_left) if show_scan else 0.0
    payload['scanTotal'] = float(SCAN_SEC)
    if show_scan:
        done = max(0.0, float(SCAN_SEC) - float(scan_left))
        payload['lastLabel'] = 'Scanning'
        payload['status'] = (
            f'Scanning quality {done:.1f}/{SCAN_SEC:.0f}s '
            f'(Clean / Crack / Dirty / Dirty-Crack)'
        )
        # Camera SCAN = quality only — no size class until the scale.
        payload['awaitingWeight'] = False
        payload['lastSizeClass'] = 'N/A'
        payload['lastWeightGrams'] = 0.0
        payload['pendingEggId'] = ''
        payload['lastIsReject'] = False
        payload['weightDisplay'] = ''
    # Keep Clean visible in Live Inspection while waiting for scale grams.
    # Crack/Dirty never wait for weight — UI must show Reject, not 0.0 g.
    # Use camera_online (hold), not frame_live — slow-link hold must still show result.
    elif awaiting and pipe_cam and camera_online:
        lab = str(payload.get('lastLabel') or '')
        low = lab.lower()
        if not lab or lab in ('N/A', 'Empty Model') or low in ('scanning', 'egg', 'detecting'):
            payload['lastLabel'] = _label_from_camera(pipe_cam)
        if float(payload.get('lastConfidence') or 0) < 1.0:
            conf = 80.0
            if pending_rec is not None:
                try:
                    conf = float(pending_rec.get('confidence') or 80.0)
                except (TypeError, ValueError):
                    conf = 80.0
            payload['lastConfidence'] = conf
        # Never treat Crack/Dirty as "waiting for weight".
        pipe_low = str(pipe_cam or '').lower()
        if (
            'dirty' in pipe_low
            or 'soil' in pipe_low
            or ('crack' in pipe_low and 'no crack' not in pipe_low)
        ):
            payload['awaitingWeight'] = False
            payload['lastIsReject'] = True
            payload['lastSizeClass'] = 'N/A'
            payload['lastWeightGrams'] = 0.0
            payload['lastMeasurementStatus'] = 'reject'
            payload['weightDisplay'] = 'Reject'
            payload['status'] = f'{pipe_cam} recorded — Reject (no scale)'
        else:
            payload['lastIsReject'] = False
            payload['weightDisplay'] = 'Pending'
            payload['status'] = f'{pipe_cam} recorded — waiting for weight'
            if str(payload.get('lastSizeClass') or 'N/A') in ('N/A', '', 'pending'):
                payload['lastSizeClass'] = 'pending'
            if float(payload.get('lastWeightGrams') or 0) < 5.0:
                payload['lastWeightGrams'] = 0.0
    else:
        # Finalize reject display from lastLabel when not awaiting.
        lab = str(payload.get('lastLabel') or '')
        low = lab.lower()
        is_rej = (
            ('dirty' in low or 'soil' in low or 'stain' in low)
            or ('crack' in low and 'no crack' not in low)
        ) and not low.startswith('scanning')
        if is_rej and not show_scan:
            payload['awaitingWeight'] = False
            payload['lastIsReject'] = True
            payload['lastSizeClass'] = 'N/A'
            payload['lastWeightGrams'] = 0.0
            payload['lastMeasurementStatus'] = 'reject'
            payload['weightDisplay'] = 'Reject'
            if 'reject' not in str(payload.get('status') or '').lower():
                payload['status'] = f'{lab} — Reject (no scale)'
        else:
            payload.setdefault('lastIsReject', False)
            if float(payload.get('lastWeightGrams') or 0) >= 5.0:
                payload['weightDisplay'] = (
                    f'{float(payload.get("lastWeightGrams") or 0):.1f} g'
                )
            elif payload.get('awaitingWeight'):
                payload['weightDisplay'] = 'Pending'
            else:
                payload.setdefault('weightDisplay', '')
    # Stamp display fields whenever Clean is still waiting (even if FOV dropped).
    if payload.get('awaitingWeight') and not payload.get('lastIsReject'):
        pipe_low = str(payload.get('pipeCamera') or '').lower()
        lab_low = str(payload.get('lastLabel') or '').lower()
        is_rej_pipe = (
            'dirty' in pipe_low or 'soil' in pipe_low or 'stain' in pipe_low
            or ('crack' in pipe_low and 'no crack' not in pipe_low)
            or 'dirty' in lab_low or ('crack' in lab_low and 'no crack' not in lab_low)
        )
        if is_rej_pipe:
            payload['awaitingWeight'] = False
            payload['lastIsReject'] = True
            payload['weightDisplay'] = 'Reject'
            payload['lastMeasurementStatus'] = 'reject'
            payload['lastWeightGrams'] = 0.0
            payload['lastSizeClass'] = 'N/A'
        else:
            payload['lastIsReject'] = False
            payload['weightDisplay'] = 'Pending'
            if float(payload.get('lastWeightGrams') or 0) < 5.0:
                payload['lastWeightGrams'] = 0.0
                if str(payload.get('lastSizeClass') or '') in ('N/A', '', 'n/a'):
                    payload['lastSizeClass'] = 'pending'
    # Embed board rows in /metrics so the UI updates instantly on one poll
    # (no second /records round-trip that can lag or get cached).
    if not camera_online and not show_scan:
        # Keep Clean weight-pending HUD even if JPEG stream drops mid-weigh.
        if payload.get('awaitingWeight') and not payload.get('lastIsReject'):
            payload['lastIsReject'] = False
            payload['weightDisplay'] = 'Pending'
            if float(payload.get('lastWeightGrams') or 0) < 5.0:
                payload['lastWeightGrams'] = 0.0
                payload['lastSizeClass'] = 'pending'
            pipe = str(payload.get('pipeCamera') or '').strip()
            lab = str(payload.get('lastLabel') or '')
            if pipe and (
                not lab
                or lab in ('N/A', 'Empty Model')
                or lab.lower().startswith('scanning')
            ):
                payload['lastLabel'] = (
                    pipe if 'egg' in pipe.lower() else f'{pipe} Egg'
                )
            if 'waiting for weight' not in str(payload.get('status') or '').lower():
                payload['status'] = (
                    f"{payload.get('lastLabel') or 'Clean'} recorded — waiting for weight"
                )
        else:
            # Truly offline (no hold frame) — clear stale HUD.
            payload['lastLabel'] = 'N/A'
            payload['lastConfidence'] = 0.0
            payload['lastIsReject'] = False
            payload['weightDisplay'] = ''
            if str(payload.get('lastMeasurementStatus') or '').lower() in (
                'reject',
                'pending',
            ):
                payload['lastMeasurementStatus'] = 'n/a'
            if float(payload.get('lastWeightGrams') or 0) < 5.0:
                payload['lastWeightGrams'] = 0.0
                payload['lastSizeClass'] = 'N/A'
            st = str(payload.get('status') or '').lower()
            if 'reject' in st or 'waiting for weight' in st:
                payload['status'] = (
                    f'{_esp32_device} on Wi-Fi — waiting for camera LAN frames'
                    if hardware
                    else 'Running — waiting for ESP32-CAM'
                )
    elif camera_online and not show_scan:
        # Holding last frame after SCAN — never blank a real Clean/Crack/Dirty.
        lab = str(payload.get('lastLabel') or '')
        low = lab.lower().strip()
        if low.startswith('scanning') or low in ('', 'n/a', 'empty model', 'egg', 'detecting'):
            pipe = str(payload.get('pipeCamera') or '').strip()
            if pipe:
                payload['lastLabel'] = (
                    pipe if 'egg' in pipe.lower() else f'{pipe} Egg'
                )
    rows = list(detection_records)
    # One row per egg id (keep latest) — never duplicate the same egg on the board.
    deduped = []
    seen_ids = set()
    for rec in reversed(rows):
        rid = str(rec.get('id') or '')
        if rid and rid in seen_ids:
            continue
        if rid:
            seen_ids.add(rid)
        deduped.append(rec)
    rows = list(reversed(deduped))
    payload['recordsCount'] = len(rows)
    payload['recentRecords'] = list(reversed(rows))[:80]
    if rows:
        payload['latestRecordId'] = str(rows[-1].get('id') or '')
    else:
        payload['latestRecordId'] = ''
    # Shared Admin / Worker / Sales ledger (eggs + trays by size).
    payload['sortedLedger'] = _sorted_ledger_from_records(rows)
    return payload


def correct_scale_grams(grams: float) -> float:
    """Pass the scale reading through. Only an impossible rail is pulled down.

    Shrinking 120–400 g used to turn one bad sample into a fake egg weight.
    """
    if grams > 400.0:
        grams = grams * (400.0 / 1010.0)
    return round(max(0.0, grams), 1)


def classify_size(grams: float) -> str:
    """Standard 6-class egg weight bands (same as firmware sizeClassOf & Flutter):

    pewee < 50 | small [50, 55) | medium [55, 60) |
    large [60, 65) | extraLarge [65, 70) | jumbo >= 70
    """
    if grams < 50.0:
        return 'pewee'
    if grams < 55.0:
        return 'small'
    if grams < 60.0:
        return 'medium'
    if grams < 65.0:
        return 'large'
    if grams < 70.0:
        return 'extraLarge'
    return 'jumbo'


_SELLABLE_SIZES = ('Pewee', 'Small', 'Medium', 'Large', 'Extra Large', 'Jumbo')
_EGGS_PER_TRAY = 30


def _canonical_size_label(raw: str) -> str | None:
    """Map sizeClass strings to the six system sizes.

    System sizes: Pewee | Small | Medium | Large | Extra Large | Jumbo.
    """
    s = (raw or '').strip().lower().replace(' ', '').replace('_', '').replace('-', '')
    if s in ('pewee', 'peewee', 'pw'):
        return 'Pewee'
    if s in ('small', 's', 'sm'):
        return 'Small'
    if s in ('medium', 'med', 'm', 'md'):
        return 'Medium'
    if s in ('large', 'l', 'lg'):
        return 'Large'
    if s in ('extralarge', 'xl', 'xlarge'):
        return 'Extra Large'
    if s in ('jumbo', 'j', 'jmb'):
        return 'Jumbo'
    return None


def _sorted_ledger_from_records(rows: list | None = None) -> dict:
    """Authoritative day ledger: quality totals + sized Good eggs/trays.

    Admin / Worker / Sales all consume this via /metrics so counts stay aligned.
    Size buckets only include weighed Good eggs (≥5 g). Unsized Clean eggs are
    counted separately until the load cell attaches.
    """
    today = time.strftime('%Y-%m-%d')
    src = list(rows if rows is not None else detection_records)
    good = cracked = dirty = unsized_good = 0
    by_size = {name: 0 for name in _SELLABLE_SIZES}
    for rec in src:
        if not isinstance(rec, dict):
            continue
        ts = str(rec.get('timestamp') or '')
        # Prefer records that already carry today's date prefix.
        if len(ts) >= 10 and ts[4] == '-' and ts[7] == '-':
            if ts[:10] != today:
                continue
        lab = str(rec.get('label') or '').lower()
        cat = str(rec.get('category') or '').lower()
        is_crack = cat == 'crackedeggs' or (
            'crack' in lab and 'no crack' not in lab
        )
        is_dirty = (not is_crack) and (
            cat == 'dirtyeggs'
            or 'dirty' in lab
            or 'soil' in lab
            or 'stain' in lab
        )
        if is_crack:
            cracked += 1
            continue
        if is_dirty:
            dirty += 1
            continue
        # Treat remaining counted eggs as Good/Clean.
        good += 1
        try:
            grams = float(rec.get('weightGrams') or 0.0)
        except (TypeError, ValueError):
            grams = 0.0
        awaiting = bool(rec.get('awaitingWeight'))
        size_raw = str(rec.get('sizeClass') or '')
        if awaiting or size_raw.lower() in ('pending', 'n/a', 'unsized', ''):
            if grams < 5.0:
                unsized_good += 1
                continue
        if grams < 5.0:
            unsized_good += 1
            continue
        label = _canonical_size_label(size_raw) or _canonical_size_label(
            classify_size(grams)
        )
        if label:
            by_size[label] = int(by_size.get(label) or 0) + 1
        else:
            unsized_good += 1
    trays = {name: int(by_size[name]) // _EGGS_PER_TRAY for name in _SELLABLE_SIZES}
    return {
        'date': today,
        'eggsPerTray': _EGGS_PER_TRAY,
        'goodEggs': good,
        'crackedEggs': cracked,
        'dirtyEggs': dirty,
        'totalEggs': good + cracked + dirty,
        'unsizedGoodEggs': unsized_good,
        'sizedGoodEggs': sum(by_size.values()),
        'eggsBySize': by_size,
        'traysBySize': trays,
        'traysTotal': sum(trays.values()),
    }


def _simulate_weight() -> float:
    """
    Produce a realistic random egg weight when no physical scale is connected.
    Weights are sampled from a normal distribution centred on 54 g (Large)
    with a std-dev of 10 g, clamped to the plausible 30–85 g range.
    """
    return round(max(30.0, min(85.0, random.gauss(54.0, 10.0))), 1)


def _consume_pending_weight() -> float | None:
    """Take pending scale grams only when actually counting an egg."""
    global _pending_weight
    with _weight_lock:
        if _pending_weight is None:
            return None
        w = _pending_weight
        _pending_weight = None
        return w


def _peek_pending_weight() -> float | None:
    with _weight_lock:
        return _pending_weight


def _egg_on_scale(max_age: float = 1.2) -> bool:
    """True only when the load cell just reported a real egg. Camera alone is not enough."""
    try:
        grams = float(metrics.get('lastWeightGrams') or 0)
    except (TypeError, ValueError):
        grams = 0.0
    if grams < 15.0:
        return False
    if _last_live_weight_at <= 0:
        return False
    return (time.monotonic() - _last_live_weight_at) <= max_age


def load_labels(path: Path):
    if not path.exists():
        raise FileNotFoundError(f'Labels file not found: {path}')
    with path.open('r', encoding='utf-8') as f:
        # Strip leading index numbers if present, e.g. "0 Empty Model" → "Empty Model"
        result = []
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                result.append(parts[1])
            else:
                result.append(line)
        return result


# Ultralytics YOLO .pt for Crack/Dirty; TFLite interpreters unused.
_crack_it = None
_dirty_it = None
_dirty_sess = None
_crack_in = None
_crack_out = None
_dirty_in = None
_dirty_out = None
_dirty_in_name = 'images'
_dirty_backend = 'ultralytics-pt'
_clean_yolo = None  # ultralytics.YOLO cleanegg.pt (legacy)
_crack_yolo = None  # ultralytics.YOLO exp-2 (legacy)
_dirty_yolo = None  # ultralytics.YOLO exp (legacy)
_quality_yolo = None  # ultralytics.YOLO egg_quality.pt (combined 3-class)
_yolo_lock = threading.Lock()
_tflite_lock = threading.Lock()
signature = None
input_name = 'images'
input_shape = (224, 224, 3)  # Teachable Machine Empty (Clean score from cleanegg.pt)


def _resolve_pt(primary: Path, alt: Path) -> Path:
    if primary.is_file():
        return primary
    if alt.is_file():
        return alt
    raise FileNotFoundError(f'Model missing: {primary.name} / {alt.name}')


def load_model():
    """Load Empty SavedModel + quality engine (TFLite relay preferred)."""
    global _crack_it, _dirty_it, _dirty_sess, _crack_in, _crack_out
    global _dirty_in, _dirty_out, _dirty_in_name, _dirty_backend
    global _clean_yolo, _crack_yolo, _dirty_yolo, _quality_yolo
    global signature, input_name, input_shape
    import tensorflow as tf  # lazy

    _crack_it = _crack_in = _crack_out = None
    _dirty_it = _dirty_in = _dirty_out = None
    _dirty_sess = None
    _dirty_in_name = None
    _dirty_backend = 'tflite-relay' if (
        QUALITY_RELAY and QUALITY_ENGINE in ('tflite_relay', 'relay', 'tflite')
    ) else 'ultralytics-pt'
    _quality_yolo = None
    _clean_yolo = _crack_yolo = _dirty_yolo = None

    use_relay = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    if use_relay:
        print(
            f'[model] LIVE quality via local relay {QUALITY_RELAY_URL}  '
            f'tflite={TFLITE_QUALITY.name} exists={TFLITE_QUALITY.is_file()}  '
            f'(Clean/Crack/Dirty) — Ultralytics .pt NOT loaded',
            flush=True,
        )
        # Probe relay; do not block boot if it is still warming.
        try:
            r = _relay_http().get(f'{QUALITY_RELAY_URL}/health', timeout=2.0)
            _sync_relay_thresholds(r.json() if r.ok else {})
            print(f'[model] relay /health HTTP {r.status_code}', flush=True)
        except Exception as exc:
            print(f'[model] relay not reachable yet: {exc}', flush=True)
    else:
        from ultralytics import YOLO  # lazy
    combined = None
    for cand in (COMBINED_PT, COMBINED_PT_ALT):
        if cand.is_file():
            combined = cand
            break
    if combined is not None:
        _quality_yolo = YOLO(str(combined))
        print(
            f'[model] LIVE COMBINED={combined.name} {getattr(_quality_yolo, "names", {})}  '
            f'imgsz={YOLO_IMG_SIZE}  (Clean/Crack/Dirty in ONE model)',
            flush=True,
        )
        try:
            warm = np.full(
                (max(64, YOLO_IMG_SIZE // 2), max(64, YOLO_IMG_SIZE // 2), 3),
                200, np.uint8,
            )
            _combined_quality_scores(warm, None)
            print('[model] YOLO warm-up done (combined)', flush=True)
        except Exception as exc:
            print(f'[model] YOLO warm-up skip: {exc}', flush=True)
    else:
        clean_path = _resolve_pt(CLEAN_PT, CLEAN_PT_ALT)
        crack_path = _resolve_pt(CRACK_PT, CRACK_PT_ALT)
        dirty_path = _resolve_pt(DIRTY_PT, DIRTY_PT_ALT)
        _clean_yolo = YOLO(str(clean_path))
        _crack_yolo = YOLO(str(crack_path))
        _dirty_yolo = YOLO(str(dirty_path))
        print(
            f'[model] LIVE Clean={clean_path.name} {getattr(_clean_yolo, "names", {})}  '
            f'Crack={crack_path.name} {getattr(_crack_yolo, "names", {})}  '
            f'Dirty={dirty_path.name} {getattr(_dirty_yolo, "names", {})}  '
            f'imgsz={YOLO_IMG_SIZE} clean_imgsz={CLEAN_YOLO_IMG_SIZE}',
            flush=True,
        )
        try:
            warm = np.full(
                (max(64, YOLO_IMG_SIZE // 2), max(64, YOLO_IMG_SIZE // 2), 3),
                200, np.uint8,
            )
            _ultralytics_max_score(_clean_yolo, warm, None, kind='clean')
            _ultralytics_max_score(_crack_yolo, warm, None, kind='crack')
            _ultralytics_max_score(_dirty_yolo, warm, None, kind='dirty')
            print('[model] YOLO warm-up done', flush=True)
        except Exception as exc:
            print(f'[model] YOLO warm-up skip: {exc}', flush=True)
    if YOLO_CLOUD and ULTRALYTICS_API_KEY:
        print(
            f'[model] cloud fallback ON crack={CRACK_CLOUD_URL} dirty={DIRTY_CLOUD_URL}',
            flush=True,
        )

    if not SAVEDMODEL_DIR.is_dir():
        raise FileNotFoundError(
            f'Empty SavedModel missing: {SAVEDMODEL_DIR}'
        )
    model = tf.saved_model.load(str(SAVEDMODEL_DIR))
    signatures = getattr(model, 'signatures', None)
    if signatures is None or 'serving_default' not in signatures:
        raise RuntimeError('SavedModel missing serving_default signature')
    signature = signatures['serving_default']
    input_signature = signature.structured_input_signature[1]
    if not input_signature:
        raise RuntimeError('SavedModel serving_default has no inputs')
    input_name, input_spec = next(iter(input_signature.items()))
    input_shape = tuple(input_spec.shape[1:])
    if len(input_shape) != 3:
        raise RuntimeError(f'Unsupported SavedModel input shape: {input_shape}')
    print(
        f'[model] Empty SavedModel ready shape={input_shape} (Clean=cleanegg.pt)',
        flush=True,
    )


def _letterbox_bgr(frame, size: int = YOLO_IMG_SIZE):
    h, w = frame.shape[:2]
    r = min(size / float(h), size / float(w))
    nh, nw = max(1, int(round(h * r))), max(1, int(round(w * r)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    top = (size - nh) // 2
    left = (size - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized
    return canvas, r, left, top


def _prep_soft_frame(frame_bgr):
    """Mild upsample for tiny frames only — no unsharp (that looked cartoon)."""
    if frame_bgr is None or getattr(frame_bgr, 'size', 0) == 0:
        return frame_bgr
    h, w = frame_bgr.shape[:2]
    if max(h, w) < 300:
        scale = 320.0 / float(max(h, w))
        return cv2.resize(
            frame_bgr,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_LINEAR,
        )
    return frame_bgr


def _yolo_nchw(frame_bgr, focus=None):
    source = frame_bgr
    if focus is not None and frame_bgr is not None and getattr(frame_bgr, 'size', 0):
        h, w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = [int(round(v)) for v in focus]
        bw = max(8, x2 - x1)
        bh = max(8, y2 - y1)
        pad_x = int(bw * 0.12)
        pad_y = int(bh * 0.12)
        x1 = max(0, min(w - 2, x1 - pad_x))
        y1 = max(0, min(h - 2, y1 - pad_y))
        x2 = max(x1 + 2, min(w, x2 + pad_x))
        y2 = max(y1 + 2, min(h, y2 + pad_y))
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.size > 0:
            source = crop
    source = _prep_soft_frame(source)
    canvas, _, _, _ = _letterbox_bgr(source, YOLO_IMG_SIZE)
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    # NCHW for Ultralytics TFLite export.
    return np.expand_dims(np.transpose(rgb, (2, 0, 1)), axis=0)


def _yolo_max_score(interpreter, in_detail, out_detail, nchw: np.ndarray) -> float:
    """Return best objectness/class score 0..100 from YOLO TFLite [1,5,N] output."""
    interpreter.set_tensor(in_detail['index'], nchw)
    interpreter.invoke()
    out = interpreter.get_tensor(out_detail['index'])
    return _yolo_score_from_array(np.squeeze(out))


def _yolo_score_from_array(arr: np.ndarray) -> float:
    if arr is None or getattr(arr, 'ndim', 0) != 2:
        return 0.0
    # YOLO26 end2end: (N, 6) = x1,y1,x2,y2,conf,cls
    if arr.shape[1] in (5, 6) and arr.shape[0] >= arr.shape[1]:
        scores = arr[:, 4]
    # Classic Ultralytics TFLite: (5, N) or (4+nc, N)
    elif arr.shape[0] in (5, 6) or arr.shape[0] < arr.shape[1]:
        scores = arr[4:].max(axis=0)
    else:
        scores = arr[:, 4:].max(axis=1) if arr.shape[1] >= 5 else arr.max(axis=1)
    if scores.size == 0:
        return 0.0
    best = float(np.max(scores))
    # Some exports are already 0..1; rare exports use logits — clamp.
    if best > 1.5:
        best = 1.0 / (1.0 + np.exp(-min(best, 20.0)))
    return max(0.0, min(100.0, best * 100.0))


def preprocess_frame(frame):
    """Teachable Machine NHWC crop for Empty/Clean SavedModel."""
    h, w = frame.shape[:2]
    ch, cw = max(int(h * 0.84), 32), max(int(w * 0.84), 32)
    y0 = max((h - ch) // 2, 0)
    x0 = max((w - cw) // 2, 0)
    crop = frame[y0:y0 + ch, x0:x0 + cw]
    resized = cv2.resize(crop, (input_shape[1], input_shape[0]))
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    arr = rgb.astype(np.float32) / 255.0
    return np.expand_dims(arr, axis=0)


def _tensor_from_bgr(bgr):
    resized = cv2.resize(bgr, (input_shape[1], input_shape[0]))
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    arr = rgb.astype(np.float32) / 255.0
    return np.expand_dims(arr, axis=0)


def _tm_four_scores(frame, focus=None) -> tuple[float, float, float, float]:
    """Teachable Machine 4-way: Empty / Clean / Crack / Dirty (0..100 each)."""
    if signature is None:
        if focus is not None:
            return 10.0, 70.0, 0.0, 0.0
        return 80.0, 20.0, 0.0, 0.0
    source = frame
    if focus is not None and frame is not None and getattr(frame, 'size', 0):
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(round(v)) for v in focus]
        bw = max(8, x2 - x1)
        bh = max(8, y2 - y1)
        pad_x = int(bw * 0.12)
        pad_y = int(bh * 0.12)
        x1 = max(0, min(w - 2, x1 - pad_x))
        y1 = max(0, min(h - 2, y1 - pad_y))
        x2 = max(x1 + 2, min(w, x2 + pad_x))
        y2 = max(y1 + 2, min(h, y2 + pad_y))
        crop = frame[y1:y2, x1:x2]
        if crop.size > 0:
            source = crop
    input_data = _tensor_from_bgr(_prep_soft_frame(source))
    import tensorflow as tf
    outputs = signature(**{input_name: tf.constant(input_data)})
    predictions = next(iter(outputs.values())).numpy()
    if predictions.ndim == 2 and predictions.shape[0] == 1:
        predictions = predictions[0]
    preds = [float(predictions[i]) * 100.0 if len(predictions) > i else 0.0 for i in range(4)]
    return preds[0], preds[1], preds[2], preds[3]


def _empty_clean_from_savedmodel(frame, focus=None) -> tuple[float, float]:
    """Return (empty_pct, clean_pct); recovers Clean when TM false-Dirty on soft JPEG."""
    empty, clean, tm_crack, tm_dirty = _tm_four_scores(frame, focus)
    # Soft tunnel JPEG often collapses TM to ~100% Dirty with Clean=0.
    # If Empty/Clean mass is gone but TM Dirty/Crack ate it, restore Clean prior
    # from leftover Empty+Clean — or treat as Clean when defect TM is alone.
    mass01 = empty + clean
    if mass01 < 8.0 and (tm_dirty + tm_crack) >= 85.0:
        # Do not invent Clean on a locked egg here — caller uses YOLO to decide.
        # Just keep tiny Empty so logs show TM collapsed.
        empty = max(empty, 1.0)
    return empty, clean


_yolo_flip = 0

# TF runs in a child process so SavedModel/YOLO never hold the live GIL.
_tf_in_q = None
_tf_out_q = None
_tf_proc = None
_tf_req_id = 0
_tf_lock = threading.Lock()
_tf_last = ('Empty Model', 0.0, {})
_tf_last_at = 0.0  # monotonic — ignore scores older than current SCAN start
_tf_ready = False
_tf_ready_thread = None
_relay_ready_cache = False
_relay_ready_at = 0.0  # monotonic — refresh every few seconds


def _quality_models_ready() -> bool:
    """True when classify can run: TFLite relay and/or TF sidecar."""
    global _relay_ready_cache, _relay_ready_at
    if _tf_ready:
        return True
    use_relay = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    if not use_relay:
        return False
    now = time.monotonic()
    if (now - _relay_ready_at) < 5.0:
        return bool(_relay_ready_cache)
    _relay_ready_at = now
    try:
        r = _relay_http().get(f'{QUALITY_RELAY_URL}/health', timeout=1.5)
        data = r.json() if r.ok else {}
        _sync_relay_thresholds(data)
        _relay_ready_cache = bool(r.ok and data.get('ready', data.get('ok')))
    except Exception:
        _relay_ready_cache = False
    return bool(_relay_ready_cache)


def _set_tf_last(label: str, conf: float, scores: dict | None) -> None:
    """Publish newest hybrid scores with a freshness stamp."""
    global _tf_last, _tf_last_at
    _tf_last = (str(label or 'Empty Model'), float(conf or 0.0), dict(scores or {}))
    _tf_last_at = time.monotonic()


def _clear_tf_last(*, why: str = '') -> None:
    """Drop prior-egg Dirty/Clean/Crack so the next SCAN cannot inherit peaks."""
    global _tf_last, _tf_last_at
    _tf_last = ('Empty Model', 0.0, {})
    _tf_last_at = 0.0
    if why:
        print(f'[scan] cleared stale model scores ({why})', flush=True)


def _focus_crop(frame_bgr, focus=None, pad_frac: float = 0.14):
    """Crop egg ROI for YOLO; full frame if no focus."""
    if frame_bgr is None or getattr(frame_bgr, 'size', 0) == 0:
        return None
    if focus is None:
        return frame_bgr
    h, w = frame_bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in focus]
    bw = max(8, x2 - x1)
    bh = max(8, y2 - y1)
    pad_x = int(bw * pad_frac)
    pad_y = int(bh * pad_frac)
    x1 = max(0, min(w - 2, x1 - pad_x))
    y1 = max(0, min(h - 2, y1 - pad_y))
    x2 = max(x1 + 2, min(w, x2 + pad_x))
    y2 = max(y1 + 2, min(h, y2 + pad_y))
    crop = frame_bgr[y1:y2, x1:x2]
    return crop if crop is not None and getattr(crop, 'size', 0) else frame_bgr


def _combined_quality_scores(frame_bgr, focus=None) -> tuple[float, float, float]:
    """One model → (clean, crack, dirty) scores 0..100.

    Winner class is simply the highest score — Clean/Crack/Dirty.
    """
    if _quality_yolo is None or frame_bgr is None or getattr(frame_bgr, 'size', 0) == 0:
        return 0.0, 0.0, 0.0
    source = _focus_crop(frame_bgr, focus, pad_frac=0.18)
    if source is None:
        return 0.0, 0.0, 0.0
    source = _prep_soft_frame(source)
    conf_floor = max(0.08, YOLO_CONF_MIN - 0.14)
    try:
        results = _quality_yolo.predict(
            source=source,
            conf=conf_floor,
            imgsz=max(320, YOLO_IMG_SIZE),
            max_det=YOLO_MAX_DET,
            verbose=False,
        )
    except Exception as exc:
        print(f'[yolo] combined predict fail: {exc}', flush=True)
        return 0.0, 0.0, 0.0
    clean = crack = dirty = 0.0
    names = getattr(_quality_yolo, 'names', {}) or {}
    for r in results or []:
        boxes = getattr(r, 'boxes', None)
        if boxes is None or len(boxes) == 0:
            continue
        confs = boxes.conf
        clss = boxes.cls
        if confs is None:
            continue
        for i in range(len(confs)):
            conf = float(confs[i].item()) * 100.0
            cls_i = int(clss[i].item()) if clss is not None else -1
            name = str(names.get(cls_i, '') or '').lower()
            if 'clean' in name:
                clean = max(clean, conf)
            elif 'crack' in name:
                crack = max(crack, conf)
            elif 'dirty' in name or 'soil' in name or 'stain' in name:
                dirty = max(dirty, conf)
            else:
                # Fallback by class index: 0 clean, 1 crack, 2 dirty
                if cls_i == 0:
                    clean = max(clean, conf)
                elif cls_i == 1:
                    crack = max(crack, conf)
                elif cls_i == 2:
                    dirty = max(dirty, conf)
    return clean, crack, dirty


def _relay_quality_infer(frame_bgr) -> dict:
    """POST JPEG to local egg_quality_relay; returns scores, polygons and its verdict."""
    global _relay_last_dets, _relay_last_predictions, _relay_last_at
    global _relay_last_verdict, _relay_fail_n, _relay_last_error
    global _relay_ready_cache, _relay_ready_at
    if frame_bgr is None or getattr(frame_bgr, 'size', 0) == 0:
        return {}
    ok, buf = cv2.imencode(
        '.jpg', frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85],
    )
    if not ok:
        return {}
    try:
        r = _relay_http().post(
            f'{QUALITY_RELAY_URL}/classify',
            data=buf.tobytes(),
            headers={'Content-Type': 'image/jpeg'},
            timeout=3.5,
        )
        if r.status_code != 200:
            raise RuntimeError(f'HTTP {r.status_code}: {(r.text or "")[:120]}')
        data = r.json() if r.content else {}
    except Exception as exc:
        _relay_fail_n += 1
        _relay_last_error = str(exc)[:200]
        # A dead relay must not stay "ready" for another 5s health-cache window.
        _relay_ready_cache = False
        _relay_ready_at = 0.0
        with _relay_det_lock:
            _relay_last_verdict = None
        if _relay_fail_n == 1 or _relay_fail_n % 20 == 0:
            print(
                f'[relay] classify fail #{_relay_fail_n}: {_relay_last_error}',
                flush=True,
            )
        return {}
    if _relay_fail_n:
        print(f'[relay] recovered after {_relay_fail_n} failure(s)', flush=True)
    _relay_fail_n = 0
    _relay_last_error = ''
    if not isinstance(data, dict):
        return {}
    _sync_relay_thresholds(data)
    dets = list(data.get('detections') or [])
    preds = list(data.get('predictions') or [])
    label = str(data.get('label') or '').strip().lower()
    verdict = {
        'label': label if label in ('clean', 'crack', 'dirty', 'dirty-crack') else '',
        'surface': str(data.get('surface') or '').strip().lower(),
        'hasCrack': bool(data.get('hasCrack')),
        'confidence': float(data.get('confidence') or 0.0),
        'at': time.monotonic(),
    }
    with _relay_det_lock:
        _relay_last_dets = dets
        _relay_last_predictions = preds
        _relay_last_at = float(verdict['at'])
        _relay_last_verdict = verdict
    return data


def _relay_quality_scores(frame_bgr, focus=None) -> tuple[float, float, float, float]:
    """TFLite relay → (clean, crack, dirty, dirty_crack) 0..100.

    Always classify the full frame so detection boxes/polygons match Live
    Camera coordinates (crop-space polys caused the oversized circle).
    """
    del focus  # kept for call-site compatibility
    data = _relay_quality_infer(frame_bgr)
    scores = data.get('scores') if isinstance(data, dict) else None
    if not isinstance(scores, dict):
        return 0.0, 0.0, 0.0, 0.0
    return (
        float(scores.get('clean') or 0.0),
        float(scores.get('crack') or 0.0),
        float(scores.get('dirty') or 0.0),
        float(scores.get('dirty-crack') or 0.0),
    )


def _copy_relay_predictions() -> list:
    """Thread-safe copy of latest Roboflow-style predictions[]."""
    with _relay_det_lock:
        return list(_relay_last_predictions or [])


def _ultralytics_max_score(model, frame_bgr, focus=None, *, kind: str = 'crack') -> float:
    """Best detection confidence 0..100 from local Ultralytics .pt."""
    if model is None or frame_bgr is None or getattr(frame_bgr, 'size', 0) == 0:
        return 0.0
    # Clean needs a wider ROI — tight crop + 320 made cleanegg.pt score 0.
    pad = 0.22 if kind == 'clean' else 0.14
    source = _focus_crop(frame_bgr, focus, pad_frac=pad)
    if source is None:
        return 0.0
    source = _prep_soft_frame(source)
    # Dirty/Clean under tunnel JPEG are softer than crack boxes.
    if kind == 'crack':
        conf_floor = max(0.10, YOLO_CONF_MIN - 0.12)
        imgsz = YOLO_IMG_SIZE
    elif kind == 'clean':
        conf_floor = max(0.08, YOLO_CONF_MIN - 0.16)
        imgsz = max(YOLO_IMG_SIZE, CLEAN_YOLO_IMG_SIZE)
    else:
        conf_floor = max(0.10, YOLO_CONF_MIN - 0.14)
        imgsz = YOLO_IMG_SIZE
    try:
        # No global lock — clean+crack+dirty run in parallel threads.
        results = model.predict(
            source=source,
            conf=conf_floor,
            imgsz=imgsz,
            max_det=YOLO_MAX_DET,
            verbose=False,
        )
    except Exception as exc:
        print(f'[yolo] {kind} predict fail: {exc}', flush=True)
        return 0.0
    best = 0.0
    names = getattr(model, 'names', {}) or {}
    for r in results or []:
        boxes = getattr(r, 'boxes', None)
        if boxes is None or len(boxes) == 0:
            continue
        confs = boxes.conf
        clss = boxes.cls
        if confs is None:
            continue
        for i in range(len(confs)):
            conf = float(confs[i].item()) * 100.0
            cls_i = int(clss[i].item()) if clss is not None else -1
            name = str(names.get(cls_i, '') or '').lower()
            if kind == 'clean':
                # cleanegg.pt class is "clean egg"
                if 'crack' in name or 'dirty' in name:
                    continue
                if 'clean' not in name and 'egg' not in name:
                    continue
            elif kind == 'crack':
                if 'dirty' in name or 'clean' in name:
                    continue
                # Boost white-shell crack class — that was the miss case.
                if 'white' in name:
                    conf = min(100.0, conf + 8.0)
            elif kind == 'dirty':
                if ('crack' in name or 'clean' in name) and 'dirty' not in name:
                    continue
            if conf > best:
                best = conf
    return best


def _cloud_max_score(url: str, frame_bgr, focus=None, *, kind: str = 'crack') -> float:
    """Optional Ultralytics dedicated-endpoint score (needs ULTRALYTICS_API_KEY)."""
    if not YOLO_CLOUD or not ULTRALYTICS_API_KEY or not url:
        return 0.0
    source = _focus_crop(frame_bgr, focus)
    if source is None:
        return 0.0
    ok, buf = cv2.imencode('.jpg', source, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return 0.0
    try:
        import requests
        conf_floor = max(0.12, YOLO_CONF_MIN - (0.12 if kind == 'crack' else 0.05))
        resp = requests.post(
            url,
            headers={'Authorization': f'Bearer {ULTRALYTICS_API_KEY}'},
            files={'file': ('egg.jpg', buf.tobytes(), 'image/jpeg')},
            data={'conf': str(conf_floor), 'iou': '0.5', 'imgsz': str(YOLO_IMG_SIZE)},
            timeout=4.0,
        )
        if resp.status_code != 200:
            return 0.0
        payload = resp.json() or {}
        best = 0.0
        for img in payload.get('images') or []:
            for det in img.get('results') or []:
                name = str(det.get('name') or '').lower()
                conf = float(det.get('confidence') or 0.0) * 100.0
                if kind == 'crack' and 'dirty' in name:
                    continue
                if kind == 'dirty' and 'crack' in name and 'dirty' not in name:
                    continue
                if kind == 'crack' and 'white' in name:
                    conf = min(100.0, conf + 6.0)
                if conf > best:
                    best = conf
        return best
    except Exception as exc:
        print(f'[yolo-cloud] {kind} fail: {exc}', flush=True)
        return 0.0


def _defect_yolo_scores(frame, focus=None) -> tuple[float, float]:
    """Crack + Dirty scores from local .pt (parallel; cloud optional)."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_c = pool.submit(_ultralytics_max_score, _crack_yolo, frame, focus, kind='crack')
        fut_d = pool.submit(_ultralytics_max_score, _dirty_yolo, frame, focus, kind='dirty')
        crack = float(fut_c.result() or 0.0)
        dirty = float(fut_d.result() or 0.0)
    if YOLO_CLOUD and ULTRALYTICS_API_KEY:
        crack = max(crack, _cloud_max_score(CRACK_CLOUD_URL, frame, focus, kind='crack'))
        dirty = max(dirty, _cloud_max_score(DIRTY_CLOUD_URL, frame, focus, kind='dirty'))
    return crack, dirty


def _cv_defect_scores(frame, box) -> tuple[float, float, str]:
    """Crack/Dirty support scores from shell CV. Never invent a winning peak alone."""
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return 0.0, 0.0, ''
    shell = _shell_quality(frame, box)
    if shell == 'crack':
        # Soft support only — YOLO / SCAN must corroborate.
        return 58.0, 22.0, shell
    if shell == 'dirty':
        return 22.0, 58.0, shell
    if shell == 'clean':
        return 12.0, 12.0, shell
    if shell == 'glare':
        # Wash: never invent Dirty; only strong dent/line can tip Crack.
        try:
            dented, depth, area = _crack_dent(frame, box)
            if dented and depth >= 32.0 and area >= 36.0:
                return min(72.0, 54.0 + depth * 0.25), 20.0, 'crack'
            lined, con, length = _crack_lines(frame, box)
            if lined and length >= max(18.0, CRACK_MIN_LEN_FRAC * 90.0) and con >= CRACK_MIN_CONTRAST:
                return min(70.0, 50.0 + con * 0.20), 20.0, 'crack'
        except Exception:
            pass
        return 28.0, 20.0, shell
    # Unknown shell — require a clear dent/line, still soft support.
    try:
        dented, depth, area = _crack_dent(frame, box)
        if dented and depth >= 32.0 and area >= 36.0:
            return min(72.0, 52.0 + depth * 0.30), 20.0, 'crack'
        lined, con, length = _crack_lines(frame, box)
        if lined and length >= 20.0 and con >= CRACK_MIN_CONTRAST:
            return min(68.0, 48.0 + con * 0.25), 20.0, 'crack'
    except Exception:
        pass
    return 22.0, 22.0, shell


def _balanced_eff_scores(
    clean: float, crack: float, dirty: float, shell: str,
) -> tuple[float, float, float]:
    """Gate known false-fires — shell CV hints, never invents Crack alone."""
    c = float(clean or 0.0)
    k = float(crack or 0.0)
    d = float(dirty or 0.0)
    sh = (shell or '').lower()

    # Shell dirty is a HINT only — never invent a fake Dirty peak of 68.
    # That used to steal Crack eggs before YOLO finished (~3s).
    if sh == 'dirty':
        if d >= 58.0:
            d_eff = d
        elif d >= 40.0:
            d_eff = min(max(d, 48.0), 60.0)
        else:
            d_eff = min(d, 42.0)
    else:
        d_eff = min(d, 40.0) if d < 90.0 else d * 0.55

    # Shell crack = structural proof — beat Dirty YOLO crush false-fires.
    if sh == 'crack':
        k_eff = max(k, d_eff + 8.0, 68.0)
        d_eff = min(d_eff, k_eff - 8.0)
    elif sh == 'dirty':
        # Rim cracks often mis-vote dirty — keep Crack alive when YOLO is hot.
        if k >= 70.0:
            k_eff = k
            # Hot crack beats soft dirty shell smear.
            if k >= d_eff + 6.0:
                d_eff = min(d_eff, max(40.0, k - 12.0))
        elif k >= 40.0:
            k_eff = k
        else:
            k_eff = min(k, max(0.0, d_eff - 4.0))
    elif sh == 'clean':
        k_eff = min(k, 36.0) if k < 75.0 else k
    else:
        k_eff = k

    # cleanegg.pt fires hard on cracked/dirty eggs — suppress only with proof.
    if sh == 'crack':
        c_eff = min(c, 32.0)
    elif sh == 'dirty' and d_eff >= 50.0:
        c_eff = min(c, 32.0)
    else:
        c_eff = c
    return c_eff, k_eff, d_eff


def _two_line_quality(
    clean_eff: float,
    crack_eff: float,
    dirty_eff: float,
    shell: str = '',
) -> tuple[str, str, bool, float]:
    """Two independent conditions (matches Roboflow train labels).

    Line 1 — surface: Clean OR Dirty (whole-egg envelope).
    Line 2 — structure: crack OR not (localized crack spot only).

    Returns (gate_label, surface_label, has_crack, confidence).
    gate_label is Crack when line-2 fires, else Clean/Dirty from line-1.
    """
    c = float(clean_eff or 0.0)
    k = float(crack_eff or 0.0)
    d = float(dirty_eff or 0.0)
    sh = (shell or '').lower()
    if sh == 'dirty':
        d += 3.0
    elif sh == 'clean':
        c += 3.0
    elif sh == 'crack':
        k += 3.0

    # Line 1: clean vs dirty only (crack never owns the whole-egg class).
    if d >= c:
        surface = 'Dirty'
        surface_score = d
    else:
        surface = 'Clean'
        surface_score = c

    bar = max(52.0, min(CRACK_SCORE_MIN, DIRTY_SCORE_MIN) - 12.0)
    # Line 2: Crack must CLEARLY beat Clean/Dirty surface.
    # Old rule (crack within 8 of surface) made clean eggs print as Crack.
    crack_need = max(bar, surface_score + float(DEFECT_MARGIN))
    if sh == 'crack':
        has_crack = k >= max(52.0, surface_score + 6.0)
    else:
        has_crack = k >= crack_need

    if has_crack:
        return 'Crack', surface, True, max(k, surface_score)
    if surface_score < bar:
        return '', surface, False, surface_score
    return surface, surface, False, surface_score


def _balanced_pick(
    clean_eff: float,
    crack_eff: float,
    dirty_eff: float,
    shell: str = '',
) -> tuple[str, float]:
    """Two-line pick: Clean/Dirty surface, then Crack-or-not. Unclear → ('', 0)."""
    grade, _surface, _has_crack, conf = _two_line_quality(
        clean_eff, crack_eff, dirty_eff, shell,
    )
    return grade, float(conf or 0.0)


def _local_classify(frame, focus=None):
    """Empty SavedModel + Clean / Crack / Dirty .pt — balanced, equal proof bars.

    Shell CV supports mid scores only. Mid band abstains so SCAN ballot decides.
    """
    t0 = time.perf_counter()
    crack = 0.0
    dirty = 0.0
    clean_yolo = 0.0
    bloom = False
    bloom_frac = 0.0
    try:
        if focus is not None and frame is not None:
            h, w = frame.shape[:2]
            x1, y1, x2, y2 = [int(round(v)) for v in focus]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 > x1 + 8 and y2 > y1 + 8:
                g = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
                bloom_frac = float((g >= 228).mean())
                bloom = bloom_frac >= 0.06 or float(np.percentile(g, 95)) >= 235.0
    except Exception:
        bloom = False
        bloom_frac = 0.0

    against_light = False
    try:
        if focus is not None and frame is not None:
            h, w = frame.shape[:2]
            x1, y1, x2, y2 = [int(round(v)) for v in focus]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 > x1 + 8 and y2 > y1 + 8:
                g2 = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
                p50 = float(np.percentile(g2, 50))
                p95 = float(np.percentile(g2, 95))
                against_light = (
                    bloom
                    or bloom_frac >= 0.04
                    or p95 >= 220.0
                    or (p95 - p50) >= 65.0
                )
    except Exception:
        against_light = bool(bloom)

    use_relay = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    # TFLite/Roboflow export expects the raw camera JPEG. Deglare + against-light
    # darken was wiping Crack/Clean scores → Empty Model → No Result scan loop.
    model_frame = frame
    if focus is not None and not use_relay:
        try:
            model_frame = _deglare_crop(frame, focus, force=bool(bloom or against_light))
            if against_light:
                h, w = model_frame.shape[:2]
                x1, y1, x2, y2 = [int(round(v)) for v in focus]
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(w, x2), min(h, y2)
                if x2 > x1 + 8 and y2 > y1 + 8:
                    out = model_frame.copy()
                    out[y1:y2, x1:x2] = cv2.convertScaleAbs(
                        out[y1:y2, x1:x2], alpha=0.78, beta=-18
                    )
                    model_frame = out
        except Exception:
            model_frame = frame

    egg_locked = focus is not None
    shell_cv = ''
    dirty_crack = 0.0
    if egg_locked:
        if use_relay:
            # Trained egg_quality_detection.tflite ONLY — 4 classes:
            # Clean | Crack | Dirty | Dirty-Crack.
            clean_yolo, crack, dirty, dirty_crack = _relay_quality_scores(model_frame, focus)
            clean_yolo = float(clean_yolo or 0.0)
            crack = float(crack or 0.0)
            dirty = float(dirty or 0.0)
            dirty_crack = float(dirty_crack or 0.0)
            if dirty_crack >= _relay_crack_floor and dirty_crack >= max(crack, dirty, clean_yolo):
                shell_cv = 'dirty-crack'
            elif (
                crack >= _relay_crack_floor
                and not (dirty >= crack + 20.0)
                and not (clean_yolo >= 75.0 and crack < 40.0)
                and (_relay_crack_margin <= 0.0 or crack >= clean_yolo + _relay_crack_margin)
            ):
                shell_cv = 'crack'
            elif dirty >= 28.0 and (dirty >= clean_yolo or (dirty >= 35.0 and dirty + 10.0 >= clean_yolo)):
                shell_cv = 'dirty'
            elif clean_yolo >= 1.0:
                shell_cv = 'clean'
            else:
                shell_cv = ''
        elif _quality_yolo is not None:
            # Legacy ONE .pt model → Clean / Crack / Dirty.
            clean_yolo, crack, dirty = _combined_quality_scores(model_frame, focus)
            clean_yolo = float(clean_yolo or 0.0)
            crack = float(crack or 0.0)
            dirty = float(dirty or 0.0)
            try:
                shell_cv = _shell_quality(frame, focus) or ''
                if not shell_cv and model_frame is not frame:
                    shell_cv = _shell_quality(model_frame, focus) or ''
            except Exception:
                shell_cv = ''
            # Structural crush/fissure beats Dirty YOLO (impact ≠ manure).
            try:
                real_crack, _, _ = _structural_crack(frame, focus)
            except Exception:
                real_crack = False
            if real_crack:
                shell_cv = 'crack'
                # Force Crack above Dirty so crush marks cannot finish as Dirty 80%.
                crack = max(crack, max(dirty + 10.0, 72.0))
                dirty = min(dirty, crack - 8.0)
            elif shell_cv == 'dirty' and crack < 70.0:
                dirty = max(dirty, 58.0)
            elif shell_cv == 'crack' and crack >= 45.0:
                crack = max(crack, max(dirty + 6.0, 64.0))
                dirty = min(dirty, crack - 6.0)
        else:
            # Legacy: three separate .pt models.
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=3) as pool:
                fut_cl = pool.submit(
                    _ultralytics_max_score, _clean_yolo, frame, focus, kind='clean',
                )
                fut_c = pool.submit(
                    _ultralytics_max_score, _crack_yolo, model_frame, focus, kind='crack',
                )
                fut_d = pool.submit(
                    _ultralytics_max_score, _dirty_yolo, frame, focus, kind='dirty',
                )
                clean_yolo = float(fut_cl.result() or 0.0)
                crack = float(fut_c.result() or 0.0)
                dirty = float(fut_d.result() or 0.0)
            if YOLO_CLOUD and ULTRALYTICS_API_KEY:
                crack = max(
                    crack,
                    _cloud_max_score(CRACK_CLOUD_URL, model_frame, focus, kind='crack'),
                )
                dirty = max(
                    dirty,
                    _cloud_max_score(DIRTY_CLOUD_URL, frame, focus, kind='dirty'),
                )
            cv_c, cv_d, shell_cv = _cv_defect_scores(frame, focus)
            if shell_cv == '' and model_frame is not frame:
                _, _, shell_cv = _cv_defect_scores(model_frame, focus)
            try:
                real_crack, _, _ = _structural_crack(frame, focus)
            except Exception:
                real_crack = False
            if crack >= 75.0 and crack >= dirty + 5.0 and shell_cv == 'dirty':
                shell_cv = 'crack'
            if real_crack:
                shell_cv = 'crack'
                crack = max(crack, max(dirty + 10.0, max(cv_c, 72.0)))
                dirty = min(dirty, crack - 8.0)
            elif shell_cv == 'dirty' and dirty >= 58.0 and crack < 70.0:
                dirty = max(dirty, max(cv_d, 62.0))
            elif shell_cv == 'crack' and crack >= 45.0:
                crack = max(crack, max(dirty + 6.0, max(min(cv_c, 70.0), 64.0)))
                dirty = min(dirty, crack - 6.0)

    empty, _tm_clean, _tm_c, _tm_d = _tm_four_scores(model_frame, focus)
    clean = float(clean_yolo or 0.0)
    if not egg_locked and clean <= 1.0:
        clean = float(_tm_clean or 0.0)

    # Raw model scores. TFLite relay: never rewrite with shell CV.
    clean_eff = float(clean)
    crack_eff = float(crack)
    dirty_eff = float(dirty)
    if not use_relay:
        if shell_cv == 'crack':
            clean_eff = min(clean_eff, 34.0)
            crack_eff = max(crack_eff, max(dirty_eff + 8.0, 68.0))
            dirty_eff = min(dirty_eff, crack_eff - 8.0)
        elif shell_cv == 'dirty':
            clean_eff = min(clean_eff, 28.0)
            dirty_eff = max(dirty_eff, 62.0)
            if crack_eff < 72.0 and dirty_eff + 4.0 >= crack_eff:
                crack_eff = min(crack_eff, dirty_eff - 6.0)
        elif shell_cv == 'clean':
            if crack_eff < 72.0 and dirty_eff < 68.0:
                clean_eff = max(clean_eff, 60.0)
                crack_eff = min(crack_eff, 40.0)

    scores = {
        'Empty Model': empty,
        'No Crack Egg': clean_eff,
        'Crack Egg': crack_eff,
        'Dirty Egg': dirty_eff,
    }
    scores['_dbg_clean_yolo'] = clean_yolo
    scores['_dbg_tm_clean'] = float(_tm_clean or 0.0)
    scores['_dbg_sm_crack'] = 0.0
    scores['_dbg_sm_dirty'] = 0.0
    scores['_dbg_bloom'] = bloom_frac * 100.0
    scores['_dbg_dirty_raw'] = dirty
    scores['_dbg_dirty_grade'] = dirty_eff
    scores['_dbg_crack_raw'] = crack
    scores['_dbg_dirty_crack_raw'] = dirty_crack
    scores['_dbg_clean_raw'] = clean
    scores['_dbg_against'] = 1.0 if against_light else 0.0
    scores['_dbg_shell_cv'] = (
        4.0 if shell_cv == 'dirty-crack' else (
            1.0 if shell_cv == 'crack' else 2.0 if shell_cv == 'dirty' else (
                3.0 if shell_cv == 'clean' else 0.0
            )
        )
    )

    if egg_locked:
        if use_relay:
            verdict = _relay_verdict()
            verdict_label = str((verdict or {}).get('label') or '').lower()
            if verdict_label in ('clean', 'crack', 'dirty', 'dirty-crack'):
                # Single source of truth: the relay already applied its crack
                # confidence floor + surface margin. Re-argmaxing here used to
                # resurrect a Crack the relay had explicitly rejected.
                grade = {
                    'clean': 'Clean',
                    'crack': 'Crack',
                    'dirty': 'Dirty',
                    'dirty-crack': 'Dirty-Crack',
                }[verdict_label]
                conf = min(100.0, float((verdict or {}).get('confidence') or 0.0))
                relay_surface = str((verdict or {}).get('surface') or '').lower()
                scores['_dbg_surface'] = 2.0 if relay_surface == 'dirty' else (
                    1.0 if relay_surface == 'clean' else 0.0
                )
                scores['_dbg_has_crack'] = 1.0 if bool((verdict or {}).get('hasCrack')) else 0.0
            else:
                # Compatibility fallback for an older relay with no verdict.
                floor = _relay_conf_floor  # published by relay (EGG_QUALITY_CONF_MIN)
                ranked = [
                    ('Dirty-Crack', float(dirty_crack)),
                    ('Dirty', float(dirty_eff)),
                    ('Crack', float(crack_eff)),
                    ('Clean', float(clean_eff)),
                ]
                ranked.sort(key=lambda t: t[1], reverse=True)
                grade, conf = ranked[0]
                if conf < floor:
                    grade, conf = '', conf
                scores['_dbg_surface'] = 2.0 if grade == 'Dirty' else (
                    1.0 if grade == 'Clean' else 0.0
                )
                scores['_dbg_has_crack'] = 1.0 if grade in ('Crack', 'Dirty-Crack') else 0.0
            if not grade:
                _log_hybrid('Hold', crack_eff, dirty_eff, empty, clean_eff, t0)
                return 'Empty Model', max(empty, 1.0), scores
            if grade == 'Dirty-Crack':
                _log_hybrid('Dirty-Crack', dirty_crack, dirty_eff, empty, clean_eff, t0)
                return 'Dirty-Crack Egg', min(100.0, float(conf)), scores
            if grade == 'Crack':
                _log_hybrid('Crack', crack_eff, dirty_eff, empty, clean_eff, t0)
                return 'Crack Egg', min(100.0, float(conf)), scores
            if grade == 'Dirty':
                _log_hybrid('Dirty', crack_eff, dirty_eff, empty, clean_eff, t0)
                return 'Dirty Egg', min(100.0, float(conf)), scores
            _log_hybrid('Clean', crack_eff, dirty_eff, empty, clean_eff, t0)
            return 'No Crack Egg', min(100.0, float(conf)), scores

        # Legacy .pt path: two-line Clean|Dirty then Crack-or-not.
        grade, surface, has_crack, conf = _two_line_quality(
            clean_eff, crack_eff, dirty_eff, shell_cv,
        )
        scores['_dbg_surface'] = 1.0 if surface == 'Clean' else 2.0
        scores['_dbg_has_crack'] = 1.0 if has_crack else 0.0
        if grade == 'Crack':
            _log_hybrid('Crack', crack_eff, dirty_eff, empty, clean_eff, t0)
            return 'Crack Egg', max(float(conf), 64.0), scores
        if grade == 'Dirty':
            _log_hybrid('Dirty', crack_eff, dirty_eff, empty, clean_eff, t0)
            return 'Dirty Egg', max(float(conf), 64.0), scores
        if grade == 'Clean':
            _log_hybrid('Clean', crack_eff, dirty_eff, empty, clean_eff, t0)
            return 'No Crack Egg', max(float(conf), 64.0), scores
        _log_hybrid('Hold', crack_eff, dirty_eff, empty, clean_eff, t0)
        return 'Empty Model', max(empty, 1.0), scores
    if clean_eff >= empty and clean_eff >= CONFIDENCE_THRESHOLD:
        _log_hybrid('Clean', crack_eff, dirty_eff, empty, clean_eff, t0)
        return 'No Crack Egg', clean_eff, scores
    _log_hybrid('Empty', crack_eff, dirty_eff, empty, clean_eff, t0)
    return 'Empty Model', max(empty, 1.0), scores


_hybrid_log_at = 0.0


def _log_hybrid(tag, crack, dirty, empty, clean, t0) -> None:
    """Throttle hybrid timing so SCAN stays readable without log spam."""
    global _hybrid_log_at
    now = time.monotonic()
    if now - _hybrid_log_at < 1.0:
        return
    _hybrid_log_at = now
    ms = (time.perf_counter() - t0) * 1000.0
    print(
        f'[hybrid] {tag}  clean={clean:.0f} crack={crack:.0f} dirty={dirty:.0f} '
        f'empty={empty:.0f}  {ms:.0f}ms',
        flush=True,
    )


def _egg_tf_sidecar_entry(in_q, out_q) -> None:
    """Child process: load models once, classify forever (GIL stays here)."""
    try:
        load_model()
        out_q.put(('__ready__', True, 0.0, {}))
        print(
            '[tf-sidecar] ready — Empty SavedModel + Clean cleanegg.pt + Crack exp-2.pt + Dirty exp.pt',
            flush=True,
        )
    except Exception as exc:
        out_q.put(('__ready__', False, 0.0, {'_err': str(exc)}))
        print(f'[tf-sidecar] load FAIL: {exc}', flush=True)
        return
    while True:
        item = in_q.get()
        if item is None:
            break
        req_id, jpg_bytes, focus = item
        try:
            arr = np.frombuffer(jpg_bytes, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is None or getattr(frame, 'size', 0) == 0:
                out_q.put((req_id, 'Empty Model', 0.0, {}))
                continue
            # Crop JPEG already IS the egg — treat full frame as locked focus.
            use_focus = focus
            if focus is None and frame is not None:
                # Overview pad shot (no egg lock) — Empty/Clean path.
                use_focus = None
            label, conf, scores = _local_classify(frame, use_focus)
            # 5th field carries the relay verdict + polygons back to the parent:
            # otherwise HUD/Live paint in :8000 never sees the relay's answer.
            out_q.put((
                req_id,
                str(label),
                float(conf),
                dict(scores or {}),
                _relay_payload(),
            ))
        except Exception as exc:
            out_q.put((req_id, 'Empty Model', 0.0, {'_err': str(exc)}))


def _wait_tf_sidecar_ready(timeout: float = 180.0) -> bool:
    """Drain sidecar queue until __ready__ (or timeout)."""
    global _tf_ready, _tf_last
    if _tf_ready:
        return True
    if _tf_out_q is None:
        return False
    deadline = time.monotonic() + max(5.0, float(timeout))
    while time.monotonic() < deadline:
        remaining = max(0.2, deadline - time.monotonic())
        try:
            msg = _tf_out_q.get(timeout=min(2.0, remaining))
        except Exception:
            if _tf_proc is not None and not _tf_proc.is_alive():
                print('[tf-sidecar] process exited before ready', flush=True)
                _tf_ready = False
                return False
            continue
        if msg and msg[0] == '__ready__':
            _tf_ready = bool(msg[1])
            if _tf_ready:
                print('[tf-sidecar] models ready — classify online', flush=True)
            else:
                print(f'[tf-sidecar] not ready: {msg}', flush=True)
            return _tf_ready
        # Classification answers can arrive after ready; keep newest scores.
        if msg and len(msg) >= 4:
            _accept_relay_payload(msg)
            _set_tf_last(str(msg[1]), float(msg[2]), dict(msg[3] or {}))
    print('[tf-sidecar] ready wait timed out', flush=True)
    _tf_ready = False
    return False


def start_tf_sidecar(wait: bool = True) -> bool:
    """Spawn TF child. Main process keeps live.jpg /api/frame GIL-free.

    wait=False: start child and return immediately so :8000 can bind while
    YOLO/TF load in the background (cuts bat startup from minutes to seconds).
    """
    global _tf_in_q, _tf_out_q, _tf_proc, _tf_ready, _tf_ready_thread
    if _tf_proc is not None and _tf_proc.is_alive() and _tf_ready:
        return True
    if _tf_proc is None or not _tf_proc.is_alive():
        ctx = mp.get_context('spawn')
        _tf_in_q = ctx.Queue(maxsize=2)
        _tf_out_q = ctx.Queue(maxsize=8)
        _tf_ready = False
        _tf_proc = ctx.Process(
            target=_egg_tf_sidecar_entry,
            args=(_tf_in_q, _tf_out_q),
            name='egg-tf-sidecar',
            daemon=True,
        )
        _tf_proc.start()
        print('[tf-sidecar] child started — loading models in background', flush=True)

        def _bg_wait() -> None:
            _wait_tf_sidecar_ready(180.0)

        _tf_ready_thread = threading.Thread(
            target=_bg_wait, name='tf-ready-wait', daemon=True,
        )
        _tf_ready_thread.start()

    if not wait:
        return True

    if _tf_ready_thread is not None and _tf_ready_thread.is_alive():
        _tf_ready_thread.join(timeout=180.0)
    elif not _tf_ready:
        return _wait_tf_sidecar_ready(180.0)
    return bool(_tf_ready)


def _crop_for_sidecar(frame, focus):
    """Send egg crop only — smaller JPEG + faster YOLO letterbox."""
    if focus is None or frame is None or getattr(frame, 'size', 0) == 0:
        return frame, None
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in focus]
    bw = max(8, x2 - x1)
    bh = max(8, y2 - y1)
    pad_x = int(bw * 0.18)
    pad_y = int(bh * 0.18)
    x1 = max(0, min(w - 2, x1 - pad_x))
    y1 = max(0, min(h - 2, y1 - pad_y))
    x2 = max(x1 + 2, min(w, x2 + pad_x))
    y2 = max(y1 + 2, min(h, y2 + pad_y))
    crop = frame[y1:y2, x1:x2]
    if crop is None or getattr(crop, 'size', 0) == 0:
        return frame, tuple(int(round(v)) for v in focus)
    ch, cw = crop.shape[:2]
    # Whole crop is the egg — classify with locked focus.
    return crop, (0, 0, cw, ch)


def _classify_via_sidecar(frame, focus=None, timeout: float = 0.0):
    """Ask TF child for hybrid scores without blocking the live tracker.

    Default timeout=0: fire request, drain any finished result, return newest
    scores immediately so oval lock / SCAN HUD never waits on YOLO+TM.
    """
    global _tf_req_id
    if not _tf_ready or _tf_in_q is None or _tf_out_q is None:
        local = _local_classify(frame, focus)
        if isinstance(local, (tuple, list)) and len(local) >= 3:
            _set_tf_last(str(local[0]), float(local[1] or 0.0), dict(local[2] or {}))
            return _tf_last
        return local
    use_relay_frame = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    if use_relay_frame:
        # The relay grades the FULL frame (its polygons are in camera coords).
        # Cropping here put them in crop-space and painted an oversized circle.
        send, send_focus = frame, focus
    else:
        send, send_focus = _crop_for_sidecar(frame, focus)
    ok, buf = cv2.imencode('.jpg', send, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
    if not ok:
        return _tf_last
    jpg = buf.tobytes()
    focus_t = None
    if send_focus is not None:
        focus_t = tuple(int(round(v)) for v in send_focus)
    with _tf_lock:
        _tf_req_id += 1
        req_id = _tf_req_id
        # Harvest any finished answers (may be prior req — still freshest scores).
        try:
            while True:
                msg = _tf_out_q.get_nowait()
                if msg and len(msg) >= 4 and msg[0] != '__ready__':
                    _accept_relay_payload(msg)
                    _set_tf_last(str(msg[1]), float(msg[2]), dict(msg[3] or {}))
        except queue_mod.Empty:
            pass
        try:
            _tf_in_q.put_nowait((req_id, jpg, focus_t))
        except queue_mod.Full:
            try:
                _tf_in_q.get_nowait()
            except queue_mod.Empty:
                pass
            try:
                _tf_in_q.put_nowait((req_id, jpg, focus_t))
            except queue_mod.Full:
                return _tf_last
        if timeout <= 0.0:
            # Non-blocking: one quick peek then return last hybrid result.
            try:
                msg = _tf_out_q.get_nowait()
                if msg and len(msg) >= 4 and msg[0] != '__ready__':
                    _accept_relay_payload(msg)
                    _set_tf_last(str(msg[1]), float(msg[2]), dict(msg[3] or {}))
            except queue_mod.Empty:
                pass
            return _tf_last
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.02, deadline - time.monotonic())
            try:
                msg = _tf_out_q.get(timeout=min(0.15, remaining))
            except queue_mod.Empty:
                continue
            if not msg or msg[0] == '__ready__':
                continue
            label, conf, scores = msg[1], float(msg[2]), dict(msg[3] or {})
            _accept_relay_payload(msg)
            _set_tf_last(label, conf, scores)
            if msg[0] == req_id:
                return _tf_last
    return _tf_last


def _merge_scores(base: dict, extra: dict | None) -> dict:
    out = dict(base or {})
    for key, val in (extra or {}).items():
        out[key] = max(float(out.get(key, 0.0)), float(val))
    return out


def _submit_roboflow(frame) -> None:
    global _rf_busy
    with _rf_busy_lock:
        if _rf_busy:
            return
        _rf_busy = True

    def _job(img):
        global _rf_busy, _rf_last
        try:
            result = infer_bgr_frame(img)
            if result is not None:
                with _rf_last_lock:
                    _rf_last = result
        except Exception as exc:
            print(f'[roboflow] infer failed: {exc}', flush=True)
        finally:
            with _rf_busy_lock:
                _rf_busy = False

    try:
        _rf_pool.submit(_job, frame.copy())
    except Exception:
        with _rf_busy_lock:
            _rf_busy = False


def classify_frame(frame, focus=None):
    """Empty/Clean SavedModel + Crack exp-2 / Dirty exp via TF sidecar."""
    global debug_info, _rf_tick
    if _tf_ready:
        label, confidence, scores = _classify_via_sidecar(frame, focus)
    else:
        label, confidence, scores = _local_classify(frame, focus)
    boxes: list[tuple[int, int, int, int]] = []

    _rf_tick += 1
    if ROBOFLOW_EVERY_N > 0 and _rf_tick % ROBOFLOW_EVERY_N == 0:
        _submit_roboflow(frame)

    with _rf_last_lock:
        rf = _rf_last
    if rf is not None:
        rf_label, rf_conf, rf_scores = rf[0], rf[1], rf[2]
        if len(rf) > 3:
            boxes = list(rf[3] or [])
        scores = _merge_scores(scores, rf_scores)
        # Prefer Roboflow when it names Crack/Dirty more clearly.
        rf_cat = counting_category(rf_label)
        loc_cat = counting_category(label)
        if rf_cat == 'crackedEggs' and rf_conf >= 45.0:
            label, confidence = rf_label, rf_conf
        elif loc_cat is None and rf_cat == 'goodEggs':
            label, confidence = rf_label, rf_conf

    debug_info['rawScores'] = [scores.get(lab, 0.0) for lab in labels] if labels else []
    debug_info['topClasses'] = [
        {'index': i, 'label': lab, 'score': scores.get(lab, 0.0)}
        for i, lab in enumerate(
            sorted(scores, key=lambda k: scores[k], reverse=True)[:3]
        )
    ]
    debug_info['lastFrameTimestamp'] = time.strftime('%Y-%m-%d %H:%M:%S')
    debug_info['frameCount'] += 1
    return label, confidence, scores, boxes


def counting_category(label: str):
    """
    Map a model label to a metrics bucket.

        0 Empty Model  → skip (no egg present)
        1 No Crack Egg → goodEggs
        2 Crack Egg    → crackedEggs
        3 Dirty Egg    → dirtyEggs
    """
    s = label.lower().strip()
    # Debug / SavedModel aux keys must never enter Crack/Dirty peaks.
    if s.startswith('_dbg') or s.startswith('tm ') or s.startswith('sm '):
        return None

    # Mid-scan / glare words are not final grades.
    if 'glare' in s or 're-inspect' in s or 'reinspect' in s or 'scanning' in s:
        return None
    # Legacy "Uncertain" (removed from scanner) → treat as Clean so HUD never sticks.
    if 'uncertain' in s:
        return 'goodEggs'

    # Must check "no crack" BEFORE "crack" so we don't misclassify good eggs.
    if 'no crack' in s or 'uncrack' in s:
        return 'goodEggs'
    if 'dirty-crack' in s or 'dirty_crack' in s or ('dirty' in s and 'crack' in s):
        return 'crackedEggs'
    if s in ('crack egg', 'crack') or s.startswith('crack '):
        return 'crackedEggs'
    if 'broken' in s:
        return 'crackedEggs'
    if s in ('dirty egg', 'dirty') or s.startswith('dirty '):
        return 'dirtyEggs'
    if 'soiled' in s or 'stain' in s:
        return 'dirtyEggs'
    if 'good' in s or 'ok' in s or 'healthy' in s or 'clean' in s:
        return 'goodEggs'
    # Loose fallback for legacy labels — still avoid matching "_dbg_sm_dirty".
    if 'crack' in s and 'no crack' not in s and not s.startswith('_'):
        return 'crackedEggs'
    if 'dirty' in s and not s.startswith('_'):
        return 'dirtyEggs'

    # Anything that looks like "empty" / "no egg" / "background" is skipped.
    return None


def _score_buckets(scores: dict) -> tuple[float, float, float]:
    good = crack = dirty = 0.0
    for lab, sc in scores.items():
        key = str(lab)
        if key.startswith('_dbg') or key.startswith('TM ') or key.startswith('SM '):
            continue
        cat = counting_category(key)
        val = float(sc)
        if cat == 'goodEggs':
            good = max(good, val)
        elif cat == 'crackedEggs':
            crack = max(crack, val)
        elif cat == 'dirtyEggs':
            dirty = max(dirty, val)
    return good, crack, dirty


def _log(msg: str) -> None:
    """Serial-style log. A closed console must not turn the camera check into HTTP 500."""
    try:
        print(msg, flush=True)
    except Exception:
        pass


def _finish_inspect(reject: bool, label: str) -> None:
    _inspect['ready'] = True
    _inspect['waiting'] = False
    _inspect['reject'] = reject
    _inspect['label'] = label
    _log(f'[inspect] {"REJECT" if reject else "KEEP"} label={label!r}')


def _note_live(label: str, scores: dict | None, confidence: float) -> tuple[float, float, float]:
    good, crack, dirty = _score_buckets(scores or {label: confidence})
    with _live_lock:
        _live['label'] = label
        _live['good'] = good
        _live['crack'] = crack
        _live['dirty'] = dirty
    return good, crack, dirty


def _seed_inspect_from_live() -> None:
    with _live_lock:
        crack = _live['crack']
        dirty = _live['dirty']
        good = _live['good']
        label = _live['label']
    if not _egg_in_view:
        _inspect['best_crack'] = 0.0
        _inspect['best_dirty'] = 0.0
        _inspect['best_good'] = 0.0
        return
    _inspect['best_crack'] = crack
    _inspect['best_dirty'] = dirty
    _inspect['best_good'] = good
    picked, _ = pick_quality({
        'No Crack Egg': good,
        'Crack Egg': crack,
        'Dirty Egg': dirty,
    }, seen_egg=_last_seen_egg, model_label=label)
    if is_empty_frame(picked) or not _egg_on_scale() or not _last_seen_egg:
        return
    cat = counting_category(picked)
    if cat in ('crackedEggs', 'dirtyEggs'):
        _finish_inspect(True, picked)
        _log(f'[inspect] detect+weight -> REJECT {picked}')
    elif cat == 'goodEggs':
        _finish_inspect(False, 'No Crack Egg')
        _log('[inspect] detect+weight -> KEEP')


def _decide_after_weight(grams: float) -> None:
    """Live camera already classified. After the scale reading, lock the servo decision."""
    if grams < 15.0:
        return
    with _live_lock:
        crack = _live['crack']
        dirty = _live['dirty']
        good = _live['good']
        live_label = str(_live.get('label') or '')
    picked, _ = pick_quality({
        'No Crack Egg': good,
        'Crack Egg': crack,
        'Dirty Egg': dirty,
    }, seen_egg=_last_seen_egg, model_label=live_label)
    with _inspect_lock:
        if not _inspect['waiting'] or _inspect['ready']:
            return
        cat = counting_category(picked)
        if cat in ('crackedEggs', 'dirtyEggs'):
            _finish_inspect(True, picked)
            print(f'[weight] {grams}g after detect -> REJECT {picked}', flush=True)
        elif cat == 'goodEggs':
            _finish_inspect(False, 'No Crack Egg')
            print(f'[weight] {grams}g after detect -> KEEP', flush=True)


def _apply_inspect_frame(label: str, confidence: float, scores: dict | None = None) -> None:
    good, crack, dirty = _note_live(label, scores, confidence)
    with _inspect_lock:
        if not _inspect['waiting'] or _inspect['ready']:
            return
        if not _egg_in_view or is_empty_frame(label):
            return
        _inspect['saw_egg'] = True
        _inspect['best_good'] = max(_inspect['best_good'], good)
        _inspect['best_crack'] = max(_inspect['best_crack'], crack)
        _inspect['best_dirty'] = max(_inspect['best_dirty'], dirty)
        print(
            f'[inspect] frame good={good:.0f} crack={crack:.0f} dirty={dirty:.0f} '
            f'top={label!r} {confidence:.0f}%',
            flush=True,
        )
        voted = _vote_station(label)
        elapsed = time.time() - _inspect['asked_at']
        if voted is None and elapsed < INSPECT_WINDOW_SEC:
            return
        if voted is None:
            if _inspect['best_crack'] >= CRACK_SCORE_MIN:
                voted = 'Crack Egg'
            elif _inspect['best_dirty'] >= DIRTY_SCORE_MIN:
                voted = 'Dirty Egg'
            elif _inspect['best_good'] >= 45.0:
                voted = 'No Crack Egg'
            else:
                return
        cat = counting_category(voted)
        if cat == 'crackedEggs' and _inspect['best_crack'] > 0.0:
            _finish_inspect(True, 'Crack Egg')
            return
        if cat == 'dirtyEggs' and _inspect['best_dirty'] >= DIRTY_SCORE_MIN:
            _finish_inspect(True, 'Dirty Egg')
            return
        if cat == 'goodEggs' and (
            _inspect['best_good'] >= 50.0
            or elapsed >= INSPECT_WINDOW_SEC
        ):
            _finish_inspect(False, 'No Crack Egg')


def is_empty_frame(label: str) -> bool:
    """Return True when the model says there is no egg in the frame."""
    s = (label or '').strip().lower()
    if 'no crack' in s or 'uncrack' in s or 'clean' in s:
        return False
    return (
        s == 'empty model'
        or s.startswith('empty')
        or 'no egg' in s
        or 'background' in s
        or s in ('none', 'n/a')
    )


def _empty_score(scores: dict | None) -> float:
    best = 0.0
    for lab, sc in (scores or {}).items():
        if is_empty_frame(str(lab)):
            best = max(best, float(sc))
    return best


def _is_clear_reject(crack: float, dirty: float, good: float) -> bool:
    if crack > 0.0:
        return True
    if dirty >= DIRTY_SCORE_MIN and dirty >= good + REJECT_MARGIN and dirty >= crack:
        return True
    return False


_empty_dirty_ema = 0.0
_empty_dirty_lock = threading.Lock()
_station_vote: deque = deque(maxlen=3)


def _vote_station(label: str) -> str | None:
    if is_empty_frame(label):
        return None
    _station_vote.append(label)
    counts: dict[str, int] = {}
    for item in _station_vote:
        counts[item] = counts.get(item, 0) + 1
    winner = max(counts, key=counts.get)
    if counts[winner] >= 2:
        return winner
    return None


_egg_seen_streak = 0

# The camera crops its own sensor to zoom in. It reports the zoom in each heartbeat.
# The wood post and servo rules below are written for the full view, so move them with the zoom.
_cam_zoom = 1.0


def _set_cam_zoom(value) -> None:
    global _cam_zoom
    try:
        z = float(value)
    except (TypeError, ValueError):
        return
    z = max(1.0, min(2.0, z))
    if abs(z - _cam_zoom) > 0.01:
        _cam_zoom = z
        print(f'[camera] sensor zoom {z:.2f}x', flush=True)


def _zoom_u(u: float) -> float:
    """Where a spot at fraction u of the full view sits in the zoomed (centered) view."""
    z = _cam_zoom
    if z <= 1.001:
        return u
    return min(1.0, max(0.0, (u - (1.0 - 1.0 / z) / 2.0) * z))
_track_lock = threading.RLock()  # RLock: _update_tracker → _pick_track_box nests
# Sticky egg tracker: follows one oval on the belt across frames.
_track = {
    'id': 0,
    'box': None,
    'miss': 0,
    'vx': 0.0,
    'vy': 0.0,
    'confirmed': False,
}
# Conveyor eggs blur / skip frames — coast longer so SCAN stays locked while moving.
TRACK_MISS_MAX = int(os.environ.get('TRACK_MISS_MAX', '12'))
# After Clean/Crack/Dirty is decided, drop the oval quickly when egg leaves.
TRACK_MISS_AFTER_RESULT = int(os.environ.get('TRACK_MISS_AFTER_RESULT', '8'))
TRACK_MATCH_PX = float(os.environ.get('TRACK_MATCH_PX', '380'))
TRACK_SEARCH_PAD = float(os.environ.get('TRACK_SEARCH_PAD', '1.15'))
TRACK_COAST_DECAY = float(os.environ.get('TRACK_COAST_DECAY', '0.94'))


def _egg_color_mask(crop, wood_cols: int = 0, wood_rows: int = 0):
    """Egg shell mask for soft tunnel JPEG.

    Absolute brightness floods on overexposed wood/pad, so we also keep
    *local* bright ovals (gray - blur). That finds the egg when the whole
    frame is washed out.
    """
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    value = hsv[:, :, 2]
    sat = hsv[:, :, 1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    median = float(np.median(value))
    p85 = float(np.percentile(value, 85))
    # Absolute path (dark belt + bright egg). Cap so wood flood is limited.
    # White shells: low sat up to ~130 (tunnel JPEG adds chroma on white).
    bright = int(min(195, max(85, median + 18, min(p85 - 20, 170))))
    white = cv2.inRange(hsv, (0, 0, bright), (180, 130, 255))
    brown = cv2.inRange(hsv, (4, 15, max(75, int(median + 25))), (36, 185, 245))
    core = cv2.bitwise_and(
        cv2.inRange(value, np.array(bright), np.array(255)),
        cv2.inRange(sat, 0, 120),
    )
    # Washed white shell on bright pad — low-sat mid/high V still counts.
    white_shell = cv2.bitwise_and(
        cv2.inRange(sat, 0, 75),
        cv2.inRange(value, np.array(max(70, int(median - 8))), np.array(255)),
    )
    abs_mask = cv2.bitwise_or(white, brown)
    abs_mask = cv2.bitwise_or(abs_mask, core)
    abs_mask = cv2.bitwise_or(abs_mask, white_shell)

    # Local-contrast path — works when median is already high (soft JPEG).
    blur = cv2.GaussianBlur(gray, (31, 31), 0)
    diff = cv2.subtract(gray, blur)
    # White eggs on pale pad need a softer local bump (was 22 — missed them).
    loc = (diff >= 12).astype(np.uint8) * 255
    # Also keep very hot pixels (blown shell core).
    hot = cv2.inRange(gray, np.array(max(190, int(p85 - 8))), np.array(255))
    mask = cv2.bitwise_or(abs_mask, loc)
    mask = cv2.bitwise_or(mask, hot)

    ch, cw = mask.shape[:2]
    if wood_cols > 0:
        wc = min(cw, max(0, int(wood_cols)))
        mask[:, :wc] = 0
    if wood_rows > 0:
        wr = min(ch, max(0, int(wood_rows)))
        top_hsv = hsv[:wr, :, :]
        woodish = cv2.inRange(top_hsv, (5, 40, 40), (40, 210, 210))
        # Only strip wood grain — keep bright low-sat shell pixels.
        mask[:wr, :] = cv2.bitwise_and(mask[:wr, :], cv2.bitwise_not(woodish))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    return mask


def _whole_egg_box_from_contour(
    contour,
    *,
    ox: int = 0,
    oy: int = 0,
    frame_w: int,
    frame_h: int,
) -> tuple[int, int, int, int] | None:
    """Tight axis-aligned box fitted closely to the egg shell hull."""
    if contour is None or len(contour) < 5:
        return None
    hull = cv2.convexHull(contour)
    x, y, bw, bh = cv2.boundingRect(hull)
    # Minimal rim pad (~3%) so the tracker box hugs the egg cleanly without bloating.
    pad_x = max(2, int(round(bw * 0.03)))
    pad_y = max(2, int(round(bh * 0.03)))
    x1 = ox + x - pad_x
    y1 = oy + y - pad_y
    x2 = ox + x + bw + pad_x
    y2 = oy + y + bh + pad_y
    x1 = max(0, min(frame_w - 2, x1))
    y1 = max(0, min(frame_h - 2, y1))
    x2 = max(x1 + 2, min(frame_w, x2))
    y2 = max(y1 + 2, min(frame_h, y2))
    if (x2 - x1) < 16 or (y2 - y1) < 16:
        return None
    return (x1, y1, x2, y2)


def _grow_box_to_whole_egg(frame, box) -> tuple[int, int, int, int]:
    """Expand a tight box until the pale shell rim is inside (whole-egg tracker)."""
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return box
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    # Search a ring around the current box for pale shell pixels.
    pad = max(8, int(0.22 * max(bw, bh)))
    sx1 = max(0, x1 - pad)
    sy1 = max(0, y1 - pad)
    sx2 = min(w, x2 + pad)
    sy2 = min(h, y2 + pad)
    roi = frame[sy1:sy2, sx1:sx2]
    if roi.size == 0:
        return (x1, y1, x2, y2)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    # Pale / bright shell (works on soft QVGA JPEG).
    pale = ((hsv[:, :, 1] < 140) & (hsv[:, :, 2] > 85) & (gray > 70)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    pale = cv2.morphologyEx(pale, cv2.MORPH_CLOSE, kernel, iterations=2)
    pale = cv2.morphologyEx(pale, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(pale, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        # Fallback uniform grow.
        gx = max(4, int(0.12 * bw))
        gy = max(4, int(0.12 * bh))
        return (
            max(0, x1 - gx),
            max(0, y1 - gy),
            min(w, x2 + gx),
            min(h, y2 + gy),
        )
    # Prefer contour overlapping the original box center.
    ocx = 0.5 * (x1 + x2) - sx1
    ocy = 0.5 * (y1 + y2) - sy1
    best = None
    best_score = -1.0
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < 40:
            continue
        bx, by, bbw, bbh = cv2.boundingRect(contour)
        cx = bx + 0.5 * bbw
        cy = by + 0.5 * bbh
        dist = (cx - ocx) ** 2 + (cy - ocy) ** 2
        score = area / (1.0 + 0.02 * dist)
        if score > best_score:
            best_score = score
            best = contour
    if best is None:
        gx = max(4, int(0.12 * bw))
        gy = max(4, int(0.12 * bh))
        return (
            max(0, x1 - gx),
            max(0, y1 - gy),
            min(w, x2 + gx),
            min(h, y2 + gy),
        )
    whole = _whole_egg_box_from_contour(
        best, ox=sx1, oy=sy1, frame_w=w, frame_h=h,
    )
    if whole is None:
        return (x1, y1, x2, y2)
    # Fit directly to the egg shell contour (can both grow for Jumbo and shrink for Small).
    ux1, uy1, ux2, uy2 = whole
    # Cap growth so belt glare cannot swallow the frame.
    max_w = int(0.76 * w)
    max_h = int(0.84 * h)
    if (ux2 - ux1) > max_w or (uy2 - uy1) > max_h or (ux2 - ux1) < 12 or (uy2 - uy1) < 12:
        return (x1, y1, x2, y2)
    return (ux1, uy1, ux2, uy2)


def _contour_is_egg(contour, crop_w: int, crop_h: int) -> bool:
    """Oval shell only — rejects thin metal rails and belt glare streaks."""
    area = cv2.contourArea(contour)
    crop_area = float(max(crop_w * crop_h, 1))
    # Scale absolute floors with crop size so HQVGA / half-res still lock.
    # HQVGA soft JPEG eggs can be tiny (~100–400 px contour area).
    min_area = max(60.0, 0.0035 * crop_area) if max(crop_w, crop_h) <= 320 else max(120.0, 0.008 * crop_area)
    if area < min_area or area > 0.55 * crop_area:
        return False
    x, y, bw, bh = cv2.boundingRect(contour)
    short = float(min(bw, bh))
    long = float(max(bw, bh))
    # Metal post glare is tiny/narrow; eggs need real width + height.
    # HQVGA / soft tunnel eggs are often ~12–20 px on the short side.
    hqvga = max(crop_w, crop_h) <= 320 or min(crop_w, crop_h) < 180
    min_short = 8.0 if hqvga else 18.0
    min_long = 10.0 if hqvga else 22.0
    if short < min_short or long < min_long:
        return False
    aspect = long / short
    # Egg oval only (even with belt motion blur) — rejects pens, fingers, rails.
    if aspect < 1.0 or aspect > 2.05:
        return False
    # Tall thin vertical rail (the false CRACK on metal).
    if bh >= 1.55 * bw and bw < 0.18 * crop_w:
        return False
    # Long thin belt seam / stitch.
    if bw >= 1.70 * bh and bh < 0.14 * crop_h:
        return False
    peri = cv2.arcLength(contour, True)
    if peri <= 0:
        return False
    circ = (4.0 * np.pi * area) / (peri * peri)
    hull = cv2.convexHull(contour)
    hperi = cv2.arcLength(hull, True)
    harea = cv2.contourArea(hull)
    hcirc = (4.0 * np.pi * harea) / (hperi * hperi) if hperi > 0 else 0.0
    # Eggs are smooth ovals; metal highlights, hands, and tools have low circularity.
    if max(circ, hcirc) < 0.32 or circ > 0.995:
        return False
    # Whole-egg solidity: convex egg shell fills most of its hull (rejects hands/fingers).
    solidity = area / float(max(harea, 1.0))
    if solidity < 0.70:
        return False
    # Oval extent (~pi/4 = 0.785): rejects sharp rectangular boxes/cards/phones (>0.91).
    extent = area / float(max(bw * bh, 1))
    if extent < 0.38 or extent > 0.91:
        return False
    if len(contour) >= 5:
        try:
            (_, _), (ew, eh), _ = cv2.fitEllipse(hull if len(hull) >= 5 else contour)
        except cv2.error:
            return True
        e_short = float(min(ew, eh))
        e_long = float(max(ew, eh))
        if e_short < 1:
            return False
        e_asp = e_long / e_short
        if e_asp < 1.0 or e_asp > 2.25:
            return False
        # Ellipse area must match the blob — non-oval objects/hands fail here.
        e_area = np.pi * (e_short * 0.5) * (e_long * 0.5)
        if e_area > 1 and (area / e_area) < 0.42:
            return False
    return True


def _box_is_metal_or_belt(frame, box) -> bool:
    """True for fixture rails, specular metal, belt seams — never track these."""
    if frame is None or box is None:
        return True
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    bw, bh = x2 - x1, y2 - y1
    # HQVGA eggs are often ~12–20 px — do not treat them as metal specks.
    min_side = 10 if max(w, h) <= 320 else 18
    if bw < min_side or bh < min_side:
        return True
    frac = (bw * bh) / float(max(w * h, 1))
    # Tiny speck or near-full-frame noise — not a whole egg on the belt.
    if frac < 0.004 or frac > 0.92:
        return True
    # Vertical metal bar / horn shaft (never a whole egg oval).
    if bh > 1.55 * bw and bw < 0.18 * w:
        return True
    if bw > 1.70 * bh and bh < 0.14 * h:
        return True
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return True
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    mean_v = float(np.mean(gray))
    std_v = float(np.std(gray))
    # Specular metal flash: tiny bright spike on otherwise dark patch.
    p95 = float(np.percentile(gray, 95))
    if mean_v < 80.0 and p95 > mean_v + 55.0 and std_v > 45.0 and frac < 0.12:
        return True
    # Mostly dark = belt/fixture, not pale shell (allow dim anti-glare eggs).
    if mean_v < 55.0:
        return True
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    sat_m = float(np.mean(hsv[:, :, 1]))
    pale = float(((hsv[:, :, 1] < 140) & (hsv[:, :, 2] > 90)).mean())
    # Bright chrome / horn: low pale fill + elongated — not a cream shell.
    if mean_v >= 100.0 and pale < 0.22 and (bh > 1.35 * bw or bw > 1.35 * bh):
        return True
    # Gray metal / chrome: low chroma, not cream/brown shell.
    if sat_m < 28.0 and mean_v < 160.0 and (bh > 1.25 * bw or bw > 1.25 * bh):
        return True
    # Bright but not shell-shaped (tool / LED / finger).
    if mean_v >= 100.0 and pale < 0.18:
        return True
    return False


def _belt_roi(frame) -> tuple[int, int, int, int]:
    """Belt pad — keep top open so close-up eggs are not clipped square."""
    h, w = frame.shape[:2]
    return (
        int(w * 0.04),
        int(h * 0.06),
        int(w * 0.94),
        int(h * 0.98),
    )


def _detect_egg_boxes_in_roi(frame, x0, y0, x1, y1) -> list[tuple[int, int, int, int]]:
    if frame is None or getattr(frame, 'size', 0) == 0:
        return []
    h, w = frame.shape[:2]
    x0 = max(0, min(w - 2, int(x0)))
    y0 = max(0, min(h - 2, int(y0)))
    x1 = max(x0 + 2, min(w, int(x1)))
    y1 = max(y0 + 2, min(h, int(y1)))
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        return []
    ch, cw = crop.shape[:2]
    # Mask out left fixture + top wood deck so they never merge with the egg.
    # Keep top almost open on dark close-ups — eggs often sit high in FOV.
    gray_c = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    med_c = float(np.median(gray_c))
    wood_rows = max(0, int((0.06 if med_c < 40.0 else 0.18) * ch))
    mask = _egg_color_mask(
        crop,
        wood_cols=max(0, int(0.08 * cw)),
        wood_rows=wood_rows,
    )
    # Kill top-right machinery pocket in full-frame crop coords.
    tr_y = max(1, int(0.26 * ch))
    tr_x = min(cw - 1, int(0.72 * cw))
    mask[:tr_y, tr_x:] = 0
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    scored: list[tuple[float, tuple[int, int, int, int]]] = []
    frame_area = float(max(w * h, 1))
    crop_area = float(max(cw * ch, 1))
    for contour in contours:
        raw_area = float(cv2.contourArea(contour))
        # Close-up eggs can fill most of the crop — only skip total floods.
        if raw_area > 0.78 * crop_area:
            continue
        if not _contour_is_egg(contour, cw, ch):
            continue
        # Whole-egg AABB from ellipse/hull — not a clipped partial blob.
        box = _whole_egg_box_from_contour(
            contour, ox=x0, oy=y0, frame_w=w, frame_h=h,
        )
        if box is None:
            continue
        box = _grow_box_to_whole_egg(frame, box)
        area = float((box[2] - box[0]) * (box[3] - box[1]))
        # Allow large close-up eggs (user FOV often fills ~half the frame).
        if area < 0.008 * frame_area or area > 0.82 * frame_area:
            continue
        if _box_is_metal_or_belt(frame, box):
            continue
        # Wood-board reject is for empty deck fill — skip if box is huge only.
        bw = box[2] - box[0]
        bh = box[3] - box[1]
        if (bw * bh) / frame_area > 0.55 and _box_is_wood_board(frame, box):
            continue
        if not _box_is_egg_shell(frame, box, min_shell=0.06):
            continue
        # Soft local-contrast eggs: looks_like can fail on tiny soft blobs —
        # require it only for mid boxes (close-ups often fail looks_like).
        if 0.04 * frame_area <= area < 0.35 * frame_area and not _box_looks_like_egg(frame, box):
            continue
        roi = frame[max(0, box[1]):min(h, box[3]), max(0, box[0]):min(w, box[2])]
        if roi.size == 0:
            continue
        glow = float(np.mean(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)))
        if glow < 48.0:
            continue
        # Prefer bright compact oval (real egg).
        compactness = area / float(max(bw * bh, 1))
        score = glow * compactness * min(area / frame_area, 0.25)
        scored.append((score, box))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [scored[0][1]] if scored else []


def _box_is_fixture_not_egg(frame, box) -> bool:
    """True for metal/wood/machinery — never a whole pale egg on the belt.

    Soft HQVGA JPEGs have high Laplacian on real eggs (~700+); do NOT use
    texture variance as a fixture gate (that killed every close-up egg).
    """
    if frame is None or box is None:
        return True
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 10 or bh < 10:
        return True
    touch_top = y1 <= 2
    touch_bot = y2 >= h - 3
    touch_left = x1 <= 2
    touch_right = x2 >= w - 3
    borders = sum((touch_top, touch_bot, touch_left, touch_right))
    cx = 0.5 * (x1 + x2)
    cy = 0.5 * (y1 + y2)
    frac = (bw * bh) / float(max(w * h, 1))
    # Corner glue only for SMALL blobs — a close-up egg often touches 1–2 edges.
    if borders >= 3:
        return True
    if borders >= 2 and frac < 0.22:
        return True
    # Small bright chunks on edges / corners = fixtures, not eggs.
    if frac < 0.14 and (touch_top or cy < 0.22 * h):
        return True
    if frac < 0.16 and (touch_bot or cy > 0.80 * h):
        return True
    if frac < 0.12:
        if cy < 0.32 * h and cx > 0.70 * w and (touch_top or touch_right):
            return True
        if cy < 0.32 * h and cx < 0.28 * w and (touch_top or touch_left):
            return True
        if cy > 0.70 * h and cx < 0.30 * w and (touch_bot or touch_left):
            return True
        if cy > 0.70 * h and cx > 0.70 * w and (touch_bot or touch_right):
            return True
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return True
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    mean_v = float(np.mean(gray))
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    sat = float(np.mean(hsv[:, :, 1]))
    pale = float(((hsv[:, :, 1] < 130) & (hsv[:, :, 2] > 90)).mean())
    # Pale / bright fill = egg shell (incl. speckled: sat can be ~80–100).
    if mean_v >= 95.0 and pale >= 0.28:
        return False
    # Vertical metal post / horn — thin dark shafts only (not close-up eggs).
    if bh >= 1.85 * bw and bw < 0.18 * w and pale < 0.30 and mean_v < 130.0:
        return True
    # Wide wood ledge strip hugging the top.
    if touch_top and bw >= 1.8 * bh and bh < 0.28 * h and pale < 0.30:
        return True
    # Dark fixture chunk — not a white/cream shell.
    if mean_v < 70.0:
        return True
    # Brown wood / rust — true timber is low-pale; speckled eggs stay pale>=~0.28.
    if mean_v < 130.0 and sat > 95.0 and pale < 0.22:
        return True
    # Top-deck glare with weak pale fill (machinery, not shell).
    if touch_top and pale < 0.28 and frac < 0.18 and mean_v < 140.0:
        return True
    return False


def _frame_bloom_stats(frame):
    """Return (median, p95, bloom_frac) for glare decisions."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return 0.0, 0.0, 0.0
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return (
        float(np.median(gray)),
        float(np.percentile(gray, 95)),
        float((gray >= 235).mean()),
    )


def _anti_bloom(frame):
    """Soft highlight knee only — do NOT crush the whole egg (that killed track).

    Live MJPEG uses the raw JPEG store; this only affects detect/classify frames.
    """
    if not CAM_DEGLARE_ENABLE or frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        med, p95, bloom = _frame_bloom_stats(frame)
        # Leave normal / mildly bright eggs alone so oval lock still works.
        if bloom < 0.06 and p95 < 240.0:
            return frame
        # Highlight LUT only — no global darken (was detect=0 on real eggs).
        return cv2.LUT(frame, _DEGLARE_LUT)
    except Exception:
        return frame


def _deglare_lut():
    """Soft highlight knee — tame LED specular without muddying the shell."""
    lut = np.arange(256, dtype=np.float32)
    knee = 168.0
    over = np.maximum(lut - knee, 0.0)
    lut = np.where(lut > knee, knee + over * 0.28, lut)
    return np.clip(lut, 0, 255).astype(np.uint8)


def _live_normal_egg_lut():
    """Compress clipped whites only — normal shell look, no contrast boost."""
    lut = np.arange(256, dtype=np.float32)
    knee = 175.0
    over = np.maximum(lut - knee, 0.0)
    lut = np.where(lut > knee, knee + over * 0.30, lut)
    return np.clip(lut, 0, 255).astype(np.uint8)


_DEGLARE_LUT = _deglare_lut()
_LIVE_NORMAL_LUT = _live_normal_egg_lut()


def _unblow_live_frame(frame):
    """If LED clips the shell, soft-roll highlights so the egg looks normal.

    No CLAHE / no global contrast — highlight knee only when whites are blown.
    """
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        _, p95, bloom = _frame_bloom_stats(frame)
        if bloom < 0.04 and p95 < 240.0:
            return frame
        return cv2.LUT(frame, _LIVE_NORMAL_LUT)
    except Exception:
        return frame


def _unblow_live_jpeg(jpg: bytes) -> bytes:
    """Live JPEG — normal egg when CAM whites are clipped; else pass-through."""
    if not jpg or jpg[:2] != b'\xff\xd8':
        return jpg
    try:
        fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None or getattr(fr, 'size', 0) == 0:
            return jpg
        fixed = _unblow_live_frame(fr)
        if fixed is fr:
            return jpg
        ok, buf = cv2.imencode('.jpg', fixed, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return buf.tobytes() if ok else jpg
    except Exception:
        return jpg


def _deglare_crop(frame, box, *, force: bool = False):
    """Highlight roll-off on egg ROI (classify path — not live MJPEG).

    force=True: always roll specular for Crack YOLO under LED reflection.
    """
    if frame is None or box is None:
        return frame
    if not force and not CAM_DEGLARE_ENABLE:
        return frame
    try:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(round(v)) for v in box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 - x1 < 16 or y2 - y1 < 16:
            return frame
        crop = frame[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        bloom = float((gray >= 225).mean())
        p95 = float(np.percentile(gray, 95))
        if not force and bloom < 0.02 and p95 < 185.0:
            return frame
        fixed = cv2.LUT(crop, _DEGLARE_LUT)
        # Stronger roll when LED specular washes the crack line.
        if bloom >= 0.08 or p95 >= 240.0 or force:
            fixed = cv2.convertScaleAbs(fixed, alpha=0.88, beta=-10)
        out = frame.copy()
        out[y1:y2, x1:x2] = fixed
        return out
    except Exception:
        return frame


def _boost_for_detect(frame):
    """Prep frame for oval lock — never darken (that killed detect on glare eggs)."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    med, p95, bloom = _frame_bloom_stats(frame)
    # Soft highlight knee only — no convertScaleAbs darken.
    if bloom >= 0.10 or p95 >= 245.0:
        return cv2.LUT(frame, _DEGLARE_LUT)
    # Mild/normal scenes — do not invent bright blobs on empty pad.
    if med >= 48.0:
        return frame
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    # Near-black tunnel needs stronger CLAHE or close-up eggs stay invisible.
    clip = 3.0 if med < 22.0 else 2.0
    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
    l2 = clahe.apply(l_ch)
    # Gentle lift only — hard CLAHE was creating false detect=1 on dark empty belt.
    if med < 22.0:
        gain, bias = 1.45, 28
    elif med < 30.0:
        gain, bias = 1.20, 14
    else:
        gain, bias = 1.10, 8
    l2 = cv2.convertScaleAbs(l2, alpha=gain, beta=bias)
    return cv2.cvtColor(cv2.merge([l2, a_ch, b_ch]), cv2.COLOR_LAB2BGR)


def _box_is_real_egg(frame, box) -> bool:
    """Egg gate for track / SCAN — tuned for low-contrast CAM filter + soft JPEG.

    Still rejects metal/wood fixtures. Soft tunnel JPEG must not zero the oval.
    """
    if frame is None or box is None:
        return False
    if _box_is_fixture_not_egg(frame, box):
        return False
    if _box_is_metal_or_belt(frame, box):
        return False
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 14 or bh < 14:
        return False
    frac = (bw * bh) / float(max(w * h, 1))
    # Support any-size egg (Small ~1.2% up to close-up Jumbo ~62%); reject specks & full-frame objects.
    if frac < 0.012 or frac > 0.62:
        return False
    if frac > 0.14 and _box_is_wood_board(frame, box):
        return False
    asp = max(bw, bh) / float(max(min(bw, bh), 1))
    # Egg oval only — real eggs are ~1.15-1.50; reject sticks, rails, hands, tools.
    if asp < 0.98 or asp > 1.80:
        return False
    cx = 0.5 * (x1 + x2)
    cy = 0.5 * (y1 + y2)
    if cy < 0.10 * h and frac < 0.10:
        return False
    if cy > 0.88 * h and frac < 0.12:
        return False
    if (cx < 0.12 * w or cx > 0.88 * w) and frac < 0.08:
        return False
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return False
    full_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    frame_med = float(np.median(full_gray))
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    mean_v = float(np.mean(gray))
    # Empty dark pad (mean~2–25) must NEVER lock — shell is clearly brighter than belt.
    # Remember: an oval egg's rectangular bbox includes 4 dark belt corners (~22% area),
    # pulling mean_v down to ~62–88 on a pitch-black belt (frame_med ~5).
    floor = 56.0 if frame_med < 35.0 else (68.0 if frame_med < 60.0 else 78.0)
    if mean_v < max(floor, frame_med + 18.0):
        return False
    # Flat mottled texture (no shell highlight) → empty pad / wall, not egg.
    p90 = float(np.percentile(gray, 90))
    if (p90 - mean_v) < 12.0 and mean_v < 110.0:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    v_floor = 70 if frame_med < 60.0 else 80
    pale = float(((hsv[:, :, 1] < 175) & (hsv[:, :, 2] > v_floor)).mean())
    brown = float(
        ((hsv[:, :, 0] >= 5) & (hsv[:, :, 0] <= 45)
         & (hsv[:, :, 1] > 12) & (hsv[:, :, 2] > 45)).mean()
    )
    # White shell = high pale / low sat — do not demand brown.
    if pale + brown < 0.35:
        return False
    # Reject vividly colored non-egg objects (blue/green/red/purple plastic, tools, markers).
    # Require V > 65 so pitch-black conveyor belt corners (noisy high-S at V~5) never false-trigger!
    vivid_non_egg = float(
        ((hsv[:, :, 2] > 65) & (hsv[:, :, 1] > 130) & ((hsv[:, :, 0] > 38) | (hsv[:, :, 0] < 4))).mean()
    )
    if vivid_non_egg > 0.28:
        return False
    white_shell = pale >= 0.38 and mean_v >= 72.0
    if not _box_is_egg_shell(frame, box, min_shell=0.26 if white_shell else 0.30):
        return False
    # Egg-vs-background contrast: center of a real egg must be brighter than surrounding dark belt.
    pad_b = max(6, int(0.18 * min(bw, bh)))
    bx1, by1 = max(0, x1 - pad_b), max(0, y1 - pad_b)
    bx2, by2 = min(w, x2 + pad_b), min(h, y2 + pad_b)
    outer_patch = full_gray[by1:by2, bx1:bx2]
    if outer_patch.size > gray.size:
        outer_sum = float(np.sum(outer_patch)) - float(np.sum(gray))
        outer_cnt = max(1, outer_patch.size - gray.size)
        border_mean = outer_sum / float(outer_cnt)
        if (mean_v - border_mean) < 16.0:
            return False
    blur_gray = cv2.GaussianBlur(gray, (5, 5), 0)
    # Segment the WHOLE egg shell against the dark belt (not median(crop)+10, which
    # slices shaded half-eggs in two and collapses circularity/fill on LED-lit eggs).
    belt_thr = max(32.0, frame_med + 22.0)
    crop_thr = max(38.0, min(145.0, float(np.percentile(blur_gray, 25)) + (4.0 if white_shell else 8.0)))
    thr = int(min(belt_thr + 22.0, crop_thr) if frame_med < 35.0 else crop_thr)
    mask = ((blur_gray >= thr) & (hsv[:, :, 1] < 165)).astype(np.uint8) * 255
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k, iterations=2)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return False
    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    box_area = float(max(bw * bh, 1))
    fill = area / box_area
    peri = float(cv2.arcLength(contour, True))
    circ = 0.0 if peri <= 1.0 else (4.0 * 3.14159265 * area) / (peri * peri)
    # Require a genuine smooth oval egg shape (reject hands, boxy objects, jagged belt noise).
    min_circ = 0.38 if white_shell else 0.44
    min_fill = 0.36 if white_shell else 0.40
    if circ < min_circ or fill < min_fill:
        return False
    # Reject hands / fingers reaching in from the frame border (YCrCb skin chrominance).
    touches_edge = (x1 <= 3 or y1 <= 3 or x2 >= w - 3 or y2 >= h - 3)
    ycrcb = cv2.cvtColor(crop, cv2.COLOR_BGR2YCrCb)
    cr = ycrcb[:, :, 1]
    cb = ycrcb[:, :, 2]
    skin_frac = float(
        ((cr >= 138) & (cr <= 173) & (cb >= 77) & (cb <= 127) & (hsv[:, :, 1] >= 42)).mean()
    )
    if (touches_edge and skin_frac > 0.42) or (skin_frac > 0.58 and circ < 0.66):
        return False
    # Pass full frame (w, h), NOT bbox (bw, bh) — an oval fills ~78% of its own bbox,
    # which always tripped _contour_is_egg's `area > 0.55 * crop_area` frame-fill guard!
    if not _contour_is_egg(contour, w, h):
        return False
    lap = float(cv2.Laplacian(cv2.GaussianBlur(gray, (3, 3), 0), cv2.CV_64F).var())
    if lap > 420.0 and circ < 0.52 and not white_shell:
        return False
    return True


def _is_trackable_egg(frame, box, *, strict: bool = True) -> bool:
    """Single gate: track/SCAN eggs only — never hands, tools, wood, metal, glare."""
    if frame is None or box is None:
        return False
    if _box_is_fixture_not_egg(frame, box) or _box_is_metal_or_belt(frame, box):
        return False
    if _box_is_wood_board(frame, box):
        return False
    shell_min = 0.32 if strict else 0.20
    if not _box_is_egg_shell(frame, box, min_shell=shell_min):
        return False
    if not _box_is_real_egg(frame, box):
        return False
    if strict and not _box_looks_like_egg(frame, box):
        return False
    return True


def _detect_bright_oval_eggs(frame) -> list[tuple[int, int, int, int]]:
    """Lock a white/cream egg only — never metal horns / wood corners / fixtures."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return []
    h, w = frame.shape[:2]
    # Strip salt-and-pepper sensor grain before gray/HSV thresholding so empty-belt noise never forms blobs.
    clean_frame = cv2.medianBlur(frame, 3)
    gray = cv2.GaussianBlur(cv2.cvtColor(clean_frame, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    med = float(np.median(gray))
    frame_area = float(max(w * h, 1))
    scored: list[tuple[float, tuple[int, int, int, int]]] = []
    if med < 80.0:
        # Dark empty pad must not invent ovals — require a clearly brighter oval shell blob.
        thresholds = sorted({
            int(max(52, med + 32)),
            int(max(72, med + 44)),
            int(max(92, med + 56)),
            int(min(175, max(118, med + 72))),
        })
        min_glow = 58.0 if med < 35.0 else 78.0
        min_pale = 0.25
        min_circ = 0.36
        min_extent = 0.38
    else:
        thresholds = sorted({
            int(max(75, med + 12)),
            int(max(95, med + 22)),
            int(max(115, med + 32)),
            145,
            170,
        })
        min_glow = 80.0
        min_pale = 0.22
        min_circ = 0.36
        min_extent = 0.38
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    # Gray thresholds + pale HSV on grain-filtered frame (CLAHE often wrecks gray-only circularity).
    hsv_full = cv2.cvtColor(clean_frame, cv2.COLOR_BGR2HSV)
    # White shell: low sat; V floor relative so washed eggs still mask.
    pale_v_floor = int(max(40, min(120, med - 5 if med >= 90 else med + 12)))
    pale_mask = (
        ((hsv_full[:, :, 1] < 165) & (hsv_full[:, :, 2] > pale_v_floor)).astype(np.uint8)
        * 255
    )
    # Extra white-shell mask (very low chroma).
    white_mask = (
        ((hsv_full[:, :, 1] < 70) & (hsv_full[:, :, 2] > max(65, pale_v_floor - 10))).astype(
            np.uint8
        )
        * 255
    )
    mask_sets: list[np.ndarray] = []
    for thr in thresholds:
        mask_sets.append((gray >= thr).astype(np.uint8) * 255)
    mask_sets.append(pale_mask)
    mask_sets.append(white_mask)
    mask_sets.append(cv2.bitwise_or(pale_mask, white_mask))
    for mask in mask_sets:
        # Kill left rail only — keep more top FOV (eggs often sit high).
        mask[:, : max(2, int(w * 0.05))] = 0
        mask[: max(2, int(h * 0.04)), :] = 0
        mask[: max(2, int(h * 0.18)), int(w * 0.78) :] = 0
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # Soft QVGA JPEG (GC2145) is blurrier / smaller — lower floors or SCAN never starts.
        soft_cam = max(w, h) <= 400
        min_area_frac = 0.008 if soft_cam else 0.012
        min_px = 10 if soft_cam else 14
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < min_area_frac * frame_area or area > 0.85 * frame_area:
                continue
            x, y, bw, bh = cv2.boundingRect(contour)
            if bw < min_px or bh < min_px:
                continue
            short, long = float(min(bw, bh)), float(max(bw, bh))
            asp = long / max(short, 1.0)
            if asp < 0.95 or asp > 2.45:
                continue
            if bw >= 2.0 * bh and bh < 0.22 * h:
                continue  # wood band
            if bh >= 2.2 * bw and bw < 0.22 * w:
                continue  # metal post
            if y <= max(2, int(0.04 * h)) and bw > 0.32 * w:
                continue
            # Close-up eggs OK; belt glare strips are not.
            if bw > 0.70 * w:
                continue
            peri = cv2.arcLength(contour, True)
            if peri <= 0:
                continue
            circ = (4.0 * np.pi * area) / (peri * peri)
            extent = area / float(max(bw * bh, 1))
            # Soft JPEG oval: still require a real filled shell, not a belt speck.
            solid_egg = (
                extent >= (0.40 if soft_cam else 0.48)
                and 1.05 <= asp <= 2.05
                and 0.04 <= (area / frame_area) <= 0.42
            )
            circ_floor = (min_circ * 0.85) if soft_cam else min_circ
            if circ < circ_floor and not (solid_egg and circ >= (0.12 if soft_cam else 0.16)):
                continue
            if extent < (min_extent * 0.85 if soft_cam else min_extent):
                continue
            # Fit whole-egg ellipse/hull — boundingRect alone clips the shell.
            box = _whole_egg_box_from_contour(
                contour, ox=0, oy=0, frame_w=w, frame_h=h,
            )
            if box is None:
                pad = max(4, int(0.16 * max(bw, bh)))
                box = (
                    max(0, x - pad),
                    max(0, y - pad),
                    min(w, x + bw + pad),
                    min(h, y + bh + pad),
                )
            box = _grow_box_to_whole_egg(frame, box)
            # White shell often fails strict real_egg under wash — allow looks_like.
            ok_egg = _box_is_real_egg(frame, box) or (
                not _box_is_fixture_not_egg(frame, box)
                and not _box_is_metal_or_belt(frame, box)
                and _box_looks_like_egg(frame, box)
            )
            if not ok_egg:
                continue
            bx1, by1, bx2, by2 = box
            roi = gray[by1:by2, bx1:bx2]
            if roi.size == 0:
                continue
            glow = float(np.mean(roi))
            if glow < min_glow:
                continue
            hsv = cv2.cvtColor(frame[by1:by2, bx1:bx2], cv2.COLOR_BGR2HSV)
            pale = float(
                ((hsv[:, :, 1] < 165) & (hsv[:, :, 2] > 50)).mean()
            )
            brown = float(
                ((hsv[:, :, 0] >= 5) & (hsv[:, :, 0] <= 45)
                 & (hsv[:, :, 1] > 12) & (hsv[:, :, 2] > 35)).mean()
            )
            shell = pale + brown
            if shell < min_pale:
                continue
            score = (glow ** 1.1) * (max(circ, 0.12) ** 1.6) * max(shell, 0.08) * min(
                area / frame_area, 0.20
            )
            if 1.0 <= asp <= 1.95:
                score *= 1.4
            if solid_egg:
                score *= 1.25
            if by1 <= 2:
                score *= 0.20
            scored.append((score, box))
    if not scored:
        return []
    scored.sort(key=lambda t: t[0], reverse=True)
    return [scored[0][1]]


def _detect_closeup_egg_fallback(frame) -> list[tuple[int, int, int, int]]:
    """Last-resort lock for a large egg filling the FOV (dirty/close-up).

    Strict gates were returning detect=0 while Live Camera clearly showed an egg.
    """
    if frame is None or getattr(frame, 'size', 0) == 0:
        return []
    h, w = frame.shape[:2]
    frame_area = float(max(w * h, 1))
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    med = float(np.median(gray))
    # Very dark tunnel JPEGs need a low floor or close-up eggs vanish.
    if med < 28.0:
        thr = int(max(28.0, min(120.0, med + 14.0)))
        min_area_frac = 0.035
        min_side = 22
        min_circ = 0.12
    else:
        thr = int(max(50.0, min(160.0, med + 22.0)))
        min_area_frac = 0.06
        min_side = 28
        min_circ = 0.18
    mask = (gray >= thr).astype(np.uint8) * 255
    # Ignore thin edge rails only.
    mask[:, : max(1, int(w * 0.03))] = 0
    mask[:, min(w - 1, int(w * 0.97)) :] = 0
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k, iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    best_score = -1.0
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < min_area_frac * frame_area or area > 0.88 * frame_area:
            continue
        x, y, bw, bh = cv2.boundingRect(contour)
        if bw < min_side or bh < min_side:
            continue
        asp = max(bw, bh) / float(max(min(bw, bh), 1))
        if asp < 1.0 or asp > 2.4:
            continue
        peri = float(cv2.arcLength(contour, True))
        circ = 0.0 if peri <= 1.0 else (4.0 * 3.14159 * area) / (peri * peri)
        if circ < min_circ:
            continue
        box = (x, y, x + bw, y + bh)
        if _box_is_metal_or_belt(frame, box):
            continue
        roi = gray[y : y + bh, x : x + bw]
        glow = float(np.mean(roi)) if roi.size else 0.0
        if glow < max(55.0, med + 12.0):
            continue
        # Prefer centered bright blobs (egg on belt).
        cx = x + bw * 0.5
        cy = y + bh * 0.5
        center_bonus = 1.0 + (1.0 - abs(cx / w - 0.5)) + (1.0 - abs(cy / h - 0.5))
        score = glow * circ * center_bonus * min(area / frame_area, 0.5)
        if score > best_score:
            best_score = score
            best = box
    if best is None:
        return []
    try:
        best = _grow_box_to_whole_egg(frame, best)
    except Exception:
        pass
    if not _box_is_real_egg(frame, best):
        return []  # close-up fallback still must be a real egg oval
    return [tuple(int(v) for v in best)]


def _detect_egg_boxes(frame) -> list[tuple[int, int, int, int]]:
    """At most one real egg — never fixtures / metal / empty belt."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return []
    # Lift dark tunnel only. Gate on RAW first; fall back to boosted for night JPEGs.
    work = _boost_for_detect(frame)

    def _accept(box, *, gate_frame) -> bool:
        if box is None:
            return False
        if _box_is_real_egg(gate_frame, box):
            return True
        if (
            not _box_is_fixture_not_egg(gate_frame, box)
            and not _box_is_metal_or_belt(gate_frame, box)
            and _box_looks_like_egg(gate_frame, box)
        ):
            return True
        return False

    for cand_frame in (work, frame):
        bright = _detect_bright_oval_eggs(cand_frame)
        if bright:
            box = bright[0]
            # Dirty/crack marks can fail looks_like — real_egg is enough to lock.
            if _accept(box, gate_frame=frame) or _accept(box, gate_frame=work):
                return [box]
        x0, y0, x1, y1 = _belt_roi(cand_frame)
        for box in _detect_egg_boxes_in_roi(cand_frame, x0, y0, x1, y1):
            if _accept(box, gate_frame=frame) or _accept(box, gate_frame=work):
                return [box]
    # Close-up / dirty / marked egg that failed strict oval.
    for cand_frame in (work, frame):
        fb = _detect_closeup_egg_fallback(cand_frame)
        if not fb:
            continue
        box = fb[0]
        if _box_is_fixture_not_egg(frame, box) and _box_is_fixture_not_egg(work, box):
            continue
        if _box_is_metal_or_belt(frame, box) and _box_is_metal_or_belt(work, box):
            continue
        if _accept(box, gate_frame=frame) or _accept(box, gate_frame=work):
            return [box]
    return []


def _search_egg_near(frame, prev_box) -> list[tuple[int, int, int, int]]:
    """Re-find a moving egg around the predicted next box (last box + velocity)."""
    if frame is None or prev_box is None:
        return []
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in prev_box]
    with _track_lock:
        vx = float(_track.get('vx') or 0.0)
        vy = float(_track.get('vy') or 0.0)
    # Search where the egg is going, not only where it was.
    x1, x2 = x1 + vx, x2 + vx
    y1, y2 = y1 + vy, y2 + vy
    bw = max(20.0, x2 - x1)
    bh = max(20.0, y2 - y1)
    # Extra pad grows with speed so fast belt motion still hits.
    speed = (vx * vx + vy * vy) ** 0.5
    pad_scale = TRACK_SEARCH_PAD + min(1.4, speed / 45.0)
    pad_x = bw * pad_scale + abs(vx) * 2.2
    pad_y = bh * pad_scale + abs(vy) * 2.2
    # Keep top open — close-up eggs often sit high in the frame.
    sx0 = max(0, int(x1 - pad_x))
    sy0 = max(int(h * 0.04), int(y1 - pad_y))
    sx1 = min(w, int(x2 + pad_x))
    sy1 = min(h, int(y2 + pad_y))
    return _detect_egg_boxes_in_roi(frame, sx0, sy0, sx1, sy1)


def _merge_track_candidates(fresh, near) -> list:
    """Combine full-ROI and near-search boxes; prefer near matches for a live track."""
    merged: list = []
    seen = []
    for box in list(near) + list(fresh):
        cx, cy = _box_center(box)
        dup = False
        for sx, sy in seen:
            if (cx - sx) ** 2 + (cy - sy) ** 2 < 28.0 ** 2:
                dup = True
                break
        if dup:
            continue
        seen.append((cx, cy))
        merged.append(box)
    return merged[:4]


def _box_is_wood_board(frame, box) -> bool:
    """True for empty wooden/metal deck fill — grainy flat field, not a smooth egg."""
    if frame is None or box is None:
        return True
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 16 or bh < 16:
        return True
    frac = (bw * bh) / float(max(w * h, 1))
    # Whole-board fill only — close-up eggs can be large in frame.
    if frac > 0.78:
        return True
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return True
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    lap = float(cv2.Laplacian(blur, cv2.CV_64F).var())
    # Egg on dark belt: pale oval, darker surround. Flat board: same tone outside.
    pad = int(max(8, 0.22 * max(bw, bh)))
    sx0, sy0 = max(0, x1 - pad), max(0, y1 - pad)
    sx1, sy1 = min(w, x2 + pad), min(h, y2 + pad)
    ring = frame[sy0:sy1, sx0:sx1]
    if ring.size == 0:
        return True
    ring_g = cv2.cvtColor(ring, cv2.COLOR_BGR2GRAY)
    mask = np.ones(ring_g.shape, np.uint8)
    mask[y1 - sy0:y2 - sy0, x1 - sx0:x2 - sx0] = 0
    if int(mask.sum()) < 80:
        return False
    inside_m = float(np.mean(gray))
    ring_m = float(np.mean(ring_g[mask > 0]))
    contrast = inside_m - ring_m
    # Under LED bloom the belt also brightens — allow lower egg/belt contrast.
    min_contrast = 10.0 if inside_m >= 200.0 else (14.0 if inside_m >= 160.0 else 18.0)
    if contrast < min_contrast:
        return True  # no bright-on-dark egg contrast → empty pad / board
    # Dirt / crack ink raises Laplacian — do NOT reject a bright oval on dark belt.
    if contrast >= 28.0 and inside_m >= max(70.0, ring_m + 20.0):
        return False
    # Soft JPEG egg is smooth; pad wrinkles and wood grain are busy.
    if lap > 90.0 and contrast < max(36.0, min_contrast + 16.0):
        return True
    if lap > 160.0 and contrast < max(50.0, min_contrast + 28.0):
        return True
    return False


def _box_looks_like_egg(frame, box) -> bool:
    """Confirm a detector box is an egg oval — reject metal posts / wood / tools."""
    if frame is None or box is None:
        return False
    if _box_is_wood_board(frame, box):
        return False
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1 = max(0, min(w - 2, x1))
    y1 = max(0, min(h - 2, y1))
    x2 = max(x1 + 2, min(w - 1, x2))
    y2 = max(y1 + 2, min(h - 1, y2))
    bw = x2 - x1
    bh = y2 - y1
    frac = (bw * bh) / float(max(w * h, 1))
    # Support any-size egg (Small ~1.2% up to close-up Jumbo ~62%); reject specks & giant objects.
    if frac < 0.012 or frac > 0.62:
        return False
    aspect = max(bw, bh) / float(max(min(bw, bh), 1))
    # Genuine egg oval aspect ratio only (reject hands, sticks, bars).
    if aspect < 1.0 or aspect > 1.95:
        return False
    roi = frame[y1:y2, x1:x2]
    if roi.size == 0:
        return False
    gray_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    mean_v = float(np.mean(gray_roi))
    frame_med = float(np.median(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))
    min_mean = 56.0 if frame_med < 35.0 else 76.0
    if mean_v < max(min_mean, frame_med + 18.0):
        return False  # egg shell is bright vs dark empty pad
    hsv_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    pale_frac = float(
        ((hsv_roi[:, :, 1] < 135) & (hsv_roi[:, :, 2] > 65)).mean()
    )
    white_shell = pale_frac >= 0.35 and mean_v >= 66.0
    mask = _egg_color_mask(roi)
    egg_px = cv2.countNonZero(mask)
    min_fill = 0.25 if white_shell else 0.32
    if egg_px < min_fill * roi.shape[0] * roi.shape[1]:
        return False
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return False
    best = max(contours, key=cv2.contourArea)
    # Pass full frame (w, h), NOT bbox (roi.shape[1], roi.shape[0]).
    if not _contour_is_egg(best, w, h):
        return False
    best_area = float(cv2.contourArea(best))
    min_blob = 0.30 if white_shell else 0.38
    if best_area < min_blob * float(max(bw * bh, 1)):
        return False
    return True


def _box_is_egg_shell(frame, box, min_shell: float = 0.20) -> bool:
    """True for pale/brown egg shell — not wood, metal, or belt glare."""
    if frame is None or box is None:
        return False
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return False
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    if cx < w * _zoom_u(0.04) or cx > w * _zoom_u(0.98) or cy < h * 0.03:
        return False
    frac = ((x2 - x1) * (y2 - y1)) / float(max(w * h, 1))
    if frac < 0.005 or frac > 0.88:
        return False
    # Only treat near-full-frame deck fill as wood — small egg boxes sit on wood OK.
    if frac > 0.45 and _box_is_wood_board(frame, box):
        return False
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    mean_g = float(np.mean(gray))
    if mean_g < 55.0:
        return False  # must be bright shell, not dark empty pad
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # Soft JPEG: don't re-run the full egg mask (fill collapses). Use HSV stats.
    ss = hsv[:, :, 1].astype(np.float32)
    vv = hsv[:, :, 2].astype(np.float32)
    hh = hsv[:, :, 0]
    # White shell: low sat + mid/high V (allow softer V under against-light).
    pale = float(((ss < 155.0) & (vv > 70.0)).mean())
    white = float(((ss < 70.0) & (vv > 85.0)).mean())
    brown = float(((hh >= 3) & (hh <= 40) & (ss > 8.0) & (ss < 210.0) & (vv > 45.0)).mean())
    red = float((((hh < 8) | (hh > 165)) & (ss > 120.0)).mean())
    wood = float(((hh >= 8) & (hh <= 40) & (ss > 60.0) & (vv > 60.0) & (vv < 195.0)).mean())
    if red > 0.22 or (wood > 0.45 and pale < 0.25):
        return False
    # Bright / white shell on belt — count even if brown band is empty.
    if mean_g >= 100.0 and (pale + brown >= max(0.06, min_shell * 0.4) or white >= 0.22):
        return True
    if white >= 0.35 and mean_g >= 85.0:
        return True
    return (pale + brown) >= min_shell


def _box_center(box) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _iou(a, b) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(1.0, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1.0, (bx2 - bx1) * (by2 - by1))
    return inter / (area_a + area_b - inter)


def _pick_track_box(cands, prev):
    if not cands:
        return None
    if prev is None:
        return max(cands, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    px, py = _box_center(prev)
    # Predict next center from last velocity so a moving egg stays locked.
    with _track_lock:
        pred_x = px + float(_track.get('vx') or 0.0)
        pred_y = py + float(_track.get('vy') or 0.0)
    best = None
    best_score = 1e18
    for box in cands:
        cx, cy = _box_center(box)
        dist = (cx - pred_x) ** 2 + (cy - pred_y) ** 2
        iou = _iou(prev, box)
        # Moving eggs: accept larger jumps if IoU still overlaps predicted path.
        if dist > TRACK_MATCH_PX ** 2 and iou < 0.015:
            continue
        score = dist - 8000.0 * iou
        if score < best_score:
            best_score = score
            best = box
    return best


def _update_tracker(cands, keep: bool = False, frame=None):
    """Follow one egg. keep=True coasts the box when the detector briefly misses."""
    with _track_lock:
        prev = _track['box']
        # Drop a stuck metal/belt track immediately.
        if prev is not None and frame is not None and _box_is_metal_or_belt(frame, prev):
            _track['box'] = None
            _track['confirmed'] = False
            _track['miss'] = 0
            _track['vx'] = _track['vy'] = 0.0
            prev = None
        # Never adopt metal/belt candidates.
        cands = [
            b for b in (cands or [])
            if frame is None or not _box_is_metal_or_belt(frame, b)
        ]
        picked = _pick_track_box(cands, prev)
        if picked is None:
            _track['miss'] += 1
            if keep and prev is not None and _track['miss'] <= TRACK_MISS_MAX:
                # Coast with velocity — keep oval on through detector blinks.
                vx = float(_track.get('vx') or 0.0) * TRACK_COAST_DECAY
                vy = float(_track.get('vy') or 0.0) * TRACK_COAST_DECAY
                _track['vx'], _track['vy'] = vx, vy
                _track['box'] = (
                    prev[0] + vx, prev[1] + vy,
                    prev[2] + vx, prev[3] + vy,
                )
                _track['confirmed'] = True
                return _track['box'], _track['id']
            if _track['miss'] >= TRACK_MISS_MAX:
                _track['box'] = None
                _track['confirmed'] = False
                _track['vx'] = _track['vy'] = 0.0
            return _track['box'], _track['id']
        # Fit whole-egg rim on new lock + every 2nd hit so Small/Medium/Large/Jumbo stay tightly fitted.
        do_grow = prev is None or (int(_track.get('id') or 0) + int(_raw_seq or 0)) % 2 == 0
        if frame is not None and do_grow:
            try:
                picked = _grow_box_to_whole_egg(frame, picked)
            except Exception:
                pass
        if prev is None:
            _track['id'] += 1
            _track['box'] = tuple(float(v) for v in picked)
            _track['vx'] = _track['vy'] = 0.0
            _track['confirmed'] = True
        else:
            pcx, pcy = _box_center(prev)
            ncx, ncy = _box_center(picked)
            # Follow conveyor / rolling motion quickly — lag here = Live pan lag.
            _track['vx'] = 0.20 * float(_track.get('vx') or 0.0) + 0.80 * (ncx - pcx)
            _track['vy'] = 0.20 * float(_track.get('vy') or 0.0) + 0.80 * (ncy - pcy)
            speed = (
                float(_track.get('vx') or 0.0) ** 2
                + float(_track.get('vy') or 0.0) ** 2
            ) ** 0.5
            # Rolling / fast belt: almost snap to the new detect.
            if speed >= 5.0:
                alpha = 0.02
            elif speed >= 2.5:
                alpha = 0.06
            else:
                alpha = 0.16
            blended = tuple(
                alpha * old + (1.0 - alpha) * new
                for old, new in zip(prev, picked)
            )
            _track['box'] = blended
            _track['confirmed'] = True
        _track['miss'] = 0
        return _track['box'], _track['id']


def _clear_tracker() -> None:
    with _track_lock:
        _track['box'] = None
        _track['miss'] = 0
        _track['vx'] = _track['vy'] = 0.0
        _track['confirmed'] = False


def _draw_tracker(vis, box, color) -> None:
    """Tight fitted tracker rectangle matching the egg bounding box."""
    h, w = vis.shape[:2]
    x1 = max(0, min(w - 2, int(round(float(box[0])))))
    y1 = max(0, min(h - 2, int(round(float(box[1])))))
    x2 = max(x1 + 2, min(w - 1, int(round(float(box[2])))))
    y2 = max(y1 + 2, min(h - 1, int(round(float(box[3])))))
    cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)
    # Crisp corner ticks so the fitted box stands out clearly while scanning.
    clen = max(6, min(16, min(x2 - x1, y2 - y1) // 4))
    cv2.line(vis, (x1, y1), (x1 + clen, y1), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x1, y1), (x1, y1 + clen), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x2, y1), (x2 - clen, y1), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x2, y1), (x2, y1 + clen), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x1, y2), (x1 + clen, y2), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x1, y2), (x1, y2 - clen), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x2, y2), (x2 - clen, y2), color, 3, cv2.LINE_AA)
    cv2.line(vis, (x2, y2), (x2, y2 - clen), color, 3, cv2.LINE_AA)


def _tight_egg_poly_bgr(frame, box) -> list | None:
    """Roboflow-style tight shell outline from the pixels on screen (full frame)."""
    if frame is None or getattr(frame, 'size', 0) == 0 or box is None:
        return None
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    # Small pad so contour can sit on the true shell edge.
    pad = int(max(3, 0.06 * max(bw, bh)))
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(w - 1, x2 + pad), min(h - 1, y2 + pad)
    if x2 - x1 < 12 or y2 - y1 < 12:
        return None
    roi = frame[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    # White egg on dark belt — keep the brighter blob as foreground.
    thr = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    mean_on = float(np.mean(gray[thr > 0])) if np.any(thr > 0) else 0.0
    mean_off = float(np.mean(gray[thr == 0])) if np.any(thr == 0) else 255.0
    if mean_on < mean_off:
        thr = cv2.bitwise_not(thr)
    thr = cv2.morphologyEx(thr, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)
    thr = cv2.morphologyEx(thr, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(thr, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return None
    roi_area = float((x2 - x1) * (y2 - y1))
    best = None
    best_area = 0.0
    for c in cnts:
        area = float(cv2.contourArea(c))
        if area < max(80.0, roi_area * 0.08) or area > roi_area * 0.98:
            continue
        if area > best_area:
            best_area = area
            best = c
    if best is None:
        best = max(cnts, key=cv2.contourArea)
        best_area = float(cv2.contourArea(best))
        if best_area < 60:
            return None
    # Smooth outline — keep enough points to hug the shell (not a big circle).
    eps = 0.006 * cv2.arcLength(best, True)
    approx = cv2.approxPolyDP(best, max(0.8, eps), True)
    if len(approx) < 5 and best_area >= 100:
        # Fitted ellipse contour when polygon is too coarse.
        if len(best) >= 5:
            try:
                ell = cv2.fitEllipse(best)
                ell_pts = cv2.ellipse2Poly(
                    (int(round(ell[0][0])), int(round(ell[0][1]))),
                    (max(1, int(round(ell[1][0] * 0.48))), max(1, int(round(ell[1][1] * 0.48)))),
                    int(round(ell[2])),
                    0, 360, 6,
                )
                approx = ell_pts.reshape(-1, 1, 2)
            except Exception:
                pass
    poly = []
    for p in approx.reshape(-1, 2):
        poly.append([int(p[0] + x1), int(p[1] + y1)])
    return poly if len(poly) >= 3 else None


def _frame_looks_like_egg(frame) -> bool:
    return bool(_detect_egg_boxes(frame))


def frame_has_egg(frame) -> bool:
    global _egg_seen_streak
    if _frame_looks_like_egg(frame):
        _egg_seen_streak = min(4, _egg_seen_streak + 1)
    else:
        _egg_seen_streak = max(0, _egg_seen_streak - 1)
    return _egg_seen_streak >= 2


def _model_says_egg(scores: dict | None, model_label: str) -> bool:
    """True when the classifier names an egg class (Clean/Crack/Dirty)."""
    scores = scores or {}
    good, crack, dirty = _score_buckets(scores)
    egg_best = max(good, crack, dirty)
    empty = _empty_score(scores)
    cat = counting_category(model_label)
    if empty >= egg_best + 20.0 and empty >= 60.0:
        return False
    if cat in ('goodEggs', 'crackedEggs', 'dirtyEggs'):
        return True
    return egg_best >= 48.0 and egg_best >= empty + 5.0


def _usable_boxes(boxes, frame) -> list[tuple[int, int, int, int]]:
    if frame is None or getattr(frame, 'size', 0) == 0:
        return []
    h, w = frame.shape[:2]
    area = float(max(w * h, 1))
    out: list[tuple[int, int, int, int]] = []
    for box in boxes or []:
        x1, y1, x2, y2 = (int(box[0]), int(box[1]), int(box[2]), int(box[3]))
        bw = max(0, x2 - x1)
        bh = max(0, y2 - y1)
        frac = (bw * bh) / area
        if frac < 0.02 or frac > 0.55:
            continue
        cand = (x1, y1, x2, y2)
        if not _box_looks_like_egg(frame, cand):
            continue
        out.append(cand)
    return out


def _fallback_track_box(frame) -> tuple[int, int, int, int]:
    h, w = frame.shape[:2]
    return (int(w * 0.30), int(h * 0.22), int(w * 0.70), int(h * 0.78))


def egg_is_present(frame, scores: dict | None, boxes, model_label: str, shaped=None) -> bool:
    """Real egg oval on the belt only — never weight, servo, wood, or hands."""
    shape_ok = bool(shaped) if shaped is not None else bool(_detect_egg_boxes(frame))
    rf_ok = any(
        _box_looks_like_egg(frame, box) and _box_is_egg_shell(frame, box)
        for box in (boxes or [])
    )
    model_ok = _model_says_egg(scores, model_label)
    if not model_ok:
        return False
    return shape_ok or rf_ok


def pick_quality(
    scores: dict | None,
    seen_egg: bool = True,
    model_label: str = '',
) -> tuple[str, float]:
    """Camera: Crack / Dirty / Clean when an egg is confirmed. Else Empty."""
    global _empty_dirty_ema
    scores = scores or {}
    good, crack, dirty = _score_buckets(scores)
    empty = _empty_score(scores)
    cat = counting_category(model_label)

    if not seen_egg:
        with _empty_dirty_lock:
            _empty_dirty_ema = (0.85 * _empty_dirty_ema) + (0.15 * dirty)
        return 'Empty Model', 0.0

    # If Empty wins clearly, do not invent Clean on a non-egg.
    if empty >= max(good, crack, dirty) + 15.0 and empty >= 55.0:
        return 'Empty Model', 0.0

    # Prefer explicit model label when it already named a defect.
    if cat == 'crackedEggs' and crack >= CRACK_SCORE_MIN:
        return 'Crack Egg', crack
    if cat == 'dirtyEggs' and dirty >= DIRTY_SCORE_MIN:
        return 'Dirty Egg', dirty

    # Crack / Dirty must beat Clean — never fold Dirty into Clean.
    if crack >= CRACK_SCORE_MIN and crack >= dirty and crack >= good + 8.0:
        return 'Crack Egg', crack
    if dirty >= DIRTY_SCORE_MIN and dirty >= crack and dirty >= good + 8.0:
        return 'Dirty Egg', dirty
    if good >= 55.0 and good >= crack + 8.0 and good >= dirty + 8.0:
        return 'Clean Egg', good
    return 'Empty Model', 0.0


_last_count_at = 0.0
_last_seen_egg = False
_egg_in_view = False
# 1 frame is enough on a moving belt (blur often resets a longer streak).
# Require 3 consecutive confirmed egg frames before starting a NEW scan (kills camera noise on empty belt).
EGG_CONFIRM_FRAMES = max(1, int(os.environ.get('EGG_CONFIRM_FRAMES', '3')))
_classify_tick = 0
# Missed detect frames before treating the egg as gone (motion blur needs room).
EGG_LOST_GRACE = int(os.environ.get('EGG_LOST_GRACE', '8'))
_egg_streak = 0
_egg_lost = 0
# One camera count per FOV visit — track flicker must not open a second record.
_fov_egg_committed = False
_fov_visit_active = False  # True from egg enter → until egg fully leaves FOV
# Hard 1-detection lock: True after grade until FOV is empty long enough.
# Survives ghost-oval clears so a staying egg cannot get SCAN #2.
_one_detection_lock = False
_scan_track_id = 0  # tracker id for the active FOV visit (re-id ≠ new egg)
_scan_anchor_box = None  # last box for THIS egg — jump = next egg → new SCAN
_last_result_box = None  # box at commit — blocks a 2nd SCAN on the same egg
_last_result_at = 0.0
_fov_empty_since = 0.0  # monotonic when egg_visual went false (0 = egg in view)
_ready_for_next_egg = False  # True after result + egg removed — next lock = SCAN
_ghost_hide_log_at = 0.0  # throttle empty-pad hide logs
_fov_unlock_log_at = 0.0  # throttle FOV-clear unlock logs
# Keep eggSeen true for DevKit GATE (HB gaps + belt travel after FOV clear).
_egg_seen_sticky_until = 0.0


def _note_egg_seen_for_gate(seen: bool, hold_sec: float | None = None) -> None:
    global _egg_seen_sticky_until
    if not seen:
        _egg_seen_sticky_until = 0.0
        return
    # Live FOV: short sticky for HB gaps. After commit: GATE_HOLD_SEC travel.
    sec = 2.5 if hold_sec is None else float(hold_sec)
    # Never shorten an active gate-travel latch.
    until = time.monotonic() + max(0.5, sec)
    if until > _egg_seen_sticky_until:
        _egg_seen_sticky_until = until


def _egg_seen_for_gate() -> bool:
    return bool(_egg_in_view) or (time.monotonic() < _egg_seen_sticky_until)
_scan_lock = threading.RLock()
_scan = {
    'start': 0.0,
    'crack': 0.0,
    'dirty': 0.0,
    'dirty_crack': 0.0,
    'good': 0.0,
    'crack_sum': 0.0,
    'dirty_sum': 0.0,
    'dirty_crack_sum': 0.0,
    'good_sum': 0.0,
    'crack_hit': False,
    'dirty_hit': False,
    'decided': '',
    'committed': False,
    'hold_until': 0.0,
    'logged': -1,
    'last_seen': 0.0,
    'hits': 0,
    'misses': 0,
    'crack_n': 0,
    'dirty_n': 0,
    'dirty_crack_n': 0,
    'good_n': 0,
    'shell_crack_n': 0,
    'shell_dirty_n': 0,
    'shell_dirty_crack_n': 0,
    'shell_clean_n': 0,
    'glare_n': 0,
    'glare_sum': 0.0,
    'uncertain_retries': 0,
    'yolo_waited': False,
    'scores_ready': False,
}


# Same egg must stay locked this long after a grade (blocks blink→2nd SCAN).
SAME_EGG_HOLD_SEC = float(os.environ.get('SAME_EGG_HOLD_SEC', '12.0'))
# How long to remember the graded oval so a blink does not start SCAN #2.
SCAN_RESULT_HOLD_SEC = float(
    os.environ.get('SCAN_RESULT_HOLD_SEC', str(SAME_EGG_HOLD_SEC))
)


def _boxes_are_different_eggs(a, b) -> bool:
    """True when two ovals are far/unrelated — a new physical egg on the belt."""
    if a is None or b is None:
        return a is not b
    try:
        iou = _iou(a, b)
        ax, ay = _box_center(a)
        bx, by = _box_center(b)
        dist = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5
        # After FOV clear, a new conveyor egg may sit near the old spot —
        # still treat a clear jump / low overlap as a different egg.
        return iou < 0.12 and dist >= 85.0
    except Exception:
        return True


def _begin_egg_scan(tid: int, box, why: str = 'enter') -> None:
    """Start a fresh 5s SCAN for THIS egg — never reuse the previous egg's votes."""
    global _fov_visit_active, _scan_track_id, _fov_egg_committed, _scan_anchor_box
    global _fov_empty_since, _one_detection_lock
    now = time.monotonic()
    # RULE: 1 detection per egg while it stays in camera — no SCAN #2.
    if _one_detection_lock or _fov_egg_committed:
        _fov_visit_active = True
        _fov_egg_committed = True
        _one_detection_lock = True
        if box is not None:
            _scan_anchor_box = tuple(float(v) for v in box)
        if tid:
            _scan_track_id = int(tid or _scan_track_id or 0)
        print(
            f'[scan] 1 detection/egg lock — hold grade, skip {why}',
            flush=True,
        )
        return
    # Same egg still on the pad after a false FOV blink — do NOT start scan #2.
    # Clean→scale: full SAME_EGG_HOLD. Dirty/Crack: only while reject GATE hold
    # is active — otherwise Dirty→Dirty / Crack→Crack never re-SCAN (needed refresh).
    with _egg_pipe_lock:
        _awaiting_clean = bool(_egg_pipe.get('awaiting_weight'))
    if _awaiting_clean and (
        _last_result_at > 0.0
        and (now - _last_result_at) < SAME_EGG_HOLD_SEC
        and box is not None
        and _last_result_box is not None
        and not _boxes_are_different_eggs(_last_result_box, box)
    ):
        _fov_visit_active = True
        _fov_egg_committed = True
        _one_detection_lock = True
        _scan_track_id = int(tid or _scan_track_id or 0)
        _scan_anchor_box = tuple(float(v) for v in box)
        print(
            f'[scan] same egg still in FOV after result — hold grade, no 2nd SCAN',
            flush=True,
        )
        return
    if (
        (not _awaiting_clean)
        and now < _reject_hold_until
        and _last_result_at > 0.0
        and (now - _last_result_at) < min(SAME_EGG_HOLD_SEC, REJECT_GATE_HOLD_SEC + 0.5)
        and box is not None
        and _last_result_box is not None
        and not _boxes_are_different_eggs(_last_result_box, box)
    ):
        _fov_visit_active = True
        _fov_egg_committed = True
        _one_detection_lock = True
        _scan_track_id = int(tid or _scan_track_id or 0)
        _scan_anchor_box = tuple(float(v) for v in box)
        print(
            f'[scan] same reject egg during GATE hold — no 2nd SCAN yet',
            flush=True,
        )
        return
    _fov_visit_active = True
    _scan_track_id = int(tid or 0)
    _fov_egg_committed = False
    _one_detection_lock = False
    _fov_empty_since = 0.0
    _scan_anchor_box = tuple(float(v) for v in box) if box is not None else None
    _reset_scan()
    # Prior egg's Dirty/Clean peaks must not seed THIS egg's ballot.
    _clear_tf_last(why=f'new-scan-{why}')
    # Clock starts the instant the egg enters — UI shows Scanning 0→5s immediately.
    with _scan_lock:
        _scan['start'] = now
        _scan['logged'] = -1
        _scan['last_seen'] = now
        _scan['scores_ready'] = False
    # Previous egg's scale wait must not hide THIS egg's Scanning HUD.
    with _egg_pipe_lock:
        if _egg_pipe.get('awaiting_weight') and _egg_pipe.get('id'):
            old = str(_egg_pipe.get('id') or '')
            print(
                f'[scan] clear prior weight-wait {old[:8]}... — new egg SCAN',
                flush=True,
            )
            if old:
                _finalize_unweighed(old, reason='next-egg-scan')
            _egg_pipe['awaiting_weight'] = False
            _egg_pipe['id'] = ''
            _egg_pipe['camera'] = ''
            _egg_pipe['category'] = ''
            _egg_pipe['left_fov_at'] = 0.0
    metrics['lastLabel'] = 'Scanning'
    metrics['lastConfidence'] = 1.0
    metrics['status'] = f'Scanning egg 0.0/{SCAN_SEC:.0f}s'
    print(
        f'[scan] egg #{_scan_track_id} {why} — start full {SCAN_SEC:.0f}s SCAN '
        f'(own detection)',
        flush=True,
    )


def _reset_scan() -> None:
    """Clear ballot + timers so the next egg starts a brand-new SCAN."""
    _scan['start'] = 0.0
    _scan['crack'] = 0.0
    _scan['dirty'] = 0.0
    _scan['dirty_crack'] = 0.0
    _scan['good'] = 0.0
    _scan['crack_sum'] = 0.0
    _scan['dirty_sum'] = 0.0
    _scan['dirty_crack_sum'] = 0.0
    _scan['good_sum'] = 0.0
    _scan['crack_hit'] = False
    _scan['dirty_hit'] = False
    _scan['decided'] = ''
    _scan['committed'] = False
    _scan['hold_until'] = 0.0
    _scan['logged'] = -1
    _scan['last_seen'] = 0.0
    _scan['hits'] = 0
    _scan['misses'] = 0
    _scan['crack_n'] = 0
    _scan['dirty_n'] = 0
    _scan['dirty_crack_n'] = 0
    _scan['good_n'] = 0
    _scan['shell_crack_n'] = 0
    _scan['shell_dirty_n'] = 0
    _scan['shell_dirty_crack_n'] = 0
    _scan['shell_clean_n'] = 0
    _scan['glare_n'] = 0
    _scan['glare_sum'] = 0.0
    _scan['uncertain_retries'] = 0
    _scan['yolo_waited'] = False
    _scan['scores_ready'] = False
    _scan['vote_frames'] = 0


def _finish_scan_ballot(*, why: str = 'result') -> None:
    """After grade: wipe scan votes/timers. Result lives on pipe/metrics until next egg.

    Cycle: egg → SCAN → result → reset ballot → (egg leaves / next egg) → new SCAN.
    """
    with _scan_lock:
        _reset_scan()
    print(f'[scan] ballot reset after {why} — ready for next egg SCAN', flush=True)


def _unlock_egg_cycle(*, why: str = 'fov-clear') -> None:
    """Full cycle unlock — next physical egg may begin its own SCAN."""
    global _fov_egg_committed, _one_detection_lock, _fov_visit_active
    global _scan_track_id, _scan_anchor_box, _last_result_box, _last_result_at
    global _fov_empty_since, _ready_for_next_egg
    global _relay_last_dets, _relay_last_predictions, _relay_last_at, _relay_last_verdict
    with _scan_lock:
        _reset_scan()
    with _relay_det_lock:
        _relay_last_dets = []
        _relay_last_predictions = []
        _relay_last_verdict = None
        _relay_last_at = 0.0
    _fov_egg_committed = False
    _one_detection_lock = False
    _fov_visit_active = False
    _scan_track_id = 0
    _scan_anchor_box = None
    _last_result_box = None
    _last_result_at = 0.0
    _fov_empty_since = 0.0
    _ready_for_next_egg = True  # arm: next egg lock must start Scanning
    print(f'[scan] cycle unlock ({why}) — next egg = fresh SCAN', flush=True)


def _lock_no_result(*, why: str = 'empty-model') -> None:
    """Hold No Result on THIS egg — never unlock/re-SCAN until FOV truly clears."""
    global _fov_egg_committed, _one_detection_lock, _fov_visit_active
    global _last_result_box, _last_result_at
    now = time.monotonic()
    with _scan_lock:
        _scan['decided'] = 'No Result'
        _scan['committed'] = True
        _scan['hold_until'] = now + float(SCAN_RESULT_HOLD_SEC)
        _scan['start'] = 0.0
    _fov_visit_active = True
    _fov_egg_committed = True
    _one_detection_lock = True
    if _scan_anchor_box is not None:
        _last_result_box = tuple(float(v) for v in _scan_anchor_box)
        _last_result_at = now
    metrics['lastLabel'] = 'No Result'
    metrics['lastConfidence'] = 0.0
    metrics['status'] = 'No Result — remove egg to scan again'
    print(f'[scan] No Result locked ({why}) — wait until egg leaves FOV', flush=True)


def _scan_active() -> tuple[bool, float]:
    with _scan_lock:
        if _scan['start'] > 0.0 and not _scan['decided']:
            budget = SCAN_SEC + (
                SCAN_YOLO_WAIT_SEC if _scan.get('yolo_waited') else 0.0
            )
            left = max(0.0, budget - (time.monotonic() - _scan['start']))
            return True, round(left, 1)
    return False, 0.0


def _egg_interior(crop, margin: int):
    """Solid egg area (crack gaps filled), pulled in from the rim."""
    mask = _egg_color_mask(crop)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    big = max(cnts, key=cv2.contourArea)
    solid = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(solid, [big], -1, 255, -1)
    k = max(3, int(margin) * 2 + 1)
    pad = k
    solid = cv2.copyMakeBorder(solid, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
    solid = cv2.erode(solid, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return solid[pad:-pad, pad:-pad] > 0


# Thin dark line = crack. Strict — LED shade / JPEG noise was false Crack on Clean.
CRACK_MIN_CONTRAST = float(os.environ.get('CRACK_MIN_CONTRAST', '26.0'))
CRACK_MIN_LEN_FRAC = float(os.environ.get('CRACK_MIN_LEN_FRAC', '0.18'))
CRACK_MIN_ELONG = float(os.environ.get('CRACK_MIN_ELONG', '3.8'))
_crack_dbg_at = 0.0


def _crack_lines(frame, box) -> tuple[bool, float, float]:
    """Find thin dark lines inside the shell. Returns (found, contrast, length_px)."""
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return False, 0.0, 0.0
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 40 or bh < 40:
        return False, 0.0, 0.0
    crop = frame[y1:y2, x1:x2]
    size = float(min(bw, bh))
    k = int(max(3, round(size * 0.035))) | 1
    margin = k // 2 + max(3, int(size * 0.04))
    inside = _egg_interior(crop, margin)
    if inside is None or int(inside.sum()) < 400:
        return False, 0.0, 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # Edge-preserving denoise — Gaussian was wiping hairline cracks.
    gray = cv2.bilateralFilter(gray, 5, 35, 35)
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    # Dark line on a pale egg, or a pale line on a brown egg.
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, se)
    light = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, se)
    resp = np.maximum(dark, light)
    vals = resp[inside].astype(np.float32)
    med = float(np.median(vals))
    mad = float(np.median(np.abs(vals - med))) * 1.4826
    thr = max(CRACK_MIN_CONTRAST, med + 2.9 * mad + 2.0)
    binary = ((resp >= thr) & inside).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 3)
    # How far each pixel is from the shell rim. Marks hugging the rim are edge shading.
    rim = cv2.distanceTransform(cv2.copyMakeBorder(inside.astype(np.uint8), 1, 1, 1, 1,
                                                   cv2.BORDER_CONSTANT, value=0),
                                cv2.DIST_L2, 3)[1:-1, 1:-1]
    # Keep clear of rim shade (LED wash false lines).
    min_rim = max(1.0, size * 0.012)
    best_len = 0.0
    best_con = 0.0
    min_len = max(10.0, size * CRACK_MIN_LEN_FRAC)
    for i in range(1, n):
        area = float(stats[i, cv2.CC_STAT_AREA])
        if area < 10:
            continue
        cw = float(stats[i, cv2.CC_STAT_WIDTH])
        ch = float(stats[i, cv2.CC_STAT_HEIGHT])
        length = float(np.hypot(cw, ch))
        if length < min_len:
            continue
        comp = labels == i
        thick = max(1.0, 2.0 * float(dist[comp].max()))
        # Reject fat shade blobs; keep thin fissures + mild V cracks.
        if thick > max(18.0, size * 0.18):
            continue
        rim_mean = float(rim[comp].mean())
        # Rim-hugging shade out unless the stroke is clearly long.
        if rim_mean < min_rim and length < min_len * 1.55:
            continue
        if length / thick < max(2.4, CRACK_MIN_ELONG - 0.4):
            continue
        con = float(resp[comp].mean())
        if con < CRACK_MIN_CONTRAST * 0.85:
            continue
        if length > best_len:
            best_len, best_con = length, con
    if best_len > 0.0:
        return True, best_con, best_len
    # Fallback: dark stroke on pale shell (L/V cracks YOLO often misses).
    # Soft JPEG lifts crack pixels ~90–130 — use adaptive thr vs shell median.
    shell_med = float(np.median(gray[inside].astype(np.float32)))
    dark_thr = max(65.0, min(125.0, shell_med - 55.0))
    dark = ((gray.astype(np.float32) < dark_thr) & inside).astype(np.uint8)
    dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    for i in range(1, n2):
        area = float(st2[i, cv2.CC_STAT_AREA])
        if area < 28 or area > size * size * 0.14:
            continue
        cw = float(st2[i, cv2.CC_STAT_WIDTH])
        ch = float(st2[i, cv2.CC_STAT_HEIGHT])
        length = float(np.hypot(cw, ch))
        if length < max(14.0, size * 0.14):
            continue
        aspect = max(cw, ch) / max(1.0, min(cw, ch))
        # Need a real stroke — round manure/shade blobs are not cracks.
        if aspect < 1.55 and area < size * 0.55:
            continue
        if float(rim[lab2 == i].mean()) < min_rim and length < max(20.0, size * 0.20):
            continue
        depth = max(0.0, shell_med - float(gray[lab2 == i].mean()))
        if depth < 32.0:
            continue
        return True, max(CRACK_MIN_CONTRAST, depth), length
    return False, 0.0, 0.0


def _find_crack_polyline(frame, box, egg_poly=None) -> list | None:
    """Return a polyline along the actual crack/fissure on the egg shell.

    Aggressive Hough + blackhat search inside the egg so faint hairline cracks
    still get a sky-blue stroke on Live (never a fake center blob).
    """
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return None
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 16 or bh < 16:
        return None
    crop = frame[y1:y2, x1:x2]
    size = float(min(bw, bh))

    # Egg interior mask (prefer provided poly, else CV interior).
    inside_u8 = None
    if egg_poly and len(egg_poly) >= 3:
        full = np.zeros((h, w), dtype=np.uint8)
        cv2.fillPoly(full, [np.array(egg_poly, dtype=np.int32)], 255)
        inside_u8 = full[y1:y2, x1:x2].copy()
        inside_u8 = cv2.erode(inside_u8, np.ones((7, 7), np.uint8), iterations=1)
    if inside_u8 is None or int(np.count_nonzero(inside_u8)) < 120:
        try:
            interior = _egg_interior(crop, max(3, int(size * 0.06)))
        except Exception:
            interior = None
        if interior is not None:
            inside_u8 = (interior.astype(np.uint8) * 255)
    if inside_u8 is None or int(np.count_nonzero(inside_u8)) < 80:
        # Soft ellipse fallback so we still search on-shell.
        inside_u8 = np.zeros((bh, bw), dtype=np.uint8)
        cv2.ellipse(
            inside_u8,
            (bw // 2, bh // 2),
            (max(4, int(bw * 0.38)), max(4, int(bh * 0.38))),
            0, 0, 360, 255, -1,
        )

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 40, 40)
    k = int(max(3, round(size * 0.04))) | 1
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, se)
    edges = cv2.Canny(gray, 18, 70)
    # Boost dark ridges.
    nz = blackhat[inside_u8 > 0]
    if nz.size > 20:
        thr = max(6.0, float(np.percentile(nz, 70)))
        dark = np.zeros_like(gray)
        dark[blackhat >= thr] = 255
    else:
        dark = np.zeros_like(gray)
    shell_med = float(np.median(gray[inside_u8 > 0].astype(np.float32))) if np.any(inside_u8) else 140.0
    dark2 = ((gray.astype(np.float32) < max(50.0, shell_med - 35.0)) & (inside_u8 > 0))
    dark2 = (dark2.astype(np.uint8) * 255)
    comb = cv2.bitwise_or(edges, dark)
    comb = cv2.bitwise_or(comb, dark2)
    comb = cv2.bitwise_and(comb, inside_u8)
    comb = cv2.morphologyEx(comb, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), 1)

    min_len = max(10, int(size * 0.10))
    lines = cv2.HoughLinesP(
        comb, 1, np.pi / 180.0, threshold=max(8, int(size * 0.04)),
        minLineLength=min_len, maxLineGap=max(6, int(size * 0.08)),
    )
    rim = cv2.distanceTransform(
        cv2.copyMakeBorder(inside_u8, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0),
        cv2.DIST_L2, 3,
    )[1:-1, 1:-1]
    best = None
    best_score = -1.0
    if lines is not None:
        for ln in lines:
            a, b, c, d = [int(v) for v in ln[0]]
            # Midpoint must sit inside egg, not on rim shade.
            mx, my = (a + c) // 2, (b + d) // 2
            if mx < 0 or my < 0 or mx >= bw or my >= bh:
                continue
            if inside_u8[my, mx] == 0:
                continue
            if float(rim[my, mx]) < max(1.5, size * 0.02):
                continue
            length = float(np.hypot(c - a, d - b))
            # Prefer darker midpoints (true fissure vs bright glare edge).
            darkness = max(0.0, shell_med - float(gray[my, mx]))
            score = length + darkness * 1.5
            if score > best_score:
                best_score = score
                best = [[a + x1, b + y1], [c + x1, d + y1]]

    if best is not None:
        return best

    # Contour fallback: longest thin dark component inside egg.
    cnts, _ = cv2.findContours(comb, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    best_c = None
    best_len = 0.0
    for c in cnts:
        area = float(cv2.contourArea(c))
        if area < 6 or area > size * size * 0.25:
            continue
        (rw, rh) = cv2.minAreaRect(c)[1]
        long_s, short_s = max(rw, rh), max(1.0, min(rw, rh))
        if long_s < min_len:
            continue
        if long_s / short_s < 1.6 and long_s < min_len * 1.8:
            continue
        if long_s > best_len:
            best_len = long_s
            best_c = c
    if best_c is None:
        return None
    pts = best_c.reshape(-1, 2).astype(np.float32)
    mean = pts.mean(axis=0)
    try:
        _u, _s, vh = np.linalg.svd(pts - mean, full_matrices=False)
        direction = vh[0]
    except Exception:
        direction = np.array([1.0, 0.0], dtype=np.float32)
    proj = (pts - mean) @ direction
    p0 = mean + direction * float(proj.min())
    p1 = mean + direction * float(proj.max())
    return [
        [int(round(p0[0] + x1)), int(round(p0[1] + y1))],
        [int(round(p1[0] + x1)), int(round(p1[1] + y1))],
    ]


def _crack_dent(frame, box) -> tuple[bool, float, float]:
    """Peck / impact crush: dark low-chroma dent (not a manure smear).

    Impact stars often grow an irregular dark patch with radiating fissures —
    allow mild aspect stretch so Dirty YOLO cannot steal real Crush marks.
    """
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return False, 0.0, 0.0
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh = x2 - x1, y2 - y1
    if bw < 40 or bh < 40:
        return False, 0.0, 0.0
    crop = frame[y1:y2, x1:x2]
    size = float(min(bw, bh))
    margin = max(3, int(size * 0.05))
    inside = _egg_interior(crop, margin)
    if inside is None or int(inside.sum()) < 400:
        return False, 0.0, 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 40, 40)
    shell_med = float(np.median(gray[inside].astype(np.float32)))
    # Dent is clearly darker than pale shell; ignore weak shade.
    dent_thr = max(50.0, min(155.0, shell_med - 32.0))
    dark = ((gray.astype(np.float32) < dent_thr) & inside).astype(np.uint8)
    dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    rim = cv2.distanceTransform(
        cv2.copyMakeBorder(inside.astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0),
        cv2.DIST_L2,
        3,
    )[1:-1, 1:-1]
    min_rim = max(0.8, size * 0.015)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    best_area = 0.0
    best_depth = 0.0
    min_area = max(22.0, size * size * 0.003)
    max_area = size * size * 0.18
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # Local edge energy — crush stars have dense fissure edges around the dent.
    edges = cv2.Canny(gray, 40, 120)
    for i in range(1, n):
        area = float(stats[i, cv2.CC_STAT_AREA])
        if area < min_area or area > max_area:
            continue
        cw = float(stats[i, cv2.CC_STAT_WIDTH])
        ch = float(stats[i, cv2.CC_STAT_HEIGHT])
        # Compact peck OR mild star-crush — reject only long manure strokes.
        aspect = max(cw, ch) / max(1.0, min(cw, ch))
        if aspect > 3.6:
            continue
        if max(cw, ch) > size * 0.70:
            continue
        comp = labels == i
        # Allow near-edge dents (pecks often sit toward the rim).
        if float(rim[comp].mean()) < min_rim and area < min_area * 1.4:
            continue
        # Prefer low-chroma dents (hole/shadow) over brown manure blobs.
        sat = float(hsv[:, :, 1][comp].mean())
        if sat > 68.0:
            continue
        depth = max(0.0, shell_med - float(gray[comp].mean()))
        if depth < 22.0:
            continue
        # Dilate dent and require nearby edge energy (star / crush fissures).
        ys, xs = np.where(comp)
        y0 = max(0, int(ys.min()) - 4)
        y1b = min(gray.shape[0], int(ys.max()) + 5)
        x0 = max(0, int(xs.min()) - 4)
        x1b = min(gray.shape[1], int(xs.max()) + 5)
        edge_frac = float((edges[y0:y1b, x0:x1b] > 0).mean())
        if edge_frac < 0.035 and depth < 34.0 and area < min_area * 2.2:
            continue
        score = area + depth * 4.0 + edge_frac * 400.0
        if score > best_area + best_depth * 4.0:
            best_area, best_depth = area, depth
    if best_area > 0.0:
        return True, best_depth, best_area
    return False, 0.0, 0.0


def _structural_crack(frame, box) -> tuple[bool, str, float]:
    """True when dent/impact OR a clear fissure line is present (Crack ≠ Dirty)."""
    try:
        dented, depth, area = _crack_dent(frame, box)
        if dented and depth >= 22.0 and area >= 22.0:
            return True, 'dent', float(depth)
        lined, con, length = _crack_lines(frame, box)
        min_len = max(14.0, CRACK_MIN_LEN_FRAC * 80.0)
        if lined and length >= min_len and con >= CRACK_MIN_CONTRAST * 0.75:
            return True, 'line', float(length)
    except Exception:
        pass
    return False, '', 0.0


def _shell_quality(frame, box) -> str:
    """Smooth shell is clean. Stains are dirty. Line OR dent/hole is a crack.

    Compact dents are checked before dirt — manure-first was stealing peck holes
    to Dirty shell votes, then Clean won when Dirty YOLO stayed soft.
    Thin crack lines still lose to strong brown manure (dirt strokes ≠ cracks).
    """
    global _crack_dbg_at
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return ''
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 - x1 < 24 or y2 - y1 < 24:
        return ''
    crop = frame[y1:y2, x1:x2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = _egg_color_mask(crop)
    inside = cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))) > 0
    if int(inside.sum()) < 150:
        return ''
    vv = hsv[:, :, 2][inside].astype(np.float32)
    ss = hsv[:, :, 1][inside].astype(np.float32)
    mean_v = float(vv.mean())
    med_s = float(np.median(ss))
    dark = float(((vv < mean_v - 35.0) & (vv < 170.0)).mean())
    # Brown/yellow manure smears on white shell (soft JPEG still counts).
    stain = float(((ss > med_s + 18.0) & (ss > 32.0) & (vv > 30.0)).mean())
    hh = hsv[:, :, 0][inside]
    brown_smear = float(
        ((hh >= 5) & (hh <= 50) & (ss > 25.0) & (vv > 35.0) & (vv < 230.0)).mean()
    )
    mottled = float(((vv < mean_v - 28.0) & (vv < 170.0) & (ss > 28.0)).mean())
    dark_stain = float(((vv < mean_v - 40.0) & (vv < 160.0) & (ss > 20.0)).mean())
    dirtish = (
        brown_smear >= 0.16
        or (brown_smear >= 0.11 and stain >= 0.14)
        or (brown_smear >= 0.09 and mottled >= 0.14 and dark >= 0.09)
        or (brown_smear >= 0.08 and dark_stain >= 0.10 and stain >= 0.12)
    )
    bright = float((vv >= 228.0).mean())
    p95_v = float(np.percentile(vv, 95))
    p50_v = float(np.percentile(vv, 50))
    against_light = (
        bright >= 0.12
        or p95_v >= 235.0
        or ((p95_v - p50_v) >= 85.0 and bright >= 0.08)
    )
    # Pale white/cream shell — Clean model path (YOLO Dirty/Crack false-fire ~80/100).
    pale_clean = (
        mean_v >= 140.0
        and med_s <= 55.0
        and brown_smear < 0.12
        and stain < 0.12
        and dark <= 0.14
    )

    def _log_crack(msg: str) -> None:
        # Nested assign needs its own global — else UnboundLocalError kills classify.
        global _crack_dbg_at
        now = time.monotonic()
        if now - _crack_dbg_at > 2.0:
            _crack_dbg_at = now
            print(msg, flush=True)

    # Impact crush / peck first — Dirty YOLO loves crush marks; CV must vote Crack.
    # Only extreme brown manure can veto a proven fissure (safety: Crack > Dirty).
    strong_brown = brown_smear >= 0.16 and stain >= 0.14
    struct, kind, proof = _structural_crack(frame, box)
    extreme_manure = brown_smear >= 0.28 and stain >= 0.22
    if struct and not extreme_manure:
        _log_crack(f'[crack] shell {kind} proof={proof:.0f}')
        return 'crack'

    size_ref = float(min(x2 - x1, y2 - y1))
    if against_light:
        # Under wash: clear brown manure → Dirty; holes still show under LED wash.
        if brown_smear >= 0.14 and (stain >= 0.12 or dark_stain >= 0.08):
            # Still prefer Crack when a dark fissure is visible (crack≠manure).
            cracked_g, contrast_g, length_g = _crack_lines(frame, box)
            min_len_g = max(14.0, size_ref * max(0.12, CRACK_MIN_LEN_FRAC - 0.04))
            min_con_g = max(18.0, CRACK_MIN_CONTRAST - 6.0)
            if (
                cracked_g
                and length_g >= min_len_g
                and contrast_g >= min_con_g
                and dark >= 0.035
                and not (brown_smear >= 0.22 and stain >= 0.18)
            ):
                _log_crack(
                    f'[crack] shell line over dirt (wash) len={length_g:.0f}px '
                    f'contrast={contrast_g:.0f}'
                )
                return 'crack'
            return 'dirty'
        # Crack lines BEFORE pale-clean — wash was skipping bottom-edge fissures.
        cracked_g, contrast_g, length_g = _crack_lines(frame, box)
        min_len_g = max(14.0, size_ref * max(0.12, CRACK_MIN_LEN_FRAC - 0.04))
        min_con_g = max(18.0, CRACK_MIN_CONTRAST - 6.0)
        if cracked_g and length_g >= min_len_g and contrast_g >= min_con_g and dark >= 0.03:
            _log_crack(
                f'[crack] shell line (wash) len={length_g:.0f}px contrast={contrast_g:.0f}'
            )
            return 'crack'
        # Pale washed white with no dirt/dent/line → Clean (not glare→Dirty thrash).
        if pale_clean and not struct:
            return 'clean'
        return 'glare'
    cracked, contrast, length = _crack_lines(frame, box)
    min_len = max(16.0, size_ref * max(0.13, CRACK_MIN_LEN_FRAC - 0.04))
    min_con = max(20.0, CRACK_MIN_CONTRAST - 4.0)
    if cracked and length >= min_len and contrast >= min_con and dark >= 0.03:
        # Strong manure smear can look line-like — only then prefer Dirty.
        if strong_brown and brown_smear >= 0.20 and stain >= 0.16:
            return 'dirty'
        _log_crack(f'[crack] shell line len={length:.0f}px contrast={contrast:.0f}')
        return 'crack'
    if dirtish:
        # Mottled crush without brown manure was stealing to Dirty — recheck.
        if struct:
            _log_crack(f'[crack] shell over dirtish via {kind}')
            return 'crack'
        return 'dirty'
    # Pale clean AFTER dirt/line — never skip a real Crack line for Clean.
    if pale_clean and not dirtish:
        return 'clean'
    if bright < 0.08 and dark <= 0.12 and stain < 0.08 and brown_smear < 0.09 and mottled < 0.10:
        return 'clean'
    return ''


def _apply_shell(scores: dict, shell: str) -> dict:
    """Apply equal false-fire gates via _balanced_eff_scores — no class favored."""
    out = dict(scores or {})
    clean = float(out.get('No Crack Egg', 0.0) or 0.0)
    crack = float(out.get('_dbg_crack_raw', out.get('Crack Egg', 0.0)) or 0.0)
    dirty = float(out.get('_dbg_dirty_raw', out.get('Dirty Egg', 0.0)) or 0.0)
    c_eff, k_eff, d_eff = _balanced_eff_scores(clean, crack, dirty, shell or '')
    out['No Crack Egg'] = c_eff
    out['Crack Egg'] = k_eff
    out['Dirty Egg'] = d_eff
    out['_dbg_dirty_grade'] = d_eff
    return out


def _camera_quality_name(label: str) -> str:
    low = (label or '').lower()
    if ('dirty' in low and 'crack' in low) or 'dirty-crack' in low or 'dirty_crack' in low:
        return 'Dirty-Crack'
    if 'crack' in low and 'no crack' not in low:
        return 'Crack'
    if 'dirty' in low or 'soil' in low or 'stain' in low:
        return 'Dirty'
    if 'clean' in low or 'no crack' in low or 'good' in low:
        return 'Clean'
    return 'Pending'


def _finalize_unweighed(rid: str, *, reason: str = 'timeout') -> None:
    """Close a pending camera row when the scale never reports grams."""
    if not rid:
        return
    changed = False
    for rec in detection_records:
        if str(rec.get('id') or '') != rid:
            continue
        if rec.get('awaitingWeight'):
            rec['awaitingWeight'] = False
            if rec.get('weightGrams') is None:
                rec['sizeClass'] = 'N/A'
            changed = True
        break
    if changed:
        _save_live_detections_bg()
        print(f'[egg] finalized unweighed id={rid[:8]}... ({reason})', flush=True)


def _commit_camera_detection(
    label: str,
    confidence: float | None = None,
) -> str | None:
    """One visible egg → one Firebase record (Clean / Crack / Dirty)."""
    if confidence is None:
        confidence = float(SCAN_RESULT_CONF)
    global _last_count_at, _clean_hold_until, _reject_hold_until, _pending_weight
    global _fov_egg_committed, _last_result_box, _last_result_at, _one_detection_lock
    global _gate_seq
    cat = counting_category(label)
    if cat not in ('goodEggs', 'crackedEggs', 'dirtyEggs'):
        return None
    cam = _camera_quality_name(label)
    now = time.monotonic()
    upgrade_rid = ''
    with _egg_pipe_lock:
        # Same egg still in FOV — never open a second record.
        if _one_detection_lock or _fov_egg_committed:
            old = str(_egg_pipe.get('id') or '')
            prev = str(_egg_pipe.get('camera') or '')
            # Clean→Crack/Dirty: refresh GATE and mutate the SAME board row.
            if cat in ('crackedEggs', 'dirtyEggs'):
                _gate_seq = int(_gate_seq or 0) + 1
                _reject_hold_until = now + REJECT_GATE_HOLD_SEC
                _clean_hold_until = 0.0
                _note_egg_seen_for_gate(True, REJECT_GATE_HOLD_SEC)
                _egg_pipe['camera'] = cam
                _egg_pipe['category'] = cat
                _egg_pipe['awaiting_weight'] = False
                upgrade_rid = old
                print(
                    f'[gate] FOV lock held ({prev or "?"}→{cam}) seq={_gate_seq} — '
                    f'reject cue refreshed for DevKit GATE/QUALITY',
                    flush=True,
                )
            else:
                print(
                    f'[egg] 1 detection/egg — skip duplicate '
                    f'{old[:8] + "..." if old else "(locked)"} '
                    f'({prev or cam})',
                    flush=True,
                )
            _fov_egg_committed = True
            _one_detection_lock = True
            locked_id = old or None
        else:
            locked_id = None
            # Hard cooldown: same-egg flicker only (short).
            if _last_count_at > 0 and (now - _last_count_at) < COUNT_COOLDOWN_SEC:
                print(
                    f'[egg] count cooldown '
                    f'{COUNT_COOLDOWN_SEC - (now - _last_count_at):.1f}s left - skip',
                    flush=True,
                )
                return str(_egg_pipe.get('id') or '') or None
            # Previous Clean still waiting — free pipe, KEEP board awaitingWeight
            # so FIFO pad attach fills the older Clean (do NOT finalize to N/A).
            if _egg_pipe.get('awaiting_weight') and _egg_pipe.get('id'):
                old = str(_egg_pipe.get('id') or '')
                print(
                    f'[egg] next egg camera result — keep pending Clean '
                    f'{old[:8]}... for FIFO scale attach '
                    f'({_egg_pipe.get("camera")})',
                    flush=True,
                )
                _egg_pipe['awaiting_weight'] = False
                _egg_pipe['id'] = ''
                _egg_pipe['camera'] = ''
                _egg_pipe['category'] = ''
            # Non-awaiting stale pipe — close the old row, then allow a new egg.
            if _egg_pipe.get('id') and not _egg_pipe.get('awaiting_weight'):
                old = str(_egg_pipe.get('id') or '')
                if old:
                    _finalize_unweighed(old, reason='stale-pipe')
            rid = uuid.uuid4().hex
            # Clean waits on the scale. Crack/Dirty never block for grams.
            await_w = cat == 'goodEggs'
            _egg_pipe['id'] = rid
            _egg_pipe['camera'] = cam
            _egg_pipe['category'] = cat
            _egg_pipe['awaiting_weight'] = await_w
            _egg_pipe['weighed'] = False
            _egg_pipe['opened_at'] = now
            _egg_pipe['left_fov_at'] = 0.0
            metrics[cat] = int(metrics.get(cat) or 0) + 1
            _last_count_at = now
            _fov_egg_committed = True
            _one_detection_lock = True
            if _scan_anchor_box is not None:
                _last_result_box = tuple(float(v) for v in _scan_anchor_box)
            _last_result_at = now

    if locked_id is not None:
        if upgrade_rid:
            _upgrade_board_to_reject(
                upgrade_rid,
                cat=cat,
                cam=cam,
                confidence=float(confidence or SCAN_RESULT_CONF),
            )
        return locked_id

    # GATE cue for DevKit — new gateSeq each commit so DevKit swings once per egg.
    await_w = cat == 'goodEggs'
    _gate_seq = int(_gate_seq or 0) + 1
    if cat == 'goodEggs':
        _clean_hold_until = now + GATE_HOLD_SEC
        _reject_hold_until = 0.0
        _note_egg_seen_for_gate(True, GATE_HOLD_SEC)
    else:
        _reject_hold_until = now + REJECT_GATE_HOLD_SEC
        _clean_hold_until = 0.0
        _note_egg_seen_for_gate(True, REJECT_GATE_HOLD_SEC)
    sorting = sorting_result_for(cat)
    # Placeholder grams (>0) so older Firestore rules still accept the create;
    # real weight attaches when the same egg hits the load cell.
    remember_sorted_egg(
        weight=0.01,
        size_class='pending' if await_w else 'N/A',
        camera_result=cam,
        sorting_result=sorting,
        record_id=rid,
        measurement_status='uncalibrated',
        device_id='egg-camera',
    )
    evidence_file = ''
    evidence_path = ''
    if SNAPSHOT_EVERY_EGG:
        snap_box = _scan_anchor_box or _last_result_box
        with _hud_lock:
            if snap_box is None and _hud_box is not None:
                snap_box = _hud_box
        evidence = _capture_egg_evidence(
            label=cam,
            confidence=float(confidence),
            box=snap_box,
            track_id=int(_scan_track_id or 0),
            record_id=rid,
        )
        if evidence:
            evidence_file = str(evidence.get('file') or '')
            evidence_path = str(evidence.get('path') or '')
    evidence_url = f'/evidence/{evidence_file}' if evidence_file else ''
    detection_records.append({
        'id': rid,
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'label': cam,
        'confidence': round(float(confidence), 1),
        'category': cat,
        'weightGrams': None,
        'sizeClass': 'pending' if await_w else 'N/A',
        'awaitingWeight': bool(await_w),
        'evidenceFile': evidence_file,
        'evidencePath': evidence_path,
        'evidenceUrl': evidence_url,
        'trackId': int(_scan_track_id or 0),
    })
    if cat == 'goodEggs':
        metrics['lastLabel'] = 'Clean Egg'
    elif cam == 'Dirty-Crack':
        metrics['lastLabel'] = 'Dirty-Crack Egg'
    elif cat == 'dirtyEggs':
        metrics['lastLabel'] = 'Dirty Egg'
    else:
        metrics['lastLabel'] = 'Crack Egg'
    metrics['lastConfidence'] = round(float(confidence), 1)
    metrics['status'] = (
        f'{cam} recorded — waiting for weight'
        if await_w
        else f'{cam} recorded — Reject (no scale)'
    )
    with _weight_lock:
        _pending_weight = None
    metrics['lastSizeClass'] = 'pending' if await_w else 'N/A'
    metrics['lastWeightGrams'] = 0.0
    # Clean waits for pad grams; Crack/Dirty are Reject (never show as 0.0 g).
    metrics['lastMeasurementStatus'] = 'pending' if await_w else 'reject'
    metrics['lastIsReject'] = not await_w
    metrics['weightDisplay'] = 'Pending' if await_w else 'Reject'
    _save_live_detections()
    print(
        f'[egg] CAMERA {cam} -> recorded id={rid[:8]}... '
        + (
            '(weight pending -> load cell)'
            if await_w
            else '(reject — GATE/QUALITY cue, no scale)'
        )
        + (f' evidence={evidence_file}' if evidence_file else ''),
        flush=True,
    )
    hold_s = GATE_HOLD_SEC if cat == 'goodEggs' else REJECT_GATE_HOLD_SEC
    print(
        f'[gate] cue {cam} seq={_gate_seq} for {hold_s:.0f}s — DevKit '
        f'eggSeen+{"rejectEgg" if cat != "goodEggs" else "cleanEgg"} '
        f'(/api/gate-flags + /api/gate-cue)',
        flush=True,
    )
    _finish_scan_ballot(why=f'commit-{cam}')
    return rid


def _attach_scale_to_camera_egg(
    grams: float,
    size: str,
    *,
    measurement_status: str = 'uncalibrated',
    device_id: str = 'egg-devkit',
    force: bool = False,
) -> str | None:
    """Same egg: fill weight/size on the open Clean/Crack/Dirty camera record."""
    with _egg_pipe_lock:
        rid = str(_egg_pipe.get('id') or '')
        awaiting = bool(_egg_pipe.get('awaiting_weight'))
        cam = str(_egg_pipe.get('camera') or 'Clean')
        cat = str(_egg_pipe.get('category') or 'goodEggs')
        opened_at = float(_egg_pipe.get('opened_at') or 0.0)
        if not rid or not awaiting:
            return None
        # Belt travel ~4–5s camera → pad, then pad settles before weigh/record.
        # Ignore any lock before the egg can physically arrive.
        # Selftest uses measurement_status='simulated' and may skip the delay.
        # force=True: late orphan commit after timeout / next-egg finalize.
        age = time.monotonic() - opened_at if opened_at else 999.0
        if (
            not force
            and measurement_status != 'simulated'
            and age < 5.0
        ):
            print(
                f'[egg] SCALE {grams}g ignored — only {age:.1f}s after camera '
                f'(need ≥5s travel to pad)',
                flush=True,
            )
            return None
        _egg_pipe['awaiting_weight'] = False
        _egg_pipe['weighed'] = True
    board_rid = rid
    ok = attach_weight_to_egg(
        rid,
        weight=grams,
        size_class=size,
        measurement_status=measurement_status,
    )
    if not ok:
        # Firestore doc may be missing — upsert under the SAME camera id so the
        # live board row is updated instead of creating a duplicate egg.
        rid = remember_sorted_egg(
            weight=grams,
            size_class=size,
            camera_result=cam,
            sorting_result=sorting_result_for(cat),
            record_id=board_rid,
            measurement_status=measurement_status,
            device_id=device_id,
        ) or board_rid
    for rec in detection_records:
        if rec.get('id') == board_rid or rec.get('id') == rid:
            rec['weightGrams'] = grams
            rec['sizeClass'] = size
            rec['awaitingWeight'] = False
            break
    else:
        detection_records.append({
            'id': board_rid,
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'label': cam,
            'confidence': 80.0,
            'category': cat,
            'weightGrams': grams,
            'sizeClass': size,
            'awaitingWeight': False,
        })
    metrics['lastWeightGrams'] = grams
    metrics['lastSizeClass'] = size
    metrics['lastMeasurementStatus'] = measurement_status
    metrics['status'] = f'{cam} weighed {grams:g} g'
    _save_live_detections_bg()
    print(
        f'[egg] SCALE {grams}g {size} attached to camera {cam} id={rid[:8]}...',
        flush=True,
    )
    return rid


def _scan_decision(now: float, elapsed: float) -> tuple[str, float]:
    """Final grade after full SCAN — need real proof, not one soft spike.

    Clean / Crack / Dirty from blended model scores. Shell CV can demote a
    weak false Crack when the shell is clearly dirty (or the reverse).
    """
    crack_n = int(_scan['crack_n'])
    dirty_n = int(_scan['dirty_n'])
    dc_n = int(_scan.get('dirty_crack_n') or 0)
    good_n = int(_scan['good_n'])
    hits = max(1, int(_scan['hits']))
    vote_frames = max(1, int(_scan.get('vote_frames') or 0))
    crack_sc = float(_scan['crack'])
    dirty_sc = float(_scan['dirty'])
    dc_sc = float(_scan.get('dirty_crack') or 0.0)
    good_sc = float(_scan['good'])
    crack_avg = float(_scan['crack_sum']) / vote_frames
    dirty_avg = float(_scan['dirty_sum']) / vote_frames
    dc_avg = float(_scan.get('dirty_crack_sum') or 0.0) / vote_frames
    good_avg = float(_scan['good_sum']) / vote_frames
    shell_c = int(_scan.get('shell_crack_n') or 0)
    shell_d = int(_scan.get('shell_dirty_n') or 0)
    shell_dc = int(_scan.get('shell_dirty_crack_n') or 0)
    shell_g = int(_scan.get('shell_clean_n') or 0)

    def _lock(label: str, conf: float, *, committed: bool = False) -> tuple[str, float]:
        _scan['decided'] = label
        _scan['hold_until'] = now + float(SCAN_RESULT_HOLD_SEC)
        _scan['committed'] = committed
        if label == 'Empty Model':
            return label, 0.0
        # Never publish >100% on the overlay (blended peaks used to hit 102%).
        capped = min(100.0, max(float(conf or 0.0), float(SCAN_RESULT_CONF)))
        return label, capped

    def _done(label: str, conf: float, why: str) -> tuple[str, float]:
        side = 'full left' if label == 'Clean Egg' else 'full right'
        print(
            f'[scan] {why} after {elapsed:.1f}s '
            f'(c={crack_n} d={dirty_n} g={good_n} shell_c={shell_c} shell_d={shell_d})',
            flush=True,
        )
        print(
            f'[scan] done {elapsed:.1f}s -> {label}  gate {side}  '
            f'votes c={crack_n} d={dirty_n} g={good_n} hits={hits}  '
            f'peak c={crack_sc:.0f} d={dirty_sc:.0f} g={good_sc:.0f}  '
            f'avg c={crack_avg:.0f} d={dirty_avg:.0f} g={good_avg:.0f}  '
            f'shell c={shell_c} d={shell_d} g={shell_g}',
            flush=True,
        )
        return _lock(label, conf)

    # Trained-model ballot only: blend peak + average across all 4 classes.
    c_score = 0.45 * crack_sc + 0.55 * crack_avg
    d_score = 0.45 * dirty_sc + 0.55 * dirty_avg
    dc_score = 0.45 * dc_sc + 0.55 * dc_avg
    g_score = 0.45 * good_sc + 0.55 * good_avg

    use_relay_ballot = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    if use_relay_ballot:
        if shell_dc >= 2 and dc_sc >= _relay_crack_floor and dc_score >= max(c_score, d_score, g_score):
            return _done(
                'Dirty-Crack Egg',
                min(100.0, max(dc_sc, dc_score)),
                f'RELAY Dirty-Crack confirmed ({shell_dc} frames, peak={dc_sc:.0f}%)',
            )
        if (
            shell_c >= 2
            and crack_sc >= _relay_crack_floor
            and crack_sc >= dc_sc
            and not (dirty_sc >= crack_sc + 20.0)
            and not (good_sc >= 70.0 and crack_sc < 50.0 and good_n > crack_n)
        ):
            return _done(
                'Crack Egg',
                min(100.0, max(crack_sc, c_score)),
                f'RELAY Crack confirmed ({shell_c} frames, peak={crack_sc:.0f}%)',
            )
        if shell_d >= 2 and dirty_sc >= 28.0 and dirty_sc >= max(crack_sc, dc_sc):
            return _done(
                'Dirty Egg',
                min(100.0, max(dirty_sc, d_score)),
                f'RELAY Dirty confirmed ({shell_d} frames, peak={dirty_sc:.0f}%)',
            )

    ranked = [
        ('Dirty-Crack Egg', dc_score, dc_sc, dc_n),
        ('Crack Egg', c_score, crack_sc, crack_n),
        ('Dirty Egg', d_score, dirty_sc, dirty_n),
        ('Clean Egg', g_score, good_sc, good_n),
    ]
    ranked.sort(key=lambda t: (t[1], t[2], t[3]), reverse=True)
    label, score, peak, votes = ranked[0]
    second = ranked[1][1]

    peak_max = max(dc_sc, crack_sc, dirty_sc, good_sc)
    # If the egg tracker held a verified real egg for >=4 frames with zero defect
    # hits from the relay, grade it Clean instead of stalling with Empty Model.
    if peak_max < 12.0:
        if hits >= 4 and shell_c == 0 and shell_d == 0 and shell_dc == 0:
            return _done('Clean Egg', 55.0, f'CLEAN fallback (verified egg, hits={hits}, no defect)')
        return _done('Empty Model', 0.0, 'SIMPLE → Empty (no model proof)')

    if score < 16.0 and (score - second) < 1.5 and peak_max < 22.0:
        if hits >= 4 and shell_c == 0 and shell_d == 0 and shell_dc == 0:
            return _done('Clean Egg', max(55.0, good_sc), f'CLEAN fallback (weak ties, hits={hits})')
        return _done('Empty Model', 0.0, 'SIMPLE → Empty (too close / weak)')

    why = (
        f'SIMPLE {label.split()[0]} wins '
        f'(score={score:.0f} peak={peak:.0f} votes={votes})'
    )
    return _done(label, min(100.0, max(peak, score)), why)


def _scan_clear_early() -> bool:
    """True when Dirty/Crack/Clean already has a decisive vote majority.

    Looser on conveyor: eggs leave FOV fast, so finish as soon as votes are clear.
    """
    crack_n = int(_scan.get('crack_n') or 0)
    dirty_n = int(_scan.get('dirty_n') or 0)
    good_n = int(_scan.get('good_n') or 0)
    crack_sc = float(_scan.get('crack') or 0.0)
    dirty_sc = float(_scan.get('dirty') or 0.0)
    good_sc = float(_scan.get('good') or 0.0)
    votes = crack_n + dirty_n + good_n
    if votes < 3:
        return False
    ranked = sorted(
        (
            (crack_n, crack_sc),
            (dirty_n, dirty_sc),
            (good_n, good_sc),
        ),
        key=lambda t: (t[0], t[1]),
        reverse=True,
    )
    top_n, top_sc = ranked[0]
    second_n = ranked[1][0]
    return top_n >= 2 and top_n >= second_n + 1 and top_sc >= 55.0


def _scan_egg(
    seen: bool,
    scores: dict | None,
    shell: str = '',
    glare_frac: float = 0.0,
) -> tuple[str, float]:
    """Watch a locked egg, early-declare when clear, else full SCAN_SEC.

    Brief track blinks only skip votes — they do not abort the scan.
    Glare frames never vote Clean (crack may be hidden under LED reflection).
    """
    now = time.monotonic()
    gf = float(glare_frac or 0.0)
    with _scan_lock:
        if _scan['decided']:
            # Printed grade stays until egg leaves FOV — no second SCAN.
            if seen:
                _scan['last_seen'] = now
                _scan['misses'] = 0
            else:
                _scan['misses'] = int(_scan['misses']) + 1
            held_conf = float(metrics.get('lastConfidence') or SCAN_RESULT_CONF)
            return str(_scan['decided']), max(held_conf, float(SCAN_RESULT_CONF))
        if seen:
            _scan['last_seen'] = now
            _scan['hits'] = int(_scan['hits']) + 1
            _scan['misses'] = 0
            good, crack, dirty = _score_buckets(scores or {})
            if _scan['start'] <= 0.0:
                _scan['start'] = now
                _scan['logged'] = -1
                print(
                    f'[scan] egg seen - FULL {SCAN_SEC:.1f}s straight '
                    f'then Clean/Crack/Dirty result',
                    flush=True,
                )
            # Prefer raw YOLO peaks — gated scores used to invent false Dirty/Clean.
            clean_sc = float((scores or {}).get('_dbg_clean_raw',
                             (scores or {}).get('No Crack Egg', good)) or good)
            dirty_raw = float((scores or {}).get('_dbg_dirty_raw', dirty) or dirty)
            crack_raw = float((scores or {}).get('_dbg_crack_raw', crack) or crack)
            dc_raw = float((scores or {}).get('_dbg_dirty_crack_raw', 0.0) or 0.0)
            if crack_raw <= 1.0:
                crack_raw = float(crack)
            if dirty_raw <= 1.0:
                dirty_raw = float(dirty)
            if clean_sc <= 1.0:
                clean_sc = float(good)
            # Ignore prior-egg sidecar leftovers until a score lands AFTER scan start.
            scores_fresh = bool(_tf_last_at >= float(_scan.get('start') or 0.0) - 0.05)
            has_model = max(clean_sc, dirty_raw, crack_raw, dc_raw) >= 8.0
            if scores_fresh and has_model:
                _scan['scores_ready'] = True
            allow_vote = bool(_scan.get('scores_ready')) and scores_fresh
            if allow_vote:
                _scan['vote_frames'] = int(_scan.get('vote_frames') or 0) + 1
                _scan['crack'] = max(_scan['crack'], crack_raw)
                _scan['dirty'] = max(_scan['dirty'], dirty_raw)
                _scan['dirty_crack'] = max(float(_scan.get('dirty_crack') or 0.0), dc_raw)
                _scan['good'] = max(_scan['good'], clean_sc)
                _scan['crack_sum'] = float(_scan['crack_sum']) + crack_raw
                _scan['dirty_sum'] = float(_scan['dirty_sum']) + dirty_raw
                _scan['dirty_crack_sum'] = float(_scan.get('dirty_crack_sum') or 0.0) + dc_raw
                _scan['good_sum'] = float(_scan['good_sum']) + clean_sc
            _scan['glare_sum'] = float(_scan.get('glare_sum') or 0.0) + gf
            if shell == 'dirty-crack':
                _scan['shell_dirty_crack_n'] = int(_scan.get('shell_dirty_crack_n') or 0) + 1
            elif shell == 'crack':
                _scan['shell_crack_n'] = int(_scan['shell_crack_n']) + 1
            elif shell == 'dirty':
                _scan['shell_dirty_n'] = int(_scan['shell_dirty_n']) + 1
            elif shell == 'clean':
                _scan['shell_clean_n'] = int(_scan['shell_clean_n']) + 1
            bloom_pct = float((scores or {}).get('_dbg_bloom', 0.0) or 0.0)
            against = float((scores or {}).get('_dbg_against', 0.0) or 0.0) >= 0.5
            glare_frame = shell == 'glare' or gf >= 0.16 or bloom_pct >= 12.0 or against
            if glare_frame:
                _scan['glare_n'] = int(_scan.get('glare_n') or 0) + 1
            if (
                not allow_vote
                or (crack_raw <= 1.0 and dirty_raw <= 1.0 and clean_sc <= 1.0 and dc_raw <= 1.0)
            ):
                pass  # model pending / stale prior egg — no vote
            else:
                # Vote from trained model scores only (all 4 classes).
                use_relay_vote = QUALITY_RELAY and QUALITY_ENGINE in (
                    'tflite_relay', 'relay', 'tflite',
                )
                dc_vote = float(dc_raw)
                crack_vote = float(crack_raw)
                dirty_vote = float(dirty_raw)
                clean_vote = float(clean_sc)
                if use_relay_vote:
                    if shell == 'dirty-crack' and dc_vote >= _relay_crack_floor:
                        vote, vsc = 'Dirty-Crack', dc_vote
                        runner_up = max(crack_vote, dirty_vote, clean_vote)
                    elif shell == 'crack' and crack_vote >= _relay_crack_floor:
                        vote, vsc = 'Crack', crack_vote
                        runner_up = max(dc_vote, dirty_vote, clean_vote)
                    elif shell == 'dirty' and dirty_vote >= 28.0:
                        vote, vsc = 'Dirty', dirty_vote
                        runner_up = max(dc_vote, crack_vote, clean_vote)
                    elif shell == 'clean' and clean_vote >= _relay_conf_floor:
                        vote, vsc = 'Clean', clean_vote
                        runner_up = max(dc_vote, dirty_vote, crack_vote)
                    else:
                        if dc_vote < _relay_crack_floor:
                            dc_vote = 0.0
                        if crack_vote < _relay_crack_floor:
                            crack_vote = 0.0
                        picks = [
                            ('Dirty-Crack', dc_vote),
                            ('Dirty', dirty_vote),
                            ('Clean', clean_vote),
                            ('Crack', crack_vote),
                        ]
                        picks.sort(key=lambda t: t[1], reverse=True)
                        vote, vsc = picks[0]
                        runner_up = picks[1][1]
                        if vsc < _relay_conf_floor or (vsc - runner_up) < 2.0:
                            vote = ''
                    fast_floor = max(55.0, _relay_crack_floor) if vote in ('Crack', 'Dirty-Crack') else 55.0
                    min_gap = 8.0
                else:
                    if crack_vote < max(float(CRACK_SCORE_MIN), 55.0) or (
                        crack_vote < clean_vote + float(DEFECT_MARGIN)
                        and crack_vote < dirty_vote + float(DEFECT_MARGIN)
                    ):
                        crack_vote = 0.0
                    picks = [
                        ('Dirty', dirty_vote),
                        ('Clean', clean_vote),
                        ('Crack', crack_vote),
                    ]
                    picks.sort(key=lambda t: t[1], reverse=True)
                    vote, vsc = picks[0]
                    runner_up = picks[1][1]
                    min_gap = 8.0 if vote != 'Crack' else max(8.0, float(DEFECT_MARGIN))
                    if vsc < 22.0 or (vsc - runner_up) < (2.0 if vote != 'Crack' else min_gap):
                        vote = ''  # unclear frame — abstain
                    fast_floor = 40.0 if vote != 'Crack' else max(55.0, float(CRACK_SCORE_MIN))
                if vote == 'Dirty-Crack':
                    _scan['dirty_crack_n'] = int(_scan.get('dirty_crack_n') or 0) + 1
                elif vote == 'Dirty':
                    _scan['dirty_n'] = int(_scan['dirty_n']) + 1
                elif vote == 'Crack':
                    _scan['crack_n'] = int(_scan['crack_n']) + 1
                elif vote == 'Clean':
                    _scan['good_n'] = int(_scan['good_n']) + 1
                    _scan['good'] = max(float(_scan['good']), clean_sc)
                # Respect SCAN_EARLY_SEC (5.0s) so every egg completes the full
                # 5-second scan before locking and displaying the result.
                vote_hits = (
                    int(_scan.get('dirty_crack_n') or 0) if vote == 'Dirty-Crack'
                    else int(_scan.get('crack_n') or 0) if vote == 'Crack'
                    else int(_scan.get('dirty_n') or 0) if vote == 'Dirty'
                    else int(_scan.get('good_n') or 0) if vote == 'Clean'
                    else 0
                )
                fast_confirmed = vote_hits >= 2 or vsc >= 78.0
                if (
                    vote
                    and (now - _scan['start']) >= float(SCAN_EARLY_SEC)
                    and fast_confirmed
                    and vsc >= fast_floor
                    and (vsc - runner_up) >= min_gap
                    and not _scan.get('decided')
                ):
                    label_map = {
                        'Dirty-Crack': 'Dirty-Crack Egg',
                        'Crack': 'Crack Egg',
                        'Dirty': 'Dirty Egg',
                        'Clean': 'Clean Egg',
                    }
                    lock_lab = label_map[vote]
                    print(
                        f'[scan] FAST {vote} {vsc:.0f}% after {now - _scan["start"]:.1f}s (relay verdict)',
                        flush=True,
                    )
                    _scan['decided'] = lock_lab
                    _scan['hold_until'] = now + float(SCAN_RESULT_HOLD_SEC)
                    _scan['committed'] = False
                    return lock_lab, min(100.0, float(vsc))
        elif _scan['start'] <= 0.0:
            return 'Empty Model', 0.0
        else:
            # Mid-scan blink: keep the 5s clock running — do NOT cancel.
            _scan['misses'] = int(_scan['misses']) + 1
        elapsed = now - _scan['start']
        sec = int(elapsed * 10)  # 0.1s ticks
        if sec != _scan['logged'] and elapsed < SCAN_SEC:
            _scan['logged'] = sec
            if sec % 5 == 0:  # print ~every 0.5s
                print(
                    f'[scan] {elapsed:.1f}s / {SCAN_SEC:.1f}s  '
                    f'peak c={_scan["crack"]:.0f} d={_scan["dirty"]:.0f} '
                    f'g={_scan["good"]:.0f}  '
                    f'votes c={_scan["crack_n"]} d={_scan["dirty_n"]} g={_scan["good_n"]}  '
                    f'shell c={_scan["shell_crack_n"]} d={_scan["shell_dirty_n"]} '
                    f'g={_scan["shell_clean_n"]}',
                    flush=True,
                )
        hits = int(_scan['hits'])
        # Early assign when votes already decisive — GATE/QUALITY sooner.
        if (
            elapsed >= SCAN_EARLY_SEC
            and elapsed < SCAN_SEC
            and hits >= 4
            and _scan_clear_early()
        ):
            print(
                f'[scan] EARLY assign after {elapsed:.1f}s '
                f'(votes c={_scan["crack_n"]} d={_scan["dirty_n"]} g={_scan["good_n"]})',
                flush=True,
            )
            return _scan_decision(now, elapsed)
        # Full SCAN_SEC fallback — never reset+restart on the same egg.
        if elapsed >= SCAN_SEC:
            # Model still queued — wait once so Clean/Crack/Dirty can land equally.
            yolo_budget = SCAN_SEC + SCAN_YOLO_WAIT_SEC
            if (
                float(_scan.get('crack') or 0.0) <= 1.0
                and float(_scan.get('dirty') or 0.0) <= 1.0
                and float(_scan.get('good') or 0.0) <= 1.0
                and not _scan.get('yolo_waited')
                and elapsed < yolo_budget
            ):
                _scan['yolo_waited'] = True
                print(
                    f'[scan] model still 0 after {SCAN_SEC:.1f}s — '
                    f'wait +{SCAN_YOLO_WAIT_SEC:.0f}s for Clean/Crack/Dirty',
                    flush=True,
                )
                return 'Scanning', 0.0
            if (
                float(_scan.get('crack') or 0.0) <= 1.0
                and float(_scan.get('dirty') or 0.0) <= 1.0
                and float(_scan.get('good') or 0.0) <= 1.0
                and _scan.get('yolo_waited')
                and elapsed < yolo_budget
            ):
                return 'Scanning', 0.0
            if hits < 1:
                print(
                    f'[scan] no hits after {elapsed:.1f}s — force from peaks (no re-SCAN)',
                    flush=True,
                )
            return _scan_decision(now, elapsed)
        return 'Scanning', 0.0


def _jpg_url(stream_url: str) -> str:
    """Map any CAM stream URL to the still-JPEG endpoint on :82/jpg."""
    u = (stream_url or '').strip().rstrip('/')
    if not u:
        return ''
    # Heartbeat / stream use :81/mjpeg — stills are always :82/jpg on this firmware.
    if ':81/mjpeg' in u:
        return u.replace(':81/mjpeg', ':82/jpg')
    if ':81/stream' in u:
        return u.replace(':81/stream', ':82/jpg')
    if ':81/jpg' in u:
        return u.replace(':81/jpg', ':82/jpg')
    if u.endswith('/jpg'):
        if ':81/' in u:
            return u.replace(':81/', ':82/')
        return u
    if u.endswith('/stream'):
        base = u[:-7]
        if base.endswith(':81'):
            return base[:-3] + ':82/jpg'
        return base + '/jpg'
    if u.endswith('/mjpeg'):
        base = u[:-6]
        if base.endswith(':81'):
            return base[:-3] + ':82/jpg'
        return base + '/jpg'
    if '/stream' in u:
        return u.replace('/stream', '/jpg').replace(':81/', ':82/')
    if u.endswith(':81'):
        return u + '/jpg'  # may 404 — discovery also tries :82
    return u + '/jpg'


_jpg_session = requests.Session()
_jpg_session.mount('http://', HTTPAdapter(max_retries=0))
_jpg_session.mount('https://', HTTPAdapter(max_retries=0))


def _inspect_waiting() -> bool:
    with _inspect_lock:
        return bool(_inspect['waiting'] and not _inspect['ready'])


def _grab_jpg(jpg_url: str):
    try:
        r = _jpg_session.get(
            jpg_url,
            timeout=(0.8, 1.8),
            headers={'Connection': 'close'},
        )
        if r.status_code != 200 or not r.content:
            return None
        arr = np.frombuffer(r.content, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


_direct_jpg = ''


def _egg_shell_mean_luma(frame, box) -> float:
    """Exposure meter for shell (0..255). Weights highlights so glare lowers AEC.

    Mean alone under-reads specular bounce (small clipped spots). Blend mean
    with p90 and bump the meter when bloom is heavy so /aec darkens in time.
    """
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return -1.0
    try:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(round(v)) for v in box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 - x1 < 12 or y2 - y1 < 12:
            return -1.0
        crop = frame[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        vals = None
        pale = _egg_color_mask(crop)
        if pale is not None and int(cv2.countNonZero(pale)) >= 60:
            cand = gray[pale > 0]
            if cand.size >= 40:
                vals = cand
        if vals is None:
            bright = gray[gray >= 85]
            vals = bright if bright.size >= 40 else gray.reshape(-1)
        if vals.size < 20:
            return -1.0
        mean = float(np.mean(vals))
        p90 = float(np.percentile(vals, 90))
        p98 = float(np.percentile(vals, 98))
        bloom = float((vals >= 235).mean())
        # Highlights dominate — white flash must pull exposure down fast.
        meter = 0.25 * mean + 0.45 * p90 + 0.30 * p98
        if bloom >= 0.06:
            meter = max(meter, 210.0 + bloom * 80.0)
        elif bloom >= 0.03:
            meter = max(meter, 0.20 * mean + 0.80 * p98)
        return float(meter)
    except Exception:
        return -1.0


def _cam_aec_urls() -> list[str]:
    """Candidate GET /aec endpoints from the live CAM jpg URL."""
    jpg = _cam_jpg_url()
    if not jpg.startswith('http'):
        return []
    base = jpg
    for suffix in ('/jpg', '/mjpeg', '/stream', '/'):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    # Prefer :82 (control/snapshot server — fast, never blocked by :81 MJPEG stream).
    urls: list[str] = []
    if ':82' in base:
        urls.append(base + '/aec')
        urls.append(base.replace(':82', ':81') + '/aec')
    elif ':81' in base:
        urls.append(base.replace(':81', ':82') + '/aec')
        urls.append(base + '/aec')
    else:
        urls.append(base.rstrip('/') + '/aec')
    # Dedup preserve order.
    out: list[str] = []
    for u in urls:
        if u not in out:
            out.append(u)
    return out


def _pending_cam_aec() -> int | None:
    """AEC for heartbeat JSON.

    Adapt off → still push DEFAULT so CAM is not stuck dark from an old slam.
    """
    with _cam_aec_lock:
        if not CAM_AEC_ENABLE:
            return int(CAM_AEC_DEFAULT)
        return int(_cam_aec_value)


def _maybe_adapt_cam_aec(frame, box, egg_present: bool) -> None:
    """Day/night adaptive exposure.

    - Night lamp glare on shell → lower aec (detail back).
    - Morning dark egg (sun crushed exposure) → raise aec fast.
    - Empty pad never sits at aec=0 (that made morning eggs look black).
    Only a washed-out egg may briefly use aec=0.

    Prefer heartbeat JSON `"aec"`. LAN GET /aec also runs when the feed is
    near-black so soft GC2145 can recover without waiting for the next HB.
    """
    global _cam_aec_value, _cam_aec_last_push, _cam_aec_last_log, _cam_aec_busy
    if not CAM_AEC_ENABLE:
        return
    now = time.monotonic()
    # Heartbeat carries aec every ~1s; HTTP /aec is backup only.
    aec_http = os.environ.get('CAM_AEC_HTTP', '0').strip().lower() in (
        '1', 'true', 'yes',
    )
    # Auto-enable HTTP recovery when Live is crushed black (no oval possible).
    try:
        if frame is not None and getattr(frame, 'size', 0) > 0:
            h0, w0 = frame.shape[:2]
            scale = 80.0 / float(max(h0, w0))
            tiny = cv2.resize(
                frame,
                (max(1, int(w0 * scale)), max(1, int(h0 * scale))),
                interpolation=cv2.INTER_AREA,
            )
            if float(np.mean(cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY))) < 40.0:
                aec_http = True
    except Exception:
        pass
    # OV5640/OV2640/OV3660 use sensor AEC/AGC. GET /aec?v=2..14 forces OV5640
    # into manual dark exposure (making the live feed dark/purple). ONLY allow
    # the legacy HTTP /aec loop if the detected sensor is explicitly GC2145.
    info = dict(_cam_sensor_info)
    sensor_name = str(info.get('name') or '').upper()
    sensor_pid = str(info.get('pid') or '').lower().replace('0x', '')
    is_gc2145 = ('GC2145' in sensor_name) or (sensor_pid == '2145')
    if not is_gc2145:
        aec_http = False
    with _cam_aec_lock:
        cur = int(_cam_aec_value)
        # Faster AEC when reflections slam the shell (scan quality).
        min_gap = 0.10 if not aec_http else 0.8
        if now - _cam_aec_last_push < min_gap:
            return
        if _cam_aec_busy:
            return

    want = cur
    luma = -1.0
    glare_slam = False
    against_light = False
    egg_washout = False
    if egg_present and box is not None:
        luma = _egg_shell_mean_luma(frame, box)
        if luma >= 0.0:
            err = luma - CAM_AEC_TARGET_LUMA
            # Egg against LED / backlight washout — ease exposure for shell detail.
            # Soft GC2145: never slam to 0/2 (that washed the egg + looked "filtered").
            against_light = luma >= 190.0 or err >= 45.0
            egg_washout = luma >= 215.0 or err >= 70.0
            soft_floor = max(int(CAM_AEC_MIN), 8)
            if egg_washout:
                want = soft_floor
                glare_slam = True
            elif against_light:
                want = max(soft_floor, cur - 2)
                glare_slam = True
            elif err >= 28.0:
                want = cur - 2
                glare_slam = luma >= 195.0
            elif err >= 12.0:
                want = cur - 1
            elif err >= 6.0:
                want = cur - 1
            # Morning / underexposed shell — climb exposure quickly.
            elif err <= -50.0:
                want = cur + 4
            elif err <= -28.0:
                want = cur + 3
            elif err <= -14.0:
                want = cur + 2
            elif err <= -6.0:
                want = cur + 1
            else:
                want = cur
    else:
        # Empty / pre-lock: trim morning sun without crushing to aec=0.
        try:
            _, p95, bloom = _frame_bloom_stats(frame)
            luma = p95
            against_light = bloom >= 0.12 or p95 >= 240.0
            mean_luma = -1.0
            try:
                if frame is not None and getattr(frame, 'size', 0) > 0:
                    small = frame
                    h, w = frame.shape[:2]
                    if max(h, w) > 160:
                        scale = 160.0 / float(max(h, w))
                        small = cv2.resize(
                            frame,
                            (max(1, int(w * scale)), max(1, int(h * scale))),
                            interpolation=cv2.INTER_AREA,
                        )
                    mean_luma = float(np.mean(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)))
            except Exception:
                mean_luma = -1.0
            floor = max(int(CAM_AEC_MIN), 2)
            # Bright empty pad / window — ease down toward floor, never 0.
            if bloom >= 0.10 or p95 >= 235.0 or (mean_luma >= 0.0 and mean_luma >= 175.0):
                want = max(floor, min(cur - 2, CAM_AEC_DEFAULT - 1))
                glare_slam = True
                against_light = True
            elif against_light:
                want = max(floor, cur - 2)
                glare_slam = True
            elif mean_luma >= 0.0 and mean_luma < 55.0:
                # Nearly black feed (morning crush) — climb exposure fast.
                want = min(CAM_AEC_MAX, max(cur + 3, CAM_AEC_DEFAULT + 2))
            elif mean_luma >= 0.0 and mean_luma < 90.0:
                want = min(CAM_AEC_MAX, max(cur + 2, CAM_AEC_DEFAULT))
            elif p95 < (CAM_AEC_TARGET_LUMA - 30.0):
                want = min(CAM_AEC_MAX, cur + 2)
            elif cur > CAM_AEC_DEFAULT:
                want = cur - 1
            elif cur < CAM_AEC_DEFAULT:
                want = cur + 1
            else:
                return
        except Exception:
            if cur > CAM_AEC_DEFAULT:
                want = cur - 1
            elif cur < CAM_AEC_DEFAULT:
                want = cur + 1
            else:
                return

    # Soft GC2145: never park at aec 0/2 — that washed the egg and looked filtered.
    floor = max(int(CAM_AEC_MIN), 8)
    if egg_washout or against_light or glare_slam:
        want = max(floor, min(CAM_AEC_MAX, int(want)))
    else:
        want = max(CAM_AEC_MIN, min(CAM_AEC_MAX, int(want)))
    if want == cur and egg_present:
        # Still refresh host lease occasionally while tracking.
        if now - _cam_aec_last_push < (0.8 if glare_slam else 2.0):
            return

    with _cam_aec_lock:
        _cam_aec_value = want
        _cam_aec_last_push = now
        if now - _cam_aec_last_log > 2.0:
            _cam_aec_last_log = now
            if egg_washout:
                tag = 'egg-washout'
            elif against_light or glare_slam:
                tag = 'day-glare'
            else:
                tag = 'day-night'
            print(f'[cam-aec] meter={luma:.0f} → aec={want} ({tag})', flush=True)
        # HB JSON carries aec. LAN /aec only when explicitly enabled — glare_slam
        # HTTP was timing out on dead :82 and freezing Live motion.
        do_http = bool(aec_http)
        if not do_http:
            return
        _cam_aec_busy = True

    def _push() -> None:
        global _cam_aec_busy, _cam_aec_last_log
        try:
            for url in _cam_aec_urls():
                try:
                    r = requests.get(
                        f'{url}?v={want}',
                        timeout=(0.08, 0.15),
                        headers={'Connection': 'close'},
                    )
                    if r.status_code == 200:
                        print(
                            f'[cam-aec] meter={luma:.0f} → aec={want} ({url})',
                            flush=True,
                        )
                        return
                except Exception:
                    continue
        finally:
            with _cam_aec_lock:
                _cam_aec_busy = False

    threading.Thread(target=_push, name='cam-aec', daemon=True).start()


def _cam_jpg_url() -> str:
    with _stream_url_lock:
        direct = _direct_jpg
        url = ESP32_STREAM_URL
    if direct.startswith('http'):
        return _jpg_url(direct) if '/jpg' not in direct or ':81/' in direct else direct
    jpg = _jpg_url(url)
    if ':8000' in jpg or '127.0.0.1' in jpg or 'localhost' in jpg or not jpg.startswith('http'):
        return 'http://192.168.11.236:82/jpg'
    return jpg


# Last camera address on the extender. A heartbeat replaces this with the live address.
_CAM_FALLBACKS = (
    'http://192.168.11.236:82/jpg',
    'http://192.168.11.236:81/jpg',
    'http://192.168.11.100:82/jpg',
    'http://192.168.11.100:81/jpg',
)
_cam_pick = 0
_discover_lock = threading.Lock()
_discovering = False
_discover_at = 0.0


def _discover_cam_async() -> None:
    """Find the ESP32-CAM /jpg on this Wi-Fi ONLY when the camera is genuinely offline."""
    global _discovering
    now = time.monotonic()
    # CRITICAL: Never blast a 254-IP ARP/TCP subnet scan across the 2.4 GHz Wi-Fi extender
    # while frames are arriving! That spiked Wi-Fi extender RTT from 3ms to 900ms+.
    with _raw_lock:
        raw_age = (now - _last_raw_at) if _last_raw_at else 999.0
    lan_age = (now - _cam_lan_ok_at) if _cam_lan_ok_at else 999.0
    if raw_age < 45.0 or lan_age < 45.0:
        return
    with _discover_lock:
        if _discovering or now - _discover_at < 45.0:
            return
        _discovering = True

    def _run() -> None:
        global _discovering, _discover_at, ESP32_STREAM_URL, _stream_url_epoch, _cam_pick
        found = ''
        try:
            import socket
            me = ''
            # Prefer active Wi-Fi hotspot LAN (192.168.43.x) / default route, then extender.
            for dest in (
                ('192.168.43.1', 80),
                ('8.8.8.8', 80),
                ('192.168.11.1', 80),
                ('192.168.8.1', 80),
            ):
                probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    probe.connect(dest)
                    me = probe.getsockname()[0]
                    if me and not me.startswith('127.'):
                        break
                except Exception:
                    me = me or ''
                finally:
                    probe.close()
            if not me or me.startswith('127.'):
                me = '192.168.43.179'
            parts = me.split('.')
            if len(parts) != 4:
                return
            prefix = '.'.join(parts[:3])
            print(f'[worker] camera discover on {prefix}.0/24 (me={me})', flush=True)

            def _port_open(host: str) -> str:
                # Prefer :82/jpg (firmware stills). Fall back to :81/jpg.
                for port in (82, 81):
                    s = socket.socket()
                    s.settimeout(0.2)
                    try:
                        if s.connect_ex((host, port)) != 0:
                            continue
                    except Exception:
                        continue
                    finally:
                        s.close()
                    url = f'http://{host}:{port}/jpg'
                    try:
                        r = requests.get(
                            url, timeout=(0.3, 0.8), headers={'Connection': 'close'}
                        )
                        ok = r.status_code == 200 and r.content[:2] == b'\xff\xd8'
                        r.close()
                        if ok:
                            return url
                    except Exception:
                        pass
                return ''

            hosts = [f'{prefix}.{n}' for n in range(2, 255) if f'{prefix}.{n}' != me]
            # Gentle concurrency (10 workers, not 40) so 2.4 GHz Wi-Fi extenders never choke.
            with ThreadPoolExecutor(max_workers=10) as pool:
                for url in pool.map(_port_open, hosts):
                    if url:
                        found = url
                        break
        finally:
            with _discover_lock:
                _discovering = False
                _discover_at = time.monotonic()
            if found:
                with _stream_url_lock:
                    if ESP32_STREAM_URL != found:
                        ESP32_STREAM_URL = found
                        _stream_url_epoch += 1
                        _cam_pick = 0
                print(f'[worker] camera found at {found}', flush=True)

    threading.Thread(target=_run, daemon=True).start()


def _grab_urls() -> list[str]:
    urls = [_cam_jpg_url()]
    for extra in _CAM_FALLBACKS:
        if extra not in urls:
            urls.append(extra)
    return urls


def _camera_label(label: str) -> str:
    """Live camera reports Clean, Crack, or Dirty after SCAN (SCAN only mid-watch)."""
    s = (label or '').strip().lower()
    if not s or s in ('n/a', '—', '-', 'empty model') or s.startswith('empty'):
        return ''
    if 'scan' in s or 'glare' in s:
        return 'SCAN'
    if ('dirty' in s and 'crack' in s) or 'dirty-crack' in s or 'dirty_crack' in s:
        return 'Dirty-Crack'
    if 'dirty' in s or 'soil' in s or 'stain' in s:
        return 'Dirty'
    # Must check "no crack" BEFORE "crack" — "No Crack Egg" contains the word crack.
    if (
        'no crack' in s or 'uncrack' in s or 'clean' in s or 'good' in s
        or 'no damage' in s or 'uncertain' in s
    ):
        return 'Clean'
    if 'crack' in s or 'broken' in s:
        return 'Crack'
    if 'egg' in s:
        return 'Clean'
    return ''


def _overlay_live(
    frame,
    label: str,
    confidence: float,
    scores: dict | None = None,
    box=None,
    track_id: int = 0,
    egg_poly=None,
    crack_poly=None,
    surface: str = '',
    crack_box=None,
) -> bytes:
    """Draw Roboflow Test boxes — one separate class at a time.

    Exactly like SmartSort visualize (images 2/3/4):
      Clean → purple rect + \"Clean XX%\"
      Dirty → orange/brown rect + \"Dirty XX%\"
      Crack → teal rect + \"Crack XX%\"
    No polygon envelopes, no Dirty+Crack composite labels.
    """
    del egg_poly, crack_poly, surface, crack_box  # legacy args kept for callers
    vis = frame
    h, w = vis.shape[:2]
    scale = 1.0
    paint_edge = max(320, min(1600, int(_MOTION_MAX_EDGE)))
    if max(h, w) > paint_edge:
        scale = paint_edge / float(max(h, w))
        vis = cv2.resize(frame, (int(w * scale), int(h * scale)))
        if box is not None:
            box = tuple(float(v) * scale for v in box)
        h, w = vis.shape[:2]
    else:
        vis = frame.copy()

    # Colors sampled from Roboflow Test screenshots (BGR).
    COLOR_CLEAN = (139, 14, 139)
    COLOR_DIRTY = (65, 104, 136)
    COLOR_CRACK = (223, 225, 0)
    COLOR_DIRTY_CRACK = (176, 206, 232)
    COLOR_SCAN = (80, 220, 255)

    title = _camera_label(label)
    low_label = (label or '').strip().lower()
    if 'no result' in low_label or low_label in ('empty model', 'empty'):
        title = 'NO_RESULT'
    elif title not in ('Clean', 'Crack', 'Dirty', 'Dirty-Crack', 'SCAN'):
        title = 'SCAN' if track_id > 0 else (title or 'SCAN')
    if 'scan' in low_label and title != 'NO_RESULT':
        title = 'SCAN'

    if box is None or len(box) < 4:
        ok, buf = cv2.imencode('.jpg', vis, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        return buf.tobytes() if ok else b''

    x1 = int(max(0, min(w - 2, round(float(box[0])))))
    y1 = int(max(0, min(h - 2, round(float(box[1])))))
    x2 = int(max(x1 + 2, min(w - 1, round(float(box[2])))))
    y2 = int(max(y1 + 2, min(h - 1, round(float(box[3])))))

    pct = float(confidence or 0.0)
    if scores:
        key_map = {
            'Clean': ('No Crack Egg', 'clean', 'good'),
            'Dirty': ('Dirty Egg', 'dirty'),
            'Crack': ('Crack Egg', 'crack'),
            'Dirty-Crack': ('_dbg_dirty_crack_raw', 'dirty-crack'),
        }
        for k in key_map.get(title, ()):
            v = float(scores.get(k) or 0.0)
            if v > 0:
                pct = v
                break
    if 0 < pct <= 1.0:
        pct *= 100.0

    def _tag_at(tx1: int, ty_top: int, tag: str, color, text_bgr=(255, 255, 255)) -> None:
        tw = max(72, len(tag) * 10)
        th = 22
        # Prefer above the box; if clipped, draw just inside the top edge.
        ty1 = ty_top - th - 2
        if ty1 < 0:
            ty1 = min(h - th - 1, ty_top + 4)
        ty1 = max(0, ty1)
        cv2.rectangle(vis, (tx1, ty1), (min(w - 1, tx1 + tw), ty1 + th), color, -1)
        cv2.putText(
            vis, tag, (tx1 + 4, ty1 + 16),
            cv2.FONT_HERSHEY_SIMPLEX, 0.55, text_bgr, 1, cv2.LINE_AA,
        )

    # Model-only box overlay synced to exact scan state:
    # - During 5s SCAN (title == 'SCAN'): show "Scanning" on the model's detected egg box
    #   so the user sees instant lock without flashing premature/conflicting class labels.
    # - The exact moment the 5s scan finishes (title in Clean/Dirty/Crack/Dirty-Crack):
    #   show the exact committed result + confidence on the model's full egg box.
    class_colors = {
        'clean': COLOR_CLEAN,
        'dirty': COLOR_DIRTY,
        'crack': COLOR_CRACK,
        'dirty-crack': COLOR_DIRTY_CRACK,
    }
    with _relay_det_lock:
        relay_dets = list(_relay_last_dets or [])
        relay_age = time.monotonic() - float(_relay_last_at or 0.0)

    model_box = None
    if relay_age <= 2.5 and relay_dets:
        top_det = max(relay_dets, key=lambda d: float(d.get('confidence') or 0.0))
        dbox = top_det.get('box')
        if dbox and len(dbox) >= 4:
            dx1 = int(max(0, min(w - 2, round(float(dbox[0]) * scale))))
            dy1 = int(max(0, min(h - 2, round(float(dbox[1]) * scale))))
            dx2 = int(max(dx1 + 2, min(w - 1, round(float(dbox[2]) * scale))))
            dy2 = int(max(dy1 + 2, min(h - 1, round(float(dbox[3]) * scale))))
            model_box = (dx1, dy1, dx2, dy2)

    bx1, by1, bx2, by2 = model_box if model_box is not None else (x1, y1, x2, y2)

    if title == 'SCAN' and model_box is not None:
        cv2.rectangle(vis, (bx1, by1), (bx2, by2), COLOR_SCAN, 2, cv2.LINE_AA)
        _tag_at(bx1, by1, 'Scanning...', COLOR_SCAN, (20, 20, 20))
    elif title in ('Clean', 'Dirty', 'Crack', 'Dirty-Crack'):
        color = {
            'Clean': COLOR_CLEAN,
            'Dirty': COLOR_DIRTY,
            'Crack': COLOR_CRACK,
            'Dirty-Crack': COLOR_DIRTY_CRACK,
        }[title]
        txt_col = (20, 20, 20) if title == 'Dirty-Crack' else (255, 255, 255)
        cv2.rectangle(vis, (bx1, by1), (bx2, by2), color, 2, cv2.LINE_AA)
        tag = f'{title} {pct:.0f}%' if pct > 0.5 else title
        _tag_at(bx1, by1, tag, color, txt_col)

    ok, buf = cv2.imencode('.jpg', vis, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    return buf.tobytes() if ok else b''


def _crack_poly_from_box(box, pad_frac: float = 0.04) -> list | None:
    """Use the model's crack detection box as the localized region."""
    if box is None or len(box) < 4:
        return None
    x1, y1, x2, y2 = [float(v) for v in box]
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    # Reject whole-egg-sized "crack" boxes — those are mislabeled envelopes.
    # A real crack region is typically a fraction of the egg.
    if bw * bh <= 0:
        return None
    px, py = bw * pad_frac, bh * pad_frac
    return [
        [int(round(x1 + px)), int(round(y1 + py))],
        [int(round(x2 - px)), int(round(y1 + py))],
        [int(round(x2 - px)), int(round(y2 - py))],
        [int(round(x1 + px)), int(round(y2 - py))],
    ]


def _refine_crack_poly_on_frame(bgr, crack_box, egg_poly=None) -> list | None:
    """Tighten crack polyline to dark pixels inside the model crack box."""
    if crack_box is None or bgr is None or getattr(bgr, 'size', 0) == 0:
        return _crack_poly_from_box(crack_box)
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(float(v))) for v in crack_box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return _crack_poly_from_box(crack_box)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    roi = gray[y1:y2, x1:x2]
    mask = np.ones(roi.shape, dtype=np.uint8) * 255
    if egg_poly and len(egg_poly) >= 3:
        full = np.zeros((h, w), dtype=np.uint8)
        cv2.fillPoly(full, [np.array(egg_poly, dtype=np.int32)], 255)
        mask = full[y1:y2, x1:x2]
    blur = cv2.GaussianBlur(roi, (3, 3), 0)
    edges = cv2.Canny(blur, 30, 100)
    edges = cv2.bitwise_and(edges, edges, mask=mask)
    blackhat = cv2.morphologyEx(
        blur,
        cv2.MORPH_BLACKHAT,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
    )
    nz = blackhat[mask > 0]
    if nz.size == 0:
        return _crack_poly_from_box(crack_box)
    thr = max(8.0, float(np.percentile(nz, 75)))
    dark = np.zeros_like(blur)
    dark[blackhat >= thr] = 255
    dark = cv2.bitwise_and(dark, dark, mask=mask)
    comb = cv2.bitwise_or(edges, dark)
    comb = cv2.morphologyEx(comb, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), 1)
    cnts, _ = cv2.findContours(comb, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return _crack_poly_from_box(crack_box)
    best = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(best) < 4:
        return _crack_poly_from_box(crack_box)
    eps = 0.015 * cv2.arcLength(best, True)
    approx = cv2.approxPolyDP(best, max(1.0, eps), True)
    poly = [[int(p[0] + x1), int(p[1] + y1)] for p in approx.reshape(-1, 2)]
    return poly if len(poly) >= 2 else _crack_poly_from_box(crack_box)


def _current_snapshot_inputs() -> tuple[object | None, object | None, str, float, int]:
    """Latest CAM frame + tracker HUD for a local annotated still."""
    with _raw_lock:
        raw = _last_raw
    with _hud_lock:
        box = _hud_box
        label = str(_hud_label or '')
        conf = float(_hud_conf or 0.0)
        tid = int(_hud_id or 0)
    if box is None:
        with _track_lock:
            box = _track.get('box')
            if not tid:
                tid = int(_track.get('id') or 0)
    if box is None and _scan_anchor_box is not None:
        box = _scan_anchor_box
    if not tid:
        tid = int(_scan_track_id or 0)
    if not label:
        label = str(metrics.get('lastLabel') or 'SCAN')
    if conf <= 0:
        try:
            conf = float(metrics.get('lastConfidence') or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
    frame = None
    if raw and raw[:2] == b'\xff\xd8':
        frame = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    return frame, box, label, conf, tid


def _save_detection_snapshot(
    *,
    label: str,
    confidence: float = 0.0,
    box=None,
    track_id: int = 0,
    record_id: str = '',
    frame=None,
    painted_jpg: bytes | None = None,
    reason: str = 'evidence',
    persist: bool = True,
) -> dict | None:
    """Save annotated still as per-egg detection evidence (tracker + class).

    persist=True  -> one evidence JPEG file + latest.jpg
    persist=False -> preview-only refresh of latest.jpg (not evidence)
    """
    global _last_snapshot_path, _last_snapshot_meta
    try:
        use_frame = frame
        use_box = box
        use_label = label
        use_conf = float(confidence or 0.0)
        use_tid = int(track_id or 0)
        painted = painted_jpg if (painted_jpg and painted_jpg[:2] == b'\xff\xd8') else None
        if painted is None:
            if use_frame is None or getattr(use_frame, 'size', 0) == 0:
                cur_frame, cur_box, cur_label, cur_conf, cur_tid = _current_snapshot_inputs()
                use_frame = cur_frame
                if use_box is None:
                    use_box = cur_box
                if not use_label:
                    use_label = cur_label
                if use_conf <= 0:
                    use_conf = cur_conf
                if use_tid <= 0:
                    use_tid = cur_tid
            if use_frame is None or getattr(use_frame, 'size', 0) == 0:
                return None
            cls = _camera_label(use_label) or _camera_quality_name(use_label) or 'SCAN'
            with _hud_lock:
                egg_poly = list(_hud_egg_poly) if _hud_egg_poly else None
                crack_poly = list(_hud_crack_poly) if _hud_crack_poly else None
                crack_box = _hud_crack_box
                surface = str(_hud_surface or '')
            painted = _overlay_live(
                use_frame, cls, use_conf, None, use_box, use_tid,
                egg_poly=egg_poly, crack_poly=crack_poly, surface=surface,
                crack_box=crack_box,
            )
        else:
            cls = _camera_label(use_label) or _camera_quality_name(use_label) or 'SCAN'
        if not painted or painted[:2] != b'\xff\xd8':
            return None
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        rid_short = (record_id or '')[:8] or 'norid'
        safe_cls = ''.join(ch for ch in cls if (ch.isalnum() or ch == '-')) or 'SCAN'
        # Evidence = graded egg only (Clean/Crack/Dirty/Dirty-Crack + real record id).
        # SCAN / norid stills are preview-only — not proof records.
        is_grade = cls in ('Clean', 'Crack', 'Dirty', 'Dirty-Crack')
        has_record = bool(record_id) and rid_short != 'norid'
        keep_evidence = bool(persist and reason == 'evidence' and is_grade and has_record)
        if keep_evidence:
            name = f'evidence_{stamp}_T{max(0, use_tid)}_{safe_cls}_{rid_short}.jpg'
        else:
            name = f'{stamp}_T{max(0, use_tid)}_{safe_cls}_{rid_short}_{reason}.jpg'
            # Never invent an evidence_*.jpg without a graded commit.
            persist = False
        path = SNAPSHOT_DIR / name
        with _snapshot_lock:
            if keep_evidence:
                path.write_bytes(painted)
                _last_snapshot_path = str(path)
            meta = {
                'ok': True,
                'purpose': 'detection_evidence_per_egg',
                'path': str(path) if keep_evidence else str(SNAPSHOT_DIR / 'latest.jpg'),
                'file': name if keep_evidence else 'latest.jpg',
                'class': cls,
                'confidence': round(float(use_conf or 0.0), 1),
                'trackId': int(use_tid or 0),
                'recordId': record_id or '',
                'reason': 'evidence' if keep_evidence else (reason or 'preview'),
                'box': (
                    [int(round(v)) for v in use_box]
                    if use_box is not None else None
                ),
                'savedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
            }
            # latest.jpg may preview live tracking; evidence meta only for graded eggs.
            (SNAPSHOT_DIR / 'latest.jpg').write_bytes(painted)
            if keep_evidence:
                _last_snapshot_meta = dict(meta)
                (SNAPSHOT_DIR / 'latest.json').write_text(
                    json.dumps(meta, indent=2), encoding='utf-8',
                )
        if keep_evidence:
            print(
                f'[evidence] egg T{use_tid} {cls} {use_conf:.0f}% -> {name}',
                flush=True,
            )
        return meta
    except Exception as exc:
        print(f'[evidence] save failed: {exc}', flush=True)
        return None


def _save_detection_snapshot_bg(**kwargs) -> None:
    threading.Thread(
        target=_save_detection_snapshot,
        kwargs=kwargs,
        daemon=True,
        name='detect-evidence',
    ).start()


def _publish_detection_to_snapshot(
    painted: bytes,
    *,
    label: str,
    confidence: float,
    box,
    track_id: int,
) -> None:
    """Preview only — keep latest.jpg updated; evidence files are per graded egg."""
    global _snapshot_live_at
    if not painted or painted[:2] != b'\xff\xd8':
        return
    # Clean/Dirty HUD flickers during SCAN votes — do not push that into
    # the local snapshot preview. Crack + SCAN still update latest.jpg.
    cam = _camera_label(label)
    if cam in ('Clean', 'Dirty'):
        return
    now = time.monotonic()
    if (now - float(_snapshot_live_at or 0.0)) < max(0.25, SNAPSHOT_LIVE_SEC):
        return
    _snapshot_live_at = now
    _save_detection_snapshot_bg(
        label=cam or 'SCAN',
        confidence=float(confidence or 0.0),
        box=box,
        track_id=int(track_id or 0),
        painted_jpg=painted,
        reason='preview',
        persist=False,
    )


def _capture_egg_evidence(
    *,
    label: str,
    confidence: float = 0.0,
    box=None,
    track_id: int = 0,
    record_id: str = '',
) -> dict | None:
    """One evidence JPEG per egg: tracker oval + final detected class."""
    global _snapshot_evidence_tid
    if not SNAPSHOT_EVERY_EGG:
        return None
    tid = int(track_id or _scan_track_id or 0)
    if tid > 0 and tid == int(_snapshot_evidence_tid or 0):
        return None
    if tid > 0:
        _snapshot_evidence_tid = tid
    frame = None
    use_box = box
    # Prefer the trained model's full whole-egg box so evidence never clips the egg edge.
    with _relay_det_lock:
        if _relay_last_dets:
            top_det = max(
                _relay_last_dets,
                key=lambda d: float(d.get('confidence') or 0.0),
            )
            if top_det.get('box') and len(top_det['box']) >= 4:
                use_box = tuple(float(v) for v in top_det['box'][:4])
    use_label = label
    use_conf = float(confidence or 0.0)
    use_tid = tid
    with _raw_lock:
        raw = _last_raw
    if raw and raw[:2] == b'\xff\xd8':
        frame = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None or getattr(frame, 'size', 0) == 0:
        cur_frame, cur_box, cur_label, cur_conf, cur_tid = _current_snapshot_inputs()
        frame = cur_frame
        if use_box is None:
            use_box = cur_box
        if not use_label:
            use_label = cur_label
        if use_conf <= 0:
            use_conf = cur_conf
        if use_tid <= 0:
            use_tid = cur_tid
    if use_box is None:
        with _hud_lock:
            use_box = _hud_box
        if use_box is None:
            use_box = _scan_anchor_box
    frozen = None if frame is None else frame.copy()
    return _save_detection_snapshot(
        label=use_label or 'SCAN',
        confidence=use_conf,
        box=use_box,
        track_id=use_tid,
        record_id=record_id,
        frame=frozen,
        reason='evidence',
        persist=True,
    )


def _ingest_jpeg(data: bytes) -> tuple[str, float, bool, bool, str, float]:
    global _last_count_at, _last_jpeg, _last_jpeg_at, _fov_egg_committed
    global _last_seen_egg, _egg_in_view, _clean_hold_until, _reject_hold_until
    global _fov_empty_since, _egg_seen_sticky_until, _ready_for_next_egg
    global _one_detection_lock, _last_result_box, _last_result_at
    global _fov_visit_active, _scan_track_id, _scan_anchor_box
    global _ghost_hide_log_at, _fov_unlock_log_at, _hud_hold_until
    arr = np.frombuffer(data, dtype=np.uint8)
    full = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if full is None:
        return '', 0.0, False, False, '', 0.0
    # Do NOT anti_bloom before oval lock — highlight crush → detect=0 on glare eggs.
    # Deglare stays on the classify crop only.
    global _egg_streak, _egg_lost

    # Full-res detect while tracking a moving egg — half-res loses blurry ovals.
    fh, fw = full.shape[:2]
    with _track_lock:
        prev_box = _track['box']
        had_track = prev_box is not None and bool(_track.get('confirmed'))
    if (not had_track) and max(fh, fw) > 640:
        small = cv2.resize(full, (max(1, fw // 2), max(1, fh // 2)), interpolation=cv2.INTER_AREA)
        sh, sw = small.shape[:2]
        sx = fw / float(sw)
        sy = fh / float(sh)

        def _up(box):
            x1, y1, x2, y2 = box
            return (
                int(round(x1 * sx)), int(round(y1 * sy)),
                int(round(x2 * sx)), int(round(y2 * sy)),
            )

        fresh = [_up(b) for b in _detect_egg_boxes(small)]
        if not fresh:
            fresh = _detect_egg_boxes(full)
    else:
        fresh = _detect_egg_boxes(full)
    frame = full
    # 2) Always search near the predicted track when following — merge with fresh
    #    so a distant false detect cannot steal / drop a moving egg.
    near = _search_egg_near(frame, prev_box) if had_track else []
    detect_cands = _merge_track_candidates(fresh, near) if had_track else list(fresh)

    # Eggs only — never track hands, tools, wood, metal, belt glare, or camera noise.
    # Starting a NEW lock (empty belt) requires strict=True; soft strict=False is only
    # allowed to coast an already-locked moving egg through brief motion blur.
    egg_only: list = []
    for box in detect_cands:
        if _is_trackable_egg(frame, box, strict=True):
            egg_only.append(box)
    if not egg_only and had_track:
        for box in detect_cands:
            if _is_trackable_egg(frame, box, strict=False):
                egg_only.append(box)
                break
    if egg_only:
        detect_cands = egg_only[:1]  # one egg track only
    elif detect_cands and had_track:
        b0 = detect_cands[0]
        # Coast only if still a real egg (strict=False allows brief soft JPEG).
        detect_cands = [b0] if _is_trackable_egg(frame, b0, strict=False) else []
    else:
        # Detector found nothing trackable — idle pad stays idle.
        detect_cands = []

    if detect_cands:
        _egg_streak += 1
        _egg_lost = 0
    else:
        _egg_streak = 0
        _egg_lost += 1

    # Active 5s SCAN — hold the same egg box continuously (no on/off flicker).
    # After a grade is locked, keep the SAME track id until the egg leaves FOV.
    with _scan_lock:
        scan_hold = bool(
            float(_scan.get('start') or 0.0) > 0.0
            and not _scan.get('decided')
            and not _scan.get('committed')
        )
        scan_already_decided = bool(_scan.get('decided'))
    # Hold ONE track per egg: mid-SCAN, after grade, or hard 1-detection lock.
    track_hold = bool(
        scan_hold
        or scan_already_decided
        or _fov_egg_committed
        or _one_detection_lock
    )

    def _drop_false_lock(*, force: bool = False) -> None:
        """Clear tracker + cancel unfinished SCAN on non-egg / empty pad."""
        global _egg_seen_sticky_until, _fov_visit_active
        global _scan_track_id, _scan_anchor_box
        # Mid-5s SCAN keeps the oval; post-result empty pad may force-clear oval.
        if track_hold and not force:
            return
        _clear_tracker()
        with _scan_lock:
            if force or (not _scan.get('decided') and not _scan.get('committed')):
                # Keep decided/committed flags when force-clearing a ghost oval
                # so 1-detection lock is not lost.
                if not force:
                    _reset_scan()
                else:
                    _scan['start'] = 0.0
        if force:
            # Hide oval only — do NOT re-arm FOV visit (that spam-unlocked forever).
            _set_live_hud(None, '', 0.0, 0)
        # Drop FOV sticky unless a real Clean/Crack GATE latch is active.
        now_g = time.monotonic()
        if (not force) and now_g >= _clean_hold_until and now_g >= _reject_hold_until:
            _egg_seen_sticky_until = 0.0

    # Several solid egg frames before a NEW track (blocks empty-pad noise SCAN).
    can_start = _egg_streak >= EGG_CONFIRM_FRAMES
    # Remove tracker promptly when the egg is no longer visible in the camera.
    if (
        had_track
        and not detect_cands
        and _egg_lost >= 3
        and not track_hold
    ):
        _drop_false_lock(force=True)
        track_box, track_id = None, 0
        had_track = False
    # Mid-SCAN: if the egg actually left the camera, remove the tracker instead of freezing forever.
    if (
        scan_hold
        and not detect_cands
        and _egg_lost >= max(5, EGG_LOST_GRACE)
    ):
        _drop_false_lock(force=True)
        track_box, track_id = None, 0
        had_track = False
        scan_hold = False
        track_hold = bool(_one_detection_lock or _fov_egg_committed)
    # Post-result: hide tracker as soon as the graded egg cannot be seen in the camera.
    if (
        track_hold
        and not scan_hold
        and not detect_cands
        and _egg_lost >= 3
    ):
        now_gh = time.monotonic()
        if (now_gh - _ghost_hide_log_at) > 2.0:
            _ghost_hide_log_at = now_gh
            print(
                '[track] egg not in camera — remove tracker (hold 1-scan lock until FOV clear)',
                flush=True,
            )
        _drop_false_lock(force=True)
        track_box, track_id = None, 0
        had_track = False
        track_hold = bool(_one_detection_lock or _fov_egg_committed)
    if had_track or track_hold:
        # Mid-scan / post-result: keep last box even if this JPEG blinks.
        if track_hold and not detect_cands:
            with _track_lock:
                if _track['box'] is not None:
                    _track['confirmed'] = True
                    # Freeze miss counter so coast logic cannot erase the box.
                    _track['miss'] = 0
                    track_box = _track['box']
                    track_id = int(_track['id'] or 0)
                else:
                    track_box, track_id = None, 0
        else:
            track_box, track_id = _update_tracker(
                detect_cands, keep=True, frame=frame,
            )
            # Need several fails in a row before drop — one soft JPEG must not blink oval off.
            global _track_fail_streak
            if track_box is not None and not track_hold:
                if _is_trackable_egg(frame, track_box, strict=False) or bool(detect_cands):
                    _track_fail_streak = 0
                else:
                    _track_fail_streak += 1
                    # Motion blur needs more fails before drop (conveyor smear).
                    with _track_lock:
                        spd = (
                            float(_track.get('vx') or 0.0) ** 2
                            + float(_track.get('vy') or 0.0) ** 2
                        ) ** 0.5
                    fail_need = 5 if spd >= 2.5 else 3
                    if _track_fail_streak >= fail_need:
                        _drop_false_lock()
                        track_box, track_id = None, 0
                        had_track = False
                        _track_fail_streak = 0
            else:
                _track_fail_streak = 0
    elif can_start and detect_cands:
        track_box, track_id = _update_tracker(detect_cands, keep=False, frame=frame)
        # New lock: auto-SCAN as soon as a real egg locks. Prefer strict; soft
        # fallback keeps close-up / marked eggs from stalling with no Scanning.
        # Fixture/metal/wood/shell gates still apply inside _is_trackable_egg.
        if track_box is not None:
            lock_fr = frame
            try:
                med_l, _, _ = _frame_bloom_stats(frame)
                if (not CAM_AEC_ENABLE) or med_l < 60.0:
                    lock_fr = _boost_for_detect(frame)
            except Exception:
                lock_fr = frame
            # Require strict egg verification for a brand-new lock so empty-belt noise/glare never triggers Scanning.
            ok_lock = (
                _is_trackable_egg(lock_fr, track_box, strict=True)
                or _is_trackable_egg(frame, track_box, strict=True)
            )
            if not ok_lock:
                _drop_false_lock()
                track_box, track_id = None, 0
    else:
        track_box, track_id = None, 0
        if not had_track and not scan_hold:
            _clear_tracker()

    # Coast through motion during SCAN and while following a moving belt egg.
    miss_limit = max(TRACK_MISS_MAX, 14) if track_hold else TRACK_MISS_MAX
    with _track_lock:
        track_miss = int(_track.get('miss') or 0)
        coasting = bool(
            had_track
            and _track['box'] is not None
            and bool(_track.get('confirmed'))
            and track_miss < miss_limit
        )
        tracking = (
            _track['box'] is not None
            and bool(_track.get('confirmed'))
            and (
                track_hold
                or bool(detect_cands)
                or coasting
            )
        )
        if tracking:
            track_box = _track['box']
            track_id = int(_track['id'] or 0)
        else:
            track_box = None
            track_id = 0
            if not detect_cands and track_miss >= miss_limit and not track_hold:
                _track['confirmed'] = False
                _track['box'] = None

    # eggSeen / SCAN: keep lock while conveyor motion blurs a few frames.
    # After a grade, do NOT keep egg_visual forever without a live detect —
    # that blocked FOV-clear and the next egg never started Scanning.
    if scan_hold:
        egg_ok = True  # mid-SCAN coast may be soft JPEG
    elif track_box is None:
        egg_ok = False
    elif bool(detect_cands):
        # Live detect this frame — soft OK so first lock can open Scanning.
        egg_ok = (
            _is_trackable_egg(frame, track_box, strict=True)
            or _is_trackable_egg(frame, track_box, strict=False)
        )
    elif track_hold and (_one_detection_lock or _fov_egg_committed):
        # Graded egg left / blink — allow brief coast only, then FOV-clear.
        egg_ok = _egg_lost < max(3, min(5, EGG_LOST_GRACE // 2))
    elif coasting:
        # Moving egg still in FOV — coast keeps Scanning / classify alive.
        egg_ok = True
    else:
        egg_ok = False
    egg_visual = bool(
        tracking
        and track_box is not None
        and egg_ok
        and (
            scan_hold
            or bool(detect_cands)
            or coasting
            or (track_hold and egg_ok)
        )
    )
    # Do not clear lock on a single soft frame — coast keeps the oval stable.
    shaped_now = [tuple(int(round(v)) for v in track_box)] if egg_visual else []
    # Adaptive CAM exposure even before lock — glare slam darkens for next frames.
    _maybe_adapt_cam_aec(frame, track_box, bool(egg_visual))

    # Every physical egg gets its OWN 5s SCAN + Clean/Crack/Dirty.
    # Track flicker on the SAME egg must not restart; a NEW egg must never
    # inherit the previous egg's votes/result.
    global _classify_tick, _scan_track_id, _fov_visit_active, _scan_anchor_box
    scanning_now = False
    scan_hits = 0
    scan_decided_early = ''
    with _scan_lock:
        scanning_now = bool(_scan.get('start', 0.0) > 0.0 and not _scan.get('decided'))
        scan_hits = int(_scan.get('hits') or 0)
        scan_decided_early = str(_scan.get('decided') or '')

    if egg_visual and track_id:
        tid = int(track_id)
        visit_done = bool(scan_decided_early) or bool(_fov_egg_committed)
        jumped = _boxes_are_different_eggs(_scan_anchor_box, track_box)
        ref_box = _last_result_box or _scan_anchor_box
        same_tracked_egg = (
            (_one_detection_lock or _fov_egg_committed)
            and _scan_track_id > 0
            and tid == _scan_track_id
        )
        # Prior egg was removed (FOV cleared) OR a brand-new track clearly jumped = next egg.
        # Never treat the same tracked rolling egg as a "next egg".
        next_egg = (
            not same_tracked_egg
            and (_one_detection_lock or _fov_egg_committed or _ready_for_next_egg)
            and track_box is not None
            and (
                bool(_ready_for_next_egg)
                or _boxes_are_different_eggs(ref_box, track_box)
            )
        )
        if next_egg:
            # Cycle: previous egg result done → reset → this egg gets its own SCAN.
            print(
                f'[scan] next egg in FOV (#{_scan_track_id}→#{tid}) — '
                f'reset cycle, start new SCAN',
                flush=True,
            )
            _unlock_egg_cycle(why='next-egg')
            _ready_for_next_egg = False
            _begin_egg_scan(tid, track_box, why='next-egg')
            scan_decided_early = ''
            scanning_now = True
            visit_done = False
            hold_fresh = True
        elif _one_detection_lock or _fov_egg_committed:
            # Same egg already graded — keep following it, NEVER scan it a 2nd time
            # while it remains visible in the camera.
            visit_done = True
            hold_fresh = False
            _fov_visit_active = True
            if track_box is not None:
                _scan_anchor_box = tuple(float(v) for v in track_box)
                _last_result_box = tuple(float(v) for v in track_box)
            if tid:
                _scan_track_id = int(tid)
        elif not _fov_visit_active or _ready_for_next_egg:
            # Fresh egg after FOV clear / prior result removed — start SCAN.
            _ready_for_next_egg = False
            _begin_egg_scan(tid, track_box, why='entered')
            scan_decided_early = ''
            scanning_now = True
            visit_done = False
            hold_fresh = True
        elif (
            not scanning_now
            and not visit_done
            and not _one_detection_lock
            and not _fov_egg_committed
            and not scan_decided_early
        ):
            # Egg is locked but SCAN never started — auto-start once.
            # Never use this after No Result / grade (visit_done / lock above).
            _begin_egg_scan(tid, track_box, why='auto-seen')
            scan_decided_early = ''
            scanning_now = True
            visit_done = False
            hold_fresh = True
        elif visit_done:
            # After result on this egg: follow oval, never re-SCAN until leave/next.
            hold_fresh = False
            if tid != int(_scan_track_id):
                print(
                    f'[track] re-id #{_scan_track_id}→#{tid} after result — '
                    f'hold grade until egg leaves',
                    flush=True,
                )
                _scan_track_id = tid
            if track_box is not None:
                _scan_anchor_box = tuple(float(v) for v in track_box)
        elif jumped and tid != int(_scan_track_id):
            # Mid-SCAN: tracker re-id must NOT wipe votes.
            hold_fresh = False
            print(
                f'[track] hold #{_scan_track_id}→#{tid} mid-SCAN '
                f'(hits={scan_hits} jumped={jumped}) — keep SCAN votes',
                flush=True,
            )
            _scan_track_id = tid
            if track_box is not None:
                _scan_anchor_box = tuple(float(v) for v in track_box)
        else:
            hold_fresh = False
            if tid != int(_scan_track_id):
                print(
                    f'[track] re-id #{_scan_track_id}→#{tid} — same egg SCAN continues',
                    flush=True,
                )
                _scan_track_id = tid
            if track_box is not None:
                _scan_anchor_box = tuple(float(v) for v in track_box)
    else:
        hold_fresh = False

    # Never run TF before the egg is locked — TF was blocking first detect.
    _classify_tick += 1
    # After THIS egg's result: skip TF until THIS egg leaves OR next egg starts.
    if hold_fresh:
        hold_result = False
    else:
        hold_result = bool(scan_decided_early) or bool(_fov_egg_committed)
    run_model = bool(CLASSIFY_TF) and bool(egg_visual) and not hold_result and (
        scanning_now or not scan_decided_early
    )
    label = str(metrics.get('lastLabel') or 'Empty Model')
    confidence = float(metrics.get('lastConfidence') or 0.0)
    scores: dict = {}
    boxes = shaped_now
    # Relay: classify every vision tick so SCAN gets scores inside 3s.
    use_relay_frame = QUALITY_RELAY and QUALITY_ENGINE in (
        'tflite_relay', 'relay', 'tflite',
    )
    classify_this_tick = use_relay_frame or (_classify_tick % 2 == 1)
    if run_model and classify_this_tick:
        try:
            focus_box = shaped_now[0] if shaped_now else None
            # Relay/TFLite: raw frame only (deglare zeroed weight1 scores).
            if use_relay_frame or focus_box is None:
                model_frame = frame
            else:
                model_frame = _deglare_crop(frame, focus_box)
            if _tf_ready:
                # Never block vision on YOLO — 3.5s wait froze Live motion.
                # Sidecar is async; SCAN accumulates peaks as results arrive.
                label, confidence, scores = _classify_via_sidecar(
                    model_frame,
                    focus_box,
                    timeout=0.0,
                )
                boxes = shaped_now
            else:
                label, confidence, scores, boxes = classify_frame(
                    model_frame, focus_box,
                )
                _set_tf_last(label, confidence, scores)
        except Exception as exc:
            # Never abort egg tracking because TF failed — HUD would stick on waiting egg.
            if _classify_tick % 30 == 1:
                print(f'[classify] skip (vision-only): {exc}', flush=True)
            scores = {}
            boxes = shaped_now
    elif run_model:
        # Reuse last hybrid scores on skipped ticks.
        if isinstance(_tf_last, (tuple, list)) and len(_tf_last) >= 3:
            label, confidence, scores = (
                str(_tf_last[0]), float(_tf_last[1] or 0.0), dict(_tf_last[2] or {}),
            )
            boxes = shaped_now
    seen = False
    picked = 'Empty Model'
    pconf = 0.0
    scanning = False
    shown = ''
    reject = False
    identified = False
    cat = None

    if egg_visual:
        seen = True  # oval on belt already confirmed by detector + tracker
        _egg_in_view = True
        _last_seen_egg = True
        _fov_empty_since = 0.0
        _note_egg_seen_for_gate(True)
        # Finished THIS egg's SCAN — hold result + follow tracker until egg leaves.
        with _scan_lock:
            scan_decided = str(_scan.get('decided') or '')
            scan_done = bool(scan_decided) and bool(_scan.get('committed'))
            scan_locked = bool(scan_decided)
        # After commit the ballot is reset — hold grade via FOV lock / pipe, not votes.
        if (
            _fov_egg_committed
            or _one_detection_lock
            or scan_locked
            or (_fov_egg_committed and scan_done)
        ):
            with _egg_pipe_lock:
                pipe_cam = str(_egg_pipe.get('camera') or '')
            with _scan_lock:
                if _scan.get('start'):
                    _scan['last_seen'] = time.monotonic()
            held = pipe_cam or scan_decided or str(metrics.get('lastLabel') or '')
            # Prefer explicit No Result over a leftover pipe Clean from a prior egg.
            if 'no result' in str(scan_decided).lower() or (
                'no result' in str(metrics.get('lastLabel') or '').lower()
                and not pipe_cam
            ):
                held = 'No Result'
            low = held.lower()
            # Locked Clean can still upgrade once to Dirty/Crack so GATE+QUALITY fire.
            if (
                'no result' not in low
                and ('clean' in low or 'no crack' in low or low == 'clean')
                and not ('crack' in low and 'no crack' not in low)
                and 'dirty' not in low
                and isinstance(scores, dict)
            ):
                raw_good, raw_crack, raw_dirty = _score_buckets(scores)
                raw_crack = max(
                    raw_crack,
                    float((scores or {}).get('_dbg_crack_raw') or 0.0),
                )
                raw_dirty = max(
                    raw_dirty,
                    float((scores or {}).get('_dbg_dirty_raw') or 0.0),
                )
                if (
                    raw_dirty >= DIRTY_SCORE_MIN
                    and raw_dirty >= raw_crack + 4.0
                    and raw_dirty >= raw_good + 8.0
                ):
                    _commit_camera_detection('Dirty Egg', raw_dirty)
                    held, pipe_cam = 'Dirty', 'Dirty'
                    low = 'dirty'
                elif (
                    raw_crack >= CRACK_SCORE_MIN
                    and raw_crack >= raw_dirty + 4.0
                    and raw_crack >= raw_good + 8.0
                ):
                    _commit_camera_detection('Crack Egg', raw_crack)
                    held, pipe_cam = 'Crack', 'Crack'
                    low = 'crack'
            if 'no result' in low:
                picked, shown = 'No Result', 'No Result'
            elif ('dirty' in low and 'crack' in low) or 'dirty-crack' in low or 'dirty_crack' in low:
                picked, shown = 'Dirty-Crack Egg', 'Dirty-Crack Egg'
            elif 'dirty' in low:
                picked, shown = 'Dirty Egg', 'Dirty Egg'
            elif 'crack' in low and 'no crack' not in low:
                picked, shown = 'Crack Egg', 'Crack Egg'
            elif 'clean' in low or 'no crack' in low:
                picked, shown = 'Clean Egg', 'Clean Egg'
            else:
                picked = str(metrics.get('lastLabel') or 'Clean Egg')
                shown = picked
            pconf = float(metrics.get('lastConfidence') or SCAN_RESULT_CONF)
            scanning = False
            metrics['lastLabel'] = picked
            metrics['lastConfidence'] = pconf
        else:
            # Keep shell scan + HUD while locked. Never clear scale-await in FOV —
            # that re-opened a second Crack/Clean count on the same egg.
            raw_good, raw_crack, raw_dirty = _score_buckets(scores)
            # Prefer raw YOLO peaks for shell override (before _apply_shell gates).
            raw_crack = max(
                raw_crack,
                float((scores or {}).get('_dbg_crack_raw') or 0.0),
            )
            raw_dirty = max(
                raw_dirty,
                float((scores or {}).get('_dbg_dirty_raw') or 0.0),
            )
            glare_frac = max(
                _egg_glare_fraction(frame, shaped_now[0]) if shaped_now else 0.0,
                float(_last_raw_glare or 0.0),
            )
            use_relay_live = QUALITY_RELAY and QUALITY_ENGINE in (
                'tflite_relay', 'relay', 'tflite',
            )
            if use_relay_live:
                verdict = _relay_verdict()
                relay_label = str((verdict or {}).get('label') or '').lower()
                if relay_label in ('clean', 'crack', 'dirty', 'dirty-crack'):
                    # Same verdict the relay sent for this frame — HUD, SCAN and
                    # grade can no longer disagree about the same egg.
                    shell = relay_label
                else:
                    # Fallback only when the relay has not answered this frame.
                    if (
                        raw_crack >= _relay_crack_floor
                        and not (raw_dirty >= raw_crack + 20.0)
                        and not (raw_good >= 75.0 and raw_crack < 40.0)
                        and (_relay_crack_margin <= 0.0 or raw_crack >= raw_good + _relay_crack_margin)
                    ):
                        shell = 'crack'
                    elif raw_dirty >= 28.0 and (raw_dirty >= raw_good or (raw_dirty >= 35.0 and raw_dirty + 10.0 >= raw_good)):
                        shell = 'dirty'
                    elif raw_good >= 1.0:
                        shell = 'clean'
                    else:
                        shell = ''
                # Do NOT call _apply_shell / CV crack-promote — that forced Dirty→Crack 100%.
            else:
                shell = _shell_quality(frame, shaped_now[0]) if shaped_now else ''
                if shell == '' and glare_frac >= 0.16:
                    shell = 'glare'
                # Hot Crack YOLO beats false Dirty shell CV every tick.
                if (
                    shaped_now
                    and raw_crack >= 72.0
                    and raw_crack >= raw_dirty + 5.0
                    and shell in ('', 'glare', 'dirty')
                ):
                    shell = 'crack'
                # CV scores already encode shell; only promote crack when peak is hot.
                elif shaped_now and shell in ('', 'glare'):
                    if (
                        raw_crack >= max(CRACK_SCORE_MIN, 60.0)
                        and raw_crack >= raw_dirty + max(4.0, DEFECT_MARGIN - 4.0)
                    ):
                        shell = 'crack'
                # Legacy .pt only: gate scores with shell CV.
                if shell:
                    scores = _apply_shell(scores or {}, shell)
            picked, pconf = _scan_egg(True, scores, shell, glare_frac)
            scanning = picked == 'Scanning'
            commit_now = False
            commit_label = ''
            commit_conf = 0.0
            with _scan_lock:
                if _scan['decided']:
                    picked = _scan['decided']
                    pconf = max(float(pconf or 0.0), float(SCAN_RESULT_CONF))
                    _scan['last_seen'] = time.monotonic()
                    scanning = False
                    # Remap any legacy Uncertain to Clean before commit.
                    if 'uncertain' in str(picked).lower():
                        picked = 'Clean Egg'
                        _scan['decided'] = 'Clean Egg'
                    # Empty Model / non-grade: lock No Result once — never
                    # reset+re-SCAN the same egg (that caused Scanning↔No Result loop).
                    if not counting_category(picked):
                        _lock_no_result(why=f'non-grade:{picked}')
                        picked = 'No Result'
                        scanning = False
                        pconf = 0.0
                    elif not _scan.get('committed'):
                        commit_now = True
                        commit_label = picked
                        commit_conf = pconf
                elif _scan['start'] > 0.0:
                    picked = 'Scanning'
                    scanning = True
            if commit_now:
                rid = _commit_camera_detection(commit_label, commit_conf)
                if rid:
                    # Arm HUD with the graded class now — paint path below uses it.
                    snap_box = _scan_anchor_box or _last_result_box or track_box
                    if snap_box is not None:
                        _set_live_hud(
                            snap_box,
                            commit_label,
                            float(commit_conf or SCAN_RESULT_CONF),
                            int(track_id or _scan_track_id or 0),
                        )
                        _hud_hold_until = time.monotonic() + float(
                            SAME_EGG_HOLD_SEC
                        )
                    picked = commit_label
                    scanning = False
                    pconf = float(commit_conf or SCAN_RESULT_CONF)
                else:
                    # Commit rejected — hold No Result (do NOT restart SCAN).
                    _lock_no_result(why='commit-rejected')
                    picked = 'No Result'
                    scanning = False
                    pconf = 0.0
            # While 5s SCAN is running, HUD + overlay MUST say Scanning (not Clean).
            if scanning:
                picked = 'Scanning'
                shown = 'Scanning'
                pconf = max(pconf, 1.0)
                metrics['lastLabel'] = 'Scanning'
                metrics['lastConfidence'] = round(max(pconf, 1.0), 1)
            elif is_empty_frame(picked) or picked == 'Waiting Scale':
                picked = (
                        'Waiting Scale' if picked == 'Waiting Scale' else 'Egg'
                )
                pconf = max(pconf, 1.0)
            cat = counting_category(picked)
            reject = cat == 'crackedEggs'
            identified = cat in ('crackedEggs', 'dirtyEggs', 'goodEggs')
            if scanning:
                pass  # keep Scanning label above
            elif cat == 'crackedEggs':
                metrics['lastLabel'] = 'Crack Egg'
                picked = 'Crack Egg'
            elif cat == 'dirtyEggs':
                metrics['lastLabel'] = 'Dirty Egg'
                picked = 'Dirty Egg'
            elif cat == 'goodEggs':
                metrics['lastLabel'] = 'Clean Egg'
                picked = 'Clean Egg'
            else:
                metrics['lastLabel'] = picked
            if not scanning:
                metrics['lastConfidence'] = round(max(pconf, 1.0), 1)
            if 'no result' in str(picked).lower():
                shown = 'No Result'
            else:
                shown = _camera_label(picked) or (
                    'Waiting' if picked == 'Waiting Scale' else 'Clean'
                )
        # Do NOT attach weight while the egg is still in the camera FOV.
        # Grams must come from DevKit POST /weight after the egg reaches the pad.
    else:
        # No real egg oval — never keep SCAN / eggSeen on empty pad or fixtures.
        now_miss = time.monotonic()
        with _scan_lock:
            unfinished = (
                _scan['start'] > 0.0
                and not _scan.get('decided')
                and not _scan.get('committed')
            )
        if unfinished:
            # Keep the straight 5s clock going through brief oval loss.
            # Only cancel if the egg has been gone longer than the remaining scan.
            with _scan_lock:
                started = float(_scan.get('start') or 0.0)
                left = (SCAN_SEC - (now_miss - started)) if started > 0.0 else 0.0
            if left <= 0.0:
                # Window finished while oval was missing — finalize from votes.
                picked_done, peak_conf = _scan_egg(False, {}, '')
                committed_now = False
                if counting_category(picked_done):
                    rid_done = _commit_camera_detection(
                        picked_done,
                        max(float(peak_conf or 0.0), float(SCAN_RESULT_CONF)),
                    )
                    committed_now = bool(rid_done)
                # NEVER unlock here — that restarted SCAN↔No Result on flicker.
                if committed_now or _fov_egg_committed or _one_detection_lock:
                    _fov_visit_active = True
                    _fov_egg_committed = True
                    _one_detection_lock = True
                else:
                    _lock_no_result(why='scan-miss-empty')
                    picked = 'No Result'
                    shown = 'No Result'
                _fov_empty_since = now_miss
                if now_miss >= _clean_hold_until and now_miss >= _reject_hold_until:
                    _egg_seen_sticky_until = 0.0
            elif _egg_lost >= max(int(EGG_LOST_GRACE) * 3, int(EGG_LOST_GRACE)):
                print('[scan] egg gone mid-scan - cancel hold (no re-SCAN)', flush=True)
                # Cancel unfinished SCAN but keep 1-detection lock if already graded;
                # otherwise lock No Result so flicker cannot start a new loop.
                if _one_detection_lock or _fov_egg_committed:
                    with _scan_lock:
                        _reset_scan()
                else:
                    _lock_no_result(why='scan-cancelled-gone')
                _fov_empty_since = now_miss
                if now_miss >= _clean_hold_until and now_miss >= _reject_hold_until:
                    _egg_seen_sticky_until = 0.0
            else:
                # Coast: still Scanning until SCAN_SEC — keep tracker + eggSeen.
                # Do NOT reset here — that aborted every mid-SCAN empty-pad frame.
                _scan_egg(False, {}, '')
                _egg_in_view = True
                scanning = True
                picked = 'Scanning'
                metrics['lastLabel'] = 'Scanning'
                with _track_lock:
                    if _track.get('box') is not None:
                        _track['confirmed'] = True
                        _track['miss'] = 0
        if _fov_empty_since <= 0.0 and not unfinished:
            _fov_empty_since = now_miss
        empty_for = (now_miss - _fov_empty_since) if _fov_empty_since > 0.0 else 0.0
        sustained_miss = _egg_lost >= max(3, min(EGG_LOST_GRACE, 6))
        # After a result, require a REAL empty pad — short clear re-scanned the same egg.
        clear_need = float(FOV_CLEAR_SEC)
        with _scan_lock:
            post_result = bool(_scan.get('decided') or _scan.get('committed'))
        if post_result or _fov_egg_committed or _one_detection_lock:
            # After grade + remove: unlock quickly so the next egg shows Scanning.
            clear_need = float(FOV_CLEAR_AFTER_RESULT_SEC)
            sustained_miss = _egg_lost >= max(2, min(4, int(EGG_LOST_GRACE)))
        # Never clear FOV mid-scan — wait until the SCAN window finishes.
        fov_clear = (
            sustained_miss
            and empty_for >= clear_need
            and not unfinished
            and not detect_cands
        )
        with _egg_pipe_lock:
            still_waiting = bool(_egg_pipe.get('awaiting_weight'))
            pipe_cam = str(_egg_pipe.get('camera') or '')
            if still_waiting and not float(_egg_pipe.get('left_fov_at') or 0.0):
                _egg_pipe['left_fov_at'] = now_miss
        if fov_clear:
            # Egg fully left camera → unlock cycle; next egg gets a fresh SCAN.
            was_visit = (
                bool(_fov_visit_active)
                or bool(_scan_track_id)
                or bool(_fov_egg_committed)
                or bool(_one_detection_lock)
            )
            if was_visit or post_result:
                _unlock_egg_cycle(why='fov-clear')
                _ready_for_next_egg = True
                _set_live_hud(None, '', 0.0, 0)
                if (now_miss - _fov_unlock_log_at) > 1.0:
                    _fov_unlock_log_at = now_miss
                    print(
                        '[fov] egg left camera — cycle reset; '
                        'next egg = new tracker+SCAN',
                        flush=True,
                    )
                # Keep weight-wait pipe if Clean still needs grams; clear visit otherwise.
                if not still_waiting:
                    with _egg_pipe_lock:
                        _egg_pipe['id'] = ''
                        _egg_pipe['camera'] = ''
                        _egg_pipe['category'] = ''
                        _egg_pipe['weighed'] = False
                        _egg_pipe['opened_at'] = 0.0
                        _egg_pipe['left_fov_at'] = 0.0
                # Clear tracker so the next oval is a fresh track id (new SCAN).
                _clear_tracker()
        # Mid-SCAN coast already set egg_in_view — do not clear it here.
        if not unfinished:
            _last_seen_egg = False
            _egg_in_view = False
        # Keep GATE hold after a real commit so DevKit can swing during travel.
        # Keep the committed Clean/Crack label for Live Inspection while scale waits.
        if (still_waiting or _fov_egg_committed) and pipe_cam:
            if 'dirty' in pipe_cam.lower():
                shown = 'Dirty Egg'
            elif 'crack' in pipe_cam.lower():
                shown = 'Crack Egg'
            else:
                shown = 'Clean Egg'
            picked = shown
            pconf = float(metrics.get('lastConfidence') or SCAN_RESULT_CONF)
        elif sustained_miss and not _fov_egg_committed:
            metrics['lastLabel'] = 'Empty Model'
            metrics['lastConfidence'] = 0.0
            # Idle pad — clear stale FOV sticky so DevKit eggSeen goes false.
            if now_miss >= _clean_hold_until and now_miss >= _reject_hold_until:
                _egg_seen_sticky_until = 0.0

    # Paint SCAN tracker during the 5s watch; swap to Clean/Crack/Dirty after.
    global _classify_n
    with _raw_lock:
        fresh_raw = _last_raw or bytes(data)
        view_seq = int(_raw_seq or 0)
    with _jpeg_lock:
        _last_jpeg = fresh_raw
        _last_jpeg_at = time.monotonic()
    try:
        hud_label = picked or label or ''
        with _scan_lock:
            scan_result = str(_scan.get('decided') or '')
        with _egg_pipe_lock:
            pipe_hud = str(_egg_pipe.get('camera') or '')
        if scanning:
            hud_label = 'Scanning'
        elif 'no result' in scan_result.lower() or 'no result' in str(hud_label).lower():
            hud_label = 'No Result'
        elif scan_result and counting_category(scan_result):
            hud_label = scan_result
        elif (_fov_egg_committed or _one_detection_lock) and pipe_hud:
            # Ballot already reset after commit — paint the graded class from pipe.
            hud_label = _label_from_camera(pipe_hud) or pipe_hud
        elif shown and _camera_label(shown) in ('Clean', 'Crack', 'Dirty'):
            hud_label = shown
        elif str(shown).lower() == 'no result' or str(metrics.get('lastLabel') or '').lower() == 'no result':
            hud_label = 'No Result'
        # Oval as soon as the egg is locked — do not wait for SCAN/result HUD.
        show_tracker = bool(track_box is not None and egg_visual)
        if show_tracker and track_box is not None:
            cam_hud = _camera_label(hud_label)
            if 'no result' in str(hud_label).lower():
                hud_label = 'No Result'
            elif not hud_label or cam_hud not in (
                'Clean', 'Crack', 'Dirty', 'SCAN',
            ):
                # Prefer last graded metrics / pipe over a blank yellow oval.
                last_m = str(metrics.get('lastLabel') or '')
                if _camera_label(last_m) in ('Clean', 'Crack', 'Dirty'):
                    hud_label = last_m
                elif pipe_hud:
                    hud_label = _label_from_camera(pipe_hud) or 'SCAN'
                else:
                    hud_label = 'SCAN' if scanning else 'Scanning'
            paint_conf = float(pconf or confidence or metrics.get('lastConfidence') or 0.0)
            if _camera_label(hud_label) in ('Clean', 'Crack', 'Dirty') and paint_conf < 1.0:
                paint_conf = float(metrics.get('lastConfidence') or SCAN_RESULT_CONF)
            _set_live_hud(
                track_box,
                hud_label,
                paint_conf,
                int(track_id or 0),
            )
            # Hold oval: Scanning shorter; graded result longer (config-based).
            hold = float(SCAN_SEC) if scanning else float(SAME_EGG_HOLD_SEC) * 0.5
            if _camera_label(hud_label) in ('Clean', 'Crack', 'Dirty'):
                hold = max(hold, float(SAME_EGG_HOLD_SEC) * 0.5)
            _hud_hold_until = time.monotonic() + hold
            _queue_hud_paint(fresh_raw, view_seq)
        elif scanning or time.monotonic() < _hud_hold_until:
            # Detector miss / brief FOV blink — keep last oval painted.
            if track_box is not None:
                _hud_hold_until = max(_hud_hold_until, time.monotonic() + 3.5)
            _queue_hud_paint(fresh_raw, view_seq)
        elif time.monotonic() >= _hud_hold_until:
            _set_live_hud(None, '', 0.0, 0)
    except Exception as paint_exc:
        if _classify_n % 40 == 0:
            print(f'[live] overlay skip: {paint_exc}', flush=True)
    _apply_inspect_frame(picked, pconf, scores)
    metrics['status'] = 'Running'
    metrics['connected'] = True
    # Never wipe a pending Clean record back to N/A when the egg leaves FOV.
    with _egg_pipe_lock:
        keep_pending = bool(_egg_pipe.get('awaiting_weight')) and str(
            _egg_pipe.get('camera') or ''
        )
    if scanning:
        # Mid-5s watch — status only; tracker stays hidden until result.
        metrics['lastLabel'] = 'Scanning'
    elif shown and _camera_label(shown) in ('Clean', 'Crack', 'Dirty'):
        # After SCAN: publish the result immediately.
        cam_shown = _camera_label(shown)
        metrics['lastLabel'] = (
            'Clean Egg' if cam_shown == 'Clean' else
            'Crack Egg' if cam_shown == 'Crack' else
            'Dirty Egg'
        )
    elif keep_pending:
        cam = str(keep_pending)
        if 'crack' in cam.lower():
            metrics['lastLabel'] = 'Crack Egg'
        elif 'dirty' in cam.lower():
            metrics['lastLabel'] = 'Dirty Egg'
        else:
            metrics['lastLabel'] = 'Clean Egg'
    elif not egg_visual:
        metrics['lastLabel'] = 'N/A'
    _classify_n += 1
    if _classify_n == 1 or _classify_n % 8 == 0:
        with _egg_pipe_lock:
            pipe = f'{_egg_pipe.get("camera") or "-"}/await={_egg_pipe.get("awaiting_weight")}'
        print(
            f'[frame] camera={picked or "—"!r} model={label!r} egg={seen} '
            f'box={"yes" if track_box is not None else "no"} '
            f'detect={len(fresh)} streak={_egg_streak} pipe={pipe}',
            flush=True,
        )
    # Counts happen in _commit_camera_detection; weight attaches separately.
    return label, confidence, reject, identified, picked, pconf


def _stream_url(jpg_url: str) -> str:
    u = (jpg_url or '').strip().rstrip('/')
    if u.endswith('/mjpeg'):
        return u
    if u.endswith('/jpg'):
        return u[:-4] + '/jpg'
    if u.endswith('/stream'):
        return u[:-7] + '/jpg'
    return u + '/jpg'


def _consume_cam_mjpeg_once(jpg_url: str) -> int:
    """Stream continuous :81/mjpeg directly from ESP32-CAM using HTTP chunked decoding.

    IMPORTANT: ESP32 esp_http_server sends :81/mjpeg via httpd_resp_send_chunk()
    (HTTP/1.1 Transfer-Encoding: chunked). Using requests/urllib3 stream=True
    cleanly strips HTTP chunk headers so every multipart JPEG frame starts at
    0xFF 0xD8 and ingests at full native camera FPS with zero frame drops.
    """
    global _cam_lan_ok_at
    if not jpg_url or not jpg_url.startswith('http://'):
        return 0
    rest = jpg_url[len('http://'):]
    host_port = rest.split('/', 1)[0]
    host = host_port.split(':', 1)[0].strip()
    if not host:
        return 0
    mjpeg_url = f'http://{host}:81/mjpeg'
    frames = 0
    sess = requests.Session()
    sess.mount('http://', HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0))
    try:
        with sess.get(mjpeg_url, stream=True, timeout=(2.5, 4.0)) as resp:
            if resp.status_code != 200:
                return 0
            buf = bytearray()
            last_frame_at = time.monotonic()
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    if time.monotonic() - last_frame_at > 4.0:
                        break
                    continue
                buf.extend(chunk)
                latest_jpg = None
                while True:
                    # Prefer Content-Length from ESP32 STREAM_P header when present:
                    cl_idx = buf.find(b'Content-Length:')
                    if cl_idx < 0:
                        cl_idx = buf.find(b'content-length:')
                    if cl_idx >= 0:
                        hdr_end = buf.find(b'\r\n\r\n', cl_idx)
                        if hdr_end < 0:
                            break
                        cl_line_end = buf.find(b'\r\n', cl_idx)
                        try:
                            jlen = int(bytes(buf[cl_idx + 15:cl_line_end]).strip())
                        except ValueError:
                            del buf[: hdr_end + 4]
                            continue
                        body_start = hdr_end + 4
                        if len(buf) < body_start + jlen:
                            break
                        jpg = bytes(buf[body_start: body_start + jlen])
                        del buf[: body_start + jlen]
                        # Trim any leading whitespace if present and verify JPEG SOI:
                        if jpg[:2] != b'\xff\xd8':
                            soi = jpg.find(b'\xff\xd8')
                            if soi >= 0:
                                jpg = jpg[soi:]
                        if len(jpg) >= 200 and jpg[:2] == b'\xff\xd8':
                            latest_jpg = jpg
                        continue
                    # Fallback SOI..EOI framing if boundary lacks Content-Length:
                    soi = buf.find(b'\xff\xd8')
                    if soi < 0:
                        if len(buf) > 4096:
                            del buf[:-64]
                        break
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(b'\xff\xd9', 2)
                    if eoi < 0:
                        if len(buf) > 600_000:
                            buf.clear()
                        break
                    jpg = bytes(buf[: eoi + 2])
                    del buf[: eoi + 2]
                    if len(jpg) >= 200:
                        latest_jpg = jpg
                # Drop any stale intermediate frames that arrived in the same burst;
                # only process and publish the newest frame so latency stays near zero.
                if latest_jpg is not None:
                    _store_live_jpeg(latest_jpg)
                    now = time.monotonic()
                    _cam_lan_ok_at = now
                    last_frame_at = now
                    frames += 1
                    if frames == 1 or frames % 100 == 0:
                        print(
                            f'[mjpeg-lan] streaming {mjpeg_url} frame={frames} bytes={len(latest_jpg)}',
                            flush=True,
                        )
    except Exception:
        pass
    finally:
        try:
            sess.close()
        except Exception:
            pass
    return frames


def grab_worker():
    """Keep live frames fresh: prefer CAM POST, LAN-pull :82 when age grows.

    Same-LAN :82 pull cuts ~1–2s tunnel lag. Short timeouts so an isolated
    extender AP cannot wedge the worker. Never long-blackout the CAM on
    slow internet — LAN retry keeps cameraConnected alive.
    """
    global _cam_lan_ok_at
    push_only = os.environ.get('CAM_PUSH_ONLY', '0').strip().lower() in (
        '1', 'true', 'yes',
    )
    # Pull when the newest frame is older than this (seconds) — 0.035s keeps ~25-30 FPS fluid motion.
    stale_sec = float(os.environ.get('CAM_LAN_PULL_AGE_SEC', '0.035'))
    # Push-first: pull as soon as age grows — low floor keeps live conveyor motion fluid.
    push_stale_sec = max(0.03, min(0.28, stale_sec))
    if push_only:
        # Push-first + LAN catch-up when tunnel stalls (smooth motion).
        print(
            '[worker] live = CAM PUSH first; LAN catch-up if age>0.40s',
            flush=True,
        )
        stale_log_at = 0.0
        miss_streak = 0
        lan_cooldown_until = 0.0
        pull_sess = requests.Session()
        pull_sess.mount(
            'http://',
            HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0),
        )
        while True:
            try:
                with _raw_lock:
                    raw_age = (time.monotonic() - _last_raw_at) if _last_raw_at else 999.0
                now = time.monotonic()
                # Fresh push — stay out of the way.
                if raw_age < 0.08:
                    miss_streak = 0
                    time.sleep(0.008)
                    continue
                # Tunnel stall — short :82 grab. Soft cooldown (not 20s) so motion recovers.
                if raw_age >= 0.12 and now >= lan_cooldown_until:
                    pulled = False
                    for jpg_url in _grab_urls()[:1]:
                        if not jpg_url.startswith('http'):
                            continue
                        try:
                            r = pull_sess.get(
                                jpg_url,
                                timeout=(0.35, 1.80),
                            )
                            body = r.content or b''
                            if (
                                r.status_code == 200
                                and len(body) >= 200
                                and body[:2] == b'\xff\xd8'
                            ):
                                _store_live_jpeg(body)
                                pulled = True
                                miss_streak = 0
                                break
                        except Exception:
                            break
                    if not pulled:
                        miss_streak += 1
                        # Brief backoff only — never leave CAM "offline" for 30s.
                        if miss_streak >= 3:
                            lan_cooldown_until = now + 2.5
                            miss_streak = 0
                            if now - stale_log_at > 20.0:
                                stale_log_at = now
                                print(
                                    '[worker] LAN :82 miss — 2.5s backoff (keep retrying)',
                                    flush=True,
                                )
                    else:
                        _cam_lan_ok_at = now
                    time.sleep(0.008 if pulled else 0.05)
                    continue
                if raw_age >= 2.0 and now - stale_log_at > 8.0:
                    stale_log_at = now
                    print(
                        f'[worker] CAM push age={raw_age:.1f}s (LAN pull catch-up)',
                        flush=True,
                    )
                time.sleep(0.02 if raw_age < 1.0 else 0.06)
            except Exception as exc:
                print(f'[worker] push-only loop: {exc}', flush=True)
                time.sleep(0.2)
        return

    stale_log_at = 0.0
    miss_streak = 0
    url_i = 0
    lan_cooldown_until = 0.0
    pull_sess = requests.Session()
    pull_sess.mount('http://', HTTPAdapter(pool_connections=2, pool_maxsize=2, max_retries=0))
    print(
        f'[worker] live = CAM PUSH + persistent LAN :81/mjpeg + :82/jpg fallback (age>{push_stale_sec:.2f}s)',
        flush=True,
    )
    mjpeg_backoff_until = 0.0
    while True:
        try:
            with _raw_lock:
                raw_age = (time.monotonic() - _last_raw_at) if _last_raw_at else 999.0
            if raw_age < push_stale_sec:
                miss_streak = 0
                time.sleep(0.012)
                continue
            now = time.monotonic()
            if now < lan_cooldown_until:
                if now - stale_log_at > 8.0:
                    stale_log_at = now
                    print(
                        f'[worker] CAM push stale age={raw_age:.1f}s '
                        f'(LAN cooldown — tunnel only)',
                        flush=True,
                    )
                time.sleep(0.05 if raw_age < 2.0 else 0.12)
                continue
            # Prefer continuous persistent :81/mjpeg stream when LAN push is absent/blocked:
            # delivers full smooth FPS over 1 TCP socket instead of 1 HTTP handshake per frame.
            urls = _grab_urls()
            if now >= mjpeg_backoff_until and urls:
                got_mjpeg = _consume_cam_mjpeg_once(urls[0])
                if got_mjpeg > 0:
                    miss_streak = 0
                    url_i = 0
                    lan_cooldown_until = 0.0
                    continue
                mjpeg_backoff_until = time.monotonic() + 3.0
            pulled = False
            ordered = urls[url_i % len(urls):] + urls[: url_i % len(urls)]
            # GC2145 soft-JPEG CAM is often busy encode/push — short timeouts
            # (0.12/0.35) false-missed a live :82 that answers in ~1–2s.
            if raw_age < 1.0:
                to_conn, to_read = 0.25, 0.80
            elif raw_age < 5.0:
                to_conn, to_read = 0.40, 1.50
            else:
                to_conn, to_read = 0.60, 2.20
            for jpg_url in ordered[:2]:
                if not jpg_url.startswith('http'):
                    continue
                try:
                    r = pull_sess.get(
                        jpg_url,
                        timeout=(to_conn, to_read),
                    )
                    body = r.content or b''
                    if (
                        r.status_code == 200
                        and len(body) >= 200
                        and body[:2] == b'\xff\xd8'
                    ):
                        _store_live_jpeg(body)
                        pulled = True
                        miss_streak = 0
                        break
                except Exception:
                    continue
            if not pulled:
                miss_streak += 1
                url_i += 1
                # Never black out LAN for long — slow internet ≠ CAM dead.
                # Short cooldown only so we don't stampede :82.
                if miss_streak >= 3:
                    lan_cooldown_until = now + 1.2
                    miss_streak = 0
                    if now - stale_log_at > 12.0:
                        stale_log_at = now
                        print(
                            '[worker] LAN :82 miss — 1.2s backoff then retry '
                            '(keep CAM online)',
                            flush=True,
                        )
                if miss_streak in (1, 2) or miss_streak % 6 == 0:
                    _discover_cam_async()
            else:
                _cam_lan_ok_at = now
                url_i = 0
                lan_cooldown_until = 0.0
            if now - stale_log_at > 8.0:
                stale_log_at = now
                print(
                    f'[worker] CAM push stale age={raw_age:.1f}s '
                    f'(LAN pull={"ok" if pulled else "miss"})',
                    flush=True,
                )
            time.sleep(0.008 if pulled else (0.04 if raw_age < 1.5 else 0.10))
        except Exception as exc:
            print(f'[worker] grab_worker recovered: {exc}', flush=True)
            time.sleep(0.5)


def _paint_view_fast(raw: bytes) -> bytes:
    """Legacy helper — overlay is painted in _ingest_jpeg via _overlay_live."""
    return raw


# Newest CAM JPEG for smooth motion (separate from painted oval).
# Slim re-encode keeps Cloudflare MJPEG under ~20KB so hand motion stays fluid.
_motion_jpeg = b''
_motion_seq = 0
_motion_at = 0.0
_motion_lock = threading.Lock()
_MOTION_MAX_EDGE = int(os.environ.get('LIVE_MOTION_MAX_EDGE', '1600'))
_MOTION_Q = int(os.environ.get('LIVE_MOTION_Q', '88'))
_motion_slim_lock = threading.Lock()
_motion_slim_busy = False
_motion_slim_pending: bytes | None = None
_motion_slim_pending_seq = 0


def _publish_view(raw: bytes, seq: int | None = None, paint: bool = False) -> None:
    """Publish live JPEG (painted track/SCAN when paint=True)."""
    global _view_jpeg, _view_seq, _view_at, _stream_tick
    global _motion_jpeg, _motion_seq, _motion_at
    if not raw or raw[:2] != b'\xff\xd8':
        return
    # Motion path publishes raw via _motion_jpeg; painted still updates _view_jpeg.
    if not paint:
        with _hud_lock:
            if _hud_box is not None:
                # Keep last painted oval bytes; bump tick so MJPEG wakes.
                # Do not refresh _view_at here — that made stale overlays look "live".
                with _frame_cond:
                    _stream_tick += 1
                    _frame_cond.notify_all()
                return
    now = time.monotonic()
    with _view_lock:
        # Painted frames must replace raw even for the same CAM seq.
        if seq is not None and (not paint) and seq < _view_seq:
            return
        _view_jpeg = raw
        if seq is not None:
            _view_seq = max(int(seq), int(_view_seq))
        else:
            _view_seq += 1
        _view_at = now
    # Feed MJPEG the painted oval so tracker stays on the moving egg (full FOV).
    if paint:
        with _motion_lock:
            out_seq = int(seq) if seq is not None else int(_motion_seq) + 1
            if out_seq >= _motion_seq:
                _motion_jpeg = raw
                _motion_seq = out_seq
                _motion_at = now
    with _frame_cond:
        _stream_tick += 1
        _frame_cond.notify_all()
    if paint and (_view_seq == 1 or _view_seq % 40 == 0):
        print(f'[live] overlay JPEG {len(raw)}B seq={_view_seq}', flush=True)


_sane_tick = 0


def _jpeg_frame_sane(jpg: bytes, deep: bool = False) -> bool:
    """Fast EOI check always; full magenta decode only occasionally (deep=True)."""
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return False
    if b'\xff\xd9' not in jpg[-96:]:
        return False
    if not deep:
        return True
    try:
        fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return False
    if fr is None or getattr(fr, 'size', 0) == 0:
        return False
    h, w = fr.shape[:2]
    if h < 40 or w < 40:
        return False
    # Classic OV2640 brownout: huge magenta/purple slab, almost no green.
    b, g, r = cv2.split(fr)
    mag = float(
        ((r.astype(np.int16) > 155) & (b.astype(np.int16) > 155) & (g.astype(np.int16) < 95)).mean()
    )
    if mag > 0.16:
        return False
    if float(fr.std()) < 6.5:
        return False
    return True


_last_raw_glare = 0.0  # glare fraction BEFORE dim (blocks false Clean)


def _egg_pale_mask(frame):
    """Binary mask of white/cream egg (+ LED glare). Belt stays out."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    pale = cv2.inRange(hsv, (0, 0, 110), (180, 110, 255))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
    pale = cv2.morphologyEx(pale, cv2.MORPH_CLOSE, k)
    pale = cv2.morphologyEx(pale, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    if int(cv2.countNonZero(pale)) < 80:
        g0 = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        pale = cv2.inRange(g0, 175, 255)
        pale = cv2.morphologyEx(pale, cv2.MORPH_CLOSE, k)
    return pale


def _roll_specular_highlights(frame):
    """HARD reduce LED reflection on the egg only — background stays dark.

    User complaint: egg too hayag (bright) → crack/dirty invisible.
    Dim ALL pale-shell pixels, crush white glare cores hardest.
    """
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    pale = _egg_pale_mask(frame)
    if int(cv2.countNonZero(pale)) < 40:
        return frame
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    egg = pale > 0
    f = frame.astype(np.float32)
    # 1) Whole egg shell: pull brightness down (not whole frame).
    dim = egg & (g >= 120.0)
    if bool(dim.any()):
        # Brighter shell → stronger dim (0.45..0.70)
        factor = np.clip(1.15 - (g - 120.0) / 200.0, 0.42, 0.72)
        for c in range(3):
            ch = f[:, :, c]
            ch[dim] = ch[dim] * factor[dim]
            f[:, :, c] = ch
    # 2) Glare cores (≥200): slam to shell-detail gray.
    hot = egg & (g >= 200.0)
    if bool(hot.any()):
        w = np.clip((g - 200.0) / 55.0, 0.0, 1.0)
        for c in range(3):
            ch = f[:, :, c]
            ch[hot] = ch[hot] * (1.0 - w[hot] * 0.92) + 140.0 * (w[hot] * 0.92)
            f[:, :, c] = ch
    out = np.clip(f, 0, 255).astype(np.uint8)
    # 3) Anything still ≥230 on egg — force flat mid-shell tone.
    g2 = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
    core = egg & (g2 >= 230)
    if bool(core.any()):
        out[core] = (138, 138, 138)
    return out


def _raw_glare_fraction(frame) -> float:
    """How blown the egg is BEFORE dim — used to veto Clean."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return 0.0
    pale = _egg_pale_mask(frame)
    n = int(cv2.countNonZero(pale))
    if n < 40:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return float((g >= 235).mean())
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return float((g[pale > 0] >= 230).mean())


def _egg_glare_fraction(frame, box) -> float:
    """Fraction of egg interior that is specular-blown (0..1)."""
    if frame is None or box is None or getattr(frame, 'size', 0) == 0:
        return 0.0
    try:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(round(v)) for v in box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 - x1 < 16 or y2 - y1 < 16:
            return 0.0
        crop = frame[y1:y2, x1:x2]
        mask = _egg_color_mask(crop)
        inside = cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))) > 0
        if int(inside.sum()) < 80:
            g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            return float((g >= 235).mean())
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return float((g[inside] >= 235).mean())
    except Exception:
        return 0.0


def _recover_shell_for_crack(frame):
    """Pull clipped highlights + local contrast so hairline cracks stay visible."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    # 1) Soft highlight roll — do not leave shell at 255 (detail gone).
    lut = np.arange(256, dtype=np.float32)
    mid, hi = 145.0, 255.0
    lut[int(mid):] = mid - 28.0 + (lut[int(mid):] - mid) * (78.0 / (hi - mid))
    lut = np.clip(lut, 0, 255).astype(np.uint8)
    rolled = cv2.LUT(frame, lut)
    # 2) Egg-only CLAHE — boosts fine shell texture without nuking the belt.
    pale = _egg_pale_mask(rolled)
    if int(cv2.countNonZero(pale)) < 80:
        return rolled
    lab = cv2.cvtColor(rolled, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    l2 = clahe.apply(l_ch)
    l_ch = np.where(pale > 0, l2, l_ch)
    out = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    # 3) Light unsharp on egg — hairlines pop without color glitch.
    blur = cv2.GaussianBlur(out, (0, 0), 1.1)
    sharp = cv2.addWeighted(out, 1.35, blur, -0.35, 0)
    mask3 = pale > 0
    out[mask3] = sharp[mask3]
    return out


def _fix_false_chroma(frame):
    """Remove olive/mustard JPEG chroma blotches; keep luminance for cracks."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
    y, cr, cb = cv2.split(ycrcb)
    cr = cv2.GaussianBlur(cr, (11, 11), 0)
    cb = cv2.GaussianBlur(cb, (11, 11), 0)
    # Pull chroma toward neutral — kills false GC2145 olive cast.
    cr = cv2.addWeighted(cr, 0.25, np.full_like(cr, 128), 0.75, 0)
    cb = cv2.addWeighted(cb, 0.25, np.full_like(cb, 128), 0.75, 0)
    return cv2.cvtColor(cv2.merge([y, cr, cb]), cv2.COLOR_YCrCb2BGR)


def _prep_live_jpeg(jpg: bytes) -> tuple[bytes, float]:
    """Deprecated — live view is raw CAM bytes only (no movie filters)."""
    return jpg, 0.0


def _apply_live_zoom_bgr(frame):
    """Live scale. pct=70 → 70% size (zoom out). pct>100 → center crop zoom in."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        pct = float(LIVE_ZOOM_PCT)
    except (TypeError, ValueError):
        return frame
    if abs(pct - 100.0) < 0.5:
        return frame
    pct = max(50.0, min(250.0, pct))
    h, w = frame.shape[:2]
    if h < 40 or w < 40:
        return frame
    # Light edge-preserving unsharp mask to counter soft-JPEG / close-range lens blur.
    def _sharpen(img):
        blur = cv2.GaussianBlur(img, (0, 0), 1.0)
        return cv2.addWeighted(img, 1.35, blur, -0.35, 0)

    if pct > 100.0:
        # Zoom in: keep center (100/pct) of the frame, scale back cleanly.
        keep = 100.0 / pct
        cw = max(16, int(round(w * keep)))
        ch = max(16, int(round(h * keep)))
        x1 = max(0, (w - cw) // 2)
        y1 = max(0, (h - ch) // 2)
        crop = frame[y1:y1 + ch, x1:x1 + cw]
        return _sharpen(cv2.resize(crop, (w, h), interpolation=cv2.INTER_CUBIC))
    # Zoom out: render onto at least a 640px-wide canvas so 70% never downscales
    # a 320x240 GC2145 frame down to blurry 224x168.
    scale = pct / 100.0
    out_w = max(w, 640)
    out_h = max(h, int(round(h * (out_w / float(w)))))
    nw = max(16, int(round(out_w * scale)))
    nh = max(16, int(round(out_h * scale)))
    interp = cv2.INTER_LINEAR if nw >= w else cv2.INTER_AREA
    placed = _sharpen(cv2.resize(frame, (nw, nh), interpolation=interp))
    # Constant dark border color so the 70% padded frame edges never blink/flash.
    out = np.full((out_h, out_w, 3), (18, 15, 13), dtype=np.uint8)
    x0 = (out_w - nw) // 2
    y0 = (out_h - nh) // 2
    out[y0:y0 + nh, x0:x0 + nw] = placed
    return out


def _maybe_zoom_jpeg(jpg: bytes) -> bytes:
    """Re-encode CAM JPEG after LIVE_ZOOM_PCT so Live + YOLO share one FOV."""
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return jpg
    try:
        if abs(float(LIVE_ZOOM_PCT) - 100.0) < 0.5:
            return jpg
    except (TypeError, ValueError):
        return jpg
    try:
        fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None or getattr(fr, 'size', 0) == 0:
            return jpg
        zoomed = _apply_live_zoom_bgr(fr)
        if zoomed is None or zoomed is fr:
            return jpg
        ok, buf = cv2.imencode('.jpg', zoomed, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        return buf.tobytes() if ok else jpg
    except Exception:
        return jpg


def _follow_egg_view_bgr(frame, box):
    """Disabled digital pan/zoom so the camera stays 100% steady during detection."""
    return frame, box


def _live_follow_box():
    """Freshest egg box for digital follow (tracker first — HUD can lag)."""
    with _track_lock:
        if bool(_track.get('confirmed')) and _track.get('box') is not None:
            return tuple(float(v) for v in _track['box'])
    with _hud_lock:
        if _hud_box is not None:
            return tuple(float(v) for v in _hud_box)
    return None


def _motion_follow_jpeg(jpg: bytes) -> bytes:
    """Build the Live MJPEG frame that pans with the moving egg + tracker oval."""
    if not LIVE_FOLLOW_EGG:
        return jpg
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return jpg
    box = _live_follow_box()
    if box is None:
        return jpg
    try:
        fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None or getattr(fr, 'size', 0) == 0:
            return jpg
        # Predict 1 step beyond tracker so rolling eggs stay centered.
        coast = _hud_coast_box(box) or box
        view, mapped = _follow_egg_view_bgr(fr, coast)
        with _hud_lock:
            label = str(_hud_label or '') or 'Scanning'
            conf = float(_hud_conf or 0.0)
            tid = int(_hud_id or 0)
        # Model-only box overlay: never draw circle/oval or non-model SCAN/NO_RESULT trackers.
        try:
            vh, vw = view.shape[:2]
            x1 = max(0, min(vw - 2, int(round(float(mapped[0])))))
            y1 = max(0, min(vh - 2, int(round(float(mapped[1])))))
            x2 = max(x1 + 2, min(vw - 1, int(round(float(mapped[2])))))
            y2 = max(y1 + 2, min(vh - 1, int(round(float(mapped[3])))))
            title = _camera_label(label) or ''
            low_lab = label.lower()
            if 'no result' in low_lab or low_lab in ('empty model', 'empty') or 'scan' in low_lab:
                title = ''
            class_colors = {
                'clean': (139, 14, 139),
                'dirty': (65, 104, 136),
                'crack': (223, 225, 0),
            }
            class_titles = {'clean': 'Clean', 'dirty': 'Dirty', 'crack': 'Crack'}
            with _relay_det_lock:
                relay_dets = list(_relay_last_dets or [])
                relay_age = time.monotonic() - float(_relay_last_at or 0.0)
            drawn_model = False
            if relay_age <= 2.5 and relay_dets:
                best_by_cls: dict[str, dict] = {}
                for d in relay_dets:
                    lab = str(d.get('label') or '').lower()
                    if lab not in class_colors:
                        continue
                    dbox = d.get('box')
                    if not dbox or len(dbox) < 4:
                        continue
                    prev = best_by_cls.get(lab)
                    if prev is None or float(d.get('confidence') or 0.0) >= float(prev.get('confidence') or 0.0):
                        best_by_cls[lab] = d
                for lab, d in best_by_cls.items():
                    dbox = d['box']
                    dx1 = max(0, min(vw - 2, int(round(float(dbox[0])))))
                    dy1 = max(0, min(vh - 2, int(round(float(dbox[1])))))
                    dx2 = max(dx1 + 2, min(vw - 1, int(round(float(dbox[2])))))
                    dy2 = max(dy1 + 2, min(vh - 1, int(round(float(dbox[3])))))
                    dconf = float(d.get('confidence') or 0.0)
                    if 0 < dconf <= 1.0:
                        dconf *= 100.0
                    col = class_colors[lab]
                    cv2.rectangle(view, (dx1, dy1), (dx2, dy2), col, 2, cv2.LINE_AA)
                    tag = f'{class_titles[lab]} {dconf:.0f}%' if dconf > 0.5 else class_titles[lab]
                    tw = max(72, len(tag) * 10)
                    th = 22
                    ty1 = max(0, (dy1 - th - 2) if (dy1 - th - 2) >= 0 else min(vh - th - 1, dy1 + 4))
                    cv2.rectangle(view, (dx1, ty1), (min(vw - 1, dx1 + tw), ty1 + th), col, -1)
                    cv2.putText(
                        view, tag, (dx1 + 4, ty1 + 16),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA,
                    )
                    drawn_model = True
            if not drawn_model and title in ('Clean', 'Dirty', 'Crack'):
                col = {
                    'Clean': (139, 14, 139),
                    'Dirty': (65, 104, 136),
                    'Crack': (223, 225, 0),
                }[title]
                cv2.rectangle(view, (x1, y1), (x2, y2), col, 2, cv2.LINE_AA)
                tag = f'{title} {conf:.0f}%' if conf >= 1.0 else title
                tw = max(72, len(tag) * 10)
                th = 22
                ty1 = max(0, (y1 - th - 2) if (y1 - th - 2) >= 0 else min(vh - th - 1, y1 + 4))
                cv2.rectangle(view, (x1, ty1), (min(vw - 1, x1 + tw), ty1 + th), col, -1)
                cv2.putText(
                    view, tag, (x1 + 4, ty1 + 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA,
                )
        except Exception:
            pass
        ok, buf = cv2.imencode('.jpg', view, [int(cv2.IMWRITE_JPEG_QUALITY), 74])
        return buf.tobytes() if ok else jpg
    except Exception:
        return jpg


_follow_lock = threading.Lock()
_follow_busy = False
_follow_pending: bytes | None = None
_follow_pending_seq = 0


def _build_follow_motion(jpg: bytes, seq: int) -> None:
    """Async egg-follow — drop intermediates so Live pans with the newest egg."""
    global _motion_jpeg, _motion_seq, _motion_at, _stream_tick
    global _follow_busy, _follow_pending, _follow_pending_seq
    cur_jpg = jpg
    cur_seq = seq
    while True:
        try:
            motion = _motion_follow_jpeg(cur_jpg)
            now = time.monotonic()
            with _motion_lock:
                if cur_seq >= _motion_seq:
                    _motion_jpeg = motion
                    _motion_seq = cur_seq
                    _motion_at = now
            with _frame_cond:
                _stream_tick += 1
                _frame_cond.notify_all()
        except Exception as exc:
            print(f'[live] follow motion fail: {exc}', flush=True)
        with _follow_lock:
            if _follow_pending is not None:
                cur_jpg = _follow_pending
                cur_seq = int(_follow_pending_seq)
                _follow_pending = None
                continue
            _follow_busy = False
            return


def _queue_follow_motion(jpg: bytes, seq: int) -> None:
    """Latest-wins follow queue — never block CAM store on decode/crop."""
    global _follow_busy, _follow_pending, _follow_pending_seq
    with _follow_lock:
        if _follow_busy:
            _follow_pending = jpg
            _follow_pending_seq = seq
            return
        _follow_busy = True
    threading.Thread(
        target=_build_follow_motion,
        args=(jpg, seq),
        name='live-follow',
        daemon=True,
    ).start()


# Live UI preview — keep natural look; avoid heavy upscale (motion lag).
# Full raw still feeds YOLO; this path is for /live.jpg humans.
_LIVE_PREVIEW_MAX_EDGE = int(os.environ.get('LIVE_PREVIEW_MAX_EDGE', '1600'))
_LIVE_PREVIEW_Q = int(os.environ.get('LIVE_PREVIEW_Q', '88'))
_preview_lock = threading.Lock()
_preview_busy = False
_preview_pending: bytes | None = None
_preview_pending_seq = 0


def _soft_live_contrast(frame):
    """Optional Live gain when LIVE_DARKEN_* is set (name historic)."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        a = float(LIVE_DARKEN_ALPHA)
        b = int(LIVE_DARKEN_BETA)
        if abs(a - 1.0) < 0.01 and b == 0:
            return frame  # no filter — real CAM JPEG
        # Allow brighten (alpha>1) for dark rooms; clamp sane range.
        return cv2.convertScaleAbs(frame, alpha=max(0.30, min(2.80, a)), beta=max(-20, min(60, b)))
    except Exception:
        return frame


def _auto_boost_dark_frame(frame):
    """Brighten nearly-black Live frames for humans (YOLO still uses raw)."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        mean = float(np.mean(gray))
        if mean >= 88.0:
            return _soft_live_contrast(frame)
        # Aim ~110 mean without clipping everything to white.
        alpha = min(2.60, max(1.15, 110.0 / max(mean, 8.0)))
        beta = int(min(48.0, max(8.0, (100.0 - mean) * 0.55)))
        boosted = cv2.convertScaleAbs(frame, alpha=alpha, beta=beta)
        return _soft_live_contrast(boosted)
    except Exception:
        return _soft_live_contrast(frame)


def _adaptive_scan_contrast(frame):
    """Auto contrast for Live + scan readability under LED reflection.

    CLAHE lifts shell detail; specular bloom is rolled off so cracks/dirt
    stay visible when light reflects on the egg.
    """
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        mean = float(np.mean(gray))
        p95 = float(np.percentile(gray, 95))
        bloom = float((gray >= 228).mean())
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        # Stronger local contrast when glare washes the shell.
        clip = 3.0 if (bloom >= 0.08 or p95 >= 235.0) else 2.2
        if mean < 70.0:
            clip = max(clip, 2.6)
        clahe = cv2.createCLAHE(clipLimit=float(clip), tileGridSize=(8, 8))
        l2 = clahe.apply(l_ch)
        if bloom >= 0.05 or p95 >= 230.0:
            # Soft highlight knee — keep midtones, crush specular cores.
            lf = l2.astype(np.float32)
            hot = lf >= 220.0
            lf[hot] = 210.0 + (lf[hot] - 220.0) * 0.35
            lf = np.clip(lf, 0.0, 255.0)
            l2 = lf.astype(np.uint8)
        out = cv2.cvtColor(cv2.merge([l2, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
        if mean < 85.0:
            alpha = min(2.20, max(1.10, 108.0 / max(mean, 8.0)))
            beta = int(min(36.0, max(6.0, (95.0 - mean) * 0.45)))
            out = cv2.convertScaleAbs(out, alpha=alpha, beta=beta)
        return _soft_live_contrast(out)
    except Exception:
        return _auto_boost_dark_frame(frame)


# Slow Live lift — fixes black Live without light↔dark thrash.
_live_view_gain = 1.0
_live_view_beta = 0.0
_live_view_gain_lock = threading.Lock()


def _deblur_for_view(frame):
    """Sharpen + one-shot dark lift — no per-frame gain hunt (that blinked Live)."""
    global _live_view_gain, _live_view_beta
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        blur = cv2.GaussianBlur(frame, (0, 0), 0.65)
        sharp = cv2.addWeighted(frame, 1.28, blur, -0.28, 0)
        gray = cv2.cvtColor(sharp, cv2.COLOR_BGR2GRAY)
        mean = float(np.mean(gray))
        # Lock gain after first sample — EMA thrash = visible blink flash.
        with _live_view_gain_lock:
            if abs(float(_live_view_gain) - 1.0) < 0.02 and abs(float(_live_view_beta)) < 0.5:
                if 5.0 <= mean < 95.0:
                    _live_view_gain = float(np.clip(105.0 / max(mean, 6.0), 1.05, 2.20))
                    _live_view_beta = float(np.clip((100.0 - mean) * 0.28, 2.0, 36.0))
            a = float(_live_view_gain)
            b = int(round(_live_view_beta))
        if abs(a - 1.0) > 0.03 or abs(b) > 1:
            sharp = cv2.convertScaleAbs(sharp, alpha=a, beta=b)
        return sharp
    except Exception:
        return frame


def _shell_detail_for_view(frame):
    """Reveal the real shell on Live without faking resolution.

    The GC2145 gives us only 320x240 soft JPEG, so the useful fix is local
    contrast + controlled sharpening, not an upscale that invents detail.
    Glare compression is applied AFTER the brightness gain: applying it before
    gain just clips the LED core back to white and hides cracks/dirt again.
    """
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    try:
        base = cv2.GaussianBlur(frame, (0, 0), 0.55)
        sharp = cv2.addWeighted(frame, 1.32, base, -0.32, 0)
        lab = cv2.cvtColor(sharp, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(6, 6))
        l2 = clahe.apply(l_ch)
        out = cv2.cvtColor(cv2.merge([l2, a_ch, b_ch]), cv2.COLOR_LAB2BGR)

        # Brightness gain in float lightness (no premature 255 clipping).
        try:
            gain = max(0.30, min(2.80, float(LIVE_DARKEN_ALPHA)))
            bias = max(-20, min(60, int(LIVE_DARKEN_BETA)))
        except (TypeError, ValueError):
            gain, bias = 1.0, 0

        lab2 = cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
        lf = lab2[:, :, 0].astype(np.float32) * gain + float(bias)

        # Adaptive specular knee: stronger when a large area is blown out.
        blown = float((lf >= 225.0).mean())
        if blown >= 0.06:
            knee = max(140.0, LIVE_GLARE_KNEE - 8.0)
            strength = max(0.05, min(0.60, LIVE_GLARE_STRENGTH))
        else:
            knee = LIVE_GLARE_KNEE + 25.0
            strength = max(0.05, min(0.60, LIVE_GLARE_STRENGTH + 0.15))
        hot = lf > knee
        if hot.any():
            lf[hot] = knee + (lf[hot] - knee) * strength
        lab2[:, :, 0] = np.clip(lf, 0.0, 255.0).astype(np.uint8)
        return cv2.cvtColor(lab2, cv2.COLOR_LAB2BGR)
    except Exception:
        return frame


def _clarity_for_view(frame):
    """Live Camera display path. Raw mode = untouched CAM pixels."""
    if frame is None or getattr(frame, 'size', 0) == 0:
        return frame
    if LIVE_SHELL_DETAIL:
        return _shell_detail_for_view(frame)
    if LIVE_RAW_ONLY:
        return frame
    return _soft_live_contrast(_deblur_for_view(frame))


def _build_live_preview(jpg: bytes, seq: int) -> None:
    """Async preview. LIVE_RAW_ONLY keeps the ESP32 JPEG as-is."""
    global _preview, _preview_at, _preview_busy, _preview_pending, _preview_pending_seq
    try:
        slim = jpg
        if LIVE_RAW_ONLY:
            with _raw_lock:
                if seq >= _raw_seq - 1:
                    _preview = jpg
                    _preview_at = time.monotonic()
            return
        arr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is not None and getattr(arr, 'size', 0) > 0:
            view = _clarity_for_view(arr)
            h, w = view.shape[:2]
            # Mild upscale of soft CIF — LINEAR keeps a natural CAM look.
            target = max(480, min(1600, int(_LIVE_PREVIEW_MAX_EDGE)))
            edge = max(h, w)
            if edge < target:
                scale = target / float(edge)
                view = cv2.resize(
                    view,
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    interpolation=cv2.INTER_LINEAR,
                )
            elif edge > target:
                scale = target / float(edge)
                view = cv2.resize(
                    view,
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    interpolation=cv2.INTER_AREA,
                )
            ok, buf = cv2.imencode(
                '.jpg',
                view,
                [int(cv2.IMWRITE_JPEG_QUALITY), max(80, min(92, int(_LIVE_PREVIEW_Q)))],
            )
            if ok:
                slim = buf.tobytes()
        with _raw_lock:
            # Only publish if still the newest (or tied) frame.
            if seq >= _raw_seq - 1:
                _preview = slim
                _preview_at = time.monotonic()
        if seq == 1 or seq % 40 == 0:
            print(
                f'[live] deblur {len(slim)}B from cam {len(jpg)}B seq={seq}',
                flush=True,
            )
    except Exception as exc:
        print(f'[live] preview build fail: {exc}', flush=True)
    finally:
        nxt = None
        nxt_seq = 0
        with _preview_lock:
            if _preview_pending is not None:
                nxt = _preview_pending
                nxt_seq = _preview_pending_seq
                _preview_pending = None
            else:
                _preview_busy = False
        if nxt is not None:
            _build_live_preview(nxt, nxt_seq)


def _queue_live_preview(jpg: bytes, seq: int) -> None:
    global _preview_busy, _preview_pending, _preview_pending_seq
    with _preview_lock:
        if _preview_busy:
            # Keep only the newest pending frame.
            _preview_pending = jpg
            _preview_pending_seq = seq
            return
        _preview_busy = True
    threading.Thread(
        target=_build_live_preview,
        args=(jpg, seq),
        name='live-preview',
        daemon=True,
    ).start()


def _pick_relay_polys_for_label(label: str, surface: str = ''):
    """Pick whole-egg poly from Clean/Dirty, crack spot from Crack dets.

    Train rule: only clean/dirty envelop the egg; crack is a local region.
    """
    cam = _camera_label(label).lower()
    surf = _camera_label(surface).lower()
    with _relay_det_lock:
        dets = list(_relay_last_dets or [])
        age = time.monotonic() - float(_relay_last_at or 0.0)
    if age > 2.5 or not dets:
        return None, None, None

    def _best(want: str):
        best = None
        best_conf = -1.0
        for d in dets:
            lab = str(d.get('label') or '').lower()
            if want and lab != want:
                continue
            conf = float(d.get('confidence') or 0.0)
            if conf > best_conf:
                best_conf = conf
                best = d
        return best

    # Line 1 envelope: prefer surface class, else any clean/dirty, else any egg poly.
    surface_want = 'dirty' if surf == 'dirty' else ('clean' if surf == 'clean' else '')
    if not surface_want:
        surface_want = 'dirty' if cam == 'dirty' else 'clean'
    surface_det = _best(surface_want) or _best('clean') or _best('dirty')
    egg = (surface_det or {}).get('eggPolygon') if surface_det else None
    if not egg:
        any_det = max(dets, key=lambda x: float(x.get('confidence') or 0.0))
        egg = any_det.get('eggPolygon') or None

    # Line 2: crack spot from crack detections only (model box place).
    crack = None
    crack_box = None
    crack_det = _best('crack')
    if crack_det:
        crack = crack_det.get('crackPolygon') or None
        crack_box = crack_det.get('crackBox') or crack_det.get('box')
        if not crack or len(crack) < 2:
            crack = _crack_poly_from_box(crack_box)
        if not egg:
            # Whole-egg outline should come from Clean/Dirty when possible.
            egg = None
    elif cam == 'crack':
        for d in dets:
            cp = d.get('crackPolygon') or None
            if cp and len(cp) >= 2:
                crack = cp
                crack_box = d.get('crackBox') or d.get('box')
                break
            if str(d.get('label') or '').lower() == 'crack':
                crack_box = d.get('crackBox') or d.get('box')
                crack = _crack_poly_from_box(crack_box)
                break
    return egg, crack, crack_box


def _set_live_hud(box, label: str, conf: float, track_id: int = 0) -> None:
    """Remember tracker box/label so every new CAM frame can show the overlay."""
    global _hud_box, _hud_label, _hud_conf, _hud_id
    global _hud_egg_poly, _hud_crack_poly, _hud_crack_box, _hud_surface
    # Line-1 surface from live scores (Clean vs Dirty), independent of Crack.
    with _live_lock:
        c = float(_live.get('good') or 0.0)
        d = float(_live.get('dirty') or 0.0)
    surface = 'Dirty' if d >= c else 'Clean'
    cam = _camera_label(label)
    if cam in ('Clean', 'Dirty'):
        surface = cam
    egg_poly, crack_poly, crack_box = _pick_relay_polys_for_label(
        label, surface=surface,
    )
    with _hud_lock:
        _hud_box = None if box is None else tuple(box)
        _hud_label = str(label or '')
        _hud_conf = float(conf or 0.0)
        _hud_id = int(track_id or 0)
        _hud_egg_poly = egg_poly
        _hud_crack_poly = crack_poly
        _hud_crack_box = (
            None if crack_box is None else tuple(float(v) for v in crack_box)
        )
        _hud_surface = surface


def _hud_coast_box(box):
    """Advance last track box gently by velocity without overshooting the egg."""
    if box is None:
        return None
    with _track_lock:
        vx = float(_track.get('vx') or 0.0)
        vy = float(_track.get('vy') or 0.0)
    speed = (vx * vx + vy * vy) ** 0.5
    if speed < 1.5:
        return tuple(float(v) for v in box)
    lead = min(1.2, max(0.0, float(LIVE_FOLLOW_LEAD)))
    if speed >= 6.0:
        lead = min(1.8, lead + 0.5)
    return (
        float(box[0]) + vx * lead,
        float(box[1]) + vy * lead,
        float(box[2]) + vx * lead,
        float(box[3]) + vy * lead,
    )


def _paint_hud_worker() -> None:
    """Always paint the newest pending CAM frame with the tracker oval."""
    global _hud_paint_busy, _hud_pending_jpg, _hud_pending_seq
    while True:
        with _hud_lock:
            jpg = _hud_pending_jpg
            seq = int(_hud_pending_seq or 0)
            box = _hud_box
            label = _hud_label
            conf = _hud_conf
            tid = _hud_id
            surface = str(_hud_surface or '')
            egg_poly = list(_hud_egg_poly) if _hud_egg_poly else None
            crack_poly = list(_hud_crack_poly) if _hud_crack_poly else None
            crack_box = _hud_crack_box
            _hud_pending_jpg = None
            if box is None or not jpg:
                _hud_paint_busy = False
                return
        try:
            if not jpg or jpg[:2] != b'\xff\xd8':
                continue
            fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
            if fr is None or getattr(fr, 'size', 0) == 0:
                continue
            if LIVE_SHELL_DETAIL:
                # Same shell detail as MJPEG, so the tracker oval sits on the
                # shell humans actually see (detection still uses raw bytes).
                fr = _shell_detail_for_view(fr)
            # Paint on raw CAM size — clarity upscale here lagged the oval badly.
            coast = _hud_coast_box(box)
            use_box = coast or box
            painted = _overlay_live(
                fr, label or 'SCAN', conf, None, use_box, tid,
                egg_poly=egg_poly, crack_poly=crack_poly, surface=surface,
                crack_box=crack_box,
            )
            if painted and painted[:2] == b'\xff\xd8':
                _publish_view(painted, seq=seq, paint=True)
                # Every on-screen egg detection also appears in local snapshot.
                _publish_detection_to_snapshot(
                    painted,
                    label=label or 'SCAN',
                    confidence=float(conf or 0.0),
                    box=use_box,
                    track_id=int(tid or 0),
                )
        except Exception:
            pass
        # Loop if a newer frame arrived while we painted.
        with _hud_lock:
            if _hud_pending_jpg is None or _hud_box is None:
                _hud_paint_busy = False
                return


def _queue_hud_paint(jpg: bytes, seq: int) -> None:
    """Queue newest frame for oval paint — never drop tracking to raw."""
    global _hud_paint_busy, _hud_pending_jpg, _hud_pending_seq
    with _hud_lock:
        if _hud_box is None:
            return
        _hud_pending_jpg = jpg
        _hud_pending_seq = int(seq)
        if _hud_paint_busy:
            return
        _hud_paint_busy = True
    threading.Thread(
        target=_paint_hud_worker,
        name='live-hud',
        daemon=True,
    ).start()


def _slim_motion_bytes(jpg: bytes) -> bytes:
    """Motion JPEG. Raw pass-through unless Live shell detail is enabled."""
    if LIVE_RAW_ONLY and not LIVE_SHELL_DETAIL:
        return jpg
    try:
        fr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None or getattr(fr, 'size', 0) == 0:
            return jpg
        h, w = fr.shape[:2]
        edge = max(h, w)
        max_edge = max(400, min(720, int(_MOTION_MAX_EDGE)))
        if edge < max_edge:
            scale = max_edge / float(edge)
            fr = cv2.resize(
                fr,
                (max(1, int(w * scale)), max(1, int(h * scale))),
                interpolation=cv2.INTER_LINEAR,
            )
        elif edge > max_edge:
            scale = max_edge / float(edge)
            fr = cv2.resize(
                fr,
                (max(1, int(w * scale)), max(1, int(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
        fr = _clarity_for_view(fr)
        ok, buf = cv2.imencode(
            '.jpg',
            fr,
            [int(cv2.IMWRITE_JPEG_QUALITY), max(70, min(90, int(_MOTION_Q)))],
        )
        return buf.tobytes() if ok else jpg
    except Exception:
        return jpg


def _build_motion_slim(jpg: bytes, seq: int) -> None:
    """Async slim motion frames — drop intermediates so stream stays current."""
    global _motion_jpeg, _motion_seq, _motion_at, _stream_tick
    global _motion_slim_busy, _motion_slim_pending, _motion_slim_pending_seq
    try:
        slim = _slim_motion_bytes(jpg)
        now = time.monotonic()
        with _motion_lock:
            # Never publish an older slim over a newer frame.
            if seq >= _motion_seq:
                _motion_jpeg = slim
                _motion_seq = seq
                _motion_at = now
        with _frame_cond:
            _stream_tick += 1
            _frame_cond.notify_all()
        if seq == 1 or seq % 60 == 0:
            print(
                f'[live] motion slim {len(slim)}B from {len(jpg)}B seq={seq}',
                flush=True,
            )
    except Exception as exc:
        print(f'[live] motion slim fail: {exc}', flush=True)
    finally:
        nxt = None
        nxt_seq = 0
        with _motion_slim_lock:
            if _motion_slim_pending is not None:
                nxt = _motion_slim_pending
                nxt_seq = int(_motion_slim_pending_seq)
                _motion_slim_pending = None
            else:
                _motion_slim_busy = False
        if nxt is not None:
            _build_motion_slim(nxt, nxt_seq)


def _queue_motion_slim(jpg: bytes, seq: int) -> None:
    global _motion_slim_busy, _motion_slim_pending, _motion_slim_pending_seq
    with _motion_slim_lock:
        if _motion_slim_busy:
            _motion_slim_pending = jpg
            _motion_slim_pending_seq = seq
            return
        _motion_slim_busy = True
    threading.Thread(
        target=_build_motion_slim,
        args=(jpg, seq),
        name='live-motion',
        daemon=True,
    ).start()


# Latest-wins CAM store — ACK ESP first; never pile threads or block TLS.
_front_jpg_lock = threading.Lock()
_front_jpg_pending: bytes | None = None
_front_jpg_busy = False


def _queue_front_jpeg(jpg: bytes) -> None:
    """Drop intermediates; keep only the newest CAM JPEG for Live motion."""
    global _front_jpg_pending, _front_jpg_busy
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return
    with _front_jpg_lock:
        _front_jpg_pending = jpg
        if _front_jpg_busy:
            return
        _front_jpg_busy = True

    def _run() -> None:
        global _front_jpg_pending, _front_jpg_busy
        while True:
            with _front_jpg_lock:
                nxt = _front_jpg_pending
                _front_jpg_pending = None
                if nxt is None:
                    _front_jpg_busy = False
                    return
            try:
                _store_live_jpeg(nxt)
            except Exception:
                pass

    threading.Thread(target=_run, name='front-frame', daemon=True).start()


LIVE_PURPLE_SUPPRESS = os.environ.get('LIVE_PURPLE_SUPPRESS', '1').strip().lower() not in (
    '0', 'false', 'no', 'off',
)


def _clean_shadow_purple_bgr(bgr):
    """Neutralize dark shadow purple/magenta pixels in-place on a BGR array."""
    if not LIVE_PURPLE_SUPPRESS or bgr is None or getattr(bgr, 'size', 0) == 0:
        return bgr
    try:
        b = bgr[:, :, 0].astype(np.int16)
        g = bgr[:, :, 1].astype(np.int16)
        r = bgr[:, :, 2].astype(np.int16)
        max_c = np.maximum(np.maximum(r, g), b)
        r_ex = np.maximum(0, r - g)
        b_ex = np.maximum(0, b - g)
        purple_ex = np.minimum(r_ex, b_ex)
        if not np.any((max_c < 130) & (purple_ex > 2)):
            return bgr
        w_dark = np.clip((130 - max_c) * 256 // 45, 0, 256)
        m_str = np.clip((purple_ex - 2) * 256 // 10, 0, 256)
        w = (w_dark * m_str) >> 8
        r_new = r - ((r_ex * w) >> 8)
        b_new = b - ((b_ex * w) >> 8)
        flare = (np.clip((purple_ex - 6) * 7 // 5, 0, 48) * w_dark) >> 8
        out = np.empty_like(bgr)
        out[:, :, 0] = np.maximum(0, b_new - flare).astype(np.uint8)
        out[:, :, 1] = np.maximum(0, g - flare).astype(np.uint8)
        out[:, :, 2] = np.maximum(0, r_new - flare).astype(np.uint8)
        return out
    except Exception:
        return bgr


def _process_live_jpeg(jpg: bytes) -> bytes:
    """Single-pass decode -> purple/cyan fix -> zoom/sharpen -> fast encode.

    Replaces 3 separate JPEG decode+re-encode passes (and slow IMWRITE_JPEG_OPTIMIZE)
    to eliminate per-frame backend lag while keeping Live + AI 100% identical.
    """
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return jpg
    try:
        zoom_pct = float(LIVE_ZOOM_PCT)
    except (TypeError, ValueError):
        zoom_pct = 100.0
    need_zoom = abs(zoom_pct - 100.0) >= 0.5
    sname = str(_cam_sensor_info.get('name') or '').upper()
    spid = str(_cam_sensor_info.get('pid') or '').lower().replace('0x', '')
    is_gc2145 = ('GC2145' in sname) or (spid == '2145')
    if not need_zoom and not LIVE_PURPLE_SUPPRESS and not is_gc2145:
        return jpg
    try:
        img = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None or getattr(img, 'size', 0) == 0:
            return jpg
        # Run color fixes on the smaller raw frame BEFORE 640x480 padding (up to 4x faster).
        if LIVE_PURPLE_SUPPRESS:
            img = _clean_shadow_purple_bgr(img)
        if is_gc2145:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            bright_mask = gray >= max(90, int(np.percentile(gray, 84)))
            if int(np.count_nonzero(bright_mask)) >= 80:
                b_m = float(np.mean(img[:, :, 0][bright_mask]))
                g_m = float(np.mean(img[:, :, 1][bright_mask]))
                r_m = float(np.mean(img[:, :, 2][bright_mask]))
                tgt = (b_m + g_m + r_m) / 3.0
                if tgt > 35.0 and (b_m > r_m * 1.06 or g_m > r_m * 1.06):
                    gb = max(0.90, min(1.06, tgt / max(b_m, 1.0)))
                    gg = max(0.92, min(1.05, tgt / max(g_m, 1.0)))
                    gr = max(0.96, min(1.12, tgt / max(r_m, 1.0)))
                    f = img.astype(np.float32)
                    f[:, :, 0] *= gb
                    f[:, :, 1] *= gg
                    f[:, :, 2] *= gr
                    img = np.clip(f, 0, 255).astype(np.uint8)
        if need_zoom:
            # _apply_live_zoom_bgr already applies a single light unsharp pass.
            img = _apply_live_zoom_bgr(img)
        elif is_gc2145:
            blur = cv2.GaussianBlur(img, (0, 0), 1.0)
            img = cv2.addWeighted(img, 1.18, blur, -0.18, 0)
        ok, out = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if ok:
            return out.tobytes()
    except Exception:
        pass
    return jpg


def _store_live_jpeg(jpg: bytes) -> None:
    global _last_raw, _last_raw_at, _preview, _preview_at, _raw_seq, _sane_tick
    global _last_raw_glare, _stream_tick
    global _motion_jpeg, _motion_seq, _motion_at
    if not jpg or len(jpg) < 200 or jpg[:2] != b'\xff\xd8':
        return
    # Hot path: EOI only for detect FOV — follow crop is display-only.
    _sane_tick += 1
    if not _jpeg_frame_sane(jpg, deep=False):
        return
    # Single-pass zoom + color fix so Live and AI stay in sync with minimal latency.
    jpg = _process_live_jpeg(jpg)
    _last_raw_glare = 0.0
    now = time.monotonic()
    with _frame_cond:
        _last_raw = jpg
        _last_raw_at = now
        if not _preview:
            _preview = jpg
            _preview_at = now
        _raw_seq += 1
        seq = _raw_seq
        _stream_tick += 1
        _frame_cond.notify_all()
    # Publish raw first so MJPEG never waits on follow decode/crop.
    with _motion_lock:
        if not LIVE_FOLLOW_EGG or _live_follow_box() is None:
            _motion_jpeg = jpg
            _motion_seq = seq
            _motion_at = now
    if LIVE_FOLLOW_EGG:
        _queue_follow_motion(jpg, seq)
    if LIVE_RAW_ONLY and not LIVE_SHELL_DETAIL:
        # Stock ESP32 picture for detect/preview; motion may be egg-follow view.
        with _raw_lock:
            _preview = jpg
            _preview_at = now
        if seq == 1 or seq % 80 == 0:
            print(
                f'[live] RAW JPEG {len(jpg)}B seq={seq} zoom={LIVE_ZOOM_PCT:.0f}% '
                f'follow={"on" if LIVE_FOLLOW_EGG else "off"}',
                flush=True,
            )
        return
    if LIVE_RAW_ONLY and LIVE_SHELL_DETAIL:
        # Keep raw for detection, but build the enhanced human stream in the
        # background so MJPEG + /live.jpg show the real shell.
        _queue_motion_slim(jpg, seq)
        if seq == 1 or seq % 80 == 0:
            print(
                f'[live] SHELL detail JPEG {len(jpg)}B seq={seq} '
                f'zoom={LIVE_ZOOM_PCT:.0f}%',
                flush=True,
            )
        return
    # Optional processed preview when LIVE_RAW_ONLY=0.
    _queue_live_preview(jpg, seq)
    _queue_motion_slim(jpg, seq)
    if seq == 1 or seq % 80 == 0:
        print(f'[live] RAW JPEG {len(jpg)}B seq={seq}', flush=True)


def classify_worker():
    """Classify newest frame only. Skip stale frames so live view does not lag.

    TF predict holds the GIL and freezes uvicorn's event loop in-process.
    Cap each tick and always sleep afterward so /live.jpg stays reachable.
    """
    enabled = os.environ.get('CLASSIFY_ENABLED', '1').strip().lower() not in (
        '0', 'false', 'no',
    )
    if not enabled:
        print('[worker] classify DISABLED (CLASSIFY_ENABLED=0) — live view only', flush=True)
        while True:
            time.sleep(2.0)
            with _raw_lock:
                raw_at = _last_raw_at
            age = (time.monotonic() - raw_at) if raw_at else 999.0
            if age >= TRACK_STALE_CLEAR_SEC:
                _clear_tracker()
        return
    last = b''
    last_seq = -1
    while True:
        with _raw_lock:
            data = _last_raw
            seq = _raw_seq
            raw_at = _last_raw_at
        age = (time.monotonic() - raw_at) if raw_at else 999.0
        if age >= TRACK_STALE_CLEAR_SEC:
            _clear_tracker()
        if not data or data is last or seq == last_seq:
            time.sleep(0.01)
            continue
        # Drop backlog: if many frames arrived while TF ran, jump to newest.
        last = data
        last_seq = seq
        t0 = time.monotonic()
        try:
            # _ingest_jpeg paints track/SCAN onto _view_jpeg — do not overwrite with raw.
            _ingest_jpeg(data)
        except Exception as exc:
            print(f'[worker] classify fail: {exc}', flush=True)
        took = time.monotonic() - t0
        # Always jump to newest CAM frame — conveyor eggs must not wait on backlog.
        with _raw_lock:
            if _raw_seq != last_seq:
                last = b''
                continue
        if took >= 0.25:
            time.sleep(0.01)
        else:
            time.sleep(min(0.008, CLASSIFY_SLEEP_SEC))


def _cam_serial_wake_ports():
    """USB ports that may be ESP32-CAM — never the DevKit weigh board (CP210x COM5)."""
    try:
        import serial.tools.list_ports  # type: ignore
    except ImportError:
        return []
    out = []
    for p in serial.tools.list_ports.comports():
        hwid = (p.hwid or '').upper()
        desc = (p.description or '').upper()
        # DevKit HX711 board = Silicon Labs CP210x — do NOT reset it (kills weigh + steals COM5).
        if '10C4:EA60' in hwid or 'CP210' in desc or 'SILICON LABS' in desc:
            continue
        # CAM USB-UART is usually FTDI (COM8 historically) or CH340.
        if (
            '0403:6001' in hwid
            or '1A86:7523' in hwid
            or 'FTDI' in desc
            or 'CH340' in desc
            or 'USB-SERIAL' in desc
            or 'USB SERIAL' in desc
        ):
            out.append(p.device)
    return out


def _cam_serial_wake(port: str) -> bool:
    """Hard-reset ESP32-CAM into run mode when tunnel push dies."""
    try:
        import serial  # type: ignore
    except ImportError:
        return False
    try:
        ser = serial.Serial(port=port, baudrate=115200, timeout=0.4)
        ser.dtr = False
        ser.rts = True
        time.sleep(0.12)
        ser.rts = False
        time.sleep(0.2)
        ser.close()
        print(f'[cam] serial wake pulse on {port}', flush=True)
        return True
    except Exception as exc:
        # Quiet — caller rate-limits; avoid flooding when Arduino holds a port.
        print(f'[cam] serial wake failed on {port}: {exc}', flush=True)
        return False


def cam_keepalive_worker():
    """If Live frames stop, cue rebootCam then USB-serial wake so CAM stays up."""
    global _pending_cam_reboot, _cam_reboot_sent_at
    last_serial_at = 0.0
    last_no_cam_usb_log = 0.0
    while True:
        try:
            time.sleep(2.0)
            now = time.monotonic()
            with _raw_lock:
                age = (now - _last_raw_at) if _last_raw_at else 999.0
            if age < 6.0:
                continue
            if not CAM_SERIAL_WAKE:
                continue
            # Do not queue rebootCam — that restarted the CAM while the
            # Cloudflare tunnel was still up.
            # Only pulse real CAM USB (FTDI/CH340). Never COM5 DevKit.
            if age >= 12.0 and (now - last_serial_at) >= 30.0:
                cams = _cam_serial_wake_ports()
                if not cams:
                    if (now - last_no_cam_usb_log) >= 120.0:
                        last_no_cam_usb_log = now
                        print(
                            '[cam] no CAM USB serial (COM8/FTDI) — skip wake; '
                            'DevKit COM5 left alone for weigh',
                            flush=True,
                        )
                    last_serial_at = now
                    continue
                woke = False
                for cand in cams:
                    if _cam_serial_wake(cand):
                        woke = True
                        break
                last_serial_at = now
                if not woke and (now - last_no_cam_usb_log) >= 120.0:
                    last_no_cam_usb_log = now
                    print(f'[cam] serial wake missed on {cams}', flush=True)
        except Exception as exc:
            print(f'[cam] keep-alive recovered: {exc}', flush=True)
            time.sleep(3.0)


def stream_worker():
    grab = threading.Thread(target=grab_worker, daemon=True)
    clf = threading.Thread(target=classify_worker, daemon=True)
    keep = threading.Thread(target=cam_keepalive_worker, daemon=True, name='cam-keepalive')
    grab.start()
    clf.start()
    keep.start()
    grab.join()


def root():
    payload = _public_metrics()
    return {
        'ok': True,
        'service': 'egg-system',
        'engine': 'cloudflare-tunnel-origin',
        'message': (
            'Farm PC origin for Cloudflare Tunnel. '
            'Users open the Worker UI, not this URL.'
        ),
        'publicUi': 'https://egg-system.paghasianjustine.workers.dev',
        'publicApi': 'https://egg-farm.eggsorting.site',
        'health': '/health',
        'metrics': '/metrics',
        'authHealth': '/auth/health',
        'connected': payload['connected'],
        'hardwareOnline': payload['hardwareOnline'],
        'status': payload['status'],
    }


_NO_STORE = {
    'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
    'Pragma': 'no-cache',
    'Expires': '0',
}


def get_metrics():
    return JSONResponse(_public_metrics(), headers=_NO_STORE)


def _hardware_status_response(body: dict | None = None):
    global _pending_weight, _last_live_weight_at, _clean_hold_until, _reject_hold_until
    global _cam_hb_jpg, _fov_egg_committed, _cam_sensor_info
    body = body or {}
    device = str(body.get('device') or 'ESP32-CAM')
    if body.get('sensorPid'):
        _cam_sensor_info = {
            'pid': str(body.get('sensorPid')),
            'name': str(body.get('sensorName') or 'unknown'),
            'mode': str(body.get('sensorMode') or ''),
            'frame': str(body.get('sensorFrame') or ''),
            'softQ': body.get('softQ'),
            'hwJpeg': body.get('hwJpeg'),
        }
    status = str(body.get('status') or 'ONLINE').upper()
    stream_url = str(body.get('streamUrl') or '')
    jpg_url = str(body.get('jpgUrl') or '')
    try:
        cam_jpg = int(body.get('jpg') if body.get('jpg') is not None else -1)
    except (TypeError, ValueError):
        cam_jpg = -1
    if cam_jpg >= 0:
        with _cam_hb_jpg_lock:
            _cam_hb_jpg = cam_jpg
    _set_cam_zoom(body.get('zoom', 1.0))
    if status in ('ONLINE', 'OK', 'ACTIVE', '1', 'TRUE'):
        _note_heartbeat(device, stream_url)
    # Only adopt a camera URL after a live JPEG probe. A DevKit mis-flashed as
    # CAM (e.g. 192.168.11.152) used to overwrite the real CAM and black out /watch.
    if 'devkit' not in device.lower():
        cand = jpg_url if jpg_url.startswith('http') else (
            stream_url if stream_url.startswith('http') else ''
        )
        if cand:
            _adopt_cam_jpg(cand, reason=device)
        # CAM has JPEG bytes but /api/frame push may be stalled → try :82 now.
        _maybe_pull_on_heartbeat(cand if cand else jpg_url, cam_jpg)
    # Live load-cell grams from ESP32 heartbeat → show on dashboard immediately.
    grams = body.get('weightGrams')
    if isinstance(grams, (int, float)):
        grams = correct_scale_grams(float(grams))
        if grams < 5.0:
            if time.monotonic() - _last_live_weight_at >= 5.0:
                metrics['lastWeightGrams'] = 0.0
                metrics['lastSizeClass'] = 'N/A'
                with _weight_lock:
                    _pending_weight = None
        elif grams >= 8.0:
            # Live pad readout only — never attach here. Heartbeat grams often
            # exist before the egg leaves the camera / reaches the cell; attaching
            # would fill the Clean row with stale residual weight.
            _last_live_weight_at = time.monotonic()
            size = classify_size(grams) if grams <= 150.0 else 'jumbo'
            with _egg_pipe_lock:
                awaiting = bool(_egg_pipe.get('awaiting_weight'))
            if awaiting:
                # Keep HUD on "waiting for weight" until commitEgg /weight.
                metrics['status'] = f'Waiting for pad lock — scale live {grams:g} g'
            else:
                metrics['lastWeightGrams'] = grams
                metrics['lastSizeClass'] = size
                metrics['lastMeasurementStatus'] = 'uncalibrated'
                metrics['status'] = f'Scale live {grams:g} g'
    payload = _public_metrics()
    if stream_url:
        print(
            f"[heartbeat] streamUrl={stream_url} cam={body.get('cam')} "
            f"jpg={body.get('jpg')} h={body.get('h')} p={body.get('p')}",
            flush=True,
        )
    global _pending_servo_test, _pending_cam_reboot, _cam_reboot_sent_at
    servo_test = False
    with _pending_servo_lock:
        if _pending_servo_test:
            servo_test = True
            _pending_servo_test = False
            print('[servo] queued push → ESP on this heartbeat', flush=True)
    label = str(payload.get('lastLabel') or '')
    conf = float(payload.get('lastConfidence') or 0)
    cat = counting_category(label)
    hb_g = 0.0
    raw_g = body.get('weightGrams')
    if isinstance(raw_g, (int, float)):
        hb_g = correct_scale_grams(float(raw_g))
    now = time.monotonic()
    # Never ask the CAM to reboot from a heartbeat. Tunnel frames can be
    # slow; a rebootCam flag was crashing the board while internet was up.
    reboot_cam = False
    global _fov_egg_committed, _fov_visit_active, _scan_track_id, _scan_anchor_box
    global _one_detection_lock
    # GATE cues: after a camera decision, hold eggSeen+clean/reject for GATE_HOLD_SEC
    # so DevKit can swing during belt travel (egg already left the camera FOV).
    # weighArm stays separate and can outlive the GATE latch.
    reject_egg = now < _reject_hold_until
    clean_egg = (now < _clean_hold_until) and not reject_egg
    egg_seen = _egg_seen_for_gate()
    scanning, scan_left = _scan_active()
    if scanning and not egg_seen:
        scanning = False
    with _egg_pipe_lock:
        pipe_id = str(_egg_pipe.get('id') or '')
        pipe_cam = str(_egg_pipe.get('camera') or '')
        awaiting_weight = bool(_egg_pipe.get('awaiting_weight'))
        opened_at = float(_egg_pipe.get('opened_at') or 0.0)
        left_fov_at = float(_egg_pipe.get('left_fov_at') or 0.0)
        # Clock starts when the egg leaves the camera (pad travel), not mid-FOV.
        wait_from = left_fov_at if left_fov_at > 0 else 0.0
        if (
            awaiting_weight
            and wait_from > 0
            and (now - wait_from) > AWAIT_WEIGHT_TIMEOUT_SEC
            and not _egg_in_view
        ):
            timed_id = pipe_id
            _egg_pipe['awaiting_weight'] = False
            _egg_pipe['id'] = ''
            _egg_pipe['left_fov_at'] = 0.0
            awaiting_weight = False
            pipe_id = ''
            # Egg already left FOV (guard above). Unlock for the next egg only.
            _fov_egg_committed = False
            _one_detection_lock = False
            _fov_visit_active = False
            _scan_track_id = 0
            _scan_anchor_box = None
            _finalize_unweighed(
                timed_id,
                reason=f'no-scale-{AWAIT_WEIGHT_TIMEOUT_SEC:.0f}s',
            )
            print(
                f'[egg] awaiting_weight timed out ({AWAIT_WEIGHT_TIMEOUT_SEC:.0f}s after FOV) '
                '- next egg may detect once',
                flush=True,
            )
        elif (
            awaiting_weight
            and opened_at > 0
            and left_fov_at <= 0
            and (now - opened_at) > max(35.0, AWAIT_WEIGHT_TIMEOUT_SEC * 1.5)
            and not _egg_in_view
        ):
            # Safety: egg vanished without left_fov_at stamp (don't sticky forever).
            timed_id = pipe_id
            _egg_pipe['awaiting_weight'] = False
            _egg_pipe['id'] = ''
            awaiting_weight = False
            pipe_id = ''
            _fov_egg_committed = False
            _one_detection_lock = False
            _fov_visit_active = False
            _scan_track_id = 0
            _scan_anchor_box = None
            _finalize_unweighed(timed_id, reason='stale-no-fov')
    # DevKit only needs gate flags — reuse _gate_cue_dict (reject beats sticky Clean).
    if 'devkit' in device.lower():
        cue = _gate_cue_dict()
        cue['servoTest'] = bool(servo_test)
        cue['sortingResult'] = (
            'Reject' if cue.get('rejectEgg') else 'Good'
        )
        return cue
    # CAM / other devices: keep GATE grade + eggSeen while pad awaits / hold active.
    if awaiting_weight and pipe_cam:
        pl = pipe_cam.lower()
        if 'crack' in pl or 'dirty' in pl:
            reject_egg, clean_egg = True, False
        else:
            clean_egg, reject_egg = True, False
        egg_seen = True
    elif (now < _clean_hold_until) or (now < _reject_hold_until):
        egg_seen = True
    if egg_seen and not clean_egg and not reject_egg:
        low_lbl = (label or '').lower()
        if 'clean' in low_lbl or 'no crack' in low_lbl:
            clean_egg = True
        elif 'crack' in low_lbl and 'no crack' not in low_lbl:
            reject_egg, clean_egg = True, False
        elif 'dirty' in low_lbl:
            reject_egg, clean_egg = True, False
    if reject_egg:
        cam_result = 'Crack' if 'dirty' not in (pipe_cam or label).lower() else 'Dirty'
        if 'dirty' in (pipe_cam or label).lower():
            cam_result = 'Dirty'
        sort_result = 'Reject'
    elif clean_egg:
        cam_result = 'Clean'
        sort_result = 'Good'
    elif scanning:
        cam_result = 'Scanning'
        sort_result = 'Good'
    else:
        cam_result = 'Pending'
        sort_result = 'Good'
    cam_out = {
        'ok': True,
        'hardwareOnline': payload['hardwareOnline'],
        'device': payload['hardwareDevice'],
        'connected': payload['connected'],
        'status': payload['status'],
        'lastWeightGrams': payload.get('lastWeightGrams', 0),
        'lastSizeClass': payload.get('lastSizeClass', 'N/A'),
        'lastLabel': payload.get('lastLabel', 'N/A'),
        'lastConfidence': payload.get('lastConfidence', 0),
        'eggSeen': egg_seen,
        'eggInView': egg_seen,
        'scanning': scanning,
        'scanLeft': scan_left,
        'rejectEgg': reject_egg,
        'cleanEgg': clean_egg,
        'cameraResult': cam_result,
        'sortingResult': sort_result,
        'pendingEggId': pipe_id,
        'awaitingWeight': awaiting_weight,
        # Do NOT send crackedEggs/dirtyEggs here — old DevKit firmware matched
        # substring "crack"/"dirty" inside those keys and held GATE on reject forever.
        'okEggs': payload.get('goodEggs', 0),
        'badEggs': payload.get('crackedEggs', 0),
        'soilEggs': payload.get('dirtyEggs', 0),
        'servoTest': servo_test,
        'rebootCam': reboot_cam,
    }
    # Soft JPEG GC2145: onboard adapt is disabled — CAM only brightens when
    # HB carries "aec". Without this, Live stuck black and SCAN never started.
    aec_v = _pending_cam_aec()
    if aec_v is not None:
        cam_out['aec'] = int(aec_v)
    return cam_out


def _gate_cue_dict() -> dict:
    """Shared Clean/Crack/Dirty payload for DevKit HB + /api/gate-cue.

    GATE flags only reflect a real camera commit hold (or live SCAN).
    Sticky pad awaiting_weight alone must NOT keep swinging GATE with empty FOV.
    lastLabel is never used as a fake grade (that made GATE fire with no egg).

    While the same FOV visit is still locked, keep Clean/Crack/Dirty cues even if
    the timed hold expired — DevKit must still see rejectEgg for GATE+QUALITY.
    """
    global _egg_seen_sticky_until, _reject_hold_until
    now = time.monotonic()
    reject_egg = now < _reject_hold_until
    clean_egg = (now < _clean_hold_until) and not reject_egg
    egg_seen = _egg_seen_for_gate()
    gate_hold = (now < _clean_hold_until) or (now < _reject_hold_until)
    scanning, _scan_left = _scan_active()
    label = str(metrics.get('lastLabel') or '')
    fov_locked = bool(_one_detection_lock or _fov_egg_committed)
    with _egg_pipe_lock:
        pipe_cam = str(_egg_pipe.get('camera') or '')
        awaiting_weight = bool(_egg_pipe.get('awaiting_weight'))
        pipe_cat = str(_egg_pipe.get('category') or '')
    pl = (pipe_cam or '').lower()
    pipe_reject = (
        'crack' in pl or 'dirty' in pl
        or pipe_cat in ('crackedEggs', 'dirtyEggs')
    )
    pipe_clean = bool(pipe_cam) and not pipe_reject

    # FOV locked + graded: keep cue only while the timed GATE hold is alive.
    # After Dirty/Crack hold ends, ALWAYS unlock — leaving FOV lock stuck meant
    # a second Dirty/Crack never started SCAN until a hard web refresh.
    if fov_locked and pipe_reject:
        if now < _reject_hold_until:
            reject_egg, clean_egg = True, False
            egg_seen = True
            gate_hold = True
        else:
            with _egg_pipe_lock:
                if (
                    'crack' in str(_egg_pipe.get('camera') or '').lower()
                    or 'dirty' in str(_egg_pipe.get('camera') or '').lower()
                    or str(_egg_pipe.get('category') or '') in ('crackedEggs', 'dirtyEggs')
                ):
                    _egg_pipe['camera'] = ''
                    _egg_pipe['category'] = ''
                    _egg_pipe['awaiting_weight'] = False
                    _egg_pipe['id'] = ''
            if (not _egg_in_view) and (_one_detection_lock or _fov_egg_committed or _fov_visit_active):
                _unlock_egg_cycle(why='reject-hold-ended')
            _reject_hold_until = 0.0
            _egg_seen_sticky_until = 0.0
            reject_egg = False
            egg_seen = bool(_egg_in_view)
            gate_hold = False
    elif fov_locked and pipe_clean:
        if now < _clean_hold_until or awaiting_weight:
            clean_egg, reject_egg = True, False
            egg_seen = True
            gate_hold = True
        # else: let normal FOV-clear unlock Clean after weigh/hold
    elif (
        fov_locked
        and not _egg_in_view
        and not awaiting_weight
        and now >= _reject_hold_until
        and now >= _clean_hold_until
    ):
        # Unlock only once the egg has left the camera (never re-scan the same egg).
        _unlock_egg_cycle(why='stale-fov-lock')
        _egg_seen_sticky_until = 0.0

    # Reject hold always wins over sticky Clean.
    if reject_egg:
        clean_egg = False
        egg_seen = True
    elif clean_egg:
        egg_seen = True
    elif awaiting_weight and pipe_cam and gate_hold:
        # Pad wait may keep weighArm, but only while a real commit hold is active.
        if pipe_reject:
            reject_egg, clean_egg = True, False
        else:
            clean_egg, reject_egg = True, False
        egg_seen = True
    # Do NOT invent Clean/Crack from lastLabel when FOV is empty.

    # Live scan in FOV with no commit yet → scanning (GATE stays middle).
    if scanning and not clean_egg and not reject_egg:
        egg_seen = True

    weigh_arm = bool(
        (awaiting_weight and pipe_clean and not reject_egg)
        or (clean_egg and gate_hold and not reject_egg)
    )
    dirty_egg = bool(
        reject_egg and (
            'dirty' in pl
            or pipe_cat == 'dirtyEggs'
            or 'dirty' in (label or '').lower()
        )
    )
    if reject_egg:
        cam_result = 'Dirty' if dirty_egg else 'Crack'
    elif clean_egg:
        cam_result = 'Clean'
    elif scanning:
        cam_result = 'Scanning'
    else:
        cam_result = 'Pending'
    return {
        'ok': True,
        'scanning': bool(scanning and not reject_egg and not clean_egg),
        'rejectEgg': bool(reject_egg),
        'dirtyEgg': bool(dirty_egg),
        'cleanEgg': bool(clean_egg),
        'weighArm': bool(weigh_arm),
        'awaitingWeight': bool(weigh_arm),
        'cameraResult': cam_result,
        'eggSeen': bool(egg_seen or clean_egg or reject_egg or scanning),
        'gateSeq': int(_gate_seq or 0),
    }


def api_gate_cue():
    """JSON Clean/Crack flags for DevKit — fixed Content-Length (no chunked empty body)."""
    import json as _json
    body = _json.dumps(_gate_cue_dict(), separators=(',', ':'))
    raw = body.encode('utf-8')
    return Response(
        content=raw,
        media_type='application/json',
        headers={
            'Cache-Control': 'no-store',
            'Content-Length': str(len(raw)),
            'Connection': 'close',
        },
    )


def api_gate_flags():
    """Plain-text GATE flags for no-PSRAM DevKit (fixed tiny body, easy parse).

    Format: C<0|1>R<0|1>E<0|1>W<0|1>\\n  e.g. C1R0E1W1
    """
    d = _gate_cue_dict()
    # C=clean R=reject E=eggSeen W=weighArm D=dirty (reject subtype)
    body = 'C%dR%dE%dW%dD%dN%d\n' % (
        1 if d.get('cleanEgg') else 0,
        1 if d.get('rejectEgg') else 0,
        1 if d.get('eggSeen') else 0,
        1 if d.get('weighArm') else 0,
        1 if d.get('dirtyEgg') else 0,
        int(d.get('gateSeq') or 0),
    )
    return Response(
        content=body,
        media_type='text/plain; charset=ascii',
        headers={
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
            'Pragma': 'no-cache',
            'Expires': '0',
            'Content-Length': str(len(body)),
            'Connection': 'close',
        },
    )


def _force_gate_cue(side: str = 'clean', sec: float = 20.0) -> dict:
    """Set sticky Clean/Crack/Dirty GATE cues (shared by FastAPI + front-door).

    side=clear|off|none|idle → wipe holds so GATE parks (no fake grade).
    """
    global _clean_hold_until, _reject_hold_until, _gate_seq
    now = time.monotonic()
    s = (side or 'clean').strip().lower()
    if s in ('clear', 'off', 'none', 'idle', 'pending', '0'):
        _clean_hold_until = 0.0
        _reject_hold_until = 0.0
        _note_egg_seen_for_gate(False, 0.0)
        with _egg_pipe_lock:
            _egg_pipe['awaiting_weight'] = False
            _egg_pipe['camera'] = ''
            _egg_pipe['category'] = ''
        print('[gate] FORCE clear — GATE idle until next UI detection', flush=True)
        return {
            'ok': True,
            'forced': 'Pending',
            'holdSec': 0.0,
            'cue': _gate_cue_dict(),
            'flags': 'C0R0E0W0D0N0',
        }
    hold = max(3.0, min(float(sec or 20.0), 60.0))
    _gate_seq = int(_gate_seq or 0) + 1
    if s in ('dirty', 'd'):
        _reject_hold_until = now + hold
        _clean_hold_until = 0.0
        cam = 'Dirty'
        cat = 'dirtyEggs'
    elif s in ('reject', 'crack', 'right', 'r'):
        _reject_hold_until = now + hold
        _clean_hold_until = 0.0
        cam = 'Crack'
        cat = 'crackedEggs'
    else:
        _clean_hold_until = now + hold
        _reject_hold_until = 0.0
        cam = 'Clean'
        cat = 'goodEggs'
    metrics['lastLabel'] = (
        'Dirty Egg' if cam == 'Dirty' else ('Crack Egg' if cam == 'Crack' else 'Clean Egg')
    )
    _note_egg_seen_for_gate(True, hold)
    with _egg_pipe_lock:
        # Sticky weighArm for DevKit. Do NOT stamp left_fov_at — that starts the
        # pad-timeout clock and can clear awaiting_weight before DevKit boots.
        _egg_pipe['id'] = _egg_pipe.get('id') or 'gateforce'
        _egg_pipe['camera'] = cam
        _egg_pipe['category'] = cat
        # Clean may weigh; Crack/Dirty only need GATE+QUALITY swing.
        _egg_pipe['awaiting_weight'] = bool(cam == 'Clean')
        _egg_pipe['weighed'] = False
        _egg_pipe['opened_at'] = now
        _egg_pipe['left_fov_at'] = 0.0
    print(f'[gate] FORCE {cam} hold={hold:.0f}s — DevKit should swing', flush=True)
    return {
        'ok': True,
        'forced': cam,
        'holdSec': hold,
        'cue': _gate_cue_dict(),
        'flags': 'C%dR%dE%dW%dD%dN%d' % (
            1 if cam == 'Clean' else 0,
            1 if cam in ('Crack', 'Dirty') else 0,
            1, 1,
            1 if cam == 'Dirty' else 0,
            int(_gate_seq or 0),
        ),
    }


def api_gate_force(request=None, side: str = 'clean', sec: float = 20.0):
    """This PC only: force Clean/Crack GATE cues so DevKit can be tested without an egg."""
    if not _direct_lan_control(request) and not _device_token_ok(request):
        return JSONResponse({'error': 'private LAN only'}, status_code=403)
    return _force_gate_cue(side, sec)


async def api_status(request=None):
    # GET must stay lightweight (live-status + gate cues). POST is the
    # DevKit/CAM heartbeat and may do more work off the event loop.
    if request.method == 'POST':
        global _last_hardware_ip
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            peer = request.client.host if request.client else ''
            if peer:
                _last_hardware_ip = peer
                if isinstance(body, dict):
                    body = dict(body)
                    body['_peerIp'] = peer
        except Exception:
            pass
        return await asyncio.to_thread(
            _hardware_status_response, body if isinstance(body, dict) else {}
        )

    def _fast_get_status() -> dict:
        cue = _gate_cue_dict()
        live = _live_status_dict()
        return {
            'ok': True,
            'connected': live.get('connected'),
            'hardwareOnline': live.get('hardwareOnline'),
            'status': live.get('label') or metrics.get('status'),
            'lastLabel': live.get('label'),
            'lastConfidence': live.get('confidence', 0),
            'scanning': bool(live.get('scanning') or cue.get('scanning')),
            'eggSeen': bool(
                live.get('eggSeen') or cue.get('eggSeen') or _egg_in_view
            ),
            'cameraConnected': live.get('cameraConnected', False),
            'frameAgeMs': live.get('frameAgeMs', 9999),
            'cleanEgg': bool(cue.get('cleanEgg')),
            'rejectEgg': bool(cue.get('rejectEgg')),
            'dirtyEgg': bool(cue.get('dirtyEgg')),
            'weighArm': bool(cue.get('weighArm')),
            'gateSeq': int(cue.get('gateSeq') or 0),
        }

    return await asyncio.to_thread(_fast_get_status)


async def api_inspect(request=None):
    """ESP32 calls POST when the IR has stopped an egg, then GET until ready."""
    try:
        return _api_inspect(request.method)
    except Exception:
        import traceback
        _log('[inspect] ' + traceback.format_exc().strip().splitlines()[-1])
        return {
            'ok': True,
            'ready': False,
            'reject': False,
            'label': '',
            'eggSeen': False,
        }


def _api_inspect(method: str = 'GET'):
    with _inspect_lock:
        if method == 'POST':
            _inspect['waiting'] = True
            _inspect['ready'] = False
            _inspect['reject'] = False
            _inspect['label'] = ''
            _inspect['asked_at'] = time.time()
            _inspect['best_good'] = 0.0
            _inspect['best_crack'] = 0.0
            _inspect['best_dirty'] = 0.0
            _inspect['saw_egg'] = False
            _station_vote.clear()
            _seed_inspect_from_live()
            if _egg_in_view:
                _inspect['saw_egg'] = True
            if time.monotonic() - _last_raw_at > 2.0:
                _discover_cam_async()
            _log('[inspect] egg held — camera scan')
            return {
                'ok': True,
                'ready': _inspect['ready'],
                'reject': _inspect['reject'],
                'label': _inspect['label'],
                'eggSeen': bool(_egg_in_view),
            }

        if (
            _inspect['waiting']
            and not _inspect['ready']
            and time.time() - _inspect['asked_at'] > INSPECT_GIVE_UP_SEC
        ):
            if not _inspect.get('saw_egg') and not _egg_in_view:
                _inspect['reject'] = False
                _inspect['label'] = ''
                _inspect['ready'] = False
                _inspect['waiting'] = False
            else:
                if _inspect['best_crack'] > 0.0:
                    _inspect['reject'] = True
                    _inspect['label'] = 'Crack Egg'
                elif _inspect['best_dirty'] >= DIRTY_SCORE_MIN:
                    _inspect['reject'] = True
                    _inspect['label'] = 'Dirty Egg'
                else:
                    _inspect['reject'] = False
                    _inspect['label'] = 'No Crack Egg'
                _inspect['ready'] = True
                _inspect['waiting'] = False
        return {
            'ok': True,
            'ready': _inspect['ready'],
            'reject': _inspect['reject'],
            'label': _inspect['label'],
            'eggSeen': bool(_egg_in_view),
        }


async def get_status(request=None):
    if request.method == 'POST':
        try:
            body = await request.json()
        except Exception:
            body = {}
        return _hardware_status_response(body if isinstance(body, dict) else {})
    payload = _public_metrics()
    return {
        'connected': payload['connected'],
        'hardwareOnline': payload['hardwareOnline'],
        'status': payload['status'],
        'lastLabel': payload['lastLabel'],
        'lastConfidence': payload['lastConfidence'],
        'goodEggs': payload.get('goodEggs', 0),
        'crackedEggs': payload.get('crackedEggs', 0),
        'dirtyEggs': payload.get('dirtyEggs', 0),
        'lastWeightGrams': payload.get('lastWeightGrams', 0),
        'lastSizeClass': payload.get('lastSizeClass', 'N/A'),
    }


def get_debug_info():
    return {'metrics': metrics, 'debug': debug_info}


def get_records():
    """Return the last MAX_RECORDS confirmed detections in reverse-chronological
    order (newest first), skipping 'Empty Model' and low-confidence frames."""
    return JSONResponse(list(reversed(detection_records)), headers=_NO_STORE)


def _merge_detection_rows(incoming: list) -> int:
    """Merge browser/cache rows into the farm board (by id). Returns added count."""
    if not incoming:
        return 0
    by_id: dict[str, dict] = {}
    for row in detection_records:
        if isinstance(row, dict) and row.get('id'):
            by_id[str(row['id'])] = dict(row)
    added = 0
    for item in incoming:
        if not isinstance(item, dict):
            continue
        rid = str(item.get('id') or '').strip()
        if not rid:
            # Stable fallback from timestamp+label so refresh rows still merge.
            ts = str(item.get('timestamp') or '')
            lab = str(item.get('label') or '')
            rid = f'cache-{ts}-{lab}'.replace(' ', '_')
            item = dict(item)
            item['id'] = rid
        lab = str(item.get('label') or 'Clean')
        cat = str(item.get('category') or '')
        if not cat:
            low = lab.lower()
            if 'crack' in low and 'no crack' not in low:
                cat = 'crackedEggs'
            elif 'dirty' in low or 'soil' in low or 'stain' in low:
                cat = 'dirtyEggs'
            else:
                cat = 'goodEggs'
        ev_file = str(item.get('evidenceFile') or '').strip()
        ev_url = str(item.get('evidenceUrl') or '').strip()
        if not ev_url and ev_file:
            ev_url = f'/evidence/{ev_file}'
        row = {
            'id': rid,
            'timestamp': str(item.get('timestamp') or time.strftime('%Y-%m-%d %H:%M:%S')),
            'label': lab if lab else 'Clean',
            'confidence': float(item.get('confidence') or 80.0),
            'category': cat,
            'weightGrams': item.get('weightGrams'),
            'sizeClass': item.get('sizeClass') or (
                'pending' if item.get('awaitingWeight') else 'N/A'
            ),
            'awaitingWeight': bool(item.get('awaitingWeight')),
            'evidenceFile': ev_file,
            'evidencePath': str(item.get('evidencePath') or ''),
            'evidenceUrl': ev_url,
            'trackId': int(item.get('trackId') or 0),
        }
        prev = by_id.get(rid)
        if prev is None:
            added += 1
            by_id[rid] = row
        else:
            # Keep newer weight if cache finally got grams.
            merged = dict(prev)
            if row.get('weightGrams') is not None and (
                prev.get('weightGrams') is None
                or float(prev.get('weightGrams') or 0) < 5.0
            ):
                merged['weightGrams'] = row['weightGrams']
                merged['sizeClass'] = row.get('sizeClass') or merged.get('sizeClass')
                merged['awaitingWeight'] = bool(row.get('awaitingWeight'))
            # Keep evidence link if cache/restore omitted it.
            if not merged.get('evidenceFile') and row.get('evidenceFile'):
                merged['evidenceFile'] = row['evidenceFile']
                merged['evidencePath'] = row.get('evidencePath') or ''
                merged['evidenceUrl'] = row.get('evidenceUrl') or ''
            if not merged.get('trackId') and row.get('trackId'):
                merged['trackId'] = row['trackId']
            by_id[rid] = merged
    # Chronological (oldest → newest) so reverse() on GET stays newest-first.
    ordered = sorted(
        by_id.values(),
        key=lambda r: str(r.get('timestamp') or ''),
    )
    if len(ordered) > MAX_RECORDS:
        ordered = ordered[-MAX_RECORDS:]
    detection_records.clear()
    detection_records.extend(ordered)
    good_n = 0
    crack_n = 0
    dirty_n = 0
    for row in detection_records:
        cat = str(row.get('category') or '').lower()
        lab = str(row.get('label') or '').lower()
        if cat == 'crackedeggs' or ('crack' in lab and 'no crack' not in lab):
            crack_n += 1
        elif cat == 'dirtyeggs' or 'dirty' in lab or 'soil' in lab or 'stain' in lab:
            dirty_n += 1
        else:
            good_n += 1
    metrics['goodEggs'] = max(int(metrics.get('goodEggs') or 0), good_n)
    metrics['crackedEggs'] = max(int(metrics.get('crackedEggs') or 0), crack_n)
    metrics['dirtyEggs'] = max(int(metrics.get('dirtyEggs') or 0), dirty_n)
    _save_live_detections()
    return added


async def restore_records(request=None):
    """Rehydrate Live Egg Records after hard refresh / backend restart."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    rows = body.get('records') if isinstance(body, dict) else body
    if not isinstance(rows, list):
        return JSONResponse({'ok': False, 'error': 'records list required'}, status_code=400)
    added = _merge_detection_rows(rows)
    return {
        'ok': True,
        'added': added,
        'total': len(detection_records),
        'goodEggs': int(metrics.get('goodEggs') or 0),
        'crackedEggs': int(metrics.get('crackedEggs') or 0),
        'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
    }


async def api_egg_records(request=None):
    """Save one egg to Firestore egg_readings (no SQLite)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    payload, code = ingest_body(body if isinstance(body, dict) else {})
    return JSONResponse(payload, status_code=code)


async def get_health():
    # Stay on the event loop — never touch _public_metrics / threadpool.
    # A hung sync /health + /stream workers wedged the whole farm under tunnel load.
    now = time.monotonic()
    with _raw_lock:
        raw_at = _last_raw_at
        has_raw = bool(_last_raw)
    frame_age = (now - raw_at) if raw_at else 999.0
    frame_live = bool(has_raw and frame_age <= LIVE_VIEW_MAX_AGE_SEC)
    lan_recent = bool(_cam_lan_ok_at and (now - _cam_lan_ok_at) <= 30.0)
    cam = bool(
        frame_live
        or (has_raw and frame_age <= LIVE_VIEW_HOLD_SEC)
        or lan_recent
    )
    hw = _hardware_online()
    return {
        'backend': 'ready',
        'ok': True,
        'connected': cam,
        'cameraConnected': cam,
        'hardwareOnline': hw,
        'frameLive': frame_live,
        'frameAgeMs': int(round(min(frame_age, 999.0) * 1000)),
        'sensor': _health_dict_sensor(),
        'modelsReady': _quality_models_ready(),
        'status': (
            'Running'
            if (cam or hw)
            else 'Running — waiting for ESP32-CAM'
        ),
    }


_cam_sensor_poll_at = 0.0
_cam_sensor_polling = False


def _refresh_lan_sensor_async() -> None:
    """Populate _cam_sensor_info from the LAN CAM :82/sensor when heartbeat is paused."""
    global _cam_sensor_poll_at, _cam_sensor_polling
    now = time.monotonic()
    if _cam_sensor_polling or (now - _cam_sensor_poll_at) < 15.0:
        return
    _cam_sensor_poll_at = now
    _cam_sensor_polling = True

    def _run():
        global _cam_sensor_info, _cam_sensor_polling
        try:
            for u in _cam_aec_urls():
                base = u.rsplit('/', 1)[0]
                try:
                    r = requests.get(f'{base}/sensor', timeout=2.0)
                    if r.status_code == 200:
                        data = r.json()
                        if isinstance(data, dict) and data.get('pid'):
                            _cam_sensor_info = {
                                'pid': str(data.get('pid')),
                                'name': str(data.get('pidName') or data.get('name') or 'unknown'),
                                'mode': str(data.get('mode') or ''),
                                'profile': str(data.get('profile') or ''),
                                'frame': str(data.get('actualFrame') or data.get('frame') or ''),
                                'hwQ': data.get('hwQ'),
                                'hwJpeg': data.get('hwJpeg'),
                                'encFps': data.get('encFps'),
                                'gainCeilingX': data.get('gainCeilingX'),
                            }
                            break
                except Exception:
                    pass
        finally:
            _cam_sensor_polling = False

    threading.Thread(target=_run, name='cam-sensor-sync', daemon=True).start()


def _health_dict_sensor() -> dict:
    if not _cam_sensor_info or (time.monotonic() - _cam_sensor_poll_at) >= 15.0:
        _refresh_lan_sensor_async()
    return dict(_cam_sensor_info)


def _jpeg_response(data: bytes):
    return Response(
        content=data,
        media_type='image/jpeg',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
            'Pragma': 'no-cache',
            'Expires': '0',
        },
    )


_PLACEHOLDER_JPEG: bytes | None = None  # rebuilt when process starts


def _placeholder_jpeg():
    """Calm blank only — never put flash/power troubleshooting text on /watch.

    Cached once. Re-encoding 800x480 on every /live.jpg poll blocked the
    asyncio loop under tunnel load and made health + live.jpg time out.
    """
    global _PLACEHOLDER_JPEG
    cached = _PLACEHOLDER_JPEG
    if cached:
        return cached
    img = np.zeros((240, 400, 3), dtype=np.uint8)
    img[:] = (28, 24, 22)
    cv2.putText(
        img, "ESP32-CAM offline", (90, 110),
        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (200, 196, 190), 1, cv2.LINE_AA,
    )
    cv2.putText(
        img, "Power CAM + same WiFi as farm PC", (28, 150),
        cv2.FONT_HERSHEY_SIMPLEX, 0.48, (160, 156, 150), 1, cv2.LINE_AA,
    )
    ok, buf = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    cached = buf.tobytes() if ok else b''
    _PLACEHOLDER_JPEG = cached
    return cached


def _preview_jpeg(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """Live-page frame: keep resolution; high JPEG quality for a sharp dashboard."""
    arr = np.frombuffer(data, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        return data, (640, 480)
    h, w = frame.shape[:2]
    src = (w, h)
    if w > 960:
        scale = 960.0 / float(w)
        frame = cv2.resize(
            frame, (960, max(1, int(h * scale))), interpolation=cv2.INTER_AREA,
        )
    elif w < 320:
        # Upscale tiny CAM frames cleanly instead of mushy bilinear.
        scale = 640.0 / float(max(w, 1))
        frame = cv2.resize(
            frame, (640, max(1, int(h * scale))), interpolation=cv2.INTER_CUBIC,
        )
    ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return (buf.tobytes() if ok else data), src


def _paint_track(preview: bytes, box, src_wh, title: str, track_id: int) -> bytes:
    arr = np.frombuffer(preview, dtype=np.uint8)
    vis = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if vis is None:
        return preview
    ph, pw = vis.shape[:2]
    sw, sh = src_wh if src_wh and src_wh[0] and src_wh[1] else (pw, ph)
    sx = pw / float(sw)
    sy = ph / float(sh)
    scaled = (
        float(box[0]) * sx, float(box[1]) * sy,
        float(box[2]) * sx, float(box[3]) * sy,
    )
    low = (title or '').lower().strip()
    if 'dirty' in low:
        name, color = 'DIRTY', (40, 180, 255)
    elif 'clean' in low or 'no crack' in low:
        name, color = 'CLEAN', (70, 220, 90)
    elif 'crack' in low:
        name, color = 'CRACK', (40, 40, 245)
    else:
        # No non-model tracker circle/box on preview.
        return preview
    rx1 = max(0, min(pw - 2, int(round(scaled[0]))))
    ry1 = max(0, min(ph - 2, int(round(scaled[1]))))
    rx2 = max(rx1 + 2, min(pw - 1, int(round(scaled[2]))))
    ry2 = max(ry1 + 2, min(ph - 1, int(round(scaled[3]))))
    cv2.rectangle(vis, (rx1, ry1), (rx2, ry2), color, 2, cv2.LINE_AA)
    cv2.putText(
        vis, name, (max(4, rx1), max(18, ry1 - 6)),
        cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA,
    )
    ok, buf = cv2.imencode('.jpg', vis, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    return buf.tobytes() if ok else preview


_pull_lock = threading.Lock()
_pull_at = 0.0


def _pull_cam_jpeg_once() -> bytes:
    """One still from the CAM. Serialized so /watch + grab_worker do not stampede :82."""
    global _pull_at, _cam_lan_ok_at
    now = time.monotonic()
    # Prefer cached CAM-push frames; only pull when cache is cold.
    if now - _pull_at < 0.35:
        with _raw_lock:
            return _last_raw or b''
    if not _pull_lock.acquire(blocking=False):
        with _raw_lock:
            return _last_raw or b''
    try:
        _pull_at = time.monotonic()
        url = _cam_jpg_url()
        # Short timeouts — unreachable LAN CAM must not block grab_worker.
        r = _jpg_session.get(url, timeout=(0.35, 0.9), headers={'Connection': 'close'})
        if r.status_code == 200 and len(r.content) >= 200 and r.content[:2] == b'\xff\xd8':
            _store_live_jpeg(r.content)
            _cam_lan_ok_at = time.monotonic()
            return r.content
    except Exception:
        pass
    finally:
        _pull_lock.release()
    with _raw_lock:
        return _last_raw or b''


# Slow internet / Cloudflare must NEVER mark the CAM offline while LAN still
# has (or recently had) frames. frameLive = fresh motion; cameraConnected holds
# much longer and prefer last JPEG over the "ESP32-CAM offline" placeholder.
LIVE_VIEW_MAX_AGE_SEC = float(os.environ.get('LIVE_VIEW_MAX_AGE_SEC', '45'))
LIVE_VIEW_HOLD_SEC = float(os.environ.get('LIVE_VIEW_HOLD_SEC', '12'))  # was 900 — hid real CAM drops
# Only drop track when the CAM stream is truly gone (not a short tunnel gap).
TRACK_STALE_CLEAR_SEC = float(os.environ.get('TRACK_STALE_CLEAR_SEC', '60'))
# Last time LAN :82 pull succeeded (monotonic).
_cam_lan_ok_at = 0.0


def _latest_view_jpeg(
    skip_hud_labels: tuple[str, ...] | None = None,
) -> tuple[bytes, str, int]:
    """Return (jpeg, kind, age_ms). kind: live | hold | wait.

    Always pick the freshest eligible buffer — never stick on a stale overlay.
    skip_hud_labels: e.g. ('Clean','Dirty') for train-snap — no flickering
    Clean/Dirty oval in the capture path (Crack/SCAN overlay still allowed).
    """
    now = time.monotonic()
    with _hud_lock:
        has_hud = _hud_box is not None
        hud_lab = _camera_label(_hud_label)
    if skip_hud_labels and hud_lab in skip_hud_labels:
        has_hud = False
    with _view_lock:
        painted = _view_jpeg
        painted_at = _view_at
    with _raw_lock:
        raw_at = _last_raw_at
        has_raw = bool(_last_raw)
        preview = _preview
        raw = _last_raw
        preview_at = _preview_at
    with _motion_lock:
        motion = _motion_jpeg
        motion_at = float(_motion_at)
    painted_age = (now - painted_at) if painted_at else 999.0
    motion_age = (now - motion_at) if motion_at else 999.0
    preview_age = (now - preview_at) if preview_at else 999.0
    raw_age = (now - raw_at) if raw_at else 999.0

    candidates: list[tuple[float, bytes]] = []
    # Motion first: always offer the freshest raw/motion JPEG.
    # Painted HUD is only preferred when it is nearly as fresh — otherwise the
    # overlay path lagged 0.5–1s behind the belt and Live looked sticky.
    if has_raw and raw and raw[:2] == b'\xff\xd8' and raw_age <= LIVE_VIEW_MAX_AGE_SEC:
        # With shell detail on, raw is only a fallback — the enhanced motion
        # frame is a fraction of a second older but shows the real shell.
        candidates.append((raw_age + (0.30 if LIVE_SHELL_DETAIL else 0.0), raw))
    if motion and motion[:2] == b'\xff\xd8' and motion_age <= LIVE_VIEW_MAX_AGE_SEC:
        candidates.append((motion_age, motion))
    if (
        not LIVE_RAW_ONLY
        and preview
        and len(preview) >= 800
        and preview[:2] == b'\xff\xd8'
        and preview_age <= LIVE_VIEW_MAX_AGE_SEC
    ):
        candidates.append((preview_age, preview))
    if (
        has_hud
        and painted
        and painted[:2] == b'\xff\xd8'
        and painted_age <= 0.20
        and painted_age <= (raw_age + 0.08)
    ):
        # Prefer painted tracker oval so SCAN follows the moving egg on Live.
        candidates.append((max(0.0, painted_age - 0.08), painted))
    # Fallback painted if somehow nothing else qualifies.
    if (
        not candidates
        and has_hud
        and painted
        and painted[:2] == b'\xff\xd8'
        and painted_age <= 2.0
    ):
        candidates.append((painted_age, painted))

    if candidates:
        age, view = min(candidates, key=lambda t: t[0])
    else:
        view = b''
        age = 999.0
    age_ms = int(round(min(age, 999.0) * 1000))
    if view and view[:2] == b'\xff\xd8' and age <= LIVE_VIEW_MAX_AGE_SEC:
        metrics['connected'] = True
        return view, 'live', age_ms
    if view and view[:2] == b'\xff\xd8' and age <= LIVE_VIEW_HOLD_SEC:
        metrics['connected'] = False
        return view, 'hold', age_ms
    metrics['connected'] = False
    return _placeholder_jpeg(), 'wait', age_ms


async def live_jpg():
    # Async + zero OpenCV on this path so tunnel polls cannot wedge uvicorn.
    data, kind, age_ms = _latest_view_jpeg()
    return Response(
        content=data,
        media_type='image/jpeg',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Expose-Headers': 'X-Egg-Frame, X-Frame-Age-Ms',
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
            'Pragma': 'no-cache',
            'Expires': '0',
            'X-Egg-Frame': kind,
            'X-Frame-Age-Ms': str(age_ms),
        },
    )


async def train_live_jpg():
    """Train-snap preview: raw stream only (no detection overlay)."""
    data, kind, age_ms = _train_view_jpeg()
    return Response(
        content=data,
        media_type='image/jpeg',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Expose-Headers': 'X-Egg-Frame, X-Frame-Age-Ms',
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
            'Pragma': 'no-cache',
            'Expires': '0',
            'Connection': 'close',
            'X-Egg-Frame': kind,
            'X-Frame-Age-Ms': str(age_ms),
        },
    )


def detection_snapshots_list():
    """List per-egg detection evidence JPEGs (tracker + class)."""
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(
        SNAPSHOT_DIR.glob('evidence_*.jpg'),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items = []
    for p in files:
        # Skip leftover test/manual SCAN stills without a graded record id.
        name = p.name
        if '_SCAN_' in name or name.endswith('_norid.jpg') or '_norid.' in name:
            continue
        items.append({
            'file': name,
            'path': str(p),
            'url': f'/evidence/{name}',
            'bytes': int(p.stat().st_size),
            'purpose': 'detection_evidence_per_egg',
            'mtime': time.strftime(
                '%Y-%m-%d %H:%M:%S', time.localtime(p.stat().st_mtime),
            ),
        })
        if len(items) >= 80:
            break
    return {
        'ok': True,
        'purpose': 'detection_evidence_per_egg',
        'dir': str(SNAPSHOT_DIR),
        'latestUrl': '/latest-evidence.jpg',
        'latest': dict(_last_snapshot_meta) if _last_snapshot_meta else None,
        'count': len(items),
        'items': items,
    }


def _safe_evidence_path(name: str) -> Path | None:
    """Resolve a snapshot filename under SNAPSHOT_DIR (no path traversal)."""
    safe = Path(str(name or '')).name
    if not safe or safe != str(name) or '..' in safe:
        return None
    if not (safe.endswith('.jpg') or safe.endswith('.jpeg') or safe.endswith('.json')):
        return None
    path = (SNAPSHOT_DIR / safe).resolve()
    root = SNAPSHOT_DIR.resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path if path.is_file() else None


def latest_evidence_jpg():
    """Latest detection evidence / preview still for the local snapshots page."""
    path = SNAPSHOT_DIR / 'latest.jpg'
    if not path.is_file():
        return JSONResponse(
            {'ok': False, 'error': 'No evidence snapshot yet'},
            status_code=404,
        )
    return Response(
        content=path.read_bytes(),
        media_type='image/jpeg',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store',
        },
    )


def detection_evidence_file(name: str):
    """Serve one per-egg evidence JPEG for the localhost snapshots page."""
    path = _safe_evidence_path(name)
    if path is None:
        return JSONResponse(
            {'ok': False, 'error': 'Evidence not found'},
            status_code=404,
        )
    media = 'application/json' if path.suffix.lower() == '.json' else 'image/jpeg'
    return Response(
        content=path.read_bytes(),
        media_type=media,
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'public, max-age=120',
            'Content-Disposition': f'inline; filename="{path.name}"',
        },
    )


_EVIDENCE_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Egg detection evidence</title>
<style>
  :root {
    --bg: #14110f;
    --panel: #1c1714;
    --line: #3a302a;
    --text: #f3ebe3;
    --muted: #b9a89a;
    --accent: #d4a574;
    --ok: #6ee7a8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: "Segoe UI", system-ui, sans-serif;
    background:
      radial-gradient(900px 420px at 10% -10%, #2a211c 0%, transparent 55%),
      var(--bg);
    color: var(--text);
    min-height: 100vh;
  }
  header {
    padding: 22px 24px 10px;
    border-bottom: 1px solid var(--line);
    background: rgba(20,17,15,.88);
    position: sticky; top: 0; backdrop-filter: blur(8px); z-index: 2;
  }
  h1 { margin: 0; font-size: 1.35rem; letter-spacing: .02em; }
  .sub { margin: 6px 0 0; color: var(--muted); font-size: .92rem; }
  .meta { margin-top: 10px; color: var(--accent); font-size: .85rem; }
  main { padding: 18px 24px 40px; }
  .hero {
    display: grid;
    grid-template-columns: minmax(240px, 420px) 1fr;
    gap: 18px;
    margin-bottom: 22px;
  }
  @media (max-width: 860px) {
    .hero { grid-template-columns: 1fr; }
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 14px;
    overflow: hidden;
  }
  .card h2 {
    margin: 0;
    padding: 12px 14px;
    font-size: .78rem;
    letter-spacing: .12em;
    text-transform: uppercase;
    color: var(--muted);
    border-bottom: 1px solid var(--line);
  }
  .card img {
    display: block;
    width: 100%;
    aspect-ratio: 4/3;
    object-fit: cover;
    background: #0d0b0a;
  }
  .card .cap {
    padding: 10px 14px 14px;
    color: var(--muted);
    font-size: .85rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 14px;
  }
  .tile {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 12px;
    overflow: hidden;
    cursor: pointer;
  }
  .tile:hover { border-color: var(--accent); }
  .tile img {
    width: 100%;
    aspect-ratio: 4/3;
    object-fit: cover;
    display: block;
    background: #0d0b0a;
  }
  .tile .info {
    padding: 8px 10px 10px;
    font-size: .78rem;
    color: var(--muted);
  }
  .tile .cls { color: var(--ok); font-weight: 700; }
  .empty { color: var(--muted); padding: 28px 8px; }
  dialog {
    border: 1px solid var(--line);
    border-radius: 14px;
    background: #120f0d;
    color: var(--text);
    padding: 0;
    max-width: min(96vw, 920px);
  }
  dialog::backdrop { background: rgba(0,0,0,.72); }
  dialog img { max-width: 100%; display: block; }
  dialog form { padding: 10px 12px 12px; }
  button {
    background: #2a221d;
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 8px 12px;
    cursor: pointer;
  }
</style>
</head>
<body>
<header>
  <h1>Egg detection evidence</h1>
  <p class="sub">Localhost gallery — one annotated still per egg (tracker + class). Not part of the main app UI.</p>
  <div class="meta" id="meta">Loading…</div>
</header>
<main>
  <section class="hero">
    <div class="card">
      <h2>Latest</h2>
      <img id="latest" alt="latest evidence" />
      <div class="cap" id="latestCap">Waiting for first graded egg…</div>
    </div>
    <div class="card">
      <h2>How to use</h2>
      <div class="cap">
        Open this page on the farm PC while the backend is running.<br/><br/>
        URL: <strong>http://127.0.0.1:8000/snapshots</strong><br/><br/>
        Each Clean / Crack / Dirty commit saves an evidence JPEG under
        <code>backend/data/detection_snapshots/</code> and appears here automatically.
      </div>
    </div>
  </section>
  <section class="card">
    <h2>Per-egg evidence</h2>
    <div id="grid" class="grid" style="padding:14px">
      <div class="empty">No evidence files yet.</div>
    </div>
  </section>
</main>
<dialog id="dlg">
  <img id="dlgImg" alt="evidence detail" />
  <form method="dialog"><button value="close">Close</button></form>
</dialog>
<script>
const meta = document.getElementById('meta');
const grid = document.getElementById('grid');
const latest = document.getElementById('latest');
const latestCap = document.getElementById('latestCap');
const dlg = document.getElementById('dlg');
const dlgImg = document.getElementById('dlgImg');

function parseName(file) {
  // evidence_YYYYMMDD-HHMMSS_T{id}_{Class}_{rid}.jpg
  const m = String(file||'').match(/evidence_(\\d{8}-\\d{6})_T(\\d+)_(.+?)_(.+?)\\.jpg$/i);
  if (!m) return { cls: 'Egg', tid: '', when: file };
  return { when: m[1], tid: m[2], cls: m[3], rid: m[4] };
}

function openImg(url) {
  dlgImg.src = url;
  dlg.showModal();
}

async function refresh() {
  try {
    const r = await fetch('/api/detection-snapshots?t=' + Date.now(), { cache: 'no-store' });
    const j = await r.json();
    const items = (j && j.items) || [];
    meta.textContent = items.length
      ? (items.length + ' evidence file(s) · auto-refresh every 2s · ' + (j.dir || ''))
      : 'No evidence yet · waiting for egg commits · auto-refresh every 2s';
    latest.src = '/latest-evidence.jpg?t=' + Date.now();
    if (j.latest) {
      latestCap.textContent = [
        j.latest.class || 'Egg',
        j.latest.trackId ? ('T' + j.latest.trackId) : '',
        j.latest.confidence != null ? (j.latest.confidence + '%') : '',
        j.latest.savedAt || ''
      ].filter(Boolean).join(' · ');
    } else {
      latestCap.textContent = 'Waiting for first graded egg…';
    }
    if (!items.length) {
      grid.innerHTML = '<div class="empty">No evidence files yet.</div>';
      return;
    }
    grid.innerHTML = items.map((it) => {
      const p = parseName(it.file);
      const url = it.url || ('/evidence/' + it.file);
      return '<div class="tile" data-url="' + url + '">'
        + '<img loading="lazy" src="' + url + '?t=' + Date.now() + '" alt="' + (it.file||'') + '"/>'
        + '<div class="info"><span class="cls">' + (p.cls||'Egg') + '</span>'
        + (p.tid ? (' · T' + p.tid) : '')
        + '<br/>' + (it.mtime || p.when || '') + '</div></div>';
    }).join('');
    grid.querySelectorAll('.tile').forEach((el) => {
      el.onclick = () => openImg(el.getAttribute('data-url'));
    });
  } catch (e) {
    meta.textContent = 'Backend unreachable — start start-egg-backend.bat first';
  }
}
refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>
"""


def egg_evidence_page():
    """Separate localhost gallery for per-egg detection evidence (not the app UI)."""
    return HTMLResponse(
        content=_EVIDENCE_PAGE_HTML,
        headers={
            'Cache-Control': 'no-store',
            'Access-Control-Allow-Origin': '*',
        },
    )


def _normalize_stream_snap_label(raw: str | None) -> str:
    label = str(raw or 'unlabeled').strip().lower()
    if label in ('cracked', 'crack_egg', 'reject'):
        label = 'crack'
    elif label in ('dirty/crack', 'dirty-crack', 'dirtycrack', 'crack/dirty', 'crack_dirty', 'crack-dirty'):
        label = 'dirty_crack'
    if label not in STREAM_SNAP_LABELS:
        label = 'unlabeled'
    return label


def _train_view_jpeg() -> tuple[bytes, str, int]:
    """Raw CAM stream only — no detection box/oval/label on train-snap."""
    now = time.monotonic()
    with _raw_lock:
        raw = _last_raw
        raw_at = _last_raw_at
        preview = _preview
        preview_at = _preview_at
    with _motion_lock:
        motion = _motion_jpeg
        motion_at = float(_motion_at)
    raw_age = (now - raw_at) if raw_at else 999.0
    preview_age = (now - preview_at) if preview_at else 999.0
    motion_age = (now - motion_at) if motion_at else 999.0
    view = b''
    age = 999.0
    if raw and raw[:2] == b'\xff\xd8' and raw_age <= LIVE_VIEW_MAX_AGE_SEC:
        view, age = raw, raw_age
    elif motion and motion[:2] == b'\xff\xd8' and motion_age <= LIVE_VIEW_MAX_AGE_SEC:
        view, age = motion, motion_age
    elif preview and preview[:2] == b'\xff\xd8' and preview_age <= LIVE_VIEW_MAX_AGE_SEC:
        view, age = preview, preview_age
    age_ms = int(round(min(age, 999.0) * 1000))
    if view and view[:2] == b'\xff\xd8' and age <= LIVE_VIEW_MAX_AGE_SEC:
        return view, 'live', age_ms
    if view and view[:2] == b'\xff\xd8' and age <= LIVE_VIEW_HOLD_SEC:
        return view, 'hold', age_ms
    return _placeholder_jpeg(), 'wait', age_ms


def _stream_snap_content_id(data: bytes) -> str:
    """Short content fingerprint (Roboflow dupes are content-based)."""
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _stream_snap_thumb(data: bytes):
    """Tiny 32x24 grayscale thumbnail to block near-identical burst snaps."""
    try:
        arr = np.frombuffer(data, dtype=np.uint8)
        gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
        if gray is None or gray.size == 0:
            return None
        return cv2.resize(gray, (32, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    except Exception:
        return None


_stream_snap_last_thumb = None


def _save_stream_snap(label: str = 'unlabeled', *, force: bool = False) -> dict:
    """Persist a uniquely-named stream JPEG for training.

    Roboflow marks duplicates by image *content*, not filename. Rapid snaps
    often reuse the same CAM JPEG until a new frame arrives — reject those
    unless force=1. Also blocks near-identical burst snaps of an unmoved egg
    to prevent dataset overfitting.
    """
    global _last_stream_snap, _stream_snap_last_hash, _stream_snap_last_seq
    global _stream_snap_seq_counter, _stream_snap_last_thumb
    data, kind, age_ms = _train_view_jpeg()
    if not data or len(data) < 200 or data[:2] != b'\xff\xd8' or kind == 'wait':
        return {
            'ok': False,
            'error': 'No live stream frame yet',
            'kind': kind,
            'ageMs': int(age_ms),
        }
    with _raw_lock:
        frame_seq = int(_raw_seq or 0)
    content_sha = _stream_snap_content_id(data)
    content_short = content_sha[:12]
    safe_label = _normalize_stream_snap_label(label)
    thumb = _stream_snap_thumb(data)

    with _stream_snap_lock:
        # Exact same JPEG bytes as a previous snap → Roboflow "Duplicate".
        if (not force) and (
            content_sha == _stream_snap_last_hash
            or content_sha in _stream_snap_hashes
        ):
            return {
                'ok': False,
                'duplicate': True,
                'error': (
                    'Same camera frame already saved — wait for a new live '
                    'frame (or move the egg) before snapping again'
                ),
                'contentId': content_short,
                'frameSeq': frame_seq,
                'kind': kind,
                'ageMs': int(age_ms),
                'label': safe_label,
            }
        # Anti-overfit burst guard: reject near-identical frames of an unmoved egg.
        if (not force) and thumb is not None and _stream_snap_last_thumb is not None:
            mad = float(np.mean(np.abs(thumb - _stream_snap_last_thumb)))
            if mad < 3.5:
                return {
                    'ok': False,
                    'duplicate': True,
                    'error': (
                        f'Egg barely moved (diff={mad:.1f}) — rotate or swap '
                        'the egg before snapping again (prevents overfitting)'
                    ),
                    'contentId': content_short,
                    'frameSeq': frame_seq,
                    'kind': kind,
                    'ageMs': int(age_ms),
                    'label': safe_label,
                }
        if (not force) and frame_seq > 0 and frame_seq == int(_stream_snap_last_seq or -1):
            return {
                'ok': False,
                'duplicate': True,
                'error': (
                    'Camera has not advanced since last snap — wait for a '
                    'new frame before snapping again'
                ),
                'contentId': content_short,
                'frameSeq': frame_seq,
                'kind': kind,
                'ageMs': int(age_ms),
                'label': safe_label,
            }

        _stream_snap_seq_counter = int(_stream_snap_seq_counter or 0) + 1
        uid = uuid.uuid4().hex[:10]
        now = time.time()
        stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(now))
        ms = int((now % 1.0) * 1000.0)
        # Unique id in every filename: seq + uuid + content fingerprint.
        name = (
            f'stream_{stamp}-{ms:03d}_n{_stream_snap_seq_counter:05d}'
            f'_{uid}_{content_short}_{safe_label}.jpg'
        )
        folder = STREAM_SNAP_DIR / safe_label
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        # Extremely unlikely collision — bump uuid if needed.
        if path.exists():
            uid = uuid.uuid4().hex[:10]
            name = (
                f'stream_{stamp}-{ms:03d}_n{_stream_snap_seq_counter:05d}'
                f'_{uid}_{content_short}_{safe_label}.jpg'
            )
            path = folder / name
        path.write_bytes(data)
        # Sidecar with stable unique id for Roboflow / labeling tools.
        meta = {
            'ok': True,
            'purpose': 'stream_train_snap',
            'exactLiveJpg': True,
            'uniqueId': f'{_stream_snap_seq_counter:05d}-{uid}-{content_short}',
            'snapSeq': int(_stream_snap_seq_counter),
            'uuid': uid,
            'contentId': content_short,
            'contentSha256': content_sha,
            'frameSeq': frame_seq,
            'file': name,
            'label': safe_label,
            'path': str(path),
            'url': f'/stream-snap/{safe_label}/{name}',
            'bytes': len(data),
            'kind': kind,
            'ageMs': int(age_ms),
            'dir': str(STREAM_SNAP_DIR),
            'savedAt': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now)),
        }
        try:
            (folder / f'{path.stem}.json').write_text(
                json.dumps(meta, indent=2), encoding='utf-8',
            )
        except Exception:
            pass
        _stream_snap_hashes.add(content_sha)
        # Bound memory if someone snaps for hours.
        if len(_stream_snap_hashes) > 20000:
            _stream_snap_hashes.clear()
            _stream_snap_hashes.add(content_sha)
        _stream_snap_last_hash = content_sha
        _stream_snap_last_seq = frame_seq
        if thumb is not None:
            _stream_snap_last_thumb = thumb
        _last_stream_snap = dict(meta)
    print(
        f'[stream-snap] {safe_label} id={meta["uniqueId"]} '
        f'{len(data)}B seq={frame_seq} -> {path}',
        flush=True,
    )
    return meta


def _list_stream_snaps(limit: int = 60) -> dict:
    STREAM_SNAP_DIR.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for label in STREAM_SNAP_LABELS:
        files.extend((STREAM_SNAP_DIR / label).glob('stream_*.jpg'))
    files = sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)
    items = []
    for p in files[: max(1, min(200, int(limit)))]:
        label = p.parent.name if p.parent.name in STREAM_SNAP_LABELS else 'unlabeled'
        items.append({
            'file': p.name,
            'label': label,
            'path': str(p),
            'url': f'/stream-snap/{label}/{p.name}',
            'bytes': int(p.stat().st_size),
            'mtime': time.strftime(
                '%Y-%m-%d %H:%M:%S', time.localtime(p.stat().st_mtime),
            ),
        })
    counts = {
        lbl: len(list((STREAM_SNAP_DIR / lbl).glob('stream_*.jpg')))
        for lbl in STREAM_SNAP_LABELS
    }
    return {
        'ok': True,
        'purpose': 'stream_train_snap',
        'dir': str(STREAM_SNAP_DIR),
        'counts': counts,
        'latest': dict(_last_stream_snap) if _last_stream_snap else None,
        'count': len(items),
        'items': items,
    }


def _safe_stream_snap_path(label: str, name: str) -> Path | None:
    safe_label = _normalize_stream_snap_label(label)
    safe = Path(str(name or '')).name
    if not safe or safe != str(name) or '..' in safe:
        return None
    if not (safe.endswith('.jpg') or safe.endswith('.jpeg')):
        return None
    path = (STREAM_SNAP_DIR / safe_label / safe).resolve()
    root = (STREAM_SNAP_DIR / safe_label).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path if path.is_file() else None


def stream_snap_capture(request=None):
    """Snap stream frame; save under data/stream_snaps/<label>/.

    Query:
      label=crack|clean|dirty|unlabeled  (default crack for training workflow)
      force=1  allow saving even if content matches a previous snap
    """
    label = _normalize_stream_snap_label(
        request.query_params.get('label') or request.query_params.get('class') or 'crack'
    )
    force = str(request.query_params.get('force') or '0').strip().lower() in (
        '1', 'true', 'yes',
    )
    meta = _save_stream_snap(label, force=force)
    if not meta.get('ok'):
        # 409 = duplicate content (Roboflow would flag it); 503 = no frame
        code = 409 if meta.get('duplicate') else 503
        return JSONResponse(meta, status_code=code)
    return JSONResponse(meta)


def stream_snaps_list(request=None):
    """List recent exact-stream training snaps."""
    try:
        limit = int(request.query_params.get('limit') or 60)
    except ValueError:
        limit = 60
    return _list_stream_snaps(limit)


def stream_snap_file(label: str, name: str):
    """Serve one saved stream training snap."""
    path = _safe_stream_snap_path(label, name)
    if path is None:
        return JSONResponse({'ok': False, 'error': 'Snap not found'}, status_code=404)
    return Response(
        content=path.read_bytes(),
        media_type='image/jpeg',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'public, max-age=120',
            'Content-Disposition': f'inline; filename="{path.name}"',
        },
    )


_TRAIN_SNAP_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Stream train snap</title>
<style>
  :root {
    --bg: #12100e;
    --panel: #1b1714;
    --line: #3a302a;
    --text: #f4ece4;
    --muted: #b9a89a;
    --accent: #e2b07a;
    --crack: #f07178;
    --ok: #6ee7a8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: "Segoe UI", system-ui, sans-serif;
    background:
      radial-gradient(900px 420px at 12% -12%, #2b211c 0%, transparent 55%),
      var(--bg);
    color: var(--text);
    min-height: 100vh;
  }
  header {
    padding: 18px 22px 12px;
    border-bottom: 1px solid var(--line);
    background: rgba(18,16,14,.9);
    position: sticky; top: 0; z-index: 3;
  }
  h1 { margin: 0 0 6px; font-size: 1.35rem; font-weight: 700; }
  .sub { margin: 0; color: var(--muted); font-size: .92rem; }
  main {
    display: grid;
    grid-template-columns: minmax(0, 1.35fr) minmax(280px, .85fr);
    gap: 16px;
    padding: 16px;
  }
  @media (max-width: 980px) {
    main { grid-template-columns: 1fr; }
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 14px;
    overflow: hidden;
  }
  .stage {
    position: relative;
    background: #0a0908;
    min-height: 360px;
  }
  .stage img {
    display: block;
    width: 100%;
    max-height: min(72vh, 720px);
    object-fit: contain;
    background: #000;
  }
  .flash {
    pointer-events: none;
    position: absolute; inset: 0;
    background: rgba(255,255,255,.55);
    opacity: 0;
    transition: opacity .12s ease;
  }
  .flash.on { opacity: 1; }
  .controls { padding: 14px; display: grid; gap: 12px; }
  .labels { display: flex; flex-wrap: wrap; gap: 8px; }
  .labels button {
    border: 1px solid var(--line);
    background: #241e1a;
    color: var(--text);
    border-radius: 999px;
    padding: 8px 14px;
    cursor: pointer;
  }
  .labels button.active {
    border-color: var(--accent);
    box-shadow: inset 0 0 0 1px var(--accent);
    color: #fff;
  }
  .labels button[data-label="crack"].active {
    border-color: var(--crack);
    box-shadow: inset 0 0 0 1px var(--crack);
  }
  .labels button[data-label="dirty_crack"].active {
    border-color: #f59e0b;
    box-shadow: inset 0 0 0 1px #f59e0b;
  }
  .snap {
    width: 100%;
    border: 0;
    border-radius: 12px;
    padding: 16px 18px;
    font-size: 1.15rem;
    font-weight: 800;
    letter-spacing: .02em;
    cursor: pointer;
    color: #1a120e;
    background: linear-gradient(180deg, #f0c48f, #d89a55);
  }
  .snap:active { transform: translateY(1px); }
  .meta, .hint { color: var(--muted); font-size: .88rem; line-height: 1.45; }
  .meta strong { color: var(--ok); }
  .meta.err strong { color: var(--crack); }
  .counts { display: flex; flex-wrap: wrap; gap: 8px; }
  .counts span {
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: .85rem;
    color: var(--muted);
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
    gap: 10px;
    padding: 12px;
    max-height: 58vh;
    overflow: auto;
  }
  .tile {
    border: 1px solid var(--line);
    border-radius: 10px;
    overflow: hidden;
    background: #120f0d;
    cursor: pointer;
  }
  .tile img { width: 100%; aspect-ratio: 4/3; object-fit: cover; display: block; }
  .tile .info {
    padding: 6px 8px;
    font-size: .75rem;
    color: var(--muted);
  }
  .tile .info b { color: var(--text); }
  kbd {
    font: 600 .8rem ui-monospace, Consolas, monospace;
    border: 1px solid var(--line);
    border-bottom-width: 2px;
    border-radius: 6px;
    padding: 1px 6px;
    background: #241e1a;
  }
</style>
</head>
<body>
<header>
  <h1>Stream train snap</h1>
  <p class="sub">Saves uniquely named raw live frames for training — no detection overlay. Exact duplicate frames are blocked. Local only.</p>
</header>
<main>
  <section class="card">
    <div class="stage">
      <img id="live" alt="live stream" />
      <div id="flash" class="flash"></div>
    </div>
    <div class="controls">
      <div class="labels" id="labels">
        <button type="button" data-label="crack" class="active">Crack</button>
        <button type="button" data-label="clean">Clean</button>
        <button type="button" data-label="dirty">Dirty</button>
        <button type="button" data-label="dirty_crack">Dirty/Crack</button>
        <button type="button" data-label="unlabeled">Unlabeled</button>
      </div>
      <button type="button" class="snap" id="snapBtn">SNAP STREAM</button>
      <div class="hint">Hotkeys: <kbd>Space</kbd> or <kbd>S</kbd> snap · <kbd>1</kbd> Crack · <kbd>2</kbd> Clean · <kbd>3</kbd> Dirty · <kbd>4</kbd> Dirty/Crack · <kbd>0</kbd> Unlabeled</div>
      <div class="meta" id="status">Waiting for live frame…</div>
      <div class="counts" id="counts"></div>
      <div class="hint">Folder: <code id="dirPath">backend/data/stream_snaps/</code></div>
    </div>
  </section>
  <section class="card">
    <div class="controls" style="border-bottom:1px solid var(--line)">
      <strong>Recent snaps</strong>
      <div class="hint">Click a tile to open full size. Files are already sorted by label folder.</div>
    </div>
    <div class="grid" id="grid"><div class="hint" style="padding:8px">No snaps yet.</div></div>
  </section>
</main>
<script>
let label = 'crack';
let snapping = false;
const live = document.getElementById('live');
const flash = document.getElementById('flash');
const statusEl = document.getElementById('status');
const countsEl = document.getElementById('counts');
const grid = document.getElementById('grid');
const dirPath = document.getElementById('dirPath');
const snapBtn = document.getElementById('snapBtn');

function setLabel(next) {
  label = next;
  document.querySelectorAll('#labels button').forEach((btn) => {
    btn.classList.toggle('active', btn.getAttribute('data-label') === label);
  });
  statusEl.className = 'meta';
  statusEl.innerHTML = 'Ready · label <strong>' + label + '</strong> · snaps exact /live.jpg';
}

document.querySelectorAll('#labels button').forEach((btn) => {
  btn.onclick = () => setLabel(btn.getAttribute('data-label'));
});

function tickLive() {
  // Raw CAM only — no detection overlay on train-snap.
  live.src = '/train-live.jpg?t=' + Date.now();
}
live.onload = () => { setTimeout(tickLive, 120); };
live.onerror = () => { setTimeout(tickLive, 500); };
tickLive();

async function refreshList() {
  try {
    const r = await fetch('/api/stream-snaps?limit=48&t=' + Date.now(), { cache: 'no-store' });
    const j = await r.json();
    if (j.dir) dirPath.textContent = j.dir;
    const c = j.counts || {};
    const labelNames = { crack: 'Crack', clean: 'Clean', dirty: 'Dirty', dirty_crack: 'Dirty/Crack', unlabeled: 'Unlabeled' };
    countsEl.innerHTML = ['crack','clean','dirty','dirty_crack','unlabeled'].map((k) =>
      '<span>' + (labelNames[k] || k) + ': <b style="color:#f4ece4">' + (c[k] || 0) + '</b></span>'
    ).join('');
    const items = j.items || [];
    if (!items.length) {
      grid.innerHTML = '<div class="hint" style="padding:8px">No snaps yet — press SNAP when the egg looks right.</div>';
      return;
    }
    grid.innerHTML = items.map((it) =>
      '<div class="tile" data-url="' + it.url + '">'
      + '<img loading="lazy" src="' + it.url + '?t=' + Date.now() + '" alt="' + it.file + '"/>'
      + '<div class="info"><b>' + (it.label || '') + '</b><br/>' + (it.mtime || '') + '</div></div>'
    ).join('');
    grid.querySelectorAll('.tile').forEach((el) => {
      el.onclick = () => window.open(el.getAttribute('data-url'), '_blank');
    });
  } catch (e) {
    statusEl.className = 'meta err';
    statusEl.innerHTML = '<strong>Backend unreachable</strong> — start the farm backend first';
  }
}

async function snap() {
  if (snapping) return;
  snapping = true;
  snapBtn.disabled = true;
  flash.classList.add('on');
  setTimeout(() => flash.classList.remove('on'), 90);
  try {
    const r = await fetch('/api/stream-snap?label=' + encodeURIComponent(label) + '&t=' + Date.now(), {
      method: 'POST',
      cache: 'no-store',
    });
    const j = await r.json();
    if (!j.ok) {
      statusEl.className = 'meta err';
      if (j.duplicate) {
        statusEl.innerHTML = '<strong>Duplicate skipped</strong> · same frame already saved'
          + (j.contentId ? (' · id ' + j.contentId) : '')
          + ' · wait for a new live frame';
      } else {
        statusEl.innerHTML = '<strong>Snap failed</strong> · ' + (j.error || ('HTTP ' + r.status));
      }
    } else {
      statusEl.className = 'meta';
      statusEl.innerHTML = '<strong>Saved</strong> · ' + j.label
        + ' · <code>' + (j.uniqueId || j.file) + '</code>'
        + ' · ' + j.bytes + 'B';
      refreshList();
    }
  } catch (e) {
    statusEl.className = 'meta err';
    statusEl.innerHTML = '<strong>Snap failed</strong> · network error';
  } finally {
    snapping = false;
    snapBtn.disabled = false;
  }
}

snapBtn.onclick = snap;
window.addEventListener('keydown', (ev) => {
  if (ev.target && /input|textarea|select/i.test(ev.target.tagName)) return;
  if (ev.code === 'Space' || ev.key === 's' || ev.key === 'S') {
    ev.preventDefault();
    snap();
  } else if (ev.key === '1') setLabel('crack');
  else if (ev.key === '2') setLabel('clean');
  else if (ev.key === '3') setLabel('dirty');
  else if (ev.key === '4') setLabel('dirty_crack');
  else if (ev.key === '0') setLabel('unlabeled');
});

setLabel('crack');
refreshList();
setInterval(refreshList, 4000);
</script>
</body>
</html>
"""


def train_snap_page():
    """Localhost UI: snap exact live stream frames for crack/clean/dirty training."""
    return HTMLResponse(
        content=_TRAIN_SNAP_PAGE_HTML,
        headers={
            'Cache-Control': 'no-store',
            'Access-Control-Allow-Origin': '*',
        },
    )


_MJPEG_BOUNDARY = b'egglive'


def _pick_live_stream_jpeg(raw: bytes, raw_seq: int, raw_at: float):
    """Prefer painted tracker oval when fresh; else motion/raw full FOV."""
    now = time.monotonic()
    with _hud_lock:
        has_hud = _hud_box is not None
    with _view_lock:
        painted = _view_jpeg
        painted_at = float(_view_at or 0.0)
        painted_seq = int(_view_seq or 0)
    with _motion_lock:
        motion = _motion_jpeg
        motion_seq = int(_motion_seq)
        motion_at = float(_motion_at)
    raw_age = (now - float(raw_at or 0.0)) if raw_at else 999.0
    motion_age = (now - motion_at) if motion_at else 999.0
    painted_age = (now - painted_at) if painted_at else 999.0
    # When a model detection overlay is active, keep serving painted frames up to 0.6s
    # instead of alternating back to un-boxed raw every frame (which caused blinking).
    if (
        has_hud
        and painted
        and painted[:2] == b'\xff\xd8'
        and painted_age <= 0.60
    ):
        return painted, int(painted_seq or raw_seq)
    # In raw pass-through mode, send the untouched high-quality OV5640 JPEG directly
    # with zero extra thread hop or re-encoding lag.
    if LIVE_RAW_ONLY and not LIVE_SHELL_DETAIL and not LIVE_FOLLOW_EGG:
        if raw and raw[:2] == b'\xff\xd8' and raw_age <= 2.0:
            return raw, int(raw_seq)
    if motion and motion[:2] == b'\xff\xd8' and motion_age <= 1.5:
        return motion, int(motion_seq or raw_seq)
    if raw and raw[:2] == b'\xff\xd8' and raw_age <= 2.0:
        return raw, int(raw_seq)
    return b'', int(raw_seq)


def _mjpeg_parts():
    """Yield multipart MJPEG parts — latest frame only (up to ~33 FPS), no backlog."""
    seen_seq = -1
    seen_tick = -1
    last_yield = 0.0
    # 4 Mbps+ smooth motion FastAPI MJPEG (~12.5 FPS, drops stale intermediates so motion stays fluid).
    min_gap = float(os.environ.get('LIVE_MJPEG_MIN_GAP_SEC', '0.08'))
    min_gap = max(0.030, min(0.35, min_gap))
    while True:
        with _frame_cond:
            if _raw_seq == seen_seq and _stream_tick == seen_tick:
                _frame_cond.wait(timeout=0.008)
            seq = int(_raw_seq)
            tick = int(_stream_tick)
            raw = _last_raw
            raw_at = _last_raw_at
        if seq == seen_seq and tick == seen_tick:
            continue
        data, out_seq = _pick_live_stream_jpeg(raw, seq, raw_at)
        if not data or data[:2] != b'\xff\xd8':
            seen_seq = seq
            seen_tick = tick
            continue
        now = time.monotonic()
        # Drop intermediates when the client cannot keep up — always send newest later.
        if last_yield and (now - last_yield) < min_gap:
            seen_seq = max(seq, int(out_seq))
            seen_tick = tick
            continue
        seen_seq = max(seq, int(out_seq))
        seen_tick = tick
        last_yield = now
        header = (
            b'--' + _MJPEG_BOUNDARY + b'\r\n'
            b'Content-Type: image/jpeg\r\n'
            b'Content-Length: ' + str(len(data)).encode('ascii') + b'\r\n'
            b'\r\n'
        )
        yield header + data + b'\r\n'


async def live_mjpeg():
    """Continuous MJPEG — browser <img> paints every CAM push (follows hand motion)."""
    return StreamingResponse(
        _mjpeg_parts(),
        media_type='multipart/x-mixed-replace; boundary=egglive',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
            'Pragma': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )


async def proxy_stream(request=None):
    """MJPEG stream — same push path as /live.mjpeg."""
    return StreamingResponse(
        _mjpeg_parts(),
        media_type='multipart/x-mixed-replace; boundary=egglive',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store, no-cache, must-revalidate',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )


def _live_status_dict() -> dict:
    """Sync HUD payload for Flutter /watch + threaded front door.

    Must stay sync — front door used to call async live_status() and always
    got {"ok":false}, so the UI stuck on "waiting egg" while CAM frames were live.
    """
    now = time.monotonic()
    with _raw_lock:
        raw_at = _last_raw_at
        has_raw = bool(_last_raw)
        raw_len = len(_last_raw) if _last_raw else 0
        raw_ok = bool(_last_raw and _last_raw[:2] == b'\xff\xd8')
    frame_age = (now - raw_at) if raw_at else 999.0
    frame_live = (
        has_raw
        and raw_at > 0
        and frame_age < LIVE_VIEW_MAX_AGE_SEC
        and raw_len >= 800
        and raw_ok
    )
    hb_live = _hardware_online()
    # Keep banner status strictly in sync with actual live frames (never show "Camera online"
    # when the Live Camera box is displaying "ESP32-CAM offline").
    cam_online = bool(
        frame_live
        or (has_raw and frame_age <= LIVE_VIEW_HOLD_SEC)
    )
    metrics['connected'] = bool(cam_online)
    egg_now = bool(_egg_in_view)
    with _track_lock:
        tracking = (
            frame_live
            and egg_now
            and _track['box'] is not None
            and bool(_track.get('confirmed'))
        )
        track_id = int(_track['id'] or 0) if tracking else 0
    scanning, scan_left = _scan_active()
    with _egg_pipe_lock:
        awaiting_weight = bool(_egg_pipe.get('awaiting_weight'))
        pending_id = str(_egg_pipe.get('id') or '')
        pipe_cam = str(_egg_pipe.get('camera') or '')
    lab = str(metrics.get('lastLabel') or '')
    low = lab.lower().strip()
    quality = 'empty'
    # Active SCAN wins — including when a prior egg still awaits weight.
    if scanning and (egg_now or tracking):
        quality = 'scanning'
        awaiting_weight = False
    elif awaiting_weight and (egg_now or tracking) and not scanning:
        pc = pipe_cam.lower()
        if 'dirty' in pc:
            quality = 'dirty'
        elif 'crack' in pc:
            quality = 'crack'
        else:
            quality = 'clean'
    elif not egg_now or not tracking:
        quality = 'empty'
        scanning = False
        scan_left = 0.0
    elif low in ('scanning', 'egg', 'detecting'):
        quality = 'scanning'
    elif 'dirty' in low:
        quality = 'dirty'
    elif 'no crack' in low or low.startswith('clean') or low == 'clean egg':
        quality = 'clean'
    elif 'crack' in low:
        quality = 'crack'
    else:
        quality = 'scanning'
    if quality == 'empty':
        shown_label = 'N/A'
    elif quality == 'scanning':
        shown_label = 'Scanning'
    elif quality == 'clean':
        shown_label = 'Clean Egg'
    elif quality == 'crack':
        shown_label = 'Crack Egg'
    elif quality == 'dirty':
        shown_label = 'Dirty Egg'
    else:
        shown_label = metrics.get('lastLabel') or 'Empty Model'
    return {
        'ok': True,
        'label': shown_label,
        'confidence': metrics.get('lastConfidence', 0) if quality != 'empty' else 0,
        'connected': bool(cam_online),
        'cameraConnected': bool(cam_online),
        'frameLive': bool(frame_live),
        'frameAgeMs': int(round(min(frame_age, 999.0) * 1000)),
        'hardwareOnline': bool(hb_live),
        'tracking': tracking,
        'trackId': track_id if tracking else 0,
        'quality': quality,
        'scanning': bool(scanning),
        'scanLeft': float(scan_left),
        'scanTotal': float(SCAN_SEC),
        'cameraStream': '/stream',
        'goodEggs': int(metrics.get('goodEggs') or 0),
        'crackedEggs': int(metrics.get('crackedEggs') or 0),
        'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
        'lastWeightGrams': metrics.get('lastWeightGrams', 0),
        'lastSizeClass': metrics.get('lastSizeClass', 'N/A'),
        'awaitingWeight': awaiting_weight,
        'pendingEggId': pending_id,
        'pipeCamera': pipe_cam,
        'predictions': [] if quality == 'empty' else _copy_relay_predictions(),
        'eggSeen': bool(egg_now or tracking or scanning),
    }


async def live_status():
    """Fast HUD for Flutter /watch — stay on the event loop (never block threadpool)."""
    return JSONResponse(_live_status_dict(), headers=_NO_STORE)


# Served from the threaded front door too — CF /watch must not wait on busy uvicorn.
_WATCH_PAGE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Egg live detection</title>
<style>
  html,body{margin:0;height:100%;overflow:hidden;background:#0d0b0a;color:#f3efe9;font-family:Segoe UI,sans-serif}
  .wrap{height:100%;box-sizing:border-box;padding:12px 16px;display:flex;flex-direction:column;overflow:hidden}
  h1{font-size:18px;margin:0 0 4px}
  .sub{color:#b7aea6;margin:0 0 10px;font-size:13px}
  img{width:min(960px,100%);height:min(78vh,720px);object-fit:contain;background:#111;border-radius:0;display:block;filter:none!important;-webkit-filter:none!important;image-rendering:auto}
  #hud{margin-top:10px;font-size:22px;font-weight:700}
  #hud.clean{color:#6ee7a8} #hud.crack{color:#f87171} #hud.dirty{color:#fbbf24}
  #hud.scanning{color:#93c5fd} #hud.egg{color:#e5e7eb}
</style>
</head>
<body>
<div class="wrap">
  <h1>Live camera · egg tracker</h1>
  <p class="sub">Waiting egg → 5s SCAN votes → then Clean / Crack / Dirty</p>
  <img id="cam" alt="live camera">
  <div id="hud">waiting egg</div>
</div>
<script>
const cam = document.getElementById('cam');
const hud = document.getElementById('hud');
// v6: continuous MJPEG push — follows hand motion (no snapshot poll).
let lastBlobAt = Date.now();
function attachMjpeg() {
  cam.src = '/live.mjpeg?t=' + Date.now();
        lastBlobAt = Date.now();
}
cam.onload = function () { lastBlobAt = Date.now(); };
cam.onerror = function () {
  setTimeout(attachMjpeg, 1200);
};
attachMjpeg();
// Reconnect if the multipart stream stalls.
setInterval(function () {
  if (Date.now() - lastBlobAt > 9000) attachMjpeg();
}, 4000);
async function hudTick() {
  try {
    const s = await fetch('/live-status?t=' + Date.now(), {cache:'no-store'});
    if (s.ok) {
      const j = await s.json();
      hud.className = '';
      const age = (typeof j.frameAgeMs === 'number') ? j.frameAgeMs : 9999;
      const blobAge = lastBlobAt ? (Date.now() - lastBlobAt) : 99999;
      const hasPic = (!!(j.frameLive) && age < 8000) || blobAge < 8000;
      const eggOn = !!(j.tracking || j.scanning || j.awaitingWeight);
      const pipe = String(j.pipeCamera || '').toLowerCase();
      if (!hasPic) {
        hud.textContent = 'connecting…';
      } else if (j.awaitingWeight) {
        if (j.quality === 'crack' || pipe === 'crack') {
          hud.className = 'crack';
          hud.textContent = 'CRACK — waiting scale';
        } else if (j.quality === 'dirty' || pipe === 'dirty') {
          hud.className = 'dirty';
          hud.textContent = 'DIRTY — waiting scale';
        } else {
          hud.className = 'clean';
          hud.textContent = 'CLEAN — waiting scale';
        }
      } else if (!eggOn || j.quality === 'empty') {
        hud.textContent = 'waiting egg';
      } else if (j.quality === 'clean') {
        hud.className = 'clean';
        hud.textContent = 'CLEAN';
      } else if (j.quality === 'crack') {
        hud.className = 'crack';
        hud.textContent = 'CRACK';
      } else if (j.quality === 'dirty') {
        hud.className = 'dirty';
        hud.textContent = 'DIRTY';
      } else if (j.quality === 'scanning' || j.scanning) {
        hud.className = 'scanning';
        const left = (typeof j.scanLeft === 'number') ? j.scanLeft : 0;
        const total = (typeof j.scanTotal === 'number' && j.scanTotal > 0) ? j.scanTotal : 5.0;
        const done = Math.min(total, Math.max(0, total - left));
        hud.textContent = 'DETECTING… ' + done.toFixed(1) + 's / ' + total.toFixed(1) + 's';
      } else {
        hud.textContent = 'waiting egg';
      }
    }
  } catch (e) {}
  setTimeout(hudTick, 400);
}
hudTick();
</script>
</body>
</html>"""


def live_watch():
    return HTMLResponse(
        content=_WATCH_PAGE_HTML,
        headers={
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store',
            'Content-Security-Policy': (
        "default-src 'self'; img-src 'self' blob: data:; "
        "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'"
            ),
        },
    )


def api_antibanding(v: str = '60'):
    """Proxy antibanding (flicker line filter) requests to the ESP32-CAM."""
    target_urls = _cam_aec_urls()
    for u in target_urls:
        base = u.rsplit('/', 1)[0]
        try:
            r = requests.get(f'{base}/antibanding?v={v}', timeout=2.5)
            if r.status_code == 200:
                try:
                    return JSONResponse(content=r.json(), headers={'Access-Control-Allow-Origin': '*'})
                except Exception:
                    return Response(content=r.content, media_type=r.headers.get('content-type', 'application/json'), headers={'Access-Control-Allow-Origin': '*'})
        except Exception:
            pass
    return JSONResponse(content={'antibanding': v, 'status': 'queued'}, headers={'Access-Control-Allow-Origin': '*'})


def api_sensor_telemetry():
    """Proxy sensor telemetry requests to the ESP32-CAM."""
    target_urls = _cam_aec_urls()
    for u in target_urls:
        base = u.rsplit('/', 1)[0]
        try:
            r = requests.get(f'{base}/sensor', timeout=2.5)
            if r.status_code == 200:
                try:
                    return JSONResponse(content=r.json(), headers={'Access-Control-Allow-Origin': '*'})
                except Exception:
                    return Response(content=r.content, media_type='application/json', headers={'Access-Control-Allow-Origin': '*'})
        except Exception:
            pass
    return JSONResponse(content=_cam_sensor_info or {'status': 'standby', 'antibanding': '60Hz'}, headers={'Access-Control-Allow-Origin': '*'})


def api_aec_proxy(v: str = 'auto', anti: str = None):
    """Proxy AEC exposure or auto commands to ESP32-CAM."""
    target_urls = _cam_aec_urls()
    query = f'v={v}'
    if anti:
        query += f'&anti={anti}'
    for u in target_urls:
        base = u.rsplit('/', 1)[0]
        try:
            r = requests.get(f'{base}/aec?{query}', timeout=2.5)
            if r.status_code == 200:
                return Response(content=r.content, media_type='text/plain', headers={'Access-Control-Allow-Origin': '*'})
        except Exception:
            pass
    return Response(content=f'aec={v}', media_type='text/plain', headers={'Access-Control-Allow-Origin': '*'})


def reset_metrics():
    """Zero today's live counters and delete today's Firestore egg_readings."""
    return _reset_metrics_dict()


def api_ping():
    """Tiny reachability check for ESP32 (fixes false http=-1 when backend was down)."""
    return {'ok': True, 't': time.time()}


async def receive_frame(request=None):
    """ESP32-CAM pushes JPEG here. Store immediately — no per-frame thread lag."""
    data = await request.body()
    if len(data) < 200 or data[:2] != b'\xff\xd8':
        return Response(status_code=400)

    # Hot path is lock+copy only (slim/paint are async). Sync store = lower lag.
    try:
        _store_live_jpeg(data)
    except Exception:
        pass
    return Response(
        content=b'ok',
        status_code=200,
        media_type='text/plain',
        headers={
            'Connection': 'keep-alive',
            'Keep-Alive': 'timeout=60, max=10000',
            'Content-Length': '2',
        },
    )


def _handle_weight_dict(body: dict) -> tuple[dict, int]:
    """Apply a DevKit/scale weight payload. Returns (json_body, http_status)."""
    global _pending_weight, _last_live_weight_at
    if not isinstance(body, dict):
        body = {}
    grams = body.get('weightGrams')
    if grams is None or not isinstance(grams, (int, float)):
        return {'error': 'weightGrams (number) required'}, 400
    status = str(body.get('measurementStatus') or 'uncalibrated').strip().lower()
    if status not in ('calibrated', 'uncalibrated', 'simulated'):
        status = 'uncalibrated'
    # Do not apply legacy scale correction to simulated integration weights.
    if status != 'simulated':
        grams = correct_scale_grams(float(grams))
    else:
        grams = float(grams)
    device_id = str(body.get('deviceId') or 'egg-station').strip()[:64] or 'egg-station'
    if grams < 5.0:
        held = metrics.get('lastWeightGrams') or 0
        if time.monotonic() - _last_live_weight_at >= 5.0:
            metrics['lastWeightGrams'] = 0.0
            metrics['lastSizeClass'] = 'N/A'
            metrics['lastMeasurementStatus'] = status
            with _weight_lock:
                _pending_weight = None
            print(f'[weight] empty {grams}g ({status})', flush=True)
        else:
            print(f'[weight] empty pulse ignored - keeping {held}g', flush=True)
        return {
            'ok': True,
            'empty': True,
            'weightGrams': metrics.get('lastWeightGrams') or 0.0,
        }, 200
    # Accept inaccurate load-cell readings (soft cell often lands 10–40 g or 90–140 g).
    if grams > 2000.0:
        print(f'[weight] Ignored {grams}g - out of range', flush=True)
        return {'ok': False, 'ignored': True, 'weightGrams': grams}, 200
    _last_live_weight_at = time.monotonic()
    with _weight_lock:
        if 5.0 <= grams <= 250.0 or status == 'simulated':
            _pending_weight = grams
    size = str(body.get('sizeClass') or '').strip().lower()
    if not size:
        size = classify_size(grams if grams <= 150.0 else 150.0)
    if grams > 150.0:
        size = 'jumbo'
    metrics['lastWeightGrams'] = grams
    metrics['lastSizeClass'] = size
    metrics['lastMeasurementStatus'] = status
    metrics['status'] = 'Running'
    print(
        f'[weight] Received {grams}g -> {size} [{status}] device={device_id}',
        flush=True,
    )
    _decide_after_weight(grams)
    # Continue in receive_weight / caller for commitEgg attach.
    return {
        '_continue': True,
        'grams': grams,
        'size': size,
        'status': status,
        'device_id': device_id,
        'body': body,
    }, 200


def _weight_response(body: dict) -> tuple[dict, int]:
    """Full POST /weight handler (front door + FastAPI). Sync-safe."""
    early, code = _handle_weight_dict(body if isinstance(body, dict) else {})
    if not early.get('_continue'):
        return early, code
    grams = float(early['grams'])
    size = str(early['size'])
    status = str(early['status'])
    device_id = str(early['device_id'])
    body = early.get('body') or (body if isinstance(body, dict) else {})

    record_id = None
    sync_status = None
    linked = False
    commit = bool(body.get('commitEgg')) or bool(str(body.get('eventId') or '').strip())
    if commit and 5.0 <= grams <= 250.0:
        # FIFO first: oldest Clean still awaiting ≥5 g — never steal for a newer egg.
        _restore_pipe_from_pending()
        oldest = _oldest_pending_clean()
        if oldest and oldest.get('id'):
            _arm_pipe_for_detection(oldest)
            record_id = _attach_scale_to_camera_egg(
                grams,
                size,
                measurement_status=status,
                device_id=device_id,
                force=True,
            )
            linked = bool(record_id)
            with _weight_lock:
                _pending_weight = None
        if not linked:
            # Fallback: current pipe if it is still awaiting this egg.
            with _egg_pipe_lock:
                awaiting = bool(_egg_pipe.get('awaiting_weight')) and bool(
                    _egg_pipe.get('id')
                )
            if awaiting:
                record_id = _attach_scale_to_camera_egg(
                    grams, size, measurement_status=status, device_id=device_id,
                )
                linked = bool(record_id)
                with _weight_lock:
                    _pending_weight = None
        if not linked:
            # Last chance: newest row still flagged awaitingWeight (Clean only).
            pending = _latest_pending_detection()
            if pending and pending.get('id'):
                _arm_pipe_for_detection(pending)
                record_id = _attach_scale_to_camera_egg(
                    grams,
                    size,
                    measurement_status=status,
                    device_id=device_id,
                    force=True,
                )
                linked = bool(record_id)
                with _weight_lock:
                    _pending_weight = None
        if not linked:
            camera = str(body.get('cameraResult') or '').strip()[:80]
            sorting = str(body.get('sortingResult') or '').strip()[:80]
            with _raw_lock:
                cam_at = _last_raw_at
            cam_live = bool(cam_at and (time.monotonic() - cam_at) <= 8.0)
            # A days-old "Crack Egg" label must not be written onto today's weight.
            if not cam_live:
                if camera.upper() in ('', 'STATION', 'PENDING', 'INTEGRATION', 'SCANNING'):
                    camera = 'Pending'
                if camera in ('Crack', 'Dirty') and sorting != 'Reject':
                    camera = 'Pending'
                    sorting = ''
            elif not camera or camera.upper() in (
                'STATION', 'PENDING', 'INTEGRATION', 'SCANNING',
            ):
                live_lab = str(metrics.get('lastLabel') or '')
                low = live_lab.lower()
                if 'dirty' in low:
                    camera = 'Dirty'
                elif 'crack' in low and 'no crack' not in low:
                    camera = 'Crack'
                elif 'clean' in low or 'no crack' in low:
                    camera = 'Clean'
                else:
                    camera = camera or 'Pending'
            if camera in ('Crack', 'Dirty'):
                sorting = 'Reject'
            elif not sorting:
                sorting = 'Good' if camera == 'Clean' else 'Pending'
            event_id = str(body.get('eventId') or '').strip() or None
            record_id = remember_sorted_egg(
                weight=grams,
                size_class=size,
                camera_result=camera,
                sorting_result=sorting,
                record_id=event_id,
                measurement_status=status,
                device_id=device_id,
            )
            print(
                f'[weight] standalone {grams}g {size} cam={camera} (no open Clean egg)',
                flush=True,
            )
        try:
            get_store().sync_once()
        except Exception as exc:
            print(f'[weight] egg sync later: {exc}', flush=True)
        row = get_store().get(record_id) or {} if record_id else {}
        sync_status = row.get('sync_status', 'pending') if row else None
        print(
            f'[weight] egg event {record_id} sync={sync_status} linked={linked}',
            flush=True,
        )

    return {
        'ok': True,
        'weightGrams': grams,
        'sizeClass': size,
        'measurementStatus': status,
        'deviceId': device_id,
        'recordId': record_id,
        'syncStatus': sync_status,
        'linkedToCamera': linked,
    }, 200


def _reset_metrics_dict() -> dict:
    """Zero live counters (front door + FastAPI)."""
    global _force_empty_records_save
    metrics['goodEggs'] = 0
    metrics['crackedEggs'] = 0
    metrics['dirtyEggs'] = 0
    with _egg_pipe_lock:
        _egg_pipe['id'] = ''
        _egg_pipe['camera'] = ''
        _egg_pipe['category'] = ''
        _egg_pipe['awaiting_weight'] = False
        _egg_pipe['weighed'] = False
        _egg_pipe['opened_at'] = 0.0
    metrics['lastLabel'] = 'N/A'
    metrics['lastConfidence'] = 0.0
    metrics['lastWeightGrams'] = 0.0
    metrics['lastSizeClass'] = 'N/A'
    metrics['status'] = 'Counters reset'
    detection_records.clear()
    debug_info['frameCount'] = 0
    debug_info['rawScores'] = []
    debug_info['topClasses'] = []
    _force_empty_records_save = True
    _save_live_detections()
    get_store().clear_memory()
    deleted = 0
    try:
        deleted = int(delete_eggs_for_utc_day())
    except Exception as exc:
        print(f'[reset] Firestore day clear skipped: {exc}', flush=True)
    print(f'[reset] counters cleared, firestore_deleted={deleted}', flush=True)
    return {'reset': True, 'firestoreDeleted': deleted}


async def receive_weight(request=None):
    """
    Accept a weight reading from an external scale (e.g. Arduino + load cell).
    Live UI updates always. Simulated/uncalibrated values are labeled.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    payload, code = _weight_response(body if isinstance(body, dict) else {})
    if code >= 400:
        return JSONResponse(payload, status_code=code)
    return payload


def _egg_sync_loop() -> None:
    while True:
        try:
            done = get_store().sync_once()
            if done:
                print(f'[egg-sync] uploaded {done} egg(s) to Firestore', flush=True)
        except Exception as exc:
            print(f'[egg-sync] retry later: {exc}', flush=True)
        time.sleep(1.5)  # retry pending Firebase uploads quickly


def ensure_background_thread():
    """Start the stream worker once (safe under uvicorn reload)."""
    global _thread_started
    with _thread_lock:
        if _thread_started:
            return
        _thread_started = True
    print('[main] Starting background stream worker...')
    print('[main] Egg history = Firestore egg_readings only (no SQLite)')
    thread = threading.Thread(target=stream_worker, daemon=True)
    thread.start()
    threading.Thread(target=_egg_sync_loop, daemon=True).start()


def _on_startup():
    global labels
    classify_on = os.environ.get('CLASSIFY_ENABLED', '1').strip().lower() not in (
        '0', 'false', 'no',
    )
    if not labels:
        print('Loading labels...')
        labels = load_labels(LABELS_PATH) if LABELS_PATH.is_file() else [
            'Empty Model', 'No Crack Egg', 'Crack Egg', 'Dirty Egg',
        ]
        print(f'Labels loaded: {labels}')
        if classify_on:
            if _tf_ready:
                # Sidecar already holds models — do NOT load_model() here.
                # In-process load blocked uvicorn bind → zombie front / laggy Live.
                print('Hybrid detectors already ready (TF sidecar).', flush=True)
            elif _tf_proc is not None and _tf_proc.is_alive():
                # __main__ already launched sidecar non-blocking — do not stall startup.
                print(
                    'TF sidecar still loading in background (API already up)...',
                    flush=True,
                )
            else:
                # Prefer non-blocking launch so /health and live.jpg stay up.
                print(
                    'Starting TF sidecar in background: YOLO + Empty/Clean SavedModel...',
                    flush=True,
                )
                if not start_tf_sidecar(wait=False):
                    print(
                        'Sidecar launch failed — loading models in-process (may lag live)',
                        flush=True,
                    )
                    load_model()
                    print('Hybrid detectors ready (in-process fallback).', flush=True)
        else:
            print(
                'Models SKIPPED (CLASSIFY_ENABLED=0) — live camera only',
                flush=True,
            )
    # Clear weighed leftovers only. Keep in-flight Clean rows awaiting pad grams
    # so CAMERA→CLEAN→WEIGHING→FULL RESULT can finish after a farm restart.
    for rec in detection_records:
        if rec.get('awaitingWeight') and _detection_grams(rec) >= 5.0:
            rec['awaitingWeight'] = False
            if str(rec.get('sizeClass') or '').lower() in ('pending', 'unsized', ''):
                rec['sizeClass'] = classify_size(_detection_grams(rec))
        elif _detection_is_reject(rec):
            rec['awaitingWeight'] = False
            if str(rec.get('sizeClass') or '').lower() in ('pending', 'unsized', ''):
                rec['sizeClass'] = 'N/A'
    with _egg_pipe_lock:
        _egg_pipe['id'] = ''
        _egg_pipe['camera'] = ''
        _egg_pipe['category'] = ''
        _egg_pipe['awaiting_weight'] = False
        _egg_pipe['weighed'] = False
        _egg_pipe['opened_at'] = 0.0
    try:
        _restore_pipe_from_pending()
    except Exception:
        pass
    try:
        _save_live_detections()
    except Exception:
        pass
    ensure_background_thread()


async def farm_snapshot_put(request=None):
    """Shared farm ledger so seller sales update admin inventory/sales."""
    user = get_user_from_authorization(request.headers.get('authorization'))
    if user is None:
        return JSONResponse(
            {'error': 'Sign in again.', 'code': 'unauthorized'},
            status_code=401,
        )
    try:
        payload = await request.json()
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        return JSONResponse(
            {'error': 'Invalid farm snapshot.', 'code': 'invalid_request'},
            status_code=400,
        )
    merged = put_shared_farm_snapshot(int(user['id']), payload)
    return {'ok': True, 'snapshot': merged}


async def farm_snapshot_get(request=None):
    user = get_user_from_authorization(request.headers.get('authorization'))
    if user is None:
        return JSONResponse(
            {'error': 'Sign in again.', 'code': 'unauthorized'},
            status_code=401,
        )
    shared = get_shared_farm_snapshot(int(user['id']))
    if shared is None:
        return JSONResponse({'snapshot': None}, status_code=404)
    return {'snapshot': shared}


_RELEASES_DIR = Path(__file__).resolve().parent.parent / 'releases'


async def downloads_version_json():
    path = _RELEASES_DIR / 'version.json'
    if not path.is_file():
        return JSONResponse({'error': 'no_release'}, status_code=404)
    return FileResponse(
        path,
        media_type='application/json',
        headers={'Cache-Control': 'no-store'},
    )


async def downloads_smartsort_apk():
    path = _RELEASES_DIR / 'smartsort.apk'
    if not path.is_file():
        return JSONResponse({'error': 'apk_missing'}, status_code=404)
    return FileResponse(
        path,
        media_type='application/vnd.android.package-archive',
        filename='smartsort.apk',
        headers={
            'Cache-Control': 'no-cache',
            'Access-Control-Allow-Origin': '*',
        },
    )


async def downloads_index():
    version_path = _RELEASES_DIR / 'version.json'
    meta = {}
    if version_path.is_file():
        try:
            meta = json.loads(version_path.read_text(encoding='utf-8'))
        except Exception:
            meta = {}
    ver = str(meta.get('versionName') or 'latest')
    html = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>SMARTSORT Android</title></head>'
        '<body style="font-family:sans-serif;background:#1A120C;color:#F7F3EA;'
        'padding:2rem;max-width:420px;margin:auto">'
        '<h1 style="color:#E8B84A">SMARTSORT</h1>'
        f'<p>Android app version <b>{ver}</b></p>'
        '<p><a style="color:#E8B84A;font-size:1.2rem" '
        'href="/downloads/smartsort.apk">Download APK</a></p>'
        '<p style="color:#C8BBA8;font-size:0.9rem">After install, open the app. '
        'It will prompt when a newer build is published.</p>'
        '</body></html>'
    )
    return HTMLResponse(html, headers={'Cache-Control': 'no-store'})




def _front_health_bytes() -> bytes:
    now = time.monotonic()
    with _raw_lock:
        raw_at = _last_raw_at
        has_raw = bool(_last_raw)
    frame_age = (now - raw_at) if raw_at else 999.0
    cam = bool(has_raw and frame_age <= LIVE_VIEW_MAX_AGE_SEC)
    payload = {
        'backend': 'ready',
        'ok': True,
        'connected': cam,
        'cameraConnected': cam,
        'hardwareOnline': _hardware_online(),
        'frameLive': cam,
        'frameAgeMs': int(round(min(frame_age, 99.0) * 1000)),
        'sensor': _health_dict_sensor(),
        'modelsReady': _quality_models_ready(),
        'status': (
            'Running'
            if cam
            else 'Running — waiting for ESP32-CAM'
        ),
    }
    return json.dumps(payload).encode('utf-8')


def _start_tunnel_front_door(public_host: str, public_port: int) -> None:
    """Pure Python ThreadingHTTPServer on :public_port (no FastAPI / no uvicorn)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlparse

    class FrontHandler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):  # noqa: N802
            return

        def handle(self):
            # ESP32 / tunnel often RST/abort mid-read — swallow cleanly without traceback spam.
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                return
            except OSError as exc:
                if getattr(exc, 'winerror', None) in (10054, 10053, 10058):
                    return
                raise

        def _device_or_session(self) -> bool:
            """Station token is a fast compare. Session is only the fallback."""
            expected = farm_device_token()
            got = (
                self.headers.get('X-Farm-Device-Token')
                or self.headers.get('X-Device-Token')
                or ''
            ).strip()
            if expected and got and hmac.compare_digest(got, expected):
                return True
            try:
                return get_user_from_authorization(
                    self.headers.get('Authorization'),
                ) is not None
            except Exception:
                return False

        def _direct_lan(self) -> bool:
            """This PC only. Tunnel visitors always carry a Cloudflare header."""
            if (
                self.headers.get('Cf-Connecting-Ip')
                or self.headers.get('CF-Connecting-Ip')
                or self.headers.get('CF-Ray')
                or self.headers.get('Cf-Ray')
            ):
                return False
            peer = self.client_address[0] if self.client_address else ''
            return _is_private_ip(peer)

        def _send(self, code: int, body: bytes, headers: dict[str, str]) -> None:
            try:
                self.send_response(code)
                for key, val in headers.items():
                    self.send_header(key, val)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                if body and self.command != 'HEAD':
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                # Browser / cloudflared aborted mid-write — not a CAM fault.
                return

        def _send_file(self, code: int, file_path: Path, headers: dict[str, str]) -> None:
            size = file_path.stat().st_size
            self.send_response(code)
            for key, val in headers.items():
                self.send_header(key, val)
            self.send_header('Content-Length', str(size))
            self.end_headers()
            if self.command == 'HEAD':
                return
            with file_path.open('rb') as fh:
                while True:
                    chunk = fh.read(1024 * 256)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _send_json(self, code: int, obj, extra_headers: dict[str, str] | None = None) -> None:
            hdrs = {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Private-Network': 'true',
                'Cache-Control': 'no-store',
                'Connection': 'close',
            }
            if extra_headers:
                hdrs.update(extra_headers)
            body = json.dumps(obj, separators=(',', ':')).encode('utf-8')
            self._send(code, body, hdrs)

        def _read_json_body(self, max_bytes: int = 2_000_000):
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                length = 0
            length = max(0, min(length, max_bytes))
            raw_b = self.rfile.read(length) if length else b''
            if not raw_b:
                return {}
            try:
                return json.loads(raw_b.decode('utf-8', errors='ignore'))
            except Exception:
                return None

        def do_OPTIONS(self):  # noqa: N802
            self._send(204, b'', {
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Private-Network': 'true',
                'Access-Control-Allow-Methods': 'GET,POST,OPTIONS,PUT,PATCH,DELETE',
                'Access-Control-Allow-Headers': '*',
            })

        def do_HEAD(self):  # noqa: N802
            self.do_GET()

        def _serve_auth(self) -> None:
            """Run Flask auth WSGI here — never wait on busy uvicorn :8001."""
            from io import BytesIO

            raw_path = self.path or '/auth'
            path = raw_path.split('?', 1)[0]
            query = raw_path.split('?', 1)[1] if '?' in raw_path else ''
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                length = 0
            length = max(0, min(length, 1_000_000))
            body = self.rfile.read(length) if length else b''
            environ = {
                'REQUEST_METHOD': self.command,
                'SCRIPT_NAME': '',
                'PATH_INFO': path,
                'QUERY_STRING': query,
                'SERVER_NAME': self.server.server_address[0],
                'SERVER_PORT': str(self.server.server_address[1]),
                'SERVER_PROTOCOL': self.request_version,
                'wsgi.version': (1, 0),
                'wsgi.url_scheme': 'http',
                'wsgi.input': BytesIO(body),
                'wsgi.errors': sys.stderr,
                'wsgi.multithread': True,
                'wsgi.multiprocess': False,
                'wsgi.run_once': False,
                'CONTENT_TYPE': self.headers.get('Content-Type', ''),
                'CONTENT_LENGTH': str(len(body)),
                'REMOTE_ADDR': self.client_address[0],
            }
            for key, val in self.headers.items():
                k = key.upper().replace('-', '_')
                if k not in ('CONTENT_TYPE', 'CONTENT_LENGTH'):
                    environ['HTTP_' + k] = val
            status_headers: list = []

            def start_response(status, headers, exc_info=None):  # noqa: ARG001
                status_headers[:] = [status, headers]
                return lambda _data: None

            try:
                chunks = _auth_wsgi(environ, start_response)
                payload = b''.join(chunks)
            except Exception as exc:  # noqa: BLE001
                msg = json.dumps({
                    'ok': False,
                    'error': 'auth_error',
                    'detail': str(exc)[:200],
                }).encode('utf-8')
                self._send(500, msg, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                })
                return
            status_line = str(status_headers[0] if status_headers else '500 Error')
            try:
                code = int(status_line.split(' ', 1)[0])
            except ValueError:
                code = 500
            out_headers = {
                'Access-Control-Allow-Origin': '*',
                'Cache-Control': 'no-store',
                'Connection': 'close',
            }
            for hk, hv in (status_headers[1] if len(status_headers) > 1 else []):
                low = str(hk).lower()
                if low in ('content-length', 'connection', 'transfer-encoding'):
                    continue
                out_headers[str(hk)] = str(hv)
            self._send(code, payload, out_headers)

        def do_GET(self):  # noqa: N802
            path = (self.path or '/').split('?', 1)[0]
            if path.startswith('/auth'):
                self._serve_auth()
                return
            if path in ('/live.jpg', '/live.jpgg'):
                try:
                    self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception:
                    pass
                data, kind, age_ms = _latest_view_jpeg()
                self._send(200, data, {
                    'Content-Type': 'image/jpeg',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Private-Network': 'true',
                    'Access-Control-Expose-Headers': 'X-Egg-Frame, X-Frame-Age-Ms',
                    'Cache-Control': 'no-store, no-cache, no-transform, must-revalidate, max-age=0',
                    'X-Egg-Frame': kind,
                    'X-Frame-Age-Ms': str(age_ms),
                })
                return
            if path == '/train-live.jpg':
                data, kind, age_ms = _train_view_jpeg()
                self._send(200, data, {
                    'Content-Type': 'image/jpeg',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Private-Network': 'true',
                    'Access-Control-Expose-Headers': 'X-Egg-Frame, X-Frame-Age-Ms',
                    'Cache-Control': 'no-store, no-cache, no-transform, must-revalidate, max-age=0',
                    'X-Egg-Frame': kind,
                    'X-Frame-Age-Ms': str(age_ms),
                })
                return
            if path in ('/live.mjpeg', '/stream'):
                # Push MJPEG on the front door — TCP_NODELAY eliminates Windows Nagle lag.
                try:
                    try:
                        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    except Exception:
                        pass
                    self.send_response(200)
                    self.send_header(
                        'Content-Type',
                        'multipart/x-mixed-replace; boundary=egglive',
                    )
                    self.send_header('Cache-Control', 'no-store, no-cache, no-transform, max-age=0')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.send_header('Access-Control-Allow-Private-Network', 'true')
                    self.send_header('Connection', 'keep-alive')
                    self.send_header('X-Accel-Buffering', 'no')
                    self.end_headers()
                    # Track seq + tick separately (old code mixed them → busy-loop
                    # that wedged the front door and collapsed Live Camera).
                    seen_seq = -1
                    seen_tick = -1
                    last_send = 0.0
                    is_lan = self._direct_lan()
                    if is_lan:
                        min_gap = max(
                            0.025,
                            min(0.20, float(os.environ.get('LIVE_MJPEG_MIN_GAP_SEC', '0.033'))),
                        )
                    else:
                        # Low-lag remote tunnel stream: up to ~20 FPS @ 512px Q72
                        # (adaptive backpressure widens gap smoothly if uplink dips).
                        min_gap = max(
                            0.045,
                            min(0.35, float(os.environ.get('LIVE_MJPEG_TUNNEL_GAP_SEC', '0.050'))),
                        )
                    dyn_gap = min_gap
                    while True:
                        with _frame_cond:
                            if (
                                int(_raw_seq) == seen_seq
                                and int(_stream_tick) == seen_tick
                            ):
                                _frame_cond.wait(timeout=0.020)
                            seq = int(_raw_seq)
                            tick = int(_stream_tick)
                            raw = _last_raw
                            raw_at = _last_raw_at
                        if seq == seen_seq and tick == seen_tick:
                            continue
                        now = time.monotonic()
                        if last_send and (now - last_send) < dyn_gap:
                            continue
                        data, out_seq = _pick_live_stream_jpeg(raw, seq, raw_at)
                        if not data or data[:2] != b'\xff\xd8':
                            seen_seq = seq
                            seen_tick = tick
                            continue
                        # Compact frames for remote Cloudflare tunnel (<=18KB, max 480px Q70)
                        # so HTTP/2 tunnel buffers never queue up multi-second delay.
                        if not is_lan and len(data) > 18000:
                            try:
                                fr_t = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                                if fr_t is not None and fr_t.size > 0:
                                    th, tw = fr_t.shape[:2]
                                    max_w = int(os.environ.get('LIVE_TUNNEL_MAX_W', '480'))
                                    if tw > max_w:
                                        fr_t = cv2.resize(
                                            fr_t,
                                            (max_w, max(1, int(round(th * float(max_w) / tw)))),
                                            interpolation=cv2.INTER_AREA,
                                        )
                                    tun_q = max(55, min(85, int(os.environ.get('LIVE_TUNNEL_JPEG_Q', '70'))))
                                    ok_t, buf_t = cv2.imencode(
                                        '.jpg',
                                        fr_t,
                                        [int(cv2.IMWRITE_JPEG_QUALITY), tun_q],
                                    )
                                    if ok_t:
                                        data = buf_t.tobytes()
                            except Exception:
                                pass
                        seen_seq = max(seq, int(out_seq))
                        seen_tick = tick
                        last_send = now
                        part = (
                            b'--egglive\r\n'
                            b'Content-Type: image/jpeg\r\n'
                            b'Content-Length: ' + str(len(data)).encode('ascii') + b'\r\n'
                            b'\r\n' + data + b'\r\n'
                        )
                        t_wr = time.monotonic()
                        self.wfile.write(part)
                        self.wfile.flush()
                        if not is_lan:
                            wr_dt = time.monotonic() - t_wr
                            # Adaptive backpressure: if TCP socket stalls on a slow uplink,
                            # smoothly widen frame gap so latency stays near zero; recover fast when clear.
                            if wr_dt > 0.08:
                                dyn_gap = min(0.50, max(min_gap, wr_dt * 1.4))
                            else:
                                dyn_gap = max(min_gap, dyn_gap * 0.85)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                return
            if path == '/health':
                body = _front_health_bytes()
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Private-Network': 'true',
                    'Cache-Control': 'no-store',
                })
                return
            # Public Android APK + version manifest (OTA updates).
            if path in ('/downloads', '/downloads/'):
                version_path = _RELEASES_DIR / 'version.json'
                ver = 'latest'
                if version_path.is_file():
                    try:
                        ver = str(
                            json.loads(version_path.read_text(encoding='utf-8'))
                            .get('versionName')
                            or 'latest',
                        )
                    except Exception:
                        ver = 'latest'
                html = (
                    '<!doctype html><html><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>SMARTSORT Android</title></head>'
                    '<body style="font-family:sans-serif;background:#1A120C;color:#F7F3EA;'
                    'padding:2rem;max-width:420px;margin:auto">'
                    '<h1 style="color:#E8B84A">SMARTSORT</h1>'
                    f'<p>Android app version <b>{ver}</b></p>'
                    '<p><a style="color:#E8B84A;font-size:1.2rem" '
                    'href="/downloads/smartsort.apk">Download APK</a></p>'
                    '<p style="color:#C8BBA8;font-size:0.9rem">Installed apps auto-check '
                    'for updates when you open SMARTSORT.</p>'
                    '</body></html>'
                ).encode('utf-8')
                self._send(200, html, {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                })
                return
            if path == '/downloads/version.json':
                version_path = _RELEASES_DIR / 'version.json'
                if not version_path.is_file():
                    self._send(404, b'{"error":"no_release"}', {
                        'Content-Type': 'application/json',
                        'Access-Control-Allow-Origin': '*',
                        'Cache-Control': 'no-store',
                    })
                    return
                body = version_path.read_bytes()
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                })
                return
            if path == '/downloads/smartsort.apk':
                apk_path = _RELEASES_DIR / 'smartsort.apk'
                if not apk_path.is_file():
                    self._send(404, b'{"error":"apk_missing"}', {
                        'Content-Type': 'application/json',
                        'Access-Control-Allow-Origin': '*',
                    })
                    return
                try:
                    self._send_file(200, apk_path, {
                        'Content-Type': 'application/vnd.android.package-archive',
                        'Content-Disposition': 'attachment; filename="smartsort.apk"',
                        'Access-Control-Allow-Origin': '*',
                        'Cache-Control': 'no-cache',
                    })
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                return
            if path in ('/watch', '/live', '/camera'):
                body = _WATCH_PAGE_HTML.encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/snapshots', '/egg-evidence'):
                body = _EVIDENCE_PAGE_HTML.encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/train-snap', '/capture'):
                body = _TRAIN_SNAP_PAGE_HTML.encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path == '/api/stream-snaps':
                try:
                    qs = {}
                    if '?' in (self.path or ''):
                        from urllib.parse import parse_qs
                        qs = parse_qs((self.path or '').split('?', 1)[1])
                    limit = int((qs.get('limit') or ['60'])[0])
                except Exception:
                    limit = 60
                try:
                    body = json.dumps(
                        _list_stream_snaps(limit), separators=(',', ':'),
                    ).encode('utf-8')
                    code = 200
                except Exception:
                    body = b'{"ok":false}'
                    code = 500
                self._send(code, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path == '/api/stream-snap':
                label = 'crack'
                force = False
                try:
                    if '?' in (self.path or ''):
                        from urllib.parse import parse_qs
                        qs = parse_qs((self.path or '').split('?', 1)[1])
                        label = (qs.get('label') or qs.get('class') or ['crack'])[0]
                        force = str((qs.get('force') or ['0'])[0]).lower() in (
                            '1', 'true', 'yes',
                        )
                except Exception:
                    label = 'crack'
                    force = False
                meta = _save_stream_snap(label, force=force)
                body = json.dumps(meta, separators=(',', ':')).encode('utf-8')
                code = 200 if meta.get('ok') else (409 if meta.get('duplicate') else 503)
                self._send(code, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path.startswith('/stream-snap/'):
                parts = path.strip('/').split('/')
                # stream-snap / <label> / <name>
                if len(parts) >= 3:
                    snap_path = _safe_stream_snap_path(parts[1], parts[2])
                    if snap_path is not None:
                        try:
                            data = snap_path.read_bytes()
                        except OSError:
                            data = b''
                        if data:
                            self._send(200, data, {
                                'Content-Type': 'image/jpeg',
                                'Access-Control-Allow-Origin': '*',
                                'Cache-Control': 'public, max-age=120',
                                'Connection': 'close',
                            })
                            return
                self._send(404, b'not found', {
                    'Content-Type': 'text/plain',
                    'Connection': 'close',
                })
                return
            if path == '/live-status':
                try:
                    body = json.dumps(
                        _live_status_dict(), separators=(',', ':'),
                    ).encode('utf-8')
                except Exception as exc:
                    body = json.dumps({
                        'ok': False, 'error': str(exc)[:120],
                    }).encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/api/gate-cue', '/gate-cue'):
                # Never wait on busy uvicorn — GATE dies when TF holds the GIL.
                # Still require the station token so the public tunnel cannot read cues.
                if not self._device_or_session():
                    self._send(401, b'{"error":"unauthorized"}', {
                        'Content-Type': 'application/json',
                        'Cache-Control': 'no-store',
                        'Connection': 'close',
                    })
                    return
                try:
                    body = json.dumps(
                        _gate_cue_dict(), separators=(',', ':'),
                    ).encode('utf-8')
                except Exception:
                    body = b'{"ok":false}'
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/api/gate-flags', '/gate-flags'):
                if not self._device_or_session():
                    self._send(401, b'unauthorized', {
                        'Content-Type': 'text/plain',
                        'Cache-Control': 'no-store',
                        'Connection': 'close',
                    })
                    return
                try:
                    d = _gate_cue_dict()
                    body = (
                        'C%dR%dE%dW%dD%dN%d\n' % (
                            1 if d.get('cleanEgg') else 0,
                            1 if d.get('rejectEgg') else 0,
                            1 if d.get('eggSeen') else 0,
                            1 if d.get('weighArm') else 0,
                            1 if d.get('dirtyEgg') else 0,
                            int(d.get('gateSeq') or 0),
                        )
                    ).encode('ascii')
                except Exception:
                    body = b'C0R0E0W0D0\n'
                self._send(200, body, {
                    'Content-Type': 'text/plain; charset=ascii',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/api/gate-force', '/gate-force'):
                # This PC can test servos. The public tunnel cannot.
                if not self._device_or_session() and not self._direct_lan():
                    self._send(401, b'{"error":"unauthorized"}', {
                        'Content-Type': 'application/json',
                        'Cache-Control': 'no-store',
                        'Connection': 'close',
                    })
                    return
                try:
                    from urllib.parse import parse_qs, urlparse
                    qs = parse_qs(urlparse(self.path or '').query)
                    side = (qs.get('side') or ['clean'])[0]
                    try:
                        sec = float((qs.get('sec') or ['20'])[0])
                    except ValueError:
                        sec = 20.0
                    body = json.dumps(_force_gate_cue(side, sec)).encode('utf-8')
                except Exception as exc:
                    body = json.dumps({
                        'ok': False, 'error': str(exc)[:120],
                    }).encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/api/ping', '/ping'):
                body = json.dumps({'ok': True, 't': time.time()}).encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                })
                return
            if path == '/metrics':
                try:
                    body = json.dumps(_public_metrics()).encode('utf-8')
                except Exception as exc:
                    body = json.dumps({'ok': False, 'error': str(exc)[:120]}).encode(
                        'utf-8',
                    )
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
                    'Connection': 'close',
                })
                return
            if path == '/records':
                try:
                    body = json.dumps(list(reversed(detection_records))).encode('utf-8')
                except Exception:
                    body = b'[]'
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
                    'Connection': 'close',
                })
                return
            if path == '/debug':
                try:
                    body = json.dumps({
                        'metrics': metrics,
                        'debug': debug_info,
                    }).encode('utf-8')
                except Exception:
                    body = b'{"ok":false}'
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/docs', '/redoc', '/openapi.json'):
                body = json.dumps({
                    'ok': True,
                    'service': 'egg-farm-origin',
                    'engine': 'cloudflare-tunnel-origin',
                    'publicUi': 'https://egg-farm.eggsorting.site',
                    'publicApi': 'https://egg-farm.eggsorting.site',
                    'hint': 'Worker rate-limited — use named tunnel UI',
                }).encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                })
                return
            if path in ('/api/status', '/status'):
                if not self._device_or_session():
                    self._send_json(401, {'error': 'Authentication required', 'code': 'unauthorized'})
                    return
                try:
                    cue = _gate_cue_dict()
                    live = _live_status_dict()
                    payload = {
                        'ok': True,
                        'connected': live.get('connected'),
                        'hardwareOnline': live.get('hardwareOnline'),
                        'status': live.get('label') or metrics.get('status'),
                        'lastLabel': live.get('label'),
                        'lastConfidence': live.get('confidence', 0),
                        'goodEggs': int(metrics.get('goodEggs') or 0),
                        'crackedEggs': int(metrics.get('crackedEggs') or 0),
                        'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
                        'lastWeightGrams': metrics.get('lastWeightGrams', 0),
                        'lastSizeClass': metrics.get('lastSizeClass', 'N/A'),
                        'scanning': bool(live.get('scanning') or cue.get('scanning')),
                        'eggSeen': bool(live.get('eggSeen') or cue.get('eggSeen') or _egg_in_view),
                        'cameraConnected': live.get('cameraConnected'),
                        'frameAgeMs': live.get('frameAgeMs', 9999),
                        'cleanEgg': bool(cue.get('cleanEgg')),
                        'rejectEgg': bool(cue.get('rejectEgg')),
                        'dirtyEgg': bool(cue.get('dirtyEgg')),
                        'weighArm': bool(cue.get('weighArm')),
                        'gateSeq': int(cue.get('gateSeq') or 0),
                    }
                except Exception as exc:
                    payload = {'ok': False, 'error': str(exc)[:120]}
                self._send_json(200, payload)
                return
            if path == '/api/inspect':
                if not self._device_or_session():
                    self._send_json(401, {'error': 'Device or session auth required for inspect', 'code': 'unauthorized'})
                    return
                try:
                    payload = _api_inspect('GET')
                except Exception:
                    payload = {'ok': True, 'ready': False, 'reject': False, 'label': '', 'eggSeen': False}
                self._send_json(200, payload)
                return
            if path == '/api/detection-snapshots':
                try:
                    self._send_json(200, detection_snapshots_list())
                except Exception as exc:
                    self._send_json(500, {'ok': False, 'error': str(exc)[:120]})
                return
            if path == '/latest-evidence.jpg':
                ev_path = SNAPSHOT_DIR / 'latest.jpg'
                if not ev_path.is_file():
                    self._send_json(404, {'ok': False, 'error': 'No evidence snapshot yet'})
                    return
                self._send(200, ev_path.read_bytes(), {
                    'Content-Type': 'image/jpeg',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path.startswith('/evidence/'):
                ev_name = path[len('/evidence/'):]
                ev_path = _safe_evidence_path(ev_name)
                if ev_path is None:
                    self._send_json(404, {'ok': False, 'error': 'Evidence not found'})
                    return
                media = 'application/json' if ev_path.suffix.lower() == '.json' else 'image/jpeg'
                self._send(200, ev_path.read_bytes(), {
                    'Content-Type': media,
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'public, max-age=120',
                    'Content-Disposition': f'inline; filename="{ev_path.name}"',
                    'Connection': 'close',
                })
                return
            if path in ('/antibanding', '/api/cam/antibanding'):
                qs = parse_qs(urlparse(self.path or '').query)
                v = (qs.get('v') or ['60'])[0]
                for u in _cam_aec_urls():
                    base = u.rsplit('/', 1)[0]
                    try:
                        r = requests.get(f'{base}/antibanding?v={v}', timeout=2.5)
                        if r.status_code == 200:
                            self._send(200, r.content, {
                                'Content-Type': r.headers.get('content-type', 'application/json'),
                                'Access-Control-Allow-Origin': '*',
                                'Cache-Control': 'no-store',
                            })
                            return
                    except Exception:
                        pass
                self._send_json(200, {'antibanding': v, 'status': 'queued'})
                return
            if path in ('/sensor', '/api/cam/sensor'):
                for u in _cam_aec_urls():
                    base = u.rsplit('/', 1)[0]
                    try:
                        r = requests.get(f'{base}/sensor', timeout=2.5)
                        if r.status_code == 200:
                            try:
                                d = r.json()
                                if isinstance(d, dict) and d.get('pid'):
                                    _cam_sensor_info.update({
                                        'pid': str(d.get('pid')),
                                        'name': str(d.get('pidName') or d.get('name') or 'unknown'),
                                        'mode': str(d.get('mode') or ''),
                                        'profile': str(d.get('profile') or ''),
                                        'frame': str(d.get('actualFrame') or d.get('frame') or ''),
                                        'hwQ': d.get('hwQ'),
                                        'hwJpeg': d.get('hwJpeg'),
                                        'encFps': d.get('encFps'),
                                        'gainCeilingX': d.get('gainCeilingX'),
                                    })
                            except Exception:
                                pass
                            self._send(200, r.content, {
                                'Content-Type': 'application/json',
                                'Access-Control-Allow-Origin': '*',
                                'Cache-Control': 'no-store',
                            })
                            return
                    except Exception:
                        pass
                self._send_json(200, _cam_sensor_info or {'status': 'standby', 'antibanding': 'off'})
                return
            if path in ('/res', '/api/cam/res'):
                qs = parse_qs(urlparse(self.path or '').query)
                v = (qs.get('v') or [''])[0]
                qstr = f'?v={v}' if v else ''
                for u in _cam_aec_urls():
                    base = u.rsplit('/', 1)[0]
                    try:
                        r = requests.get(f'{base}/res{qstr}', timeout=10.0)
                        if r.status_code == 200:
                            self._send(200, r.content, {
                                'Content-Type': 'application/json',
                                'Access-Control-Allow-Origin': '*',
                                'Cache-Control': 'no-store',
                            })
                            return
                    except Exception:
                        pass
                self._send_json(503, {'ok': False, 'error': 'camera unreachable'})
                return
            if path in ('/tune', '/api/cam/tune'):
                raw_q = urlparse(self.path or '').query
                qstr = f'?{raw_q}' if raw_q else ''
                for u in _cam_aec_urls():
                    base = u.rsplit('/', 1)[0]
                    try:
                        r = requests.get(f'{base}/tune{qstr}', timeout=4.0)
                        if r.status_code == 200:
                            self._send(200, r.content, {
                                'Content-Type': 'application/json',
                                'Access-Control-Allow-Origin': '*',
                                'Cache-Control': 'no-store',
                            })
                            return
                    except Exception:
                        pass
                self._send_json(503, {'ok': False, 'error': 'camera unreachable'})
                return
            if path in ('/aec', '/api/cam/aec'):
                qs = parse_qs(urlparse(self.path or '').query)
                v = (qs.get('v') or ['auto'])[0]
                anti = (qs.get('anti') or [None])[0]
                query = f'v={v}' + (f'&anti={anti}' if anti else '')
                for u in _cam_aec_urls():
                    base = u.rsplit('/', 1)[0]
                    try:
                        r = requests.get(f'{base}/aec?{query}', timeout=2.5)
                        if r.status_code == 200:
                            self._send(200, r.content, {
                                'Content-Type': 'text/plain',
                                'Access-Control-Allow-Origin': '*',
                            })
                            return
                    except Exception:
                        pass
                self._send(200, f'aec={v}'.encode('utf-8'), {
                    'Content-Type': 'text/plain',
                    'Access-Control-Allow-Origin': '*',
                })
                return
            if path == '/farm/snapshot':
                user = get_user_from_authorization(self.headers.get('Authorization'))
                if user is None:
                    self._send_json(401, {'error': 'Sign in again.', 'code': 'unauthorized'})
                    return
                shared = get_shared_farm_snapshot(int(user['id']))
                if shared is None:
                    self._send_json(404, {'snapshot': None})
                    return
                self._send_json(200, {'snapshot': shared})
                return
            # Host Flutter web on the tunnel so Live works when workers.dev is 1027.
            if self._try_serve_web_ui(path):
                return
            if path in ('/', ''):
                self._send_json(200, {'ok': True, 'service': 'egg-farm-origin'})
                return
            self._send_json(404, {'ok': False, 'error': 'not_found', 'path': path})

        def _try_serve_web_ui(self, path: str) -> bool:
            root = _WEB_ROOT
            if not root.is_dir():
                return False
            rel = (path or '/').split('?', 1)[0]
            if rel in ('/', ''):
                target = root / 'index.html'
            else:
                cleaned = rel.lstrip('/').replace('\\', '/')
                if not cleaned or '..' in cleaned.split('/'):
                    return False
                # Only serve real static assets — never steal API paths.
                first = cleaned.split('/', 1)[0]
                if first in {
                    'api', 'auth', 'health', 'metrics', 'records', 'frame',
                    'weight', 'status', 'debug', 'reset', 'ping', 'farm',
                    'live.jpg', 'live.mjpeg', 'live.jpgg', 'stream', 'watch',
                    'live', 'camera', 'gate-cue', 'gate-flags', 'gate-force',
                    'snapshots', 'egg-evidence', 'evidence', 'live-status',
                    'train-snap', 'capture', 'stream-snap', 'train-live.jpg',
                }:
                    return False
                target = root / cleaned
                if target.is_dir():
                    target = target / 'index.html'
                if not target.is_file():
                    return False
                try:
                    target.resolve().relative_to(root.resolve())
                except ValueError:
                    return False
            try:
                data = target.read_bytes()
            except OSError:
                return False
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                if target.suffix == '.js':
                    ctype = 'application/javascript'
                elif target.suffix == '.wasm':
                    ctype = 'application/wasm'
                elif target.suffix == '.json':
                    ctype = 'application/json'
                else:
                    ctype = 'application/octet-stream'
            # UI updates must not stick behind Cloudflare / browser cache.
            cache = (
                'no-store, no-cache, must-revalidate, max-age=0'
                if target.name in (
                    'index.html', 'flutter_bootstrap.js',
                    'flutter_service_worker.js', 'main.dart.js',
                    'version.json', 'flutter.js',
                ) or target.suffix in ('.js', '.json', '.html')
                else 'public, max-age=3600'
            )
            self._send(200, data, {
                'Content-Type': ctype,
                'Access-Control-Allow-Origin': '*',
                'Cache-Control': cache,
                'Connection': 'close',
            })
            return True

        def do_POST(self):  # noqa: N802
            path = (self.path or '/').split('?', 1)[0]
            if path.startswith('/auth'):
                self._serve_auth()
                return
            if path == '/api/stream-snap':
                # Drain body if any, then snap exact /live.jpg bytes for training.
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = 0
                length = max(0, min(length, 4096))
                if length:
                    try:
                        self.rfile.read(length)
                    except Exception:
                        pass
                label = 'crack'
                force = False
                try:
                    if '?' in (self.path or ''):
                        from urllib.parse import parse_qs
                        qs = parse_qs((self.path or '').split('?', 1)[1])
                        label = (qs.get('label') or qs.get('class') or ['crack'])[0]
                        force = str((qs.get('force') or ['0'])[0]).lower() in (
                            '1', 'true', 'yes',
                        )
                except Exception:
                    label = 'crack'
                    force = False
                meta = _save_stream_snap(label, force=force)
                body = json.dumps(meta, separators=(',', ':')).encode('utf-8')
                code = 200 if meta.get('ok') else (409 if meta.get('duplicate') else 503)
                self._send(code, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path in ('/api/frame', '/frame'):
                try:
                    self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception:
                    pass
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = 0
                # Cap read so a stuck CAM cannot pin a worker thread forever.
                length = max(0, min(length, 512_000))
                body = self.rfile.read(length) if length else b''
                if len(body) < 200 or body[:2] != b'\xff\xd8':
                    self._send(400, b'bad', {'Content-Type': 'text/plain'})
                    return
                # ACK first so ESP TLS stays fast; latest-wins store (no lag pile-up).
                self._send(200, b'ok', {
                    'Content-Type': 'text/plain',
                    'Connection': 'keep-alive',
                    'Keep-Alive': 'timeout=60, max=10000',
                })
                _queue_front_jpeg(body)
                return
            if path in ('/api/status', '/status'):
                # DevKit GATE cues must not wait on GIL-stuck uvicorn :8001.
                # GET (or empty body) is a poll — never fake a CAM heartbeat
                # (that path called _public_metrics and hung the UI/DevKit).
                method = (self.command or 'GET').upper()
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = 0
                length = max(0, min(length, 64_000))
                raw = self.rfile.read(length) if length else b''
                try:
                    parsed = json.loads(raw.decode('utf-8', errors='ignore') or '{}')
                except Exception:
                    parsed = {}
                if not isinstance(parsed, dict):
                    parsed = {}
                try:
                    if method == 'GET' or not parsed:
                        cue = _gate_cue_dict()
                        live = _live_status_dict()
                        payload = {
                            'ok': True,
                            'connected': live.get('connected'),
                            'hardwareOnline': live.get('hardwareOnline'),
                            'status': live.get('label') or metrics.get('status'),
                            'lastLabel': live.get('label'),
                            'lastConfidence': live.get('confidence', 0),
                            'scanning': bool(live.get('scanning') or cue.get('scanning')),
                            'eggSeen': bool(
                                live.get('eggSeen')
                                or cue.get('eggSeen')
                                or _egg_in_view
                            ),
                            'cameraConnected': live.get('cameraConnected'),
                            'frameAgeMs': live.get('frameAgeMs', 9999),
                            'cleanEgg': bool(cue.get('cleanEgg')),
                            'rejectEgg': bool(cue.get('rejectEgg')),
                            'dirtyEgg': bool(cue.get('dirtyEgg')),
                            'weighArm': bool(cue.get('weighArm')),
                            'awaitingWeight': bool(cue.get('awaitingWeight')),
                            'cameraResult': str(cue.get('cameraResult') or 'Pending'),
                            'gateSeq': int(cue.get('gateSeq') or 0),
                        }
                    else:
                        payload = _hardware_status_response(parsed)
                except Exception as exc:
                    payload = {'ok': False, 'error': str(exc)[:120]}
                body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
                self._send(200, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path == '/weight':
                # Device token when configured (same rule as FastAPI farm_gate).
                expected = farm_device_token()
                if expected:
                    got = (
                        self.headers.get('X-Farm-Device-Token')
                        or self.headers.get('X-Device-Token')
                        or ''
                    ).strip()
                    if not got or not hmac.compare_digest(got, expected):
                        body = json.dumps({
                            'error': 'Device token required (X-Farm-Device-Token)',
                            'code': 'device_unauthorized',
                        }).encode('utf-8')
                        self._send(401, body, {
                            'Content-Type': 'application/json',
                            'Access-Control-Allow-Origin': '*',
                        })
                        return
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = 0
                length = max(0, min(length, 64_000))
                raw = self.rfile.read(length) if length else b''
                try:
                    parsed = json.loads(raw.decode('utf-8', errors='ignore') or '{}')
                except Exception:
                    parsed = {}
                try:
                    payload, code = _weight_response(
                        parsed if isinstance(parsed, dict) else {},
                    )
                except Exception as exc:
                    payload, code = {'ok': False, 'error': str(exc)[:120]}, 500
                body = json.dumps(payload).encode('utf-8')
                self._send(code, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            # /reset stays proxied → FastAPI admin session check.
            if path == '/records/restore':
                if get_user_from_authorization(self.headers.get('Authorization')) is None:
                    body = json.dumps({
                        'error': 'Authentication required',
                        'code': 'unauthorized',
                    }).encode('utf-8')
                    self._send(401, body, {
                        'Content-Type': 'application/json',
                        'Cache-Control': 'no-store',
                        'Connection': 'close',
                    })
                    return
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = 0
                length = max(0, min(length, 2_000_000))
                raw = self.rfile.read(length) if length else b''
                try:
                    parsed = json.loads(raw.decode('utf-8', errors='ignore') or '{}')
                except Exception:
                    parsed = {}
                rows = parsed.get('records') if isinstance(parsed, dict) else parsed
                if not isinstance(rows, list):
                    body = json.dumps({
                        'ok': False,
                        'error': 'records list required',
                    }).encode('utf-8')
                    self._send(400, body, {
                        'Content-Type': 'application/json',
                        'Access-Control-Allow-Origin': '*',
                    })
                    return
                try:
                    added = _merge_detection_rows(rows)
                    payload = {
                        'ok': True,
                        'added': added,
                        'total': len(detection_records),
                        'goodEggs': int(metrics.get('goodEggs') or 0),
                        'crackedEggs': int(metrics.get('crackedEggs') or 0),
                        'dirtyEggs': int(metrics.get('dirtyEggs') or 0),
                    }
                    code = 200
                except Exception as exc:
                    payload, code = {'ok': False, 'error': str(exc)[:120]}, 500
                body = json.dumps(payload).encode('utf-8')
                self._send(code, body, {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Cache-Control': 'no-store',
                    'Connection': 'close',
                })
                return
            if path == '/api/inspect':
                if not self._device_or_session():
                    self._send_json(401, {'error': 'Device or session auth required for inspect', 'code': 'unauthorized'})
                    return
                self._read_json_body(64_000)
                try:
                    payload = _api_inspect('POST')
                except Exception:
                    payload = {'ok': True, 'ready': False, 'reject': False, 'label': '', 'eggSeen': False}
                self._send_json(200, payload)
                return
            if path in ('/api/gate-force', '/gate-force'):
                if not self._device_or_session() and not self._direct_lan():
                    self._send_json(401, {'error': 'unauthorized'})
                    return
                self._read_json_body(4096)
                qs = parse_qs(urlparse(self.path or '').query)
                side = (qs.get('side') or ['clean'])[0]
                try:
                    sec = float((qs.get('sec') or ['20'])[0])
                except ValueError:
                    sec = 20.0
                self._send_json(200, _force_gate_cue(side, sec))
                return
            if path == '/api/egg-records':
                if get_user_from_authorization(self.headers.get('Authorization')) is None:
                    self._send_json(401, {'error': 'Authentication required', 'code': 'unauthorized'})
                    return
                parsed = self._read_json_body(256_000)
                payload, code = ingest_body(parsed if isinstance(parsed, dict) else {})
                self._send_json(code, payload)
                return
            if path == '/reset':
                user = get_user_from_authorization(self.headers.get('Authorization'))
                if user is None:
                    self._send_json(401, {'error': 'Authentication required', 'code': 'unauthorized'})
                    return
                role = user.get('role') if isinstance(user, dict) else getattr(user, 'role', None)
                if role != 'admin':
                    self._send_json(403, {'error': 'Admin role required', 'code': 'forbidden'})
                    return
                self._read_json_body(4096)
                self._send_json(200, _reset_metrics_dict())
                return
            self._send_json(404, {'ok': False, 'error': 'not_found', 'path': path})

        def do_PUT(self):  # noqa: N802
            path = (self.path or '/').split('?', 1)[0]
            if path.startswith('/auth'):
                self._serve_auth()
                return
            if path == '/farm/snapshot':
                user = get_user_from_authorization(self.headers.get('Authorization'))
                if user is None:
                    self._send_json(401, {'error': 'Sign in again.', 'code': 'unauthorized'})
                    return
                payload = self._read_json_body(2_000_000)
                if not isinstance(payload, dict):
                    self._send_json(400, {'error': 'Invalid farm snapshot.', 'code': 'invalid_request'})
                    return
                merged = put_shared_farm_snapshot(int(user['id']), payload)
                self._send_json(200, {'ok': True, 'snapshot': merged})
                return
            self._send_json(404, {'ok': False, 'error': 'not_found', 'path': path})

        def do_PATCH(self):  # noqa: N802
            if (self.path or '/').split('?', 1)[0].startswith('/auth'):
                self._serve_auth()
                return
            self._send_json(404, {'ok': False, 'error': 'not_found'})

        def do_DELETE(self):  # noqa: N802
            if (self.path or '/').split('?', 1)[0].startswith('/auth'):
                self._serve_auth()
                return
            self._send_json(404, {'ok': False, 'error': 'not_found'})

    httpd = ThreadingHTTPServer((public_host, public_port), FrontHandler)
    httpd.daemon_threads = True
    print(
        f'[front] Pure Python HTTP server on {public_host}:{public_port} (FastAPI/uvicorn removed)',
        flush=True,
    )
    httpd.serve_forever()


if __name__ == '__main__':
    # Required on Windows so spawn children do not re-enter farm boot.
    mp.freeze_support()

    port = int(os.environ.get('FARM_APP_PORT', '8000'))
    host = os.environ.get('FARM_APP_HOST', '0.0.0.0')
    print('Public UI+API    https://egg-farm.eggsorting.site', flush=True)
    print('Worker (backup)  https://egg-system.paghasianjustine.workers.dev', flush=True)
    print('Storage          Firebase Firestore only', flush=True)
    print(f'Server           {host}:{port} (ThreadingHTTPServer — no FastAPI/uvicorn)', flush=True)

    _classify_boot = os.environ.get('CLASSIFY_ENABLED', '1').strip().lower() not in (
        '0', 'false', 'no',
    )
    if _classify_boot:
        print(
            'Launch TF sidecar in background (API binds now; models catch up)...',
            flush=True,
        )
        start_tf_sidecar(wait=False)

    _probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        _probe.bind(('127.0.0.1', port))
    except OSError:
        print(
            f'[boot] port {port} already in use - another egg backend '
            f'is running. Stop it first (one process only).',
            flush=True,
        )
        raise SystemExit(2)
    finally:
        _probe.close()

    _placeholder_jpeg()
    _on_startup()
    _start_tunnel_front_door(host, port)
