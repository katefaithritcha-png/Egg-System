"""One-shot PhilSMS send probe (prints masked phone + API detail)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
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

print('configured', philsms.is_configured())
print('ping', philsms.ping())
phone = philsms.normalize_ph_mobile(os.environ.get('AUTH_ADMIN_PHONE', ''))
print('phone', phone, philsms.mask_ph_mobile(phone))
ok, detail = philsms.send_otp(phone or '', '123456', purpose='login')
print('send_ok', ok)
print('detail', detail)
