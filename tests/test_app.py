import asyncio
import unittest
from unittest.mock import patch
from app.main import app, health, lifespan, unexpected_error


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_lifespan_and_health_are_truthful(self):
        with patch.dict('os.environ', {}, clear=True):
            async with lifespan(app):
                self.assertTrue(app.state.settings.dry_run)
                self.assertEqual(await health(), {'status': 'degraded', 'database': 'not_configured',
                                                  'graph': 'not_configured', 'llm': 'not_configured', 'last_sync': None})

    async def test_unexpected_error_does_not_expose_secret(self):
        with self.assertLogs('email_agent', level='ERROR') as logs:
            response = await unexpected_error(None, Exception('secret'))
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('secret', str(logs.output) + response.body.decode())
