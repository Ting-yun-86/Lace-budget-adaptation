"""Trusted subprocess fault fixture, not an untrusted-policy runner."""
import argparse
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import signal
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.m1 import Executor, ProblemSpec, Unresolved, encode
from src.m2 import Surrogates
from src.m3_runner import Runner
from src.m3_fixture import Controller


def interrupt_fixture(stage):
    """Terminate only the test subprocess and its own single fitting child."""
    if os.name=='nt':
        children=multiprocessing.active_children()
        expected=int(stage=='worker_started')
        if len(children)!=expected or any(not p.daemon for p in children):
            raise RuntimeError('unexpected_fixture_children')
        for child in children:
            child.kill()
            child.join(timeout=5)
            if child.exitcode is None or child.exitcode==0:
                raise RuntimeError('training_worker_not_interrupted')
        os._exit(73)
    if os.getpgrp()!=os.getpid():
        raise RuntimeError('fixture_requires_own_process_group')
    os.killpg(os.getpgrp(),signal.SIGKILL)


class Backend:
    spec=ProblemSpec('m3-synthetic','v1',dimension=1)
    def __init__(self,path): self.path=path
    def evaluate(self,g,x):
        with (self.path/'backend_calls.jsonl').open('a') as f:
            f.write(encode([g,x])+'\n'); f.flush(); os.fsync(f.fileno())
        return [x[0],1-x[0]] if g=='F' else [x[0]-.5]

def main():
    a=argparse.ArgumentParser(); a.add_argument('directory'); a.add_argument('--isolated',action='store_true'); a.add_argument('--fault',default=''); a.add_argument('--seq',type=int,default=7)
    args=a.parse_args(); path=Path(args.directory); path.mkdir(parents=True,exist_ok=True)
    e=Executor(path,Backend(path),dict(F=100,M=100,E=100))
    try:
        s=Surrogates(e,seed=101)
        def training_hook(stage):
            if args.fault == stage:
                interrupt_fixture(stage)
        s.fault_hook=training_hook
        e.initialize([[i/20] for i in range(20)])
        identity={'source':hashlib.sha256(b''.join(p.read_bytes() for p in sorted((Path(__file__).resolve().parents[1]/'src').glob('*.py')))).hexdigest(), 'contract':'m3-v1','environment':sys.version}
        r=Runner(e,s,identity,101); policy=Controller()
        if args.isolated:
            from src.m3_isolated import IsolatedPolicy
            policy=IsolatedPolicy((Path(__file__).resolve().parents[1]/'configs/m3/controller.py').read_text())
        r.initialize(policy)
        def hook(stage):
            if args.fault==stage and r.get('checkpoint')['seq']+1==args.seq:
                os._exit(73)
        result=r.run(policy,hook)
        output=dict(result=result,checkpoint=r.get('checkpoint'),audit=s.audit(),
            backend_calls=sum(1 for _ in (path/'backend_calls.jsonl').open()),
            commands=[json.loads(b)['command'] for (b,) in e.db.execute('SELECT body FROM m3_pending ORDER BY seq')])
        (path/'summary.json').write_text(encode(output)+'\n')
    finally: e.close()

if __name__=='__main__': main()
