"""Isolated synthetic empty-queue and mixed-queue execution before EC issuance."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import json
from pathlib import Path

from design.graded_equal_cost import EqualCost
from design.proposal_space import SEEDS,encode
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import file_digest
from scripts.graded_cell import BUDGETS,host_stamp,load,read_cell,run_cell
from scripts.graded_public import PLAN,ROOT,need
from scripts.graded_equal_receipts import paid_points,validate_rounds
from src.m1 import fingerprint

# Preserve the unfinished v1 mixed fixture. These are synthetic fixtures only.
HOME=ROOT/'artifacts/graded/20261220/EC-smoke-v2'
FILES=(Path(__file__),ROOT/'design/graded_equal_cost.py',ROOT/'scripts/graded_equal_receipts.py')


def work(label):
    on=label=='mixed'
    seed=919 if on else 918
    policy=EqualCost(load(PLAN/'protocol.json'),seed,encode(SEEDS[1]),on,role='synthetic')
    release=dict(host=host_stamp(),roles=['synthetic'],formal_sample=False,
                 protocol_sha256=file_digest(PLAN/'protocol.json'))
    task=dict(task_id='EC-synthetic-'+label,role='synthetic',group='frozen',seed=seed,
              controller=policy.source,problem=label,budgets=BUDGETS)
    folder=HOME/task['task_id']
    run_cell(folder,release,task,policy)
    r,tr,receipt=read_cell(folder,release,task,policy,deep=True)
    points,error=paid_points(folder,r,receipt)
    flow=validate_rounds(tr,on)
    need(r['generation_requests']==0 and r['fits']==20 and not r['formal_sample'] and
         (label!='empty' or r['logical']['E']==20 and r['C']==320 and not r['raw_hv']) and
         (label!='mixed' or r['logical']['E']>20 and r['C']>320),
         'smoke')
    return dict(fixture=label,verified=True,C=r['C'],measurements=len(points),
                queues=flow,max_error=error,receipt=fingerprint(receipt))


def verified():
    record=load(HOME/'verified.json')
    need(record['files']=={f.name:file_digest(f) for f in FILES}
         and record['generation_requests']==0 and record['benchmark_solves']==0
         and [r['fixture'] for r in record['results']]==['empty','mixed'],'synthetic_setup')
    for row in record['results']:
        folder=HOME/('EC-synthetic-'+row['fixture'])
        receipt=load(folder/'seal.json')
        need(row['measurements']==3 and row['verified'] is True and row['receipt']==fingerprint(receipt)
             and not (folder/'unresolved.json').exists()
             and receipt['task_id']==folder.name
             and receipt['ledger_sha256']==file_digest(folder/'ledger.sqlite')
             and receipt['summary_sha256']==file_digest(folder/'summary.json')
             and receipt['trace_file_sha256']==file_digest(folder/'trace.json'),
             'synthetic_evidence')
    return fingerprint(record)


if __name__=='__main__':
    HOME.mkdir(exist_ok=False,parents=True)
    with ProcessPoolExecutor(max_workers=2,mp_context=get_context('spawn')) as p:
        results=list(p.map(work,['empty','mixed']))
    write_once(HOME/'verified.json',dict(generation_requests=0,benchmark_solves=0,
               files={f.name:file_digest(f) for f in FILES},results=results))
    print(json.dumps(dict(verified=bool(verified()),fixtures=[r['fixture'] for r in results],
                           paid_observations=sum(r['measurements'] for r in results))))
