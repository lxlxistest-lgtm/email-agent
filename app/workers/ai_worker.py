"""Generic, bounded worker. Unsupported kinds remain queued until W06 handlers exist."""
import asyncio
import logging
from app.adapters.llm.provider import LLMError

logger = logging.getLogger('email_agent.ai_worker')

TRANSIENT_ERRORS = frozenset({'offline', 'unavailable'})
TERMINAL_ERRORS = frozenset({
    'invalid_response', 'request_failed', 'input_unavailable',
    'rule_conflict', 'rule_config_error', 'provider_error', 'handler_error',
})
KNOWN_ERRORS = TRANSIENT_ERRORS | TERMINAL_ERRORS
DEFAULT_MAX_ATTEMPTS = 3


class AIWorker:
    def __init__(self, queue, provider, handlers, *, lease_seconds=300, max_attempts=DEFAULT_MAX_ATTEMPTS):
        self.queue, self.provider, self.handlers = queue, provider, handlers
        self.lease_seconds = lease_seconds
        self.max_attempts = max(1, int(max_attempts))

    async def process_one(self):
        claim = await self.queue.claim(tuple(self.handlers), self.lease_seconds)
        if claim is None: return False
        try:
            # A handler owns business validation and durable result persistence.
            completed = await self.handlers[claim.kind](claim, self.provider)
            if completed is not True and not await self.queue.complete(claim.id, claim.token):
                logger.warning('AI task lease expired before completion')
        except LLMError as error:
            category = error.code if error.code in KNOWN_ERRORS else 'provider_error'
            if category not in TRANSIENT_ERRORS and claim.attempts >= self.max_attempts:
                await self.queue.fail(claim.id, claim.token, category)
                logger.warning('AI task permanently failed; category=%s attempts=%s', category, claim.attempts)
            else:
                delay = min(900, 15 * 2 ** min(claim.attempts, 6))
                await self.queue.retry(claim.id, claim.token, delay, category)
                logger.warning('AI task deferred; category=%s', category)
        except Exception:
            if claim.attempts >= self.max_attempts:
                await self.queue.fail(claim.id, claim.token, 'handler_error')
                logger.error('AI task permanently failed; category=handler_error attempts=%s', claim.attempts)
            else:
                await self.queue.retry(claim.id, claim.token, 60, 'handler_error')
                logger.error('AI task deferred; category=handler_error')
        return True

    async def run_forever(self, interval=5, max_idle_interval=30):
        if hasattr(self.queue, 'retire_exhausted'):
            try:
                retired = await self.queue.retire_exhausted(tuple(self.handlers), self.max_attempts, TERMINAL_ERRORS)
                if retired:
                    logger.info('Retired exhausted AI tasks; count=%s', retired)
            except Exception:
                logger.error('AI worker startup cleanup failed; category=internal')
        idle_delay = interval
        while True:
            try:
                processed = await self.process_one()
            except Exception:
                logger.error('AI worker failed; category=internal')
                processed = False
            if processed:
                idle_delay = interval
            else:
                await asyncio.sleep(idle_delay)
                idle_delay = min(max_idle_interval, idle_delay * 2)
