"""Back up the legacy/registry DB and every isolated mailbox DB, without contents in logs."""
import os
from pathlib import Path
from uuid import UUID
from sqlalchemy.engine import make_url
from app.ops.backup import backup_sqlite

def main():
 try:
  root=Path(os.environ['DATA_DIR']).resolve(strict=True)
  registry=make_url(os.environ['DATABASE_URL'])
  if registry.drivername!='sqlite+aiosqlite':raise RuntimeError('adapter_unavailable')
  backup_sqlite(registry.database,os.environ['BACKUP_DIR']);count=1
  users=root/'users'
  if users.exists():
   for directory in users.iterdir():
    if not directory.is_dir() or directory.is_symlink():continue
    try:UUID(directory.name)
    except ValueError:continue
    db=directory/'email-agent.db'
    if db.exists() and not db.is_symlink():
     backup_sqlite(db,directory/'backups');count+=1
  print('Consistent individual database backups completed:',count)
  return 0
 except Exception:
  print('Backup incomplete; previously completed backups retained. No sensitive details printed.');return 1
if __name__=='__main__':raise SystemExit(main())
