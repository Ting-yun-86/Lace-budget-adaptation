"""Bounded OS resource probes; does not certify the complete Gate 2 contract."""
import json,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.m3_isolated import DOCKER,IMAGE
base=DOCKER+['run','--rm','--runtime','runsc','--network','none','--read-only','--user','65534:65534','--cap-drop','ALL','--security-opt','no-new-privileges','--ulimit','nproc=1:1','--ulimit','cpu=2:2',IMAGE,'python','-I','-S','-c']
probes={
'memory':('import resource; resource.setrlimit(resource.RLIMIT_AS,(536870912,536870912)); a=bytearray(600*1024*1024)',1,'MemoryError'),
'process':('import os; os.fork()',1,'Resource temporarily unavailable'),
'cpu':('while True: pass',137,''),
'host_file':('open("/workspace/Lace-budget-adaptation-m3/src/m1.py")',1,'No such file'),
'root_readonly':('open("/var/tmp/probe","w")',1,'Read-only file system'),
'network':('import socket; s=socket.socket(); s.settimeout(2); s.connect(("1.1.1.1",443))',1,'Network is unreachable')}
rows=[]
for name,(source,expected,fragment) in probes.items():
    started=time.monotonic()
    try:
        r=subprocess.run(base+[source],capture_output=True,text=True,timeout=20)
        ok=r.returncode==expected and fragment in r.stderr
        rows.append(dict(name=name,passed=ok,exit=r.returncode,stdout=r.stdout,stderr=r.stderr,seconds=time.monotonic()-started))
    except subprocess.TimeoutExpired:
        rows.append(dict(name=name,passed=False,timeout=True))
report=dict(source_sha=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),image=IMAGE,
    backend='gVisor runsc systrap + hard RLIMIT_AS/CPU/NPROC, no host mounts',probes=rows,
    full_gate2='pending',note='OS probes alone do not certify lifecycle/SDK/feedback isolation')
p=ROOT/'registry/m3/alternative_linux.json';p.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
