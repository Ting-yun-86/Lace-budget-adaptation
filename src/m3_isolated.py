"""Fresh Docker entry points with bounded JSON prediction RPC.

No repository, database, weights, credentials or host directories are mounted.
Language restrictions supplement, never replace, the OS boundary. Acceptance is
separate: merely constructing this adapter does not certify a sandbox.
"""
import ast
import json
import math
import os
import selectors
import subprocess
import time
import uuid
from .m1 import Unresolved
from .m3_contracts import json_memory
from .m3_sdk import list_state, restore_rng

IMAGE='python@sha256:899ff50f6b1ef40ab90e5e2007005f73a36ffc4d40bfcfc47f650a211447dc5c'
DOCKER=['docker','--host=unix:///var/run/docker.sock']
PROFILE = 'docker-cgroup2-runc-v1'


def isolated_command(name, bootstrap):
    """The acceptance probes and the hand-written controller use identical limits.

    Requires an enforcing Linux cgroup v2 daemon. Never choose a different
    backend on failure. The published profile supplements Docker's seccomp
    filter with per-entry hard limits in the trusted bootstrap.
    """
    # The cgroup PID ceiling is in force from launch. Set RLIMIT_NPROC in
    # LIMITS before reading any request. Applying it during the runtime's UID
    # transition can deny execve itself on hosts that share the numeric UID.
    return DOCKER + ['run', '--rm', '--pull=never', '--name', name,
        '--runtime', 'runc', '--network', 'none', '--ipc=none', '--cgroupns=private',
        '--read-only', '--user', '65534:65534', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges', '--memory=512m', '--memory-swap=512m',
        '--pids-limit=1', '--cpus=1', '--ulimit', 'cpu=2:2',
        '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=16777216', '-i', IMAGE,
        'python', '-I', '-S', '-B', '-u', '-c', bootstrap]


ALLOWED_NAMES={'abs','all','any','bool','dict','enumerate','float','int','len','list','max','min','range','round','sorted','str','sum','tuple','zip'}
FORBIDDEN={'open','eval','exec','compile','getattr','setattr','delattr','vars','dir','globals','locals','type','object','super','input','print','help','breakpoint','__import__'}

# Bounds include the LF terminator. At D=10 with two objectives and scalar M/E,
# the widest tier has 3600+3000+600-40=7160 distinct points. Compact JSON needs
# under 512 bytes per point even with 24-byte floats. Allow 1 MiB for memory,
# up to 6*128 KiB for escaped source, plus the RNG, handles and envelope.
ENTRY_BYTES = 8 * 1024 * 1024
RPC_BYTES = 2 * 1024 * 1024


def _encode_frame(value, limit):
    try:
        payload = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
    except (ValueError, TypeError, RecursionError) as exc:
        raise Unresolved('isolated_host_serialization') from exc
    line = payload.encode('ascii') + b'\n'
    if len(line) > limit:
        raise Unresolved('isolated_host_frame_limit')
    return line


def _entry_frame(source, entry, args, rng):
    request = dict(source=source, entry=entry, args=args, rng=list_state(rng.getstate()),
                   builtins=sorted(ALLOWED_NAMES))
    return _encode_frame(request, ENTRY_BYTES)


def _ready_frame(profile):
    text=json.dumps(dict(kind='ready',profile=profile),sort_keys=True,separators=(',',':'))
    return text.encode('ascii')+b'\n'


def _wait_ready(stream, ready, deadline):
    """The trusted bootstrap attests before it receives any task bytes."""
    header = bytearray()
    while b'\n' not in header:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not ready.select(remaining):
            raise Unresolved('isolated_startup_watchdog')
        part = os.read(stream.fileno(), 2049-len(header))
        if not part:
            raise Unresolved('isolated_startup_closed')
        header.extend(part)
        if len(header)>2048:
            raise Unresolved('isolated_startup_size')
    if header.count(b'\n')!=1 or not header.endswith(b'\n'):
        raise Unresolved('isolated_startup_framing')
    # Require canonical bytes. Duplicate fields cannot shadow attestation data.
    expected = _ready_frame(expected_profile())
    if header!=expected:
        raise Unresolved('isolated_startup_attestation')
    return len(header)


def _write_frame(stream, frame, deadline, phase='request'):
    # A full history exceeds the OS pipe capacity. Include backpressure in the
    # existing entry watchdog, even when the worker stops consuming its input.
    fd = stream.fileno()
    os.set_blocking(fd, False)
    pending = memoryview(frame)
    with selectors.DefaultSelector() as ready:
        ready.register(fd, selectors.EVENT_WRITE)
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not ready.select(remaining):
                raise Unresolved('isolated_'+phase+'_watchdog')
            try:
                sent = os.write(fd, pending)
            except BlockingIOError:
                continue
            if sent == 0:
                raise Unresolved('isolated_write_incomplete')
            pending = pending[sent:]


def _entry_result(entry, result):
    if entry != 'step':
        return json_memory(result)
    if type(result) is not list or len(result) != 2:
        raise ValueError('step_result')
    # The command envelope must not consume the policy's 1 MiB memory quota.
    return [json_memory(result[0]), json_memory(result[1])]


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


_WIRE_READER = f'ENTRY_BYTES={ENTRY_BYTES}\nRPC_BYTES={RPC_BYTES}\n' + r'''
def read_frame(stream, limit):
    line=stream.readline(limit+1)
    if len(line)>limit or not line.endswith(b'\n'):
        raise ValueError('rpc_frame')
    return json.loads(line)
'''

LIMITS = r'''
import builtins,json,os,random,resource,sys,time,math
resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
resource.setrlimit(resource.RLIMIT_NPROC,(1,1))
resource.setrlimit(resource.RLIMIT_CPU,(2,2))
resource.setrlimit(resource.RLIMIT_FSIZE,(1048576,1048576))
resource.setrlimit(resource.RLIMIT_NOFILE,(16,16))
os.environ.clear()
'''

BOOTSTRAP = _WIRE_READER + LIMITS + r'''
def attestation():
    return dict(uid=os.getuid(),gid=os.getgid(),env=len(os.environ),
                limits=[resource.getrlimit(k) for k in (
                    resource.RLIMIT_CPU,resource.RLIMIT_AS,resource.RLIMIT_NPROC,
                    resource.RLIMIT_NOFILE,resource.RLIMIT_FSIZE)],
                writable_root=not bool(os.statvfs('/').f_flag & os.ST_RDONLY),
                interfaces=sorted(os.listdir('/sys/class/net')))
initial_attestation=attestation()
print(json.dumps(dict(kind='ready',profile=initial_attestation),sort_keys=True,separators=(',',':')),flush=True)
request=read_frame(sys.stdin.buffer,ENTRY_BYTES)
def tuples(x): return tuple(tuples(v) for v in x) if isinstance(x,list) else x
class Tools:
    def __repr__(self): return '<SDK tools>'
    __str__=__repr__
    def predict(self,model,points):
        print(json.dumps(dict(kind='predict',model=model,points=points),allow_nan=False),flush=True)
        response=read_frame(sys.stdin.buffer,RPC_BYTES)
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
assert initial_attestation==attestation()
print(json.dumps(dict(kind='result',result=result,rng=rng._rng.getstate(),cpu=(end.ru_utime+end.ru_stime)-(start.ru_utime+start.ru_stime),profile=initial_attestation),allow_nan=False,separators=(',',':')),flush=True)
'''


def expected_profile():
    return dict(uid=65534, gid=65534, env=0, writable_root=False, interfaces=['lo'],
                limits=[[v, v] for v in (2, 536870912, 1, 16, 1048576)])


class IsolatedPolicy:
    def __init__(self,source):
        self.source=validate_source(source)
        self.last_cpu=None
        self.transport=[]

    def call(self,entry,args,rng,tools=None):
        request = _entry_frame(self.source,entry,args,rng)
        name='lace-policy-'+uuid.uuid4().hex
        cmd=isolated_command(name, BOOTSTRAP)
        try:
            p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise Unresolved('isolated_start_failed') from exc
        selector=selectors.DefaultSelector()
        received=b''; started=time.monotonic(); deadline=started+30; calls=0
        response_bytes=0
        try:
            selector.register(p.stdout,selectors.EVENT_READ)
            ready_bytes=_wait_ready(p.stdout,selector,deadline)
            startup=time.monotonic()-started
            _write_frame(p.stdin,request,deadline)
            sent=time.monotonic()-started
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0 or not selector.select(remaining): raise Unresolved('isolated_response_watchdog')
                chunk=os.read(p.stdout.fileno(),65536)
                if not chunk: raise Unresolved('isolated_entry_aborted_requires_classification')
                response_bytes+=len(chunk)
                received+=chunk
                if len(received)>RPC_BYTES: raise Unresolved('rpc_size')
                while b'\n' in received:
                    line,received=received.split(b'\n',1)
                    try:
                        message=json.loads(line)
                    except (ValueError, RecursionError) as exc:
                        raise Unresolved('isolated_response_incomplete') from exc
                    if type(message) is not dict: raise Unresolved('rpc_kind')
                    if message.get('kind')=='predict':
                        calls+=1
                        if entry!='step' or tools is None or calls>32 or set(message)!={'kind','model','points'}:
                            raise ValueError('rpc_permission')
                        result=tools.predict(message['model'],message['points'])
                        _write_frame(p.stdin,_encode_frame({'values':result},RPC_BYTES),deadline,'prediction_reply')
                    elif message.get('kind')=='result':
                        if set(message)!={'kind','result','rng','cpu','profile'}: raise ValueError('rpc_result')
                        if message['profile']!=expected_profile(): raise Unresolved('isolation_profile_changed')
                        if (type(message['cpu']) not in (float,int) or not math.isfinite(message['cpu'])
                                or not 0 <= message['cpu'] <= 2):
                            raise Unresolved('isolation_cpu_receipt')
                        p.stdin.close()
                        if p.wait(timeout=5)!=0: raise Unresolved('isolated_exit')
                        result=_entry_result(entry,message['result']); restored=restore_rng(message['rng'])
                        rng.setstate(restored.getstate()); self.last_cpu=message['cpu']
                        self.transport.append(dict(entry=entry,ready_bytes=ready_bytes,startup_s=startup,
                                                   request_sent_s=sent,request_bytes=len(request),response_bytes=response_bytes,
                                                   predictions=calls,cpu=self.last_cpu,wall=time.monotonic()-started))
                        return result
                    else: raise ValueError('rpc_kind')
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Unresolved('isolated_transport_interrupted') from exc
        finally:
            selector.close()
            try:
                if p.poll() is None:
                    try:
                        subprocess.run(DOCKER+['rm','-f',name],capture_output=True,timeout=10,check=True)
                    finally:
                        p.kill(); p.wait()
            except (OSError,subprocess.SubprocessError) as exc:
                raise Unresolved('isolated_cleanup_unconfirmed') from exc
            finally:
                p.stdout.close()
                if not p.stdin.closed: p.stdin.close()

    def initialize(self,spec,obs,budget,rng): return self.call('initialize',[spec,obs,budget],rng)
    def step(self,spec,obs,budget,memory,tools,rng): return self.call('step',[spec,obs,budget,memory],rng,tools)
    def finalize(self,obs,memory):
        import random
        return self.call('finalize',[obs,memory],random.Random(0))
