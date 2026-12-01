import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from app.api.sync import router
from app.services.sync_control import SyncControl


class ControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_cancel_resume_and_history(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        class Worker:
            async def run_once(self, control):
                control.progress(12)
                entered.set()
                await release.wait()
                control.checkpoint()
                return {'state': 'completed'}

        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {
            'DATA_DIR': folder, 'EMAIL_AGENT_API_TOKEN': 'local-test'
        }), patch('app.services.sync_control.build_sync', return_value=(Worker(), Path(folder)/'cache')):
            app = FastAPI()
            app.include_router(router)
            control = app.state.sync_control = SyncControl(object())
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                base = '/api/v1/sync/'
                self.assertEqual((await client.post(base+'start')).status_code, 401)
                client.headers['Authorization'] = 'Bearer local-test'
                self.assertEqual((await client.post(base+'start')).status_code, 202)
                await entered.wait()
                self.assertEqual((await client.post(base+'start')).status_code, 409)
                self.assertEqual((await client.get(base+'status')).json()['processed'], 12)
                self.assertEqual((await client.post(base+'cancel')).json()['state'], 'stopping')
                release.set()
                await control.task
                self.assertEqual(control.status()['state'], 'cancelled')
                control.start('scheduled')
                await control.task
                history = (await client.get(base+'history')).json()['items']
                self.assertEqual([row['state'] for row in history], ['completed', 'cancelled'])
                self.assertEqual(SyncControl(object()).history, history)
