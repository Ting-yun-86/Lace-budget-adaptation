"""Fixed development crossover. No submit, training of GPT, or rule search.

--check is read only. --issue binds an unused directory to a clean synced
commit. --advance schedules only missing directories. --audit independently
replays all 64 sealed tasks before the first score comparison or export.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path
import subprocess

from design import proposal_space as space, rehearsal
from design.graded_bridge import rule_id
from design.graded_controller import GradedController
from scripts import graded_cross as study
from scripts.check_m3_gate1 import clean_revision, write_once
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_public import need, read_table
from scripts.graded_report import save, summary_rounds, table
from scripts.engine_audit import file_digest
from src.m1 import fingerprint

ROOT=study.ROOT
HOME=ROOT/'artifacts/graded/20261219/FX-v1-20261219'
OUT=HOME.parent/'cross-v1-summary'
PROTOCOL=study.PLAN/'protocol.json'


def cross(s,g):
    sources={'S':s,'G':g}
    out={a:dict(M=sources[a[0]]['M'],E=sources[a[1]]['E']) for a in study.ARMS}
    need(len({space.encode(r) for r in out.values()})==4 and
         out['SS']==s and out['GG']==g,'distinct_components')
    return out


def frozen(cfg):
    # This imports the local receipt decoder only. Never reconstruct a prompt,
    # read a credential, select a different winner or issue a generation call.
    from scripts.rehearsal_api import read_slot
    from scripts.rehearsal_neighborhood import HOME as old
    prev=load(study.PRIOR/'summary.json')['decision']
    need(load(old/'decision.json')==prev and prev['verdict']['passed'] and
         fingerprint(prev)==cfg['source_decision'] and prev['generation_requests']==6
         and prev['release_sha256']==fingerprint(load(old/'release.json')),'prior_decision')
    path=ROOT/'configs/graded/rehearsal-v1.json'
    need(file_digest(path)==load(old/'release.json')['config_sha256'],'prior_config')
    settings=load(path)
    receipts=[r for i in (1,2,3) for r in load(old/('proposals-%d.json'%i))['calls']]
    need(fingerprint(receipts)==prev['calls_sha256'],'receipt_chain')
    proposals=read_table(study.PRIOR/'proposals.csv')
    starts={rule_id(r):r for r in space.SEEDS}
    winners={}
    for arm,h in prev['winners'].items():
        q,=[x for x in proposals if x['arm']==arm and x['child_sha256']==h]
        need(q['generation']==1 and q['status']=='accepted' and q['parent_sha256'] in starts,
             'prior_winner')
        parent=starts[q['parent_sha256']]
        slot=q['slot']
        if arm=='mutation':
            payload=rehearsal.mutation(parent,settings['mutation_master_seed'],slot)
        else:
            need(arm=='gpt','unknown_arm')
            folder=old/('call-%02d'%slot)
            reserved=load(folder/'reserved.json')
            need(reserved['slot']==slot and reserved['release_sha256']==prev['release_sha256'],
                 'reservation')
            payload,usage,_,seal=read_slot(folder,reserved,settings)
            need(receipts[slot-1]==dict(slot=slot,usage=usage,seal_sha256=fingerprint(seal)),
                 'receipt')
        need(space.accept(parent,payload)==h,'winner_changed')
        winners[arm]=space.decode(payload)
    return cross(winners['mutation'],winners['gpt'])


def source():
    sha=clean_revision(ROOT)
    upstream=subprocess.check_output(['git','rev-parse','@{u}'],cwd=ROOT,text=True).strip()
    need(sha==upstream,'not_synced')
    return sha


def release_for(sha,cfg,rules):
    files=(Path(__file__),Path(study.__file__),ROOT/'scripts/graded_report.py',
           ROOT/'design/rehearsal.py',ROOT/'scripts/rehearsal_api.py')
    return dict(id=cfg['id'],source_sha=sha,host=host_stamp(),roles=['development'],
                config_sha256=fingerprint(cfg),protocol_sha256=file_digest(PROTOCOL),
                source_decision=cfg['source_decision'],generation_requests=0,
                formal_sample=False,formal_test_released=False,
                files={f.name:file_digest(f) for f in files},
                rules={a:rule_id(r) for a,r in rules.items()})


def schedule(rules):
    protocol=load(PROTOCOL)
    entries=[]
    for name,p,s,a in study.tasks():
        policy=GradedController(protocol,s,'frozen',role='development',frozen=space.encode(rules[a]))
        task=dict(task_id=name,role='development',group='frozen',budgets=BUDGETS.copy(),
                  controller=policy.source,problem=p,seed=s,arm=a,rule=rule_id(rules[a]),parent=None)
        entries.append((task,policy))
    return entries


def pending_jobs(entries,home):
    allowed={'release.json','decision.json','run_catalog.sqlite','run_catalog.sqlite-shm',
             'run_catalog.sqlite-wal'}|{t['task_id'] for t,_ in entries}
    need(all(f.name in allowed and not f.is_symlink() for f in home.iterdir()),'unlisted_path')
    pending=[]
    for t,policy in entries:
        folder=home/t['task_id']
        if not folder.exists():
            pending.append((t,policy))
            continue
        need(folder.is_dir() and not (folder/'unresolved.json').exists()
             and (folder/'seal.json').is_file(),'unresolved_'+t['task_id'])
    return pending


def execute(release,task,policy):
    return run_cell(HOME/task['task_id'],release,task,policy)


def check_one(release,task,policy,deep):
    r,tr,seal=read_cell(HOME/task['task_id'],release,task,policy,deep=deep)
    need(r['fits']==20 and r['generation_requests']==0 and r['ticks']<=3000 and
         r['formal_sample'] is False and tr['probe'] is None,'scope')
    curve=summary_rounds(task,tr)
    simple=[]
    for z in tr['rounds']:
        simple.append((tuple(z['m_ids']),tuple(z['e_ids'])))
    cell=dict(task_id=task['task_id'],problem=task['problem'],seed=task['seed'],arm=task['arm'],
              F=r['logical']['F'],M=r['logical']['M'],E=r['logical']['E'],C=r['C'],fits=r['fits'],
              m_pass=sum(x['new_m_pass'] for x in curve),strict=sum(x['strict'] for x in curve),
              e_hit=sum(x['e_hit'] for x in curve),initial_hv=r['initial_hv'],
              feasible=r['independent']['feasible_count'],first_feasible_C=r['first_feasible_C'],
              raw_hv=r['raw_hv'],U=rehearsal.utility(r),training_s=r['training_s'])
    saved={cp['C']:cp['HV'] for cp in r['checkpoints']}
    for c in study.COSTS:
        cell['hv_at_C%d'%c]=saved[c]
    cell.update(elapsed_s=seal['elapsed_s'],max_hv_error=r['independent']['max_hv_abs_error'])
    start=(r['initial_design'],r['initial_hv'],r['training_seed'])
    return cell,simple,seal,start


def first_change(left,right,stage):
    need(len(left)==len(right)==20 and stage in ('M','E'),'edge_coverage')
    for i,(x,y) in enumerate(zip(left,right,strict=True),1):
        for g,a,b in zip('ME',x,y,strict=True):
            if a!=b:
                need(g==stage and len(a)==len(b) and len(set(b)-set(a))>0,'different_prefix')
                return i,len(set(b)-set(a))
    return None,None


def batches(jobs,width):
    for i in range(0,len(jobs),width):
        yield jobs[i:i+width]


def advance(release,entries,width):
    need(not (HOME/'decision.json').exists(),'already_closed')
    jobs=pending_jobs(entries,HOME)
    for t,policy in entries:
        if (HOME/t['task_id']).exists():
            check_one(release,t,policy,False)
    with ProcessPoolExecutor(max_workers=width,mp_context=get_context('spawn')) as pool:
        for batch in batches(jobs,width):
            need(source()==release['source_sha'] and release==load(HOME/'release.json'),'drift')
            print('START',*[t['task_id'] for t,_ in batch],flush=True)
            futures=[pool.submit(execute,release,t,policy) for t,policy in batch]
            for f in futures:
                item=f.result()
                print('SEALED',item['task_id'],flush=True)
    need(not pending_jobs(entries,HOME),'incomplete')
    print('ALL SEALED',len(entries),flush=True)


def audit(release,entries,width):
    need(not pending_jobs(entries,HOME),'incomplete')
    cells,seals,edges=[],[],[]
    starts,paths={},{}
    with ProcessPoolExecutor(max_workers=width,mp_context=get_context('spawn')) as pool:
        for batch in batches(entries,width):
            futures=[pool.submit(check_one,release,t,p,True) for t,p in batch]
            for f in futures:
                cell,trace,seal,start=f.result()
                cells.append(cell)
                seals.append(seal)
                p,s=cell['problem'],cell['seed']
                need(starts.setdefault((p,s),start)==start,'initial_pairing')
                paths[p,s,cell['arm']]=trace
                print('CHECKED',cell['task_id'],flush=True)
    need(len(starts)==16 and len({r['ledger_sha256'] for r in seals})==64,'coverage')
    for p,s in study.grid():
        for a,b,g in study.EDGES:
            t,n=first_change(paths[p,s,a],paths[p,s,b],g)
            edges.append(dict(problem=p,seed=s,left=a,right=b,stage=g,first_t=t,replaced=n))
    pairs,stats=study.analysis(cells,edges)
    decision=dict(id=release['id'],role='development',source_sha=release['source_sha'],
                  source_decision=release['source_decision'],release_sha256=fingerprint(release),
                  receipts_sha256=fingerprint(seals),analysis_sha256=fingerprint(stats),
                  completed=len(cells),unresolved=0,formal_sample=False,formal_blocks=0,
                  formal_test_released=False,generation_requests=0,
                  **{k:sum(r[k] for r in cells) for k in ('F','M','E','C','fits')})
    need(decision['C']<=38400 and decision['M']+5*decision['E']==5*decision['C']
         and load(HOME/'release.json')==release and host_stamp()==release['host'],'cost_or_host')
    path=HOME/'decision.json'
    if path.exists():
        need(load(path)==decision,'audit_mismatch')
    else:
        write_once(path,decision)
    OUT.mkdir(exist_ok=True)
    data=dict(cells=cells,edges=edges,paired=pairs)
    for name,rows in data.items():
        save(OUT/(name+'.csv'),table(rows))
    summary=dict(decision=decision,analysis=stats,config_sha256=release['config_sha256'],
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
    rules=frozen(cfg)
    entries=schedule(rules)
    need(len(entries)==cfg['max_solves'] and HOME.resolve()==HOME and OUT.resolve()==OUT,'scope')
    if args.check:
        print(json.dumps(dict(ready=True,solves=len(entries),generation_requests=0,
                              distinct_rules=len(rules),released=(HOME/'release.json').exists())))
        return
    if args.issue:
        need(not HOME.exists() and not OUT.exists(),'directory_exists')
        sha=source()
        release=release_for(sha,cfg,rules)
        HOME.mkdir(parents=True,exist_ok=False)
        write_once(HOME/'release.json',release)
        print('ISSUED',cfg['id'],sha,flush=True)
        return
    release=load(HOME/'release.json')
    need(release_for(release['source_sha'],cfg,rules)==release,'release_drift')
    if args.advance:
        need(source()==release['source_sha'],'source_changed')
        advance(release,entries,cfg['max_parallel'])
    else:
        audit(release,entries,cfg['max_parallel'])


if __name__=='__main__':
    main()
