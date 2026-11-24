"""Pulse ESP32-CAM on COM8 into normal run mode (not download/flash)."""
from __future__ import annotations

import sys
import time

try:
    import serial
except ImportError:
    print('NO_PYSERIAL')
    sys.exit(2)

port = sys.argv[1] if len(sys.argv) > 1 else 'COM8'
print(f'opening {port}')
ser = serial.Serial(port=port, baudrate=115200, timeout=1)

# esptool-style hard_reset for run: GPIO0 HIGH, pulse EN
ser.dtr = False  # GPIO0 high (not download)
ser.rts = True   # EN low (reset)
time.sleep(0.15)
ser.rts = False  # EN high (run)
time.sleep(0.25)

# Extra EN pulse in case first left board wedged in download
ser.dtr = False
ser.rts = True
time.sleep(0.1)
ser.rts = False

t0 = time.time()
buf = bytearray()
while time.time() - t0 < 12.0:
    n = ser.in_waiting
    if n:
        buf += ser.read(n)
    else:
        time.sleep(0.05)
ser.close()

text = buf.decode('utf-8', 'ignore')
print(text[-2000:] if text else '(no serial output)')
print('--- markers ---')
for key in (
    'DOWNLOAD_BOOT', 'HARD_RESET', 'WiFi', 'jpg', 'HTTP', 'IP',
    '192.168', 'EGG', 'CAM', 'LIVE', 'frame', 'tunnel', 'ready',
):
    if key.lower() in text.lower():
        print('found:', key)
