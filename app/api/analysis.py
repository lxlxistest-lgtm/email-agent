from app.api.deps import get_engine, get_settings, get_control, get_llm
"""Authenticated, explicitly requested summary and result endpoints."""
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from app.api.deps import authorize, get_sessions
from app.adapters.db.models import Classification
from app.adapters.llm.provider import LLMError
from app.services.analysis import Summarizer, AnalysisError

router=APIRouter(prefix='/api/v1')


class SummaryRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    mode: Literal['selected','today']='selected'
    message_ids: list[str]=Field(default_factory=list,max_length=20)
    timezone: str=Field(default='UTC',min_length=1,max_length=64)
    folder_id: str | None=Field(default=None,max_length=128)


def dependencies(request):
    if not get_engine(request) or not get_llm(request):
        raise HTTPException(status_code=503,detail='service_not_configured')
    settings=get_settings(request)
    return Summarizer(get_sessions(request),get_llm(request),settings.summary_model,settings.mail_sync_lookback_months)


@router.post('/summaries',dependencies=[Depends(authorize)])
async def summary(request: Request, body: SummaryRequest):
    service=dependencies(request)
    try:
        ids=await (service.today_ids(body.timezone,body.folder_id) if body.folder_id else service.today_ids(body.timezone)) if body.mode=='today' else body.message_ids
        if body.mode=='today' and not ids: return {'items':[]}
        if body.mode=='today':
            items=[]
            for offset in range(0,len(ids),20):
                items.extend((await service.summarize(ids[offset:offset+20]))['items'])
            return {'items':items}
        return await service.summarize(ids)
    except AnalysisError as exc:
        raise HTTPException(status_code=400,detail=str(exc)) from None
    except LLMError:
        raise HTTPException(status_code=503,detail='model_unavailable_or_invalid') from None


@router.get('/classifications/{message_id}',dependencies=[Depends(authorize)])
async def classifications(request: Request, message_id: str = Path(min_length=1, max_length=64)):
    async with get_sessions(request)() as session:
        rows=(await session.execute(select(Classification).where(Classification.message_id==message_id).order_by(Classification.created_at.desc()).limit(10))).scalars().all()
        return {'items':[{'category':r.category,'confidence':r.confidence,'summary':r.summary,
            'action_required':r.action_required,'suggested_folder':r.suggested_folder,'quote':r.quote,
            'method':r.method,'model':r.model,'version':r.version,'created_at':r.created_at.isoformat()} for r in rows]}
