import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from sqlalchemy import select
from app.adapters.db.database import make_engine, session_factory
from app.adapters.db.models import Account, Folder, Message, MessageChunk, utcnow
from app.adapters.llm.provider import LLMError
from app.services.assistant import Assistant
from app.services.rag import RagIndexer, RagRetriever, chunk_email, cosine_dot, pack_vector, unpack_vector

ROOT = Path(__file__).resolve().parents[1]


def _vec(values):
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


class FakeRagProvider:
    def __init__(self, embed_fn, json_outputs=None):
        self.embed_fn = embed_fn
        self.json_outputs = list(json_outputs or [])
        self.embed_calls = 0

    async def embed(self, model, texts, dimensions=512):
        self.embed_calls += 1
        return [self.embed_fn(t) for t in texts]

    async def generate_json(self, model, messages, schema=None):
        return self.json_outputs.pop(0)


class RagTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = ROOT / '.runtime' / 'test-tmp'
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=root)
        url = 'sqlite+aiosqlite:///' + str(Path(self.tmp.name) / 'db')
        subprocess.run(
            [sys.executable, '-m', 'alembic', 'upgrade', 'head'],
            cwd=ROOT,
            env=dict(os.environ, DATABASE_URL=url, PYTHONPATH=os.pathsep.join(sys.path)),
            check=True,
            capture_output=True,
            timeout=30,
        )
        self.engine = make_engine(url)
        self.sessions = session_factory(self.engine)
        async with self.sessions.begin() as s:
            s.add(Account(id='a', provider='m', external_id='a'))
        async with self.sessions.begin() as s:
            s.add_all([
                Folder(id='f_in', account_id='a', provider_id='inbox', display_name='Inbox'),
                Folder(id='f_other', account_id='a', provider_id='promo', display_name='Promo'),
            ])
        async with self.sessions.begin() as s:
            s.add_all([
                Message(
                    id='m_solar',
                    account_id='a',
                    folder_id='f_other',
                    is_read=False,
                    received_at=utcnow(),
                    subject='Mehr Speicher fuer Ihre Anker Solarbank',
                    sender='noreply@solarhandel24.de',
                    body=('Header navigation text ' * 40) + ' Anker Solarbank 2 Pro Black Friday 30 Prozent Rabatt 999 EUR.',
                ),
                Message(
                    id='m_ship',
                    account_id='a',
                    folder_id='f_in',
                    is_read=True,
                    received_at=utcnow(),
                    subject='In Zustellung: Paket',
                    sender='shipment@shop.de',
                    body='Ihr Paket wird heute zugestellt. Black Friday Banner.',
                ),
            ])

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    def test_chunk_and_vector_roundtrip(self):
        long_body = 'word ' * 400
        chunks = chunk_email('Subj', 'a@b.de', long_body, chunk_size=300, overlap=50, max_chunks=4)
        self.assertEqual(len(chunks), 4)
        self.assertTrue(chunks[0].startswith('Subject: Subj\nFrom: a@b.de\n'))
        v = _vec([1.0, 2.0, 3.0, 4.0])
        unpacked = unpack_vector(pack_vector(v), 4)
        self.assertAlmostEqual(cosine_dot(v, unpacked), 1.0, places=2)

    async def test_indexer_idempotent_and_hybrid_rag_search(self):
        def embed_fn(text):
            low = text.lower()
            if 'solar' in low or '太阳能' in low or 'solarbank' in low:
                return _vec([1.0, 0.0, 0.0, 0.0])
            return _vec([0.0, 1.0, 0.0, 0.0])

        provider = FakeRagProvider(
            embed_fn,
            json_outputs=[
                {'intent': 'search_emails', 'folder': 'inbox', 'query': 'Black Friday', 'keywords': ['Black Friday'], 'category': None, 'message_id': None, 'message_ids': [], 'period': None},
                {'answer': 'Anker Solarbank 2 Pro 黑五 30% 折扣（999 EUR）。'},
            ],
        )
        indexer = RagIndexer(self.sessions, provider, 'qwen3-embedding:latest', dimensions=4)
        self.assertEqual(await indexer.index_batch(batch_messages=10), 2)
        self.assertEqual(await indexer.index_batch(batch_messages=10), 0)
        async with self.sessions() as s:
            chunks = (await s.execute(select(MessageChunk))).scalars().all()
            self.assertGreaterEqual(len(chunks), 2)

        assistant = Assistant(self.sessions, provider, 'qwen3.5:9b', 'qwen3.5:9b', embedding_model='qwen3-embedding:latest')
        res = await assistant.answer('太阳能设备在黑五有哪些打折？', folder_id='all')
        self.assertEqual(res['items'][0]['id'], 'm_solar')
        self.assertIn('Anker Solarbank', res['answer'])

    async def test_retriever_gracefully_degrades_when_embed_offline(self):
        class OfflineEmbedProvider:
            async def embed(self, model, texts, dimensions=512):
                raise LLMError('offline')

        hits = await RagRetriever(self.sessions, OfflineEmbedProvider(), 'qwen3-embedding:latest', dimensions=4).search('test', ())
        self.assertEqual(hits, [])

    async def test_indexer_caps_non_transient_embed_failures(self):
        class BadEmbedProvider:
            def __init__(self):
                self.calls = 0

            async def embed(self, model, texts, dimensions=512):
                self.calls += 1
                raise LLMError('invalid_response')

        provider = BadEmbedProvider()
        indexer = RagIndexer(self.sessions, provider, 'qwen3-embedding:latest', dimensions=4, max_embed_attempts=2)
        for _ in range(2):
            with self.assertRaises(LLMError):
                await indexer.index_batch(batch_messages=10)
        self.assertEqual(provider.calls, 2)
        # After max_embed_attempts, broken messages are skipped -> 0 GPU calls when idle.
        self.assertEqual(await indexer.index_batch(batch_messages=10), 0)
        self.assertEqual(provider.calls, 2)
