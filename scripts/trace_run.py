"""Single-writer provenance scaffolding; not an experiment executor."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def start(root, config, seed):
    if git(root, 'status', '--porcelain'):
        raise ValueError('Commit or clean the working tree before starting a run.')
    config = (root / config).resolve()
    relative = config.relative_to(root.resolve()).as_posix()
    git(root, 'ls-files', '--error-unmatch', relative)
    json.loads(config.read_text(encoding='utf-8'))
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:12]
    directory = root / 'runs' / run_id
    directory.mkdir(parents=True, exist_ok=False)
    (directory / 'config.json').write_bytes(config.read_bytes())
    (directory / 'ledger.jsonl').touch()
    manifest = dict(schema_version=1, run_id=run_id, code_commit=git(root, 'rev-parse', 'HEAD'),
                    config_path=relative, config_sha256=digest(config), seed=seed,
                    python=platform.python_version(), platform=platform.platform(),
                    started_at=now(), status='running')
    write_json(directory / 'manifest.json', manifest)
    return run_id


def seal(root, run_id, status):
    if not run_id or Path(run_id).name != run_id or run_id in ('.', '..'):
        raise ValueError('Invalid run ID')
    if status not in ('completed', 'algorithm_failed', 'unresolved'):
        raise ValueError('Invalid status')
    directory = root / 'runs' / run_id
    manifest_path = directory / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest['status'] != 'running':
        raise ValueError('Already sealed; preserve original record.')
    if digest(directory / 'config.json') != manifest['config_sha256']:
        raise ValueError('Configuration snapshot changed.')
    json.loads((directory / 'result.json').read_text(encoding='utf-8'))
    for line in (directory / 'ledger.jsonl').read_text(encoding='utf-8').splitlines():
        json.loads(line)
    manifest.update(status=status, ended_at=now(), files={
        name: digest(directory / name) for name in ('config.json', 'ledger.jsonl', 'result.json')})
    write_json(manifest_path, manifest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    begin = commands.add_parser('start')
    begin.add_argument('--config', required=True)
    begin.add_argument('--seed', required=True, type=int)
    end = commands.add_parser('seal')
    end.add_argument('--run-id', required=True)
    end.add_argument('--status', required=True, choices=['completed', 'algorithm_failed', 'unresolved'])
    args = parser.parse_args()
    if args.command == 'start':
        print(start(ROOT, args.config, args.seed))
    else:
        seal(ROOT, args.run_id, args.status)
