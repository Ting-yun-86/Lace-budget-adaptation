"""Gate 2 on one clean Linux revision. Only trusted synthetic workloads.

An earlier commit's result, an ordinary CI test pass, or a capability preflight
never authorizes a task. The certificate is rechecked at the dispatch boundary.
"""
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import sys

from design.graded_sampling import initial_points, stream_seed
from scripts.check_m3_gate1 import (acceptance_dir, clean_revision, config_hashes, digest,
                                   verified_gate1, write_once)
from scripts.m3_profile import probe, validate
from src.m1 import Executor, ProblemSpec, fingerprint
from src.m2 import Surrogates
from src.m3_isolated import (IMAGE, PROFILE, IsolatedPolicy, expected_profile,
                            validate_source)
from src.m3_metrics import METRIC_SPEC, feedback, hypervolume, replay
from src.m3_runner import Runner

ROOT = Path(__file__).resolve().parents[1]
CAPS = (150, 300, 600)
LIMIT_PROBES = {
    'memory': ("x=bytearray(544*1024**2)", 1, 'MemoryError'),
    'process': ("os.fork()", 1, 'Resource temporarily unavailable'),
    'cpu': ("while True: pass", 137, ''),
    'readonly': ("open('/var/tmp/lace-synthetic-write','x')", 1, 'Read-only file system'),
}
DENIED = {
    'host_file': 'open("synthetic-sentinel")',
    'time': 'import time',
    'manual_randomness': 'import random',
    'environment': 'import os',
    'ffi': 'import ctypes',
    'network': 'import socket',
    'process': 'import subprocess',
    'reflection': 'globals()',
    'private': 'x=().__class__',
    'descriptors': 'input()',
    'dynamic_code': 'eval("0")',
}
ENTRIES = ('top', 'initialize', 'step', 'finalize')
FLOW = ('initialize', 'step', 'finalize')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class Synthetic:
    spec = ProblemSpec('engineering-only-probe', 'isolation-probe-v1')

    def evaluate(self, group, x):
        if group == 'F':
            return [x[0], 1-x[0]]
        if group == 'M':
            return [0.5-x[0]]
        if group == 'E':
            return [x[0]-0.8]
        raise ValueError('probe_group')


def environment():
    return dict(python=platform.python_version(), system=platform.system(),
                arch=platform.machine(), torch=importlib.metadata.version('torch'),
                threads={n: os.environ.get(n) for n in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'PYTHONHASHSEED')})


def check_environment(item):
    require(item['system'] == 'Linux' and item['arch'] == 'x86_64' and
            item['python'] == '3.14.10' and item['torch'] == '2.10.0+cpu' and
            item['threads'] == dict(OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', PYTHONHASHSEED='0'),
            'engineering_environment_changed')


def check_language(source):
    validate_source(source)
    tested = {}
    for stage in ENTRIES:
        tested[stage] = []
        for code, line in DENIED.items():
            if stage == 'top':
                candidate = line + '\n' + source
            else:
                first = source.index('\n', source.index('def ' + stage + '(')) + 1
                candidate = source[:first] + '    ' + line + '\n' + source[first:]
            try:
                validate_source(candidate)
            except ValueError as err:
                require(str(err) in ('source_forbidden','forbidden_name','private_attribute'),
                        'unexpected_source_rejection')
                tested[stage].append(code)
            else:
                raise ValueError('forbidden_source_accepted')
    return tested


def exercise_limits():
    checks = {}
    for name, (code, expected, fragment) in LIMIT_PROBES.items():
        res, duration = probe('\n' + code)
        passed = res.returncode == expected and fragment in res.stderr
        checks[name] = dict(passed=passed, exit=res.returncode, seconds=duration)
        print('OS_CHECK', name, res.returncode, passed, flush=True)
        require(passed, 'enforcement_' + name)
    return checks


def check_hv():
    cases = [([], 0.), ([[1.,1.]],1.),
             ([[.5,1.5],[1.5,.5],[1.8,1.8],[.5,1.5],[0,3]],1.25)]
    for points, expected in cases:
        require(hypervolume(points,[2.,2.]) == expected,'analytic_hv')
    for bad in ([[1.]], [[math.nan,1.]], [[1,2,3]]):
        try:
            hypervolume(bad,[2.,2.])
        except ValueError:
            continue
        raise ValueError('bad_hv_accepted')
    return dict(analytic=len(cases), rejected=3)


def run_probe(folder, sha, source, aware, cap):
    path = folder / ('A%d-%d' % (aware, cap))
    path.mkdir(exist_ok=False)
    seed = 101
    engine = Executor(path, Synthetic(), dict(F=3600, M=cap*5, E=cap))
    try:
        model = Surrogates(engine, stream_seed(seed,'training'))
        initial = initial_points(seed)
        engine.initialize(initial)
        ident = dict(source=sha, role='gate2-synthetic-probe', cap=cap)
        r = Runner(engine, model, ident, seed, aware)
        policy = IsolatedPolicy(source)
        r.initialize(policy)
        start = r.get('checkpoint')
        signature = fingerprint([initial, start['rng'], start['memory']])
        result = r.run(policy)
        require(result['status']=='completed', 'budget_probe_not_sealed')
        history = replay(engine)
        require(history['completed'] and history['final_hv']==result['raw_hv'], 'probe_replay')
        limited = feedback(engine, model, 'F0')
        require(limited == {'final_hv': history['final_hv']}, 'feedback_fields')
        detailed = feedback(engine, model, 'F1')
        require(set(detailed)=={'final_hv','diagnostics','post_initialization','cost_trajectory','cost'}
                and detailed['final_hv']==limited['final_hv'], 'diagnostics_fields')
        require(model.audit()==dict(evaluation='consistent',training_pending=False,fits=1), 'probe_audit')
        actions, receipts = [], []
        for decision, receipt in engine.db.execute('SELECT body,receipt FROM m3_pending ORDER BY seq'):
            actions.append(json.loads(decision))
            receipts.append(json.loads(receipt))
        rpc = list(engine.db.execute('SELECT payload,result,state FROM m3_predictions ORDER BY seq,n'))
        require(len(rpc)==1 and rpc[0][2]=='committed', 'prediction_transcript')
        require({e['entry'] for e in policy.transport} == set(FLOW) and
                sum(e['predictions'] for e in policy.transport)==1, 'lifecycle')
        record = dict(access='A1' if aware else 'A0', cap=cap, initial=signature,
                      actions=actions, receipts=receipts, prediction=rpc, transport=policy.transport,
                      replay=history, cost=engine.accounting()['logical'])
        write_once(path/'audit.json', record)
        return record
    finally:
        engine.close()


def budget_checks(records):
    require(len(records)==6, 'probe_count')
    keyed = {(r['access'],r['cap']): r for r in records}
    require(set(keyed)=={(a,b) for a in ('A0','A1') for b in CAPS}, 'probe_identity')
    require(len({r['initial'] for r in records})==1, 'probe_initialization')
    blind = [keyed['A0',cap] for cap in CAPS]
    aware = [keyed['A1',cap] for cap in CAPS]
    for r in blind:
        require(len(r['actions'])==(9 if r['cap']==150 else 10) and
                r['actions'][:9]==blind[0]['actions'] and r['receipts'][:8]==blind[0]['receipts'][:8]
                and r['prediction']==blind[0]['prediction'], 'a0_history')
        last = r['receipts'][8]
        require(last['terminal'] is (r['cap']==150) and
                last['executed_count']==(22 if r['cap']==150 else 53), 'a0_prefix')
    require(blind[1]['actions']==blind[2]['actions'] and
            blind[1]['receipts']==blind[2]['receipts'], 'a0_full')
    common = aware[-1]['actions'][0]['command']['points']
    widths = []
    for r in aware:
        first, receipt = r['actions'][0]['command'], r['receipts'][0]
        width = 2 if r['cap']==150 else 4
        require(len(common)==4 and first==dict(type='EVALUATE',group='M',points=common[:width])
                and receipt['executed_count']==width and not any(x.get('terminal') for x in r['receipts'])
                and 20 + 4 < 5*r['cap'], 'a1_affordable_positive')
        widths.append(width)
    return dict(a0_identical_original_commands=9, a0_first_cut_executed=[22,53,53],
                a1_uncut_first_width=widths, replayed=6, f0_fields=['final_hv'],
                initial=blind[0]['initial'], cases=[
                    dict(access=r['access'], cap=r['cap'], command_hash=fingerprint(r['actions']),
                         logical=r['cost'], transport_calls=len(r['transport']),
                         prediction_count=len(r['prediction'])) for r in records])


def wide_report(folder):
    path = folder / 'gate1-run/processes/transport-probes.json'
    rows = json.loads(path.read_bytes())
    require([r['entry'] for r in rows]==['step','finalize']*3, 'wide_history_missing')
    require(all(0<r['request_bytes']<=8*1024**2 and 0<r['response_bytes']<=2*1024**2
                and 0<=r['cpu']<=2 and 0<r['wall']<35 for r in rows), 'wide_transport')
    return rows


def verify_profile(folder, sha):
    profile = json.loads((folder/'profile.json').read_bytes())
    require(profile['source_sha']==sha and profile['profile']==PROFILE and profile['image']==IMAGE and
            profile['image_id']=='sha256:4b302a36e2e5f3702c265b97b32bcc45fe0647c759ea0805e0a9ae593403cb4f'
            and profile['measurements']['profile_python']=='3.14.11' and
            profile['passed'] is True, 'profile_binding')
    validate(profile['measurements'])
    return profile


def verify_body(body):
    check_environment(body['runtime'])
    require(body['entry_profile']==expected_profile(), 'entry_profile')
    require(body['forbidden']=={k:list(DENIED) for k in ENTRIES}, 'language_matrix')
    require(body['hv']==check_hv(), 'hv_contract')
    require(set(body['limits'])==set(LIMIT_PROBES), 'limit_names')
    for key, (_, code, _) in LIMIT_PROBES.items():
        data = body['limits'][key]
        require(data['passed'] is True and data['exit']==code, 'limit_result')
    require(body['budget']['a1_uncut_first_width']==[2,4,4] and
            body['budget']['a0_first_cut_executed']==[22,53,53] and body['budget']['replayed']==6,
            'budget_result')


def files_under(repo, folder):
    result = {}
    for p in folder.rglob('*'):
        require(not p.is_symlink() and p.resolve().is_relative_to(folder.resolve()), 'redirected_evidence')
        if p.is_file():
            result[p.relative_to(repo).as_posix()] = digest(p)
    return result


def verified_gate2(repo, sha, gate1):
    """Check private source evidence, never accept a summary-only certificate."""
    if not gate1:
        return None
    try:
        folder = acceptance_dir(repo, sha)
        path = folder / 'gate2.json'
        if path.is_symlink():
            return None
        data = json.loads(path.read_bytes())
        verify_profile(folder,sha)
        require(data['source_sha']==sha and data['kind']=='gate2_acceptance'
                and data['status']=='passed' and data['gate1_sha256']==gate1 and
                data['gate3_authorized'] is True and data['config_sha256']==config_hashes(repo)
                and data['profile_sha256']==digest(folder/'profile.json'), 'gate2_identity')
        run = folder / 'gate2-run'
        require(data['private_artifacts']==files_under(repo, run), 'gate2_artifacts')
        verify_body(data)
        require(data['wide']==wide_report(folder), 'wide_receipts')
        cases = [json.loads((run/f'{arm}-{cap}'/'audit.json').read_bytes())
                 for arm in ('A0','A1') for cap in CAPS]
        require(budget_checks(cases)==data['budget'], 'budget_receipts')
        return digest(path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        return None


def main():
    if sys.platform!='linux':
        raise SystemExit('Linux only')
    sha = clean_revision(ROOT)
    folder = acceptance_dir(ROOT,sha)
    gate1 = verified_gate1(ROOT,sha)
    require(gate1 is not None, 'gate1_required')
    verify_profile(folder,sha)
    runtime = environment()
    check_environment(runtime)
    require(json.loads((ROOT/'configs/m3/metrics.json').read_bytes())==METRIC_SPEC, 'metric_mismatch')
    wide = wide_report(folder)
    source = (ROOT/'configs/m3/budget_probe.py').read_text(encoding='utf8')
    run = folder/'gate2-run'
    run.mkdir(exist_ok=False)
    forbidden = check_language(source)
    limits = exercise_limits()
    records = [run_probe(run,sha,source,aware,cap) for aware in (False,True) for cap in CAPS]
    data = dict(kind='gate2_acceptance',source_sha=sha,status='passed',gate3_authorized=True,
                gate1_sha256=gate1,profile_sha256=digest(folder/'profile.json'),
                config_sha256=config_hashes(ROOT),runtime=runtime,entry_profile=expected_profile(),
                limits=limits,forbidden=forbidden,wide=wide,hv=check_hv(),
                budget=budget_checks(records),private_artifacts=files_under(ROOT,run))
    verify_body(data)
    require(clean_revision(ROOT)==sha and verified_gate1(ROOT,sha)==gate1, 'drift')
    write_once(folder/'gate2.json',data)
    stamp = verified_gate2(ROOT,sha,gate1)
    require(stamp is not None, 'gate2_readback')
    public = {k:v for k,v in data.items() if k!='private_artifacts'}
    print('LACE_GATE2 ' + json.dumps(public | dict(sha256=stamp),separators=(',',':')))


if __name__ == '__main__':
    main()
