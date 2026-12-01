"""Idempotently queue existing in-scope message versions without model calls."""
import asyncio
import hashlib
import os
import sys
from sqlalchemy import select
from app.adapters.db.database import make_engine, session_factory
from app.adapters.db.models import AuditEvent, BackgroundTask, Message, new_id, utcnow
from app.services.sync import months_before
from app.config import Settings


async def seed(sessions, lookback_months=1):
    cutoff = months_before(utcnow(), lookback_months)
    async with sessions.begin() as session:
        rows = (await session.execute(select(Message.id, Message.body).where(
            Message.folder_id.is_not(None), Message.is_deleted.is_(False),
            Message.received_at >= cutoff, Message.body.is_not(None)))).all()
        keys = {}
        for identity, body in rows:
            if body:
                key = 'classify:v1:' + identity + ':' + hashlib.sha256(body.encode('utf-8')).hexdigest()
                keys[key] = identity
        created = 0
        allkeys = list(keys)
        for offset in range(0, len(allkeys), 400):
            batch = allkeys[offset:offset + 400]
            known = set((await session.execute(select(BackgroundTask.idempotency_key).where(BackgroundTask.idempotency_key.in_(batch)))).scalars())
            for key in batch:
                if key not in known:
                    session.add(BackgroundTask(id=new_id(),message_id=keys[key],kind='classify',idempotency_key=key))
                    created += 1
        if created:
            session.add(AuditEvent(action="ai_tasks_seeded", outcome="success"))
        return created


async def main():
    settings=Settings.from_env()
    if not settings.database_url: raise RuntimeError('database required')
    engine=make_engine(settings.database_url)
    try: print('Queued in-scope message versions:',await seed(session_factory(engine),settings.mail_sync_lookback_months))
    finally: await engine.dispose()


if __name__ == '__main__':
    try: asyncio.run(main())
    except Exception:
        print('Queue initialization failed; check database and migration.',file=sys.stderr)
        sys.exit(1)
