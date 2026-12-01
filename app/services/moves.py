"""Move orchestration; unknown outcomes retain a lock and never auto-retry."""
import re
from sqlalchemy import delete,select,update
from sqlalchemy.exc import IntegrityError
from app.adapters.db.models import Account,AuditEvent,Folder,Message,MessageAlias,MoveLock,MoveOperation,new_id,utcnow
from app.adapters.graph.client import GraphError
from app.domain.mail_text import clean_text
from app.services.rules import choose
from app.services.sync import months_before


class MoveError(Exception):pass


class MoveService:
 def __init__(self,sessions,graph,dry_run=True,auto_enabled=False,lookback_months=1):
  self.sessions,self.graph,self.dry_run,self.auto_enabled,self.lookback_months=sessions,graph,dry_run,auto_enabled,lookback_months

 async def start(self,*args,**kwargs):
  from app.services.move_guard import move_guard
  try:
   with move_guard(self.sessions):return await self._start(*args,**kwargs)
  except RuntimeError:raise MoveError('move_or_recovery_active') from None

 async def _start(self,message_id,target_id,request_key,kind='manual',original_id=None):
  if kind not in ('manual','automatic','undo') or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}',request_key):raise MoveError('invalid_request')
  async with self.sessions() as s:
   existing=(await s.execute(select(MoveOperation).where(MoveOperation.request_key==request_key))).scalar_one_or_none()
   if existing:
    if (existing.message_id,existing.target_folder_id,existing.kind,existing.original_id)!=(message_id,target_id,kind,original_id):raise MoveError('request_key_conflict')
    return existing.id,existing.state
  try:
   async with self.sessions.begin() as s:
    message=await s.get(Message,message_id);target=await s.get(Folder,target_id)
    if not message or not target or not message.folder_id or not message.received_at:raise MoveError('message_or_folder_unavailable')
    from datetime import timezone
    received=message.received_at.replace(tzinfo=message.received_at.tzinfo or timezone.utc)
    if received<months_before(utcnow(),self.lookback_months) or message.is_deleted:raise MoveError('outside_scope')
    source=await s.get(Folder,message.folder_id)
    if not source or source.account_id!=message.account_id or target.account_id!=message.account_id or source.id==target.id:raise MoveError('folder_conflict')
    if kind!='undo' and source.provider_id!='inbox':raise MoveError('source_not_inbox')
    if kind=='undo':
     original=await s.get(MoveOperation,original_id) if original_id else None
     if not original or original.state!='completed' or original.kind not in ('manual','automatic') or original.message_id!=message.id or original.target_folder_id!=source.id or original.source_folder_id!=target.id or target.provider_id!='inbox':raise MoveError('undo_not_allowed')
    if kind=='automatic':
     chosen,conflict=await choose(s,message,clean_text(message.body))
     if conflict or not chosen or chosen[1].action.move_to_folder_id!=target.id:raise MoveError('rule_not_authorized')
    identities=(await s.execute(select(MessageAlias.provider_id).where(MessageAlias.message_id==message.id,MessageAlias.account_id==message.account_id))).scalars().all()
    if len(identities)!=1:raise MoveError('message_identity_uncertain')
    state='dry_run' if self.dry_run or (kind=='automatic' and not self.auto_enabled) else 'in_flight'
    op=MoveOperation(id=new_id(),request_key=request_key,message_id=message.id,source_folder_id=source.id,target_folder_id=target.id,kind=kind,state=state,original_id=original_id)
    s.add(op);await s.flush()
    if state!='dry_run':s.add(MoveLock(message_id=message.id,operation_id=op.id))
    s.add(AuditEvent(action='move_requested',target_id=op.id,outcome=state))
    op_id=op.id; identity=identities[0]; source_provider=source.provider_id;target_provider=target.provider_id
    account=await s.get(Account,message.account_id);account_identity=account.external_id if account else None
  except IntegrityError:
   async with self.sessions() as s:
    prior=(await s.execute(select(MoveOperation).where(MoveOperation.request_key==request_key))).scalar_one_or_none()
    if prior and (prior.message_id,prior.target_folder_id,prior.kind,prior.original_id)==(message_id,target_id,kind,original_id):return prior.id,prior.state
   raise MoveError('move_already_active') from None
  if state=='dry_run':return op_id,state
  # Persist the attempt before external activity. A crash is resolved by review, not retry.
  try:
   if not account_identity or await self.graph.identity()!=account_identity:raise MoveError('account_mismatch')
   inbox_id=await self.graph.inbox_id()
   source_remote=inbox_id if source_provider=='inbox' else source_provider
   target_remote=inbox_id if target_provider=='inbox' else target_provider
   before=await self.graph.message(identity)
   if before['id']!=identity or before['parentFolderId']!=source_remote:
    await self._finish(op_id,'blocked','remote_location_changed',release=True);return op_id,'blocked'
   async with self.sessions.begin() as s:
    op=await s.get(MoveOperation,op_id);current=await s.get(Message,message_id)
    if not current or current.folder_id!=op.source_folder_id:
     raise MoveError('local_location_changed')
    if kind=='automatic':
     selected,conflict=await choose(s,current,clean_text(current.body))
     if conflict or not selected or selected[1].action.move_to_folder_id!=op.target_folder_id:
      raise MoveError('rule_not_authorized')
    claimed=await s.execute(update(MoveOperation).where(MoveOperation.id==op_id,MoveOperation.state=='in_flight')
      .values(was_read=before['isRead'],state='submitting',updated_at=utcnow()))
    if claimed.rowcount!=1:raise MoveError('operation_changed')
    s.add(AuditEvent(action='move_attempt_started',target_id=op.id,outcome='submitting'))
  except (GraphError,MoveError):
   await self._finish(op_id,'blocked','preflight_unavailable',release=True);return op_id,'blocked'
  try:
   after=await self.graph.move(identity,target_remote)
   if after['id']!=identity or after['parentFolderId']!=target_remote or after['isRead']!=before['isRead']:
    await self._finish(op_id,'unknown','verification_mismatch',release=False);return op_id,'unknown'
  except Exception:
   await self._finish(op_id,'unknown','result_unknown',release=False);return op_id,'unknown'
  async with self.sessions.begin() as s:
   op=await s.get(MoveOperation,op_id);msg=await s.get(Message,message_id)
   # If local state changed concurrently, leave it for delta reconciliation.
   if msg.folder_id==op.source_folder_id:msg.folder_id=op.target_folder_id;msg.is_read=after['isRead']
   op.state='completed';op.updated_at=utcnow()
   await s.execute(delete(MoveLock).where(MoveLock.operation_id==op.id))
   s.add(AuditEvent(action='move_finished',target_id=op.id,outcome='completed'))
  return op_id,'completed'

 async def _finish(self,op_id,state,reason,release):
  async with self.sessions.begin() as s:
   op=await s.get(MoveOperation,op_id)
   changed=await s.execute(update(MoveOperation).where(MoveOperation.id==op_id,MoveOperation.state.in_(('in_flight','submitting'))).values(state=state,error_code=reason,updated_at=utcnow()))
   if changed.rowcount!=1:return
   if release:await s.execute(delete(MoveLock).where(MoveLock.operation_id==op.id))
   s.add(AuditEvent(action='move_finished',target_id=op.id,outcome=state))

 async def undo(self,original_id,request_key):
  async with self.sessions() as s:
   original=await s.get(MoveOperation,original_id)
   if not original:raise MoveError('move_not_found')
   message_id,target_id=original.message_id,original.source_folder_id
  return await self.start(message_id,target_id,request_key,'undo',original_id)

 async def review(self,op_id):
  from app.services.move_guard import move_guard
  try:
   with move_guard(self.sessions):return await self._review(op_id)
  except RuntimeError:raise MoveError('move_or_recovery_active') from None

 async def _review(self,op_id):
  async with self.sessions() as s:
   op=await s.get(MoveOperation,op_id)
   if not op or op.state not in ('unknown','needs_review'):raise MoveError('review_not_available')
   aliases=(await s.execute(select(MessageAlias.provider_id).where(MessageAlias.message_id==op.message_id))).scalars().all()
   if len(aliases)!=1:raise MoveError('message_identity_uncertain')
   source=await s.get(Folder,op.source_folder_id);target=await s.get(Folder,op.target_folder_id)
   source_id,target_id=source.provider_id,target.provider_id
  try:
   inbox=await self.graph.inbox_id();msg=await self.graph.message(aliases[0])
   remote=msg['parentFolderId'];source_id=inbox if source_id=='inbox' else source_id;target_id=inbox if target_id=='inbox' else target_id
   observed='target' if remote==target_id else 'source' if remote==source_id else 'other'
  except GraphError:observed='unavailable'
  async with self.sessions.begin() as s:
   op=await s.get(MoveOperation,op_id);op.state='needs_review';op.error_code='observed_'+observed;op.updated_at=utcnow()
   s.add(AuditEvent(action='move_reviewed',target_id=op_id,outcome=observed))
  return observed
