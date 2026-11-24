"""PhilSMS gateway — send OTP SMS to Philippine mobiles.

Docs use https://app.philsms.com/api/v3/sms/send with Bearer API token.
Token must live in PHILSMS_API_TOKEN (never hard-code in source).

Sender ID must be Approved in https://dashboard.philsms.com (Sender ID menu).
Until then every send returns "Sender ID … is not authorized".
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_STATUS_PATH = Path(__file__).resolve().parent / '.philsms_status.json'


def _configured_base() -> str:
    raw = (
        os.environ.get('PHILSMS_API_BASE', '').strip()
        or 'https://dashboard.philsms.com/api/v3'
    )
    return raw.rstrip('/')


def _api_base() -> str:
    """Alias used by probe scripts / health checks."""
    return _configured_base()


def _candidate_bases() -> list[str]:
    """Dashboard tokens authenticate on dashboard.philsms.com only.

    app.philsms.com returns Unauthenticated for the same Bearer token, so we
    only fall back there when explicitly configured.
    """
    dash = 'https://dashboard.philsms.com/api/v3'
    app = 'https://app.philsms.com/api/v3'
    primary = _configured_base()
    out: list[str] = []
    for base in (primary, dash):
        b = base.rstrip('/')
        if b and b not in out:
            out.append(b)
    # Only include app host when the operator set it as PHILSMS_API_BASE.
    if primary.rstrip('/') == app and app not in out:
        out.append(app)
    return out


def _api_token() -> str:
    return os.environ.get('PHILSMS_API_TOKEN', '').strip()


def _sender_id() -> str:
    # Alphanumeric sender, max 11 chars per PhilSMS docs.
    raw = (os.environ.get('PHILSMS_SENDER_ID') or 'SMARTSORT').strip()
    cleaned = re.sub(r'[^A-Za-z0-9]', '', raw)[:11]
    return cleaned or 'SMARTSORT'


def _request_headers(token: str) -> dict[str, str]:
    # Cloudflare 1010 often blocks bare Python-urllib; use a normal client UA.
    return {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/122.0.0.0 Safari/537.36 EggSystem/1.0'
        ),
    }


def normalize_ph_mobile(raw: str | None) -> str | None:
    """Return 63XXXXXXXXXX or None when not a valid PH mobile."""
    if not raw:
        return None
    digits = re.sub(r'\D', '', str(raw).strip())
    if digits.startswith('0') and len(digits) == 11:
        digits = '63' + digits[1:]
    if len(digits) == 10 and digits.startswith('9'):
        digits = '63' + digits
    if not (len(digits) == 12 and digits.startswith('63') and digits[2] == '9'):
        return None
    return digits


def mask_ph_mobile(raw: str | None) -> str | None:
    normalized = normalize_ph_mobile(raw)
    if not normalized:
        return None
    return f'+{normalized[:4]}***{normalized[-4:]}'


def is_configured() -> bool:
    return bool(_api_token())


def _load_status() -> dict[str, Any]:
    try:
        raw = _STATUS_PATH.read_text(encoding='utf-8')
        data = json.loads(raw) if raw else {}
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_status(patch: dict[str, Any]) -> None:
    try:
        data = _load_status()
        data.update(patch)
        data['updatedAt'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        _STATUS_PATH.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + '\n',
            encoding='utf-8',
        )
    except Exception as exc:  # noqa: BLE001
        print(f'[philsms] status write skipped: {exc}', flush=True)


def _record_send_result(sender: str, ok: bool, detail: str) -> None:
    low = str(detail or '').lower()
    unauthorized = (not ok) and (
        'not authorized' in low or ('sender id' in low and 'authorized' in low)
    )
    _save_status({
        'lastSenderId': sender,
        'lastOk': bool(ok),
        'lastDetail': str(detail or '')[:200],
        'senderAuthorized': True if ok else (False if unauthorized else None),
    })


def setup_hint(detail: str | None = None) -> str:
    sender = _sender_id()
    text = str(detail or '').strip()
    low = text.lower()
    if 'not authorized' in low or 'sender id' in low:
        return (
            f'Sender ID "{sender}" is not approved yet. '
            f'Open https://dashboard.philsms.com → Sender ID, create/select '
            f'"{sender}" (max 11 letters), wait until status is Approved '
            f'(usually 2–3 days), then set PHILSMS_SENDER_ID={sender} in '
            f'backend/.env and restart the farm.'
        )
    if not is_configured():
        return (
            'Add PHILSMS_API_TOKEN in backend/.env from '
            'https://dashboard.philsms.com (API token), then restart the farm.'
        )
    return (
        f'PhilSMS token is loaded (sender "{sender}"). '
        f'Approve that Sender ID in the dashboard before SMS OTP will deliver.'
    )


def status_snapshot() -> dict[str, Any]:
    """Operator-facing PhilSMS readiness (no secrets)."""
    ping_info = ping()
    stored = _load_status()
    sender = _sender_id()
    authorized = stored.get('senderAuthorized')
    ready = bool(ping_info.get('ok')) and authorized is True
    return {
        **ping_info,
        'senderId': sender,
        'senderAuthorized': authorized,
        'ready': ready,
        'lastOk': stored.get('lastOk'),
        'lastDetail': stored.get('lastDetail'),
        'setupHint': setup_hint(str(stored.get('lastDetail') or '')),
        'dashboardUrl': 'https://dashboard.philsms.com',
        'setupSteps': [
            'Open https://dashboard.philsms.com and sign in',
            f'Go to Sender ID and register "{sender}" (max 11 characters)',
            'Wait until the Sender ID status shows Approved (often 2–3 days)',
            f'Set PHILSMS_SENDER_ID={sender} in backend/.env',
            'Restart the farm backend, then tap Send test SMS in Settings',
        ],
    }


def _post_json(url: str, payload: dict[str, Any], token: str) -> tuple[int, dict[str, Any], str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        method='POST',
        headers=_request_headers(token),
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            try:
                parsed = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {'data': parsed}
            return int(resp.status), parsed, raw
    except urllib.error.HTTPError as exc:
        raw = ''
        try:
            raw = exc.read().decode('utf-8', errors='replace')
        except Exception:  # noqa: BLE001
            raw = str(exc)
        parsed: dict[str, Any] = {}
        try:
            maybe = json.loads(raw) if raw else {}
            if isinstance(maybe, dict):
                parsed = maybe
        except json.JSONDecodeError:
            parsed = {}
        return int(exc.code), parsed, raw


def send_sms(recipient: str, message: str) -> tuple[bool, str]:
    """Send one plain SMS. Returns (ok, detail)."""
    phone = normalize_ph_mobile(recipient)
    if phone is None:
        return False, 'invalid_phone'
    if os.environ.get('AUTH_TESTING') == '1':
        print(f'[philsms] AUTH_TESTING — skip send to {mask_ph_mobile(phone)}')
        return True, 'testing'
    token = _api_token()
    if not token:
        return False, 'not_configured'
    sender = _sender_id()
    # PhilSMS: always plain text SMS (never unicode/html).
    plain = str(message or '').replace('\r', ' ').replace('\n', ' ').strip()
    payload: dict[str, Any] = {
        'recipient': phone,
        'sender_id': sender,
        'type': 'plain',
        'message': plain,
    }
    last_detail = 'send_failed'
    for base in _candidate_bases():
        url = f'{base}/sms/send'
        status, parsed, raw = _post_json(url, payload, token)
        api_status = str(parsed.get('status') or '').lower()
        detail = str(parsed.get('message') or raw or f'http_{status}')[:200]
        # PhilSMS may return HTTP 200 with {"status":"error","message":"Unauthenticated."}
        if api_status in ('error', 'failed', 'fail') or 'unauthenticated' in detail.lower():
            last_detail = detail
            print(
                f'[philsms] send via {base} failed for {mask_ph_mobile(phone)} '
                f'(sender={sender}): HTTP {status} {detail}',
            )
            # Wrong host for this token — try next candidate if any.
            if 'unauthenticated' in detail.lower():
                continue
            # Sender / balance / validation errors will not succeed on another host.
            return False, last_detail
        if 200 <= status < 300 and (not api_status or api_status in ('success', 'ok')):
            print(
                f'[philsms] SMS sent to {mask_ph_mobile(phone)} via {base} '
                f'(sender={sender})',
            )
            _record_send_result(sender, True, 'sent')
            return True, 'sent'
        last_detail = detail
        print(
            f'[philsms] send via {base} failed for {mask_ph_mobile(phone)} '
            f'(sender={sender}): HTTP {status} {detail}',
        )
        _record_send_result(sender, False, last_detail)
        # Cloudflare bot block — try next host.
        if status == 403 and ('1010' in detail or 'Access denied' in detail):
            continue
        return False, last_detail
    _record_send_result(sender, False, last_detail)
    return False, last_detail


def send_otp(recipient: str, code: str, *, purpose: str = 'login') -> tuple[bool, str]:
    """Send a 6-digit OTP SMS as plain text (PhilSMS type=plain)."""
    if purpose == 'reset':
        action = 'reset your password'
    elif purpose == 'login':
        action = 'sign in'
    else:
        action = 'verify your account'
    # Keep body ASCII plain text — no HTML, links, or fancy punctuation.
    message = (
        f'SMARTSORT code {code}. Use this to {action}. '
        f'Do not share. Expires in 1 hour.'
    )
    return send_sms(recipient, message)


def ping() -> dict[str, Any]:
    """Auth + balance check against PhilSMS dashboard (does not send SMS)."""
    token = _api_token()
    result: dict[str, Any] = {
        'configured': bool(token),
        'senderId': _sender_id(),
        'bases': _candidate_bases(),
        'ok': False,
        'authenticated': False,
        'detail': 'not_configured',
    }
    if not token:
        return result
    if os.environ.get('AUTH_TESTING') == '1':
        result['ok'] = True
        result['authenticated'] = True
        result['detail'] = 'testing'
        return result
    for base in _candidate_bases():
        # /balance proves the Bearer token works on this host.
        req = urllib.request.Request(
            f'{base}/balance',
            headers=_request_headers(token),
            method='GET',
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
                parsed: dict[str, Any] = {}
                try:
                    maybe = json.loads(raw) if raw else {}
                    if isinstance(maybe, dict):
                        parsed = maybe
                except json.JSONDecodeError:
                    parsed = {}
                api_status = str(parsed.get('status') or '').lower()
                message = str(parsed.get('message') or '')
                if api_status == 'error' or 'unauthenticated' in message.lower():
                    result['detail'] = f'{base}/balance -> {message or api_status}'
                    continue
                balance = ''
                data = parsed.get('data')
                if isinstance(data, dict):
                    balance = str(data.get('remaining_balance') or '')
                result['ok'] = True
                result['authenticated'] = True
                result['base'] = base
                result['balance'] = balance or None
                result['detail'] = (
                    f'{base}/balance -> {resp.status}'
                    + (f' balance={balance}' if balance else '')
                )
                result['senderHint'] = (
                    f'Sender ID "{_sender_id()}" must be APPROVED in the PhilSMS '
                    'dashboard before SMS sends succeed.'
                )
                return result
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                detail = exc.read().decode('utf-8', errors='replace')[:160]
            except Exception:  # noqa: BLE001
                detail = str(exc)
            # Reached host but auth/route failed.
            if exc.code in (401, 403):
                result['detail'] = f'{base}/balance -> HTTP {exc.code} {detail}'
                continue
            if exc.code in (404, 405, 422):
                result['ok'] = True
                result['authenticated'] = True
                result['detail'] = f'{base}/balance -> HTTP {exc.code}'
                result['base'] = base
                return result
            result['detail'] = f'{base}/balance -> HTTP {exc.code} {detail}'
        except Exception as exc:  # noqa: BLE001
            result['detail'] = f'{base}/balance -> {exc}'
    return result
