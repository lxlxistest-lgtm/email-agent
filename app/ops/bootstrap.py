"""Non-root startup: exclusive instance, pre-migration backup, migration, exec server."""
import fcntl,os,sqlite3,stat,subprocess,sys,tempfile
from contextlib import contextmanager
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from app.config import Settings
from app.ops.backup import backup_sqlite

ROOT=Path(__file__).resolve().parents[2]

@contextmanager
def instance_guard(directory):
 fd=os.open(Path(directory)/'.instance.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
 try:
  info=os.fstat(fd)
  if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:raise RuntimeError('unsafe_instance_lock')
  fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  yield fd
 finally:os.close(fd)

def validate_paths():
 cfg=Settings.from_env()
 url=make_url(cfg.database_url or '')
 if url.drivername!='sqlite+aiosqlite':raise RuntimeError('deployment_backup_adapter_requires_sqlite')
 if not url.database or not Path(url.database).is_absolute():raise RuntimeError('absolute_database_path_required')
 directory=Path(os.environ['DATA_DIR']).resolve(strict=True)
 database=Path(url.database).resolve()
 if not database.is_relative_to(directory):raise RuntimeError('database_outside_data_volume')
 paths=[database.parent]
 for key in ('TMPDIR','BACKUP_DIR'):
  path=Path(os.environ[key])
  if not path.is_absolute() or not path.resolve().is_relative_to(directory):raise RuntimeError('path_outside_data_volume')
  paths.append(path)
 if cfg.mail_sync_enabled:
  from app.adapters.graph.auth import TokenStore
  store=TokenStore(os.environ.get('GRAPH_TOKEN_CACHE_PATH',''),os.environ.get('GRAPH_TOKEN_CACHE_KEY',''))
  if not os.environ.get('GRAPH_CLIENT_ID') or not store.path.resolve().is_relative_to(directory):raise RuntimeError('graph_configuration_required')
 for path in paths:
  path.mkdir(mode=0o700,parents=True,exist_ok=True)
  with tempfile.TemporaryFile(dir=path) as probe:probe.write(b'permission-check');probe.flush()
 return directory,database

def migrate(database,backup_dir=None):
 heads=set(ScriptDirectory.from_config(Config(str(ROOT/'alembic.ini'))).get_heads())
 if database.exists() and database.stat().st_size:
  with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=5) as src:
   tables={row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
   if tables and 'alembic_version' not in tables:raise RuntimeError('unmanaged_database_refused')
   revisions={row[0] for row in src.execute('SELECT version_num FROM alembic_version')} if 'alembic_version' in tables else set()
  if tables and revisions!=heads:
   backup_sqlite(database,backup_dir or os.environ['BACKUP_DIR']);print('Pre-migration database backup verified.',flush=True)
 # Capture migration failures: SQL/URLs must never reach container logs.
 result=subprocess.run([sys.executable,'-B','-m','alembic','upgrade','head'],cwd=ROOT,capture_output=True,timeout=120,env=dict(os.environ,DATABASE_URL='sqlite+aiosqlite:///'+str(database)))
 if result.returncode:raise RuntimeError('database_migration_failed')
 print('Database schema ready.',flush=True)

def main():
 try:
  os.umask(0o077)
  directory,database=validate_paths()
  with instance_guard(directory) as fd:
   migrate(database)
   if sys.argv[1:]==['--prepare-only']:return 0
   if sys.argv[1:]:raise RuntimeError('unsupported_startup_arguments')
   os.set_inheritable(fd,True)
   os.execv(sys.executable,[sys.executable,'-m','uvicorn','app.main:app','--host','0.0.0.0','--port','8080','--workers','1','--no-access-log','--log-config',str(ROOT/'deploy/logging.json')])
 except Exception:
  print('Startup failed: check data permissions, configuration, instance lock and migration backup. No sensitive details logged.',file=sys.stderr,flush=True)
  return 1
if __name__=='__main__':raise SystemExit(main())
