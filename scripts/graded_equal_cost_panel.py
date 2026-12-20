"""Local-only exact-cost development study. No search, generation, or tests on unseen cases."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path

from design import graded_equal_cost as controller, proposal_space as space
from design.graded_bridge import rule_id
from scripts import graded_cross_panel as fx, graded_equal_cost as study
from scripts import graded_knockout_panel as prior
from scripts import graded_equal_cost_smoke as smoke
from scripts import graded_equal_receipts as receipts
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import file_digest
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_public import need
from scripts.graded_report import save, table
from src.m1 import fingerprint

HOME=study.ROOT/'artifacts/graded/20261220/EC-v1-20261220'
OUT=HOME.parent/'equal-cost-v1-summary'


def inputs(cfg):
    original=load(prior.HOME/'decision.json')
    need(original==load(study.ko.PUBLIC/'summary.json')['decision'] and
         original['analysis_sha256']==cfg['source_ko_analysis'] and
         original['release_sha256']==fingerprint(load(prior.HOME/'release.json')) and
         original['generation_requests']==0 and original['completed']==80,'signed_KO')
    rules,_,_=prior.baseline(study.ko.design()[0])
    return rules


def schedule(rules):
    protocol=load(fx.PROTOCOL)
    entries=[]
    for name,p,s,a,on in study.tasks():
        policy=controller.EqualCost(protocol,s,space.encode(rules[a]),on)
        task=dict(task_id=name,role='development',group='frozen',budgets=BUDGETS.copy(),
                  controller=policy.source,problem=p,seed=s,arm=a,pressure=on,
                  rule=rule_id(rules[a]),parent=None)
        entries.append((task,policy))
    return entries


def release_for(sha,cfg,entries):
    files=(Path(__file__),Path(study.__file__),Path(controller.__file__),Path(fx.__file__),
           Path(prior.__file__),Path(smoke.__file__),Path(receipts.__file__),
           study.ROOT/'scripts/graded_report.py',study.CFG)
    return dict(id=cfg['id'],source_sha=sha,host=host_stamp(),roles=['development'],
              config_sha256=fingerprint(cfg),protocol_sha256=file_digest(fx.PROTOCOL),
              source_ko_analysis=cfg['source_ko_analysis'],generation_requests=0,
              formal_sample=False,formal_test_released=False,synthetic_sha256=smoke.verified(),
              files={f.relative_to(study.ROOT).as_posix():file_digest(f) for f in files},
              count=len(entries),tasks_sha256=fingerprint([t for t,_ in entries]))


def execute(release,task,policy):
    return run_cell(HOME/task['task_id'],release,task,policy)


def inspect(release,task,policy):
    folder=HOME/task['task_id']
    r,tr,seal=read_cell(folder,release,task,policy,deep=True)
    need(r['fits']==20 and r['generation_requests']==0 and r['ticks']<=3000 and
         r['formal_sample'] is False and tr['probe'] is None,'scope')
    flow=receipts.validate_rounds(tr,task['pressure'])
    paid,err=receipts.paid_points(folder,r,seal)
    ind=r['independent']
    cell={k:task[k] for k in study.FIELDS[:5]}
    cell.update(F=r['logical']['F'],M=r['logical']['M'],E=r['logical']['E'],C=r['C'],fits=r['fits'],
                **flow,initial_feasible=ind['initial_feasible_count'],initial_hv=r['initial_hv'],
                feasible=ind['feasible_count'],first_feasible_C=r['first_feasible_C'],
                U=r['raw_hv']/4,raw_hv=r['raw_hv'],elapsed_s=seal['elapsed_s'],
                training_s=r['training_s'],max_hv_error=max(err,ind['max_hv_abs_error']))
    for c in study.TARGETS:
        for k in study.SCOPE:
            cell[f'{k}_C{c}']=paid[c][k]
    return cell,tr,seal,(r['initial_design'],r['training_seed'],r['initial_hv'],
                         ind['initial_feasible_count'])


def divergence(on,off):
    """Check the shared history before the first changed M purchase."""
    def ids(trace):
        return [(tuple(z['m_ids']),tuple(z['e_ids'])) for z in trace['rounds']]
    t,n=fx.first_change(ids(on),ids(off),'M')
    expected=dict(first_t=t,first_stage=None if t is None else 'M')
    need(prior.compare(on,off,expected)==n,'changed_count')
    if t is not None:
        need(on['rounds'][t-1]['rho'][0]>0 and off['rounds'][t-1]['rho']==[0,1],
             'inactive_switch')
    return t,n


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


def audit(release,entries):
    need(not fx.pending_jobs(entries,HOME),'incomplete')
    cfg=study.config()
    cells,seals,edges=[],[],[]
    paths,starts={},{}
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        for batch in fx.batches(entries,3):
            checks=[pool.submit(inspect,release,t,p) for t,p in batch]
            for f in checks:
                c,path,s,init=f.result()
                cells.append(c)
                seals.append(s)
                key=c['problem'],c['seed']
                need(starts.setdefault(key,init)==init,'initial_pairing')
                paths[key[0],key[1],c['arm'],c['pressure']]=path
                print('CHECKED',c['task_id'],flush=True)
    need(len(starts)==24 and len({s['ledger_sha256'] for s in seals})==len(entries)==96,
         'distinct_cold_starts')
    for p,s in study.grid():
        for a in study.ARMS:
            t,n=divergence(paths[p,s,a,True],paths[p,s,a,False])
            edges.append(dict(problem=p,seed=s,arm=a,first_t=t,replaced=n))
    pairs,stats=study.analysis(cells,edges)
    d=dict(id=release['id'],role='development',source_sha=release['source_sha'],
           source_ko_analysis=release['source_ko_analysis'],release_sha256=fingerprint(release),
           receipts_sha256=fingerprint(seals),analysis_sha256=fingerprint(stats),
           completed=len(cells),unresolved=0,formal_sample=False,formal_blocks=0,
           formal_test_released=False,generation_requests=0,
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
    data=dict(cells=cells,edges=edges,paired=pairs)
    for name,rows in data.items():
        save(OUT/(name+'.csv'),table(rows))
    summary=dict(decision=d,analysis=stats,config_sha256=release['config_sha256'],
                 tables={k:fingerprint(v) for k,v in data.items()})
    save(OUT/'summary.json',json.dumps(summary,indent=2,allow_nan=False)+'\n')
    print('AUDITED',json.dumps(study.verify(OUT)),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    for flag in ('check','issue','advance','audit'):
        mode.add_argument('--'+flag,action='store_true')
    args=p.parse_args()
    cfg=study.config()
    entries=schedule(inputs(cfg))
    need(len(entries)==cfg['max_solves'] and HOME.resolve()==HOME and OUT.resolve()==OUT,'scope')
    if args.check:
        smoke.verified()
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
        audit(rel,entries)


if __name__=='__main__':
    main()
