import urllib.request
import cv2
import numpy as np
import sys

sys.path.insert(0, r"c:\Egg System\backend")

data = urllib.request.urlopen("http://127.0.0.1:8000/live.jpg", timeout=3).read()
img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
print("shape", None if img is None else img.shape)
cv2.imwrite(r"c:\Egg System\backend\_diag_live_now.jpg", img)

import live_inspection_backend as b

h, w = img.shape[:2]
small = cv2.resize(img, (max(1, w // 2), max(1, h // 2)), interpolation=cv2.INTER_AREA)
print("full", b._detect_egg_boxes(img))
print("half", b._detect_egg_boxes(small))
