"""Async database engine and transaction boundary."""
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url


def make_engine(url: str):
    parsed = make_url(url)
    if parsed.drivername not in ('sqlite+aiosqlite', 'postgresql+asyncpg'):
        raise ValueError('DATABASE_URL must use sqlite+aiosqlite or postgresql+asyncpg')
    engine = create_async_engine(parsed, hide_parameters=True)
    if parsed.drivername == 'sqlite+aiosqlite':
        is_file_db = bool(parsed.database and parsed.database != ':memory:')
        @event.listens_for(engine.sync_engine, 'connect')
        def configure_sqlite(connection, _record):
            cursor = connection.cursor()
            try:
                cursor.execute('PRAGMA foreign_keys=ON')
                cursor.execute('PRAGMA busy_timeout=5000')
                if is_file_db:
                    cursor.execute('PRAGMA journal_mode=WAL')
                    cursor.execute('PRAGMA synchronous=NORMAL')
            finally:
                cursor.close()
    return engine


def session_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


async def database_health(engine) -> str:
    """Check connectivity and that W02's schema is present, without returning errors."""
    from sqlalchemy import select
    from app.adapters.db.models import RetentionSettings
    try:
        async with engine.connect() as connection:
            await connection.execute(select(RetentionSettings.id).limit(1))
        return 'ok'
    except Exception:
        return 'offline_or_uninitialized'


async def last_sync_time(engine):
    from datetime import timezone
    from sqlalchemy import func, select
    from app.adapters.db.models import SyncCursor
    try:
        async with engine.connect() as connection:
            value = (await connection.execute(select(func.max(SyncCursor.last_success_at)))).scalar_one_or_none()
        if value is None:
            return None
        return value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except Exception:
        return None
