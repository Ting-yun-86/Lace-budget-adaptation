"""Fresh gVisor/container entry points with bounded JSON prediction RPC.

No repository, database, weights, credentials or host directories are mounted.
Language restrictions supplement, never replace, the OS boundary. Acceptance is
separate: merely constructing this adapter does not certify a sandbox.
"""
import ast
import json
from pathlib import Path
import selectors
import subprocess
import time
import uuid
from .m1 import Unresolved
from .m3_contracts import json_memory
from .m3_sdk import list_state, restore_rng

IMAGE='python@sha256:899ff50f6b1ef40ab90e5e2007005f73a36ffc4d40bfcfc47f650a211447dc5c'
DOCKER=['docker','--host=unix:///var/run/docker.sock']
ALLOWED_NAMES={'abs','all','any','bool','dict','enumerate','float','int','len','list','max','min','range','round','sorted','str','sum','tuple','zip'}
FORBIDDEN={'open','eval','exec','compile','getattr','setattr','delattr','vars','dir','globals','locals','type','object','super','input','print','help','breakpoint','__import__'}


def validate_source(source):
    if len(source.encode())>131072: raise ValueError('source_limit')
    tree=ast.parse(source)
    for n in ast.walk(tree):
        if isinstance(n,(ast.Import,ast.ImportFrom,ast.ClassDef,ast.Global,ast.Nonlocal,ast.AsyncFunctionDef,ast.Await)):
            raise ValueError('source_forbidden')
        if isinstance(n,ast.Attribute) and (n.attr.startswith('_') or n.attr in ('format','format_map')): raise ValueError('private_attribute')
        if isinstance(n,ast.Name) and ((n.id.startswith('_') and n.id!='_') or n.id in FORBIDDEN): raise ValueError('forbidden_name')
    definitions={n.name for n in tree.body if isinstance(n,ast.FunctionDef)}
    if not {'initialize','step','finalize'}<=definitions: raise ValueError('entry_points')
    return source


BOOTSTRAP=r'''
import builtins,json,os,random,resource,sys,time,math
resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
resource.setrlimit(resource.RLIMIT_NPROC,(1,1))
resource.setrlimit(resource.RLIMIT_CPU,(2,2))
resource.setrlimit(resource.RLIMIT_FSIZE,(1048576,1048576))
resource.setrlimit(resource.RLIMIT_NOFILE,(16,16))
os.environ.clear()
request=json.loads(sys.stdin.readline(2097153))
def tuples(x): return tuple(tuples(v) for v in x) if isinstance(x,list) else x
class Tools:
    def __repr__(self): return '<SDK tools>'
    __str__=__repr__
    def predict(self,model,points):
        print(json.dumps(dict(kind='predict',model=model,points=points),allow_nan=False),flush=True)
        response=json.loads(sys.stdin.readline(2097153))
        if set(response)!={'values'}: raise ValueError('prediction_rpc')
        return response['values']
class RNG:
    def __init__(self,state): self._rng=random.Random(); self._rng.setstate(tuples(state))
    def random(self): return self._rng.random()
    def uniform(self,a,b): return self._rng.uniform(a,b)
    def randrange(self,*args): return self._rng.randrange(*args)
    def randint(self,a,b): return self._rng.randint(a,b)
    def choice(self,items): return self._rng.choice(items)
    def shuffle(self,items): return self._rng.shuffle(items)
    def sample(self,items,k): return self._rng.sample(items,k)
    def __repr__(self): return '<SDK RNG>'
    __str__=__repr__
rng=RNG(request['rng'])
safe={n:getattr(builtins,n) for n in request['builtins']}
namespace={'__builtins__':safe,'math':math}
start=resource.getrusage(resource.RUSAGE_SELF)
exec(compile(request['source'],'policy','exec'),namespace)
args=request['args']
if request['entry']=='step': args=args+[Tools(),rng]
elif request['entry']=='initialize': args=args+[rng]
result=namespace[request['entry']](*args)
end=resource.getrusage(resource.RUSAGE_SELF)
print(json.dumps(dict(kind='result',result=result,rng=rng._rng.getstate(),cpu=(end.ru_utime+end.ru_stime)-(start.ru_utime+start.ru_stime)),allow_nan=False),flush=True)
'''


class IsolatedPolicy:
    def __init__(self,source):
        self.source=validate_source(source)
        self.last_cpu=None

    def call(self,entry,args,rng,tools=None):
        name='lace-policy-'+uuid.uuid4().hex
        cmd=DOCKER+['run','--rm','--name',name,'--runtime','runsc','--network','none','--read-only',
            '--user','65534:65534','--cap-drop','ALL','--security-opt','no-new-privileges',
            '--ulimit','nproc=1:1','--ulimit','cpu=2:2','--tmpfs','/tmp:rw,noexec,nosuid,size=16777216',
            '-i',IMAGE,'python','-I','-S','-u','-c',BOOTSTRAP]
        p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        selector=selectors.DefaultSelector(); selector.register(p.stdout,selectors.EVENT_READ)
        request=dict(source=self.source,entry=entry,args=args,rng=list_state(rng.getstate()),builtins=sorted(ALLOWED_NAMES))
        received=b''; deadline=time.monotonic()+30; calls=0
        try:
            p.stdin.write((json.dumps(request,allow_nan=False)+'\n').encode()); p.stdin.flush()
            while True:
                if not selector.select(max(0,deadline-time.monotonic())): raise Unresolved('isolated_entry_watchdog')
                import os
                chunk=os.read(p.stdout.fileno(),65536)
                if not chunk: raise Unresolved('isolated_entry_aborted_requires_classification')
                received+=chunk
                if len(received)>2097152: raise ValueError('rpc_size')
                while b'\n' in received:
                    line,received=received.split(b'\n',1); message=json.loads(line)
                    if message.get('kind')=='predict':
                        calls+=1
                        if entry!='step' or tools is None or calls>32 or set(message)!={'kind','model','points'}:
                            raise ValueError('rpc_permission')
                        result=tools.predict(message['model'],message['points'])
                        p.stdin.write((json.dumps({'values':result},allow_nan=False)+'\n').encode()); p.stdin.flush()
                    elif message.get('kind')=='result':
                        if set(message)!={'kind','result','rng','cpu'}: raise ValueError('rpc_result')
                        result=json_memory(message['result']); restored=restore_rng(message['rng'])
                        p.stdin.close()
                        if p.wait(timeout=5)!=0: raise Unresolved('isolated_exit')
                        rng.setstate(restored.getstate()); self.last_cpu=message['cpu']
                        return result
                    else: raise ValueError('rpc_kind')
        finally:
            selector.close()
            if p.poll() is None:
                subprocess.run(DOCKER+['rm','-f',name],capture_output=True,timeout=10)
                p.kill(); p.wait()
            p.stdout.close()
            if not p.stdin.closed: p.stdin.close()

    def initialize(self,spec,obs,budget,rng): return self.call('initialize',[spec,obs,budget],rng)
    def step(self,spec,obs,budget,memory,tools,rng): return self.call('step',[spec,obs,budget,memory],rng,tools)
    def finalize(self,obs,memory):
        import random
        return self.call('finalize',[obs,memory],random.Random(0))
