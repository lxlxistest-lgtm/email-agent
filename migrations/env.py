"""Migrations use DATABASE_URL from the environment and never print it."""
import asyncio
import os
from alembic import context
from app.adapters.db.database import make_engine
from app.adapters.db.models import Base

config = context.config
target_metadata = Base.metadata


def migrate(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_online():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL is required for migration')
    engine = make_engine(url)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError('Offline migrations are not supported')
else:
    asyncio.run(run_online())
