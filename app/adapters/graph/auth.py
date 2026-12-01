"""MSAL device flow with encrypted single-account cache; never log token responses."""
import asyncio
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import tempfile

import msal
from cryptography.fernet import Fernet, InvalidToken

SCOPES = ['Mail.Read']
AUTHORITIES = {'consumers', 'common', 'organizations'}


class AuthError(Exception):
    pass


class ReauthorizationRequired(AuthError):
    pass


class TokenStore:
    def __init__(self, path: str, key: str):
        if not path or not key:
            raise AuthError('Token cache path and encryption key are required')
        self.path = Path(path)
        if not self.path.is_absolute():
            raise AuthError('Token cache path must be absolute')
        try:
            self.cipher = Fernet(key.encode('ascii'))
        except (ValueError, UnicodeError):
            raise AuthError('Invalid token cache encryption key') from None

    @contextmanager
    def locked(self):
        # Single-host file lock also coordinates a CLI and service process.
        flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
        fd = os.open(str(self.path) + '.lock', flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise AuthError('Unsafe token lock permissions')
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def load(self, cache):
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        except FileNotFoundError:
            return
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise AuthError('Unsafe token cache permissions')
            with os.fdopen(fd, 'rb') as stream:
                fd = -1
                encrypted = stream.read(2 * 1024 * 1024 + 1)
            if len(encrypted) > 2 * 1024 * 1024:
                raise AuthError('Token cache is too large')
            cache.deserialize(self.cipher.decrypt(encrypted).decode('utf-8'))
        except (InvalidToken, UnicodeError, ValueError):
            raise AuthError('Token cache cannot be decrypted') from None
        finally:
            if fd >= 0:
                os.close(fd)

    def save(self, cache):
        if not cache.has_state_changed:
            return
        payload = self.cipher.encrypt(cache.serialize().encode('utf-8'))
        fd, name = tempfile.mkstemp(prefix='.token-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)


class MicrosoftAuth:
    def __init__(self, client_id: str, tenant: str, store: TokenStore):
        if not client_id or tenant not in AUTHORITIES:
            raise AuthError('Microsoft client ID and supported tenant are required')
        self.client_id, self.tenant, self.store = client_id, tenant, store

    def _application(self):
        cache = msal.SerializableTokenCache()
        self.store.load(cache)
        app = msal.PublicClientApplication(self.client_id,
            authority='https://login.microsoftonline.com/' + self.tenant, token_cache=cache,
            timeout=15)
        return app, cache

    def authorize(self, present, cancelled=None):
        with self.store.locked():
            try:
                app, cache = self._application()
                if app.get_accounts():
                    raise AuthError('An account is already authorized; preserve the existing cache')
                flow = app.initiate_device_flow(scopes=SCOPES)
                if not flow.get('user_code') or not flow.get('verification_uri'):
                    raise AuthError('Could not initiate Microsoft device authorization')
                present(flow['verification_uri'], flow['user_code'])
                result = app.acquire_token_by_device_flow(flow, **({'exit_condition': lambda current: cancelled.is_set() or current.get('expires_at', 0) < __import__('time').time()} if cancelled is not None else {}))
                if not result.get('access_token'):
                    raise AuthError('Microsoft authorization failed or expired')
                self.store.save(cache)
            except AuthError:
                raise
            except Exception:
                raise AuthError('Microsoft authorization is unavailable') from None

    def _get_token(self, scopes=None):
        with self.store.locked():
            try:
                app, cache = self._application()
                accounts = app.get_accounts()
                if len(accounts) != 1:
                    raise ReauthorizationRequired('Exactly one authorized account is required')
                result = app.acquire_token_silent_with_error(scopes or SCOPES, account=accounts[0])
                self.store.save(cache)
                if not result or not result.get('access_token'):
                    raise ReauthorizationRequired('Microsoft authorization needs renewal')
                return result['access_token']
            except AuthError:
                raise
            except Exception:
                raise AuthError('Microsoft token service is unavailable') from None

    async def access_token(self, scopes=None):
        return await asyncio.to_thread(self._get_token, scopes)


    def authorize_write(self, present):
        """Explicit consent only; preserve the existing single-account identity."""
        with self.store.locked():
            try:
                app, cache=self._application()
                accounts=app.get_accounts()
                if len(accounts)!=1: raise AuthError('Existing single account required')
                original=accounts[0].get('home_account_id')
                if not original: raise AuthError('Account identity unavailable')
                flow=app.initiate_device_flow(scopes=['Mail.ReadWrite'])
                if not flow.get('user_code') or not flow.get('verification_uri'):raise AuthError('Authorization unavailable')
                present(flow['verification_uri'],flow['user_code'])
                result=app.acquire_token_by_device_flow(flow)
                after=app.get_accounts()
                if not result.get('access_token') or len(after)!=1 or after[0].get('home_account_id')!=original:
                    raise AuthError('Authorization failed or account changed')
                self.store.save(cache)
            except AuthError:raise
            except Exception:raise AuthError('Authorization unavailable') from None

    def _identity(self):
        """Stable cache account identifier; never use an email address as a key."""
        import hashlib
        with self.store.locked():
            cache = msal.SerializableTokenCache()
            self.store.load(cache)
            accounts = cache.find(msal.TokenCache.CredentialType.ACCOUNT)
            identities = {a.get('home_account_id') for a in accounts if a.get('home_account_id')}
            if len(identities) != 1:
                raise ReauthorizationRequired('Exactly one authorized account is required')
            value = next(iter(identities))
            return hashlib.sha256(value.encode('utf-8')).hexdigest()

    async def identity(self):
        return await asyncio.to_thread(self._identity)
