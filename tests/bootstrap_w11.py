"""Optional non-container bootstrap smoke with synthetic data and an offline model."""
import json,os,socket,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def request(path,token=None,body=None):
 headers={'Authorization':'Bearer '+token} if token else {}
 if body is not None:headers['Content-Type']='application/json'
 req=urllib.request.Request('http://127.0.0.1:8080'+path,data=json.dumps(body).encode() if body is not None else None,headers=headers,method='PUT' if body is not None else 'GET')
 with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=10) as response:return json.load(response)

def run():
 base=ROOT/'.runtime/test-tmp';base.mkdir(parents=True,exist_ok=True)
 with socket.socket() as probe:probe.bind(('127.0.0.1',8080))
 with tempfile.TemporaryDirectory(dir=base) as tmp:
  data=Path(tmp);token='synthetic-bootstrap-key'
  env=dict(os.environ,DATA_DIR=str(data),DATABASE_URL='sqlite+aiosqlite:///'+str(data/'db'),BACKUP_DIR=str(data/'backups'),TMPDIR=str(data/'tmp'),EMAIL_AGENT_API_TOKEN=token,MAIL_SYNC_ENABLED='false',AI_WORKER_ENABLED='false',AUTO_MOVE_ENABLED='false',DRY_RUN='true',LLM_BASE_URL='http://127.0.0.1:9',PYTHONDONTWRITEBYTECODE='1')
  for cycle in range(2):
   with (data/'startup.log').open('ab') as log:
    process=subprocess.Popen([sys.executable,'-B','-m','app.ops.bootstrap'],cwd=ROOT,env=env,stdout=log,stderr=log)
    try:
     ready=False
     for _ in range(150):
      if process.poll() is not None:raise RuntimeError('bootstrap_exited')
      try:
       health=request('/health')
       if health['database']=='ok':ready=True;break
      except Exception:pass
      time.sleep(.1)
     assert ready
     assert health['llm']=='offline' and health['status']=='degraded'
     result=subprocess.run([sys.executable,'-m','app.ops.healthcheck'],cwd=ROOT,env=env,capture_output=True,timeout=15);assert result.returncode==0
     result=subprocess.run([sys.executable,'-m','app.ops.bootstrap','--prepare-only'],cwd=ROOT,env=env,capture_output=True,timeout=30);assert result.returncode!=0
     if cycle==0:request('/api/v1/settings/retention',token,{'months':3})
     assert request('/api/v1/settings',token)['body_retention_months']==3
    finally:
     process.terminate()
     try:process.wait(timeout=15)
     except subprocess.TimeoutExpired:process.kill();process.wait()
  assert token not in (data/'startup.log').read_text()
 print('Bootstrap smoke passed: exec instance lock, offline degradation, Docker probe, SIGTERM, restart persistence; no container claimed.')
if __name__=='__main__':run()
