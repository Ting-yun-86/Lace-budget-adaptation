"""Fail-closed capability preflight; not a full sandbox certification."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
IMAGE='python@sha256:899ff50f6b1ef40ab90e5e2007005f73a36ffc4d40bfcfc47f650a211447dc5c'
probe='import pathlib,json; print(json.dumps({p:pathlib.Path(p).read_text().strip() if pathlib.Path(p).exists() else None for p in ["/sys/fs/cgroup/memory.max","/sys/fs/cgroup/pids.max","/sys/fs/cgroup/cpu.max"]})); a=bytearray(128*1024*1024); print("allocated_128MiB_despite_64MiB_limit")'
cmd=['docker','--host=unix:///var/run/docker.sock','run','--rm','--network','none','--read-only','--user','65534:65534','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','16','--memory','64m','--cpus','1',IMAGE,'python','-c',probe]
r=subprocess.run(cmd,capture_output=True,text=True,timeout=120)
report=dict(status='blocked',source_sha=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
    command=cmd,exit_code=r.returncode,stdout=r.stdout,stderr=r.stderr,image=IMAGE,
    missing='Per-container enforced memory/CPU/process cgroups; rootless daemon reports no cgroup driver',
    certification='No untrusted policy was run. Full lifecycle deny tests and OS SDK transport are not certified.',
    gate3_authorized=False)
(ROOT/'registry/m3/gate2_linux.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report)); sys.exit(2)
