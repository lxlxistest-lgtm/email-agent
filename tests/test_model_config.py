"""Personal model routing, isolation, policy and persistence; synthetic data only."""
import os
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from sqlalchemy import select
from app.adapters.db.database import session_factory
from app.adapters.db.models import AuditEvent, OllamaSettings, LegacyWorkspaceOwner, WebUser
from app.adapters.llm.ollama import OllamaProvider
from app.adapters.llm.provider import LLMError
from app.services.model_config import ConfiguredClassifier, resolve, normalize_origin
from app.services.workspaces import WorkspaceManager
from tests import test_web_auth as fixtures

class ModelConfigTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WebAuthTests.asyncSetUp
    asyncTearDown = fixtures.WebAuthTests.asyncTearDown
    client = fixtures.WebAuthTests.client
    register = fixtures.WebAuthTests.register
    workspace = fixtures.WebAuthTests.workspace
    body = {'name': 'My LAN Ollama', 'base_url': 'http://ollama.test:11434',
            'classifier_model': 'classify:1', 'summary_model': 'summary:1', 'assistant_model': 'assistant:1'}
    models = ['classify:1', 'summary:1', 'assistant:1']
    async def users(self):
        await self.register(self.one, 'alice'); await self.register(self.two, 'bobby')
    def policy(self): return patch.dict(os.environ, {'OLLAMA_ALLOWED_ORIGINS': self.body['base_url']})
    def probe(self): return patch.object(OllamaProvider, 'list_models', AsyncMock(return_value=self.models))

    async def test_isolation_persistence_and_reset(self):
        await self.users()
        with self.policy(), self.probe():
            r = await self.one.post('/api/v1/settings/ollama/test', json={'base_url': self.body['base_url']})
            self.assertEqual(r.status_code, 200, r.text); self.assertEqual(r.json()['models'], self.models)
            self.assertIsInstance(r.json()['latency_ms'], int); self.assertGreaterEqual(r.json()['latency_ms'], 0)
            r = await self.one.put('/api/v1/settings/ollama', json=self.body)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((await self.one.get('/api/v1/settings')).json()['classifier_model'], 'classify:1')
            self.assertEqual((await self.two.get('/api/v1/settings/ollama')).json()['source'], 'server')
            await self.app.state.workspaces.close(); self.app.state.workspaces = WorkspaceManager(self.app)
            saved = (await self.one.get('/api/v1/settings/ollama')).json()
            self.assertEqual(saved['base_url'], self.body['base_url']); self.assertEqual(saved['source'], 'personal')
            self.assertEqual((await self.one.delete('/api/v1/settings/ollama')).status_code, 200)
            self.assertEqual((await self.one.get('/api/v1/settings/ollama')).json()['source'], 'server')
        a = await self.workspace('alice')
        async with session_factory(a.engine)() as s:
            actions = (await s.execute(select(AuditEvent.action))).scalars().all()
        for action in ('ollama_connection_tested', 'ollama_connection_updated', 'ollama_connection_reset'): self.assertIn(action, actions)

    async def test_network_policy_csrf_and_auth(self):
        await self.users()
        with self.policy(), patch.object(OllamaProvider, 'list_models', AsyncMock()) as probe:
            for url in ('http://169.254.169.254', 'http://127.0.0.1:8123', 'http://ollama.test:22',
                        'http://ollama.test:11434/api/chat', 'http://user:pass@ollama.test:11434',
                        'http://ollama.test:11434?x=1', 'file:///etc/passwd', 'http://ollama.test:11434/#x'):
                self.assertEqual((await self.one.post('/api/v1/settings/ollama/test', json={'base_url': url})).status_code, 400)
            self.one.headers.pop('X-CSRF-Token')
            self.assertEqual((await self.one.put('/api/v1/settings/ollama', json=self.body)).status_code, 403)
            self.one.cookies.clear()
            for method, path, body in [('GET', '', None), ('POST', '/test', {'base_url': self.body['base_url']}), ('PUT', '', self.body), ('DELETE', '', None)]:
                self.assertEqual((await self.one.request(method, '/api/v1/settings/ollama' + path, json=body)).status_code, 401)
            probe.assert_not_awaited()

    async def test_failed_probe_preserves_connection_and_policy_removal_blocks_inference(self):
        await self.users()
        with self.policy():
            with self.probe(): self.assertEqual((await self.one.put('/api/v1/settings/ollama', json=self.body)).status_code, 200)
            for mock in (AsyncMock(side_effect=LLMError('offline')), AsyncMock(return_value=[])):
                with patch.object(OllamaProvider, 'list_models', mock):
                    result = await self.one.put('/api/v1/settings/ollama', json={**self.body, 'name': 'Do not save'})
                    self.assertIn(result.status_code, (400, 503))
                self.assertEqual((await self.one.get('/api/v1/settings/ollama')).json()['name'], self.body['name'])
        with patch.dict(os.environ, {'OLLAMA_ALLOWED_ORIGINS': ''}):
            self.assertEqual((await self.one.get('/api/v1/model-status')).json()['status'], 'offline')

    async def test_requests_and_worker_apply_models_but_embeddings_stay_original(self):
        await self.users(); w = await self.workspace('alice'); sessions = session_factory(w.engine); default = AsyncMock()
        with self.policy(), self.probe():
            await self.one.put('/api/v1/settings/ollama', json=self.body)
            cfg, first = await resolve(sessions, w.settings, default)
            self.assertEqual(cfg.summary_model, 'summary:1')
            await first.embed('unchanged-embedding', ['synthetic'])
            default.embed.assert_awaited_once_with('unchanged-embedding', ['synthetic'], dimensions=512)
            worker = ConfiguredClassifier(sessions, w.settings, default)
            with patch('app.services.analysis.Classifier') as cls:
                cls.return_value.handle = AsyncMock(return_value=True)
                self.assertTrue(await worker.handle('claim', None)); self.assertEqual(cls.call_args.args[1], 'classify:1')
                self.assertEqual(cls.return_value.handle.call_args.args[1].base_url, self.body['base_url'])
            with patch('app.api.analysis.Summarizer') as summary:
                summary.return_value.summarize = AsyncMock(return_value={'items': []})
                r = await self.one.post('/api/v1/summaries', json={'message_ids': ['synthetic']})
                self.assertEqual(r.status_code, 200, r.text); self.assertEqual(summary.call_args.args[2], 'summary:1')
                self.assertEqual(summary.call_args.args[1].base_url, self.body['base_url'])
            with patch('app.api.assistant.Assistant') as assistant:
                assistant.return_value.answer = AsyncMock(return_value={'answer': 'synthetic'})
                self.assertEqual((await self.one.post('/api/v1/assistant', json={'question': 'synthetic'})).status_code, 200)
                self.assertEqual(assistant.call_args.args[2:4], ('assistant:1', 'summary:1'))
            await self.one.delete('/api/v1/settings/ollama')
            self.assertEqual(first.base_url, self.body['base_url'])
            with patch('app.services.analysis.Classifier') as cls:
                cls.return_value.handle = AsyncMock(return_value=True)
                await worker.handle('next-claim', None); self.assertEqual(cls.call_args.args[1], w.settings.classifier_model)

    async def test_legacy_owner_matches_operator_and_other_users_stay_isolated(self):
        await self.users()
        async with self.sessions.begin() as s:
            alice = (await s.execute(select(WebUser).where(WebUser.username == 'alice'))).scalar_one()
            s.add(LegacyWorkspaceOwner(id=1, user_id=alice.id))
        from app.services.sync_control import SyncControl
        self.app.state.sync_control = SyncControl(self.app.state.engine)
        with self.policy(), self.probe():
            self.assertEqual((await self.one.put('/api/v1/settings/ollama', json=self.body)).status_code, 200)
            async with self.sessions() as s: self.assertEqual((await s.get(OllamaSettings, 1)).summary_model, 'summary:1')
            self.assertEqual((await self.two.get('/api/v1/settings/ollama')).json()['source'], 'server')
            async with self.client() as operator:
                operator.headers['Authorization'] = 'Bearer legacy-secret'
                self.assertEqual((await operator.get('/api/v1/settings')).json()['summary_model'], 'summary:1')

class OllamaListTests(unittest.IsolatedAsyncioTestCase):
    async def test_list_is_readonly_validated_and_has_origin_cache_identity(self):
        requests = []
        def handler(request):
            requests.append(request); return httpx.Response(200, json={'models': [{'name': 'model:1'}, {'name': 'model:1'}]})
        p = OllamaProvider('http://one.test', transport=httpx.MockTransport(handler))
        self.assertEqual(await p.list_models(), ['model:1'])
        self.assertEqual((requests[0].method, requests[0].url.path, requests[0].content), ('GET', '/api/tags', b''))
        self.assertNotEqual(p.cache_namespace, OllamaProvider('http://two.test').cache_namespace)
        for response in (httpx.Response(302, headers={'location': 'http://other.test'}), httpx.Response(200, json={'models': [{'name': 123}]})):
            bad = OllamaProvider('http://one.test', transport=httpx.MockTransport(lambda r: response))
            with self.assertRaises(LLMError): await bad.list_models()
        self.assertEqual(normalize_origin('http://OLLAMA.test:80/'), 'http://ollama.test')
