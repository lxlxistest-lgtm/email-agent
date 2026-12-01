"""Explicit read-only connection check; prints a count, never mail or credentials."""
import asyncio
import os
import sys
from app.adapters.graph.auth import AuthError, MicrosoftAuth, TokenStore
from app.adapters.graph.client import GraphClient, GraphError


async def check():
    store = TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH', ''), os.environ.get('GRAPH_TOKEN_CACHE_KEY', ''))
    auth = MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID', ''), os.environ.get('GRAPH_TENANT', 'consumers'), store)
    messages = await GraphClient(auth).list_inbox(1)
    print('Microsoft Graph read-only connection: ok; inbox sample count:', len(messages))


def main():
    try:
        asyncio.run(check())
        return 0
    except (AuthError, GraphError, OSError):
        print('Microsoft Graph check failed; review authorization and network configuration.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
