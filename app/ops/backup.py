"""Consistent SQLite online backup. Never copies a live database with file copy."""
import os,sqlite3,time,uuid
from datetime import datetime,timezone
from pathlib import Path

def backup_sqlite(database,backup_dir):
 source=Path(database).resolve(strict=True)
 directory=Path(backup_dir).resolve();directory.mkdir(mode=0o700,parents=True,exist_ok=True)
 target=directory/('email-agent-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]+'.db')
 fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
 try:
  with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=5) as src,sqlite3.connect(target) as dst:
   # Fail instead of waiting forever on an externally locked database.
   deadline=time.monotonic()+30
   def progress(*_):
    if time.monotonic()>deadline:raise RuntimeError('backup_timeout')
   src.backup(dst,pages=256,progress=progress,sleep=.05)
   if dst.execute('PRAGMA quick_check').fetchone()!=('ok',):raise RuntimeError('backup_integrity_failed')
  return target
 except BaseException:
  target.unlink(missing_ok=True);raise

def main():
 from sqlalchemy.engine import make_url
 try:
  url=make_url(os.environ['DATABASE_URL'])
  if url.drivername!='sqlite+aiosqlite':raise RuntimeError('backup_adapter_unavailable')
  backup_sqlite(url.database,os.environ['BACKUP_DIR'])
  print('Database backup completed; protect and manage backup retention separately.')
  return 0
 except Exception:
  print('Database backup failed; no credentials or database contents are printed.')
  return 1
if __name__=='__main__':raise SystemExit(main())
