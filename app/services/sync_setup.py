"""Construction and single-host exclusivity for the inbox worker."""
import fcntl
import os
import stat
from contextlib import contextmanager
from app.adapters.db.database import session_factory
from app.adapters.graph.auth import MicrosoftAuth, TokenStore
from app.adapters.graph.client import GraphClient
from app.services.sync import InboxSync
from app.services.multifolder_sync import MultiFolderSync
from app.config import Settings


def build_sync(engine, policy=None):
    store = TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH', ''), os.environ.get('GRAPH_TOKEN_CACHE_KEY', ''))
    auth = MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID', ''), os.environ.get('GRAPH_TENANT', 'consumers'), store)
    settings=Settings.from_env()
    lookback = policy.lookback_months if policy is not None else settings.mail_sync_lookback_months
    scope = policy.sync_scope if policy is not None else settings.mail_sync_scope
    graph=GraphClient(auth)
    service=MultiFolderSync(session_factory(engine),graph,lookback) if scope=='all' else InboxSync(session_factory(engine),graph,lookback)
    return service, store.path


@contextmanager
def sync_lock(cache_path):
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(str(cache_path) + '.sync.lock', flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError('Unsafe sync lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)
