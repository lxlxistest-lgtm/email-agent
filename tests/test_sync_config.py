"""Sync policy calculation, workspace isolation, retention/cursor coordination, and hot wakeup."""
import asyncio
from datetime import datetime, timezone
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select

from app.adapters.db.database import session_factory
from app.adapters.db.models import Account, AuditEvent, Folder, RetentionSettings, SyncCursor
from app.services.sync_config import SyncPolicy, in_quiet_window, next_run_after
from app.services.sync_control import SyncControl
from app.services.workspaces import WorkspaceManager
from tests import test_web_auth as fixtures


class SyncScheduleMathTests(unittest.TestCase):
    def _policy(self, **overrides):
        base = dict(
            source='personal',
            lookback_months=1,
            sync_scope='inbox',
            schedule_mode='interval',
            interval_seconds=300,
            schedule_times=('08:00', '13:00', '19:00'),
            quiet_enabled=False,
            quiet_start='23:00',
            quiet_end='07:00',
            timezone_name='UTC',
        )
        base.update(overrides)
        return SyncPolicy(**base)

    def test_manual_and_interval_with_quiet_windows(self):
        now = datetime(2026, 12, 1, 22, 58, 0, tzinfo=timezone.utc)
        self.assertIsNone(next_run_after(self._policy(schedule_mode='manual'), now))

        # Normal interval without quiet hours
        self.assertEqual(
            next_run_after(self._policy(interval_seconds=300), now),
            datetime(2026, 12, 1, 23, 3, 0, tzinfo=timezone.utc),
        )

        # Cross-midnight quiet window 23:00-07:00 UTC pushes 23:03 -> 07:00 next day
        self.assertEqual(
            next_run_after(self._policy(interval_seconds=300, quiet_enabled=True), now),
            datetime(2026, 12, 2, 7, 0, 0, tzinfo=timezone.utc),
        )

        # Same-day quiet window 12:00-14:00 in Europe/Berlin (UTC+1 in Dec)
        noon_utc = datetime(2026, 12, 1, 11, 10, 0, tzinfo=timezone.utc)  # 12:10 Berlin
        res = next_run_after(
            self._policy(interval_seconds=300, quiet_enabled=True, quiet_start='12:00', quiet_end='14:00', timezone_name='Europe/Berlin'),
            noon_utc,
        )
        self.assertEqual(res, datetime(2026, 12, 1, 13, 0, 0, tzinfo=timezone.utc))  # 14:00 Berlin

        # Degenerate start == end never blocks
        self.assertFalse(in_quiet_window(now, '07:00', '07:00'))

    def test_scheduled_mode_respects_timezone_and_quiet_hours(self):
        # 2026-12-01 06:30 UTC == 14:30 Asia/Shanghai (UTC+8)
        now = datetime(2026, 12, 1, 6, 30, 0, tzinfo=timezone.utc)
        policy = self._policy(
            schedule_mode='scheduled',
            schedule_times=('08:00', '15:00', '23:30'),
            quiet_enabled=True,
            quiet_start='23:00',
            quiet_end='07:00',
            timezone_name='Asia/Shanghai',
        )
        # 15:00 Shanghai == 07:00 UTC
        self.assertEqual(next_run_after(policy, now), datetime(2026, 12, 1, 7, 0, 0, tzinfo=timezone.utc))

        # At 16:00 Shanghai (08:00 UTC), 23:30 is inside quiet window, so rolls to next day 08:00 Shanghai (00:00 UTC)
        later = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(next_run_after(policy, later), datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc))


class SyncConfigApiTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.WebAuthTests.asyncSetUp
    asyncTearDown = fixtures.WebAuthTests.asyncTearDown
    client = fixtures.WebAuthTests.client
    register = fixtures.WebAuthTests.register
    workspace = fixtures.WebAuthTests.workspace

    valid_payload = {
        'lookback_months': 3,
        'sync_scope': 'all',
        'schedule_mode': 'scheduled',
        'interval_seconds': 300,
        'schedule_times': ['18:00', '08:00'],
        'quiet_enabled': True,
        'quiet_start': '23:00',
        'quiet_end': '07:00',
        'timezone_name': 'Asia/Shanghai',
        'align_retention': True,
        'reset_cursors': True,
        'trigger_sync': False,
    }

    async def test_isolation_persistence_retention_alignment_cursor_reset_and_reset(self):
        await self.register(self.one, 'alice')
        await self.register(self.two, 'bobby')
        alice_ws = await self.workspace('alice')
        async with session_factory(alice_ws.engine).begin() as s:
            s.add(Account(id='acc', provider='microsoft', external_id='alice@test'))
            s.add(Folder(id='fld', account_id='acc', provider_id='inbox'))
            s.add(SyncCursor(id='cur', account_id='acc', folder_id='fld', delta_link='d1', next_link='n1'))

        r = await self.one.put('/api/v1/settings/sync', json=self.valid_payload)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data['saved'])
        self.assertTrue(data['expanded'])
        self.assertTrue(data['retention_aligned'])
        self.assertEqual(data['cursors_reset'], 1)
        self.assertEqual(data['schedule_times'], ['08:00', '18:00'])
        self.assertEqual(data['body_retention_months'], 3)

        # Verify cursors cleared and audit events recorded
        async with session_factory(alice_ws.engine)() as s:
            cur = await s.get(SyncCursor, 'cur')
            self.assertIsNone(cur.delta_link)
            self.assertIsNone(cur.next_link)
            ret = await s.get(RetentionSettings, 1)
            self.assertEqual(ret.body_retention_months, 3)
            actions = (await s.execute(select(AuditEvent.action))).scalars().all()
        for expected in ('sync_settings_updated', 'retention_updated', 'sync_cursors_reset'):
            self.assertIn(expected, actions)

        # Bobby stays completely isolated at defaults
        bobby_sync = (await self.two.get('/api/v1/settings/sync')).json()
        self.assertEqual(bobby_sync['source'], 'server')
        self.assertEqual(bobby_sync['lookback_months'], 1)
        self.assertEqual(bobby_sync['body_retention_months'], 1)

        # Reopen workspaces to verify persistence
        await self.app.state.workspaces.close()
        self.app.state.workspaces = WorkspaceManager(self.app)
        saved = (await self.one.get('/api/v1/settings/sync')).json()
        self.assertEqual(saved['source'], 'personal')
        self.assertEqual(saved['lookback_months'], 3)
        self.assertEqual(saved['sync_scope'], 'all')
        self.assertEqual(saved['timezone_name'], 'Asia/Shanghai')

        summary = (await self.one.get('/api/v1/settings')).json()
        self.assertEqual(summary['lookback_months'], 3)
        self.assertEqual(summary['sync_scope'], 'all')
        self.assertEqual(summary['timezone_name'], 'Asia/Shanghai')

        # Reset back to server defaults
        reset_res = await self.one.delete('/api/v1/settings/sync')
        self.assertEqual(reset_res.status_code, 200, reset_res.text)
        self.assertEqual(reset_res.json()['source'], 'server')
        self.assertEqual(reset_res.json()['lookback_months'], 1)

    async def test_validation_csrf_and_auth(self):
        await self.register(self.one, 'alice')
        bad_cases = [
            {**self.valid_payload, 'lookback_months': 0},
            {**self.valid_payload, 'interval_seconds': 10},
            {**self.valid_payload, 'sync_scope': 'invalid'},
            {**self.valid_payload, 'schedule_mode': 'cron'},
            {**self.valid_payload, 'schedule_times': ['25:00']},
            {**self.valid_payload, 'quiet_start': '99:00'},
            {**self.valid_payload, 'timezone_name': 'Mars/Olympus'},
        ]
        for payload in bad_cases:
            res = await self.one.put('/api/v1/settings/sync', json=payload)
            self.assertIn(res.status_code, (400, 422), res.text)

        self.one.headers.pop('X-CSRF-Token')
        self.assertEqual((await self.one.put('/api/v1/settings/sync', json=self.valid_payload)).status_code, 403)
        self.one.cookies.clear()
        for method in ('GET', 'PUT', 'DELETE'):
            res = await self.one.request(method, '/api/v1/settings/sync', json=self.valid_payload if method == 'PUT' else None)
            self.assertEqual(res.status_code, 401)


class SyncControlHotWakeupTests(unittest.IsolatedAsyncioTestCase):
    async def test_set_policy_wakes_scheduler_immediately(self):
        runs = 0
        ran_event = asyncio.Event()

        class Worker:
            async def run_once(self, control):
                nonlocal runs
                runs += 1
                ran_event.set()
                return {'state': 'completed'}

        current = SyncPolicy(
            source='personal',
            lookback_months=1,
            sync_scope='inbox',
            schedule_mode='interval',
            interval_seconds=600,
            schedule_times=('08:00',),
            quiet_enabled=False,
            quiet_start='23:00',
            quiet_end='07:00',
            timezone_name='UTC',
        )

        async def loader():
            return current

        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DATA_DIR': folder}), patch(
            'app.services.sync_control.build_sync', return_value=(Worker(), Path(folder) / 'cache')
        ):
            control = SyncControl(object())
            task = asyncio.create_task(control.schedule(600, policy_loader=loader))
            try:
                # Let scheduler sleep on the 600s interval
                for _ in range(20):
                    if control.next_scheduled_at is not None:
                        break
                    await asyncio.sleep(0.02)
                self.assertIsNotNone(control.next_scheduled_at)
                first_next = control.next_scheduled_at

                # Hot-switch to manual -> next_scheduled_at clears quickly without waiting 600s
                current = SyncPolicy(**{**current.__dict__, 'schedule_mode': 'manual'})
                control.set_policy(current)
                for _ in range(20):
                    if control.next_scheduled_at is None:
                        break
                    await asyncio.sleep(0.02)
                self.assertIsNone(control.next_scheduled_at)
                self.assertNotEqual(first_next, control.next_scheduled_at)
                self.assertEqual(runs, 0)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
