#!/usr/bin/env python3
"""Create an allow-listed source delivery bundle; excludes private runtime data."""
import argparse,hashlib,io,json,re,tarfile
from pathlib import Path

def package(output_dir,version):
 if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?',version):raise RuntimeError('Use a versioned release name')
 root=Path(__file__).resolve().parents[1];output=Path(output_dir).resolve();output.mkdir(parents=True,exist_ok=True)
 target=output/('email-agent-'+version+'.tar.gz')
 if target.exists():raise RuntimeError('Refusing to overwrite an existing delivery bundle')
 names=['Dockerfile','docker-compose.yml','.dockerignore','.env.example','alembic.ini','requirements.txt','requirements.lock','README.md']
 files=[root/name for name in names]
 for directory in ('app','migrations','scripts','deploy','tests'):
  for path in (root/directory).rglob('*'):
   if path.is_symlink():raise RuntimeError('Refusing symlinks in delivery sources')
   relative=path.relative_to(root)
   allowed=path.suffix in ('.py','.html','.css','.js','.svg','.md','.sh','.mako') or relative==Path('deploy/logging.json')
   if path.is_file() and allowed and '__pycache__' not in path.parts and not any(part.startswith('.') for part in relative.parts):files.append(path)
 manifest={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
 payload=json.dumps({'version':version,'files':manifest},indent=2).encode()
 with tarfile.open(target,'x:gz') as archive:
  for path in sorted(files):archive.add(path,arcname='email-agent/'+str(path.relative_to(root)),recursive=False)
  info=tarfile.TarInfo('email-agent/SOURCE_MANIFEST.json');info.size=len(payload);info.mode=0o644
  archive.addfile(info,io.BytesIO(payload))
 checksum=hashlib.sha256(target.read_bytes()).hexdigest()
 target.with_suffix(target.suffix+'.sha256').write_text(checksum+'  '+target.name+'\n')
 print('Versioned source bundle and SHA256 created; runtime data and credentials excluded.')
 return target

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output-dir',required=True);p.add_argument('--version',default='1.0.0');args=p.parse_args()
 try:package(args.output_dir,args.version);return 0
 except RuntimeError as error:print(str(error));return 1
 except Exception:print('Packaging failed; check source and output permissions.');return 1
if __name__=='__main__':raise SystemExit(main())
