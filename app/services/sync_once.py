"""Explicit read-only inbox synchronization; does not print mail or tokens."""
import asyncio
import os
import sys
from app.adapters.db.database import make_engine
from app.services.sync_setup import build_sync, sync_lock
from app.adapters.graph.client import GraphError


async def run():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL required')
    engine = make_engine(url)
    try:
        sync, cache_path = build_sync(engine)
        with sync_lock(cache_path):
            attempts = 0
            while True:
                try:
                    result = await sync.run_once()
                    if result['state'] == 'reset_required':
                        continue
                    print('Mail sync:', result['state'], '; pages:', result['pages'])
                    break
                except GraphError as error:
                    if error.code not in ('rate_limited', 'timeout', 'network_error', 'service_unavailable') or attempts >= 5:
                        raise
                    attempts += 1
                    delay = max(min(300, 2 ** attempts), error.retry_after or 0)
                    print('Temporary Graph error; retry scheduled.', file=sys.stderr, flush=True)
                    await asyncio.sleep(delay)
    finally:
        await engine.dispose()


def main():
    try:
        asyncio.run(run())
        return 0
    except KeyboardInterrupt:
        print('Inbox sync stopped; saved progress will be reused.', file=sys.stderr)
        return 130
    except Exception:
        print('Inbox sync failed; check authentication, database and Graph connectivity.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
