import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta

import httpx
from sqlalchemy import select
from app.adapters.db.database import make_engine, session_factory
from app.adapters.db.models import AuditEvent, Message, MessageAlias, SyncCursor, utcnow
from app.adapters.graph.client import GraphClient, GraphError
from app.services.sync import InboxSync

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta'
RECENT = utcnow().isoformat()


class FakeAuth:
    async def identity(self): return 'stable-identity'
    async def access_token(self): return 'secret-token'


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = ROOT / '.runtime' / 'test-tmp'; temp.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=temp)
        self.url = 'sqlite+aiosqlite:///' + str(Path(self.tmp.name) / 'db')
        env = dict(os.environ, DATABASE_URL=self.url, PYTHONPATH=os.pathsep.join(sys.path))
        subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], cwd=ROOT, env=env, check=True, capture_output=True, timeout=30)
        self.engine = make_engine(self.url); self.sessions = session_factory(self.engine)

    async def asyncTearDown(self):
        await self.engine.dispose(); self.tmp.cleanup()

    def service(self, handler):
        return InboxSync(self.sessions, GraphClient(FakeAuth(), httpx.MockTransport(handler)))

    async def test_pages_restart_dedupe_updates_removed_and_cleanup(self):
        calls=[]
        def handle(req):
            calls.append(req)
            self.assertIn('ImmutableId', req.headers['prefer'])
            token = req.url.params.get('$deltatoken') or req.url.params.get('$skiptoken')
            if token == 'page2':
                return httpx.Response(200, json={'value':[{'id':'a','isRead':True}], '@odata.deltaLink':BASE+'?$deltatoken=end'})
            if token == 'end':
                return httpx.Response(200, json={'value':[{'id':'a','@removed':{'reason':'deleted'}}], '@odata.deltaLink':BASE+'?$deltatoken=end2'})
            return httpx.Response(200, json={'value':[{'id':'a','receivedDateTime':RECENT,'subject':'subject','isRead':False,'body':{'content':'private','contentType':'text'}},{'id':'a','receivedDateTime':RECENT,'isRead':False}], '@odata.nextLink':BASE+'?$skiptoken=page2'})
        sync = self.service(handle)
        self.assertEqual((await sync.run_once())['pages'], 2)
        async with self.sessions() as session:
            messages = (await session.execute(select(Message))).scalars().all()
            self.assertEqual(len(messages), 1); self.assertTrue(messages[0].is_read); self.assertEqual(messages[0].body, 'private')
            self.assertEqual(len((await session.execute(select(MessageAlias))).scalars().all()), 1)
        await sync.run_once()
        async with self.sessions.begin() as session:
            message = (await session.execute(select(Message))).scalar_one()
            self.assertIsNone(message.folder_id); self.assertFalse(message.is_deleted)
            message.body_stored_at = utcnow() - timedelta(days=65)
        await sync.cleanup_bodies()
        async with self.sessions() as session:
            message = (await session.execute(select(Message))).scalar_one()
            self.assertIsNone(message.body); self.assertIsNotNone(message.body_cleared_at)
            self.assertEqual(len((await session.execute(select(AuditEvent).where(AuditEvent.action == 'expired_local_bodies_cleared'))).scalars().all()), 1)

    async def test_midpage_failure_rolls_back_and_resumes(self):
        def bad(req):
            return httpx.Response(200, json={'value':[{'id':'good','receivedDateTime':RECENT,'isRead':False},{'id':'bad','receivedDateTime':RECENT,'isRead':'yes'}], '@odata.deltaLink':BASE+'?$deltatoken=a'})
        with self.assertRaises(GraphError): await self.service(bad).run_once()
        async with self.sessions() as session:
            self.assertEqual((await session.execute(select(Message))).scalars().all(), [])
            self.assertIsNone((await session.execute(select(SyncCursor))).scalar_one().delta_link)
        def good(req): return httpx.Response(200, json={'value':[{'id':'good','receivedDateTime':RECENT,'isRead':False}], '@odata.deltaLink':BASE+'?$deltatoken=a'})
        await self.service(good).run_once()
        async with self.sessions() as session:
            self.assertEqual(len((await session.execute(select(Message))).scalars().all()), 1)

    async def test_cursor_expired_resets_without_deletion(self):
        def first(req): return httpx.Response(200,json={'value':[{'id':'a','receivedDateTime':RECENT,'isRead':False}], '@odata.deltaLink':BASE+'?$deltatoken=old'})
        await self.service(first).run_once()
        result = await self.service(lambda req: httpx.Response(410)).run_once()
        self.assertEqual(result['state'], 'reset_required')
        async with self.sessions() as session:
            self.assertEqual(len((await session.execute(select(Message))).scalars().all()), 1)
            self.assertIsNone((await session.execute(select(SyncCursor))).scalar_one().delta_link)

    async def test_recent_window_filters_initial_and_unexpected_old_changes(self):
        old = (utcnow() - timedelta(days=70)).isoformat()
        def handle(req):
            self.assertTrue(req.url.params['$filter'].startswith('receivedDateTime ge '))
            return httpx.Response(200, json={'value': [
                {'id': 'recent', 'receivedDateTime': RECENT, 'isRead': False},
                {'id': 'old', 'receivedDateTime': old, 'isRead': False, 'body': {'content': 'old private'}},
                {'id': 'unknown', 'isRead': False},
            ], '@odata.deltaLink': BASE+'?$deltatoken=done'})
        await self.service(handle).run_once()
        async with self.sessions() as session:
            self.assertEqual(len((await session.execute(select(Message))).scalars().all()), 1)
            self.assertEqual(len((await session.execute(select(MessageAlias))).scalars().all()), 1)

    async def test_cursor_cannot_exfiltrate_token(self):
        called=[]
        graph = GraphClient(FakeAuth(), httpx.MockTransport(lambda r: called.append(r)))
        for link in ('https://evil.test/v1.0/me/mailFolders/inbox/messages/delta', 'https://graph.microsoft.com/v1.0/me/sendMail'):
            with self.assertRaises(GraphError): await graph.delta_inbox(link)
        self.assertEqual(called, [])
