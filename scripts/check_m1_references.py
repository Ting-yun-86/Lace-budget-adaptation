"""Check fixed historical reference samples using explicit decision-space witnesses."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.m1 import Benchmark
ROOT=Path(__file__).resolve().parents[1]

def run(base):
    if subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip(): raise ValueError('commit first')
    reports=[]
    for name in ('MW7','LIRCMOP1'):
        p=base/f'EoH/output/preparation_20261113/fe2000/{name}_reference.json'
        data=json.loads(p.read_text()); front=data['front']; b=Benchmark(name); samples=[]
        for j in range(16):
            i=j*(len(front)-1)//15; target=front[i]
            if name=='MW7':
                radius=math.hypot(*target); x=[target[0]/radius]
                for k in range(9): x.append(1-(x[-1]-.5)**2)
                x[-1]-=math.sqrt(max(0.0,radius+1e-12-1)/2)
            else:
                u=target[0]-.5; odd=math.sin(.5*math.pi*u); even=math.cos(.5*math.pi*u)
                x=[u]
                for k in range(1,10):
                    center=even if k%2 else odd
                    count=5 if k%2 else 4
                    delta=math.sqrt((.5+1e-12)/count)
                    x.append(center+delta if center<=.5 else center-delta)
            x=b.spec.normalize([x])[0]
            f=b.evaluate('F',x); m=b.evaluate('M',x); e=b.evaluate('E',x)
            samples.append(dict(index=i,target=target,max_error=max(abs(a-z) for a,z in zip(f,target)),
                                feasible=all(v<=0 for v in m+e)))
        reports.append(dict(problem=name,reference_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                            reference_points=len(front),samples=samples,
                            passed=all(r['feasible'] and r['max_error']<=1e-10 for r in samples)))
    private=ROOT/'artifacts/m1'; private.mkdir(parents=True,exist_ok=True)
    details=private/'reference_witnesses.json'; details.write_text(json.dumps(reports,indent=2)+'\n')
    summaries=[dict(problem=r['problem'],reference_sha256=r['reference_sha256'],reference_points=r['reference_points'],sample_count=len(r['samples']),passed=r['passed'],max_error=max(s['max_error'] for s in r['samples'])) for r in reports]
    out=dict(code_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
             calls=dict(F=32,M=32,E=32),reports=summaries,private_details_sha256=hashlib.sha256(details.read_bytes()).hexdigest(),
             limitation='16 feasibility witnesses per reference; not a proof of full Pareto optimality or a formal reference freeze')
    p=ROOT/'registry/m1/reference_check.json'
    if p.exists(): raise ValueError('record already exists')
    p.write_text(json.dumps(out,indent=2)+'\n')
    print(json.dumps(dict(passed=all(r['passed'] for r in reports),calls=out['calls'])))
    return not all(r['passed'] for r in reports)

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--source-root',type=Path,required=True)
    raise SystemExit(run(p.parse_args().source_root))
