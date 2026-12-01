from app.api.deps import get_engine, get_settings, get_control
"""User-defined declarative rules and dry runs; no Graph write interface."""
import json
from fastapi import APIRouter,Depends,HTTPException,Path,Query,Request
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from app.api.deps import authorize, get_sessions as sessions
from app.adapters.db.models import AuditEvent,Folder,Rule,RuleRun
from app.domain.rules import RuleDefinition
from app.services.rules import RuleError,preview

router=APIRouter(prefix='/api/v1',dependencies=[Depends(authorize)])


class RuleInput(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    name:str=Field(min_length=1,max_length=256)
    priority:int=Field(default=100,ge=0,le=10000,strict=True)
    enabled:bool=Field(default=False,strict=True)
    definition:RuleDefinition


class PreviewInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    folder_id:str|None=Field(default=None,max_length=36)
    limit:int=Field(default=100,ge=1,le=500,strict=True)


def view(rule):
    return {'id':rule.id,'name':rule.name,'priority':rule.priority,'enabled':rule.enabled,
            'definition':RuleDefinition.model_validate_json(rule.definition).model_dump()}


async def validate_target(session,body):
    target=body.definition.action.move_to_folder_id
    if target and not await session.get(Folder,target):raise HTTPException(status_code=400,detail='target_folder_not_found')


@router.get('/rules')
async def list_rules(request:Request):
    async with sessions(request)() as session:
        rules=(await session.execute(select(Rule).order_by(Rule.priority,Rule.id))).scalars().all()
        return {'items':[view(r) for r in rules]}


@router.post('/rules',status_code=201)
async def create_rule(request:Request,body:RuleInput):
    async with sessions(request).begin() as session:
        await validate_target(session,body)
        rule=Rule(name=body.name,priority=body.priority,enabled=body.enabled,definition=body.definition.model_dump_json())
        session.add(rule);await session.flush()
        session.add(AuditEvent(action='rule_created',target_id=rule.id,outcome='success'))
        return view(rule)


@router.put('/rules/{rule_id}')
async def update_rule(request:Request,body:RuleInput,rule_id:str=Path(min_length=1,max_length=64)):
    async with sessions(request).begin() as session:
        rule=await session.get(Rule,rule_id)
        if not rule:raise HTTPException(status_code=404,detail='rule_not_found')
        await validate_target(session,body)
        rule.name=body.name;rule.priority=body.priority;rule.enabled=body.enabled;rule.definition=body.definition.model_dump_json()
        session.add(AuditEvent(action='rule_updated',target_id=rule.id,outcome='success'))
        return view(rule)


@router.post('/rules/dry-run')
async def preview_all(request:Request,body:PreviewInput):
    return await _preview(request,body,None)


@router.post('/rules/{rule_id}/dry-run')
async def preview_one(request:Request,body:PreviewInput,rule_id:str=Path(min_length=1,max_length=64)):
    return await _preview(request,body,rule_id)


async def _preview(request,body,rule_id):
    try:return await preview(sessions(request),get_settings(request).mail_sync_lookback_months,body.limit,body.folder_id,rule_id)
    except RuleError as error:
        raise HTTPException(status_code=404 if str(error) in ('rule_not_found','folder_not_found') else 409,detail=str(error)) from None


@router.get('/rule-runs')
async def history(request:Request,limit:int=Query(default=20,ge=1,le=100)):
    async with sessions(request)() as session:
        rows=(await session.execute(select(RuleRun).order_by(RuleRun.created_at.desc()).limit(limit))).scalars().all()
        return {'items':[{'id':r.id,'mode':r.mode,'rule_id':r.rule_id,'scanned':r.scanned,'matched':r.matched,
            'conflicts':r.conflicts,'indeterminate':r.indeterminate,'rule_set_digest':r.rule_set_digest,'created_at':r.created_at.isoformat()} for r in rows]}


@router.get('/rule-runs/{run_id}')
async def history_details(request:Request,run_id:str=Path(min_length=1,max_length=64)):
    async with sessions(request)() as session:
        run=await session.get(RuleRun,run_id)
        if not run:raise HTTPException(status_code=404,detail='run_not_found')
        return {'id':run.id,'mode':run.mode,'rule_id':run.rule_id,'scanned':run.scanned,'matched':run.matched,
                'conflicts':run.conflicts,'indeterminate':run.indeterminate,'rule_set_digest':run.rule_set_digest,
                'preview':json.loads(run.details_json),'preview_limit':50,'created_at':run.created_at.isoformat()}
