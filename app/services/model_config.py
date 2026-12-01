"""Workspace-scoped snapshots: active requests and queue leases keep their own model."""
import os
from dataclasses import replace
from urllib.parse import urlsplit

from app.adapters.db.models import OllamaSettings
from app.adapters.llm.ollama import OllamaProvider
from app.adapters.llm.provider import LLMError


def normalize_origin(value):
    try:
        if not value or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value:
            raise ValueError
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
            raise ValueError
        host = parsed.hostname.lower()
        host = '[' + host + ']' if ':' in host else host
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == 'https' else 80)
        if not 1 <= port <= 65535:
            raise ValueError
        suffix = '' if port == (443 if parsed.scheme == 'https' else 80) else ':' + str(port)
        return parsed.scheme + '://' + host + suffix
    except (ValueError, TypeError):
        raise ValueError('invalid_ollama_url') from None


def allowed_origins(default_url):
    # Exact administrator-approved origins, including port. No caller-supplied paths,
    # redirects, proxy env or arbitrary intranet/metadata probing by registered users.
    raw = os.environ.get('OLLAMA_ALLOWED_ORIGINS')
    values = raw.split(',') if raw is not None else ([default_url] if default_url else [])
    try:
        return sorted({normalize_origin(v.strip()) for v in values if v and v.strip()})
    except ValueError:
        return []  # Invalid policy fails closed; existing env-only service is preserved.


def approved_origin(value, default_url):
    origin = normalize_origin(value)
    if origin not in allowed_origins(default_url):
        raise ValueError('ollama_origin_not_allowed')
    return origin


class PersonalOllama(OllamaProvider):
    """Generation can change; embedding service stays fixed to preserve existing indices."""
    def __init__(self, base_url, embedding_provider):
        super().__init__(base_url)
        self.embedding_provider = embedding_provider

    async def embed(self, model, texts, dimensions=512):
        if self.embedding_provider is None:
            raise LLMError('offline')
        return await self.embedding_provider.embed(model, texts, dimensions=dimensions)


async def resolve(sessions, defaults, default_provider):
    async with sessions() as session:
        row = await session.get(OllamaSettings, 1)
    if row is None:
        return defaults, default_provider
    cfg = replace(defaults, llm_base_url=row.base_url, llm_model=row.classifier_model,
                  classifier_model=row.classifier_model, summary_model=row.summary_model,
                  assistant_model=row.assistant_model)
    try:
        origin = approved_origin(row.base_url, defaults.llm_base_url)
    except ValueError:
        # A removed allowlist entry must not silently revert generation to another server.
        return cfg, UnavailableProvider()
    return cfg, PersonalOllama(origin, default_provider)


class UnavailableProvider:
    async def health(self, model):
        return 'offline'

    async def generate_json(self, *args, **kwargs):
        raise LLMError('offline')

    async def embed(self, *args, **kwargs):
        raise LLMError('offline')


class ConfiguredClassifier:
    """Resolve once per claimed task, never cancel or replay a lease to apply settings."""
    def __init__(self, sessions, defaults, default_provider, *, auto_move_enabled=False):
        self.sessions, self.defaults, self.default_provider = sessions, defaults, default_provider
        self.auto_move_enabled = auto_move_enabled

    async def handle(self, claim, _provider):
        from app.services.analysis import Classifier
        cfg, provider = await resolve(self.sessions, self.defaults, self.default_provider)
        handler = Classifier(self.sessions, cfg.classifier_model, cfg.mail_sync_lookback_months,
                             auto_move_enabled=self.auto_move_enabled)
        return await handler.handle(claim, provider or UnavailableProvider())
