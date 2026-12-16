"""Run two extra synthetic cells using exactly the graded execution path."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import re

from design.graded_controller import GradedController
from design.proposal_space import SEEDS, encode
from scripts.check_m3_gate1 import write_once
from scripts.eng_panel import ROOT, PLAN
from scripts.engine_audit import file_digest, require
from scripts.graded_cell import BUDGETS, host_stamp, load, run_cell, read_cell


def fixture(which):
    protocol=load(PLAN/'protocol.json')
    if which=='mixed':
        parent=SEEDS[1]
        child=parent|dict(M=[2,1,1,2,2,0])
        policy=GradedController(protocol,75,'frozen',role='synthetic',
                                parent=encode(parent),frozen=encode(child))
    else:
        policy=GradedController(protocol,74,'G00',role='synthetic')
    task=dict(task_id='SYN-'+which,seed=policy.seed,problem=which,budgets=BUDGETS,
              role='synthetic',group=policy.arm,controller=policy.source)
    release=dict(host=host_stamp(),formal_sample=False,roles=['synthetic'],
                 protocol_sha256=file_digest(PLAN/'protocol.json'))
    return task,release,policy


def work(root, which):
    task,release,policy=fixture(which)
    folder=root/task['task_id']
    stats=run_cell(folder,release,task,policy)
    summary,trace,receipt=read_cell(folder,release,task,policy,deep=True)
    try:
        run_cell(folder,release,task,policy)
    except FileExistsError:
        pass
    else:
        raise ValueError('duplicate_run')
    require(file_digest(folder/'ledger.sqlite')==receipt['ledger_sha256'],'duplicate_write')
    for key,value in [('seed',3101),('controller','0'*64)]:
        try:
            read_cell(folder,release,task|{key:value},policy,deep=False)
        except ValueError as exc:
            require(str(exc) in ('controller_task','controller_role'),'wrong_rejection')
        else:
            raise ValueError('unbound_identity')
    if which=='empty':
        require(summary['raw_hv']==0 and summary['logical']['E']==20 and
                summary['first_feasible_C'] is None and all(
                    r['shadow_e']==r['e_ids']==[] for r in trace['rounds']),'empty_queue')
    else:
        require(trace['probe'] is not None and trace['probe']['stage']=='M','ineffective_fixture')
    return stats|dict(replay=True,logical=summary['logical'],duplicate_blocked=True,
                      controller=policy.source,first_swap=trace['probe']['t'] if trace['probe'] else None,
                      ledger_sha256=receipt['ledger_sha256'],wrong_identity_blocked=True,
                      independent=summary['independent'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('new_id')
    arg=parser.parse_args()
    require(re.fullmatch(r'smoke-[0-9]{2,4}',arg.new_id),'fixture_id')
    root=ROOT/'artifacts/graded/20261214'/arg.new_id
    root.mkdir(parents=True,exist_ok=False)
    with ProcessPoolExecutor(max_workers=2,mp_context=get_context('spawn')) as pool:
        jobs=[pool.submit(work,root,w) for w in ('empty','mixed')]
        checks=[job.result() for job in jobs]
    write_once(root/'summary.json',dict(role='synthetic',formal_sample=False,results=checks,
                                        generation_requests=0,benchmark_solves=0))
    print('synthetic readback passed',[(r['task_id'],r['ticks']) for r in checks])
