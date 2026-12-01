import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import httpx
from app.adapters.graph.auth import AuthError, MicrosoftAuth, ReauthorizationRequired, TokenStore
from app.adapters.graph.client import GraphClient, GraphError

ROOT = Path(__file__).resolve().parents[1]


class FakeCache:
    has_state_changed = True
    def __init__(self): self.value = ''
    def deserialize(self, text): self.value = text
    def serialize(self): return self.value


class AuthTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / '.runtime' / 'test-tmp'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=root)
        self.path = str(Path(self.tmp.name) / 'cache')
        self.key = Fernet.generate_key().decode()
        self.store = TokenStore(self.path, self.key)

    def tearDown(self): self.tmp.cleanup()

    def test_encrypted_cache_roundtrip_and_permissions(self):
        first = FakeCache(); first.value = 'secret-refresh-token'
        with self.store.locked(): self.store.save(first)
        self.assertNotIn(b'secret-refresh-token', Path(self.path).read_bytes())
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        second = FakeCache()
        with self.store.locked(): self.store.load(second)
        self.assertEqual(second.value, first.value)
        wrong = TokenStore(self.path, Fernet.generate_key().decode())
        with self.assertRaises(AuthError): wrong.load(FakeCache())
        os.chmod(self.path, 0o644)
        with self.assertRaises(AuthError): self.store.load(FakeCache())

    def test_authorize_and_silent_refresh_never_log_tokens(self):
        auth = MicrosoftAuth('client-id', 'consumers', self.store)
        class FakeApplication:
            def __init__(self): self.existing = False
            def get_accounts(self): return [{'account': 1}] if self.existing else []
            def initiate_device_flow(self, scopes): return {'user_code': 'ABCD', 'verification_uri': 'https://example.test'}
            def acquire_token_by_device_flow(self, flow):
                self.existing = True
                return {'access_token': 'private'}
            def acquire_token_silent_with_error(self, scopes, account): return {'access_token': 'refreshed'}
        app = FakeApplication(); cache = FakeCache(); cache.value = 'cache contents'
        with patch.object(auth, '_application', return_value=(app, cache)):
            received=[]
            auth.authorize(lambda uri, code: received.append((uri, code)))
            self.assertEqual(received[0][1], 'ABCD')
            self.assertEqual(auth._get_token(), 'refreshed')
            with self.assertRaises(AuthError): auth.authorize(lambda *_: None)
            app.existing = False
            with self.assertRaises(ReauthorizationRequired): auth._get_token()

    def test_invalid_key_and_tenant(self):
        with self.assertRaises(AuthError): TokenStore(self.path, 'not-a-key')
        with self.assertRaises(AuthError): MicrosoftAuth('client', 'https://bad.test', self.store)


class GraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_fixed_endpoint(self):
        class Auth:
            async def access_token(self): return 'sensitive-token'
        def handle(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.host, 'graph.microsoft.com')
            self.assertEqual(request.url.path, '/v1.0/me/mailFolders/inbox/messages')
            self.assertEqual(request.headers['authorization'], 'Bearer sensitive-token')
            return httpx.Response(200, json={'value': [{'id': '1'}]})
        result = await GraphClient(Auth(), httpx.MockTransport(handle)).list_inbox(1)
        self.assertEqual(result, [{'id': '1'}])
        with self.assertRaises(ValueError): await GraphClient(Auth()).list_inbox(0)

    async def test_errors_never_echo_body_or_token(self):
        class Auth:
            async def access_token(self): return 'secret'
        for code, expected in [(401, 'authorization_required'), (403, 'access_denied'), (429, 'rate_limited'), (503, 'service_unavailable')]:
            transport = httpx.MockTransport(lambda request: httpx.Response(code, text='secret email', headers={'Retry-After': '12'}))
            with self.assertRaises(GraphError) as error:
                await GraphClient(Auth(), transport).list_inbox()
            self.assertEqual(error.exception.code, expected)
            self.assertNotIn('secret', str(error.exception))
            if code == 429: self.assertEqual(error.exception.retry_after, 12)

    async def test_timeout_is_classified(self):
        class Auth:
            async def access_token(self): return 'secret'
        def fail(request): raise httpx.ReadTimeout('secret')
        with self.assertRaises(GraphError) as error:
            await GraphClient(Auth(), httpx.MockTransport(fail)).list_inbox()
        self.assertEqual(error.exception.code, 'timeout')

class RetryAfterTests(unittest.TestCase):
    def test_seconds_and_http_date(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        from app.adapters.graph.client import retry_after_seconds
        self.assertEqual(retry_after_seconds('42'), 42)
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
        self.assertTrue(58 <= retry_after_seconds(future) <= 61)
        self.assertIsNone(retry_after_seconds('invalid'))
