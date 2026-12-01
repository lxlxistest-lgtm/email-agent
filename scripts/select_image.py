#!/usr/bin/env python3
"""Persist the chosen image, preserving and backing up the existing private env."""
import argparse,os,re,uuid
from pathlib import Path

def select_image(path,image):
 if not re.fullmatch(r'[a-zA-Z0-9_./:@-]+',image):raise RuntimeError('Invalid image name')
 path=Path(path).resolve(strict=True);original=path.read_text()
 backup=path.with_name(path.name+'.before-login-'+uuid.uuid4().hex[:8])
 fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'w') as f:f.write(original)
 lines=original.splitlines();found=False
 for i,line in enumerate(lines):
  if line.startswith('EMAIL_AGENT_IMAGE='):lines[i]='EMAIL_AGENT_IMAGE='+image;found=True
 if not found:lines.append('EMAIL_AGENT_IMAGE='+image)
 temp=path.with_name(path.name+'.new-'+uuid.uuid4().hex[:8])
 try:
  fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as f:f.write('\n'.join(lines)+'\n');f.flush();os.fsync(f.fileno())
  os.replace(temp,path)
 finally:temp.unlink(missing_ok=True)
 print('Image selection saved; original env backed up privately. Secrets were not printed.')
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--env',required=True);p.add_argument('--image',required=True);args=p.parse_args()
 try:select_image(args.env,args.image)
 except Exception:print('Image selection failed; check env path and permissions.');raise SystemExit(1)
