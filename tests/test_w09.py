import hashlib,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from sqlalchemy import select,update
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account,AuditEvent,AutoMoveIntent,BackgroundTask,Folder,Message,MessageAlias,MoveLock,MoveOperation,Rule,utcnow
from app.adapters.graph.client import GraphError
from app.adapters.graph.move import MoveGraph
from app.backends.database_queue import DatabaseQueue
from app.domain.rules import RuleDefinition
from app.services.analysis import Classifier
from app.services.moves import MoveError,MoveService
from app.workers.ai_worker import AIWorker
from app.workers.auto_moves import AutoMoveWorker

ROOT=Path(__file__).resolve().parents[1]
class FakeGraph:
 def __init__(self):self.folder='remote-inbox';self.read=False;self.posts=0;self.fail=None
 async def identity(self):return 'a'
 async def inbox_id(self):return 'remote-inbox'
 async def message(self,identity):return {'id':identity,'parentFolderId':self.folder,'isRead':self.read}
 async def move(self,identity,destination):
  self.posts+=1;self.folder=destination
  if self.fail=='timeout':raise GraphError('network_error')
  return {'id':identity,'parentFolderId':destination,'isRead':not self.read if self.fail=='read_changed' else self.read}

class W09Tests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  root=ROOT/'.runtime'/'test-tmp';root.mkdir(parents=True,exist_ok=True);self.tmp=tempfile.TemporaryDirectory(dir=root)
  url='sqlite+aiosqlite:///'+str(Path(self.tmp.name)/'db')
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=dict(os.environ,DATABASE_URL=url,PYTHONPATH=os.pathsep.join(sys.path)),check=True,capture_output=True,timeout=30)
  self.engine=make_engine(url);self.sessions=session_factory(self.engine);self.graph=FakeGraph()
  async with self.sessions.begin() as s:s.add(Account(id='a',provider='m',external_id='a'))
  async with self.sessions.begin() as s:s.add_all([Folder(id='in',account_id='a',provider_id='inbox'),Folder(id='dst',account_id='a',provider_id='remote-target')])
  async with self.sessions.begin() as s:s.add(Message(id='m',account_id='a',folder_id='in',is_read=False,received_at=utcnow(),subject='Hello',sender='test@example.com',body='Sample body'))
  async with self.sessions.begin() as s:s.add(MessageAlias(id='alias',account_id='a',message_id='m',provider_id='immutable-id'))
 async def asyncTearDown(self):await self.engine.dispose();self.tmp.cleanup()
 def service(self,dry=True,auto=False):return MoveService(self.sessions,self.graph,dry,auto)

 async def test_default_dryrun_and_source_limit(self):
  s=self.service();op,state=await s.start('m','dst','test_request_key_001');self.assertEqual(state,'dry_run');self.assertEqual(self.graph.posts,0)
  self.assertEqual(await s.start('m','dst','test_request_key_001'),(op,'dry_run'))
  async with self.sessions.begin() as db:
   m=await db.get(Message,'m');m.folder_id='dst'
  with self.assertRaises(MoveError):await s.start('m','in','test_request_key_002')

 async def test_confirmed_move_and_explicit_undo_preserve_read(self):
  s=self.service(False);op,state=await s.start('m','dst','test_request_key_003');self.assertEqual(state,'completed');self.assertEqual(self.graph.posts,1)
  undo,state=await s.undo(op,'undo_request_key_001');self.assertEqual(state,'completed');self.assertEqual(self.graph.posts,2)
  async with self.sessions() as db:
   m=await db.get(Message,'m');self.assertEqual((m.folder_id,m.is_read),('in',False))
   self.assertEqual(len((await db.execute(select(MoveLock))).scalars().all()),0)
   self.assertGreaterEqual(len((await db.execute(select(AuditEvent))).scalars().all()),4)

 async def test_unknown_never_retries_and_review_keeps_lock(self):
  self.graph.fail='timeout';s=self.service(False)
  op,state=await s.start('m','dst','test_request_key_004');self.assertEqual(state,'unknown')
  self.assertEqual(await s.start('m','dst','test_request_key_004'),(op,'unknown'));self.assertEqual(self.graph.posts,1)
  with self.assertRaises(MoveError):await s.start('m','dst','test_request_key_005')
  self.assertEqual(await s.review(op),'target')
  async with self.sessions() as db:
   self.assertEqual((await db.get(MoveOperation,op)).state,'needs_review')
   self.assertIsNotNone(await db.get(MoveLock,'m'))

 async def test_read_state_mismatch_and_remote_location_changed(self):
  self.graph.fail='read_changed';s=self.service(False)
  op,state=await s.start('m','dst','test_request_key_006');self.assertEqual(state,'unknown')
  self.assertEqual(self.graph.posts,1)
  async with self.sessions() as db:self.assertIsNotNone(await db.get(MoveLock,'m'))

 async def test_wrong_account_blocks_without_write(self):
  async def wrong_identity():return 'different-account'
  self.graph.identity=wrong_identity
  op,state=await self.service(False).start('m','dst','test_wrong_account_001')
  self.assertEqual(state,'blocked');self.assertEqual(self.graph.posts,0)
  async with self.sessions() as db:self.assertIsNone(await db.get(MoveLock,'m'))

 async def test_review_cannot_interrupt_active_operation(self):
  async with self.sessions.begin() as db:
   db.add(MoveOperation(id='active',request_key='active_request_001',message_id='m',source_folder_id='in',target_folder_id='dst',kind='manual',state='submitting'))
  with self.assertRaises(MoveError):await self.service(False).review('active')
  self.assertEqual(self.graph.posts,0)

 async def test_automatic_requires_rule_and_switch(self):
  with self.assertRaises(MoveError):await self.service(False,True).start('m','dst','test_request_key_007','automatic')
  definition=RuleDefinition.model_validate({'conditions':{'sender_equals':'test@example.com'},'action':{'category':'other','move_to_folder_id':'dst'}})
  async with self.sessions.begin() as s:s.add(Rule(id='r',name='rule',enabled=True,priority=1,definition=definition.model_dump_json()))
  op,state=await self.service(False,False).start('m','dst','test_request_key_008','automatic')
  self.assertEqual(state,'dry_run');self.assertEqual(self.graph.posts,0)
  op,state=await self.service(False,True).start('m','dst','test_request_key_009','automatic')
  self.assertEqual(state,'completed');self.assertEqual(self.graph.posts,1)

 async def test_rule_classification_plans_once_and_interrupted_does_not_retry(self):
  definition=RuleDefinition.model_validate({'conditions':{'sender_equals':'test@example.com'},'action':{'category':'other','move_to_folder_id':'dst'}})
  async with self.sessions.begin() as s:s.add(Rule(id='r',name='rule',enabled=True,priority=1,definition=definition.model_dump_json()))
  queue=DatabaseQueue(self.sessions);await queue.enqueue('m','classify','classify:v1:m:'+hashlib.sha256(b'Sample body').hexdigest())
  await AIWorker(queue,None,{'classify':Classifier(self.sessions,'model',auto_move_enabled=True).handle}).process_one()
  async with self.sessions() as s:self.assertEqual((await s.execute(select(AutoMoveIntent.state))).scalar_one(),'queued')
  worker=AutoMoveWorker(self.sessions,self.service(False,True));self.assertTrue(await worker.process_one());self.assertEqual(self.graph.posts,1)
  async with self.sessions.begin() as s:
   intent=(await s.execute(select(AutoMoveIntent))).scalar_one();intent.state='processing'
  await worker.recover_interrupted()
  async with self.sessions() as s:self.assertEqual((await s.execute(select(AutoMoveIntent.state))).scalar_one(),'needs_review')
  self.assertFalse(await worker.process_one());self.assertEqual(self.graph.posts,1)

class RecoveryTests(W09Tests):
 async def interrupted(self):
  self.graph.fail='timeout'
  op,state=await self.service(False).start('m','dst','recover_request_001')
  async with self.sessions.begin() as s:
   record=await s.get(MoveOperation,op);record.state='submitting'
  return op

 async def test_inspect_then_accept_target_and_repeat(self):
  from app.services.recover_moves import recover
  op=await self.interrupted()
  self.assertEqual((await recover(self.sessions,self.graph,op))['state'],'needs_review')
  self.assertEqual((await recover(self.sessions,self.graph,op,'accept_target'))['state'],'completed')
  self.assertEqual((await recover(self.sessions,self.graph,op,'accept_target'))['observation'],'terminal')
  self.assertEqual(self.graph.posts,1)
  async with self.sessions() as s:self.assertIsNone(await s.get(MoveLock,'m'))

 async def test_source_close_and_mismatch_keeps_lock(self):
  from app.services.recover_moves import recover
  op=await self.interrupted();self.graph.read=True
  with self.assertRaises(MoveError):await recover(self.sessions,self.graph,op,'accept_target')
  async with self.sessions() as s:self.assertIsNotNone(await s.get(MoveLock,'m'))
  self.graph.folder='remote-inbox'
  self.assertEqual((await recover(self.sessions,self.graph,op,'close_source'))['state'],'resolved_source')
  self.assertEqual(self.graph.posts,1)

 async def test_active_process_guard_and_offline_keep_lock(self):
  from app.services.recover_moves import recover
  from app.services.move_guard import move_guard
  op=await self.interrupted()
  with move_guard(self.sessions):
   with self.assertRaises(RuntimeError):await recover(self.sessions,self.graph,op)
   with self.assertRaises(MoveError):await self.service(False).start('m','dst','another_request_001')
  async def offline(identity):raise GraphError('offline')
  self.graph.message=offline
  with self.assertRaises(GraphError):await recover(self.sessions,self.graph,op)
  async with self.sessions() as s:self.assertIsNotNone(await s.get(MoveLock,'m'))

class GraphMoveTests(unittest.IsolatedAsyncioTestCase):
 async def test_fixed_post_and_write_scope(self):
  calls=[]
  class Auth:
   async def access_token(self,scopes=None):calls.append(scopes);return 'token'
  def handler(req):
   self.assertEqual(req.method,'POST');self.assertEqual(req.url.host,'graph.microsoft.com');self.assertTrue(req.url.path.endswith('/move'))
   return httpx.Response(201,json={'id':'id','parentFolderId':'folder','isRead':False})
  graph=MoveGraph(Auth(),httpx.MockTransport(handler))
  await graph.move('id','folder');self.assertEqual(calls,[['Mail.ReadWrite']])
