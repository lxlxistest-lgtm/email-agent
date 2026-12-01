#!/usr/bin/env python3
"""Create a fresh deployment env without printing secrets or overwriting files."""
import argparse,base64,os,secrets,stat
from pathlib import Path

def prepare(data_dir,uid,gid):
 root=Path(__file__).resolve().parents[1];env_path=root/'.env'
 if env_path.exists():raise RuntimeError('.env already exists; refusing to overwrite')
 if uid<=0 or gid<=0:raise RuntimeError('Use a non-root UID and GID')
 if any(char in str(data_dir) for char in ('\r','\n','\x00')):raise RuntimeError('Data directory contains unsupported characters')
 data=Path(data_dir).resolve()
 data.mkdir(parents=True,mode=0o700,exist_ok=True)
 info=data.stat()
 if info.st_uid!=uid or info.st_mode&0o077:raise RuntimeError('Data directory must be owned by APP_UID and mode 0700; no automatic chown is performed')
 values={'AGENT_DATA_DIR':"'"+str(data).replace("'","\\'")+"'",'APP_UID':str(uid),'APP_GID':str(gid),
 'EMAIL_AGENT_API_TOKEN':secrets.token_urlsafe(48),'GRAPH_TOKEN_CACHE_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode()}
 content=(root/'.env.example').read_text()
 for key,value in values.items():
  content='\n'.join(key+'='+value if line.startswith(key+'=') else line for line in content.split('\n'))
 fd=os.open(env_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'w') as stream:stream.write(content)
 print('Deployment .env created (0600); data directory verified. Secrets were not printed.')

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',required=True);p.add_argument('--uid',type=int,default=os.getuid());p.add_argument('--gid',type=int,default=os.getgid());args=p.parse_args()
 try:prepare(args.data_dir,args.uid,args.gid);return 0
 except Exception as error:
  # Only our own fixed diagnostics; never dump OS exceptions containing private paths.
  print(str(error) if isinstance(error,RuntimeError) else 'Preparation failed; check paths and permissions.');return 1
if __name__=='__main__':raise SystemExit(main())
