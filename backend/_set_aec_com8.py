"""Set fixed CAM AEC over COM8 Serial."""
from __future__ import annotations

import sys
import time

import serial

port = sys.argv[1] if len(sys.argv) > 1 else 'COM8'
aec = sys.argv[2] if len(sys.argv) > 2 else '62'
print(f'opening {port} aec={aec}')
ser = serial.Serial(port=port, baudrate=115200, timeout=1)
time.sleep(0.3)
ser.reset_input_buffer()
ser.write(f'aec{aec}\n'.encode('ascii'))
ser.flush()
t0 = time.time()
buf = bytearray()
while time.time() - t0 < 4.0:
    n = ser.in_waiting
    if n:
        buf += ser.read(n)
    else:
        time.sleep(0.05)
ser.close()
text = buf.decode('utf-8', 'ignore')
print(text[-1500:] if text else '(no serial output)')
