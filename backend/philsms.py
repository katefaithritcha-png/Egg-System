"""PhilSMS gateway — send OTP SMS to Philippine mobiles.

Docs use https://app.philsms.com/api/v3/sms/send with Bearer API token.
Token must live in PHILSMS_API_TOKEN (never hard-code in source).
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any


def _configured_base() -> str:
    raw = (
        os.environ.get('PHILSMS_API_BASE', '').strip()
        or 'https://app.philsms.com/api/v3'
    )
    return raw.rstrip('/')


def _candidate_bases() -> list[str]:
    """Prefer dashboard host — app.philsms.com often returns Unauthenticated for API tokens."""
    preferred = (
        'https://dashboard.philsms.com/api/v3',
        'https://app.philsms.com/api/v3',
    )
    primary = _configured_base()
    out: list[str] = []
    for base in (primary, *preferred):
        b = base.rstrip('/')
        if b and b not in out:
            out.append(b)
    # Always try dashboard before app when both are present.
    dash = 'https://dashboard.philsms.com/api/v3'
    app = 'https://app.philsms.com/api/v3'
    if dash in out and app in out and out.index(app) < out.index(dash):
        out.remove(dash)
        out.insert(out.index(app), dash)
        out.remove(app)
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


def _post_json(url: str, payload: dict[str, Any], token: str) -> tuple[int, dict[str, Any], str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        method='POST',
        headers=_request_headers(token),
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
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
    payload: dict[str, Any] = {
        'recipient': phone,
        'sender_id': _sender_id(),
        'type': 'plain',
        'message': message,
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
                f'[philsms] send via {base} failed for {mask_ph_mobile(phone)}: '
                f'HTTP {status} {detail}',
            )
            continue
        if 200 <= status < 300 and (not api_status or api_status in ('success', 'ok')):
            print(f'[philsms] SMS sent to {mask_ph_mobile(phone)} via {base}')
            return True, 'sent'
        last_detail = detail
        print(
            f'[philsms] send via {base} failed for {mask_ph_mobile(phone)}: '
            f'HTTP {status} {detail}',
        )
        # Cloudflare bot block — try next host.
        if status == 403 and ('1010' in detail or 'Access denied' in detail):
            continue
    return False, last_detail


def send_otp(recipient: str, code: str, *, purpose: str = 'login') -> tuple[bool, str]:
    """Send a 6-digit OTP SMS for login / verify / reset."""
    if purpose == 'reset':
        action = 'reset your Egg System password'
    elif purpose == 'login':
        action = 'finish signing in to Egg System'
    else:
        action = 'verify your Egg System account'
    message = (
        f'SMARTSORT code: {code}. Use this to {action}. '
        f'Do not share this code. Expires in 1 hour.'
    )
    return send_sms(recipient, message)


def ping() -> dict[str, Any]:
    """Lightweight connectivity check against PhilSMS hosts."""
    token = _api_token()
    result: dict[str, Any] = {
        'configured': bool(token),
        'senderId': _sender_id(),
        'bases': _candidate_bases(),
        'ok': False,
        'detail': 'not_configured',
    }
    if not token:
        return result
    if os.environ.get('AUTH_TESTING') == '1':
        result['ok'] = True
        result['detail'] = 'testing'
        return result
    for base in _candidate_bases():
        # Prefer a cheap GET; some hosts may 404 but still prove CF isn't blocking.
        for path in ('/sms', '/balance'):
            req = urllib.request.Request(
                f'{base}{path}',
                headers=_request_headers(token),
                method='GET',
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    result['ok'] = True
                    result['detail'] = f'{base}{path} -> {resp.status}'
                    result['base'] = base
                    return result
            except urllib.error.HTTPError as exc:
                # 401/404 means we reached PhilSMS (auth/route), not Cloudflare ban.
                if exc.code in (401, 404, 405, 422):
                    result['ok'] = True
                    result['detail'] = f'{base}{path} -> HTTP {exc.code}'
                    result['base'] = base
                    return result
                detail = ''
                try:
                    detail = exc.read().decode('utf-8', errors='replace')[:160]
                except Exception:  # noqa: BLE001
                    detail = str(exc)
                result['detail'] = f'{base}{path} -> HTTP {exc.code} {detail}'
            except Exception as exc:  # noqa: BLE001
                result['detail'] = f'{base}{path} -> {exc}'
    return result
