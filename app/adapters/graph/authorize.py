"""Explicit, local-only authorization entrypoint; never prints returned tokens."""
import os
import sys
from app.adapters.graph.auth import AuthError, MicrosoftAuth, TokenStore


def main():
    try:
        store = TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH', ''), os.environ.get('GRAPH_TOKEN_CACHE_KEY', ''))
        auth = MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID', ''), os.environ.get('GRAPH_TENANT', 'consumers'), store)
        def present(uri, code):
            print(f'Open {uri} and enter the one-time code: {code}', flush=True)
        auth.authorize(present)
        print('Authorization complete.')
        return 0
    except (AuthError, OSError):
        print('Authorization failed; check configuration and try again.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
