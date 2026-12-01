"""Shared FastAPI authentication and database session dependencies."""
import hmac
import os
from fastapi import HTTPException, Request
from app.adapters.db.database import session_factory


def same_origin(request: Request):
    origin=request.headers.get('Origin','')
    if not origin or origin.rstrip('/')!=str(request.base_url).rstrip('/'):
        raise HTTPException(status_code=403,detail='origin_rejected')


async def authorize(request: Request):
    expected=os.environ.get('EMAIL_AGENT_API_TOKEN','')
    supplied=request.headers.get('Authorization','')
    if supplied:
        if expected and hmac.compare_digest(supplied.encode(),('Bearer '+expected).encode()):
            await model_snapshot(request)
            return
        raise HTTPException(status_code=401,detail='unauthorized')
    from app.services.web_auth import owner_for_session,csrf
    raw=request.cookies.get('email_agent_session','')
    if not raw:raise HTTPException(status_code=401,detail='unauthorized')
    owner=await owner_for_session(registry_sessions(request),raw)
    if not owner:raise HTTPException(status_code=401,detail='unauthorized')
    if request.method not in ('GET','HEAD','OPTIONS'):
        same_origin(request)
        if not hmac.compare_digest(request.headers.get('X-CSRF-Token','').encode(),csrf(raw).encode()):
            raise HTTPException(status_code=403,detail='csrf_failed')
    request.state.user=owner
    manager=getattr(request.app.state,'workspaces',None)
    if manager is None:
        from app.services.workspaces import WorkspaceManager
        manager=WorkspaceManager(request.app);request.app.state.workspaces=manager
    request.state.workspace=await manager.get(owner)
    await model_snapshot(request)


async def model_snapshot(request):
    from dataclasses import replace
    from app.services.model_config import resolve
    from app.services.sync_config import load_sync_policy
    workspace=getattr(request.state,'workspace',None)
    defaults=workspace.settings if workspace else getattr(request.app.state,'settings',None)
    provider=workspace.llm if workspace else getattr(request.app.state,'llm',None)
    if defaults is not None and get_engine(request) is not None:
        sessions=get_sessions(request)
        resolved_cfg,resolved_llm=await resolve(sessions,defaults,provider)
        policy=await load_sync_policy(sessions,defaults)
        request.state.sync_policy=policy
        request.state.model_settings=replace(resolved_cfg,mail_sync_lookback_months=policy.lookback_months,mail_sync_scope=policy.sync_scope,mail_sync_interval=policy.interval_seconds)
        request.state.llm=resolved_llm


def get_llm(request: Request):
    state=getattr(request,'state',None)
    if state is not None and hasattr(state,'llm'):return state.llm
    return getattr(request.app.state,'llm',None)


def registry_sessions(request: Request):
    if not request.app.state.engine:raise HTTPException(503,'database_not_configured')
    return session_factory(request.app.state.engine)


def get_engine(request: Request):
    workspace=getattr(getattr(request,'state',None),'workspace',None)
    if workspace:return workspace.engine
    if getattr(getattr(request,'state',None),'user',None):raise HTTPException(503,'workspace_not_ready')
    return request.app.state.engine


def get_settings(request: Request):
    snapshot=getattr(getattr(request,'state',None),'model_settings',None)
    if snapshot is not None:return snapshot
    workspace=getattr(getattr(request,'state',None),'workspace',None)
    return workspace.settings if workspace else request.app.state.settings


def get_control(request: Request):
    workspace=getattr(getattr(request,'state',None),'workspace',None)
    return workspace.control if workspace else request.app.state.sync_control


def get_sessions(request: Request):
    engine=get_engine(request)
    if not engine:raise HTTPException(503,'database_not_configured')
    return session_factory(engine)
