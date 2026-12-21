"""Two local synthetic pressure switches. Never opens a development problem."""
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path

from design import graded_pressure_timing as policy
from design.proposal_space import SEEDS, encode
from scripts import graded_timing_flow as checks, graded_equal_receipts as receipts
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import file_digest
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_public import PLAN, ROOT, need
from src.m1 import fingerprint


HOME = ROOT/'artifacts/graded/20261221/GT-smoke-v1'
FILES = (Path(__file__), Path(policy.__file__), Path(checks.__file__),
         Path(receipts.__file__), ROOT/'design/graded_equal_cost.py')
CASES = [('empty', 'late', 921), ('mixed', 'early', 922)]


def work(case):
    label, mode, seed = case
    path = PLAN/'protocol.json'
    rule = policy.PressureTiming(load(path), seed, encode(SEEDS[1]), mode, role='synthetic')
    release = dict(host=host_stamp(), roles=['synthetic'], formal_sample=False,
                   protocol_sha256=file_digest(path))
    task = dict(task_id='GT-synthetic-'+label, role='synthetic', group='frozen', seed=seed,
                controller=rule.source, problem=label, mode=mode, budgets=BUDGETS)
    folder = HOME/task['task_id']
    run_cell(folder, release, task, rule)
    r, tr, seal = read_cell(folder, release, task, rule, deep=True)
    paid, err = receipts.paid_points(folder, r, seal)
    flow = checks.flow(tr, mode, paid)
    need(len(paid) == 3 and err <= 1e-12 and r['fits'] == 20 and
         0 < flow['early_rounds'] < 20 and (flow['active_late'] > 0) == (mode == 'late')
         and (tr['rounds'][0]['rho'][0] > 0) == (mode == 'early')
         and r['generation_requests'] == 0 and not r['formal_sample'], 'synthetic_switch')
    return dict(fixture=label, mode=mode, points=len(paid), seal=fingerprint(seal))


def evidence():
    return {p.name: file_digest(p) for p in FILES}


def verified():
    record = load(HOME/'verified.json')
    need(record['files'] == evidence() and len(record['results']) == 2, 'smoke_source')
    for row, (label, mode, _) in zip(record['results'], CASES, strict=True):
        folder = HOME/('GT-synthetic-'+label)
        seal = load(folder/'seal.json')
        need(row == dict(fixture=label, mode=mode, points=3, seal=fingerprint(seal)) and
             not (folder/'unresolved.json').exists() and seal['task_id'] == folder.name and
             all(file_digest(folder/name) == seal[key] for name, key in
                 [('ledger.sqlite','ledger_sha256'), ('summary.json','summary_sha256'),
                  ('trace.json','trace_file_sha256')]), 'smoke_drift')
    return fingerprint(record)


if __name__ == '__main__':
    files = evidence()
    HOME.mkdir(exist_ok=False, parents=True)
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context('spawn')) as pool:
        results = list(pool.map(work, CASES))
    need(files == evidence(), 'smoke_changed')
    write_once(HOME/'verified.json', dict(files=files, results=results))
    print(json.dumps(dict(verified=bool(verified()), synthetic=2, paid_points=6)))
