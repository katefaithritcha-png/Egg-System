import json
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ['AUTH_PBKDF2_ITERATIONS'] = '12000'
os.environ['AUTH_TESTING'] = '1'
os.environ['AUTH_ADMIN_PASSWORD'] = 'AdminPass1'
os.environ['AUTH_WORKER_PASSWORD'] = 'WorkerPass1'
os.environ['AUTH_SESSION_TTL_SECONDS'] = '3600'
os.environ['AUTH_SESSION_IDLE_SECONDS'] = '1800'
os.environ['AUTH_VERIFY_TTL_SECONDS'] = '3600'
os.environ['AUTH_RESET_TTL_SECONDS'] = '3600'
os.environ.pop('SMTP_HOST', None)

_TEMP_DIR = tempfile.TemporaryDirectory()
os.environ['AUTH_DATA_DIR'] = _TEMP_DIR.name
os.environ['AUTH_DB_PATH'] = str(Path(_TEMP_DIR.name) / 'auth.sqlite')
os.environ['AUTH_OUTBOX_DIR'] = str(Path(_TEMP_DIR.name) / 'outbox')

from flask import Flask  # noqa: E402
from flask.testing import FlaskClient  # noqa: E402

import auth  # noqa: E402


def _outbox_token() -> str:
    files = sorted((auth._OUTBOX_DIR).glob('*.txt'))
    assert files, 'expected an outbox email'
    text = files[-1].read_text(encoding='utf-8')
    match = re.search(r'token=([A-Za-z0-9_\-]+)', text)
    if match is None:
        match = re.search(r'\b(\d{6})\b', text)
    assert match, text
    return match.group(1)


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        app = Flask(__name__)
        app.config['TESTING'] = True
        auth.init_auth(app)
        cls.app = app

    def setUp(self) -> None:
        auth.reset_store_for_tests()
        auth._seed()
        self.client: FlaskClient = self.app.test_client()

    def _signup(self, email: str, password: str = 'NewUser12') -> dict:
        response = self.client.post(
            '/auth/signup',
            json={'name': 'Test User', 'email': email, 'password': password},
        )
        self.assertIn(response.status_code, (200, 201), response.get_data(as_text=True))
        payload = response.get_json() or {}
        self._last_code = payload.get('verificationCode')
        return payload

    def _verify_latest(self) -> None:
        token = getattr(self, '_last_code', None) or _outbox_token()
        response = self.client.post('/auth/verify-email', json={'token': token})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

    def _login_with_mfa(self, email: str, password: str) -> dict:
        """Password step + Gmail MFA code → session + 15-day device trust."""
        step1 = self.client.post(
            '/auth/login',
            json={'email': email, 'password': password},
        )
        self.assertEqual(step1.status_code, 403, step1.get_data(as_text=True))
        body = step1.get_json() or {}
        self.assertEqual(body.get('code'), 'mfa_required')
        self.assertNotIn('session', body)
        code = body.get('verificationCode') or _outbox_token()
        step2 = self.client.post('/auth/verify-login', json={'token': code, 'code': code})
        self.assertEqual(step2.status_code, 200, step2.get_data(as_text=True))
        payload = step2.get_json() or {}
        self.assertIn('session', payload)
        self.assertIn('token', payload['session'])
        self.assertIn('deviceTrust', payload)
        self.assertTrue(str((payload.get('deviceTrust') or {}).get('token') or ''))
        return payload

    def test_passwords_are_hashed_and_not_returned(self) -> None:
        payload = self._login_with_mfa('admin@eggsystem.local', 'AdminPass1')
        dumped = json.dumps(payload)
        self.assertNotIn('AdminPass1', dumped)
        self.assertNotIn('password_hash', dumped)
        self.assertNotIn('pbkdf2_sha256', dumped)
        self.assertIn('token', payload['session'])
        row = auth._user_by_email('admin@eggsystem.local')
        assert row is not None
        self.assertTrue(str(row['password_hash']).startswith('pbkdf2_sha256$'))
        self.assertNotEqual(row['password_hash'], 'AdminPass1')

    def test_only_gmail_allowed_rejects_other_providers(self) -> None:
        self.assertTrue(auth._is_real_gmail('worker@gmail.com'))
        self.assertTrue(auth._is_real_gmail('worker@googlemail.com'))
        for bad in (
            'user@yahoo.com',
            'user@outlook.com',
            'user@hotmail.com',
            'user@icloud.com',
            'user@proton.me',
            'user@company.com',
            'user@gmail.com.evil.com',
            'user@notgmail.com',
            'user@mail.gmail.com',
            '@gmail.com',
            'gmail.com',
        ):
            self.assertFalse(auth._is_real_gmail(bad), bad)
        # AUTH_TESTING still rejects Yahoo etc.; only @eggsystem.local is special.
        for provider in ('yahoo.com', 'outlook.com', 'hotmail.com'):
            blocked = self.client.post(
                '/auth/login',
                json={'email': f'user@{provider}', 'password': 'AnyPass12'},
            )
            self.assertEqual(blocked.status_code, 403, provider)
            self.assertEqual(blocked.get_json()['code'], 'gmail_required')
            signup = self.client.post(
                '/auth/signup',
                json={
                    'name': 'Blocked',
                    'email': f'new@{provider}',
                    'password': 'AnyPass12',
                },
            )
            self.assertEqual(signup.status_code, 403, provider)
            self.assertEqual(signup.get_json()['code'], 'gmail_required')

    def test_every_login_requires_mfa_code(self) -> None:
        step1 = self.client.post(
            '/auth/login',
            json={'email': 'admin@eggsystem.local', 'password': 'AdminPass1'},
        )
        self.assertEqual(step1.status_code, 403)
        self.assertEqual(step1.get_json()['code'], 'mfa_required')
        self.assertTrue(step1.get_json().get('mfaRequired'))
        self.assertNotIn('session', step1.get_json() or {})

    def test_trusted_device_skips_mfa_for_15_days(self) -> None:
        first = self._login_with_mfa('admin@eggsystem.local', 'AdminPass1')
        trust = str((first.get('deviceTrust') or {}).get('token') or '')
        self.assertTrue(trust)
        self.assertEqual(int(first.get('mfaIntervalDays') or 0), 15)
        expires_at = str((first.get('deviceTrust') or {}).get('expiresAt') or '')
        self.assertTrue(expires_at)
        # Same device trust → password login returns a session with no OTP.
        again = self.client.post(
            '/auth/login',
            json={
                'email': 'admin@eggsystem.local',
                'password': 'AdminPass1',
                'deviceTrustToken': trust,
            },
        )
        self.assertEqual(again.status_code, 200, again.get_data(as_text=True))
        body = again.get_json() or {}
        self.assertTrue(body.get('mfaSkipped'))
        self.assertIn('token', (body.get('session') or {}))
        # Expiry must not slide — same expiresAt after a trusted login.
        self.assertEqual(
            str((body.get('deviceTrust') or {}).get('expiresAt') or ''),
            expires_at,
        )
        # Wrong trust still requires MFA.
        bad = self.client.post(
            '/auth/login',
            json={
                'email': 'admin@eggsystem.local',
                'password': 'AdminPass1',
                'deviceTrustToken': 'not-a-real-trust-token',
            },
        )
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(bad.get_json()['code'], 'mfa_required')

    def test_expired_device_trust_requires_code_again(self) -> None:
        """After 15 days the stored trust is dead — every user must get a new code."""
        first = self._login_with_mfa('admin@eggsystem.local', 'AdminPass1')
        trust = str((first.get('deviceTrust') or {}).get('token') or '')
        self.assertTrue(trust)
        row = auth.farm_store.get_device_trust(auth.hash_token(trust))
        assert row is not None
        # Force expiry as if 15 days already passed.
        row['expires_at'] = auth._iso(auth._utcnow() - timedelta(seconds=5))
        auth.farm_store.save_device_trust(row)
        again = self.client.post(
            '/auth/login',
            json={
                'email': 'admin@eggsystem.local',
                'password': 'AdminPass1',
                'deviceTrustToken': trust,
            },
        )
        self.assertEqual(again.status_code, 403, again.get_data(as_text=True))
        body = again.get_json() or {}
        self.assertEqual(body.get('code'), 'mfa_required')
        self.assertTrue(body.get('mfaRequired'))
        self.assertNotIn('session', body)
        # Trust record removed once expired.
        self.assertIsNone(auth.farm_store.get_device_trust(auth.hash_token(trust)))

    def test_firebase_password_opens_account_missing_from_farm_db(self) -> None:
        email = 'firebase-only@eggsystem.local'
        with patch('auth.firebase_password_ok', return_value=True):
            response = self.client.post(
                '/auth/login',
                json={'email': email, 'password': 'Firebase12'},
            )
        self.assertEqual(response.status_code, 403, response.get_data(as_text=True))
        self.assertEqual(response.get_json()['code'], 'mfa_required')
        row = auth._user_by_email(email)
        assert row is not None
        self.assertTrue(bool(row.get('email_verified')))
        code = response.get_json().get('verificationCode') or _outbox_token()
        done = self.client.post('/auth/verify-login', json={'token': code})
        self.assertEqual(done.status_code, 200, done.get_data(as_text=True))
        self.assertEqual(done.get_json()['user']['email'], email)

    def test_login_rejects_wrong_password(self) -> None:
        response = self.client.post(
            '/auth/login',
            json={'email': 'admin@eggsystem.local', 'password': 'WrongPass1'},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()['code'], 'invalid_credentials')

    def test_signup_requires_email_verification(self) -> None:
        email = 'verify-me@eggsystem.local'
        self._signup(email)
        blocked = self.client.post(
            '/auth/login',
            json={'email': email, 'password': 'NewUser12'},
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.get_json()['code'], 'unverified_email')
        self.assertNotIn('token', json.dumps(blocked.get_json()))
        self._verify_latest()
        allowed = self._login_with_mfa(email, 'NewUser12')
        self.assertTrue(allowed['user']['emailVerified'])

    def test_signup_returns_verification_code_for_the_app(self) -> None:
        response = self.client.post(
            '/auth/signup',
            json={
                'name': 'Shown Code',
                'email': 'show-code@eggsystem.local',
                'password': 'NewUser12',
            },
        )
        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        code = payload['verificationCode']
        self.assertRegex(code, r'^\d{6}$')
        matching = list(auth._OUTBOX_DIR.glob('*show-code*'))
        self.assertTrue(matching)
        self.assertIn(code, matching[-1].read_text(encoding='utf-8'))

    def test_signup_reissues_code_for_unverified_email(self) -> None:
        email = 'retry-signup@eggsystem.local'
        first = self.client.post(
            '/auth/signup',
            json={'name': 'First Try', 'email': email, 'password': 'NewUser12'},
        )
        self.assertEqual(first.status_code, 201)
        second = self.client.post(
            '/auth/signup',
            json={'name': 'Second Try', 'email': email, 'password': 'NewUser99'},
        )
        self.assertEqual(second.status_code, 200)
        self.assertRegex(second.get_json()['verificationCode'], r'^\d{6}$')
        blocked = self.client.post(
            '/auth/login',
            json={'email': email, 'password': 'NewUser99'},
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.get_json()['code'], 'unverified_email')
        self.assertRegex(blocked.get_json()['verificationCode'], r'^\d{6}$')

    def test_signup_cannot_self_assign_admin_role(self) -> None:
        admin = self.client.post(
            '/auth/signup',
            json={
                'name': 'Farm Admin',
                'email': 'new-admin@eggsystem.local',
                'password': 'NewUser12',
                'role': 'admin',
            },
        )
        self.assertEqual(admin.status_code, 201)
        worker = self.client.post(
            '/auth/signup',
            json={
                'name': 'Farm Worker',
                'email': 'not-admin@eggsystem.local',
                'password': 'NewUser12',
                'role': 'worker',
            },
        )
        self.assertEqual(worker.status_code, 201)
        admin_row = auth._user_by_email('new-admin@eggsystem.local')
        worker_row = auth._user_by_email('not-admin@eggsystem.local')
        assert admin_row is not None and worker_row is not None
        # BFLA: client-requested admin must be ignored
        self.assertEqual(admin_row['role'], 'worker')
        self.assertEqual(worker_row['role'], 'worker')
        self.assertFalse(bool(worker_row.get('email_verified')))

    def test_verified_signup_with_same_password_signs_in(self) -> None:
        email = 'again@eggsystem.local'
        self._signup(email)
        self._verify_latest()
        again = self.client.post(
            '/auth/signup',
            json={
                'name': 'Again User',
                'email': email,
                'password': 'NewUser12',
                'role': 'worker',
            },
        )
        self.assertEqual(again.status_code, 403)
        body = again.get_json()
        self.assertEqual(body.get('code'), 'mfa_required')
        self.assertNotIn('session', body)
        code = body.get('verificationCode') or _outbox_token()
        done = self.client.post('/auth/verify-login', json={'token': code})
        self.assertEqual(done.status_code, 200, done.get_data(as_text=True))
        self.assertTrue(done.get_json()['user']['emailVerified'])
        self.assertIn('token', done.get_json()['session'])

    def test_verified_signup_with_new_password_keeps_old_login_until_code(self) -> None:
        email = 'reclaim@eggsystem.local'
        self._signup(email, 'OldPass12')
        self._verify_latest()
        again = self.client.post(
            '/auth/signup',
            json={
                'name': 'Reclaim User',
                'email': email,
                'password': 'NewPass12',
                'role': 'admin',
            },
        )
        self.assertEqual(again.status_code, 200)
        code = again.get_json()['verificationCode']
        self.assertRegex(code, r'^\d{6}$')
        old_login = self._login_with_mfa(email, 'OldPass12')
        self.assertIn('session', old_login)
        verify = self.client.post('/auth/verify-email', json={'token': code})
        self.assertEqual(verify.status_code, 200)
        new_login = self._login_with_mfa(email, 'NewPass12')
        self.assertEqual(new_login['user']['role'], 'worker')

    def test_login_is_rate_limited(self) -> None:
        auth.reset_rate_limits_for_tests()
        # First N-1 failures are 401; the Nth failure may return 429 once the
        # ceiling is hit in the same request after recording the attempt.
        for i in range(auth.LOGIN_EMAIL_LIMIT):
            response = self.client.post(
                '/auth/login',
                json={'email': 'admin@eggsystem.local', 'password': 'WrongPass1'},
            )
            if i < auth.LOGIN_EMAIL_LIMIT - 1:
                self.assertEqual(response.status_code, 401)
            else:
                self.assertIn(response.status_code, (401, 429))
        blocked = self.client.post(
            '/auth/login',
            json={'email': 'admin@eggsystem.local', 'password': 'AdminPass1'},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.get_json()['code'], 'rate_limited')

    def test_sessions_expire(self) -> None:
        login = self._login_with_mfa('worker@eggsystem.local', 'WorkerPass1')
        token = login['session']['token']
        import farm_store
        session = farm_store.get_session(auth.hash_token(token))
        assert session is not None
        session['expires_at'] = '2000-01-01T00:00:00Z'
        farm_store.save_session(session)
        me = self.client.get('/auth/me', headers={'Authorization': f'Bearer {token}'})
        self.assertEqual(me.status_code, 401)

    def test_idle_sessions_expire(self) -> None:
        login = self._login_with_mfa('worker@eggsystem.local', 'WorkerPass1')
        token = login['session']['token']
        import farm_store
        session = farm_store.get_session(auth.hash_token(token))
        assert session is not None
        session['last_seen_at'] = '2000-01-01T00:00:00Z'
        farm_store.save_session(session)
        me = self.client.get('/auth/me', headers={'Authorization': f'Bearer {token}'})
        self.assertEqual(me.status_code, 401)

    def test_password_reset_tokens_expire(self) -> None:
        forgot = self.client.post(
            '/auth/forgot-password',
            json={'email': 'admin@eggsystem.local'},
        )
        self.assertEqual(forgot.status_code, 200)
        self.assertNotIn('token', json.dumps(forgot.get_json()))
        token = _outbox_token()
        import farm_store
        row = farm_store.get_email_token(auth.hash_token(token))
        assert row is not None
        row['expires_at'] = '2000-01-01T00:00:00Z'
        farm_store.save_email_token(row)
        reset = self.client.post(
            '/auth/reset-password',
            json={'token': token, 'password': 'FreshPass9'},
        )
        self.assertEqual(reset.status_code, 400)
        self.assertEqual(reset.get_json()['code'], 'invalid_token')

    def test_password_reset_succeeds_and_revokes_sessions(self) -> None:
        email = 'reset-user@eggsystem.local'
        self._signup(email, 'OldPass12')
        self._verify_latest()
        login = self._login_with_mfa(email, 'OldPass12')
        old_token = login['session']['token']
        self.client.post('/auth/forgot-password', json={'email': email})
        token = _outbox_token()
        reset = self.client.post(
            '/auth/reset-password',
            json={'token': token, 'password': 'FreshPass9'},
        )
        self.assertEqual(reset.status_code, 200)
        stale = self.client.get('/auth/me', headers={'Authorization': f'Bearer {old_token}'})
        self.assertEqual(stale.status_code, 401)
        auth.reset_rate_limits_for_tests()
        new_login = self._login_with_mfa(email, 'FreshPass9')
        self.assertIn('session', new_login)

    def test_forgot_password_does_not_reveal_accounts(self) -> None:
        known = self.client.post(
            '/auth/forgot-password',
            json={'email': 'admin@eggsystem.local'},
        )
        unknown = self.client.post(
            '/auth/forgot-password',
            json={'email': 'missing@eggsystem.local'},
        )
        self.assertEqual(known.status_code, 200)
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(known.get_json()['message'], unknown.get_json()['message'])

    def test_change_password_requires_current_password(self) -> None:
        email = 'change-user@eggsystem.local'
        self._signup(email, 'WorkerPass1')
        self._verify_latest()
        login = self._login_with_mfa(email, 'WorkerPass1')
        token = login['session']['token']
        denied = self.client.post(
            '/auth/change-password',
            json={'currentPassword': 'NopePass1', 'newPassword': 'Changed99'},
            headers={'Authorization': f'Bearer {token}'},
        )
        self.assertEqual(denied.status_code, 401)
        ok = self.client.post(
            '/auth/change-password',
            json={'currentPassword': 'WorkerPass1', 'newPassword': 'Changed99'},
            headers={'Authorization': f'Bearer {token}'},
        )
        self.assertEqual(ok.status_code, 200)
        auth.reset_rate_limits_for_tests()
        old = self.client.post(
            '/auth/login',
            json={'email': email, 'password': 'WorkerPass1'},
        )
        self.assertEqual(old.status_code, 401)
        fresh = self._login_with_mfa(email, 'Changed99')
        self.assertIn('session', fresh)


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        _TEMP_DIR.cleanup()
