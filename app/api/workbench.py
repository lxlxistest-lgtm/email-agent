from app.api.deps import get_engine, get_settings, get_control, get_llm
"""Local dashboard snapshots, retention and authenticated SSE. No mailbox writes."""
import asyncio,json
from datetime import datetime,time,timezone,timedelta
from zoneinfo import ZoneInfo
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import delete, select, func, update
from app.api.deps import authorize, get_sessions as sessions
from app.adapters.db.models import AuditEvent, BackgroundTask, Classification, Folder, Message, MessageChunk, RetentionSettings, utcnow
from app.adapters.db.database import last_sync_time
from app.services.sync import months_before

router=APIRouter(prefix='/api/v1',dependencies=[Depends(authorize)])
MAX_SSE_CLIENTS=16
_active_sse_clients=0

async def snapshot(request):
 settings=get_settings(request)
 cutoff=months_before(utcnow(),settings.mail_sync_lookback_months)
 policy=getattr(getattr(request,'state',None),'sync_policy',None)
 tz_name=policy.timezone_name if policy else 'UTC'
 try:tz=ZoneInfo(tz_name)
 except Exception:tz=timezone.utc;tz_name='UTC'
 today_local=datetime.combine(utcnow().astimezone(tz).date(),time.min,tzinfo=tz)
 today=today_local.astimezone(timezone.utc)
 today_end=(today_local+timedelta(days=1)).astimezone(timezone.utc)
 async with sessions(request)() as s:
  base=select(func.count()).select_from(Message).join(Folder,Message.folder_id==Folder.id).where(Folder.provider_id=='inbox',Message.is_deleted.is_(False),Message.received_at>=cutoff)
  total=(await s.execute(base)).scalar_one()
  unread=(await s.execute(base.where(Message.is_read.is_(False)))).scalar_one()
  new=(await s.execute(base.where(Message.received_at>=today,Message.received_at<today_end))).scalar_one()
  tasks=dict((await s.execute(select(BackgroundTask.state,func.count()).group_by(BackgroundTask.state))).all())
 return {'scope':'local_recent_inbox','lookback_months':settings.mail_sync_lookback_months,'today_timezone':tz_name,
  'total':total,'unread':unread,'today':new,'last_sync':await last_sync_time(get_engine(request)),
  'sync_enabled':settings.mail_sync_enabled,'ai_worker_enabled':settings.ai_worker_enabled,
  'dry_run':settings.dry_run,'auto_move_enabled':settings.auto_move_enabled,'tasks':tasks}

@router.get('/overview')
async def overview(request:Request):return await snapshot(request)

@router.get('/model-status')
async def model_status(request:Request):
 provider=get_llm(request)
 return {'status':await provider.health(get_settings(request).llm_model) if provider else 'not_configured'}

@router.get('/settings')
async def settings(request:Request):
 async with sessions(request)() as s:
  retention=await s.get(RetentionSettings,1)
  months=retention.body_retention_months if retention else 1
 cfg=get_settings(request)
 policy=getattr(getattr(request,'state',None),'sync_policy',None)
 return {'body_retention_months':months,'lookback_months':cfg.mail_sync_lookback_months,'sync_scope':cfg.mail_sync_scope,
 'sync_interval':cfg.mail_sync_interval,'sync_enabled':cfg.mail_sync_enabled,'dry_run':cfg.dry_run,'auto_move_enabled':cfg.auto_move_enabled,
 'provider':cfg.llm_provider,'classifier_model':cfg.classifier_model,'summary_model':cfg.summary_model,'assistant_model':cfg.assistant_model,
 'schedule_mode':policy.schedule_mode if policy else 'interval','timezone_name':policy.timezone_name if policy else 'Europe/Berlin',
 'quiet_enabled':policy.quiet_enabled if policy else False}

class RetentionInput(BaseModel):
 model_config=ConfigDict(extra='forbid')
 months:int=Field(ge=1,le=120,strict=True)

@router.put('/settings/retention')
async def retention(request:Request,body:RetentionInput):
 now=utcnow();cutoff=months_before(now,body.months)
 async with sessions(request).begin() as s:
  row=await s.get(RetentionSettings,1)
  if row:row.body_retention_months=body.months
  else:s.add(RetentionSettings(id=1,body_retention_months=body.months))
  expired_ids=list((await s.execute(select(Message.id).where(Message.body.is_not(None),Message.body_stored_at<=cutoff))).scalars())
  result=await s.execute(update(Message).where(Message.body.is_not(None),Message.body_stored_at<=cutoff).values(body=None,body_cleared_at=now))
  if expired_ids:
   for offset in range(0,len(expired_ids),400):
    await s.execute(delete(MessageChunk).where(MessageChunk.message_id.in_(expired_ids[offset:offset+400])))
  s.add(AuditEvent(action='retention_updated',outcome='success'))
  if result.rowcount:s.add(AuditEvent(action='expired_local_bodies_cleared',outcome='success'))
 return {'body_retention_months':body.months,'cleared':result.rowcount}

@router.get('/audit')
async def audit(request:Request):
 async with sessions(request)() as s:
  rows=(await s.execute(select(AuditEvent).order_by(AuditEvent.created_at.desc(),AuditEvent.id).limit(100))).scalars().all()
  return {'items':[{'id':r.id,'action':r.action,'target_id':r.target_id,'outcome':r.outcome,'created_at':r.created_at.isoformat()} for r in rows]}

@router.get('/events')
async def events(request:Request):
 global _active_sse_clients
 if _active_sse_clients >= MAX_SSE_CLIENTS:
  raise HTTPException(status_code=503,detail='too_many_event_streams')
 _active_sse_clients += 1
 # Reconnection sends a complete fresh snapshot, not a misleading partial replay.
 async def stream():
  global _active_sse_clients
  try:
   for sequence in range(60):
    if await request.is_disconnected():return
    try:await authorize(request)
    except HTTPException:return
    try:
     data=await snapshot(request)
     if sequence%3==0:data['model_status']=(await model_status(request))['status']
    except Exception:
     yield 'event: unavailable\ndata: {}\n\n';return
    yield 'event: snapshot\nid: '+str(sequence)+'\ndata: '+json.dumps(data)+'\n\n'
    await asyncio.sleep(10)
  finally:
   _active_sse_clients=max(0,_active_sse_clients-1)
 return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-store','X-Accel-Buffering':'no'})


@router.get('/classification-history')
async def classification_history(request:Request):
 cutoff=months_before(utcnow(),get_settings(request).mail_sync_lookback_months)
 async with sessions(request)() as s:
  rows=(await s.execute(select(Classification).join(Message,Classification.message_id==Message.id).where(Message.received_at>=cutoff,Message.is_deleted.is_(False)).order_by(Classification.created_at.desc(),Classification.id).limit(100))).scalars().all()
  return {'items':[{'message_id':r.message_id,'category':r.category,'confidence':r.confidence,'summary':r.summary,'method':r.method,'created_at':r.created_at.isoformat()} for r in rows]}


@router.post('/tasks/retry-failed')
async def retry_failed_tasks(request:Request):
 from app.backends.database_queue import DatabaseQueue
 s_factory=sessions(request)
 count=await DatabaseQueue(s_factory).requeue_failed(('classify',))
 if count:
  async with s_factory.begin() as s:
   s.add(AuditEvent(action='failed_tasks_requeued',outcome='success'))
 return {'requeued':count}
