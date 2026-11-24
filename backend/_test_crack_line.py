"""Standalone crack-line finder test (no backend import)."""
import cv2
import numpy as np

img = cv2.imdecode(
    np.fromfile(r'c:\Egg System\backend\_dbg_live.jpg', dtype=np.uint8), 1
)
assert img is not None
h, w = img.shape[:2]
x1, y1, x2, y2 = int(w * 0.12), int(h * 0.20), int(w * 0.88), int(h * 0.96)
bw, bh = x2 - x1, y2 - y1
crop = img[y1:y2, x1:x2]
size = float(min(bw, bh))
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
nz = blackhat[inside_u8 > 0]
thr = max(6.0, float(np.percentile(nz, 70)))
dark = np.zeros_like(gray)
dark[blackhat >= thr] = 255
shell_med = float(np.median(gray[inside_u8 > 0].astype(np.float32)))
dark2 = ((gray.astype(np.float32) < max(50.0, shell_med - 35.0)) & (inside_u8 > 0))
dark2 = (dark2.astype(np.uint8) * 255)
comb = cv2.bitwise_or(cv2.bitwise_or(edges, dark), dark2)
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
print('lines', 0 if lines is None else len(lines), 'shell_med', shell_med)
if lines is not None:
    for ln in lines:
        a, b, c, d = [int(v) for v in ln[0]]
        mx, my = (a + c) // 2, (b + d) // 2
        if mx < 0 or my < 0 or mx >= bw or my >= bh:
            continue
        if inside_u8[my, mx] == 0:
            continue
        if float(rim[my, mx]) < max(1.5, size * 0.02):
            continue
        length = float(np.hypot(c - a, d - b))
        darkness = max(0.0, shell_med - float(gray[my, mx]))
        score = length + darkness * 1.5
        if score > best_score:
            best_score = score
            best = [[a + x1, b + y1], [c + x1, d + y1]]
print('best', best, 'score', best_score)
if best:
    vis = img.copy()
    pts = np.array(best, np.int32).reshape(-1, 1, 2)
    cv2.polylines(vis, [pts], False, (20, 20, 20), 5)
    cv2.polylines(vis, [pts], False, (255, 210, 60), 3)
    cv2.imwrite(r'c:\Egg System\backend\_dbg_crack_out.jpg', vis)
    print('wrote ok')
else:
    print('NO LINE')
