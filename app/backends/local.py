"""Single-process backends; not suitable for multi-instance deployment."""
import asyncio
from contextlib import asynccontextmanager
from time import monotonic


class MemoryCache:
    def __init__(self): self._entries = {}
    async def get(self, key):
        entry = self._entries.get(key)
        if not entry: return None
        if entry[0] <= monotonic():
            self._entries.pop(key, None)
            return None
        return entry[1]
    async def set(self, key, value, ttl_seconds):
        if ttl_seconds <= 0: raise ValueError('TTL must be positive')
        self._entries[key] = (monotonic() + ttl_seconds, value)


class LocalLock:
    def __init__(self): self._locks = {}
    def lock(self, name): return self._locks.setdefault(name, asyncio.Lock())


class LocalEventBus:
    def __init__(self): self._subscribers = set()
    @asynccontextmanager
    async def subscribe(self):
        queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        try: yield queue
        finally: self._subscribers.discard(queue)
    async def publish(self, event):
        for queue in tuple(self._subscribers):
            try: queue.put_nowait(dict(event))
            except asyncio.QueueFull: pass
