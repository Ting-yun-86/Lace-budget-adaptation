import argparse,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.m3_fixture_worker import Backend
from src.m1 import Executor,Unresolved,encode
from src.m2 import Surrogates
from src.m3_runner import Runner
from src.m3_fixture import Controller
p=argparse.ArgumentParser();p.add_argument('directory');p.add_argument('--fault',default='');a=p.parse_args()
path=Path(a.directory);path.mkdir(parents=True,exist_ok=True)
e=Executor(path,Backend(path),dict(F=100,M=100,E=100))
try:
    s=Surrogates(e,101)
    def fault(stage):
        if stage==a.fault: os._exit(73)
    try:
        e.initialize([[i/20] for i in range(20)],hook=fault)
        r=Runner(e,s,{'fixture':'initialization-v1'},101)
        r.initialize(Controller(),hook=fault)
        status='ready'
    except Unresolved: status='unresolved'
    out=dict(status=status,cost=e.accounting(),observations=e.view(),backend_calls=len((path/'backend_calls.jsonl').read_text().splitlines()) if (path/'backend_calls.jsonl').exists() else 0)
    (path/'initialization.json').write_text(encode(out)+'\n')
finally: e.close()
