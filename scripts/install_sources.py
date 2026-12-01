#!/usr/bin/env python3
"""Install reviewed source files while preserving private deployment env and data."""
import argparse,shutil,uuid
from pathlib import Path

FILES=('Dockerfile','docker-compose.yml','.dockerignore','.env.example','alembic.ini','requirements.txt','requirements.lock','requirements-dev.txt','README.md')
DIRS=('app','migrations','scripts','deploy','tests')

def install(source,target):
 source=Path(source).resolve(strict=True);target=Path(target).resolve(strict=True)
 if source==target:raise RuntimeError('Source and production directories must differ')
 if not (target/'.env').is_file():raise RuntimeError('Existing production env is required')
 if any((source/name).is_symlink() for name in FILES):raise RuntimeError('Refusing source file symlinks')
 backup=target/'.source-backups'/uuid.uuid4().hex
 backup.mkdir(mode=0o700,parents=True)
 for name in (*FILES,*DIRS):
  current=target/name
  if current.is_symlink():raise RuntimeError('Refusing deployment symlinks')
  if current.is_dir():
   shutil.copytree(current,backup/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
  elif current.is_file():shutil.copy2(current,backup/name)
 # Source subtree symlinks are never copied into the production build context.
 for name in DIRS:
  directory=source/name
  if not directory.exists():continue
  if directory.is_symlink() or any(path.is_symlink() for path in directory.rglob('*')):raise RuntimeError('Refusing source symlinks')
 for name in FILES:
  if (source/name).is_file():shutil.copy2(source/name,target/name)
 for name in DIRS:
  if (source/name).is_dir():shutil.copytree(source/name,target/name,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
 print('Source files installed; previous source snapshot preserved. Private env and data unchanged.')

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',required=True);p.add_argument('--target',required=True);args=p.parse_args()
 try:install(args.source,args.target)
 except Exception:print('Source installation failed; previous source backup retained. Do not continue deployment.');raise SystemExit(1)
