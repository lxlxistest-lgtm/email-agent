import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.adapters.db.database import make_engine, session_factory, database_health
from app.adapters.db.models import Account, AuditEvent, Folder, Message, MessageAlias, RetentionSettings
from app.adapters.db.repositories import MessageRepository, RetentionRepository

ROOT = Path(__file__).resolve().parents[1]


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp_root = ROOT / ".runtime" / "test-tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root)
        self.url = 'sqlite+aiosqlite:///' + str(Path(self.tmp.name) / 'test.db')
        self.migrate('upgrade', 'head')
        self.engine = make_engine(self.url)
        self.sessions = session_factory(self.engine)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    def migrate(self, *args):
        env = dict(os.environ, DATABASE_URL=self.url, PYTHONPATH=os.pathsep.join(sys.path))
        subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=ROOT, env=env,
                       check=True, capture_output=True, timeout=20)

    async def test_migration_is_repeatable_and_survives_reopen(self):
        self.migrate('upgrade', 'head')
        async with self.sessions.begin() as session:
            self.assertEqual(await RetentionRepository(session).get_months(), 1)
            await RetentionRepository(session).set_months(2)
        await self.engine.dispose()
        self.engine = make_engine(self.url)
        self.sessions = session_factory(self.engine)
        async with self.sessions() as session:
            self.assertEqual(await RetentionRepository(session).get_months(), 2)
            self.assertEqual(len((await session.execute(select(AuditEvent))).scalars().all()), 1)
        self.assertEqual(await database_health(self.engine), 'ok')
        self.migrate('check')

    async def test_duplicates_and_transaction_rollback(self):
        async with self.sessions.begin() as session:
            session.add(Account(id='a', provider='microsoft', external_id='user'))
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                session.add(Account(id='b', provider='microsoft', external_id='user'))
        async with self.sessions() as session:
            self.assertIsNone(await session.get(Account, 'b'))
        with self.assertRaises(RuntimeError):
            async with self.sessions.begin() as session:
                await RetentionRepository(session).set_months(3)
                raise RuntimeError('rollback')
        async with self.sessions() as session:
            self.assertEqual(await RetentionRepository(session).get_months(), 1)
            self.assertEqual(len((await session.execute(select(AuditEvent))).scalars().all()), 0)

    async def test_alias_lookup_unique_and_cross_account_protection(self):
        async with self.sessions.begin() as session:
            session.add_all([Account(id='a', provider='m', external_id='a'), Account(id='b', provider='m', external_id='b')])
        async with self.sessions.begin() as session:
            session.add(Folder(id='f', account_id='a', provider_id='inbox'))
        async with self.sessions.begin() as session:
            session.add(Message(id='msg', account_id='a', folder_id='f'))
        async with self.sessions.begin() as session:
            session.add(MessageAlias(id='alias', account_id='a', message_id='msg', provider_id='remote'))
        async with self.sessions() as session:
            self.assertEqual((await MessageRepository(session).by_provider_id('a', 'remote')).id, 'msg')
            self.assertIsNone(await MessageRepository(session).by_provider_id('b', 'remote'))
        for entity in (MessageAlias(id='dup', account_id='a', message_id='msg', provider_id='remote'),
                       MessageAlias(id='cross', account_id='b', message_id='msg', provider_id='other'),
                       Message(id='crossmsg', account_id='b', folder_id='f')):
            with self.assertRaises(IntegrityError):
                async with self.sessions.begin() as session:
                    session.add(entity)

    async def test_retention_validation_and_downgrade(self):
        async with self.sessions() as session:
            for value in (0, -1, True, '2'):
                with self.assertRaises(ValueError):
                    await RetentionRepository(session).set_months(value)
        await self.engine.dispose()
        self.migrate('downgrade', 'base')
        self.assertEqual(await database_health(self.engine), 'offline_or_uninitialized')
        self.migrate('upgrade', 'head')
        self.assertEqual(await database_health(self.engine), 'ok')
