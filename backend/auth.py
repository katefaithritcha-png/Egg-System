"""Farm accounts, sessions, and farm ledger — Firebase Firestore only.

Collection layout lives in farm_store.py. No SQLite auth store.
AUTH_TESTING=1 uses an in-memory store so unit tests need no cloud project.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import secrets
import smtplib
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from flask import Flask, Response, jsonify, request

import farm_store
import philsms
from firebase_store import (
    ensure_firebase_email_user,
    firebase_email_is_verified,
    firebase_password_ok,
    lookup_firebase_id_token,
    mark_email_verified,
    record_backend_email,
    send_firebase_email_verification,
    sync_mail_config,
    upsert_user_profile,
    write_verification_record,
)

_ROOT = Path(__file__).resolve().parent


def _load_env_file() -> None:
    if os.environ.get('AUTH_TESTING') == '1':
        return
    path = _ROOT / '.env'
    if not path.is_file():
        return
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        # Always refresh PhilSMS credentials from disk so token rotations apply
        # on process start even if the parent shell already exported old values.
        if key.startswith('PHILSMS_') or key not in os.environ:
            os.environ[key] = value


_load_env_file()

# Failed-password lockout only (successful login clears). Soft enough for real farm use.
LOGIN_EMAIL_LIMIT = int(os.environ.get('AUTH_LOGIN_EMAIL_LIMIT', '20'))
_LOGIN_WINDOW_SECONDS = int(os.environ.get('AUTH_LOGIN_WINDOW_SECONDS', '600'))
_PBKDF2_ITERATIONS = int(os.environ.get('AUTH_PBKDF2_ITERATIONS', '120000'))
_SESSION_TTL = int(os.environ.get('AUTH_SESSION_TTL_SECONDS', '43200'))
# Default idle = full session TTL. A short idle (e.g. 30m) logged users out on
# hard refresh after a backgrounded browser tab throttled the heartbeat.
_SESSION_IDLE = int(os.environ.get('AUTH_SESSION_IDLE_SECONDS', str(_SESSION_TTL)))
_VERIFY_TTL = int(os.environ.get('AUTH_VERIFY_TTL_SECONDS', '3600'))
_RESET_TTL = int(os.environ.get('AUTH_RESET_TTL_SECONDS', '3600'))
# After a successful MFA code, skip OTP on this device for 15 days (default).
_MFA_TRUST_TTL = int(os.environ.get('AUTH_MFA_TRUST_SECONDS', str(15 * 24 * 3600)))
_MFA_TRUST_DAYS = max(1, int(round(_MFA_TRUST_TTL / 86400)))

_DATA_DIR = Path(os.environ.get('AUTH_DATA_DIR', str(_ROOT / 'data')))
_OUTBOX_DIR = Path(os.environ.get('AUTH_OUTBOX_DIR', str(_DATA_DIR / 'outbox')))

_login_hits: dict[str, list[float]] = {}
_FORGOT_MESSAGE = 'If an account exists, a reset code was sent.'


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        _PBKDF2_ITERATIONS,
    ).hex()
    return f'pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${digest}'


def _password_ok(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt, digest = stored.split('$', 3)
    except ValueError:
        return False
    if scheme != 'pbkdf2_sha256':
        return False
    check = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        int(rounds),
    ).hex()
    return hmac.compare_digest(check, digest)


def reset_rate_limits_for_tests() -> None:
    _login_hits.clear()


def reset_store_for_tests() -> None:
    """Clear in-memory farm store (AUTH_TESTING) and rate limits."""
    _login_hits.clear()
    farm_store.reset_memory_for_tests()


def _login_fail_count(email: str) -> int:
    now = time.monotonic()
    bucket = [stamp for stamp in _login_hits.get(email, []) if now - stamp < _LOGIN_WINDOW_SECONDS]
    _login_hits[email] = bucket
    return len(bucket)


def _rate_limited(email: str) -> bool:
    """True when this email already hit the failed-login ceiling (no new stamp)."""
    return _login_fail_count(email) >= LOGIN_EMAIL_LIMIT


def _note_login_failure(email: str) -> None:
    """Record one failed password attempt for rate limiting."""
    now = time.monotonic()
    bucket = [stamp for stamp in _login_hits.get(email, []) if now - stamp < _LOGIN_WINDOW_SECONDS]
    bucket.append(now)
    _login_hits[email] = bucket


def _clear_rate(email: str) -> None:
    _login_hits.pop(email, None)


def _is_real_gmail(email: str) -> bool:
    """Only real @gmail.com (or googlemail.com) — reject Yahoo, Outlook, etc."""
    normalized = (email or '').strip().lower().rstrip('.')
    if not normalized or ' ' in normalized or normalized.count('@') != 1:
        return False
    local, _, domain = normalized.partition('@')
    domain = domain.rstrip('.')
    if not local or local.startswith('.') or local.endswith('.') or '..' in local:
        return False
    # Exact host only — no subdomains, no yahoo.com / outlook.com / etc.
    return domain in ('gmail.com', 'googlemail.com')


def _is_testing_local_email(email: str) -> bool:
    """AUTH_TESTING may use @eggsystem.local; never allow that in production."""
    if os.environ.get('AUTH_TESTING') != '1':
        return False
    normalized = (email or '').strip().lower()
    if not normalized or normalized.count('@') != 1:
        return False
    local, _, domain = normalized.partition('@')
    return bool(local) and domain == 'eggsystem.local'


def _email_allowed_for_system(email: str) -> bool:
    """True when this address may use farm auth (real Gmail, or test locals)."""
    return _is_real_gmail(email) or _is_testing_local_email(email)


def _require_gmail(email: str):
    """Block every non-Gmail provider (Yahoo, Outlook, iCloud, custom domains…)."""
    if _email_allowed_for_system(email):
        return None
    return _json_error(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        403,
        'gmail_required',
    )


def _sole_admin_email() -> str:
    """Only this Gmail may hold the admin role."""
    configured = os.environ.get('AUTH_ADMIN_EMAIL', 'katefaithr@gmail.com').strip().lower()
    return configured if _is_real_gmail(configured) else 'katefaithr@gmail.com'


def _is_sole_admin_email(email: str) -> bool:
    return (email or '').strip().lower() == _sole_admin_email()


def _effective_role(email: str, stored_role: str | None) -> str:
    """Map stored role to the only roles that email is allowed to use."""
    role = (stored_role or 'worker').strip().lower()
    if _is_sole_admin_email(email):
        return 'admin'
    if role == 'admin':
        return 'worker'
    if role == 'sales':
        return 'sales'
    return 'worker'


def _apply_effective_role(row: dict) -> dict:
    """Return a copy with enforced role; persist demotion/promotion when needed."""
    user = dict(row)
    email = str(user.get('email') or '').strip().lower()
    stored = str(user.get('role') or 'worker')
    effective = _effective_role(email, stored)
    user['role'] = effective
    if stored != effective and email:
        try:
            farm_store.save_user({**user, 'email': email, 'role': effective})
            print(f'[auth] Role corrected for {email}: {stored} → {effective}')
        except Exception as exc:  # noqa: BLE001
            print(f'[auth] Role correct failed for {email}: {exc}')
    return user


def _require_admin_session():
    """Admin API gate: signed-in + sole admin Gmail only."""
    row = _session_user()
    if row is None:
        return None, _json_error('Sign in again.', 401, 'unauthorized')
    email = str(row.get('email') or '').strip().lower()
    if not _is_sole_admin_email(email) or str(row.get('role') or '') != 'admin':
        return None, _json_error('Admin access required.', 403, 'forbidden')
    return row, None


def _reconcile_account_roles() -> None:
    """Ensure only the sole admin Gmail is admin; others stay worker/sales."""
    if not farm_store.firestore_enabled() and os.environ.get('AUTH_TESTING') != '1':
        return
    try:
        users = farm_store.list_users()
    except Exception as exc:  # noqa: BLE001
        print(f'[auth] Role reconcile skipped: {exc}')
        return
    for row in users:
        email = str(row.get('email') or '').strip().lower()
        if not email:
            continue
        _apply_effective_role(row)


def _seed() -> None:
    seeds = [
        (
            os.environ.get('AUTH_ADMIN_EMAIL', ''),
            os.environ.get('AUTH_ADMIN_PASSWORD', ''),
            'Farm Admin',
            'admin',
        ),
        (
            os.environ.get('AUTH_WORKER_EMAIL', ''),
            os.environ.get('AUTH_WORKER_PASSWORD', ''),
            'Farm Worker',
            'worker',
        ),
        (
            os.environ.get('AUTH_SALES_EMAIL', ''),
            os.environ.get('AUTH_SALES_PASSWORD', ''),
            'Farm Seller',
            'sales',
        ),
    ]
    # Unit-test accounts (AUTH_TESTING only) — never used in production.
    if os.environ.get('AUTH_TESTING') == '1':
        seeds.extend(
            (
                (
                    'admin@eggsystem.local',
                    os.environ.get('AUTH_ADMIN_PASSWORD', 'AdminPass1'),
                    'Farm Admin',
                    'admin',
                ),
                (
                    'worker@eggsystem.local',
                    os.environ.get('AUTH_WORKER_PASSWORD', 'WorkerPass1'),
                    'Farm Worker',
                    'worker',
                ),
            )
        )
    now = _iso(_utcnow())
    phone_by_role = {
        'admin': philsms.normalize_ph_mobile(os.environ.get('AUTH_ADMIN_PHONE', '')),
        'worker': philsms.normalize_ph_mobile(os.environ.get('AUTH_WORKER_PHONE', '')),
        'sales': philsms.normalize_ph_mobile(os.environ.get('AUTH_SALES_PHONE', '')),
    }
    for email, password, name, role in seeds:
        normalized = (email or '').strip().lower()
        if not normalized or not password:
            continue
        if os.environ.get('AUTH_TESTING') != '1' and not _is_real_gmail(normalized):
            print(f'[auth] Skip seed {normalized!r}: not a real Gmail address')
            continue
        if (
            os.environ.get('AUTH_TESTING') != '1'
            and role == 'admin'
            and not _is_sole_admin_email(normalized)
        ):
            print(f'[auth] Skip admin seed {normalized!r}: not the sole admin Gmail')
            continue
        if role != 'admin' and _is_sole_admin_email(normalized):
            role = 'admin'
        seed_phone = phone_by_role.get(role)
        if os.environ.get('AUTH_TESTING') == '1' and seed_phone is None:
            # Deterministic test mobiles so MFA SMS path is covered.
            seed_phone = '639171000001' if role == 'admin' else '639171000002'
        existing = farm_store.get_user_by_email(normalized)
        if existing is not None:
            _apply_effective_role(existing)
            # Keep sole admin login in sync with AUTH_ADMIN_PASSWORD in .env.
            if _is_sole_admin_email(normalized) and password:
                stored = str(existing.get('password_hash') or '')
                touched = False
                if not _password_ok(password, stored):
                    existing['password_hash'] = _hash_password(password)
                    existing['pending_password_hash'] = ''
                    existing['email_verified'] = True
                    existing['disabled'] = False
                    existing['role'] = 'admin'
                    existing['password_changed_at'] = now
                    touched = True
                    print(f'[auth] Synced sole admin password for {normalized}')
                if seed_phone and _user_phone(existing) != seed_phone:
                    existing['phone'] = seed_phone
                    touched = True
                    print(f'[auth] Synced sole admin phone for {normalized}')
                if touched:
                    farm_store.save_user(existing)
                ensure_firebase_email_user(normalized, password)
            elif seed_phone and _user_phone(existing) != seed_phone and not _user_phone(existing):
                existing['phone'] = seed_phone
                farm_store.save_user(existing)
            continue
        farm_store.save_user({
            'id': farm_store.stable_user_id(normalized),
            'email': normalized,
            'name': name,
            'role': _effective_role(normalized, role),
            'phone': seed_phone or '',
            'password_hash': _hash_password(password),
            'pending_password_hash': '',
            'email_verified': True,
            'assigned_zone': 'Farm',
            'created_at': now,
            'password_changed_at': now,
        })
        ensure_firebase_email_user(normalized, password)


def _purge_legacy_sqlite() -> None:
    """Accounts live in Firebase only — delete leftover auth.sqlite if present."""
    db_path = Path(os.environ.get('AUTH_DB_PATH', str(_DATA_DIR / 'auth.sqlite')))
    if not db_path.is_file():
        return
    try:
        db_path.unlink()
        print(f'[auth] Removed legacy SQLite auth file {db_path}')
    except OSError as exc:
        print(f'[auth] Could not remove legacy SQLite {db_path}: {exc}')


def _user_by_email(email: str) -> dict | None:
    return farm_store.get_user_by_email(email)


def _user_phone(row: dict | None) -> str | None:
    if not row:
        return None
    return philsms.normalize_ph_mobile(
        str(row.get('phone') or row.get('mobile') or ''),
    )


def _sms_delivery_help(detail: str | None) -> str:
    """Turn PhilSMS API errors into a short operator-facing hint."""
    text = str(detail or '').strip()
    low = text.lower()
    if not text or text in ('send_failed', 'not_configured'):
        return philsms.setup_hint(text)
    if 'not authorized' in low or 'sender id' in low:
        return philsms.setup_hint(text)
    if 'unauthenticated' in low:
        return 'PhilSMS API token was rejected. Update PHILSMS_API_TOKEN in backend/.env.'
    if 'balance' in low or 'credit' in low:
        return 'PhilSMS balance is too low. Top up at https://dashboard.philsms.com.'
    if text == 'phone_required' or 'invalid_phone' in low:
        return 'Add a valid Philippine mobile (09XXXXXXXXX) for this SMS account.'
    return f'PhilSMS error: {text[:160]}'


def _philsms_otp_payload() -> dict:
    snap = philsms.status_snapshot()
    return {
        'philsmsConfigured': bool(snap.get('configured')),
        'philsmsReachable': bool(snap.get('ok')),
        'philsmsAuthenticated': bool(snap.get('authenticated')),
        'philsmsSenderId': snap.get('senderId') or philsms._sender_id(),
        'philsmsSenderAuthorized': snap.get('senderAuthorized'),
        'philsmsReady': bool(snap.get('ready')),
        'philsmsDetail': snap.get('detail') or snap.get('lastDetail'),
        'philsmsBase': snap.get('base') or philsms._configured_base(),
        'philsmsBalance': snap.get('balance'),
        'philsmsSetupHint': snap.get('setupHint'),
        'philsmsSetupSteps': snap.get('setupSteps') or [],
        'philsmsDashboardUrl': snap.get('dashboardUrl') or 'https://dashboard.philsms.com',
    }


def _normalize_otp_channel(raw: object | None) -> str:
    channel = str(raw or 'gmail').strip().lower()
    return 'sms' if channel == 'sms' else 'gmail'


def _user_otp_channel(row: dict | None) -> str:
    if not row:
        return 'gmail'
    return _normalize_otp_channel(
        row.get('otp_channel') or row.get('otpChannel'),
    )


def _public_user(row: dict) -> dict:
    email = str(row.get('email') or '').strip().lower()
    phone = _user_phone(row)
    return {
        'id': int(row['id']),
        'name': row['name'],
        'email': email or row.get('email'),
        'phone': phone,
        'phoneMasked': philsms.mask_ph_mobile(phone),
        'otpChannel': _user_otp_channel(row),
        'role': _effective_role(email, str(row.get('role') or 'worker')),
        'assignedZone': row.get('assigned_zone') or row.get('assignedZone') or 'Farm',
        'emailVerified': bool(row.get('email_verified')),
        'disabled': bool(row.get('disabled')),
        'passwordChangedAt': row.get('password_changed_at') or None,
    }


def _sync_profile(row: dict) -> None:
    upsert_user_profile(
        email=row['email'],
        name=row['name'],
        role=row['role'],
        assigned_zone=str(row.get('assigned_zone') or 'Farm'),
        email_verified=bool(row.get('email_verified')),
        created_at=str(row.get('created_at') or _iso(_utcnow())),
        password_hash=str(row.get('password_hash') or ''),
    )


def _issue_session(user_id: int) -> dict:
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    expires = _iso(now + timedelta(seconds=_SESSION_TTL))
    seen = _iso(now)
    farm_store.save_session({
        'token_hash': hash_token(token),
        'user_id': int(user_id),
        'created_at': seen,
        'expires_at': expires,
        'last_seen_at': seen,
    })
    return {
        'token': token,
        'expiresAt': expires,
        'idleTimeoutSeconds': _SESSION_IDLE,
    }


def _issue_device_trust(user_id: int, email: str) -> dict:
    """Mint a fixed 15-day device trust after a successful login code.

    Policy: each user enters an OTP once on a device, then skips OTP on that
    device until expires_at. expires_at does not slide on later logins — after
    15 days they must enter a new code.
    """
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    expires = _iso(now + timedelta(seconds=_MFA_TRUST_TTL))
    seen = _iso(now)
    try:
        farm_store.save_device_trust({
            'token_hash': hash_token(token),
            'user_id': int(user_id),
            'email': str(email or '').strip().lower(),
            'created_at': seen,
            'expires_at': expires,
            'last_seen_at': seen,
            'interval_days': _MFA_TRUST_DAYS,
        })
    except Exception as exc:  # noqa: BLE001
        # Never turn a successful MFA into HTTP 500.
        print(f'[auth] _issue_device_trust soft-fail: {exc}', flush=True)
    return {
        'token': token,
        'expiresAt': expires,
        'intervalDays': _MFA_TRUST_DAYS,
    }


def _device_trust_row(raw_token: str | None) -> dict | None:
    token = str(raw_token or '').strip()
    if not token:
        return None
    row = farm_store.get_device_trust(hash_token(token))
    if row is None:
        return None
    try:
        if _parse_iso(str(row.get('expires_at') or '')) <= _utcnow():
            farm_store.delete_device_trust(hash_token(token))
            return None
    except Exception:
        farm_store.delete_device_trust(hash_token(token))
        return None
    return row


def _request_device_trust_token(body: dict | None = None) -> str:
    payload = body if isinstance(body, dict) else {}
    header = (
        request.headers.get('X-Device-Trust')
        or request.headers.get('X-Mfa-Trust')
        or ''
    ).strip()
    return str(
        payload.get('deviceTrustToken')
        or payload.get('device_trust_token')
        or payload.get('mfaTrustToken')
        or header
        or ''
    ).strip()


def _login_with_optional_trust(row: dict, *, trust_token: str = '') -> tuple | None:
    """If a valid (unexpired) 15-day trust token is present, issue a session (no OTP).

    last_seen_at updates for audit only — expires_at stays fixed so every user
    must enter a fresh login code again after 15 days.
    """
    trust = _device_trust_row(trust_token)
    if trust is None:
        return None
    if int(trust.get('user_id') or 0) != int(row.get('id') or -1):
        return None
    trust_email = str(trust.get('email') or '').strip().lower()
    user_email = str(row.get('email') or '').strip().lower()
    if trust_email and user_email and trust_email != user_email:
        return None
    # Do not extend expires_at — 15-day window starts at MFA success only.
    trust['last_seen_at'] = _iso(_utcnow())
    try:
        farm_store.save_device_trust(trust)
    except Exception as exc:  # noqa: BLE001
        print(f'[auth] save_device_trust skipped: {exc}', flush=True)
    session = _issue_session(int(row['id']))
    return jsonify({
        'message': 'Signed in.',
        'user': _public_user(row),
        'session': session,
        'deviceTrust': {
            'token': trust_token,
            'expiresAt': trust.get('expires_at'),
            'intervalDays': _MFA_TRUST_DAYS,
        },
        'mfaIntervalDays': _MFA_TRUST_DAYS,
        'mfaSkipped': True,
    })


def _session_user_from_token(token: str) -> dict | None:
    if not token:
        return None
    session = farm_store.get_session(hash_token(token))
    if session is None:
        return None
    now = _utcnow()
    try:
        if _parse_iso(str(session['expires_at'])) <= now:
            return None
        if _parse_iso(str(session['last_seen_at'])) + timedelta(seconds=_SESSION_IDLE) <= now:
            return None
    except Exception:
        return None
    user = farm_store.get_user_by_id(int(session['user_id']))
    if user is None:
        return None
    # Drop sessions for non-Gmail accounts (Yahoo/Outlook/etc. cannot stay signed in).
    if not _email_allowed_for_system(str(user.get('email') or '')):
        farm_store.delete_session(hash_token(token))
        return None
    session['last_seen_at'] = _iso(now)
    try:
        farm_store.save_session(session)
    except Exception as exc:  # noqa: BLE001
        # Never fail /auth/me because Firestore blipped on last_seen.
        print(f'[auth] save_session skipped: {exc}', flush=True)
    user = _apply_effective_role(user)
    if bool(user.get('disabled')):
        farm_store.delete_session(hash_token(token))
        return None
    user['session_expires'] = session['expires_at']
    user['session_seen'] = session['last_seen_at']
    return user


def _session_user() -> dict | None:
    header = request.headers.get('Authorization', '')
    if not header.lower().startswith('bearer '):
        return None
    token = header.split(' ', 1)[1].strip()
    return _session_user_from_token(token)


def get_request_user():
    row = _session_user()
    return _public_user(row) if row else None


def get_user_from_authorization(authorization: str | None):
    header = (authorization or '').strip()
    if not header.lower().startswith('bearer '):
        return None
    token = header.split(' ', 1)[1].strip()
    row = _session_user_from_token(token)
    return _public_user(row) if row else None


def _revoke_sessions(user_id: int) -> None:
    farm_store.delete_sessions_for_user(user_id)
    # Password / admin changes also drop 15-day MFA device trusts.
    farm_store.delete_device_trusts_for_user(user_id)


def _smtp_send(host: str, user: str, password: str, message: EmailMessage) -> None:
    import ssl

    # Keep SMTP snappy so auth buttons are not blocked on mail RTT.
    smtp_timeout = int(os.environ.get('SMTP_TIMEOUT_SECONDS', '12') or '12')
    configured = int(os.environ.get('SMTP_PORT', '587') or '587')
    ports = [configured] + [port for port in (587, 465) if port != configured]
    last_error: Exception | None = None
    ctx = ssl.create_default_context()
    for port in ports:
        try:
            if port == 465:
                with smtplib.SMTP_SSL(
                    host,
                    port,
                    timeout=smtp_timeout,
                    context=ctx,
                    local_hostname='localhost',
                ) as smtp:
                    smtp.ehlo()
                    smtp.login(user, password)
                    smtp.send_message(message)
                return
            with smtplib.SMTP(
                host,
                port,
                timeout=smtp_timeout,
                local_hostname='localhost',
            ) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ctx)
                smtp.ehlo()
                smtp.login(user, password)
                smtp.send_message(message)
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    if last_error is not None:
        raise last_error


def _deliver_code(email: str, purpose: str, code: str) -> bool:
    """Send the 6-digit code to a real Gmail inbox. Returns True when SMTP accepted it."""
    _OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    safe = email.replace('@', '_at_').replace('.', '_')
    stamp = _utcnow().strftime('%Y%m%d%H%M%S%f')
    path = _OUTBOX_DIR / f'{stamp}-{safe}-{purpose}.txt'
    if purpose == 'reset':
        subject = 'Egg System password reset'
        action = 'reset your password'
    elif purpose == 'login':
        subject = 'Egg System sign-in code'
        action = 'finish signing in (2-step verification)'
    else:
        subject = 'Egg System verification code'
        action = 'finish registration'
    body = (
        f'To: {email}\n'
        f'Subject: {subject}\n\n'
        f'Your code is {code}\n'
        f'token={code}\n'
    )
    path.write_text(body, encoding='utf-8')
    if os.environ.get('AUTH_TESTING') == '1':
        print(f'[auth] verification code stored in outbox for {email}')
        return True
    host = os.environ.get('SMTP_HOST', '').strip()
    user = os.environ.get('SMTP_USER', '').strip()
    password = os.environ.get('SMTP_PASSWORD', '').replace(' ', '')
    sender = (os.environ.get('SMTP_FROM') or user).strip()
    if not (host and user and password and sender):
        print(f'[auth] SMTP not configured — code only in outbox for {email}')
        return False
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = email
    # Plain text only — no HTML multipart (Gmail / clients show this as-is).
    message.set_content(
        'Egg System\n\n'
        f'Your verification code is: {code}\n\n'
        f'Enter this 6-digit code in the app to {action}.\n'
        'It expires in one hour.\n\n'
        'If you did not request this, ignore this email.\n',
        subtype='plain',
        charset='utf-8',
    )
    try:
        _smtp_send(host, user, password, message)
        print(f'[auth] verification email sent to {email}')
        record_backend_email(
            email,
            event=purpose,
            first_seen_at=_iso(_utcnow()),
            last_seen_at=_iso(_utcnow()),
            attempt_count=1,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        print(f'[auth] SMTP send failed for {email}: {exc}')
        return False


def _send_otp_now(
    *,
    email: str,
    purpose: str,
    code: str,
    otp_channel: str,
    sms_phone: str | None,
    account_password: str | None,
) -> tuple[bool, bool, bool, str]:
    """Deliver one OTP. Returns (sms_ok, emailed, firebase_ok, sms_detail)."""
    sms_ok = False
    sms_detail = ''
    smtp_ok = False
    firebase_ok = False
    if otp_channel == 'sms':
        if sms_phone:
            sms_ok, sms_detail = philsms.send_otp(sms_phone, code, purpose=purpose)
        else:
            sms_detail = 'phone_required'
    else:
        smtp_ok = _deliver_code(email, purpose, code)
        if purpose == 'verify' and account_password:
            firebase_ok = send_firebase_email_verification(
                email,
                account_password,
            )
    emailed = smtp_ok or firebase_ok
    return sms_ok, emailed, firebase_ok, sms_detail


def _issue_code(
    user_id: int,
    email: str,
    purpose: str,
    *,
    replace: bool = True,
    account_password: str | None = None,
    phone: str | None = None,
    channel: str | None = None,
    defer_delivery: bool = False,
) -> tuple[str, bool, dict]:
    """Create a code and deliver by exactly one channel: gmail or sms.

    When defer_delivery=True (login MFA), the HTTP response returns immediately
    and SMS/email is sent on a background thread so the Login button is not stuck.
    """
    otp_channel = _normalize_otp_channel(channel)
    code = f'{secrets.randbelow(1_000_000):06d}'
    ttl = _RESET_TTL if purpose == 'reset' else _VERIFY_TTL
    expires = _iso(_utcnow() + timedelta(seconds=ttl))
    if replace:
        farm_store.delete_email_tokens_for_user(user_id, purpose)
    farm_store.save_email_token({
        'token_hash': hash_token(code),
        'user_id': int(user_id),
        'purpose': purpose,
        'expires_at': expires,
        'created_at': _iso(_utcnow()),
        'user_email': email.strip().lower(),
    })
    write_verification_record(email, code_hash=hash_token(code), expires_at=expires, purpose=purpose)

    sms_phone = philsms.normalize_ph_mobile(phone)

    if (
        defer_delivery
        and os.environ.get('AUTH_TESTING') != '1'
        and not (otp_channel == 'sms' and sms_phone is None)
    ):
        def _bg() -> None:
            try:
                sms_ok, emailed, firebase_ok, sms_detail = _send_otp_now(
                    email=email,
                    purpose=purpose,
                    code=code,
                    otp_channel=otp_channel,
                    sms_phone=sms_phone,
                    account_password=account_password,
                )
                delivered = sms_ok if otp_channel == 'sms' else emailed
                if not delivered:
                    print(
                        f'[auth] WARNING: deferred OTP failed for {email} '
                        f'(channel={otp_channel}, SMS={sms_ok}:{sms_detail}, '
                        f'email={emailed}, Firebase={firebase_ok}, purpose={purpose})',
                    )
                else:
                    print(
                        f'[auth] deferred OTP delivered for {email} '
                        f'(channel={otp_channel}, purpose={purpose})',
                    )
            except Exception as exc:  # noqa: BLE001
                print(f'[auth] deferred OTP crash for {email}: {exc}')

        threading.Thread(target=_bg, daemon=True, name=f'otp-{purpose}').start()
        return code, True, {
            'emailSent': otp_channel != 'sms',
            'smsSent': otp_channel == 'sms',
            'phoneMasked': philsms.mask_ph_mobile(sms_phone),
            'otpChannel': otp_channel,
            'smsDetail': None,
            'otpDeliveryPending': True,
        }

    sms_ok, emailed, firebase_ok, sms_detail = _send_otp_now(
        email=email,
        purpose=purpose,
        code=code,
        otp_channel=otp_channel,
        sms_phone=sms_phone,
        account_password=account_password,
    )
    delivered = sms_ok if otp_channel == 'sms' else emailed
    meta = {
        'emailSent': emailed,
        'smsSent': sms_ok,
        'phoneMasked': philsms.mask_ph_mobile(sms_phone),
        'otpChannel': otp_channel,
        'smsDetail': sms_detail or None,
        'otpDeliveryPending': False,
    }
    if not delivered and purpose in ('verify', 'login', 'reset'):
        print(
            f'[auth] WARNING: no OTP reached {email} '
            f'(channel={otp_channel}, SMS={sms_ok}:{sms_detail}, '
            f'email={emailed}, Firebase={firebase_ok}, purpose={purpose})',
        )
    return code, delivered, meta


def _start_login_mfa(row: dict, *, account_password: str | None = None) -> tuple:
    """Password/Google step OK — require OTP on the user's registered channel."""
    del account_password  # login MFA never sends Firebase signup links
    email = str(row.get('email') or '').strip().lower()
    channel = _user_otp_channel(row)
    phone = _user_phone(row)
    if channel == 'sms' and phone is None:
        return _json_error(
            'Password OK, but this SMS account has no Philippine mobile. '
            'Ask admin to add 09XXXXXXXXX, then try again.',
            503,
            'phone_required',
            mfaRequired=True,
            email=email,
            otpChannel=channel,
        )
    # Defer SMS/email so Login returns MFA UI immediately.
    code, _delivered, meta = _issue_code(
        int(row['id']),
        email,
        'login',
        account_password=None,
        phone=phone,
        channel=channel,
        defer_delivery=True,
    )
    extra = {
        **meta,
        'mfaRequired': True,
        'email': email,
        'otpChannel': channel,
    }
    if (
        os.environ.get('AUTH_TESTING') == '1'
        or os.environ.get('AUTH_EXPOSE_CODES', '').strip() == '1'
    ):
        extra['verificationCode'] = code

    if channel == 'sms':
        dest = meta.get('phoneMasked') or 'your phone'
        prompt = (
            f'Enter the 6-digit code sent by SMS to {dest}. '
            f'This device will stay trusted for {_MFA_TRUST_DAYS} days.'
        )
    else:
        prompt = (
            f'Enter the 6-digit code sent to {email}. '
            f'This device will stay trusted for {_MFA_TRUST_DAYS} days.'
        )
    return _json_error(
        prompt,
        403,
        'mfa_required',
        mfaIntervalDays=_MFA_TRUST_DAYS,
        **extra,
    )


def _signup_mail_payload(
    message: str,
    code: str,
    emailed: bool,
    *,
    sms_sent: bool = False,
    phone_masked: str | None = None,
    otp_channel: str = 'gmail',
) -> dict:
    """OTP delivery receipt. Codes only echoed for tests / explicit debug."""
    payload: dict = {
        'message': message,
        'emailSent': emailed,
        'smsSent': sms_sent,
        'phoneMasked': phone_masked,
        'otpChannel': _normalize_otp_channel(otp_channel),
    }
    expose = (
        os.environ.get('AUTH_TESTING') == '1'
        or os.environ.get('AUTH_EXPOSE_CODES', '').strip() == '1'
    )
    if expose:
        payload['verificationCode'] = code
    return payload


def _json_error(message: str, status: int, code: str, **extra):
    payload = {'error': message, 'code': code}
    payload.update(extra)
    return jsonify(payload), status


def _password_policy(password: str) -> str | None:
    if len(password) < 8 or not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return 'Password must be at least 8 characters and include a letter and a number.'
    return None


def _role_from_request(body: dict, *, default: str = 'worker') -> str:
    role = str(body.get('role') or default).strip().lower()
    if role in ('worker', 'sales'):
        return role
    return default


def _merge_farm_payload(existing: dict | None, incoming: dict) -> dict:
    if not existing:
        return dict(incoming)
    merged = dict(existing)
    for key, value in incoming.items():
        if key in ('eggSales', 'movements', 'detectionRecords', 'deletedEggSaleIds'):
            continue
        merged[key] = value

    def _by_id(rows: list, id_key: str = 'id') -> dict[str, dict]:
        out: dict[str, dict] = {}
        for row in rows:
            if isinstance(row, dict):
                rid = str(row.get(id_key) or '').strip()
                if rid:
                    out[rid] = row
        return out

    def _id_set(raw) -> set[str]:
        if not isinstance(raw, list):
            return set()
        return {str(item).strip() for item in raw if str(item).strip()}

    deleted_ids = _id_set(existing.get('deletedEggSaleIds')) | _id_set(
        incoming.get('deletedEggSaleIds')
    )
    merged['deletedEggSaleIds'] = sorted(deleted_ids)[-500:]

    old_sales = existing.get('eggSales') if isinstance(existing.get('eggSales'), list) else []
    new_sales = incoming.get('eggSales') if isinstance(incoming.get('eggSales'), list) else []
    sales_map = _by_id([*old_sales, *new_sales])
    for sale_id in deleted_ids:
        sales_map.pop(sale_id, None)
    merged['eggSales'] = sorted(
        sales_map.values(),
        key=lambda row: str(row.get('createdAt') or ''),
        reverse=True,
    )

    old_moves = existing.get('movements') if isinstance(existing.get('movements'), list) else []
    new_moves = incoming.get('movements') if isinstance(incoming.get('movements'), list) else []
    move_map = _by_id([*old_moves, *new_moves])
    merged['movements'] = sorted(
        move_map.values(),
        key=lambda row: str(row.get('timestamp') or ''),
        reverse=True,
    )[:500]

    old_det = existing.get('detectionRecords') if isinstance(existing.get('detectionRecords'), list) else []
    new_det = incoming.get('detectionRecords') if isinstance(incoming.get('detectionRecords'), list) else []
    det_map = _by_id([*old_det, *new_det])
    merged['detectionRecords'] = list(det_map.values())[:400]

    old_ts = str(existing.get('updatedAt') or '')
    new_ts = str(incoming.get('updatedAt') or '')
    if new_ts >= old_ts and isinstance(incoming.get('inventory'), list):
        merged['inventory'] = incoming['inventory']
    elif isinstance(existing.get('inventory'), list):
        merged['inventory'] = existing['inventory']

    merged['updatedAt'] = max(old_ts, new_ts) or _iso(_utcnow())
    return merged


def put_shared_farm_snapshot(user_id: int, payload: dict) -> dict:
    _ = user_id
    existing = farm_store.load_farm_shared_decoded()
    merged = _merge_farm_payload(existing, payload)
    farm_store.save_farm_shared(merged, _iso(_utcnow()))
    return merged


def get_shared_farm_snapshot(user_id: int) -> dict | None:
    _ = user_id
    return farm_store.load_farm_shared_decoded()


def _find_token(token: str, purpose: str | None):
    if not token:
        return None
    token_row = farm_store.get_email_token(hash_token(token))
    if token_row is None:
        return None
    if purpose and str(token_row.get('purpose') or '') != purpose:
        return None
    try:
        if _parse_iso(str(token_row['expires_at'])) <= _utcnow():
            return None
    except Exception:
        return None
    user = farm_store.get_user_by_id(int(token_row['user_id']))
    if user is None:
        return None
    return token_row, user


def _consume_code(token: str, *, apply_pending: bool, sign_in: bool = False):
    # Login MFA uses purpose=login; signup uses verify. sign_in accepts both.
    found = None
    if sign_in:
        found = _find_token(token, 'login') or _find_token(token, 'verify')
    else:
        found = _find_token(token, 'verify')
    if found is None:
        return _json_error('That code is invalid or expired.', 400, 'invalid_token')
    token_row, user = found
    purpose = str(token_row.get('purpose') or '')
    if purpose == 'reset':
        return _json_error('That code is invalid or expired.', 400, 'invalid_token')
    if sign_in and purpose not in ('login', 'verify'):
        return _json_error('That code is invalid or expired.', 400, 'invalid_token')
    now = _iso(_utcnow())
    pending = user.get('pending_password_hash') if apply_pending else None
    updated = dict(user)
    updated['email_verified'] = True
    if pending:
        updated['password_hash'] = pending
        updated['pending_password_hash'] = ''
        updated['password_changed_at'] = now
    farm_store.save_user(updated)
    farm_store.delete_email_token(str(token_row['token_hash']))
    fresh = _user_by_email(user['email'])
    assert fresh is not None
    if not _email_allowed_for_system(str(fresh.get('email') or '')):
        return _json_error(
            'Only @gmail.com accounts can access the Egg System. '
            'Yahoo, Outlook, and other email providers are not allowed.',
            403,
            'gmail_required',
        )
    mark_email_verified(fresh['email'])
    _sync_profile(fresh)
    if sign_in:
        _clear_rate(str(fresh.get('email') or ''))
        session = _issue_session(int(fresh['id']))
        payload = {
            'message': (
                'Signed in.'
                if purpose == 'login'
                else 'Email verified.'
            ),
            'user': _public_user(fresh),
            'session': session,
            'mfaIntervalDays': _MFA_TRUST_DAYS,
        }
        # Successful sign-in code (login MFA or first verify) trusts this device
        # for 15 days so the next password login can skip OTP.
        if purpose in ('login', 'verify'):
            try:
                payload['deviceTrust'] = _issue_device_trust(
                    int(fresh['id']),
                    str(fresh.get('email') or ''),
                )
            except Exception as exc:  # noqa: BLE001
                # Never block sign-in if Firestore trust write fails.
                print(f'[auth] device trust skipped: {exc}', flush=True)
        return jsonify(payload)
    return jsonify({'message': 'Email verified.'})


def init_auth(app: Flask) -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    if os.environ.get('AUTH_TESTING') != '1':
        # Accounts + farm ledger must live in Firebase — no SQLite / memory fallback.
        farm_store.require_firebase_ready()
        # Mirror seed Gmail accounts into Firebase Auth so console shows them.
        # Skip quietly on Auth quota / network errors so live CAM stays up.
        for env_email, env_pass in (
            ('AUTH_ADMIN_EMAIL', 'AUTH_ADMIN_PASSWORD'),
            ('AUTH_WORKER_EMAIL', 'AUTH_WORKER_PASSWORD'),
            ('AUTH_SALES_EMAIL', 'AUTH_SALES_PASSWORD'),
        ):
            em = (os.environ.get(env_email) or '').strip()
            pw = (os.environ.get(env_pass) or '').strip()
            if em and pw and _is_real_gmail(em):
                try:
                    ensure_firebase_email_user(em, pw)
                except Exception as exc:  # noqa: BLE001
                    print(f'[auth] seed Auth skip {em}: {exc}', flush=True)
    _seed()
    _purge_legacy_sqlite()
    _reconcile_account_roles()
    if farm_store.firestore_enabled():
        print(
            f'[auth] Storage: Firebase Firestore | sole admin: {_sole_admin_email()}'
        )
    else:
        print('[auth] Storage backend: in-memory (AUTH_TESTING only)')
    if os.environ.get('AUTH_TESTING') != '1':
        sync_mail_config()

    @app.get('/auth/health')
    def auth_health():
        smtp_ready = bool(
            os.environ.get('SMTP_HOST', '').strip()
            and os.environ.get('SMTP_USER', '').strip()
            and os.environ.get('SMTP_PASSWORD', '').replace(' ', '')
        )
        return jsonify({
            'ok': True,
            'service': 'egg-system-auth',
            'storage': 'firestore' if farm_store.firestore_enabled() else 'memory',
            'sqlite': False,
            'soleAdmin': _sole_admin_email(),
            'otp': {
                'gmailSmtpConfigured': smtp_ready,
                'primaryChannel': 'gmail',
                **_philsms_otp_payload(),
                'channels': ['gmail', 'sms'],
                'dualChannel': False,
            },
        })

    @app.post('/auth/signup')
    def signup():
        body = request.get_json(silent=True) or {}
        name = str(body.get('name') or '').strip()
        email = str(body.get('email') or '').strip().lower()
        password = str(body.get('password') or '')
        role = _role_from_request(body)
        if not name or '@' not in email:
            return _json_error('Enter a name and email.', 400, 'invalid_request')
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        policy = _password_policy(password)
        if policy:
            return _json_error(policy, 400, 'weak_password')
        existing = _user_by_email(email)
        now = _iso(_utcnow())
        if existing is None:
            row = farm_store.save_user({
                'id': farm_store.stable_user_id(email),
                'email': email,
                'name': name,
                'role': _effective_role(email, role),
                'otp_channel': 'gmail',
                'password_hash': _hash_password(password),
                'pending_password_hash': '',
                'email_verified': False,
                'assigned_zone': 'Farm',
                'created_at': now,
                'password_changed_at': '',
            })
            code, delivered, meta = _issue_code(
                int(row['id']),
                email,
                'verify',
                account_password=password,
                phone=_user_phone(row),
                channel='gmail',
            )
            ensure_firebase_email_user(email, password)
            _sync_profile(row)
            if not delivered:
                return _json_error(
                    'Account saved, but we could not email your verification code. '
                    'Fix SMTP, then tap Resend.',
                    503,
                    'otp_delivery_failed',
                    **meta,
                )
            return jsonify(_signup_mail_payload(
                'Account created. Enter the 6-digit code we emailed to your Gmail.',
                code,
                bool(meta.get('emailSent')),
                sms_sent=bool(meta.get('smsSent')),
                phone_masked=meta.get('phoneMasked'),
                otp_channel='gmail',
            )), 201
        if not existing.get('email_verified'):
            updated = dict(existing)
            updated['name'] = name
            # Keep assigned role (admin create) unless this is the sole admin Gmail.
            updated['role'] = _effective_role(
                email,
                'admin' if _is_sole_admin_email(email) else (existing.get('role') or role),
            )
            password_matches = _password_ok(
                password, str(existing.get('password_hash') or ''),
            )
            if not password_matches:
                updated['password_hash'] = _hash_password(password)
            farm_store.save_user(updated)
            ensure_firebase_email_user(email, password)
            channel = _user_otp_channel(updated)
            # Same password as admin-created account → keep existing codes valid
            # (admin may have already shared the authentication code).
            code, delivered, meta = _issue_code(
                int(existing['id']),
                email,
                'verify',
                replace=not password_matches,
                account_password=password if channel == 'gmail' else None,
                phone=_user_phone(updated),
                channel=channel,
            )
            if not delivered:
                fail_msg = (
                    'Could not SMS your verification code. '
                    + _sms_delivery_help(meta.get('smsDetail'))
                    + ' Then tap Resend.'
                    if channel == 'sms'
                    else 'Could not email your verification code. Fix SMTP, then tap Resend.'
                )
                return _json_error(
                    fail_msg,
                    503,
                    'otp_delivery_failed',
                    verificationCode=code if (
                        os.environ.get('AUTH_TESTING') == '1'
                        or os.environ.get('AUTH_EXPOSE_CODES', '').strip() == '1'
                    ) else None,
                    **meta,
                )
            if channel == 'sms':
                dest = meta.get('phoneMasked') or 'your phone'
                finish_msg = (
                    f'Enter the 6-digit authentication code from SMS ({dest}) '
                    'to finish registering.'
                )
            else:
                finish_msg = (
                    'Enter the 6-digit authentication code from Gmail to finish registering.'
                )
            return jsonify(_signup_mail_payload(
                finish_msg,
                code,
                bool(meta.get('emailSent')),
                sms_sent=bool(meta.get('smsSent')),
                phone_masked=meta.get('phoneMasked'),
                otp_channel=channel,
            )), 200
        if _password_ok(password, str(existing.get('password_hash') or '')):
            # Same password on signup = sign-in attempt — MFA unless device trusted.
            existing = _apply_effective_role(existing)
            assert existing is not None
            if bool(existing.get('disabled')):
                return _json_error(
                    'This account has been disabled. Contact the farm admin.',
                    403,
                    'account_disabled',
                )
            trusted = _login_with_optional_trust(
                existing,
                trust_token=_request_device_trust_token(body),
            )
            if trusted is not None:
                return trusted
            return _start_login_mfa(existing, account_password=password)
        updated = dict(existing)
        updated['pending_password_hash'] = _hash_password(password)
        farm_store.save_user(updated)
        channel = _user_otp_channel(updated)
        code, delivered, meta = _issue_code(
            int(existing['id']),
            email,
            'verify',
            account_password=password if channel == 'gmail' else None,
            phone=_user_phone(updated),
            channel=channel,
        )
        if not delivered:
            fail_msg = (
                'Could not SMS your verification code. '
                + _sms_delivery_help(meta.get('smsDetail'))
                + ' Then tap Resend.'
                if channel == 'sms'
                else 'Could not email your verification code. Fix SMTP, then tap Resend.'
            )
            return _json_error(
                fail_msg,
                503,
                'otp_delivery_failed',
                **meta,
            )
        if channel == 'sms':
            dest = meta.get('phoneMasked') or 'your phone'
            confirm_msg = f'Confirm the code we sent by SMS to {dest} to update this account.'
        else:
            confirm_msg = 'Confirm the code we emailed to your Gmail to update this account.'
        return jsonify(_signup_mail_payload(
            confirm_msg,
            code,
            bool(meta.get('emailSent')),
            sms_sent=bool(meta.get('smsSent')),
            phone_masked=meta.get('phoneMasked'),
            otp_channel=channel,
        )), 200

    @app.post('/auth/login')
    def login():
        body = request.get_json(silent=True) or {}
        email = str(body.get('email') or '').strip().lower()
        password = str(body.get('password') or '')
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        # Only failed passwords count toward 429 — not every click / restart blip.
        if _rate_limited(email):
            return _json_error('Too many sign-in attempts. Try again later.', 429, 'rate_limited')
        row = _user_by_email(email)
        if row is None and firebase_password_ok(email, password):
            now = _iso(_utcnow())
            row = farm_store.save_user({
                'id': farm_store.stable_user_id(email),
                'email': email,
                'name': email.split('@')[0],
                'role': _effective_role(email, 'worker'),
                'password_hash': _hash_password(password),
                'pending_password_hash': '',
                'email_verified': True,
                'assigned_zone': 'Farm',
                'created_at': now,
                'password_changed_at': now,
            })
        if row is None or not _password_ok(password, str(row.get('password_hash') or '')):
            if row is not None and firebase_password_ok(email, password):
                # Firebase Auth accepted — sync farm hash so future logins match.
                row['password_hash'] = _hash_password(password)
                row['pending_password_hash'] = ''
                row['password_changed_at'] = _iso(_utcnow())
                farm_store.save_user(row)
            else:
                _note_login_failure(email)
                if _rate_limited(email):
                    return _json_error(
                        'Too many sign-in attempts. Try again later.',
                        429,
                        'rate_limited',
                    )
                return _json_error('Wrong email or password.', 401, 'invalid_credentials')
        row = _apply_effective_role(row)
        if bool(row.get('disabled')):
            return _json_error(
                'This account has been disabled. Contact the farm admin.',
                403,
                'account_disabled',
            )
        if not row.get('email_verified'):
            channel = _user_otp_channel(row)
            code, _delivered, meta = _issue_code(
                int(row['id']),
                email,
                'verify',
                replace=False,
                account_password=password if channel == 'gmail' else None,
                phone=_user_phone(row),
                channel=channel,
            )
            extra = dict(meta)
            if (
                os.environ.get('AUTH_TESTING') == '1'
                or os.environ.get('AUTH_EXPOSE_CODES', '').strip() == '1'
            ):
                extra['verificationCode'] = code
            verify_hint = (
                'Verify your account before signing in. Check SMS for the code.'
                if channel == 'sms'
                else 'Verify your account before signing in. Check Gmail for the code.'
            )
            return _json_error(
                verify_hint,
                403,
                'unverified_email',
                **extra,
            )
        # Step 2 of 2: channel MFA — skipped when this device is trusted (15 days).
        _clear_rate(email)
        trusted = _login_with_optional_trust(
            row,
            trust_token=_request_device_trust_token(body if isinstance(body, dict) else {}),
        )
        if trusted is not None:
            return trusted
        return _start_login_mfa(row, account_password=password)

    @app.post('/auth/verify-email')
    def verify_email():
        body = request.get_json(silent=True) or {}
        token = str(body.get('token') or body.get('code') or '').strip()
        return _consume_code(token, apply_pending=True)

    @app.post('/auth/verify-login')
    def verify_login():
        body = request.get_json(silent=True) or {}
        token = str(body.get('token') or body.get('code') or '').strip()
        return _consume_code(token, apply_pending=True, sign_in=True)

    @app.post('/auth/resend-verification')
    def resend_verification():
        body = request.get_json(silent=True) or {}
        email = str(body.get('email') or '').strip().lower()
        password = str(body.get('password') or '')
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        row = _user_by_email(email)
        if row is None:
            return jsonify({
                'message': 'If the account exists, a new code was sent to Gmail.',
                'emailSent': True,
            })
        # Unverified signup → verify code. Verified account → login MFA code.
        purpose = 'verify' if not row.get('email_verified') else 'login'
        channel = _user_otp_channel(row)
        code, delivered, meta = _issue_code(
            int(row['id']),
            email,
            purpose,
            account_password=(
                (password or None)
                if purpose == 'verify' and channel == 'gmail'
                else None
            ),
            phone=_user_phone(row),
            channel=channel,
            # Login MFA resend must not block the Resend button on SMTP/SMS.
            defer_delivery=(purpose == 'login'),
        )
        if not delivered and purpose != 'login':
            fail_msg = (
                'Could not SMS your code. '
                + _sms_delivery_help(meta.get('smsDetail'))
                if channel == 'sms'
                else 'Could not email your code. Try again in a minute.'
            )
            return _json_error(
                fail_msg,
                503,
                'otp_delivery_failed',
                **meta,
            )
        if channel == 'sms':
            dest = meta.get('phoneMasked') or 'your phone'
            msg = (
                f'A new verification code was sent by SMS to {dest}.'
                if purpose == 'verify'
                else f'A new sign-in code was sent by SMS to {dest}.'
            )
        else:
            msg = (
                'A new verification code was sent to your Gmail.'
                if purpose == 'verify'
                else 'A new sign-in code was sent to your Gmail.'
            )
        payload = _signup_mail_payload(
            msg,
            code,
            bool(meta.get('emailSent')),
            sms_sent=bool(meta.get('smsSent')),
            phone_masked=meta.get('phoneMasked'),
            otp_channel=channel,
        )
        if purpose == 'login':
            payload['mfaRequired'] = True
        return jsonify(payload)

    @app.post('/auth/confirm-firebase-email')
    def confirm_firebase_email():
        """After the user opens Firebase's Gmail verification link, sync farm account."""
        body = request.get_json(silent=True) or {}
        email = str(body.get('email') or '').strip().lower()
        password = str(body.get('password') or '')
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        if not password:
            return _json_error('Password is required.', 400, 'invalid_request')
        row = _user_by_email(email)
        if row is None:
            return _json_error('Account not found.', 404, 'not_found')
        if row.get('email_verified'):
            # Already verified — treat as login; MFA unless this device is trusted.
            trusted = _login_with_optional_trust(
                row,
                trust_token=_request_device_trust_token(body),
            )
            if trusted is not None:
                return trusted
            return _start_login_mfa(row, account_password=password)
        if not firebase_email_is_verified(email, password):
            return _json_error(
                'Open the verification link in your Gmail first, then try again.',
                403,
                'firebase_unverified',
            )
        now = _iso(_utcnow())
        updated = dict(row)
        updated['email_verified'] = True
        pending = str(updated.get('pending_password_hash') or '')
        if pending:
            updated['password_hash'] = pending
            updated['pending_password_hash'] = ''
            updated['password_changed_at'] = now
        farm_store.save_user(updated)
        mark_email_verified(email)
        fresh = _user_by_email(email)
        assert fresh is not None
        # First-time Firebase verify still needs login MFA before a session.
        return _start_login_mfa(fresh, account_password=password)

    @app.get('/auth/code-hint')
    def code_hint():
        """Landing page after Firebase email link — shows the 6-digit code."""
        code = str(request.args.get('c') or '').strip()
        digits = ''.join(ch for ch in code if ch.isdigit())[:6]
        if len(digits) != 6:
            return (
                '<!doctype html><html><body style="font-family:sans-serif">'
                '<h2>Egg System</h2><p>Open the app and enter the code from your Gmail.'
                '</p></body></html>'
            ), 200, {'Content-Type': 'text/html; charset=utf-8'}
        html = (
            '<!doctype html><html><body style="font-family:Arial,sans-serif;'
            'text-align:center;padding:48px">'
            '<h2>Egg System</h2>'
            '<p>Your verification code is</p>'
            f'<p style="font-size:36px;letter-spacing:8px;font-weight:700">{digits}</p>'
            '<p>Enter this code in the Egg System app.</p>'
            '</body></html>'
        )
        return html, 200, {'Content-Type': 'text/html; charset=utf-8'}

    @app.post('/auth/forgot-password')
    def forgot_password():
        body = request.get_json(silent=True) or {}
        email = str(body.get('email') or '').strip().lower()
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        row = _user_by_email(email)
        if row is not None:
            _issue_code(
                int(row['id']),
                email,
                'reset',
                phone=_user_phone(row),
                channel=_user_otp_channel(row),
            )
        return jsonify({'message': _FORGOT_MESSAGE})

    @app.post('/auth/reset-password')
    def reset_password():
        body = request.get_json(silent=True) or {}
        token = str(body.get('token') or '').strip()
        password = str(body.get('password') or '')
        policy = _password_policy(password)
        if policy:
            return _json_error(policy, 400, 'weak_password')
        found = _find_token(token, 'reset')
        if found is None:
            return _json_error('That code is invalid or expired.', 400, 'invalid_token')
        token_row, user = found
        now = _iso(_utcnow())
        updated = dict(user)
        updated['password_hash'] = _hash_password(password)
        updated['pending_password_hash'] = ''
        updated['password_changed_at'] = now
        farm_store.save_user(updated)
        farm_store.delete_email_token(str(token_row['token_hash']))
        _revoke_sessions(int(user['id']))
        return jsonify({'message': 'Password updated.'})

    @app.post('/auth/change-password')
    def change_password():
        body = request.get_json(silent=True) or {}
        current = str(body.get('currentPassword') or '')
        new_password = str(body.get('newPassword') or '')
        policy = _password_policy(new_password)
        if policy:
            return _json_error(policy, 400, 'weak_password')
        row = _session_user()
        if row is None:
            return _json_error('Sign in again.', 401, 'unauthorized')
        if not _password_ok(current, str(row.get('password_hash') or '')):
            return _json_error('Current password is wrong.', 401, 'invalid_credentials')
        now = _iso(_utcnow())
        updated = dict(row)
        updated['password_hash'] = _hash_password(new_password)
        updated['password_changed_at'] = now
        farm_store.save_user(updated)
        fresh = _user_by_email(row['email'])
        assert fresh is not None
        return jsonify({'message': 'Password updated.', 'user': _public_user(fresh)})

    @app.get('/auth/me')
    def me():
        row = _session_user()
        if row is None:
            return _json_error('Sign in again.', 401, 'unauthorized')
        header = request.headers.get('Authorization', '')
        token = header.split(' ', 1)[1].strip() if ' ' in header else ''
        return jsonify({
            'user': _public_user(row),
            'session': {
                'token': token,
                'expiresAt': row.get('session_expires'),
                'idleTimeoutSeconds': _SESSION_IDLE,
            },
        })

    @app.post('/auth/update-phone')
    def update_phone():
        """Signed-in user sets mobile and/or OTP channel (gmail | sms)."""
        row = _session_user()
        if row is None:
            return _json_error('Sign in again.', 401, 'unauthorized')
        body = request.get_json(silent=True) or {}
        updated = dict(row)
        changed = False
        if 'phone' in body or 'mobile' in body:
            raw_phone = str(body.get('phone') or body.get('mobile') or '').strip()
            if not raw_phone:
                updated['phone'] = ''
                changed = True
            else:
                phone = philsms.normalize_ph_mobile(raw_phone)
                if phone is None:
                    return _json_error(
                        'Enter a valid Philippine mobile (09XXXXXXXXX).',
                        400,
                        'invalid_phone',
                    )
                if phone != _user_phone(updated):
                    updated['phone'] = phone
                    changed = True
        if 'otpChannel' in body or 'channel' in body:
            channel = _normalize_otp_channel(
                body.get('otpChannel') or body.get('channel'),
            )
            if channel == 'sms' and _user_phone(updated) is None:
                return _json_error(
                    'Add a Philippine mobile (09XXXXXXXXX) before choosing SMS codes.',
                    400,
                    'phone_required',
                )
            if channel == 'sms' and not philsms.is_configured():
                return _json_error(
                    philsms.setup_hint('not_configured'),
                    503,
                    'otp_delivery_failed',
                    **_philsms_otp_payload(),
                )
            if _user_otp_channel(updated) != channel:
                updated['otp_channel'] = channel
                changed = True
        if not changed:
            return jsonify({
                'message': 'No changes.',
                'user': _public_user(updated),
            })
        farm_store.save_user(updated)
        fresh = _user_by_email(str(row.get('email') or '')) or updated
        _sync_profile(fresh)
        channel = _user_otp_channel(fresh)
        phone_masked = philsms.mask_ph_mobile(_user_phone(fresh))
        if channel == 'sms':
            msg = (
                f'Sign-in codes will be sent by SMS'
                f'{f" to {phone_masked}" if phone_masked else ""}.'
            )
        else:
            msg = 'Sign-in codes will be sent to your Gmail.'
        return jsonify({
            'message': msg,
            'user': _public_user(fresh),
        })

    @app.post('/auth/admin/philsms-test')
    def admin_philsms_test():
        """Sole admin: send a one-shot test OTP SMS to confirm Sender ID setup."""
        admin, err = _require_admin_session()
        if err is not None:
            return err
        body = request.get_json(silent=True) or {}
        phone = philsms.normalize_ph_mobile(
            str(body.get('phone') or body.get('mobile') or '')
            or _user_phone(admin)
            or os.environ.get('AUTH_ADMIN_PHONE', ''),
        )
        if phone is None:
            return _json_error(
                'Add a Philippine mobile (09XXXXXXXXX) on your profile, '
                'or set AUTH_ADMIN_PHONE in backend/.env.',
                400,
                'phone_required',
                **_philsms_otp_payload(),
            )
        if not philsms.is_configured():
            return _json_error(
                philsms.setup_hint('not_configured'),
                503,
                'otp_delivery_failed',
                **_philsms_otp_payload(),
            )
        code = f'{secrets.randbelow(1_000_000):06d}'
        ok, detail = philsms.send_otp(phone, code, purpose='login')
        payload = _philsms_otp_payload()
        if not ok:
            return _json_error(
                'Test SMS failed. ' + _sms_delivery_help(detail),
                503,
                'otp_delivery_failed',
                **payload,
            )
        return jsonify({
            'message': (
                f'Test SMS sent to {philsms.mask_ph_mobile(phone)}. '
                f'If it arrives, Sender ID "{philsms._sender_id()}" is ready.'
            ),
            'phoneMasked': philsms.mask_ph_mobile(phone),
            **payload,
        })

    @app.get('/auth/users')
    def list_accounts():
        """Admin-only directory of real Gmail farm accounts."""
        _admin, err = _require_admin_session()
        if err is not None:
            return err
        users = []
        for item in farm_store.list_users():
            email = str(item.get('email') or '').strip().lower()
            if not _is_real_gmail(email):
                continue
            users.append(_public_user(_apply_effective_role(item)))
        users.sort(
            key=lambda u: (
                {'admin': 0, 'worker': 1, 'sales': 2}.get(str(u.get('role')), 9),
                str(u.get('name') or '').lower(),
                str(u.get('email') or '').lower(),
            )
        )
        return jsonify({'users': users, 'count': len(users)})

    @app.post('/auth/admin/create-user')
    def admin_create_user():
        """Sole admin creates a worker/seller; OTP goes by Gmail or SMS channel."""
        _admin, err = _require_admin_session()
        if err is not None:
            return err

        body = request.get_json(silent=True) or {}
        name = str(body.get('name') or '').strip()
        email = str(body.get('email') or '').strip().lower()
        password = str(body.get('password') or '')
        phone = philsms.normalize_ph_mobile(
            str(body.get('phone') or body.get('mobile') or ''),
        )
        otp_channel = _normalize_otp_channel(
            body.get('otpChannel') or body.get('channel'),
        )
        role = _role_from_request(body, default='worker')
        if role not in ('worker', 'sales'):
            role = 'worker'
        if _is_sole_admin_email(email):
            return _json_error(
                'That Gmail is reserved for the farm admin account.',
                400,
                'admin_reserved',
            )
        if not name or '@' not in email:
            return _json_error('Enter a name and Gmail.', 400, 'invalid_request')
        if otp_channel == 'sms' and phone is None:
            return _json_error(
                'SMS registration requires a Philippine mobile (09XXXXXXXXX).',
                400,
                'phone_required',
            )
        if otp_channel == 'sms':
            snap = philsms.status_snapshot()
            if not philsms.is_configured():
                return _json_error(
                    philsms.setup_hint('not_configured'),
                    503,
                    'otp_delivery_failed',
                    **_philsms_otp_payload(),
                )
            if snap.get('senderAuthorized') is False:
                return _json_error(
                    philsms.setup_hint(str(snap.get('lastDetail') or '')),
                    503,
                    'otp_delivery_failed',
                    **_philsms_otp_payload(),
                )
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        policy = _password_policy(password)
        if policy:
            return _json_error(policy, 400, 'weak_password')

        existing = _user_by_email(email)
        now = _iso(_utcnow())
        if existing is not None and existing.get('email_verified'):
            # Keep role / phone / channel aligned if admin re-creates a verified account.
            updated = dict(existing)
            changed = False
            if str(existing.get('role') or '') != role:
                updated['role'] = role
                changed = True
            if name and name != str(existing.get('name') or ''):
                updated['name'] = name
                changed = True
            if phone != _user_phone(existing):
                updated['phone'] = phone
                changed = True
            if _user_otp_channel(existing) != otp_channel:
                updated['otp_channel'] = otp_channel
                changed = True
            if changed:
                farm_store.save_user(updated)
                existing = _user_by_email(email)
            return jsonify({
                'message': (
                    f'That Gmail is already registered as {existing.get("role")}. '
                    'They can sign in with their password.'
                ),
                'emailSent': False,
                'smsSent': False,
                'otpChannel': _user_otp_channel(existing),
                'alreadyRegistered': True,
                'user': _public_user(existing),
            }), 200

        if existing is None:
            row = farm_store.save_user({
                'id': farm_store.stable_user_id(email),
                'email': email,
                'name': name,
                'role': role,
                'phone': phone,
                'otp_channel': otp_channel,
                'password_hash': _hash_password(password),
                'pending_password_hash': '',
                'email_verified': False,
                'disabled': False,
                'assigned_zone': 'Farm',
                'created_at': now,
                'password_changed_at': '',
            })
        else:
            row = dict(existing)
            row['name'] = name
            row['role'] = role
            row['phone'] = phone
            row['otp_channel'] = otp_channel
            row['password_hash'] = _hash_password(password)
            row['pending_password_hash'] = ''
            row['email_verified'] = False
            row['disabled'] = bool(row.get('disabled'))
            farm_store.save_user(row)

        ensure_firebase_email_user(email, password)
        _sync_profile(row)
        code, delivered, meta = _issue_code(
            int(row['id']),
            email,
            'verify',
            account_password=password if otp_channel == 'gmail' else None,
            phone=phone,
            channel=otp_channel,
        )
        role_label = 'seller' if role == 'sales' else 'worker'
        if delivered and otp_channel == 'sms':
            dest = meta.get('phoneMasked') or 'their phone'
            message = (
                f'{role_label.capitalize()} account created for {email}. '
                f'A verification code was sent by SMS to {dest}. '
                f'They Sign in with this password, then enter the code to finish registering.'
            )
        elif delivered:
            message = (
                f'{role_label.capitalize()} account created for {email}. '
                f'A verification code was emailed to that Gmail. '
                f'They Sign in with this password, then enter the code to finish registering.'
            )
        elif otp_channel == 'sms':
            message = (
                f'{role_label.capitalize()} account created for {email}, but SMS '
                f'could not be delivered. {_sms_delivery_help(meta.get("smsDetail"))} '
                f'Share the authentication code below — they Sign in, then enter it '
                f'to finish registering.'
            )
        else:
            message = (
                f'{role_label.capitalize()} account created for {email}, but the email '
                f'could not be delivered. Share the authentication code below — they Sign in, '
                f'then enter it to finish registering.'
            )
        return jsonify({
            'message': message,
            'emailSent': bool(meta.get('emailSent')),
            'smsSent': bool(meta.get('smsSent')),
            'phoneMasked': meta.get('phoneMasked'),
            'otpChannel': otp_channel,
            'verificationCode': code,
            'alreadyRegistered': False,
            'user': _public_user(row),
        }), 201

    @app.post('/auth/admin/update-user')
    def admin_update_user():
        """Sole admin: change worker/seller role and/or disable the account."""
        _admin, err = _require_admin_session()
        if err is not None:
            return err
        body = request.get_json(silent=True) or {}
        email = str(body.get('email') or '').strip().lower()
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        if _is_sole_admin_email(email):
            return _json_error(
                'The farm admin account cannot be disabled or reassigned.',
                400,
                'admin_protected',
            )
        row = _user_by_email(email)
        if row is None:
            return _json_error('Account not found.', 404, 'not_found')
        updated = dict(row)
        changed = False
        if 'role' in body:
            role = str(body.get('role') or '').strip().lower()
            if role not in ('worker', 'sales'):
                return _json_error(
                    'Role must be worker or seller (sales).',
                    400,
                    'invalid_role',
                )
            if str(updated.get('role') or '') != role:
                updated['role'] = role
                changed = True
        if 'disabled' in body:
            disabled = bool(body.get('disabled'))
            if bool(updated.get('disabled')) != disabled:
                updated['disabled'] = disabled
                changed = True
                if disabled:
                    farm_store.delete_sessions_for_user(int(updated['id']))
        if 'phone' in body or 'mobile' in body:
            phone = philsms.normalize_ph_mobile(
                str(body.get('phone') or body.get('mobile') or ''),
            )
            if phone is None and str(body.get('phone') or body.get('mobile') or '').strip():
                return _json_error(
                    'Enter a valid Philippine mobile (09XXXXXXXXX).',
                    400,
                    'invalid_phone',
                )
            if phone != _user_phone(updated):
                updated['phone'] = phone or ''
                changed = True
        if 'otpChannel' in body or 'channel' in body:
            channel = _normalize_otp_channel(
                body.get('otpChannel') or body.get('channel'),
            )
            if channel == 'sms' and _user_phone(updated) is None:
                return _json_error(
                    'Add a Philippine mobile before switching this account to SMS codes.',
                    400,
                    'phone_required',
                )
            if _user_otp_channel(updated) != channel:
                updated['otp_channel'] = channel
                changed = True
        if not changed:
            return jsonify({
                'message': 'No changes.',
                'user': _public_user(updated),
            })
        farm_store.save_user(updated)
        fresh = _apply_effective_role(_user_by_email(email) or updated)
        _sync_profile(fresh)
        action = []
        if 'role' in body:
            action.append(f"role={fresh.get('role')}")
        if 'disabled' in body:
            action.append('disabled' if fresh.get('disabled') else 'enabled')
        if 'phone' in body or 'mobile' in body:
            action.append(f"phone={fresh.get('phone') or 'cleared'}")
        if 'otpChannel' in body or 'channel' in body:
            action.append(f"otp={_user_otp_channel(fresh)}")
        return jsonify({
            'message': f'Updated {email} ({", ".join(action)}).',
            'user': _public_user(fresh),
        })

    @app.get('/auth/admin/backup')
    def admin_backup():
        """Sole admin: download farm ledger + staff accounts as a ZIP backup."""
        _admin, err = _require_admin_session()
        if err is not None:
            return err
        farm = farm_store.load_farm_shared_decoded() or {}
        if not isinstance(farm, dict):
            farm = {}
        users_out: list[dict] = []
        for row in farm_store.list_users():
            if not isinstance(row, dict):
                continue
            email = str(row.get('email') or '').strip().lower()
            if not email:
                continue
            users_out.append({
                'id': int(row.get('id') or farm_store.stable_user_id(email)),
                'email': email,
                'name': str(row.get('name') or ''),
                'role': str(row.get('role') or 'worker'),
                'phone': row.get('phone') or '',
                'otp_channel': _user_otp_channel(row),
                'password_hash': str(row.get('password_hash') or ''),
                'pending_password_hash': str(row.get('pending_password_hash') or ''),
                'email_verified': bool(row.get('email_verified')),
                'disabled': bool(row.get('disabled')),
                'assigned_zone': str(row.get('assigned_zone') or 'Farm'),
                'created_at': str(row.get('created_at') or ''),
                'password_changed_at': str(row.get('password_changed_at') or ''),
            })
        exported_at = _iso(_utcnow())
        payload = {
            'format': 'egg_system.farm_backup',
            'version': 1,
            'exportedAt': exported_at,
            'source': 'firestore' if farm_store.firestore_enabled() else 'memory',
            'farm': farm,
            'users': users_out,
        }
        stamp = exported_at.replace(':', '-').split('.')[0]
        zip_name = f'egg_system_backup_{stamp}.zip'
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                'farm_backup.json',
                json.dumps(payload, indent=2, ensure_ascii=False),
            )
            zf.writestr(
                'README.txt',
                (
                    'Egg System farm backup\n'
                    f'Exported: {exported_at}\n'
                    'Contents: farm_backup.json\n'
                    'Restore from Admin → Settings → Restore from file.\n'
                ),
            )
        data = buf.getvalue()
        return Response(
            data,
            mimetype='application/zip',
            headers={
                'Content-Disposition': f'attachment; filename="{zip_name}"',
                'Content-Length': str(len(data)),
                'Cache-Control': 'no-store',
            },
        )

    @app.post('/auth/admin/restore')
    def admin_restore():
        """Sole admin: replace farm ledger + upsert staff from a backup file."""
        _admin, err = _require_admin_session()
        if err is not None:
            return err
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return _json_error('Invalid backup payload.', 400, 'invalid_request')
        if str(body.get('format') or '') != 'egg_system.farm_backup':
            return _json_error(
                'Not an Egg System backup file.',
                400,
                'invalid_backup_format',
            )
        try:
            version = int(body.get('version') or 0)
        except (TypeError, ValueError):
            version = 0
        if version != 1:
            return _json_error(
                'Unsupported backup version (expected 1).',
                400,
                'invalid_backup_version',
            )
        farm = body.get('farm')
        if not isinstance(farm, dict):
            return _json_error('Backup is missing farm data.', 400, 'invalid_farm')
        users_in = body.get('users')
        if users_in is None:
            users_in = []
        if not isinstance(users_in, list):
            return _json_error('Backup users must be a list.', 400, 'invalid_users')

        farm_payload = dict(farm)
        farm_payload['updatedAt'] = _iso(_utcnow())
        try:
            farm_store.save_farm_shared(farm_payload, farm_payload['updatedAt'])
        except Exception as exc:  # noqa: BLE001
            return _json_error(
                str(exc) or 'Unable to replace farm ledger.',
                500,
                'farm_restore_failed',
            )

        admin_email = _sole_admin_email()
        upserted = 0
        saw_admin = False
        for raw in users_in:
            if not isinstance(raw, dict):
                continue
            email = str(raw.get('email') or '').strip().lower()
            if not email or '@' not in email:
                continue
            existing = farm_store.get_user_by_email(email) or {}
            role = str(raw.get('role') or existing.get('role') or 'worker').strip().lower()
            if role not in ('admin', 'worker', 'sales'):
                role = 'worker'
            if _is_sole_admin_email(email):
                role = 'admin'
                saw_admin = True
            elif role == 'admin':
                role = 'worker'
            row = {
                'id': int(
                    raw.get('id')
                    or existing.get('id')
                    or farm_store.stable_user_id(email)
                ),
                'email': email,
                'name': str(raw.get('name') or existing.get('name') or email.split('@')[0]),
                'role': role,
                'phone': philsms.normalize_ph_mobile(raw.get('phone')) or existing.get('phone') or '',
                'otp_channel': _normalize_otp_channel(
                    raw.get('otp_channel') or raw.get('otpChannel') or existing.get('otp_channel'),
                ),
                'password_hash': str(
                    raw.get('password_hash')
                    or existing.get('password_hash')
                    or '',
                ),
                'pending_password_hash': str(
                    raw.get('pending_password_hash')
                    or existing.get('pending_password_hash')
                    or '',
                ),
                'email_verified': bool(
                    raw.get('email_verified')
                    if 'email_verified' in raw
                    else existing.get('email_verified', True),
                ),
                'disabled': bool(raw.get('disabled')) if 'disabled' in raw else bool(existing.get('disabled')),
                'assigned_zone': str(
                    raw.get('assigned_zone') or existing.get('assigned_zone') or 'Farm',
                ),
                'created_at': str(
                    raw.get('created_at') or existing.get('created_at') or _iso(_utcnow()),
                ),
                'password_changed_at': str(
                    raw.get('password_changed_at')
                    or existing.get('password_changed_at')
                    or '',
                ),
            }
            if _is_sole_admin_email(email):
                row['disabled'] = False
            saved = farm_store.save_user(row)
            _sync_profile(saved)
            upserted += 1

        if not saw_admin:
            # Never leave the sole admin missing after restore.
            admin_row = farm_store.get_user_by_email(admin_email)
            if admin_row is not None:
                admin_row = dict(admin_row)
                admin_row['role'] = 'admin'
                admin_row['disabled'] = False
                farm_store.save_user(admin_row)
                _sync_profile(admin_row)

        _reconcile_account_roles()
        return jsonify({
            'ok': True,
            'farmApplied': True,
            'usersUpserted': upserted,
            'farm': farm_payload,
            'message': f'Restored farm ledger and upserted {upserted} staff account(s).',
        })

    @app.post('/auth/logout')
    def logout():
        header = request.headers.get('Authorization', '')
        token = header.split(' ', 1)[1].strip() if header.lower().startswith('bearer ') else ''
        if token:
            farm_store.delete_session(hash_token(token))
        return jsonify({'ok': True})

    @app.post('/auth/firebase-login')
    def firebase_login():
        body = request.get_json(silent=True) or {}
        record = lookup_firebase_id_token(str(body.get('idToken') or ''))
        if not record:
            return _json_error('Google sign-in was not accepted.', 401, 'invalid_credentials')
        email = str(record.get('email') or '').strip().lower()
        if not email:
            return _json_error('Google did not return an email.', 400, 'invalid_request')
        blocked = _require_gmail(email)
        if blocked is not None:
            return blocked
        requested = str(body.get('role') or 'worker').strip().lower()
        requested = requested if body.get('setRole') and requested in ('worker', 'sales') else 'worker'
        name = str(record.get('displayName') or email.split('@')[0])
        row = _user_by_email(email)
        now = _iso(_utcnow())
        if row is None:
            row = farm_store.save_user({
                'id': farm_store.stable_user_id(email),
                'email': email,
                'name': name,
                'role': _effective_role(email, requested),
                'password_hash': _hash_password(secrets.token_urlsafe(24)),
                'pending_password_hash': '',
                'email_verified': True,
                'assigned_zone': 'Farm',
                'created_at': now,
                'password_changed_at': '',
            })
        else:
            row = _apply_effective_role(row)
        if bool(row.get('disabled')):
            return _json_error(
                'This account has been disabled. Contact the farm admin.',
                403,
                'account_disabled',
            )
        # Google sign-in still needs MFA unless this device is trusted (15 days).
        trusted = _login_with_optional_trust(
            row,
            trust_token=_request_device_trust_token(body),
        )
        if trusted is not None:
            return trusted
        return _start_login_mfa(row)

    @app.put('/farm/snapshot')
    def save_farm_snapshot():
        row_user = get_user_from_authorization(request.headers.get('Authorization'))
        if row_user is None:
            return _json_error('Sign in again.', 401, 'unauthorized')
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return _json_error('Invalid farm snapshot.', 400, 'invalid_request')
        try:
            merged = put_shared_farm_snapshot(int(row_user['id']), payload)
        except Exception as exc:  # noqa: BLE001
            return _json_error(str(exc) or 'Unable to save farm.', 500, 'farm_save_failed')
        return jsonify({'ok': True, 'snapshot': merged})

    @app.get('/farm/snapshot')
    def load_farm_snapshot():
        row_user = get_user_from_authorization(request.headers.get('Authorization'))
        if row_user is None:
            return _json_error('Sign in again.', 401, 'unauthorized')
        shared = get_shared_farm_snapshot(int(row_user['id']))
        if shared is None:
            return jsonify({'snapshot': None}), 404
        return jsonify({'snapshot': shared})
