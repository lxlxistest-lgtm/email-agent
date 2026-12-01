"""Durable queue with atomic lease ownership; no network calls in transactions."""
from dataclasses import dataclass
from datetime import timedelta
import re
import secrets
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from app.adapters.db.models import BackgroundTask, new_id, utcnow


@dataclass(frozen=True)
class Claim:
    id: str
    message_id: str
    kind: str
    token: str
    attempts: int


class DatabaseQueue:
    def __init__(self, sessions): self.sessions = sessions

    async def enqueue(self, message_id, kind, key):
        if not kind or len(kind) > 64 or not key or len(key) > 256:
            raise ValueError('invalid task identity')
        async with self.sessions() as session:
            try:
                async with session.begin():
                    session.add(BackgroundTask(id=new_id(), message_id=message_id, kind=kind, idempotency_key=key))
                    await session.flush()
                return True
            except IntegrityError:
                # Only an existing key is treated as an idempotent replay.
                existing = (await session.execute(select(BackgroundTask).where(BackgroundTask.idempotency_key == key))).scalar_one_or_none()
                if existing is None: raise
                if existing.message_id != message_id or existing.kind != kind:
                    raise ValueError('task identity conflict') from None
                return False

    async def claim(self, kinds, lease_seconds=300):
        if not kinds or lease_seconds < 1: return None
        now = utcnow(); token = secrets.token_urlsafe(32)
        eligible = or_(and_(BackgroundTask.state == 'queued', BackgroundTask.available_at <= now),
                       and_(BackgroundTask.state == 'running', BackgroundTask.lease_until <= now))
        candidate = (select(BackgroundTask.id).where(BackgroundTask.kind.in_(kinds), eligible)
                     .order_by(BackgroundTask.available_at, BackgroundTask.id).limit(1).scalar_subquery())
        statement = (update(BackgroundTask).where(BackgroundTask.id == candidate, eligible)
                     .values(state='running', lease_token=token, lease_until=now + timedelta(seconds=lease_seconds),
                             attempts=BackgroundTask.attempts + 1, error_code=None)
                     .returning(BackgroundTask.id, BackgroundTask.message_id, BackgroundTask.kind, BackgroundTask.attempts))
        async with self.sessions.begin() as session:
            row = (await session.execute(statement)).first()
        return Claim(row.id, row.message_id, row.kind, token, row.attempts) if row else None

    async def complete(self, task_id, token):
        return await self._finish(task_id, token, state='completed', available_at=utcnow(), error_code=None)

    async def retry(self, task_id, token, delay_seconds, error_code):
        if delay_seconds < 0 or not re.fullmatch(r'[a-z_]{1,64}', error_code): raise ValueError('invalid retry')
        return await self._finish(task_id, token, state='queued', available_at=utcnow()+timedelta(seconds=delay_seconds), error_code=error_code)

    async def fail(self, task_id, token, error_code):
        if not re.fullmatch(r'[a-z_]{1,64}', error_code): raise ValueError('invalid failure')
        return await self._finish(task_id, token, state='failed', available_at=utcnow(), error_code=error_code)

    async def retire_exhausted(self, kinds, max_attempts, error_codes):
        if not kinds or max_attempts < 1 or not error_codes: return 0
        statement = (update(BackgroundTask)
                     .where(BackgroundTask.kind.in_(kinds), BackgroundTask.state == 'queued',
                            BackgroundTask.attempts >= max_attempts, BackgroundTask.error_code.in_(tuple(error_codes)))
                     .values(state='failed', lease_token=None, lease_until=None))
        async with self.sessions.begin() as session:
            result = await session.execute(statement)
            return result.rowcount

    async def requeue_failed(self, kinds=('classify',)):
        if not kinds: return 0
        statement = (update(BackgroundTask)
                     .where(BackgroundTask.kind.in_(kinds), BackgroundTask.state == 'failed')
                     .values(state='queued', attempts=0, available_at=utcnow(),
                             lease_token=None, lease_until=None, error_code=None))
        async with self.sessions.begin() as session:
            result = await session.execute(statement)
            return result.rowcount

    async def _finish(self, task_id, token, **values):
        statement = (update(BackgroundTask).where(BackgroundTask.id == task_id, BackgroundTask.state == 'running',
                      BackgroundTask.lease_token == token, BackgroundTask.lease_until > utcnow())
                     .values(**values, lease_token=None, lease_until=None))
        async with self.sessions.begin() as session:
            result = await session.execute(statement)
            return result.rowcount == 1
