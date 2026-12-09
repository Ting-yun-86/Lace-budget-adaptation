"""Run regressions and retain subprocess ledgers; do not certify missing controls."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
os.chdir(ROOT)
if subprocess.check_output(['git','status','--porcelain']).strip():
    raise SystemExit('Commit source/configuration before acceptance')
sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
root=ROOT/'artifacts/m3'/('acceptance-'+sha[:12])
root.mkdir(parents=True,exist_ok=False)
env=dict(os.environ,OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONHASHSEED='0',M3_ACCEPTANCE_ARTIFACTS_ROOT=str(root/'processes'),M3_TEST_ISOLATED='1')
start=time.monotonic()
with (root/'tests.log').open('w') as f:
    run=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-v'],env=env,stdout=f,stderr=subprocess.STDOUT)
counts={g:dict(settled=0,reserved=0,known_backend=0,unknown_backend=0) for g in 'FME'}
cases=[]
for path in sorted(root.rglob('summary.json')):
    b=json.loads(path.read_text()); a=b['result']['accounting']
    for g in 'FME':
        for key in ('settled','reserved'): counts[g][key]+=a['logical'][g][key]
        for key in ('known_backend','unknown_backend'): counts[g][key]+=a['physical'][g][key]
    cases.append(dict(path=str(path.relative_to(ROOT)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        status=b['result']['status'],backend_calls=b['backend_calls'],cost=a['logical'],physical=a['physical']))
files={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
report=dict(source_sha=sha,status='passed' if run.returncode==0 and len(cases)==16 else 'failed',component_tests_exit=run.returncode,seconds=time.monotonic()-start,
    python=platform.python_version(),platform=platform.platform(),seed=101,
    dependency_lock_sha256=hashlib.sha256(Path('requirements-m2.txt').read_bytes()).hexdigest(),
    cases=cases,synthetic_process_cost=counts,private_artifacts=files,LLM_calls=0,
    remaining=[],
    gate2_required=['full adversarial lifecycle and environment/descriptor/clock access audit; OS probes alone are insufficient'],
    note='Gate 1 covers trusted dispatch/recovery and the isolated handwritten chain. Gate 2 is separate. Unit-test temporary fixture costs outside retained process cases are not included.')
Path('registry/m3').mkdir(exist_ok=True)
Path('registry/m3/gate1_linux.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(dict(exit_code=run.returncode,cases=len(cases),cost=counts,status=report['status'])))
raise SystemExit(run.returncode)
