"""Try PhilSMS sender IDs until one is accepted (no real OTP spam: use test body)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

for raw in _HERE.joinpath('.env').read_text(encoding='utf-8').splitlines():
    line = raw.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    key, value = line.split('=', 1)
    key = key.strip()
    value = value.strip().strip('"').strip("'")
    if key and key not in os.environ:
        os.environ[key] = value

import philsms  # noqa: E402

phone = philsms.normalize_ph_mobile(os.environ.get('AUTH_ADMIN_PHONE', ''))
print('phone', philsms.mask_ph_mobile(phone))
candidates = [
    'PhilSMS',
    'SMS',
    'InfoSMS',
    'Notify',
    'OTP',
    'EggSystem',
    'SMARTSORT',
]
# Also try whatever is currently configured last.
current = (os.environ.get('PHILSMS_SENDER_ID') or '').strip()
if current and current not in candidates:
    candidates.append(current)

for sender in candidates:
    os.environ['PHILSMS_SENDER_ID'] = sender
    # Bypass send_otp wrapper so we can force sender via env.
    ok, detail = philsms.send_sms(phone or '', 'SMARTSORT test — ignore')
    print(f'sender={sender!r} ok={ok} detail={detail}')
    if ok:
        print('WORKING_SENDER', sender)
        break
