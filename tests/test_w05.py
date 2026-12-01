import asyncio
from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy import select, update
from app.adapters.db.database import make_engine, session_factory
from app.adapters.db.models import Account, BackgroundTask, Folder, Message, utcnow
from app.adapters.llm.ollama import OllamaProvider
from app.adapters.llm.provider import LLMError
from app.backends.database_queue import DatabaseQueue
from app.backends.local import LocalEventBus, LocalLock, MemoryCache
from app.workers.ai_worker import AIWorker
from app.services.seed_ai_tasks import seed

ROOT=Path(__file__).resolve().parents[1]


class LocalTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_backends(self):
        cache=MemoryCache(); await cache.set('a', 'b', 10); self.assertEqual(await cache.get('a'),'b')
        lock=LocalLock(); self.assertIs(lock.lock('x'),lock.lock('x'))
        bus=LocalEventBus()
        async with bus.subscribe() as queue:
            await bus.publish({'event':'updated'}); self.assertEqual(await queue.get(),{'event':'updated'})

    async def test_ollama_json_health_and_no_secret_errors(self):
        def handler(req):
            if req.url.path == '/api/tags': return httpx.Response(200,json={'models':[{'name':'qwen3.5:9b'}]})
            self.assertEqual(req.url.path,'/api/chat')
            return httpx.Response(200,json={'done':True,'message':{'content':'{"ok": true}'}})
        provider=OllamaProvider('http://test',httpx.MockTransport(handler))
        self.assertEqual(await provider.health('qwen3.5:9b'),'ok')
        self.assertEqual(await provider.generate_json('qwen3.5:9b',[{'role':'user','content':'test'}]),{'ok':True})
        self.assertEqual(await provider.health('other'),'model_missing')
        def offline(req): raise httpx.ConnectError('private token')
        p=OllamaProvider('http://test',httpx.MockTransport(offline))
        self.assertEqual(await p.health('x'),'offline')
        with self.assertRaises(LLMError) as e: await p.generate_json('x',[])
        self.assertEqual(str(e.exception),'offline')


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root=ROOT/'.runtime'/'test-tmp';root.mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=root)
        self.url='sqlite+aiosqlite:///'+str(Path(self.tmp.name)/'db')
        subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=dict(os.environ,DATABASE_URL=self.url,PYTHONPATH=os.pathsep.join(sys.path)),check=True,capture_output=True,timeout=30)
        self.engine=make_engine(self.url);self.sessions=session_factory(self.engine);self.queue=DatabaseQueue(self.sessions)
        async with self.sessions.begin() as s: s.add(Account(id='a',provider='m',external_id='a'))
        async with self.sessions.begin() as s: s.add(Message(id='m',account_id='a',is_read=False))

    async def asyncTearDown(self): await self.engine.dispose();self.tmp.cleanup()

    async def test_idempotent_concurrent_claim_and_lease_expiry(self):
        self.assertTrue(await self.queue.enqueue('m','classify','key'))
        self.assertFalse(await self.queue.enqueue('m','classify','key'))
        claims=await asyncio.gather(self.queue.claim(('classify',)),self.queue.claim(('classify',)))
        live=[c for c in claims if c];self.assertEqual(len(live),1)
        self.assertFalse(await self.queue.complete(live[0].id,'wrong'))
        async with self.sessions.begin() as s:
            await s.execute(update(BackgroundTask).where(BackgroundTask.id==live[0].id).values(lease_until=utcnow()-timedelta(seconds=1)))
        self.assertFalse(await self.queue.complete(live[0].id,live[0].token))
        next_claim=await self.queue.claim(('classify',));self.assertEqual(next_claim.attempts,2)
        self.assertTrue(await self.queue.complete(next_claim.id,next_claim.token))

    async def test_seed_only_recent_inbox_with_body_and_is_idempotent(self):
        async with self.sessions.begin() as s:
            s.add(Folder(id='f', account_id='a', provider_id='inbox'))
        async with self.sessions.begin() as s:
            m=await s.get(Message,'m');m.folder_id='f';m.body='private';m.received_at=utcnow()
            s.add(Message(id='old',account_id='a',folder_id='f',is_read=False,body='old',received_at=utcnow()-timedelta(days=70)))
        self.assertEqual(await seed(self.sessions),1)
        self.assertEqual(await seed(self.sessions),0)
        async with self.sessions() as s:
            tasks=(await s.execute(select(BackgroundTask))).scalars().all()
            self.assertEqual(len(tasks),1)
            self.assertEqual(tasks[0].message_id,'m')

    async def test_offline_retry_then_recovery_and_unhandled_stays_queued(self):
        await self.queue.enqueue('m','classify','key')
        self.assertFalse(await AIWorker(self.queue,None,{}).process_one())
        calls=[]
        async def handler(claim, provider):
            calls.append(claim.id)
            if len(calls)==1: raise LLMError('offline')
        worker=AIWorker(self.queue,None,{'classify':handler})
        self.assertTrue(await worker.process_one())
        async with self.sessions.begin() as s:
            task=(await s.execute(select(BackgroundTask))).scalar_one()
            self.assertEqual((task.state,task.error_code),('queued','offline'))
            task.available_at=utcnow()-timedelta(seconds=1)
        self.assertTrue(await worker.process_one())
        async with self.sessions() as s:
            task=(await s.execute(select(BackgroundTask))).scalar_one()
            self.assertEqual((task.state,task.attempts),('completed',2))

    async def test_non_transient_errors_stop_retrying_after_max_attempts(self):
        await self.queue.enqueue('m','classify','key-bad')
        calls=[]
        async def handler(claim, provider):
            calls.append(claim.attempts)
            raise LLMError('invalid_response')
        worker=AIWorker(self.queue,None,{'classify':handler},max_attempts=3)
        for expected_state in ('queued','queued','failed'):
            self.assertTrue(await worker.process_one())
            async with self.sessions.begin() as s:
                task=(await s.execute(select(BackgroundTask))).scalar_one()
                self.assertEqual((task.state,task.error_code),(expected_state,'invalid_response'))
                task.available_at=utcnow()-timedelta(seconds=1)
        self.assertEqual(calls,[1,2,3])
        # No new email -> worker stays idle and never invokes the GPU/handler again.
        self.assertFalse(await worker.process_one())
        self.assertEqual(calls,[1,2,3])

    async def test_retire_exhausted_clears_old_stuck_tasks_without_gpu(self):
        from app.workers.ai_worker import TERMINAL_ERRORS
        async with self.sessions.begin() as s:
            s.add(Message(id='m2',account_id='a',is_read=False))
        await self.queue.enqueue('m','classify','key-stuck')
        await self.queue.enqueue('m2','classify','key-offline')
        async with self.sessions.begin() as s:
            await s.execute(update(BackgroundTask).where(BackgroundTask.idempotency_key=='key-stuck')
                .values(attempts=19,error_code='invalid_response',available_at=utcnow()-timedelta(seconds=1)))
            await s.execute(update(BackgroundTask).where(BackgroundTask.idempotency_key=='key-offline')
                .values(attempts=19,error_code='offline',available_at=utcnow()-timedelta(seconds=1)))
        retired=await self.queue.retire_exhausted(('classify',),3,TERMINAL_ERRORS)
        self.assertEqual(retired,1)
        async with self.sessions() as s:
            rows={t.idempotency_key:(t.state,t.error_code) for t in (await s.execute(select(BackgroundTask))).scalars().all()}
            self.assertEqual(rows['key-stuck'],('failed','invalid_response'))
            self.assertEqual(rows['key-offline'],('queued','offline'))
