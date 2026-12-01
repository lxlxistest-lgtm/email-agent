"""Explicit interactive write consent; never run automatically."""
import os,sys
from app.adapters.graph.auth import AuthError,MicrosoftAuth,TokenStore

def main():
 try:
  store=TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH',''),os.environ.get('GRAPH_TOKEN_CACHE_KEY',''))
  auth=MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID',''),os.environ.get('GRAPH_TENANT','consumers'),store)
  auth.authorize_write(lambda uri,code:print(f'Open {uri} and enter the one-time code: {code}',flush=True))
  print('Write consent complete.');return 0
 except (AuthError,OSError):
  print('Write consent failed.',file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())
