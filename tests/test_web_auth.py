import os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account,Folder,Message,WebSession,WebUser,utcnow
from app.config import Settings
from app.services.workspaces import WorkspaceManager,Workspace
ROOT=Path(__file__).resolve().parents[1]
PASSWORD='synthetic-test-password'
class WebAuthTests(unittest.IsolatedAsyncioTestCase):
 async def test_bad_form_never_echoes_password(self):
  r=await self.one.post('/api/v1/auth/register',json={'username':'bad name','password':'private-short'})
  self.assertEqual(r.status_code,422)
  self.assertNotIn('private-short',r.text)
  self.assertNotIn('bad name',r.text)

 async def asyncSetUp(self):
  base=ROOT/'.runtime/test-tmp';base.mkdir(parents=True,exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=base);self.root=Path(self.tmp.name);url='sqlite+aiosqlite:///'+str(self.root/'registry.db')
  self.env=patch.dict(os.environ,{'DATABASE_URL':url,'DATA_DIR':str(self.root),'TMPDIR':str(self.root),'AUTH_COOKIE_SECURE':'true','AUTH_REGISTRATION_ENABLED':'true','EMAIL_AGENT_API_TOKEN':'legacy-secret'});self.env.start()
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,capture_output=True,check=True,timeout=30)
  from app.main import app
  self.app=app;app.state.engine=make_engine(url);app.state.settings=Settings(database_url=url);app.state.llm=None;app.state.workspaces=WorkspaceManager(app)
  self.sessions=session_factory(app.state.engine);self.one=self.client();self.two=self.client()
 async def asyncTearDown(self):
  await self.one.aclose();await self.two.aclose();await self.app.state.workspaces.close();await self.app.state.engine.dispose();self.env.stop();self.tmp.cleanup()
 def client(self):return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='https://test',headers={'Origin':'https://test'})
 async def register(self,client,name):
  r=await client.post('/api/v1/auth/register',json={'username':name,'password':PASSWORD});self.assertEqual(r.status_code,201,r.text)
  client.headers['X-CSRF-Token']=r.json()['csrf_token'];return r
 async def workspace(self,name):
  async with self.sessions() as s:user=(await s.execute(select(WebUser).where(WebUser.username==name))).scalar_one()
  return await self.app.state.workspaces.get(user)
 async def seed(self,w,identity,subject):
  sessions=session_factory(w.engine)
  async with sessions.begin() as s:s.add(Account(id='account',provider='synthetic',external_id='synthetic'))
  async with sessions.begin() as s:s.add(Folder(id='inbox',account_id='account',provider_id='inbox',display_name='Inbox'))
  async with sessions.begin() as s:s.add(Message(id=identity,account_id='account',folder_id='inbox',subject=subject,body=subject,received_at=utcnow(),is_read=False))
 async def test_register_login_cookie_hash_and_logout_revocation(self):
  r=await self.register(self.one,'alice')
  for flag in ('httponly','secure','samesite=strict'):self.assertIn(flag,r.headers['set-cookie'].lower())
  async with self.sessions() as s:
   user=(await s.execute(select(WebUser))).scalar_one();session=(await s.execute(select(WebSession))).scalar_one()
   self.assertNotIn(PASSWORD,user.password_hash);self.assertNotEqual(session.token_hash,self.one.cookies.get('email_agent_session'))
  self.assertEqual((await self.one.get('/api/v1/overview')).status_code,200)
  raw=self.one.cookies.get('email_agent_session')
  self.assertEqual((await self.one.post('/api/v1/auth/logout',json={})).status_code,200)
  self.one.cookies.set('email_agent_session',raw)
  self.assertEqual((await self.one.get('/api/v1/overview')).status_code,401)
  self.one.cookies.clear()
  r=await self.one.post('/api/v1/auth/login',json={'username':'ALICE','password':PASSWORD});self.assertEqual(r.status_code,200)
  self.assertNotEqual(self.one.cookies.get('email_agent_session'),raw)
 async def test_other_accounts_and_legacy_data_are_isolated(self):
  await self.register(self.one,'alice');await self.register(self.two,'bobby')
  a=await self.workspace('alice');b=await self.workspace('bobby');self.assertNotEqual(a.engine.url,b.engine.url)
  await self.seed(a,'a-mail','Alice private');await self.seed(b,'b-mail','Bob private')
  await self.seed(Workspace(self.root,self.app.state.engine,self.app.state.settings,None),'legacy-mail','Legacy private')
  r=await self.one.get('/api/v1/folders/inbox/messages');self.assertEqual(r.status_code,200,r.text)
  self.assertIn('Alice private',r.text);self.assertNotIn('Bob private',r.text);self.assertNotIn('Legacy private',r.text)
  self.assertEqual((await self.one.get('/api/v1/folders/inbox/messages/b-mail')).status_code,404)
  self.assertEqual((await self.one.put('/api/v1/settings/retention',json={'months':3})).status_code,200)
  self.assertEqual((await self.two.get('/api/v1/settings')).json()['body_retention_months'],1)
  self.assertEqual((await self.one.get('/api/v1/overview')).json()['total'],1)
  self.assertEqual((await self.two.get('/api/v1/sync/history')).json()['items'],[])
  async with session_factory(b.engine).begin() as s:s.add(Message(id='b-extra',account_id='account',folder_id='inbox',subject='Bob extra',received_at=utcnow(),is_read=False))
  self.assertEqual((await self.two.get('/api/v1/overview')).json()['total'],2)
  # Even caller-supplied routing hints cannot select another user's database.
  self.assertEqual((await self.two.get('/api/v1/overview?user_id=alice')).json()['total'],2)
  import base64
  with patch.dict(os.environ,{'GRAPH_CLIENT_ID':'synthetic-client','GRAPH_TOKEN_CACHE_KEY':base64.urlsafe_b64encode(b'K'*32).decode(),'GRAPH_TOKEN_CACHE_PATH':str(self.root/'legacy-cache.enc')}):
   graph_a,_=a.build_sync(a.engine);graph_b,_=b.build_sync(b.engine)
   self.assertNotEqual(graph_a.graph.auth.store.path,graph_b.graph.auth.store.path)
   self.assertEqual(graph_a.graph.auth.store.path.parent,a.directory)
  from starlette.requests import Request
  from app.api.deps import authorize
  from app.api.workbench import events
  import json
  async def receive():return {'type':'http.request','body':b'','more_body':False}
  for client,total in ((self.one,1),(self.two,2)):
   cookie=('email_agent_session='+client.cookies.get('email_agent_session')).encode()
   req=Request({'type':'http','method':'GET','path':'/api/v1/events','headers':[(b'cookie',cookie)],'app':self.app},receive)
   await authorize(req);response=await events(req);frame=await anext(response.body_iterator)
   self.assertEqual(json.loads(frame.split('data: ')[1])['total'],total)
   await response.body_iterator.aclose()

 async def test_csrf_password_duplicate_and_throttle(self):
  await self.register(self.one,'alice');self.one.headers.pop('X-CSRF-Token')
  self.assertEqual((await self.one.put('/api/v1/settings/retention',json={'months':2})).status_code,403)
  self.assertEqual((await self.two.post('/api/v1/auth/register',json={'username':'alice','password':PASSWORD})).status_code,409)
  self.two.headers['Origin']='https://evil.invalid'
  self.assertEqual((await self.two.post('/api/v1/auth/login',json={'username':'alice','password':PASSWORD})).status_code,403)
  self.two.headers['Origin']='https://test'
  for _ in range(8):self.assertEqual((await self.two.post('/api/v1/auth/login',json={'username':'alice','password':'wrong-password-test'})).status_code,401)
  self.assertEqual((await self.two.post('/api/v1/auth/login',json={'username':'alice','password':PASSWORD})).status_code,429)
 async def test_session_persists_after_runtime_restart(self):
  await self.register(self.one,'alice');await self.one.get('/api/v1/overview')
  await self.one.put('/api/v1/settings/retention',json={'months':2})
  await self.app.state.workspaces.close();self.app.state.workspaces=WorkspaceManager(self.app)
  self.assertEqual((await self.one.get('/api/v1/auth/me')).status_code,200)
  self.assertEqual((await self.one.get('/api/v1/settings')).json()['body_retention_months'],2)
 async def test_mail_authorization_is_private_and_cancelable(self):
  import threading
  from types import SimpleNamespace
  await self.register(self.one,'alice');await self.register(self.two,'bobby');done=threading.Event()
  def fake(present,cancelled):
   present('https://www.microsoft.com/link','SYNTHETIC')
   while not done.is_set():
    if cancelled.wait(.05):raise RuntimeError('cancelled')
  with patch.object(Workspace,'auth',lambda self:SimpleNamespace(authorize=fake)),patch.object(Workspace,'start',return_value=None):
   r=await self.one.post('/api/v1/auth/mail/connect',json={});self.assertEqual(r.status_code,200,r.text)
   self.assertEqual(r.json()['user_code'],'SYNTHETIC')
   self.assertNotIn('user_code',(await self.two.get('/api/v1/auth/mail/status')).json())
   done.set();await next(iter(self.app.state.workspaces.flows.values()))['task']
   self.assertEqual((await self.one.get('/api/v1/auth/mail/status')).json()['state'],'connected')
   self.assertEqual((await self.two.get('/api/v1/auth/mail/status')).json()['state'],'disconnected')
