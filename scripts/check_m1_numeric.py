"""Prepare historical development fixtures, then separately check a frozen fixture."""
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
FIXTURE=ROOT/'artifacts/m1/m1_numeric.json'
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def prepare(base):
    if FIXTURE.exists(): raise ValueError('fixture already frozen')
    rows=[]; sources=[]
    for name in ('MW7','LIRCMOP1'):
        folder=base/'EoH/output/preparation_20261113/fe2000'/f'{name}_101'
        prepared=folder/'batch_00000.prepared.json'; evaluated=folder/'batch_00000.evaluated.json'
        p=json.loads(prepared.read_text()); e=json.loads(evaluated.read_text())
        assert len(p['x'])==len(e['f'])==len(e['g'])
        for x,f,g in list(zip(p['x'],e['f'],e['g']))[:64]: rows.append(dict(problem=name,x=x,F=f,M=[g[0]],E=[g[1]]))
        sources.append(dict(problem=name,prepared_sha256=digest(prepared),evaluated_sha256=digest(evaluated),
                            source=f'eoh/output/preparation_20261113/fe2000/{name}_101',count=64))
    FIXTURE.parent.mkdir(parents=True,exist_ok=True)
    FIXTURE.write_text(json.dumps(dict(sources=sources,rows=rows),indent=2)+'\n')
    print('Prepared 128 development points; no benchmark calls executed.')

def check():
    if subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip(): raise ValueError('commit code and fixtures first')
    data=json.loads(FIXTURE.read_text()); errors=[]; calls={g:0 for g in 'FME'}; maximum=0
    adapters={name:Benchmark(name) for name in ('MW7','LIRCMOP1')}
    for i,row in enumerate(data['rows']):
        for g in 'FME':
            result=adapters[row['problem']].evaluate(g,row['x']); calls[g]+=1
            for got,want in zip(result,row[g]):
                maximum=max(maximum,abs(got-want))
                if not math.isclose(got,want,abs_tol=1e-10,rel_tol=1e-10): errors.append(dict(row=i,group=g,got=got,want=want))
    out=ROOT/'registry/m1'; out.mkdir(parents=True,exist_ok=True)
    private=ROOT/'artifacts/m1'; private.mkdir(parents=True,exist_ok=True)
    details=private/'numeric_errors.json'; details.write_text(json.dumps(errors,indent=2)+'\n')
    result=dict(code_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                fixture_sha256=digest(FIXTURE),calls=calls,max_absolute_error=maximum,error_count=len(errors),
                private_error_details_sha256=digest(details),
                new_optimization_runs=0,meaning='finite development evaluations; no optimization loop',
                historical_oracle='saved labels; independent closed-form anchor checks in test_m1.py')
    destination=out/('numeric_'+result['code_commit'][:12]+'.json')
    if destination.exists(): raise ValueError('verification record already exists')
    destination.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(code_commit=result['code_commit'],calls=calls,max_absolute_error=maximum,error_count=len(errors)))); return bool(errors)

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--prepare',type=Path); a=p.parse_args()
    if a.prepare: prepare(a.prepare)
    else: raise SystemExit(check())
