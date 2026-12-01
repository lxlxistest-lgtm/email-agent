from app.api.deps import get_engine, get_settings, get_control, get_llm
"""Bearer-protected assistant; requests and email content are not logged."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from app.api.deps import authorize, get_sessions
from app.adapters.llm.provider import LLMError
from app.services.analysis import AnalysisError
from app.services.assistant import Assistant, IntentError

router=APIRouter(prefix='/api/v1')


class AssistantRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    question: str=Field(min_length=1,max_length=2000)
    selected_message_ids: list[str]=Field(default_factory=list,max_length=20)
    timezone: str=Field(default='UTC',min_length=1,max_length=64)
    folder_id: str | None=Field(default=None,max_length=128)


@router.post('/assistant',dependencies=[Depends(authorize)])
async def assistant(request: Request, body: AssistantRequest):
    settings=get_settings(request)
    service=Assistant(get_sessions(request),get_llm(request),settings.assistant_model,settings.summary_model,settings.mail_sync_lookback_months,embedding_model=getattr(settings,'embedding_model',None))
    try:
        return await service.answer(body.question,body.selected_message_ids,body.timezone,body.folder_id)
    except IntentError as error: raise HTTPException(status_code=400,detail=str(error)) from None
    except AnalysisError as error: raise HTTPException(status_code=400,detail=str(error)) from None
    except LLMError: raise HTTPException(status_code=503,detail='model_unavailable_or_invalid') from None
