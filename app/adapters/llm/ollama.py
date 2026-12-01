"""Async Ollama adapter; no fallback, redirects, proxy, tools, or prompt logging."""
import json
import hashlib
import logging
import math
import httpx
from app.adapters.llm.provider import LLMError

logger = logging.getLogger('email_agent.llm')
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class OllamaProvider:
    def __init__(self, base_url: str, transport=None, timeout=120):
        if not base_url: raise ValueError('LLM_BASE_URL required')
        self.base_url = base_url.rstrip('/')
        self.cache_namespace = hashlib.sha256(self.base_url.encode()).hexdigest()
        self.transport, self.timeout = transport, timeout

    async def list_models(self):
        data = await self._request('GET', '/api/tags', timeout=5)
        models = data.get('models') if isinstance(data, dict) else None
        if not isinstance(models, list): raise LLMError('invalid_response')
        names = []
        for item in models:
            name = item.get('name') if isinstance(item, dict) else None
            if not isinstance(name, str) or not name.strip() or len(name) > 128:
                raise LLMError('invalid_response')
            names.append(name)
        if len(names) > 1000: raise LLMError('invalid_response')
        return sorted(set(names))

    async def _request(self, method, path, payload=None, timeout=None):
        try:
            async with httpx.AsyncClient(timeout=self.timeout if timeout is None else timeout, trust_env=False, follow_redirects=False, transport=self.transport) as client:
                async with client.stream(method, self.base_url + path, json=payload) as response:
                    if response.status_code != 200:
                        raise LLMError('unavailable' if response.status_code >= 500 else 'request_failed')
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES: raise LLMError('invalid_response')
            return json.loads(body)
        except LLMError: raise
        except (httpx.HTTPError, OSError): raise LLMError('offline') from None
        except (ValueError, UnicodeError): raise LLMError('invalid_response') from None

    async def health(self, model):
        try:
            data = await self._request('GET', '/api/tags', timeout=3)
            models = data.get('models')
            if not isinstance(models, list): return 'invalid_response'
            return 'ok' if any(isinstance(m, dict) and m.get('name') == model for m in models) else 'model_missing'
        except (LLMError, AttributeError) as error:
            return error.code if isinstance(error, LLMError) else 'invalid_response'

    async def generate_json(self, model, messages, schema=None, *, temperature=0):
        logger.info('AI request started')
        data = await self._request('POST', '/api/chat', {'model':model,'messages':messages,'format':schema or 'json','stream':False,'think':False,'options':{'temperature':temperature}})
        try:
            if data.get('done') is not True or data.get('done_reason') == 'length' or data.get('message', {}).get('tool_calls'):
                raise ValueError
            result = json.loads(data['message']['content'])
            if not isinstance(result, dict): raise ValueError
            return result
        except (ValueError, TypeError, KeyError, AttributeError):
            raise LLMError('invalid_response') from None

    async def embed(self, model, texts, dimensions=512):
        if not texts:
            return []
        data = await self._request('POST', '/api/embed', {'model': model, 'input': list(texts)})
        vectors = data.get('embeddings')
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise LLMError('invalid_response')
        out = []
        for vec in vectors:
            if not isinstance(vec, list) or not vec or not all(isinstance(v, (int, float)) for v in vec):
                raise LLMError('invalid_response')
            clipped = [float(v) for v in (vec[:dimensions] if dimensions and len(vec) > dimensions else vec)]
            norm = math.sqrt(sum(v * v for v in clipped))
            if norm <= 0.0:
                raise LLMError('invalid_response')
            out.append([v / norm for v in clipped])
        return out
