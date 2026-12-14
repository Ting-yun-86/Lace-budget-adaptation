"""Measure the real Docker profile and export only allowlisted CI diagnostics."""
import argparse
import json
import os
import platform
import re
import subprocess
import time
import uuid
from pathlib import Path

from scripts.check_m3_gate1 import acceptance_dir, clean_revision, digest, write_once
from src.m3_isolated import DOCKER, PROFILE, IMAGE, LIMITS, isolated_command


ROOT = Path(__file__).resolve().parents[1]
MEASURE = r'''
import stat
def read(path):
    with open(path, encoding="ascii") as f:
        return f.read().strip()
def cg(name):
    return read('/sys/fs/cgroup/'+name)
status = dict(line.split(':', 1) for line in read('/proc/self/status').splitlines() if ':' in line)
tmp = os.statvfs('/tmp')
cpu, period = map(int, cg('cpu.max').split())
ls = [(n,resource.getrlimit(getattr(resource,'RLIMIT_'+n))) for n in ('CPU','AS','NPROC','FSIZE','NOFILE')]
print(json.dumps(dict(profile_python=sys.version.split()[0], uid=os.getuid(), gid=os.getgid(),
    threads=int(status['Threads']), seccomp=int(status['Seccomp']), no_new_privs=int(status['NoNewPrivs']),
    effective=int(status['CapEff'],16), bounding=int(status['CapBnd'],16),
    readonly_root=bool(os.statvfs('/').f_flag & os.ST_RDONLY),
    tmp_size=tmp.f_frsize*tmp.f_blocks, tmp_noexec=bool(tmp.f_flag & os.ST_NOEXEC),
    files=[n for n in range(3,16) if os.path.exists('/proc/self/fd/'+str(n))],
    ifaces=sorted(os.listdir('/sys/class/net')), pid=os.getpid(), limits=dict(ls),
    memory=int(cg('memory.max')), swap=int(cg('memory.swap.max')), pids=int(cg('pids.max')),
    cpus=cpu/period, env_size=len(os.environ), docker_socket=os.path.exists('/var/run/docker.sock'),
    sentinel_visible=any(os.path.exists(p) for p in json.load(sys.stdin)))))
'''


def probe(program, payload=None, timeout=25):
    """Trusted probes only. No host mounts, credentials or pull on failure."""
    name = 'lace-check-' + uuid.uuid4().hex
    start = time.monotonic()
    try:
        outcome = subprocess.run(isolated_command(name, LIMITS + program),
                                 input=json.dumps(payload), text=True, capture_output=True,
                                 timeout=timeout)
    except subprocess.TimeoutExpired:
        # Remove only the uniquely named timed-out test instance.
        subprocess.run(DOCKER + ['rm', '-f', name], timeout=10, check=True, capture_output=True)
        raise
    return outcome, round(time.monotonic() - start, 3)


def validate(measure):
    required = dict(uid=65534, gid=65534, threads=1, seccomp=2, no_new_privs=1,
                    effective=0, bounding=0, readonly_root=True, tmp_noexec=True,
                    tmp_size=16 * 1024**2, files=[], ifaces=['lo'], pid=1,
                    memory=512 * 1024**2, swap=0, pids=1, cpus=1, env_size=0,
                    docker_socket=False, sentinel_visible=False,
                    limits=dict(CPU=[2, 2], AS=[536870912]*2, NPROC=[1]*2,
                                FSIZE=[1048576]*2, NOFILE=[16]*2))
    bad = [k for k,v in required.items() if measure.get(k) != v]
    if bad:
        raise ValueError('unenforced_profile:' + ','.join(bad))


def check_profile(root, sha):
    folder = acceptance_dir(root, sha)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'profile.json'
    sentinel = folder / 'host-only-probe'
    if path.exists():
        raise ValueError('profile_exists')
    with sentinel.open('x') as f:
        f.write('synthetic\n')
    host_paths = [str(sentinel), str(root / 'src/m1.py'), str(root / '.git')]
    if not all(Path(p).exists() for p in host_paths):
        raise ValueError('missing_host_fixture')
    result, elapsed = probe(MEASURE, host_paths)
    if result.returncode:
        # stderr is from a fixed, trusted bootstrap before any research inputs.
        print('profile check failed', result.returncode, result.stderr[-800:])
        raise ValueError('profile_not_measured')
    measure = json.loads(result.stdout)
    print('MEASURED_PROFILE ' + json.dumps(measure, sort_keys=True))
    validate(measure)
    version = subprocess.check_output(DOCKER+['version', '--format', '{{.Server.Version}}'],
                                      text=True).strip()
    image_id = subprocess.check_output(DOCKER+['image','inspect',IMAGE,'--format','{{.Id}}'],
                                       text=True).strip()
    if not re.fullmatch('sha256:[a-f0-9]{64}', image_id):
        raise ValueError('invalid_image_id')
    record = dict(profile=PROFILE, python=platform.python_version(), docker=version,
                  source_sha=sha, image=IMAGE, image_id=image_id, measurements=measure,
                  elapsed=elapsed, passed=True, matrix_authorized=False)
    write_once(path, record)
    return record


def summary(root, sha):
    folder = acceptance_dir(root, sha)
    outcome = dict(sha=sha)
    if (folder/'profile.json').exists():
        outcome['profile'] = json.loads((folder/'profile.json').read_bytes())
    log = folder / 'gate1-run/tests.log'
    if log.exists():
        lines = log.read_text(encoding='utf8', errors='replace')
        outcome['test_failures'] = re.findall(r'^(?:FAIL|ERROR): (test_\w+)', lines, re.M)
        outcome['test_skips'] = re.findall(r'^(test_\w+).*? \.\.\. skipped ', lines, re.M)
    path = folder / 'gate1.json'
    if path.exists():
        full = json.loads(path.read_bytes())
        outcome['gate1'] = {k: full[k] for k in (
            'source_sha', 'status', 'component_tests_exit', 'seconds', 'python', 'platform',
            'seed', 'dependency_lock_sha256', 'config_sha256', 'initialization', 'tests_run',
            'synthetic_process_cost', 'LLM_calls', 'remaining')}
        outcome['gate1']['sha256'] = digest(path)
        outcome['gate1']['cases'] = [
            dict(case='/'.join(c['path'].split('/')[-3:-1]), status=c['status'],
                 backend_calls=c['backend_calls'], sha256=c['sha256']) for c in full['cases']]
    print('LACE_CI_SUMMARY ' + json.dumps(outcome, sort_keys=True, separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--summary', action='store_true')
    args = parser.parse_args()
    sha = clean_revision(ROOT)
    if args.summary:
        summary(ROOT, sha)
    else:
        check_profile(ROOT, sha)
