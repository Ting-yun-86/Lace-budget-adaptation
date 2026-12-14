"""Full synthetic product test. No benchmark or model API is accessed."""
import argparse
import json
import os
import re
import subprocess
import sys

from design.graded_controller import GradedController
from design.graded_sampling import initial_points, stream_seed
from scripts.certify_m3 import Synthetic
from scripts.check_m3_gate1 import write_once
from scripts.eng_panel import PLAN, ROOT
from scripts.graded_audit import compute_charges, independently_measure, model_digest
from scripts.engine_audit import certified_summary, file_digest, require
from scripts.graded_replay import replay_controller
from scripts.read_sealed import open_sealed
from src.m1 import Executor, fingerprint
from src.m2 import Surrogates
from src.m3_runner import Runner

FAULTS = ('activation','m64','e','stop','sealed')
CAP = dict(F=3600,M=1500,E=300)
SEED = 73
DIRECTORY = ROOT/'artifacts/graded/20261214'


def control():
    return GradedController(json.loads((PLAN/'protocol.json').read_bytes()),SEED,
                            'G11',role='synthetic')


def fault_at(window, cmd, t):
    if window=='activation':
        return cmd['type']=='ACTIVATE' and t==1
    if window=='m64':
        return cmd.get('group')=='M' and len(cmd.get('points',()))==64
    if window=='e':
        return cmd['type']=='EVALUATE' and cmd['group']=='E' and t>=3
    return window=='stop' and cmd['type']=='STOP'


def worker(folder, window):
    require(not (folder/'report.json').exists(), 'sealed_test_exists')
    policy = control()
    engine = Executor(folder,Synthetic(),CAP)
    try:
        models = Surrogates(engine,stream_seed(SEED,'training'))
        engine.initialize(initial_points(SEED))
        run = Runner(engine,models,dict(role='synthetic-window-load',controller=policy.source),SEED)

        def crash(stage):
            if stage=='service_committed' and window in FAULTS[:-1]:
                last = run.get('checkpoint')
                seq = last['seq']+1
                body, = run.db.execute('SELECT body FROM m3_pending WHERE seq=?',(seq,)).fetchone()
                if fault_at(window,json.loads(body)['command'],last['memory']['t']):
                    print('injected',window,seq,flush=True)
                    os._exit(73)

        outcome = run.run(policy,crash)
        require(outcome['status']=='completed', 'synthetic_fault')
        if window=='sealed':
            print('injected',window,run.get('checkpoint')['seq'],flush=True)
            os._exit(73)
        require(window=='finish','missed_window')
        report = certified_summary(engine,models,outcome,20)
        report.update(role='synthetic-only',windows=run.attempt_id,policy=policy.source)
        write_once(folder/'report.json',report)
        print('sealed',folder.name,run.attempt_id,flush=True)
    finally:
        engine.close()


def trajectory(engine, models, outcome, policy):
    result = certified_summary(engine,models,outcome,20)
    trace = replay_controller(engine,models,policy)
    db = engine.db
    # Independent training times change registry IDs. Compare every learned
    # parameter, preprocessing value and snapshot, excluding only elapsed CPU.
    forecasts = list(db.execute('SELECT * FROM m3_predictions ORDER BY seq,n'))
    require(result['logical']==CAP and result['ticks']==3000, 'load_accounting')
    details = dict(cpu_s=compute_charges(db),training_s=result['training_s'],
                   independent=independently_measure(engine,result,trace))
    return details,dict(logical=CAP,ticks=result['ticks'],decisions=trace['operations'],
                forecast_calls=trace['forecast_calls'],forecast_points=trace['forecast_points'],
                fits=result['fits'],rounds=len(trace['rounds']),policy=policy.source,
                forecasts_sha256=fingerprint(forecasts),parameters_sha256=model_digest(models),
                rounds_sha256=fingerprint(trace['rounds']),decision_sha256=trace['decision_sha256'],
                archive_sha256=result['archive_sha256'],curve_sha256=result['curve_sha256'])


def compare(folders):
    answer = None
    runs = []
    for folder in folders:
        with open_sealed(folder) as (engine,models,outcome):
            require(engine.spec==Synthetic.spec,'wrong_backend')
            details,current = trajectory(engine,models,outcome,control())
            if answer is not None:
                require(current==answer,'synthetic_restart_diverged')
            answer = current
            n, = engine.db.execute('SELECT count(*) FROM m3_attempts').fetchone()
            runs.append(dict(attempts=n,ledger_sha256=file_digest(folder/'ledger.sqlite'),**details))
    require(len(runs)>=2 and any(r['attempts']==1 for r in runs) and
            any(r['attempts']>1 for r in runs),'missing_comparison')
    return dict(status='passed',role='synthetic-only',seed=SEED,common=answer,runs=runs)


def directory(name):
    require(re.fullmatch(r'load-pil[0-9]{2,4}',name) is not None,'name')
    folder = DIRECTORY/name
    require(folder.resolve()==folder,'redirected_folder')
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--check',nargs='+',metavar='NAME')
    group.add_argument('--run',metavar='NEW_NAME')
    group.add_argument('--plain',metavar='NEW_NAME')
    group.add_argument('--worker',nargs=2,help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        name,window = args.worker
        require(window in FAULTS+('finish',),'window')
        return worker(directory(name),window)
    if args.check:
        return print(json.dumps(compare([directory(x) for x in args.check])))
    folder = directory(args.run or args.plain)
    folder.mkdir(parents=True,exist_ok=False)
    if args.plain:
        return worker(folder,'finish')
    for point in (*FAULTS,'finish'):
        code = subprocess.call([sys.executable,'-B','-m','scripts.graded_recovery',
                                '--worker',args.run,point],cwd=ROOT)
        require(code==(0 if point=='finish' else 73),'unexpected_worker_exit')


if __name__=='__main__':
    main()
