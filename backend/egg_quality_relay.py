"""
Local Egg Quality Detection relay (Option A).

Holds egg_quality_detection.tflite in its own process so start-egg-farm can
keep the model warm while the farm backend talks over HTTP.

Classes (Roboflow-style): clean | crack | dirty

Roboflow Test visualize (one separate class box at a time):
  Clean → purple rect + \"Clean XX%\"
  Dirty → orange/brown rect + \"Dirty XX%\"
  Crack → teal rect + \"Crack XX%\"
  JSON — predictions[]: x,y,width,height,confidence,class,class_id,detection_id
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# Mirror the visible relay console to backend/logs/egg-quality-relay.log.
# This Python uses python311._pth, so the script directory is not on sys.path.
try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from runtime_log import enable_file_log
    enable_file_log('egg-quality-relay')
except Exception:
    pass

import cv2
import numpy as np

_ROOT = Path(__file__).resolve().parent
_PROJECT = _ROOT.parent
MODEL_PATH = Path(
    os.environ.get(
        'EGG_QUALITY_TFLITE',
        str(_PROJECT / 'models' / 'egg_quality_detection.tflite'),
    )
)
LABELS_PATH = Path(
    os.environ.get(
        'EGG_QUALITY_LABELS',
        str(_PROJECT / 'models' / 'egg_quality_detection.labels.txt'),
    )
)
HOST = os.environ.get('EGG_QUALITY_RELAY_HOST', '127.0.0.1')
PORT = int(os.environ.get('EGG_QUALITY_RELAY_PORT', '8090') or 8090)
CONF_MIN = float(os.environ.get('EGG_QUALITY_CONF_MIN', '0.12') or 0.12)
# Crack threshold tuned for SVGA/VGA live feed: catch localized cracks
# (>=32%) without requiring Crack to outscore whole-egg Clean.
CRACK_CONF_MIN = float(os.environ.get('EGG_QUALITY_CRACK_CONF_MIN', '0.32') or 0.32)
# Whole-egg 4-class model: only reject full-frame >=92% bogus boxes.
CRACK_MAX_AREA_FRAC = float(os.environ.get('EGG_QUALITY_CRACK_MAX_AREA', '0.92') or 0.92)
CRACK_OVER_SURFACE = float(os.environ.get('EGG_QUALITY_CRACK_MARGIN', '0.0'))
DIRTY_CONF_MIN = float(os.environ.get('EGG_QUALITY_DIRTY_CONF_MIN', '0.26') or 0.26)
# Dirty beats Clean if Dirty is solid (>=35%) and within this margin of Clean.
DIRTY_VS_CLEAN_TOL = float(os.environ.get('EGG_QUALITY_DIRTY_CLEAN_TOL', '10.0'))
IOU_NMS = float(os.environ.get('EGG_QUALITY_IOU', '0.45') or 0.45)
MAX_DET = int(os.environ.get('EGG_QUALITY_MAX_DET', '5') or 5)
IMGSZ = 640

# Roboflow Test colors from SmartSort visualize (OpenCV BGR).
COLOR_CLEAN = (139, 14, 139)     # purple — Clean XX%
COLOR_DIRTY = (65, 104, 136)     # muted orange/brown — Dirty XX%
COLOR_CRACK = (223, 225, 0)      # teal — Crack XX%
COLOR_DIRTY_CRACK = (176, 206, 232)  # warm sand — Dirty-Crack XX%
COLOR_SCAN = (200, 200, 80)

_lock = threading.Lock()
_interpreter = None
_in_detail = None
_out_detail = None
_labels = ['clean', 'crack', 'dirty', 'dirty-crack']
_ready = False
_load_error = ''
_infer_n = 0
_last_ms = 0.0


def _grading_thresholds() -> dict[str, float]:
    """Grading floors/margins shared with the backend on /health and /classify."""
    return {
        'confMinPct': round(CONF_MIN * 100.0 if CONF_MIN <= 1.0 else CONF_MIN, 2),
        'crackConfMinPct': round(
            CRACK_CONF_MIN * 100.0 if CRACK_CONF_MIN <= 1.0 else CRACK_CONF_MIN, 2,
        ),
        'crackMarginPct': round(CRACK_OVER_SURFACE, 2),
    }


def _load_labels() -> list[str]:
    if LABELS_PATH.is_file():
        lines = [
            ln.strip().lower()
            for ln in LABELS_PATH.read_text(encoding='utf-8').splitlines()
            if ln.strip() and not ln.strip().startswith('#')
        ]
        if lines:
            return lines
    return ['clean', 'crack', 'dirty']


def _ensure_model() -> None:
    global _interpreter, _in_detail, _out_detail, _labels, _ready, _load_error
    with _lock:
        if _ready and _interpreter is not None:
            return
        if not MODEL_PATH.is_file():
            _load_error = f'missing model: {MODEL_PATH}'
            _ready = False
            raise FileNotFoundError(_load_error)
        import tensorflow as tf  # lazy — heavy

        _labels = _load_labels()
        interp = tf.lite.Interpreter(model_path=str(MODEL_PATH), num_threads=4)
        interp.allocate_tensors()
        _interpreter = interp
        _in_detail = interp.get_input_details()[0]
        _out_detail = interp.get_output_details()[0]
        _ready = True
        _load_error = ''
        print(
            f'[relay] loaded {MODEL_PATH.name} in={_in_detail["shape"]} '
            f'out={_out_detail["shape"]} labels={_labels}',
            flush=True,
        )


def _letterbox(bgr: np.ndarray, size: int = IMGSZ):
    h, w = bgr.shape[:2]
    scale = min(size / float(h), size / float(w))
    nh, nw = int(round(h * scale)), int(round(w * scale))
    resized = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    top = (size - nh) // 2
    left = (size - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized
    return canvas, scale, left, top


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-6)
        order = order[1:][iou <= iou_thr]
    return keep


def _crack_line_evidence(bgr: np.ndarray, box) -> bool:
    """True when a borderline crack box shows a dark linear fissure or contrast edge.

    Used only for low-confidence cracks (<40%) so bright/slightly-soft SVGA
    shells do not drop real cracks.
    """
    if bgr is None or getattr(bgr, 'size', 0) == 0 or box is None or len(box) < 4:
        return False
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(float(v))) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return False
    roi = bgr[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    # Gentle edge + local dark-line check (works on brighter SVGA shells too).
    edges = cv2.Canny(blur, 20, 75)
    dark = (blur < max(45, int(np.percentile(blur, 35)))).astype(np.uint8) * 255
    mask = cv2.bitwise_and(edges, dark)
    n_edge = float(np.count_nonzero(mask))
    area = float(mask.shape[0] * mask.shape[1]) + 1e-6
    if n_edge / area < 0.004:
        return False
    ys, xs = np.where(mask > 0)
    if len(xs) < 6:
        return False
    vx = float(np.var(xs.astype(np.float64)))
    vy = float(np.var(ys.astype(np.float64)))
    stretch = max(vx, vy) / (min(vx, vy) + 1e-6)
    return stretch >= 1.6 or n_edge >= 18


def _shell_interior_metrics(bgr: np.ndarray, box) -> dict[str, float] | None:
    """Glare-immune physical shell metrics inside the eroded egg oval.

    Clips bright LED specular hotspots BEFORE computing local background dip so
    an LED reflection on a clean white egg never creates fake dark-dip / Sobel
    edges. Measures connected dark defect blobs (fissures/dents/dirt) directly.
    """
    if bgr is None or getattr(bgr, 'size', 0) == 0 or box is None or len(box) < 4:
        return None
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(float(v))) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    bw, bh_box = x2 - x1, y2 - y1
    if bw < 24 or bh_box < 24:
        return None
    roi = bgr[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thr = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    cnts, _ = cv2.findContours(thr, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    cnt = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(cnt) < 0.20 * bw * bh_box:
        return None
    mask = np.zeros_like(gray)
    cv2.drawContours(mask, [cnt], -1, 255, -1)
    er = max(5, int(min(bw, bh_box) * 0.14))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (er * 2 + 1, er * 2 + 1))
    inner_u8 = cv2.erode(mask, k)
    inner = inner_u8 > 0
    if int(np.count_nonzero(inner)) < 80:
        return None
    # Clip bright LED specular glare above 85th percentile so bright reflections
    # never inflate Gaussian background or black-hat on a clean white shell.
    p85 = float(np.percentile(gray[inner], 85))
    gray_ng = np.minimum(gray.astype(np.float32), p85).astype(np.uint8)
    bg = cv2.GaussianBlur(gray_ng, (0, 0), sigmaX=max(7.0, min(bw, bh_box) * 0.14))
    dip_map = np.maximum(0.0, bg.astype(np.float32) - gray_ng.astype(np.float32))
    dip = dip_map[inner]
    rb = (roi[:, :, 2].astype(np.float32) - roi[:, :, 0].astype(np.float32))[inner]
    rb_med = float(np.median(rb))
    rb_p95 = float(np.percentile(rb - rb_med, 95))
    k_bh = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    bh_map = cv2.morphologyEx(gray_ng, cv2.MORPH_BLACKHAT, k_bh)
    bh_in = bh_map[inner].astype(np.float32)
    # Largest contiguous dark crack/dent/spot cluster inside eroded shell (ignores 1-2px sensor grain).
    dark_bin = ((bh_map >= 12) & inner).astype(np.uint8) * 255
    num_cc, _, stats, _ = cv2.connectedComponentsWithStats(dark_bin, connectivity=8)
    max_dark_blob = 0
    for ci in range(1, num_cc):
        area = int(stats[ci, cv2.CC_STAT_AREA])
        if area > max_dark_blob:
            max_dark_blob = area
    return {
        'dip_area': float(np.mean(dip >= 10.0)) * 100.0,
        'dip_p99': float(np.percentile(dip, 99)),
        'rb_p95': rb_p95,
        'bh_p99': float(np.percentile(bh_in, 99.2)),
        'bh_max': float(np.max(bh_in)),
        'max_dark_blob': float(max_dark_blob),
    }


def _verify_det_with_shell(bgr: np.ndarray, det: dict) -> dict:
    """Cross-check TFLite class against glare-immune shell pixels inside the egg box."""
    m = _shell_interior_metrics(bgr, det.get('box'))
    if not m:
        return det
    lab = str(det.get('label') or '').lower()
    dip_area = m['dip_area']
    dip_p99 = m['dip_p99']
    rb_p95 = m['rb_p95']
    bh_max = m['bh_max']
    max_dark_blob = m['max_dark_blob']

    # 1) Physically smooth, spotless shell (even with bright LED glare!) -> Clean.
    # A real crack/dent or dirt stain has either dip_area >= 1.5%, a dark dip >= 11,
    # or a contiguous dark fissure/spot cluster >= 10 pixels (bh >= 12).
    is_physically_clean = (
        dip_area < 1.5
        and dip_p99 < 11.0
        and max_dark_blob < 10.0
        and bh_max < 20.0
    )
    if is_physically_clean and lab in ('crack', 'dirty', 'dirty-crack'):
        out = dict(det)
        out['label'] = 'clean'
        out['classId'] = _labels.index('clean') if 'clean' in _labels else 0
        out['confidence'] = max(88.0, min(97.0, float(det.get('confidence') or 92.0)))
        out['shellVerified'] = 'clean-override'
        return out

    # 2) Broad brown/dark dirt stains without crack-only profile -> Dirty (not plain Crack).
    if lab == 'crack' and dip_area >= 9.0 and rb_p95 >= 11.0:
        out = dict(det)
        out['label'] = 'dirty'
        out['classId'] = _labels.index('dirty') if 'dirty' in _labels else 2
        out['shellVerified'] = 'dirty-override'
        return out

    # 3) Model says Clean, but shell clearly has heavy dirt stains -> Dirty.
    if lab == 'clean' and dip_area >= 8.0 and dip_p99 >= 18.0 and rb_p95 >= 11.0:
        out = dict(det)
        out['label'] = 'dirty'
        out['classId'] = _labels.index('dirty') if 'dirty' in _labels else 2
        out['confidence'] = max(84.0, min(95.0, float(det.get('confidence') or 86.0)))
        out['shellVerified'] = 'dirty-rescue'
        return out

    # 4) Model says Clean, but shell has an unmistakable contiguous dark crack/dent -> Crack.
    if lab == 'clean' and dip_area >= 0.8 and max_dark_blob >= 16.0 and bh_max >= 26.0 and dip_area < 8.0:
        out = dict(det)
        out['label'] = 'crack'
        out['classId'] = _labels.index('crack') if 'crack' in _labels else 1
        out['confidence'] = max(82.0, min(94.0, float(det.get('confidence') or 84.0)))
        out['shellVerified'] = 'crack-rescue'
        return out

    return det


def _sanitize_crack_det(bgr: np.ndarray, det: dict, src_w: int, src_h: int) -> dict | None:
    """Filter bogus whole-frame Crack detections without hiding real cracks.

    Localized cracks >= 40% trust the trained TFLite model directly.
    Borderline cracks (CRACK_CONF_MIN..40%) require light edge evidence and are
    dropped (not fabricated into fake 'clean' boxes) if they fail.
    """
    lab = str(det.get('label') or '').lower()
    if lab != 'crack':
        return det
    conf01 = float(det.get('confidence') or 0.0)
    if conf01 > 1.0:
        conf01 = conf01 / 100.0
    box = det.get('box') or [0, 0, 0, 0]
    bw = max(0.0, float(box[2]) - float(box[0]))
    bh = max(0.0, float(box[3]) - float(box[1]))
    area_frac = (bw * bh) / max(1.0, float(src_w) * float(src_h))
    # Whole-frame-sized crack (>=50% of image) → drop as whole-egg mislabel.
    if area_frac >= CRACK_MAX_AREA_FRAC:
        return None
    # Tiny speck/glare noise box → drop unless it spans at least a real fissure.
    if max(bw, bh) < 16.0 or (bw * bh) < 180.0:
        return None
    if conf01 < CRACK_CONF_MIN:
        return None
    # Confident localized crack (>=50%): trust the trained model directly.
    if conf01 >= 0.50:
        return det
    # Borderline crack (32%..50%): require dark linear edge evidence; drop if absent.
    if not _crack_line_evidence(bgr, box):
        return None
    return det


def _decode_yolo(out: np.ndarray, scale: float, pad_x: int, pad_y: int, src_w: int, src_h: int):
    """Decode YOLOv8 TFLite [1, 4+nc, N] → list of detections in source pixels."""
    arr = np.squeeze(out)
    if arr.ndim != 2:
        return []
    # Prefer channels-first (7, 8400)
    if arr.shape[0] < arr.shape[1] and arr.shape[0] <= 64:
        pred = arr.T  # (N, 4+nc)
    else:
        pred = arr
    if pred.shape[1] < 5:
        return []
    nc = min(len(_labels), pred.shape[1] - 4)
    boxes_xywh = pred[:, :4]
    cls_scores = pred[:, 4:4 + nc]
    cls_ids = np.argmax(cls_scores, axis=1)
    confs = cls_scores[np.arange(len(cls_ids)), cls_ids]
    # Per-class floor: use CRACK_CONF_MIN directly (no hardcoded 0.45 choke).
    floors = np.full(len(confs), CONF_MIN, dtype=np.float64)
    for i, cid in enumerate(cls_ids):
        name = _labels[int(cid)] if 0 <= int(cid) < len(_labels) else ''
        if name in ('crack', 'dirty-crack'):
            floors[i] = max(CONF_MIN, CRACK_CONF_MIN)
        elif name == 'dirty':
            floors[i] = max(CONF_MIN, DIRTY_CONF_MIN)
    mask = confs >= floors
    if not np.any(mask):
        return []
    boxes_xywh = boxes_xywh[mask]
    confs = confs[mask]
    cls_ids = cls_ids[mask]

    # xywh (center). Some TFLite exports are normalized 0..1; others are
    # letterbox pixels 0..IMGSZ. Detect and scale into letterbox pixels.
    cx, cy, bw, bh = (
        boxes_xywh[:, 0].astype(np.float64),
        boxes_xywh[:, 1].astype(np.float64),
        boxes_xywh[:, 2].astype(np.float64),
        boxes_xywh[:, 3].astype(np.float64),
    )
    sample = np.concatenate([cx[:32], cy[:32], bw[:32], bh[:32]]) if len(cx) else np.array([0.0])
    if float(np.nanmax(np.abs(sample))) <= 2.5:
        cx, cy, bw, bh = cx * IMGSZ, cy * IMGSZ, bw * IMGSZ, bh * IMGSZ

    # letterbox pixels → source image xyxy
    x1 = (cx - bw / 2.0 - pad_x) / max(scale, 1e-6)
    y1 = (cy - bh / 2.0 - pad_y) / max(scale, 1e-6)
    x2 = (cx + bw / 2.0 - pad_x) / max(scale, 1e-6)
    y2 = (cy + bh / 2.0 - pad_y) / max(scale, 1e-6)
    boxes = np.stack([
        np.clip(x1, 0, src_w - 1),
        np.clip(y1, 0, src_h - 1),
        np.clip(x2, 0, src_w - 1),
        np.clip(y2, 0, src_h - 1),
    ], axis=1)
    # Drop degenerate boxes (failed decode).
    keep_area = (boxes[:, 2] - boxes[:, 0]) >= 6.0
    keep_area &= (boxes[:, 3] - boxes[:, 1]) >= 6.0
    if not np.any(keep_area):
        return []
    boxes = boxes[keep_area]
    confs = confs[keep_area]
    cls_ids = cls_ids[keep_area]

    keep = _nms(boxes, confs, IOU_NMS)[:MAX_DET]
    dets = []
    for i in keep:
        cid = int(cls_ids[i])
        name = _labels[cid] if 0 <= cid < len(_labels) else f'cls{cid}'
        dets.append({
            'label': name,
            'classId': cid,
            'confidence': float(confs[i]) * 100.0,
            'box': [float(boxes[i, 0]), float(boxes[i, 1]), float(boxes[i, 2]), float(boxes[i, 3])],
        })
    return dets


def _egg_polygon(bgr: np.ndarray, box) -> list[list[int]]:
    """Tight egg outline inside detection box (Roboflow-style envelope)."""
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    pad = int(max(4, 0.04 * max(x2 - x1, y2 - y1)))
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(w, x2 + pad), min(h, y2 + pad)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    roi = bgr[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    # White egg on dark belt — adaptive threshold + largest blob.
    thr = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    if float(np.mean(gray)) < 70:
        thr = cv2.bitwise_not(thr)
    thr = cv2.morphologyEx(thr, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)
    cnts, _ = cv2.findContours(thr, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 40:
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    eps = 0.012 * cv2.arcLength(c, True)
    approx = cv2.approxPolyDP(c, max(1.5, eps), True)
    poly = []
    for p in approx.reshape(-1, 2):
        poly.append([int(p[0] + x1), int(p[1] + y1)])
    if len(poly) < 3:
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    return poly


def _box_polygon(box, pad_frac: float = 0.0) -> list[list[int]]:
    """Detection box as a 4-point poly (model's actual crack location)."""
    x1, y1, x2, y2 = [float(v) for v in box]
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    px, py = bw * pad_frac, bh * pad_frac
    x1, y1, x2, y2 = x1 + px, y1 + py, x2 - px, y2 - py
    return [
        [int(round(x1)), int(round(y1))],
        [int(round(x2)), int(round(y1))],
        [int(round(x2)), int(round(y2))],
        [int(round(x1)), int(round(y2))],
    ]


def _crack_spot_polygon(bgr: np.ndarray, egg_poly: list[list[int]], box) -> list[list[int]]:
    """Localized crack region at the model's crack box — not a fake center shape.

    Prefers dark/edge pixels *inside the crack detection box*. If CV finds
    nothing usable, returns the crack box itself (still the real detect place).
    """
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return _box_polygon(box)

    # Optional egg mask — keep crack search on shell, not the belt.
    egg_mask = None
    if egg_poly and len(egg_poly) >= 3:
        egg_mask = np.zeros((h, w), dtype=np.uint8)
        cv2.fillPoly(egg_mask, [np.array(egg_poly, dtype=np.int32)], 255)
        egg_mask = cv2.erode(egg_mask, np.ones((3, 3), np.uint8), iterations=1)

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    roi_gray = gray[y1:y2, x1:x2]
    if egg_mask is not None:
        roi_mask = egg_mask[y1:y2, x1:x2]
    else:
        roi_mask = np.ones(roi_gray.shape, dtype=np.uint8) * 255
    if int(np.count_nonzero(roi_mask)) < 8:
        return _box_polygon(box)

    blur = cv2.GaussianBlur(roi_gray, (3, 3), 0)
    edges = cv2.Canny(blur, 30, 100)
    edges = cv2.bitwise_and(edges, edges, mask=roi_mask)
    blackhat = cv2.morphologyEx(
        blur,
        cv2.MORPH_BLACKHAT,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
    )
    # Relative dark vs local shell — better than global Otsu on tiny ROIs.
    thr_v = max(8.0, float(np.percentile(blackhat[roi_mask > 0], 75)))
    dark = np.zeros_like(blur)
    dark[blackhat >= thr_v] = 255
    dark = cv2.bitwise_and(dark, dark, mask=roi_mask)
    comb = cv2.bitwise_or(edges, dark)
    comb = cv2.morphologyEx(comb, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), 1)
    cnts, _ = cv2.findContours(comb, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    box_area = float(max(1, (x2 - x1) * (y2 - y1)))
    best = None
    best_score = 0.0
    for c in cnts:
        area = float(cv2.contourArea(c))
        if area < 4 or area > box_area * 0.95:
            continue
        peri = float(cv2.arcLength(c, True))
        if peri < 8:
            continue
        rw, rh = cv2.minAreaRect(c)[1]
        long_s, short_s = max(rw, rh), max(1.0, min(rw, rh))
        elong = long_s / short_s
        score = area * (1.0 + min(4.0, elong))
        if score > best_score:
            best_score = score
            best = c
    if best is not None:
        eps = 0.015 * cv2.arcLength(best, True)
        approx = cv2.approxPolyDP(best, max(1.0, eps), True)
        poly = []
        for p in approx.reshape(-1, 2):
            poly.append([int(p[0] + x1), int(p[1] + y1)])
        if len(poly) >= 2:
            return poly

    # Model box = actual detected crack place (train-style localized region).
    return _box_polygon(box, pad_frac=0.05)


def classify_bgr(bgr: np.ndarray) -> dict[str, Any]:
    global _infer_n, _last_ms
    _ensure_model()
    assert _interpreter is not None and _in_detail is not None and _out_detail is not None
    h, w = bgr.shape[:2]
    # Gentle edge-preserving denoise: removes GC2145/JPEG sensor grain on flat shell
    # while keeping hairline cracks and dirt edges sharp.
    denoised = cv2.bilateralFilter(bgr, 5, 22, 22)
    letter, scale, pad_x, pad_y = _letterbox(denoised, IMGSZ)
    in_shape = tuple(int(x) for x in _in_detail['shape'])
    in_dtype = _in_detail['dtype']
    rgb_u8 = cv2.cvtColor(letter, cv2.COLOR_BGR2RGB)
    if in_dtype == np.uint8:
        img_in = rgb_u8
    else:
        img_in = rgb_u8.astype(np.float32) / 255.0
    # Match model layout: NCHW [1,3,H,W] vs NHWC [1,H,W,3]
    if len(in_shape) == 4 and in_shape[1] == 3 and in_shape[3] != 3:
        tensor_in = np.transpose(img_in, (2, 0, 1))[None, ...]
    else:
        tensor_in = img_in[None, ...]
    tensor_in = np.ascontiguousarray(tensor_in, dtype=in_dtype)
    t0 = time.perf_counter()
    with _lock:
        _interpreter.set_tensor(_in_detail['index'], tensor_in)
        _interpreter.invoke()
        out = _interpreter.get_tensor(_out_detail['index']).copy()
    _last_ms = (time.perf_counter() - t0) * 1000.0
    _infer_n += 1
    raw_dets = _decode_yolo(out, scale, pad_x, pad_y, w, h)
    # Clean eggs were locking as Crack — sanitize before scoring/winner.
    dets = []
    for d in raw_dets:
        fixed = _sanitize_crack_det(bgr, d, w, h)
        if fixed is not None:
            dets.append(_verify_det_with_shell(bgr, fixed))

    scores = {'clean': 0.0, 'crack': 0.0, 'dirty': 0.0, 'dirty-crack': 0.0}
    enriched = []
    for d in dets:
        lab = str(d['label']).lower()
        conf = float(d['confidence'])
        if lab in scores:
            scores[lab] = max(scores[lab], conf)
        egg_poly = _egg_polygon(bgr, d['box'])
        crack_poly = []
        color = COLOR_CLEAN
        if lab == 'dirty':
            color = COLOR_DIRTY
        elif lab == 'crack':
            color = COLOR_CRACK
        elif lab == 'dirty-crack':
            color = COLOR_DIRTY_CRACK
        enriched.append({
            **d,
            'eggPolygon': egg_poly,
            'crackPolygon': crack_poly,
            'crackBox': [float(v) for v in d['box']] if lab in ('crack', 'dirty-crack') else None,
            'colorBgr': [int(c) for c in color],
        })

    # 4-class whole-egg decision: Clean | Crack | Dirty | Dirty-Crack.
    clean_s = float(scores.get('clean') or 0.0)
    dirty_s = float(scores.get('dirty') or 0.0)
    crack_s = float(scores.get('crack') or 0.0)
    dirty_crack_s = float(scores.get('dirty-crack') or 0.0)
    conf_floor = CONF_MIN * 100.0 if CONF_MIN <= 1.0 else CONF_MIN
    dirty_floor = max(conf_floor, DIRTY_CONF_MIN * 100.0)
    crack_floor = max(conf_floor, CRACK_CONF_MIN * 100.0)
    dirty_wins_surface = (
        dirty_s >= dirty_floor
        and (dirty_s >= clean_s or (dirty_s >= 35.0 and dirty_s + DIRTY_VS_CLEAN_TOL >= clean_s))
    )
    surface = 'dirty' if dirty_wins_surface else 'clean'
    surface_score = dirty_s if surface == 'dirty' else clean_s
    has_dirty_crack = (
        dirty_crack_s >= crack_floor
        and dirty_crack_s >= max(crack_s, dirty_s, clean_s)
    )
    has_crack = (
        has_dirty_crack
        or (
            crack_s >= crack_floor
            and not (dirty_s >= crack_s + 20.0)
            and not (clean_s >= 65.0 and crack_s < 50.0)
            and (CRACK_OVER_SURFACE <= 0.0 or crack_s + 0.01 >= surface_score + CRACK_OVER_SURFACE)
        )
    )
    if has_dirty_crack:
        label, conf = 'dirty-crack', dirty_crack_s
    elif has_crack:
        label, conf = 'crack', crack_s
    elif surface_score >= conf_floor:
        label, conf = surface, surface_score
    else:
        ranked = [
            ('dirty-crack', dirty_crack_s),
            ('dirty', dirty_s),
            ('clean', clean_s),
            ('crack', crack_s),
        ]
        ranked.sort(key=lambda x: x[1], reverse=True)
        label, conf = ranked[0]
        if label in ('crack', 'dirty-crack') and conf < crack_floor:
            label, conf = '', 0.0
        elif label == 'dirty' and conf < dirty_floor:
            label, conf = '', 0.0
        elif conf < conf_floor:
            label, conf = '', 0.0
        has_crack = label in ('crack', 'dirty-crack')

    # Roboflow-style predictions (center x/y + width/height, confidence 0..1).
    class_title = {
        'clean': 'Clean',
        'crack': 'Crack',
        'dirty': 'Dirty',
        'dirty-crack': 'Dirty-Crack',
    }
    predictions = []
    for d in enriched:
        lab = str(d.get('label') or '').lower()
        box = d.get('box') or [0, 0, 0, 0]
        x1, y1, x2, y2 = [float(v) for v in box]
        # Crack: prefer localized crackPolygon / crackBox when clearly smaller
        # than the egg detect (matches Roboflow Test bbox on the crack spot).
        if lab == 'crack':
            poly = d.get('crackPolygon') or []
            if len(poly) >= 2:
                xs = [float(p[0]) for p in poly]
                ys = [float(p[1]) for p in poly]
                px1, py1, px2, py2 = min(xs), min(ys), max(xs), max(ys)
                egg_a = max(1.0, (x2 - x1) * (y2 - y1))
                if (px2 - px1) * (py2 - py1) < egg_a * 0.55:
                    x1, y1, x2, y2 = px1, py1, px2, py2
                    # Pad tiny polys so the Roboflow-style box stays readable.
                    pad = 8.0
                    x1, y1, x2, y2 = x1 - pad, y1 - pad, x2 + pad, y2 + pad
            elif d.get('crackBox') and len(d.get('crackBox') or []) >= 4:
                cb = d['crackBox']
                x1, y1, x2, y2 = float(cb[0]), float(cb[1]), float(cb[2]), float(cb[3])
        conf01 = float(d.get('confidence') or 0.0)
        if conf01 > 1.0:
            conf01 = conf01 / 100.0
        predictions.append({
            'x': round((x1 + x2) / 2.0, 1),
            'y': round((y1 + y2) / 2.0, 1),
            'width': round(max(0.0, x2 - x1), 1),
            'height': round(max(0.0, y2 - y1), 1),
            'confidence': round(conf01, 2),
            'class': class_title.get(lab, lab.capitalize() or 'Unknown'),
            'class_id': int(d.get('classId') if d.get('classId') is not None else (
                _labels.index(lab) if lab in _labels else -1
            )),
            'detection_id': str(uuid.uuid4()),
        })

    return {
        'ok': True,
        'engine': 'egg_quality_detection.tflite',
        'label': label,
        'surface': surface if surface_score > 0 else '',
        'hasCrack': bool(has_crack),
        'confidence': conf,
        'scores': scores,
        'detections': enriched,
        'predictions': predictions,
        'inferMs': round(_last_ms, 1),
        'model': str(MODEL_PATH),
        'labels': list(_labels),
        **_grading_thresholds(),
    }


def _draw_roboflow_box(vis, box, class_name: str, pct: float, color) -> None:
    """One Roboflow Test box: rectangle + solid 'Class XX%' tag."""
    if box is None or len(box) < 4:
        return
    h, w = vis.shape[:2]
    x1, y1, x2, y2 = [int(round(float(v))) for v in box]
    x1 = max(0, min(w - 2, x1))
    y1 = max(0, min(h - 2, y1))
    x2 = max(x1 + 2, min(w - 1, x2))
    y2 = max(y1 + 2, min(h - 1, y2))
    cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)
    if pct <= 1.0 and pct > 0:
        pct *= 100.0
    tag = f'{class_name} {pct:.0f}%' if pct > 0.5 else class_name
    tw = max(64, len(tag) * 9)
    ty1 = max(0, y1 - 22)
    cv2.rectangle(vis, (x1, ty1), (min(w - 1, x1 + tw), ty1 + 20), color, -1)
    cv2.putText(
        vis, tag, (x1 + 4, ty1 + 15),
        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA,
    )


def draw_detections(bgr: np.ndarray, result: dict) -> np.ndarray:
    """Paint exactly like Roboflow Test: one bbox per class (Clean/Dirty/Crack)."""
    vis = bgr.copy()
    dets = list(result.get('detections') or [])
    colors = {
        'clean': COLOR_CLEAN,
        'dirty': COLOR_DIRTY,
        'crack': COLOR_CRACK,
    }
    titles = {'clean': 'Clean', 'dirty': 'Dirty', 'crack': 'Crack'}

    # Prefer drawing every class detection separately (Roboflow-style).
    # If multiple of same class, keep the strongest.
    best: dict[str, dict] = {}
    for d in dets:
        lab = str(d.get('label') or '').lower()
        if lab not in colors:
            continue
        prev = best.get(lab)
        if prev is None or float(d.get('confidence') or 0) >= float(prev.get('confidence') or 0):
            best[lab] = d

    # If model returned nothing usable, fall back to winner label + scores.
    if not best:
        lab = str(result.get('label') or '').lower()
        scores = result.get('scores') or {}
        if lab not in colors:
            # pick max score class
            lab = max(
                ('clean', 'dirty', 'crack'),
                key=lambda k: float(scores.get(k) or 0.0),
            )
            if float(scores.get(lab) or 0) <= 0:
                return vis
        # need a box from detections or skip
        return vis

    for lab, d in best.items():
        box = d.get('box') or []
        conf = float(d.get('confidence') or 0.0)
        _draw_roboflow_box(vis, box, titles[lab], conf, colors[lab])
    return vis


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def log_message(self, fmt, *args):  # quieter console
        if _infer_n <= 3 or (_infer_n % 40 == 0):
            print(f'[relay] {self.address_string()} {fmt % args}', flush=True)

    def _send(self, code: int, body: bytes, ctype: str = 'application/json'):
        try:
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cache-Control', 'no-store')
            # HTTP/1.1 + Content-Length: keep the backend's connection alive so
            # every SCAN tick does not pay a fresh TCP handshake.
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.end_headers()

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path in ('/health', '/'):
            # A file on disk is NOT readiness: the backend must not start grading
            # until the interpreter has allocated tensors and can actually infer.
            body = json.dumps({
                'ok': _ready,
                'ready': _ready,
                'service': 'egg-quality-relay',
                'model': str(MODEL_PATH),
                'modelExists': MODEL_PATH.is_file(),
                'labels': _labels,
                'inferCount': _infer_n,
                'lastInferMs': _last_ms,
                'error': _load_error,
                'port': PORT,
                # Grading settings are advertised so the backend never has to
                # guess a different Crack floor / margin than the relay uses.
                **_grading_thresholds(),
            }).encode('utf-8')
            self._send(200 if _ready else 503, body)
            return
        self._send(404, b'{"ok":false,"error":"not found"}')

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        if path not in ('/classify', '/infer', '/detect'):
            self._send(404, b'{"ok":false,"error":"not found"}')
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = 0
        length = max(0, min(length, 2_500_000))
        raw = self.rfile.read(length) if length else b''
        if len(raw) < 200 or raw[:2] != b'\xff\xd8':
            # multipart fallback: find JPEG SOI
            idx = raw.find(b'\xff\xd8')
            if idx >= 0:
                end = raw.rfind(b'\xff\xd9', idx)
                raw = raw[idx:end + 2] if end > idx else raw[idx:]
        if len(raw) < 200 or raw[:2] != b'\xff\xd8':
            self._send(400, b'{"ok":false,"error":"expected JPEG body"}')
            return
        arr = np.frombuffer(raw, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None or getattr(bgr, 'size', 0) == 0:
            self._send(400, b'{"ok":false,"error":"JPEG decode failed"}')
            return
        try:
            result = classify_bgr(bgr)
        except Exception as exc:
            self._send(500, json.dumps({'ok': False, 'error': str(exc)[:200]}).encode('utf-8'))
            return
        want_image = str((qs.get('image') or ['0'])[0]).lower() in ('1', 'true', 'yes')
        if want_image:
            vis = draw_detections(bgr, result)
            ok, buf = cv2.imencode('.jpg', vis, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if ok:
                self._send(200, buf.tobytes(), 'image/jpeg')
                return
        self._send(200, json.dumps(result, separators=(',', ':')).encode('utf-8'))


def main():
    print(f'[relay] Egg Quality Detection relay starting on http://{HOST}:{PORT}', flush=True)
    print(f'[relay] model={MODEL_PATH}', flush=True)
    try:
        _ensure_model()
    except Exception as exc:
        print(f'[relay] WARN model not ready yet: {exc}', flush=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f'[relay] READY  POST /classify  GET /health', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('[relay] stop', flush=True)


if __name__ == '__main__':
    main()
