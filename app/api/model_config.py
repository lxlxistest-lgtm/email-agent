"""Authenticated personal Ollama configuration; probes contain no mail or credentials."""
import asyncio
import time
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from app.api.deps import authorize, get_sessions
from app.adapters.db.models import AuditEvent, OllamaSettings
from app.adapters.llm.ollama import OllamaProvider
from app.adapters.llm.provider import LLMError
from app.services.model_config import allowed_origins, approved_origin

router = APIRouter(prefix='/api/v1/settings/ollama', dependencies=[Depends(authorize)])
_probes = asyncio.Semaphore(2)


def defaults(request):
    workspace = getattr(request.state, 'workspace', None)
    return workspace.settings if workspace else request.app.state.settings


class ProbeInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    base_url: str = Field(min_length=1, max_length=512)


class ConnectionInput(ProbeInput):
    name: str = Field(min_length=1, max_length=80)
    classifier_model: str = Field(min_length=1, max_length=128)
    summary_model: str = Field(min_length=1, max_length=128)
    assistant_model: str = Field(min_length=1, max_length=128)


def validated_origin(request, url):
    try:
        return approved_origin(url, defaults(request).llm_base_url)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


async def probe(origin):
    if _probes.locked(): raise HTTPException(429, 'ollama_probe_busy')
    async with _probes:
        try:
            return await OllamaProvider(origin).list_models()
        except LLMError as error:
            raise HTTPException(503, 'ollama_' + error.code) from None


@router.get('')
async def view(request: Request):
    cfg = defaults(request)
    async with get_sessions(request)() as session:
        row = await session.get(OllamaSettings, 1)
    return {
        'source': 'personal' if row else 'server',
        'name': row.name if row else '服务器默认',
        'base_url': row.base_url if row else (cfg.llm_base_url or ''),
        'classifier_model': row.classifier_model if row else cfg.classifier_model,
        'summary_model': row.summary_model if row else cfg.summary_model,
        'assistant_model': row.assistant_model if row else cfg.assistant_model,
        'allowed_origins': allowed_origins(cfg.llm_base_url),
        'embedding_model': cfg.embedding_model,
        'ai_worker_enabled': cfg.ai_worker_enabled,
    }


@router.post('/test')
async def test_connection(request: Request, body: ProbeInput):
    origin = validated_origin(request, body.base_url)
    started = time.monotonic()
    models = await probe(origin)
    latency_ms = max(0, int(round((time.monotonic() - started) * 1000)))
    async with get_sessions(request).begin() as session:
        session.add(AuditEvent(action='ollama_connection_tested', outcome='success'))
    return {'status': 'ok', 'models': models, 'base_url': origin, 'latency_ms': latency_ms}


@router.put('')
async def save(request: Request, body: ConnectionInput):
    origin = validated_origin(request, body.base_url)
    models = await probe(origin)
    if any(model not in models for model in (body.classifier_model, body.summary_model, body.assistant_model)):
        raise HTTPException(400, 'ollama_model_missing')
    values = body.model_dump(); values['base_url'] = origin
    async with get_sessions(request).begin() as session:
        row = await session.get(OllamaSettings, 1)
        if row:
            for key, value in values.items(): setattr(row, key, value)
        else:
            session.add(OllamaSettings(id=1, **values))
        session.add(AuditEvent(action='ollama_connection_updated', outcome='success'))
    return {'saved': True}


@router.delete('')
async def reset(request: Request):
    async with get_sessions(request).begin() as session:
        row = await session.get(OllamaSettings, 1)
        if row: await session.delete(row)
        session.add(AuditEvent(action='ollama_connection_reset', outcome='success'))
    return {'source': 'server'}
