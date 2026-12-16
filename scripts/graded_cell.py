"""Cold, versioned execution and read-only verification of one graded solver.

Only reviewed Python in this repository runs in the evaluator process.
Rule data is validated in GradedController. There is no model API client here.
"""
import json
import time

from design.graded_controller import code_identity
from design.graded_sampling import initial_points, stream_seed
from scripts.certify_m3 import Synthetic, environment
from scripts.check_m3_gate1 import write_once
from scripts.eng_panel import ROOT
from scripts.engine_audit import certified_summary, file_digest, require, status_snapshot
from scripts.graded_audit import (compute_charges, independently_measure, model_digest,
                                  transfer_profile)
from scripts.graded_replay import replay_controller
from scripts.read_sealed import open_sealed
from src.m1 import Benchmark, Executor, ProblemSpec, fingerprint
from src.m2 import Surrogates
from src.m3_runner import Runner, read_record

BUDGETS = dict(F=3600,M=1500,E=300)


class NoSupply(Synthetic):
    spec = ProblemSpec('empty-pool-probe','all-m-fail-v1')

    def evaluate(self, group, x):
        return [1.] if group=='M' else super().evaluate(group,x)


def backend(task):
    if task['role']=='synthetic':
        return {'empty':NoSupply,'mixed':Synthetic}[task['problem']]()
    return Benchmark(task['problem'])


def runtime_files():
    files = list((ROOT/'src').glob('*.py'))+[ROOT/p for p in (
        'scripts/graded_cell.py','scripts/graded_replay.py','scripts/graded_audit.py',
        'scripts/engine_audit.py','scripts/read_sealed.py','design/pilot_gate.py',
        'configs/m3/metrics.json')]
    return {p.relative_to(ROOT).as_posix():file_digest(p) for p in sorted(files)}


def host_stamp():
    """Record exact bytes and runtime, including platform-specific line endings."""
    return dict(runtime=environment(),implementation=runtime_files(),controller=code_identity())


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def identity(release, task, controller):
    require(task['seed']==controller.seed and task['role']==controller.role and
            task['group']==controller.arm and task['budgets']==BUDGETS,'controller_task')
    require(task['role'] in {'PIL','development','mock_validation','mock_test','synthetic'} and
            task['role'] in release['roles'] and
            task['controller']==controller.source,'controller_role')
    problems=('empty','mixed') if task['role']=='synthetic' else ('MW7','LIRCMOP1')
    require(task['problem'] in problems and release['formal_sample'] is False and
            release['protocol_sha256']==file_digest(ROOT/'docs/experiments/graded-evaluation-v1/protocol.json'),
            'experimental_scope')
    return dict(role=task['role'],release_sha256=fingerprint(release),task=task,policy=controller.source,
                initial_design=fingerprint(initial_points(task['seed'])),
                training_seed=stream_seed(task['seed'],'training'))


def examine(folder, stamp, policy, ledger_digest):
    """Open exactly once in read-only mode. No evaluator or model workers exist."""
    task=stamp['task']
    with open_sealed(folder,ledger_digest) as (e,s,r):
        ident=read_record(e.db,'identity')
        require(ident['identity']==stamp and ident['seed']==task['seed'] and not ident['aware']
                and e.get('initial_points')==stamp['initial_design'] and
                e.spec==backend(task).spec and e.budgets==BUDGETS and
                s.seed==stamp['training_seed'] and json.loads(e.get('identity'))['logical_run_id']==task['task_id'],
                'sealed_identity')
        profile=read_record(e.db,'checkpoint')
        require(profile['identity']==ident and profile['state']=='SEALED_COMPLETED','terminal_state')
        result=certified_summary(e,s,r,20)
        require(result['logical']['F']==3600 and result['logical']['M']==1500 and
                20<=result['logical']['E']<=300 and r['status']=='completed','schedule')
        trace=replay_controller(e,s,policy)
        independent=independently_measure(e,result,trace)
        require(trace['initial_hv']==result['initial_hv'] and
                trace['rounds'][-1]['ticks']==result['ticks'] and
                sum(z['hits'] for z in trace['rounds'])+independent['initial_feasible_count']
                    ==independent['feasible_count'],'trace_reconciliation')
        summary=dict(**result,**stamp,diagnostics=transfer_profile(e,s),
                     ledger_sha256=ledger_digest,trace_sha256=fingerprint(trace),
                     parameters_sha256=model_digest(s),independent=independent,
                     cpu_s=compute_charges(e.db),operations=trace['operations'],
                     forecast_calls=trace['forecast_calls'],forecast_points=trace['forecast_points'],
                     decision_sha256=trace['decision_sha256'],formal_sample=False,generation_requests=0)
    return summary,trace


def read_cell(folder, release, task, policy, *, deep):
    require(folder.name==task['task_id'] and folder.resolve()==folder and not
            (folder/'unresolved.json').exists(),'unresolved_task')
    stamp=identity(release,task,policy)
    require(load(folder/'ticket.json')==stamp,'ticket')
    receipt=load(folder/'seal.json')
    require(receipt['task_id']==task['task_id'] and receipt['release_sha256']==fingerprint(release)
            and receipt['summary_sha256']==file_digest(folder/'summary.json')
            and receipt['trace_file_sha256']==file_digest(folder/'trace.json'),'sealed_files')
    result,trace=load(folder/'summary.json'),load(folder/'trace.json')
    require(all(result[k]==v for k,v in stamp.items()) and result['trace_sha256']==fingerprint(trace)
            and result['status']=='completed' and result['replay_verified'] is True and
            result['ledger_sha256']==receipt['ledger_sha256'],'sealed_summary')
    if deep:
        require((result,trace)==examine(folder,stamp,policy,receipt['ledger_sha256']),'deep_readback')
    else:
        require(receipt['ledger_sha256']==file_digest(folder/'ledger.sqlite'),'ledger_digest')
    return result,trace,receipt


def run_cell(folder, release, task, policy):
    started=time.monotonic()
    require(release['host']==host_stamp(),'runtime_drift')
    stamp=identity(release,task,policy)
    require(folder.resolve()==folder and folder.name==task['task_id'] and
            folder.is_relative_to(ROOT/'artifacts/graded'),'task_path')
    folder.mkdir(exist_ok=False)
    write_once(folder/'ticket.json',stamp)
    balance=None
    phase='init'
    status='unresolved'
    try:
        e=Executor(folder,backend(task),task['budgets'])
        try:
            models=Surrogates(e,stamp['training_seed'])
            e.initialize(initial_points(task['seed']))
            phase='run'
            runner=Runner(e,models,stamp,task['seed'],aware=False)
            result=runner.run(policy)
            if result['status']!='completed':
                status=result['status']
                raise ValueError('uncertified_solver_result')
            phase='terminal'
        finally:
            try:
                balance=status_snapshot(e)
            finally:
                e.close()
        phase='readback'
        digest=file_digest(folder/'ledger.sqlite')
        summary,trace=examine(folder,stamp,policy,digest)
        require(release['host']==host_stamp(),'source_changed')
        write_once(folder/'trace.json',trace)
        write_once(folder/'summary.json',summary)
        receipt=dict(task_id=task['task_id'],release_sha256=fingerprint(release),
                     ledger_sha256=digest,summary_sha256=file_digest(folder/'summary.json'),
                     trace_file_sha256=file_digest(folder/'trace.json'),elapsed_s=time.monotonic()-started)
        write_once(folder/'seal.json',receipt)
        return dict(task_id=task['task_id'],status='sealed',ticks=summary['ticks'],
                    fits=summary['fits'],elapsed_s=round(receipt['elapsed_s'],2))
    except Exception as exc:
        write_once(folder/'unresolved.json',dict(phase=phase,exception=type(exc).__name__,
                                                status=status,task=task,accounting=balance))
        raise
