import os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account, BackgroundTask, Folder, Message, MessageAlias, SyncCursor, utcnow
from app.adapters.graph.client import GraphClient,GraphError
from app.services.multifolder_sync import MultiFolderSync

ROOT=Path(__file__).resolve().parents[1]
BASE='https://graph.microsoft.com/v1.0/me/mailFolders/'
RECENT=utcnow().isoformat()

class Auth:
 async def access_token(self): return 'secret'
 async def identity(self): return 'stable'

class MultiTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  root=ROOT/'.runtime'/'test-tmp';root.mkdir(parents=True,exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=root);url='sqlite+aiosqlite:///'+str(Path(self.tmp.name)/'db')
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=dict(os.environ,DATABASE_URL=url,PYTHONPATH=os.pathsep.join(sys.path)),check=True,capture_output=True,timeout=30)
  self.engine=make_engine(url);self.sessions=session_factory(self.engine)
 async def asyncTearDown(self):await self.engine.dispose();self.tmp.cleanup()

 async def test_discovery_nested_hidden_pagination_and_cross_folder_move(self):
  phase={'value':0}
  def handle(req):
   path=req.url.path; token=req.url.params.get('$deltatoken')
   if path.endswith('/mailFolders/inbox'):
    return httpx.Response(200,json={'id':'inbox-real'})
   if path.endswith('/mailFolders'):
    self.assertEqual(req.url.params.get('includeHiddenFolders'),'true')
    return httpx.Response(200,json={'value':[{'id':'inbox-real','displayName':'Inbox','childFolderCount':1},{'id':'b','displayName':'Bewerbung','childFolderCount':0}]})
   if path.endswith('/mailFolders/inbox-real/childFolders'):
    return httpx.Response(200,json={'value':[{'id':'h','displayName':'hidden','isHidden':True,'childFolderCount':0}]})
   if path.endswith('/mailFolders/inbox/messages/delta'):
    items=[{'id':'immutable','receivedDateTime':RECENT,'isRead':False,'body':{'content':'same body'}}] if not phase['value'] else [{'id':'immutable','@removed':{'reason':'deleted'}}]
    return httpx.Response(200,json={'value':items,'@odata.deltaLink':BASE+'inbox/messages/delta?$deltatoken='+('new' if phase['value'] else 'old')})
   if path.endswith('/mailFolders/b/messages/delta'):
    items=[] if not phase['value'] else [{'id':'immutable','receivedDateTime':RECENT,'isRead':True,'body':{'content':'same body'}}]
    return httpx.Response(200,json={'value':items,'@odata.deltaLink':BASE+'b/messages/delta?$deltatoken='+('new' if phase['value'] else 'old')})
   if path.endswith('/mailFolders/h/messages/delta'):
    return httpx.Response(200,json={'value':[],'@odata.deltaLink':BASE+'h/messages/delta?$deltatoken=ok'})
   return httpx.Response(404)
  service=MultiFolderSync(self.sessions,GraphClient(Auth(),httpx.MockTransport(handle)))
  first=await service.run_once();self.assertEqual(first['folders'],3)
  phase['value']=1;await service.run_once()
  async with self.sessions() as s:
   messages=(await s.execute(select(Message))).scalars().all();self.assertEqual(len(messages),1)
   folder=await s.get(Folder,messages[0].folder_id);self.assertEqual(folder.provider_id,'b');self.assertTrue(messages[0].is_read)
   self.assertEqual(len((await s.execute(select(MessageAlias))).scalars().all()),1)
   self.assertEqual(len((await s.execute(select(BackgroundTask))).scalars().all()),1)
   self.assertEqual(len((await s.execute(select(SyncCursor))).scalars().all()),3)

 async def test_partial_failure_does_not_reset_other_folder(self):
  class Fake:
   auth=Auth()
   async def discover_folders(self):return [{'id':'i','display_name':'Inbox','is_inbox':True},{'id':'b','display_name':'Bewerbung','is_inbox':False}]
   async def delta_inbox(self,link=None,since=None):return {'value':[],'@odata.deltaLink':BASE+'inbox/messages/delta?$deltatoken=done'}
   async def delta_folder(self,*args,**kwargs):raise GraphError('rate_limited',retry_after=40)
  with self.assertRaises(GraphError) as e:await MultiFolderSync(self.sessions,Fake()).run_once()
  self.assertEqual((e.exception.code,e.exception.retry_after),('partial_sync',40))
  async with self.sessions() as s:
   rows=(await s.execute(select(SyncCursor))).scalars().all();self.assertEqual(len(rows),2)
   self.assertEqual(sum(bool(r.delta_link) for r in rows),1)

 async def test_authenticated_folder_read_and_scope(self):
  from app.main import app
  async with self.sessions.begin() as s:s.add(Account(id='a',provider='m',external_id='a'))
  async with self.sessions.begin() as s:s.add(Folder(id='f',account_id='a',provider_id='custom',display_name='Folder'))
  async with self.sessions.begin() as s:s.add(Message(id='m',account_id='a',folder_id='f',is_read=False,received_at=utcnow(),body='<p>Example body</p>'))
  app.state.engine=self.engine
  class Settings:mail_sync_lookback_months=1
  app.state.settings=Settings()
  with patch.dict(os.environ,{'EMAIL_AGENT_API_TOKEN':'secret'}):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
    self.assertEqual((await client.get('/api/v1/folders')).status_code,401)
    headers={'Authorization':'Bearer secret'}
    self.assertEqual((await client.get('/api/v1/folders',headers=headers)).json()['items'][0]['name'],'Folder')
    self.assertEqual((await client.get('/api/v1/folders/f/messages',headers=headers)).json()['count'],1)
    self.assertEqual((await client.get('/api/v1/folders/f/messages/m',headers=headers)).json()['body_text'],'Example body')
    self.assertEqual((await client.get('/api/v1/folders/wrong/messages/m',headers=headers)).status_code,404)

 async def test_encoded_folder_id_continuation_allowed(self):
  seen=[]
  def handle(req):
   seen.append(req)
   return httpx.Response(200,json={'value':[],'@odata.deltaLink':BASE+'abc%2Fdef/messages/delta?$deltatoken=ok'})
  graph=GraphClient(Auth(),httpx.MockTransport(handle))
  await graph.delta_folder('abc/def',since=RECENT)
  await graph.delta_folder('abc/def',link=BASE+'abc%2Fdef/messages/delta?$skiptoken=test',since=RECENT)
  self.assertEqual(len(seen),2)

 async def test_malicious_discovery_nextlink_rejected(self):
  def handle(req):
   if req.url.path.endswith('/inbox'):return httpx.Response(200,json={'id':'i'})
   return httpx.Response(200,json={'value':[{'id':'i','displayName':'Inbox','childFolderCount':0}], '@odata.nextLink':'https://evil.invalid/steal'})
  with self.assertRaises(GraphError):await GraphClient(Auth(),httpx.MockTransport(handle)).discover_folders()
