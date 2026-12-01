"""Single-process durable automatic-move dispatcher; never replays interrupted writes."""
import asyncio,logging
from sqlalchemy import select,update
from app.adapters.db.models import AuditEvent,AutoMoveIntent,MoveOperation
from app.services.moves import MoveError

logger=logging.getLogger('email_agent.moves')

class AutoMoveWorker:
 def __init__(self,sessions,service):self.sessions,self.service=sessions,service
 async def recover_interrupted(self):
  async with self.sessions.begin() as s:
   interrupted=(await s.execute(select(AutoMoveIntent).where(AutoMoveIntent.state=='processing'))).scalars().all()
   for intent in interrupted:
    intent.state='needs_review'
    s.add(AuditEvent(action='auto_move_interrupted',target_id=intent.id,outcome='needs_review'))
 async def process_one(self):
  async with self.sessions.begin() as s:
   candidate=(await s.execute(select(AutoMoveIntent).where(AutoMoveIntent.state=='queued').order_by(AutoMoveIntent.created_at).limit(1))).scalar_one_or_none()
   if not candidate:return False
   identity,task_id,message_id,target=candidate.id,candidate.task_id,candidate.message_id,candidate.target_folder_id
   result=await s.execute(update(AutoMoveIntent).where(AutoMoveIntent.id==identity,AutoMoveIntent.state=='queued').values(state='processing'))
   if result.rowcount!=1:return False
   s.add(AuditEvent(action='auto_move_started',target_id=identity,outcome='processing'))
  try:
   operation,state=await self.service.start(message_id,target,'auto_'+task_id.replace('-',''),kind='automatic')
  except Exception:
   operation=None;state='needs_review'
  async with self.sessions.begin() as s:
   intent=await s.get(AutoMoveIntent,identity)
   intent.operation_id=operation
   intent.state='completed' if state=='completed' else 'needs_review'
   s.add(AuditEvent(action='auto_move_finished',target_id=identity,outcome=intent.state))
  return True
 async def run_forever(self):
  await self.recover_interrupted()
  while True:
   try:processed=await self.process_one()
   except Exception:
    logger.error('Automatic move dispatcher failed');processed=False
   if not processed:await asyncio.sleep(5)
