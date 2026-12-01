#!/usr/bin/env python3
"""Read-only host checks. Run on the Docker host, not inside the development container."""
import argparse,json,os,subprocess
from pathlib import Path

def command(*args):return subprocess.run(args,check=True,capture_output=True,text=True,timeout=30).stdout

def check(ssd_root,data_dir):
 ssd=Path(ssd_root).resolve(strict=True);data=Path(data_dir).resolve(strict=True);project=Path(__file__).resolve().parents[1]
 for path in (project,data):
  if not path.is_relative_to(ssd):raise RuntimeError('Project and data must be inside the selected SSD mount')
 mount=json.loads(command('findmnt','-J','-T',str(ssd),'-o','TARGET,SOURCE,FSTYPE'))['filesystems'][0]
 if Path(mount['target']).resolve()!=ssd:raise RuntimeError('SSD root must be an actual mountpoint, not a directory on the OS disk')
 if mount['fstype'] in ('tmpfs','ramfs','overlay','squashfs'):raise RuntimeError('Selected mount is not persistent host storage')
 command('docker','compose','version');command('docker','buildx','version')
 info=json.loads(command('docker','info','--format','{{json .}}'))
 if info['OSType']!='linux':raise RuntimeError('A Linux Docker daemon is required')
 docker_root=Path(info['DockerRootDir']).resolve(strict=True)
 if not docker_root.is_relative_to(ssd):raise RuntimeError('Docker data root is outside the SSD mount; migrate it separately before building')
 # Check the backing mount rather than only a path prefix.
 data_mount=json.loads(command('findmnt','-J','-T',str(data),'-o','TARGET,SOURCE,FSTYPE'))['filesystems'][0]
 if data_mount['source']!=mount['source']:raise RuntimeError('Data path is backed by a different mount; verify SSD placement')
 if (data.stat().st_mode&0o077):raise RuntimeError('Data directory must have mode 0700')
 print('Host checks passed: Linux Docker/Compose/Buildx; project, data and Docker root on selected persistent mount.')
 print('Verify the printed device is physically the intended SSD:',mount['source'])
 print('Also verify containerd image-store path and the selected Buildx builder/cache reside on SSD before building.')

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--ssd-root',required=True);p.add_argument('--data-dir',required=True);args=p.parse_args()
 try:check(args.ssd_root,args.data_dir);return 0
 except RuntimeError as error:print(str(error));return 1
 except Exception:print('Host check failed; run on the host with access to Docker, Compose, Buildx and findmnt.');return 1
if __name__=='__main__':raise SystemExit(main())
