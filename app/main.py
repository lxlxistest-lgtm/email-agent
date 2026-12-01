"""Email Agent application and dependency health reporting."""
from contextlib import asynccontextmanager
import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import Settings
from app.adapters.db.database import make_engine, database_health, last_sync_time

logger = logging.getLogger('email_agent')


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = Settings.from_env()
    app.state.engine = make_engine(app.state.settings.database_url) if app.state.settings.database_url else None
    from app.adapters.llm.ollama import OllamaProvider
    app.state.llm = OllamaProvider(app.state.settings.llm_base_url) if app.state.settings.llm_base_url else None
    app.state.sync_worker = None
    app.state.sync_task = None
    from app.services.sync_control import SyncControl
    control = SyncControl(app.state.engine)
    app.state.sync_control = control
    sync_task = None
    if app.state.settings.mail_sync_enabled:
        from app.adapters.db.database import session_factory
        from app.services.sync_config import load_sync_policy
        root_sessions = session_factory(app.state.engine) if app.state.engine is not None else None
        if root_sessions is not None:
            control.current_policy = await load_sync_policy(root_sessions, app.state.settings)
        app.state.sync_worker = control
        loader = (lambda: load_sync_policy(root_sessions, app.state.settings)) if root_sessions is not None else None
        sync_task = asyncio.create_task(control.schedule(app.state.settings.mail_sync_interval, policy_loader=loader))
        app.state.sync_task = sync_task
    ai_task = None
    rag_task = None
    if app.state.settings.ai_worker_enabled:
        if app.state.engine is None:
            if sync_task is not None:
                sync_task.cancel()
                try: await sync_task
                except asyncio.CancelledError: pass
            control.cancel()
            if control.task: await control.task
            if app.state.engine is not None: await app.state.engine.dispose()
            raise RuntimeError('Database configuration required for AI worker')
        from app.adapters.db.database import session_factory
        from app.backends.database_queue import DatabaseQueue
        from app.services.model_config import ConfiguredClassifier
        from app.workers.ai_worker import AIWorker
        sessions=session_factory(app.state.engine)
        classifier=ConfiguredClassifier(sessions,app.state.settings,app.state.llm,
            auto_move_enabled=app.state.settings.auto_move_enabled and not app.state.settings.dry_run)
        ai_task=asyncio.create_task(AIWorker(DatabaseQueue(sessions),app.state.llm,{'classify':classifier.handle}).run_forever())
        if app.state.settings.embedding_model and app.state.llm is not None:
            from app.services.rag import RagIndexer
            rag_task=asyncio.create_task(RagIndexer(sessions,app.state.llm,app.state.settings.embedding_model,app.state.settings.mail_sync_lookback_months).run_forever())
    move_task = None
    if app.state.settings.auto_move_enabled and not app.state.settings.dry_run:
        from app.adapters.db.database import session_factory
        from app.api.moves import service as move_service
        from app.workers.auto_moves import AutoMoveWorker
        # Dispatcher does not require the classifier to be running; it can recover queued intents.
        class Context: pass
        context=Context();context.app=app
        try:
            dispatcher=AutoMoveWorker(session_factory(app.state.engine),move_service(context))
            move_task=asyncio.create_task(dispatcher.run_forever())
        except Exception:
            if rag_task is not None:
                rag_task.cancel()
                try: await rag_task
                except asyncio.CancelledError: pass
            if ai_task is not None:
                ai_task.cancel()
                try: await ai_task
                except asyncio.CancelledError: pass
            if sync_task is not None:
                sync_task.cancel()
                try: await sync_task
                except asyncio.CancelledError: pass
            control.cancel()
            if control.task: await control.task
            if app.state.engine is not None:await app.state.engine.dispose()
            raise
    from app.services.workspaces import WorkspaceManager
    app.state.workspaces=WorkspaceManager(app)
    await app.state.workspaces.restore()
    logger.info('Email Agent started')
    try:
        yield
    finally:
        await app.state.workspaces.close()
        if move_task is not None:
            move_task.cancel()
            try: await move_task
            except asyncio.CancelledError: pass
        if rag_task is not None:
            rag_task.cancel()
            try: await rag_task
            except asyncio.CancelledError: pass
        if ai_task is not None:
            ai_task.cancel()
            try: await ai_task
            except asyncio.CancelledError: pass
        if sync_task is not None:
            sync_task.cancel()
            try:
                await sync_task
            except asyncio.CancelledError:
                pass
        control.cancel()
        if control.task: await control.task
        if app.state.engine is not None:
            await app.state.engine.dispose()
        logger.info('Email Agent stopped')


app = FastAPI(title='Email Agent', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
from app.api.auth import router as auth_router
app.include_router(auth_router)
from app.api.sync import router as sync_router
app.include_router(sync_router)
from app.api.analysis import router as analysis_router
app.include_router(analysis_router)
from app.api.assistant import router as assistant_router
app.include_router(assistant_router)
from app.api.folders import router as folders_router
app.include_router(folders_router)
from app.api.rules import router as rules_router
app.include_router(rules_router)
from app.api.moves import router as moves_router
app.include_router(moves_router)
from app.api.model_config import router as model_config_router
app.include_router(model_config_router)
from app.api.sync_config import router as sync_config_router
app.include_router(sync_config_router)


from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith('/api/v1/auth/'):
        return JSONResponse(status_code=422, content={'detail': 'invalid_credentials_input'})
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, _exc: Exception):
    # Do not log exception text: external errors can contain secrets or mail data.
    logger.error('Unexpected application error')
    return JSONResponse(status_code=500, content={'error': 'internal_error'})


@app.get('/health')
async def health():
    engine = getattr(app.state, 'engine', None)
    db_status = await database_health(engine) if engine is not None else 'not_configured'
    last_sync = await last_sync_time(engine) if engine is not None and db_status == 'ok' else None
    provider = getattr(app.state, 'llm', None)
    settings = app.state.settings
    if db_status == 'ok' and settings.database_url:
        from app.services.model_config import resolve
        from app.adapters.db.database import session_factory
        settings, provider = await resolve(session_factory(engine), settings, provider)
    llm_status = await provider.health(settings.llm_model) if provider is not None else 'not_configured'
    worker = getattr(app.state, 'sync_worker', None)
    task = getattr(app.state, 'sync_task', None)
    graph_status = getattr(worker, 'health_state', 'starting') if worker else ('disabled' if engine is not None else 'not_configured')
    if task is not None and task.done(): graph_status = 'offline'
    status = 'ok' if db_status == 'ok' and llm_status == 'ok' and graph_status in ('ok','disabled') else 'degraded'
    if engine is not None and db_status != 'ok': status = 'error'
    return {'status': status, 'database': db_status, 'graph': graph_status,
            'llm': llm_status, 'last_sync': last_sync}

from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from app.api.workbench import router as workbench_router
app.include_router(workbench_router)
from app.api.dashboard import router as dashboard_router
app.include_router(dashboard_router)
WEB_ROOT=Path(__file__).parent/'web'
app.mount('/assets',StaticFiles(directory=WEB_ROOT),name='assets')

@app.middleware('http')
async def browser_headers(request,call_next):
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response

@app.get('/')
async def workbench():return FileResponse(WEB_ROOT/'index.html')
