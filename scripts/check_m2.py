"""Small engineering smoke test on already exposed M0/M1 development points.

No optimizer, no LLM, no test-set access. Raw points/labels/weights stay ignored.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.m1 import Benchmark,Executor
from src.m2 import Surrogates

ROOT=Path(__file__).resolve().parents[1]


def main():
    if subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip():
        raise ValueError('commit source before development smoke test')
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    fixture=ROOT/'artifacts/m1/m1_numeric.json'
    data=json.loads(fixture.read_text()); results=[]
    destination=ROOT/'registry/m2'/f'smoke_{commit[:12]}.json'
    if destination.exists(): raise ValueError('smoke record already exists')
    for name in ('MW7','LIRCMOP1'):
        points=[r['x'] for r in data['rows'] if r['problem']==name]
        directory=ROOT/'artifacts/m2'/commit/name
        if directory.exists(): raise ValueError('run already exists; inspect and resume explicitly')
        e=Executor(directory,Benchmark(name),dict(F=40,M=40,E=40),logical_run_id=commit+'-'+name)
        try:
            s=Surrogates(e,seed=101)
            e.initialize(points[:20])
            e.execute('partial-M','M',points[20:24]); e.execute('partial-E','E',points[24:28])
            snap=s.snapshot()
            m=s.fit_M('M-independent',snap)
            independent=s.fit_E('E-independent',snap)
            transfer=s.fit_E('E-transfer',snap,'transfer',m['model_id'])
            for result in (m,independent,transfer):
                if result['status']!='registered': raise ValueError(result)
                values=s.predict(result['model_id'],points[28:32])
                if len(values)!=4: raise ValueError('prediction shape')
            s.activate(m['model_id']); s.activate(transfer['model_id'])
            audit=s.audit()
            e.stop(); exported=e.export()
            results.append(dict(problem=name,seed=101,budgets=e.budgets,snapshot=snap,
                fits=[m,independent,transfer],audit=audit,accounting=e.accounting(),
                ledger_sha256=exported['database_sha256'],
                training=[dict(kind=s.model(r['model_id'])['kind'],samples=s.model(r['model_id'])['sample_count'],
                               steps=s.model(r['model_id']).get('steps',0),
                               seconds=s.model(r['model_id']).get('worker_seconds',0)) for r in (m,independent,transfer)]))
        finally: e.close()
    report=dict(code_commit=commit,fixture_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest(),
                python=sys.version,results=results,new_optimization_runs=0,llm_calls=0,
                scope='engineering only; previously exposed development points; no generalization or transfer-gain claim')
    destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(code_commit=commit,problems=len(results),fits=6,new_optimization_runs=0)))


if __name__=='__main__': main()
