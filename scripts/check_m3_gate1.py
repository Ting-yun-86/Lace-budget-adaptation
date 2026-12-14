"""Run regressions and retain subprocess ledgers; do not certify missing controls."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    'test_process_crashes_recover_without_duplicate_operations': (
        'completed', ['baseline'] + [f'case-{i}' for i in range(10)]),
    'test_isolated_full_chain_and_receipt_recovery': ('completed', ['isolated']),
    'test_training_process_group_interruption_preserves_reservation': (
        'unresolved', ['training_reserved', 'worker_started']),
    'test_unknown_result_stops_without_retry_or_zero_score': (
        'unresolved', ['dispatched', 'returned']),
}
EXPECTED = {f'{test}/{name}/summary.json': status
            for test, (status, names) in CASES.items() for name in names}
INIT = ('prepared', 'dispatched', 'returned', 'receipt_saved', 'before_commit',
        'before_initialize_checkpoint', 'after_initialize_checkpoint')


def init_records(processes):
    out = {}
    for name in INIT:
        path = processes / 'initialization' / name / 'initialization.json'
        rec = json.loads(path.read_bytes())
        expected = ('unresolved', int(name == 'returned'), 0) if name in ('dispatched', 'returned') else ('ready', 60, 60)
        actual = (rec['status'], rec['backend_calls'], len(rec['observations']['observations']))
        if actual != expected:
            raise ValueError('initialization_outcome')
        out[name] = dict(status=actual[0], backend_calls=actual[1], observations=actual[2],
                         sha256=digest(path))
    return out


def test_count(log):
    content = log.read_text(encoding='utf-8', errors='replace')
    match = re.search(r'(?m)^Ran (\d+) tests? in [^\n]+\n\s*OK\s*\Z', content)
    if not match or '... skipped ' in content:
        raise ValueError('incomplete_test_log')
    return int(match[1])


def verdict(test_exit, observed):
    issues = []
    if test_exit:
        issues.append('component_tests_failed')
    for key in sorted(EXPECTED.keys() | observed.keys()):
        if key not in EXPECTED or observed.get(key) != EXPECTED[key]:
            issues.append(key)
    return ('failed', 1, issues) if issues else ('passed', 0, [])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def acceptance_dir(repo, sha):
    """Only a full commit ID identifies an acceptance run."""
    if not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', sha):
        raise ValueError('full_git_revision_required')
    path = repo / 'artifacts/m3/acceptance' / sha
    if path.resolve() != repo.resolve() / path.relative_to(repo):
        raise ValueError('redirected_evidence_directory')
    return path


def clean_revision(repo):
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=repo).strip():
        raise SystemExit('Commit source/configuration before acceptance')
    sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    probe = acceptance_dir(repo, sha) / 'gate1.json'
    if subprocess.run(['git', 'check-ignore', '--quiet', '--', probe.relative_to(repo).as_posix()],
                      cwd=repo).returncode:
        raise SystemExit('Acceptance evidence must be ignored by Git')
    return sha


def write_once(target, report):
    with target.open('x', encoding='utf-8') as f:
        f.write(json.dumps(report, indent=2) + '\n')


def config_hashes(repo):
    return {p.name: digest(p) for p in (repo / 'configs/m3').iterdir() if p.is_file()}


def verified_gate1(repo, sha):
    """Return the exact report digest only for intact evidence from this revision."""
    try:
        folder = acceptance_dir(repo, sha)
        target = folder / 'gate1.json'
        if target.is_symlink():
            return None
        body = target.read_bytes()
        report = json.loads(body)
        if (type(report['cases']) is not list or type(report['private_artifacts']) is not dict
                or report['source_sha'] != sha or report['kind'] != 'gate1_acceptance'
                or report['status'] != 'passed' or report['remaining'] != []
                or type(report['component_tests_exit']) is not int
                or report['dependency_lock_sha256'] != digest(repo / 'requirements-m2.txt')
                or report['config_sha256'] != config_hashes(repo)):
            return None
        run = folder / 'gate1-run'
        observed = {}
        artifacts = report['private_artifacts']
        for case in report['cases']:
            path = (repo / case['path']).relative_to(run / 'processes').as_posix()
            if path in observed or artifacts[case['path']] != case['sha256']:
                return None
            observed[path] = case['status']
        log = (run / 'tests.log').relative_to(repo).as_posix()
        if verdict(report['component_tests_exit'], observed)[1] or log not in artifacts:
            return None
        if (report['initialization'] != init_records(run / 'processes') or
                report['tests_run'] != test_count(run / 'tests.log') or
                set(artifacts) != {p.relative_to(repo).as_posix() for p in run.rglob('*') if p.is_file()}):
            return None
        for name, expected in artifacts.items():
            path = repo / name
            if not path.resolve().is_relative_to(run.absolute()) or digest(path) != expected:
                return None
        for name, status in observed.items():
            saved = json.loads((run / 'processes' / name).read_bytes())
            case = Path(name).parent.name
            expected_calls = 66 if status == 'completed' else 60 + int(case == 'returned')
            if saved['result']['status'] != status or saved['backend_calls'] != expected_calls:
                return None
        return hashlib.sha256(body).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def main():
    if sys.platform != 'linux':
        raise SystemExit('Gate 1 requires the Linux acceptance environment')
    sha = clean_revision(ROOT)
    folder = acceptance_dir(ROOT, sha)
    root = folder / 'gate1-run'
    target = folder / 'gate1.json'
    if target.exists():
        raise SystemExit('Gate 1 record already exists for this revision')
    root.mkdir(parents=True, exist_ok=False)
    processes = root / 'processes'
    env = dict(os.environ, OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', PYTHONHASHSEED='0',
               M3_ACCEPTANCE_ARTIFACTS_ROOT=str(processes), M3_TEST_ISOLATED='1')
    start = time.monotonic()
    args = ['-m', 'unittest', 'discover', '-s', 'tests', '-v']
    with (root / 'tests.log').open('x') as f:
        run = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
    counts = {g: dict(settled=0, reserved=0, known_backend=0, unknown_backend=0) for g in 'FME'}
    cases, observed = [], {}
    for path in sorted(processes.rglob('summary.json')):
        b = json.loads(path.read_bytes())
        a = b['result']['accounting']
        observed[path.relative_to(processes).as_posix()] = b['result']['status']
        for g in 'FME':
            for key in ('settled', 'reserved'):
                counts[g][key] += a['logical'][g][key]
            for key in ('known_backend', 'unknown_backend'):
                counts[g][key] += a['physical'][g][key]
        cases.append(dict(path=path.relative_to(ROOT).as_posix(), sha256=digest(path),
                          status=b['result']['status'], backend_calls=b['backend_calls'],
                          cost=a['logical'], physical=a['physical']))
    status, exit_code, issues = verdict(run.returncode, observed)
    initial, tests_run = {}, 0
    try:
        initial = init_records(processes)
        tests_run = test_count(root / 'tests.log')
    except (OSError, ValueError, KeyError, TypeError):
        status, exit_code = 'failed', 1
        issues.append('initialization_or_test_evidence')
    if clean_revision(ROOT) != sha:
        raise SystemExit('Source changed during acceptance. No certificate written.')
    files = {p.relative_to(ROOT).as_posix(): digest(p) for p in root.rglob('*') if p.is_file()}
    report = dict(kind='gate1_acceptance', source_sha=sha, status=status, component_tests_exit=run.returncode,
                  seconds=time.monotonic()-start, python=platform.python_version(),
                  platform=platform.platform(), seed=101, test_args=args,
                  dependency_lock_sha256=digest(ROOT / 'requirements-m2.txt'),
                  config_sha256=config_hashes(ROOT),
                  cases=cases, initialization=initial, tests_run=tests_run,
                  synthetic_process_cost=counts, private_artifacts=files, LLM_calls=0,
                  remaining=issues, gate2_required=['Full lifecycle and resource audit'],
                  note='Gate 1 covers dispatch/recovery only. Costs cover retained synthetic cases only.')
    write_once(target, report)
    if not exit_code and verified_gate1(ROOT, sha) is None:
        raise SystemExit('Gate 1 readback failed')
    print(json.dumps(dict(exit_code=exit_code, cases=len(cases), cost=counts, status=status,
                          tests=tests_run, initialization=len(initial), source_sha=sha,
                          evidence_sha256=digest(target))))
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
