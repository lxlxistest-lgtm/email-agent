import json,unittest
from datetime import timedelta
import httpx
from sqlalchemy import select
from app.adapters.db.models import Message,AuditEvent,RetentionSettings,utcnow
from app.config import Settings
from tests import test_w08 as fixtures

class WorkbenchTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  await fixtures.RulesTests.asyncSetUp(self)
  self.app.state.settings=Settings()
  self.app.state.llm=None
 async def asyncTearDown(self):await fixtures.RulesTests.asyncTearDown(self)

 async def test_auth_static_and_security(self):
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://test') as c:
   for path in ('/api/v1/overview','/api/v1/settings','/api/v1/events','/api/v1/audit','/api/v1/model-status','/api/v1/classification-history'):
    self.assertEqual((await c.get(path)).status_code,401)
   self.assertEqual((await c.put('/api/v1/settings/retention',headers={'Origin':'https://evil.invalid'},json={'months':3})).status_code,401)
   r=await c.get('/');self.assertEqual(r.status_code,200)
   self.assertIn('frame-ancestors',r.headers['content-security-policy']);self.assertEqual(r.headers['cache-control'],'no-store')
   self.assertEqual(r.headers['x-frame-options'],'DENY')
   self.assertIn('camera=()',r.headers['permissions-policy'])
   self.assertEqual((await self.client.post('/api/v1/assistant',json={'question':'hi','unexpected':1})).status_code,422)
   self.assertEqual((await self.client.post('/api/v1/summaries',json={'mode':'today','unexpected':1})).status_code,422)
   js=await c.get('/assets/app.js');self.assertEqual(js.status_code,200)
   for unsafe in ('innerHTML','localStorage','sessionStorage'):self.assertNotIn(unsafe,js.text)
   self.assertNotIn('secret',r.text)

 async def test_overview_counts_and_config_redaction(self):
  data=(await self.client.get('/api/v1/overview')).json()
  self.assertEqual((data['total'],data['unread'],data['today']),(1,1,1))
  self.assertTrue(data['dry_run']);self.assertFalse(data['auto_move_enabled'])
  settings=(await self.client.get('/api/v1/settings')).json()
  self.assertEqual(settings['body_retention_months'],1)
  for private in ('database_url','llm_base_url','token','key'):self.assertNotIn(private,settings)

 async def test_retention_persistence_cleanup_and_no_mail_state_change(self):
  async with self.sessions.begin() as s:
   m=await s.get(Message,'m1');m.body_stored_at=utcnow()-timedelta(days=100)
   m=await s.get(Message,'m2');m.body_stored_at=utcnow()
  for invalid in (0,121,True,'2'):
   self.assertEqual((await self.client.put('/api/v1/settings/retention',json={'months':invalid})).status_code,422)
  r=await self.client.put('/api/v1/settings/retention',json={'months':2})
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['cleared'],1)
  async with self.sessions() as s:
   old=await s.get(Message,'m1');new=await s.get(Message,'m2')
   self.assertIsNone(old.body);self.assertEqual((old.folder_id,old.is_read,old.is_deleted),('in',False,False))
   self.assertIsNotNone(new.body)
   self.assertEqual((await s.get(RetentionSettings,1)).body_retention_months,2)
   actions=(await s.execute(select(AuditEvent.action))).scalars().all()
   self.assertIn('retention_updated',actions);self.assertIn('expired_local_bodies_cleared',actions)
  self.assertEqual((await self.client.get('/api/v1/settings')).json()['body_retention_months'],2)
  await self.client.put('/api/v1/settings/retention',json={'months':12})
  async with self.sessions() as s:self.assertIsNone((await s.get(Message,'m1')).body)

 async def test_sse_snapshot_reconnect_and_disconnect(self):
  from starlette.requests import Request
  from app.api.workbench import events
  async def receive():return {'type':'http.request','body':b'','more_body':False}
  for last_id in (None,'99999'):
   headers=[(b'authorization',b'Bearer secret')]
   if last_id:headers.append((b'last-event-id',last_id.encode()))
   request=Request({'type':'http','method':'GET','path':'/api/v1/events','headers':headers,'app':self.app},receive)
   response=await events(request)
   frame=await anext(response.body_iterator)
   self.assertIn('event: snapshot',frame);self.assertNotIn('body',frame)
   data=json.loads(frame.split('data: ')[1]);self.assertEqual(data['total'],1)
   await response.body_iterator.aclose()

  # Revoked credentials and disconnected clients must not receive another snapshot.
  request=Request({'type':'http','method':'GET','path':'/api/v1/events','headers':[(b'authorization',b'Bearer revoked')],'app':self.app},receive)
  response=await events(request)
  with self.assertRaises(StopAsyncIteration):await anext(response.body_iterator)
  async def disconnected():return {'type':'http.disconnect'}
  request=Request({'type':'http','method':'GET','path':'/api/v1/events','headers':[(b'authorization',b'Bearer secret')],'app':self.app},disconnected)
  response=await events(request)
  with self.assertRaises(StopAsyncIteration):await anext(response.body_iterator)

 async def test_manual_retry_failed_tasks_requires_auth_and_requeues_only_failed(self):
  from app.adapters.db.models import BackgroundTask
  async with self.sessions.begin() as s:
   s.add(BackgroundTask(id='t-fail',message_id='m1',kind='classify',idempotency_key='k-fail',state='failed',attempts=3,error_code='invalid_response'))
   s.add(BackgroundTask(id='t-done',message_id='m2',kind='classify',idempotency_key='k-done',state='completed',attempts=1))
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://test') as unauth:
   self.assertEqual((await unauth.post('/api/v1/tasks/retry-failed')).status_code,401)
  r=await self.client.post('/api/v1/tasks/retry-failed')
  self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(r.json(),{'requeued':1})
  async with self.sessions() as s:
   failed_row=await s.get(BackgroundTask,'t-fail')
   done_row=await s.get(BackgroundTask,'t-done')
   self.assertEqual((failed_row.state,failed_row.attempts,failed_row.error_code),('queued',0,None))
   self.assertEqual((done_row.state,done_row.attempts),('completed',1))

 async def test_folder_messages_include_latest_classification_category(self):
  from app.adapters.db.models import BackgroundTask, Classification
  async with self.sessions.begin() as s:
   s.add(Message(id='m3',account_id='a',folder_id='in',is_read=True,received_at=utcnow(),body='plain'))
   s.add(BackgroundTask(id='t-c1',message_id='m1',kind='classify',idempotency_key='k-c1',state='completed',attempts=1))
   s.add(Classification(task_id='t-c1',message_id='m1',category='application',confidence=0.9,summary='s',action_required=True,suggested_folder=None,quote='q',method='ollama',model='m',version='v1'))
  r=await self.client.get('/api/v1/folders/in/messages')
  self.assertEqual(r.status_code,200,r.text)
  by_id={item['id']:item for item in r.json()['items']}
  self.assertEqual(by_id['m1']['category'],'application')
  self.assertIs(by_id['m1']['action_required'],True)
  self.assertIsNone(by_id['m3']['category'])

 async def test_dashboard_and_search_auth_offline_and_filters(self):
  from app.adapters.db.models import BackgroundTask, Classification
  async with self.sessions.begin() as s:
   s.add(Message(id='m_app',account_id='a',folder_id='in',is_read=False,received_at=utcnow(),subject='Interview invite',sender='hr@company.de',body='Please attend interview tomorrow'))
   await s.flush()
   s.add(BackgroundTask(id='t_app',message_id='m_app',kind='classify',idempotency_key='k_app',state='completed',attempts=1))
   await s.flush()
   s.add(Classification(task_id='t_app',message_id='m_app',category='application',confidence=0.95,summary='Interview invitation',action_required=True,suggested_folder=None,quote='attend interview',method='ollama',model='m',version='v1'))
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://test') as unauth:
   self.assertEqual((await unauth.get('/api/v1/dashboard')).status_code,401)
   self.assertEqual((await unauth.post('/api/v1/search',json={'query':'interview'})).status_code,401)
  self.assertEqual((await self.client.post('/api/v1/search',json={'query':'x','unexpected':1})).status_code,422)

  # Offline dashboard (llm=None) works cleanly with exact DB counts
  dash=await self.client.get('/api/v1/dashboard?timezone=Europe/Berlin')
  self.assertEqual(dash.status_code,200,dash.text)
  d=dash.json()
  self.assertEqual(d['stats']['important_count'],1)
  self.assertEqual(d['stats']['pending_reply_count'],1)
  self.assertEqual(d['priority_emails'][0]['id'],'m_app')
  self.assertEqual(d['categories'][0]['category'],'application')

  # Keyword search & filter-only search work offline without LLM
  kw=await self.client.post('/api/v1/search',json={'query':'interview','mode':'keyword','filters':{'category':'application','unread_only':True,'action_required_only':True}})
  self.assertEqual(kw.status_code,200,kw.text)
  self.assertEqual([x['id'] for x in kw.json()['results']],['m_app'])

  # Smart & AI modes degrade cleanly when LLM is offline
  smart=await self.client.post('/api/v1/search',json={'query':'interview','mode':'smart'})
  self.assertEqual(smart.status_code,200)
  self.assertIn('embedding_offline_degraded',smart.json()['warnings'])
  self.assertEqual([x['id'] for x in smart.json()['results']],['m_app'])

  ai=await self.client.post('/api/v1/search',json={'query':'interview','mode':'ai'})
  self.assertEqual(ai.status_code,200)
  self.assertIn('llm_offline_degraded',ai.json()['warnings'])
  self.assertEqual([x['id'] for x in ai.json()['results']],['m_app'])
