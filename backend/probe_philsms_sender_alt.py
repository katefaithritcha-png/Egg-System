"""Try phone-as-sender and short brand names (no token printed)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))

for raw in (_ROOT / '.env').read_text(encoding='utf-8').splitlines():
    line = raw.strip()
    if not line or line.startswith('#') or '=' not in line:
        continue
    key, value = line.split('=', 1)
    key = key.strip()
    if key and key not in os.environ:
        os.environ[key] = value.strip().strip('"').strip("'")

os.environ.pop('AUTH_TESTING', None)

import philsms  # noqa: E402

phone = philsms.normalize_ph_mobile(os.environ.get('AUTH_ADMIN_PHONE', ''))
token = philsms._api_token()
base = 'https://dashboard.philsms.com/api/v3'
candidates = [
    phone or '',
    ('0' + phone[2:]) if phone else '',
    'SmartSort',
    'LG',
    'EggFarm',
    'EggSort',
    'SORT',
]
for sender in candidates:
    if not sender:
        continue
    payload = {
        'recipient': phone,
        'sender_id': sender,
        'type': 'plain',
        'message': 'SMARTSORT config probe — ignore',
    }
    status, parsed, raw = philsms._post_json(f'{base}/sms/send', payload, token)
    detail = (parsed.get('message') if isinstance(parsed, dict) else None) or raw
    print(f'sender={sender!r} status={status} detail={str(detail)[:160]}')
    if isinstance(parsed, dict) and str(parsed.get('status') or '').lower() in (
        'success',
        'ok',
    ):
        print('WORKING_SENDER', sender)
        raise SystemExit(0)

print('NO_WORKING_SENDER')
raise SystemExit(1)
