import urllib.request
import cv2
import numpy as np
import sys

sys.path.insert(0, r"c:\Egg System\backend")

# Prefer largest live buffer endpoints
for path in ("/live.jpg",):
    data = urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=3).read()
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    print("path", path, "bytes", len(data), "shape", None if img is None else img.shape)
    if img is None:
        continue
    cv2.imwrite(r"c:\Egg System\backend\_diag_live_now.jpg", img)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    print(" mean", round(float(g.mean()), 1), "p95", round(float(np.percentile(g, 95)), 1))

import live_inspection_backend as b

img = cv2.imread(r"c:\Egg System\backend\_diag_live_now.jpg")
print("detect full", b._detect_egg_boxes(img))
print("bright", b._detect_bright_oval_eggs(img))
h, w = img.shape[:2]
print("size", w, h, "half_threshold_would", max(h, w) > 640)
if max(h, w) <= 640:
    # simulate worker path
    print("worker-path boxes", b._detect_egg_boxes(img))
