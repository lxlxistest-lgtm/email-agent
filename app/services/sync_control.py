"""Single-process coordinator shared by the scheduler and authenticated manual controls."""
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.adapters.graph.client import GraphError
from app.services.sync_config import next_run_after
from app.services.sync_setup import build_sync, sync_lock


class StopSync(Exception):
    """Stop between committed pages."""


class SyncControl:
    def __init__(self, engine, builder=None, data_dir=None):
        self.engine = engine
        self.builder = builder
        self.task = None
        self.current = None
        self.health_state = 'starting'
        self.retry_after = 0
        self.started = 0
        self.wakeup = asyncio.Event()
        self.next_scheduled_at = None
        self.current_policy = None
        directory = data_dir if data_dir is not None else os.getenv('DATA_DIR')
        self.path = Path(directory) / 'sync-history.json' if directory else None
        self.history = json.loads(self.path.read_text()) if self.path and self.path.exists() else []
        if self.history and self.history[0]['state'] in ('running', 'stopping'):
            self.history[0]['state'] = 'interrupted'
            self.save()

    def set_policy(self, policy):
        self.current_policy = policy
        self.wakeup.set()

    def save(self):
        if self.path:
            temp = self.path.with_suffix('.tmp')
            with temp.open('w', encoding='utf-8') as stream:
                json.dump(self.history, stream)
            temp.replace(self.path)

    def status(self):
        row = dict(self.current or (self.history[0] if self.history else {'state': 'idle'}))
        if self.task:
            row['elapsed_seconds'] = int(time.monotonic() - self.started)
        return dict(row, concurrency_protected=True, next_scheduled_at=self.next_scheduled_at)

    def checkpoint(self):
        if self.current['state'] == 'stopping':
            raise StopSync()

    def progress(self, count):
        self.current['processed'] += count
        self.current['pages'] += 1

    def start(self, source):
        if self.task:
            raise BlockingIOError()
        if self.engine is None:
            raise RuntimeError('database not configured')
        if self.builder is not None:
            worker, path = self.builder(self.engine)
        elif self.current_policy is not None:
            worker, path = build_sync(self.engine, policy=self.current_policy)
        else:
            worker, path = build_sync(self.engine)
        guard = sync_lock(path)
        guard.__enter__()
        try:
            self.current = dict(id=str(uuid4()), source=source, state='running', processed=0,
                                total=None, pages=0, elapsed_seconds=0,
                                started_at=datetime.now(timezone.utc).isoformat())
            self.started = time.monotonic()
            self.history.insert(0, self.current)
            del self.history[100:]
            self.save()
            self.task = asyncio.create_task(self.run(worker, guard))
        except BaseException:
            guard.__exit__(None, None, None)
            raise
        return self.status()

    def cancel(self):
        if self.task:
            self.current['state'] = 'stopping'
        return self.status()

    async def run(self, worker, guard):
        self.retry_after = 0
        try:
            self.checkpoint()
            while (await worker.run_once(control=self))['state'] == 'reset_required':
                self.checkpoint()
            self.current['state'] = 'completed'
            self.health_state = 'ok'
        except StopSync:
            self.current['state'] = 'cancelled'
        except Exception as exc:
            self.current['state'] = 'failed'
            self.health_state = 'offline'
            if isinstance(exc, GraphError):
                self.retry_after = exc.retry_after or 0
        finally:
            self.current['elapsed_seconds'] = int(time.monotonic() - self.started)
            self.current['ended_at'] = datetime.now(timezone.utc).isoformat()
            guard.__exit__(None, None, None)
            self.task = None
            self.save()

    async def schedule(self, interval, policy_loader=None):
        failures = 0
        while True:
            self.wakeup.clear()
            policy = None
            if policy_loader is not None:
                try:
                    policy = await policy_loader()
                    self.current_policy = policy
                except Exception:
                    policy = self.current_policy
            if policy is None:
                self.next_scheduled_at = None
                try:
                    if not self.task:
                        self.start('scheduled')
                    await asyncio.shield(self.task)
                    failures = failures + 1 if self.current['state'] == 'failed' else 0
                except Exception:
                    failures += 1
                    self.health_state = 'offline'
                delay = max(interval, min(900, interval * 2**min(failures, 5)), self.retry_after)
                try:
                    await asyncio.wait_for(self.wakeup.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
                continue

            next_at = next_run_after(policy, datetime.now(timezone.utc), failures, self.retry_after)
            if next_at is None:
                self.next_scheduled_at = None
                try:
                    if policy.schedule_mode == 'scheduled':
                        await asyncio.wait_for(self.wakeup.wait(), timeout=300)
                    else:
                        await self.wakeup.wait()
                except asyncio.TimeoutError:
                    pass
                continue

            now_utc = datetime.now(timezone.utc)
            delay = (next_at - now_utc).total_seconds()
            if delay > 0:
                self.next_scheduled_at = next_at.isoformat()
                try:
                    await asyncio.wait_for(self.wakeup.wait(), timeout=delay)
                    continue
                except asyncio.TimeoutError:
                    pass

            self.next_scheduled_at = None
            try:
                if not self.task:
                    self.start('scheduled')
                await asyncio.shield(self.task)
                failures = failures + 1 if self.current['state'] == 'failed' else 0
            except Exception:
                failures += 1
                self.health_state = 'offline'
