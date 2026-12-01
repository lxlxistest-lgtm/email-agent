"""Environment configuration; this stage never connects to external services."""
from dataclasses import dataclass, field
import os
from typing import Mapping
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """A configuration value is invalid. Never include its value in the error."""


def _boolean(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = env.get(name, str(default)).lower().strip()
    if value not in ('true', 'false'):
        raise ConfigurationError(f'{name} must be true or false')
    return value == 'true'


@dataclass(frozen=True)
class Settings:
    database_url: str | None = field(default=None, repr=False)
    ai_worker_enabled: bool = False
    mail_sync_enabled: bool = False
    mail_sync_scope: str = 'inbox'
    mail_sync_mode: str = 'delta'
    mail_sync_interval: int = 30
    mail_sync_lookback_months: int = 1
    llm_provider: str = 'ollama'
    llm_base_url: str | None = field(default=None, repr=False)
    llm_model: str = 'qwen3.5:9b'
    classifier_model: str = 'qwen3.5:9b'
    summary_model: str = 'qwen3.5:9b'
    assistant_model: str = 'qwen3.5:9b'
    embedding_model: str | None = None
    cache_backend: str = 'memory'
    queue_backend: str = 'database'
    dry_run: bool = True
    auto_move_enabled: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> 'Settings':
        e = os.environ if env is None else env
        try:
            interval = int(e.get('MAIL_SYNC_INTERVAL', '30'))
        except ValueError:
            raise ConfigurationError('MAIL_SYNC_INTERVAL must be a positive integer') from None
        if interval <= 0:
            raise ConfigurationError('MAIL_SYNC_INTERVAL must be a positive integer')
        try:
            lookback = int(e.get('MAIL_SYNC_LOOKBACK_MONTHS', '1'))
            if not 1 <= lookback <= 120:
                raise ValueError
        except ValueError:
            raise ConfigurationError('MAIL_SYNC_LOOKBACK_MONTHS must be between 1 and 120') from None
        scope = e.get('MAIL_SYNC_SCOPE', 'inbox')
        if scope not in ('inbox', 'all'):
            raise ConfigurationError('MAIL_SYNC_SCOPE must be inbox or all')
        mode = e.get('MAIL_SYNC_MODE', 'delta')
        provider = e.get('LLM_PROVIDER', 'ollama')
        cache = e.get('CACHE_BACKEND', 'memory')
        queue = e.get('QUEUE_BACKEND', 'database')
        for name, value, supported in (
            ('MAIL_SYNC_MODE', mode, 'delta'), ('LLM_PROVIDER', provider, 'ollama'),
            ('CACHE_BACKEND', cache, 'memory'), ('QUEUE_BACKEND', queue, 'database'),
        ):
            if value != supported:
                raise ConfigurationError(f'{name} is not supported in V1')
        base = e.get('LLM_BASE_URL') or None
        if base:
            try:
                parsed = urlsplit(base)
                if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError
                _ = parsed.port
            except ValueError:
                raise ConfigurationError('LLM_BASE_URL must be an HTTP(S) URL without credentials') from None
        model = e.get('LLM_MODEL', 'qwen3.5:9b')
        embed_model = (e.get('EMBEDDING_MODEL') or '').strip() or None
        return cls(database_url=e.get('DATABASE_URL') or None, ai_worker_enabled=_boolean(e, 'AI_WORKER_ENABLED', False), mail_sync_enabled=_boolean(e, 'MAIL_SYNC_ENABLED', all(e.get(k) for k in ('DATABASE_URL', 'GRAPH_CLIENT_ID', 'GRAPH_TOKEN_CACHE_PATH', 'GRAPH_TOKEN_CACHE_KEY'))), mail_sync_scope=scope, mail_sync_mode=mode,
                   mail_sync_interval=interval, mail_sync_lookback_months=lookback, llm_provider=provider, llm_base_url=base,
                   llm_model=model, classifier_model=e.get('CLASSIFIER_MODEL', model),
                   summary_model=e.get('SUMMARY_MODEL', model), assistant_model=e.get('ASSISTANT_MODEL', model),
                   embedding_model=embed_model,
                   cache_backend=cache, queue_backend=queue, dry_run=_boolean(e, 'DRY_RUN', True),
                   auto_move_enabled=_boolean(e, 'AUTO_MOVE_ENABLED', False))
