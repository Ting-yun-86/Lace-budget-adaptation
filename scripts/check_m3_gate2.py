"""Fail-closed capability preflight; not a full sandbox certification."""
import json
from pathlib import Path
import subprocess
import sys
import uuid

if __package__:
    from .check_m3_gate1 import acceptance_dir, clean_revision, verified_gate1, write_once
else:
    from check_m3_gate1 import acceptance_dir, clean_revision, verified_gate1, write_once

ROOT = Path(__file__).resolve().parents[1]
IMAGE='python@sha256:899ff50f6b1ef40ab90e5e2007005f73a36ffc4d40bfcfc47f650a211447dc5c'
probe='import pathlib,json; print(json.dumps({p:pathlib.Path(p).read_text().strip() if pathlib.Path(p).exists() else None for p in ["/sys/fs/cgroup/memory.max","/sys/fs/cgroup/pids.max","/sys/fs/cgroup/cpu.max"]})); a=bytearray(128*1024*1024); print("allocated_128MiB_despite_64MiB_limit")'
cmd=['docker','--host=unix:///var/run/docker.sock','run','--rm','--network','none','--read-only','--user','65534:65534','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','16','--memory','64m','--cpus','1',IMAGE,'python','-c',probe]


def main():
    if sys.platform != 'linux':
        raise SystemExit('Gate 2 preflight requires Linux')
    sha = clean_revision(ROOT)
    gate1 = verified_gate1(ROOT, sha)
    if gate1 is None:
        raise SystemExit('Gate 1 evidence absent or invalid for this revision')
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if clean_revision(ROOT) != sha or verified_gate1(ROOT, sha) != gate1:
        raise SystemExit('Source or Gate 1 evidence changed during preflight')
    report = dict(kind='gate2_preflight', status='blocked', source_sha=sha, gate1_sha256=gate1,
                  command=cmd, exit_code=r.returncode, stdout=r.stdout, stderr=r.stderr, image=IMAGE,
                  missing='Independent review of limits and full lifecycle checks required',
                  certification='No untrusted policy was run. Full lifecycle deny tests and OS SDK transport are not certified.',
                  gate3_authorized=False)
    target = acceptance_dir(ROOT, sha) / f'gate2_preflight_{uuid.uuid4().hex}.json'
    write_once(target, report)
    print(json.dumps(report))
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
