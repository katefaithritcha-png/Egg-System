"""Check PhilSMS API reachability + admin phone in Firestore (no secrets printed)."""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))


def _load_env() -> None:
    path = _ROOT / '.env'
    if not path.is_file():
        return
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


_load_env()

import farm_store  # noqa: E402
import philsms  # noqa: E402
from auth import _sole_admin_email, _user_phone  # noqa: E402


def main() -> int:
    base = philsms._api_base()
    token = philsms._api_token()
    print(f'philsms_base={base}')
    print(f'philsms_token_set={bool(token)}')
    print(f'philsms_sender={philsms._sender_id()}')

    def _scrub(text: str) -> str:
        return text.replace(token, '***TOKEN***') if token else text

    for path in ('/balance', '/me'):
        req = urllib.request.Request(
            f'{base}{path}',
            headers=philsms._request_headers(token),
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = _scrub(resp.read().decode('utf-8', errors='replace')[:240])
                print(f'GET {path} -> {resp.status} {body}')
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                detail = _scrub(exc.read().decode('utf-8', errors='replace')[:180])
            except Exception:  # noqa: BLE001
                detail = str(exc)
            print(f'GET {path} -> HTTP {exc.code} {detail}')
        except Exception as exc:  # noqa: BLE001
            print(f'GET {path} -> ERR {exc}')

    try:
        farm_store.require_firebase_ready()
        row = farm_store.get_user_by_email(_sole_admin_email())
        if row is None:
            print('admin_user=MISSING_IN_FIRESTORE')
        else:
            phone = _user_phone(row)
            print('admin_user=found')
            print(
                'admin_phone_in_db='
                + (philsms.mask_ph_mobile(phone) if phone else 'MISSING'),
            )
    except Exception as exc:  # noqa: BLE001
        print(f'firestore_check_err={type(exc).__name__}: {str(exc)[:180]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
