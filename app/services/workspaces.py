"""Single-process runtime registry with physical SQLite isolation per login user."""
import asyncio,os
from dataclasses import replace
from pathlib import Path
from uuid import UUID
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import WebUser,LegacyWorkspaceOwner
from app.adapters.graph.auth import MicrosoftAuth,TokenStore
from app.adapters.graph.client import GraphClient
from app.services.sync_control import SyncControl
from app.services.sync import InboxSync
from app.services.multifolder_sync import MultiFolderSync
from app.ops.bootstrap import migrate

class Workspace:
 def __init__(self,directory,engine,settings,llm):
  self.directory,self.engine,self.settings,self.llm=directory,engine,settings,llm
  self.control=SyncControl(engine,builder=self.build_sync,data_dir=directory)
  self.tasks=[]
 def auth(self):
  return MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID',''),os.environ.get('GRAPH_TENANT','consumers'),TokenStore(str(self.directory/'graph-token-cache.enc'),os.environ.get('GRAPH_TOKEN_CACHE_KEY','')))
 def build_sync(self,engine):
  auth=self.auth();graph=GraphClient(auth);cfg=self.settings
  policy=getattr(self.control,'current_policy',None)
  lookback=policy.lookback_months if policy is not None else cfg.mail_sync_lookback_months
  scope=policy.sync_scope if policy is not None else cfg.mail_sync_scope
  factory=MultiFolderSync if scope=='all' else InboxSync
  return factory(session_factory(engine),graph,lookback),auth.store.path
 async def start(self):
  if self.tasks or not self.settings.mail_sync_enabled:return
  from app.services.sync_config import load_sync_policy
  sessions=session_factory(self.engine)
  self.control.current_policy=await load_sync_policy(sessions,self.settings)
  self.tasks.append(asyncio.create_task(self.control.schedule(self.settings.mail_sync_interval,policy_loader=lambda: load_sync_policy(sessions,self.settings))))
  if self.settings.ai_worker_enabled:
   from app.backends.database_queue import DatabaseQueue
   from app.services.model_config import ConfiguredClassifier
   from app.workers.ai_worker import AIWorker
   classify=ConfiguredClassifier(sessions,self.settings,self.llm,auto_move_enabled=False)
   self.tasks.append(asyncio.create_task(AIWorker(DatabaseQueue(sessions),self.llm,{'classify':classify.handle}).run_forever()))
   if self.settings.embedding_model and self.llm is not None:
    from app.services.rag import RagIndexer
    self.tasks.append(asyncio.create_task(RagIndexer(sessions,self.llm,self.settings.embedding_model,self.settings.mail_sync_lookback_months).run_forever()))
 async def close(self):
  for task in self.tasks:task.cancel()
  await asyncio.gather(*self.tasks,return_exceptions=True)
  self.control.cancel()
  if self.control.task:await self.control.task
  await self.engine.dispose()

class LegacyWorkspace(Workspace):
 """Reuse the explicitly assigned owner's original data, cache and running controls."""
 def __init__(self,app):
  self.directory=Path(os.environ['DATA_DIR']).resolve()
  self.engine,self.settings,self.llm=app.state.engine,app.state.settings,app.state.llm
  self.control=app.state.sync_control
  self.tasks=[]
 def auth(self):
  return MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID',''),os.environ.get('GRAPH_TENANT','consumers'),TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH',''),os.environ.get('GRAPH_TOKEN_CACHE_KEY','')))
 async def start(self):pass  # Root lifespan owns these workers; never launch duplicates.
 async def close(self):pass  # Root lifespan also owns this engine and coordinator.


class WorkspaceManager:
 def __init__(self,app):self.app=app;self.items={};self.lock=asyncio.Lock();self.flows={}
 async def get(self,user):
  key=str(UUID(user.id))
  async with self.lock:
   if key in self.items:return self.items[key]
   async with session_factory(self.app.state.engine)() as session:
    binding=await session.get(LegacyWorkspaceOwner,1)
   if binding and binding.user_id==key:
    workspace=LegacyWorkspace(self.app);self.items[key]=workspace;return workspace
   root=os.environ.get('DATA_DIR')
   if not root:raise RuntimeError('DATA_DIR_required_for_web_accounts')
   parent=Path(root).resolve()/'users';parent.mkdir(mode=0o700,parents=True,exist_ok=True)
   directory=parent/key
   directory.mkdir(parents=True,mode=0o700,exist_ok=True)
   for name in ('tmp','backups'):(directory/name).mkdir(mode=0o700,exist_ok=True)
   db=directory/'email-agent.db'
   await asyncio.to_thread(migrate,db,directory/'backups')
   db.chmod(0o600)
   cfg=replace(self.app.state.settings,database_url='sqlite+aiosqlite:///'+str(db),mail_sync_enabled=user.graph_connected,auto_move_enabled=False)
   workspace=Workspace(directory,make_engine(cfg.database_url),cfg,self.app.state.llm)
   self.items[key]=workspace
   await workspace.start()
   return workspace
 async def restore(self):
  if self.app.state.engine is None:return
  async with session_factory(self.app.state.engine)() as s:
   users=(await s.execute(select(WebUser).where(WebUser.graph_connected.is_(True)))).scalars().all()
  for user in users:
   try:await self.get(user)
   except Exception:
    __import__('logging').getLogger('email_agent.auth').error('Workspace startup deferred; no sensitive details logged')
 async def close(self):
  # Stop authorization polling before disposing workspace engines.
  for flow in self.flows.values():
   if flow.get('cancel'):flow['cancel'].set()
  await asyncio.gather(*(flow['task'] for flow in self.flows.values() if flow.get('task')),return_exceptions=True)
  await asyncio.gather(*(w.close() for w in self.items.values()))

 async def connect(self,user):
  from fastapi import HTTPException
  import threading
  from app.adapters.db.models import AuditEvent
  old=self.flows.get(user.id)
  if old and old['state']=='pending':return self.flow_view(user.id)
  if user.graph_connected:return {'state':'connected'}
  if sum(f['state']=='pending' for f in self.flows.values())>=2:raise HTTPException(429,'authorization_busy')
  workspace=await self.get(user)
  ready=asyncio.get_running_loop().create_future();loop=asyncio.get_running_loop()
  state={'state':'pending','cancel':threading.Event()};self.flows[user.id]=state
  def present(uri,code):
   def publish():
    state.update(verification_uri=uri,user_code=code)
    if not ready.done():ready.set_result(True)
   loop.call_soon_threadsafe(publish)
  async def complete():
   try:
    auth=workspace.auth();store=getattr(auth,'store',None)
    if store is not None and store.path.exists():
     await auth.access_token()
     if not ready.done():ready.set_result(True)
    else:await asyncio.to_thread(auth.authorize,present,state['cancel'])
    async with session_factory(self.app.state.engine).begin() as s:
     saved=await s.get(WebUser,user.id);saved.graph_connected=True
     s.add(AuditEvent(action='web_mail_connected',target_id=user.id,outcome='success'))
    workspace.settings=replace(workspace.settings,mail_sync_enabled=True)
    await workspace.start();state['state']='connected'
   except Exception:
    state['state']='failed'
    if not ready.done():ready.set_result(False)
   finally:
    state.pop('user_code',None);state.pop('verification_uri',None)
  state['task']=asyncio.create_task(complete())
  try:
   if not await asyncio.wait_for(asyncio.shield(ready),20):raise HTTPException(503,'mail_authorization_failed')
  except asyncio.TimeoutError:
   state['cancel'].set();raise HTTPException(503,'mail_authorization_timeout') from None
  return self.flow_view(user.id)
 def flow_view(self,user_id):
  state=self.flows.get(user_id,{})
  return {k:v for k,v in state.items() if k in ('state','verification_uri','user_code')} or {'state':'disconnected'}
