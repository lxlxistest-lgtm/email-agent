import io,json,os,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from app.ops.bootstrap import instance_guard,migrate
from app.ops.healthcheck import main as probe
ROOT=Path(__file__).resolve().parents[1]
class DeploymentTests(unittest.TestCase):
 def setUp(self):
  base=ROOT/'.runtime/test-tmp';base.mkdir(parents=True,exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=base);self.data=Path(self.tmp.name);self.db=self.data/'email-agent.db'
  self.env=dict(os.environ,DATABASE_URL='sqlite+aiosqlite:///'+str(self.db),DATA_DIR=str(self.data),TMPDIR=str(self.data/'tmp'),BACKUP_DIR=str(self.data/'backups'),EMAIL_AGENT_API_TOKEN='synthetic-private-token',MAIL_SYNC_ENABLED='false',AI_WORKER_ENABLED='false',AUTO_MOVE_ENABLED='false',DRY_RUN='true',LLM_BASE_URL='',PYTHONPATH=str(ROOT))
 def tearDown(self):self.tmp.cleanup()
 def prepare(self,**overrides):return subprocess.run([sys.executable,'-B','-m','app.ops.bootstrap','--prepare-only'],cwd=ROOT,env=dict(self.env,**overrides),capture_output=True,text=True,timeout=40)
 def test_fresh_start_restart_and_persistence(self):
  r=self.prepare();self.assertEqual(r.returncode,0,r.stderr)
  with sqlite3.connect(self.db) as s:s.execute("INSERT INTO accounts(id,provider,external_id,created_at) VALUES ('test','test','synthetic','2026-11-25')")
  self.assertEqual(self.prepare().returncode,0)
  with sqlite3.connect(self.db) as s:self.assertEqual(s.execute('SELECT count(*) FROM accounts').fetchone()[0],1)
  self.assertFalse(list((self.data/'backups').glob('*.db')))
 def test_upgrade_has_verified_backup_and_preserves_rows(self):
  r=subprocess.run([sys.executable,'-m','alembic','upgrade','ab86e11a3f10'],cwd=ROOT,env=self.env,capture_output=True,timeout=30);self.assertEqual(r.returncode,0)
  with sqlite3.connect(self.db) as s:s.execute("INSERT INTO accounts(id,provider,external_id,created_at) VALUES ('test','test','synthetic','2026-11-25')")
  r=self.prepare();self.assertEqual(r.returncode,0,r.stderr)
  backups=list((self.data/'backups').glob('*.db'));self.assertEqual(len(backups),1);self.assertEqual(backups[0].stat().st_mode&0o777,0o600)
  with sqlite3.connect(backups[0]) as s:
   self.assertEqual(s.execute('PRAGMA quick_check').fetchone()[0],'ok');self.assertEqual(s.execute('SELECT version_num FROM alembic_version').fetchone()[0],'ab86e11a3f10');self.assertEqual(s.execute('SELECT count(*) FROM accounts').fetchone()[0],1)
  with sqlite3.connect(self.db) as s:
   self.assertEqual(s.execute('SELECT version_num FROM alembic_version').fetchone()[0],'c8e1f02a3456');self.assertEqual(s.execute('SELECT count(*) FROM accounts').fetchone()[0],1)
 def test_backup_failure_never_starts_migration(self):
  with sqlite3.connect(self.db) as s:s.execute('CREATE TABLE alembic_version(version_num text)');s.execute("INSERT INTO alembic_version VALUES ('ab86e11a3f10')")
  with patch.dict(os.environ,self.env),patch('app.ops.bootstrap.backup_sqlite',side_effect=RuntimeError('failed')),patch('app.ops.bootstrap.subprocess.run') as run:
   with self.assertRaises(RuntimeError):migrate(self.db)
   run.assert_not_called()
 def test_second_instance_and_unknown_database_fail_closed(self):
  with instance_guard(self.data):self.assertNotEqual(self.prepare().returncode,0)
  self.assertFalse(self.db.exists())
  with sqlite3.connect(self.db) as s:s.execute('CREATE TABLE unrelated_private_table(value text)');s.execute("INSERT INTO unrelated_private_table VALUES ('private-body')")
  r=self.prepare();self.assertNotEqual(r.returncode,0);self.assertNotIn('private-body',r.stdout+r.stderr)
  with sqlite3.connect(self.db) as s:self.assertEqual(s.execute('SELECT count(*) FROM unrelated_private_table').fetchone()[0],1)
 def test_bad_config_and_readonly_volume_fail_without_secret_output(self):
  for config in ({'DATABASE_URL':'postgresql+asyncpg://synthetic-password@host/db'},{'TMPDIR':str(self.data.parent/'outside')}):
   r=self.prepare(**config);self.assertNotEqual(r.returncode,0);self.assertNotIn('synthetic-password',r.stdout+r.stderr)
  self.data.chmod(0o500)
  try:
   if os.geteuid()!=0:self.assertNotEqual(self.prepare().returncode,0)
  finally:self.data.chmod(0o700)
 def test_external_outage_does_not_fail_docker_probe(self):
  for data,expected in (({'database':'ok','status':'degraded','llm':'offline','graph':'offline'},0),({'database':'offline','status':'error'},1)):
   response=MagicMock();response.__enter__.return_value=io.BytesIO(json.dumps(data).encode());opener=MagicMock();opener.open.return_value=response
   with patch('app.ops.healthcheck.urllib.request.build_opener',return_value=opener):self.assertEqual(probe(),expected)
class HealthReportingTests(unittest.IsolatedAsyncioTestCase):
 async def test_worker_state_and_offline_model_report_degraded(self):
  from app.main import app,health
  from app.config import Settings
  previous={k:getattr(app.state,k,None) for k in ('engine','llm','sync_worker','sync_task','settings')}
  class Worker:health_state='offline'
  class LLM:
   async def health(self,model):return 'offline'
  app.state.engine=object();app.state.llm=LLM();app.state.sync_worker=Worker();app.state.sync_task=None;app.state.settings=Settings()
  try:
   with patch('app.main.database_health',return_value='ok'),patch('app.main.last_sync_time',return_value=None):
    state=await health();self.assertEqual((state['status'],state['graph'],state['llm']),('degraded','offline','offline'))
   with patch('app.main.database_health',return_value='offline_or_uninitialized'):self.assertEqual((await health())['status'],'error')
  finally:
   for key,value in previous.items():setattr(app.state,key,value)
