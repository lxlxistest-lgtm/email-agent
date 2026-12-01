import hashlib,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account,AuditEvent,BackgroundTask,Classification,Folder,Message,RuleRun,utcnow
from app.backends.database_queue import DatabaseQueue
from app.services.analysis import Classifier
from app.workers.ai_worker import AIWorker

ROOT=Path(__file__).resolve().parents[1]

class NoModel:
 async def generate_json(self,*args,**kwargs):raise AssertionError('model must not run')


class RulesTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  root=ROOT/'.runtime'/'test-tmp';root.mkdir(parents=True,exist_ok=True);self.tmp=tempfile.TemporaryDirectory(dir=root)
  url='sqlite+aiosqlite:///'+str(Path(self.tmp.name)/'db')
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=dict(os.environ,DATABASE_URL=url,PYTHONPATH=os.pathsep.join(sys.path)),check=True,capture_output=True,timeout=30)
  self.engine=make_engine(url);self.sessions=session_factory(self.engine)
  async with self.sessions.begin() as s:s.add(Account(id='a',provider='m',external_id='a'))
  async with self.sessions.begin() as s:s.add_all([Folder(id='in',account_id='a',provider_id='inbox'),Folder(id='other',account_id='a',provider_id='other')])
  async with self.sessions.begin() as s:s.add_all([
   Message(id='m1',account_id='a',folder_id='in',is_read=False,received_at=utcnow(),subject='Solar offer',sender='store@example.test',body='Discount today'),
   Message(id='m2',account_id='a',folder_id='other',is_read=True,received_at=utcnow(),subject='Solar offer',sender='store@example.test',body='Discount today')])
  from app.main import app
  self.app=app;app.state.engine=self.engine
  class Settings:mail_sync_lookback_months=1
  app.state.settings=Settings()
  self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test',headers={'Authorization':'Bearer secret'})
  self.env=patch.dict(os.environ,{'EMAIL_AGENT_API_TOKEN':'secret'});self.env.start()
 async def asyncTearDown(self):
  self.env.stop();await self.client.aclose();await self.engine.dispose();self.tmp.cleanup()

 def rule(self,name='one',category='newsletter',priority=100,enabled=True,target='other'):
  return {'name':name,'priority':priority,'enabled':enabled,'definition':{'conditions':{'sender_equals':'store@example.test'},'action':{'category':category,'move_to_folder_id':target}}}

 async def create(self,body):
  r=await self.client.post('/api/v1/rules',json=body);self.assertEqual(r.status_code,201,r.text);return r.json()['id']

 async def test_auth_validation_and_create_update(self):
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://test') as c:
   self.assertEqual((await c.get('/api/v1/rules')).status_code,401)
  bad=self.rule();bad['definition']['conditions']={}
  self.assertEqual((await self.client.post('/api/v1/rules',json=bad)).status_code,422)
  bad=self.rule();bad['definition']['action']['shell']='rm'
  self.assertEqual((await self.client.post('/api/v1/rules',json=bad)).status_code,422)
  identity=await self.create(self.rule(enabled=False))
  self.assertFalse((await self.client.get('/api/v1/rules')).json()['items'][0]['enabled'])
  changed=self.rule(enabled=True)
  self.assertEqual((await self.client.put('/api/v1/rules/'+identity,json=changed)).status_code,200)
  async with self.sessions() as s:self.assertEqual(len((await s.execute(select(AuditEvent))).scalars().all()),2)

 async def test_dry_run_is_read_only_outside_inbox_and_history(self):
  identity=await self.create(self.rule())
  response=await self.client.post('/api/v1/rules/'+identity+'/dry-run',json={'limit':100})
  self.assertEqual(response.status_code,200,response.text);result=response.json()
  self.assertEqual((result['scanned'],result['matched'],result['conflicts']),(2,2,0))
  self.assertFalse(result['move_execution_enabled'])
  by_id={x['message_id']:x for x in result['preview']}
  self.assertTrue(by_id['m1']['move_eligible']);self.assertFalse(by_id['m2']['move_eligible'])
  self.assertEqual(by_id['m2']['move_reason'],'source_not_inbox')
  self.assertEqual(len((await self.client.get('/api/v1/rule-runs')).json()['items']),1)
  async with self.sessions() as s:
   messages=(await s.execute(select(Message))).scalars().all()
   self.assertEqual({m.id:m.folder_id for m in messages},{'m1':'in','m2':'other'})
   self.assertFalse(messages[0].is_deleted);self.assertEqual(len((await s.execute(select(RuleRun))).scalars().all()),1)

 async def test_priority_conflicts_disabled_and_individual_preview(self):
  await self.create(self.rule('a','newsletter',20))
  second=await self.create(self.rule('b','finance',20))
  disabled=await self.create(self.rule('c','personal',1,False))
  result=(await self.client.post('/api/v1/rules/dry-run',json={})).json()
  self.assertEqual((result['matched'],result['conflicts']),(0,2))
  single=(await self.client.post('/api/v1/rules/'+disabled+'/dry-run',json={})).json()
  self.assertEqual(single['matched'],2)
  await self.client.put('/api/v1/rules/'+second,json=self.rule('b','finance',30))
  result=(await self.client.post('/api/v1/rules/dry-run',json={})).json()
  self.assertEqual((result['matched'],result['conflicts']),(2,0))
  self.assertTrue(all(x['category']=='newsletter' for x in result['preview']))

 async def test_missing_body_is_indeterminate_and_history_is_stable(self):
  definition=self.rule();definition['definition']['conditions']={'body_contains':'discount'}
  identity=await self.create(definition)
  async with self.sessions.begin() as s:
   message=await s.get(Message,'m2');message.body=None
  result=(await self.client.post('/api/v1/rules/'+identity+'/dry-run',json={})).json()
  self.assertEqual((result['matched'],result['indeterminate']),(1,1))
  old=result['preview'];changed=self.rule(category='finance')
  await self.client.put('/api/v1/rules/'+identity,json=changed)
  history=(await self.client.get('/api/v1/rule-runs/'+result['run_id'])).json()
  self.assertEqual(history['preview'],old);self.assertEqual(history['rule_set_digest'],result['rule_set_digest'])

 async def test_rule_applies_before_model_and_conflict_defers(self):
  await self.create(self.rule())
  key='classify:v1:m1:'+hashlib.sha256(b'Discount today').hexdigest()
  queue=DatabaseQueue(self.sessions);await queue.enqueue('m1','classify',key)
  await AIWorker(queue,NoModel(),{'classify':Classifier(self.sessions,'model').handle}).process_one()
  async with self.sessions() as s:
   result=(await s.execute(select(Classification))).scalar_one()
   self.assertEqual((result.category,result.method),('newsletter','custom_rule'))
  await self.create(self.rule('conflict','finance',100))
  key='classify:v1:m2:'+hashlib.sha256(b'Discount today').hexdigest()
  await queue.enqueue('m2','classify',key)
  await AIWorker(queue,NoModel(),{'classify':Classifier(self.sessions,'model').handle}).process_one()
  async with self.sessions() as s:
   task=(await s.execute(select(BackgroundTask).where(BackgroundTask.message_id=='m2'))).scalar_one()
   self.assertEqual((task.state,task.error_code),('queued','rule_conflict'))
