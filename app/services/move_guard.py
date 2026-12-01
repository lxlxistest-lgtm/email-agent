"""Single-host SQLite move/recovery exclusion; OS releases locks after a crash."""
import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def move_guard(sessions):
 url=sessions.kw['bind'].url
 if url.get_backend_name()!='sqlite' or not url.database or url.database==':memory:':
  raise RuntimeError('Move exclusion requires a file-backed SQLite database')
 path=Path(url.database).resolve().with_suffix('.moves.lock')
 fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
 try:
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise RuntimeError('move_or_recovery_active') from None
  yield
 finally:os.close(fd)
