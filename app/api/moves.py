from app.api.deps import get_engine, get_settings, get_control
"""Authenticated move operations. Default configuration is preview-only."""
import os
from fastapi import APIRouter,Depends,HTTPException,Path,Request
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from app.api.deps import authorize, get_sessions
from app.adapters.db.models import MoveOperation
from app.adapters.graph.auth import AuthError,MicrosoftAuth,TokenStore
from app.adapters.graph.move import MoveGraph
from app.services.moves import MoveError,MoveService

router=APIRouter(prefix='/api/v1',dependencies=[Depends(authorize)])

class MoveInput(BaseModel):
 model_config=ConfigDict(extra='forbid')
 message_id:str=Field(min_length=1,max_length=36)
 target_folder_id:str=Field(min_length=1,max_length=36)
 request_key:str=Field(min_length=16,max_length=128)

class UndoInput(BaseModel):
 model_config=ConfigDict(extra='forbid')
 request_key:str=Field(min_length=16,max_length=128)


def service(request,need_graph=False):
 sessions=get_sessions(request)
 settings=get_settings(request)
 graph=None
 if need_graph or not settings.dry_run:
  try:
   workspace=getattr(getattr(request,'state',None),'workspace',None)
   if workspace:graph=MoveGraph(workspace.auth())
   else:
    store=TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH',''),os.environ.get('GRAPH_TOKEN_CACHE_KEY',''))
    graph=MoveGraph(MicrosoftAuth(os.environ.get('GRAPH_CLIENT_ID',''),os.environ.get('GRAPH_TENANT','consumers'),store))
  except (AuthError,OSError):raise HTTPException(status_code=503,detail='graph_not_configured') from None
 return MoveService(sessions,graph,settings.dry_run,settings.auto_move_enabled,settings.mail_sync_lookback_months)

@router.post('/moves')
async def move(request:Request,body:MoveInput):
 try:
  identity,state=await service(request).start(body.message_id,body.target_folder_id,body.request_key)
  return {'operation_id':identity,'state':state}
 except MoveError as e:raise HTTPException(status_code=409,detail=str(e)) from None

@router.post('/moves/{operation_id}/undo')
async def undo(request:Request,body:UndoInput,operation_id:str=Path(min_length=1,max_length=64)):
 try:
  identity,state=await service(request).undo(operation_id,body.request_key)
  return {'operation_id':identity,'state':state}
 except MoveError as e:raise HTTPException(status_code=409,detail=str(e)) from None

@router.post('/moves/{operation_id}/review')
async def review(request:Request,operation_id:str=Path(min_length=1,max_length=64)):
 try:return {'observation':await service(request,need_graph=True).review(operation_id),'state':'needs_review'}
 except MoveError as e:raise HTTPException(status_code=409,detail=str(e)) from None

@router.get('/moves')
async def history(request:Request):
 async with get_sessions(request)() as s:
  rows=(await s.execute(select(MoveOperation).order_by(MoveOperation.created_at.desc()).limit(100))).scalars().all()
  return {'items':[{'id':r.id,'message_id':r.message_id,'kind':r.kind,'state':r.state,'source_folder_id':r.source_folder_id,
   'target_folder_id':r.target_folder_id,'original_id':r.original_id,'error_code':r.error_code,'created_at':r.created_at.isoformat()} for r in rows]}
