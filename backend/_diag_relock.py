import urllib.request
import cv2
import numpy as np
import sys

sys.path.insert(0, r"c:\Egg System\backend")

data = urllib.request.urlopen("http://127.0.0.1:8000/live.jpg", timeout=4).read()
img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
print("live bytes", len(data), "shape", None if img is None else img.shape)
if img is not None:
    cv2.imwrite(r"c:\Egg System\backend\_diag_live_now.jpg", img)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    print("mean", round(float(g.mean()), 1), "p95", round(float(np.percentile(g, 95)), 1))

import live_inspection_backend as b

img = cv2.imread(r"c:\Egg System\backend\_diag_live_now.jpg")
boxes = b._detect_egg_boxes(img)
bright = b._detect_bright_oval_eggs(img)
print("detect", boxes)
print("bright", bright)
if boxes:
    print("real", b._box_is_real_egg(img, boxes[0]), "looks", b._box_looks_like_egg(img, boxes[0]))
elif bright:
    print("bright real", b._box_is_real_egg(img, bright[0]), "looks", b._box_looks_like_egg(img, bright[0]))
else:
    # try boost
    work = b._boost_for_detect(img)
    print("boost detect", b._detect_egg_boxes(work))
    print("boost bright", b._detect_bright_oval_eggs(work))
