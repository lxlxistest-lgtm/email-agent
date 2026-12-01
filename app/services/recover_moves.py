"""Operator CLI: read-only Graph reconciliation, never repeats a move POST."""
import argparse
import asyncio
import os
from sqlalchemy import select,delete
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account,AuditEvent,Folder,Message,MessageAlias,MoveLock,MoveOperation,utcnow
from app.adapters.graph.auth import MicrosoftAuth,TokenStore
from app.adapters.graph.move import MoveGraph
from app.services.move_guard import move_guard
from app.services.moves import MoveError

async def recover(sessions,graph,operation_id,decision='inspect'):
 if decision not in ('inspect','accept_target','close_source','close_external'):raise MoveError('invalid_decision')
 with move_guard(sessions):
  async with sessions() as s:
   op=await s.get(MoveOperation,operation_id)
   if not op:raise MoveError('move_not_found')
   if op.state not in ('in_flight','submitting','unknown','needs_review'):return {'state':op.state,'observation':'terminal'}
   lock=await s.get(MoveLock,op.message_id)
   if not lock or lock.operation_id!=op.id:raise MoveError('lock_mismatch')
   message=await s.get(Message,op.message_id);account=await s.get(Account,message.account_id)
   if await graph.identity()!=account.external_id:raise MoveError('account_mismatch')
   aliases=(await s.execute(select(MessageAlias.provider_id).where(MessageAlias.message_id==message.id,MessageAlias.account_id==account.id))).scalars().all()
   if len(aliases)!=1:raise MoveError('message_identity_uncertain')
   source=await s.get(Folder,op.source_folder_id);target=await s.get(Folder,op.target_folder_id)
   inbox=await graph.inbox_id();remote=await graph.message(aliases[0])
   if remote['id']!=aliases[0]:raise MoveError('message_identity_uncertain')
   src=inbox if source.provider_id=='inbox' else source.provider_id
   dst=inbox if target.provider_id=='inbox' else target.provider_id
   observed='target' if remote['parentFolderId']==dst else 'source' if remote['parentFolderId']==src else 'other'
   state='needs_review'
   if decision=='accept_target':
    if observed!='target' or op.was_read is None or remote['isRead']!=op.was_read:raise MoveError('target_or_read_state_mismatch')
    state='completed'
   elif decision=='close_source':
    if observed!='source':raise MoveError('source_mismatch')
    state='resolved_source'
   elif decision=='close_external':
    if observed!='other':raise MoveError('external_location_mismatch')
    state='resolved_external'
   expected=op.state
  async with sessions.begin() as s:
   from sqlalchemy import update
   claimed=await s.execute(update(MoveOperation).where(MoveOperation.id==operation_id,MoveOperation.state==expected).values(state=state,error_code='recovery_'+observed,updated_at=utcnow()))
   if claimed.rowcount!=1:raise MoveError('operation_changed')
   if state!='needs_review':await s.execute(delete(MoveLock).where(MoveLock.operation_id==operation_id))
   # Delta owns local location/read-state reconciliation; do not overwrite concurrent sync.
   s.add(AuditEvent(action='move_recovery_'+decision,target_id=operation_id,outcome=state))
  return {'state':state,'observation':observed}

async def run(args):
 engine=make_engine(os.environ['DATABASE_URL'])
 try:
  graph=MoveGraph(MicrosoftAuth(os.environ['GRAPH_CLIENT_ID'],os.environ.get('GRAPH_TENANT','consumers'),TokenStore(os.environ['GRAPH_TOKEN_CACHE_PATH'],os.environ['GRAPH_TOKEN_CACHE_KEY'])))
  print(await recover(session_factory(engine),graph,args.operation_id,args.decision))
 finally:await engine.dispose()

def main():
 parser=argparse.ArgumentParser(description='Inspect interrupted move; decisions require operator verification. No Graph writes.')
 parser.add_argument('operation_id');parser.add_argument('--decision',choices=['inspect','accept_target','close_source','close_external'],default='inspect')
 try:asyncio.run(run(parser.parse_args()))
 except Exception:
  print('Recovery failed; lock retained. Check configuration, active operations and remote state.');return 1
 return 0
if __name__=='__main__':raise SystemExit(main())
