"""Operator-only creation of the legacy mailbox owner's login. Never prints a password."""
import argparse,asyncio,os,secrets
from pathlib import Path
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import AuditEvent,LegacyWorkspaceOwner,WebUser
from app.services.web_auth import hash_password
from app.api.auth import Credentials

async def provision(sessions,username,credential_file,connected=False):
 password=secrets.token_urlsafe(18)
 data=Credentials(username=username,password=password)
 path=Path(credential_file)
 if not path.is_absolute():raise RuntimeError('credential_file_must_be_absolute')
 encoded=await hash_password(password)
 # Create delivery file before committing the account, so credentials cannot be lost.
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
 try:
  with os.fdopen(fd,'w') as out:
   out.write('Username: '+data.username+'\nPassword: '+password+'\n');out.flush();os.fsync(out.fileno())
  async with sessions.begin() as session:
   if await session.get(LegacyWorkspaceOwner,1):raise RuntimeError('owner_already_bound')
   prior=(await session.execute(select(WebUser).where(WebUser.username==data.username))).scalar_one_or_none()
   if prior:raise RuntimeError('username_already_exists')
   user=WebUser(username=data.username,password_hash=encoded,graph_connected=connected)
   session.add(user);await session.flush()
   session.add(LegacyWorkspaceOwner(id=1,user_id=user.id))
   session.add(AuditEvent(action='legacy_owner_provisioned',target_id=user.id,outcome='success'))
  return user.id
 except BaseException:
  path.unlink(missing_ok=True);raise

async def run(args):
 engine=make_engine(os.environ['DATABASE_URL'])
 try:
  connected=False
  # Existing authorization is optional; no network or mailbox operation is needed.
  try:
   from app.adapters.graph.auth import MicrosoftAuth,TokenStore
   auth=MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID',''),os.environ.get('GRAPH_TENANT','consumers'),TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH',''),os.environ.get('GRAPH_TOKEN_CACHE_KEY','')))
   await auth.identity();connected=True
  except Exception:pass
  await provision(session_factory(engine),args.username,args.credential_file,connected)
  print('Owner account created and bound to original content. Credentials saved privately; password not printed.')
 finally:await engine.dispose()

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--username',required=True);p.add_argument('--credential-file',required=True);args=p.parse_args()
 try:asyncio.run(run(args));return 0
 except Exception:
  print('Owner provisioning failed; existing accounts, content and bindings preserved.');return 1
if __name__=='__main__':raise SystemExit(main())
