"""Separate local ablations of fixed development rules. No proposal or test dispatch."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path

from design import graded_knockout as controller, proposal_space as space
from design.graded_bridge import rule_id
from scripts import graded_cross_panel as fx, graded_knockout as study
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import file_digest
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_public import need
from scripts.graded_report import save, table, summary_rounds
from src.m1 import fingerprint

HOME=study.ROOT/'artifacts/graded/20261220/KO-v1-20261220'
OUT=HOME.parent/'knockout-v1-summary'


def baseline(cfg):
    prev=load(fx.HOME/'decision.json')
    rel=load(fx.HOME/'release.json')
    rules=fx.frozen(fx.study.config())
    need(prev==load(fx.study.PUBLIC/'summary.json')['decision'] and
         fingerprint(prev)==cfg['source_decision'] and fingerprint(rel)==prev['release_sha256']
         and rel==fx.release_for(prev['source_sha'],fx.study.config(),rules),'FX_source')
    tickets=fx.schedule(rules)
    seals={t['task_id']:load(fx.HOME/t['task_id']/'seal.json') for t,_ in tickets}
    need(fingerprint(list(seals.values()))==prev['receipts_sha256'],'original_seals')
    return rules,rel,{t['task_id']:(t,p,seals[t['task_id']]) for t,p in tickets if t['arm'] in study.ARMS}


def schedule(jobs,rules):
    protocol=load(fx.PROTOCOL)
    entries=[]
    for job in jobs:
        r=rules[job['arm']]
        policy=controller.Ablation(protocol,job['seed'],space.encode(r),job['variant'])
        # First-change predictions stay in the audit schedule, not the policy inputs.
        task={k:v for k,v in job.items() if k not in ('first_t','first_stage')}
        task.update(role='development',group='frozen',budgets=BUDGETS.copy(),
                    controller=policy.source,rule=rule_id(r),parent=None)
        entries.append((task,policy))
    return entries


def release_for(sha,cfg,entries):
    files=(Path(__file__),Path(study.__file__),Path(controller.__file__),Path(fx.__file__),
           study.ROOT/'scripts/graded_cross_mechanisms.py',study.ROOT/'scripts/graded_report.py',
           study.ROOT/'scripts/graded_cross.py',study.CFG)
    return dict(id=cfg['id'],source_sha=sha,host=host_stamp(),roles=['development'],
              config_sha256=fingerprint(cfg),protocol_sha256=file_digest(fx.PROTOCOL),
              source_decision=cfg['source_decision'],generation_requests=0,
              formal_sample=False,formal_test_released=False,
              files={f.relative_to(study.ROOT).as_posix():file_digest(f) for f in files},
              count=len(entries),tasks_sha256=fingerprint([t for t,_ in entries]))


def execute(release,task,policy):
    return run_cell(HOME/task['task_id'],release,task,policy)


def compare(left,right,expected):
    """Match the common prefix and first different purchase, in M then E order."""
    need(left['initial_hv']==right['initial_hv'] and
         len(left['rounds'])==len(right['rounds'])==20,'paired_initial')
    split=(None,None,None)
    for t,(a,b) in enumerate(zip(left['rounds'],right['rounds'],strict=True),1):
        need(a['t']==b['t']==t and all(a[k]==b[k] for k in
             ('wait_before','generation','m_leaf','e_leaf')),'common_history')
        for stage,key in [('M','m_ids'),('E','e_ids')]:
            x,y=a[key],b[key]
            if x!=y:
                need(len(x)==len(y)==len(set(x))==len(set(y)) and set(x)!=set(y),'changed_set')
                split=(t,stage,len(set(y)-set(x)))
                break
            if key=='m_ids':
                need(a['m_pass']==b['m_pass'] and a['balance']==b['balance'],'same_eligibility')
        if split[0] is not None:
            break
        need(all(a[k]==b[k] for k in ('ticks','feasible','raw_hv','hits','archive_size')),
             'same_outcome')
    need(split[:2]==(expected['first_t'],expected['first_stage']),'first_divergence')
    return split[2]


def inspect(release,task,policy,original,control,job):
    r,tr,seal=read_cell(HOME/task['task_id'],release,task,policy,deep=True)
    on,base_policy,receipt=control
    # The original ledgers have already completed two full replays. Rebind
    # each to those receipts and check its bytes before comparing prefixes.
    q,trace,auth=read_cell(fx.HOME/on['task_id'],original,on,base_policy,deep=False)
    need(auth==receipt and q['training_seed']==r['training_seed'] and
         q['initial_design']==r['initial_design'] and all(task[k]==on[k] for k in
         ('problem','seed','rule','arm','budgets')),'pair_identity')
    need(r['fits']==20 and r['generation_requests']==0 and r['ticks']<=3000 and
         r['formal_sample'] is False and tr['probe'] is None,'scope')
    switches=compare(trace,tr,job)
    curve=summary_rounds(task,tr)
    if task['variant']=='P0':
        need(all(x['rho']==0 for x in curve),'pressure_active')
    cell=dict(task_id=task['task_id'],problem=task['problem'],seed=task['seed'],arm=task['arm'],
              F=r['logical']['F'],M=r['logical']['M'],E=r['logical']['E'],C=r['C'],fits=r['fits'],
              m_pass=sum(x['new_m_pass'] for x in curve),strict=sum(x['strict'] for x in curve),
              e_hit=sum(x['e_hit'] for x in curve),initial_hv=r['initial_hv'],
              feasible=r['independent']['feasible_count'],first_feasible_C=r['first_feasible_C'],
              raw_hv=r['raw_hv'],U=r['raw_hv']/4,training_s=r['training_s'])
    saved={cp['C']:cp['HV'] for cp in r['checkpoints']}
    for c in study.base.COSTS:
        cell['hv_at_C%d'%c]=saved[c]
    cell.update(elapsed_s=seal['elapsed_s'],max_hv_error=r['independent']['max_hv_abs_error'],
                base_id=task['base_id'],variant=task['variant'],first_stage=job['first_stage'],
                first_t=job['first_t'],replaced=switches)
    return cell,seal


def advance(release,entries):
    need(not (HOME/'decision.json').exists(),'already_closed')
    jobs=fx.pending_jobs(entries,HOME)
    for t,p in entries:
        if (HOME/t['task_id']).exists():
            read_cell(HOME/t['task_id'],release,t,p,deep=False)
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        for batch in fx.batches(jobs,3):
            need(fx.source()==release['source_sha'] and release==load(HOME/'release.json'),'drift')
            print('START',*[t['task_id'] for t,_ in batch],flush=True)
            runs=[pool.submit(execute,release,t,p) for t,p in batch]
            for f in runs:
                print('SEALED',f.result()['task_id'],flush=True)
    need(not fx.pending_jobs(entries,HOME),'incomplete')
    print('ALL SEALED',len(entries),flush=True)


def audit(release,entries,original,controls):
    need(not fx.pending_jobs(entries,HOME),'incomplete')
    cfg,jobs,baseline_rows=study.design()
    expected={j['task_id']:j for j in jobs}
    cells,seals=[],[]
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        for batch in fx.batches(entries,3):
            checks=[pool.submit(inspect,release,t,p,original,controls[t['base_id']],
                                expected[t['task_id']]) for t,p in batch]
            for f in checks:
                c,s=f.result()
                cells.append(c)
                seals.append(s)
                print('CHECKED',c['task_id'],flush=True)
    ids={s['ledger_sha256'] for s in seals}
    need(len(ids)==len(entries) and not ids.intersection(s['ledger_sha256']
         for _,_,s in controls.values()),'distinct_cold_starts')
    stats=study.analyze(cells,jobs,baseline_rows,cfg['groups'])
    d=dict(id=release['id'],role='development',source_sha=release['source_sha'],
           source_decision=release['source_decision'],release_sha256=fingerprint(release),
           receipts_sha256=fingerprint(seals),analysis_sha256=fingerprint(stats),
           cells_sha256=fingerprint(cells),completed=len(cells),unresolved=0,formal_sample=False,
           formal_blocks=0,formal_test_released=False,generation_requests=0,
           **{k:sum(r[k] for r in cells) for k in ('F','M','E','C','fits')})
    need(d['C']<=600*len(entries) and d['M']+5*d['E']==5*d['C'] and
         release==release_for(release['source_sha'],cfg,entries) and release==load(HOME/'release.json'),
         'cost_or_host')
    path=HOME/'decision.json'
    if path.exists():
        need(load(path)==d,'audit_mismatch')
    else:
        write_once(path,d)
    OUT.mkdir(exist_ok=True)
    save(OUT/'cells.csv',table(cells))
    save(OUT/'summary.json',json.dumps(dict(decision=d,analysis=stats,
         config_sha256=release['config_sha256']),indent=2,allow_nan=False)+'\n')
    print('AUDITED',json.dumps(study.verify(OUT)),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    for flag in ('check','issue','advance','audit'):
        mode.add_argument('--'+flag,action='store_true')
    args=p.parse_args()
    cfg,jobs,_=study.design()
    rules,original,controls=baseline(cfg)
    entries=schedule(jobs,rules)
    need(entries and HOME.resolve()==HOME and OUT.resolve()==OUT,'scope')
    if args.check:
        print(json.dumps(dict(ready=True,solves=len(entries),generation_requests=0,
                              released=(HOME/'release.json').exists())))
        return
    if args.issue:
        need(not HOME.exists() and not OUT.exists(),'directory_exists')
        release=release_for(fx.source(),cfg,entries)
        HOME.mkdir(parents=True,exist_ok=False)
        write_once(HOME/'release.json',release)
        print('ISSUED',cfg['id'],release['source_sha'],flush=True)
        return
    rel=load(HOME/'release.json')
    need(release_for(rel['source_sha'],cfg,entries)==rel,'release_drift')
    if args.advance:
        need(fx.source()==rel['source_sha'],'source_changed')
        advance(rel,entries)
    else:
        audit(rel,entries,original,controls)


if __name__=='__main__':
    main()
