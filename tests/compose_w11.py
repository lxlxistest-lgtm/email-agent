"""Optional Compose validation with a generated synthetic env; no daemon required."""
from pathlib import Path
import json,os,shutil,subprocess,sys,tempfile
root=Path(__file__).resolve().parents[1]
cli=[os.environ['COMPOSE_BIN']] if os.environ.get('COMPOSE_BIN') else ['docker','compose']
(root/'.runtime/test-tmp').mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory(dir=root/'.runtime/test-tmp') as tmp:
 project=Path(tmp);(project/'scripts').mkdir()
 for name in ('.env.example','docker-compose.yml'):shutil.copyfile(root/name,project/name)
 shutil.copyfile(root/'scripts/prepare_deploy.py',project/'scripts/prepare_deploy.py')
 data=project/'data'
 command=[sys.executable,str(project/'scripts/prepare_deploy.py'),'--data-dir',str(data)]
 r=subprocess.run(command,capture_output=True,text=True);assert r.returncode==0,r.stdout
 assert (project/'.env').stat().st_mode&0o777==0o600
 r=subprocess.run(command,capture_output=True,text=True);assert r.returncode!=0
 r=subprocess.run([*cli,'-f',str(project/'docker-compose.yml'),'config','--format','json'],cwd=project,capture_output=True,text=True);assert r.returncode==0,r.stderr
 config=json.loads(r.stdout);assert list(config['services'])==['email-agent']
 service=config['services']['email-agent'];assert service['read_only'];assert service['environment']['DRY_RUN']=='true';assert service['environment']['AUTO_MOVE_ENABLED']=='false';assert service['environment']['MAIL_SYNC_ENABLED']=='false'
 assert service['volumes'][0]['source']==str(data)
 print('Compose config and preparation verified with generated isolated .env; no secrets printed.')
