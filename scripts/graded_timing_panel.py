"""Local GG timing experiment. One release, no retries, reuse sealed EC controls."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
import json
from multiprocessing import get_context
import os
from pathlib import Path
import subprocess

from design import graded_pressure_timing as controller, proposal_space as space
from design.graded_bridge import rule_id
from scripts import graded_equal_cost_panel as old, graded_timing as study
from scripts import graded_timing_flow as checks, graded_timing_smoke as smoke
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import file_digest
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_public import need
from scripts.graded_report import save, table
from src.m1 import fingerprint


ROOT = study.ROOT
HOME = ROOT/'artifacts/graded/20261221/GT-v1-20261221'
OUT = HOME.parent/'gg-timing-v1-summary'
BRANCH = 'docs/graded-evaluation-plan-v1-20261213'


def inputs(cfg):
    ec = study.ec
    d = load(old.HOME/'decision.json')
    release = load(old.HOME/'release.json')
    rules = old.inputs(ec.config())
    entries = old.schedule(rules)
    need(d == load(ec.PUBLIC/'summary.json')['decision'] and
         d['analysis_sha256'] == cfg['source_ec_analysis'] and
         d['release_sha256'] == fingerprint(release) and
         release == old.release_for(d['source_sha'], ec.config(), entries), 'EC_binding')
    seals = [load(old.HOME/t['task_id']/'seal.json') for t,_ in entries]
    need(fingerprint(seals) == d['receipts_sha256'] and
         not old.fx.pending_jobs(entries,old.HOME), 'EC_seals')
    saved = {t['task_id']:(t,p) for t,p in entries if t['arm']=='GG'}
    return rules['GG'], release, saved


def schedule(rule):
    entries = []
    protocol = load(old.fx.PROTOCOL)
    for name,_,p,s,mode,reuse in study.jobs():
        if reuse:
            continue
        policy = controller.PressureTiming(protocol,s,space.encode(rule),mode)
        task = dict(task_id=name, role='development', group='frozen', budgets=BUDGETS.copy(),
                    controller=policy.source, problem=p, seed=s, arm='GG', mode=mode,
                    rule=rule_id(rule), parent=None)
        entries.append((task,policy))
    need(len(entries) == len({t['task_id'] for t,_ in entries}) == 144, 'scope')
    return entries


def source():
    sha = old.fx.source()
    branch = subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()
    upstream = subprocess.check_output(['git','rev-parse','--abbrev-ref','@{u}'],cwd=ROOT,text=True).strip()
    need(branch == BRANCH and upstream == 'origin/'+BRANCH, 'wrong_branch')
    return sha


def release_for(sha, cfg, entries):
    files = [Path(m.__file__) for m in (study,controller,checks,smoke,old,old.receipts,
                                        old.prior,old.fx,old.controller)] + [Path(__file__),study.CFG]
    return dict(id=cfg['id'], source_sha=sha, host=host_stamp(), roles=['development'],
                protocol_sha256=file_digest(old.fx.PROTOCOL), config_sha256=fingerprint(cfg),
                source_ec_analysis=cfg['source_ec_analysis'], generation_requests=0,
                formal_sample=False, formal_test_released=False, synthetic_sha256=smoke.verified(),
                count=len(entries), tasks_sha256=fingerprint([t for t,_ in entries]),
                files={p.relative_to(ROOT).as_posix():file_digest(p) for p in files})


@contextmanager
def exclusive():
    # OS locks are released on process exit. The file itself is never a completion marker.
    with (HOME.parent/'GT-v1.lock').open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def advance(release, entries):
    need(not (HOME/'decision.json').exists() and not OUT.exists(), 'already_closed')
    pending = old.fx.pending_jobs(entries, HOME)
    for task,policy in entries:
        folder = HOME/task['task_id']
        if folder.exists():
            read_cell(folder,release,task,policy,deep=False)
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        for batch in old.fx.batches(pending,3):
            need(source()==release['source_sha'] and load(HOME/'release.json')==release, 'drift')
            print('START',*[t['task_id'] for t,_ in batch],flush=True)
            runs = [pool.submit(run_cell,HOME/t['task_id'],release,t,p) for t,p in batch]
            for result in runs:
                print('SEALED',result.result()['task_id'],flush=True)
    need(not old.fx.pending_jobs(entries,HOME), 'incomplete')
    print('ALL SEALED',len(entries),flush=True)


def inspect(job, release, task, policy):
    name,g,p,s,mode,reuse = job
    need((name,p,s,'GG') == tuple(task[k] for k in ('task_id','problem','seed','arm')) and
         (task['pressure'] == (mode=='on') if reuse else task['mode']==mode), 'job')
    folder = (old.HOME if reuse else HOME)/name
    r,tr,seal = read_cell(folder,release,task,policy,deep=True)
    need(r['fits']==20 and r['generation_requests']==0 and r['ticks']<=3000 and
         r['formal_sample'] is False and tr['probe'] is None, 'scope')
    paid,err = old.receipts.paid_points(folder,r,seal)
    flow = checks.flow(tr,mode,paid)
    ind = r['independent']
    data = dict(zip(study.KEY,job,strict=True))
    data.update(**r['logical'], C=r['C'], fits=r['fits'], initial_hv=r['initial_hv'],
                initial_feasible=ind['initial_feasible_count'], feasible=ind['feasible_count'],
                first_feasible_C=r['first_feasible_C'], U=r['raw_hv']/4,
                max_hv_error=max(err,ind['max_hv_abs_error']), **flow)
    for c in study.TARGETS:
        for k in study.ec.SCOPE:
            data[f'{k}_C{c}'] = paid[c][k]
    return ({k:data[k] for k in study.FIELDS},tr,seal,
            (r['initial_design'],r['training_seed'],task['rule'],r['initial_hv']))


def edge(key, a, b, paths):
    left,right = (paths[(*key,m)] for m in (a,b))
    t,n = old.divergence(left,right)
    tick = None
    if t is not None:
        tick = checks.starts(left)[t-1]
        need(tick==checks.starts(right)[t-1] and controller.enabled(a,tick) and
             not controller.enabled(b,tick), 'first_switch')
    return dict(zip(study.EDGE,(*key,a,b,t,tick,n),strict=True))


def audit(cfg, release, entries, previous, saved):
    need(not old.fx.pending_jobs(entries,HOME), 'incomplete')
    current = {t['task_id']:(t,p) for t,p in entries}
    cells, seals, paths, initial = [], [], {}, {}
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        for batch in old.fx.batches(list(study.jobs()),3):
            futures = [pool.submit(inspect,j,previous if j[-1] else release,
                                   *(saved if j[-1] else current)[j[0]]) for j in batch]
            for result in futures:
                r,tr,seal,start = result.result()
                key = r['cohort'],r['problem'],r['seed']
                need(initial.setdefault(key,start)==start, 'initial_design')
                cells.append(r)
                seals.append(seal)
                paths[(*key,r['mode'])] = tr
                print('CHECKED',r['task_id'],flush=True)
    need(len({s['ledger_sha256'] for s in seals}) == len(paths) == 192 and
         len(initial) == 48, 'cold_starts')
    edges = [edge(key,a,b,paths) for key in study.grid() for a,b in study.CONTRASTS]
    paired,stats = study.analyze(cells,edges)
    charge = study.totals(cells)
    need(all(v<=cfg['max_'+k] for k,v in charge.items()) and
         charge['M']+5*charge['E']==5*charge['C'] and
         release==release_for(release['source_sha'],cfg,entries)==load(HOME/'release.json'),
         'budget_or_drift')
    d = dict(id=cfg['id'], role='development', source_sha=release['source_sha'],
             source_ec_analysis=cfg['source_ec_analysis'], release_sha256=fingerprint(release),
             receipts_sha256=fingerprint(seals), analysis_sha256=fingerprint(stats),
             completed=144, reused=48, new_measurements=432, unresolved=0,
             formal_sample=False, formal_test_released=False, formal_blocks=0,
             generation_requests=0, **charge)
    decision = HOME/'decision.json'
    if decision.exists():
        need(load(decision)==d, 'decision_drift')
    else:
        write_once(decision,d)
    OUT.mkdir(exist_ok=True)
    tables = dict(cells=cells,edges=edges,paired=paired)
    for k,v in tables.items():
        save(OUT/(k+'.csv'),table(v))
    summary = dict(decision=d,analysis=stats,config_sha256=fingerprint(cfg),
                   tables={k:fingerprint(v) for k,v in tables.items()})
    save(OUT/'summary.json',json.dumps(summary,indent=2,allow_nan=False)+'\n')
    print('AUDITED',json.dumps(study.verify(OUT)),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group(required=True)
    for flag in ('check','issue','advance','audit'):
        flags.add_argument('--'+flag,action='store_true')
    args = parser.parse_args()
    cfg = study.config()
    rule,previous,saved = inputs(cfg)
    entries = schedule(rule)
    need(HOME.resolve()==HOME and OUT.resolve()==OUT and len(entries)==cfg['max_solves'], 'paths')
    smoke.verified()
    if args.check:
        print(json.dumps(dict(ready=True,new=len(entries),reused=len(saved),
                              released=(HOME/'release.json').exists(),generation_requests=0)))
        return
    with exclusive():
        if args.issue:
            need(not HOME.exists() and not OUT.exists(), 'already_issued')
            sha = source()
            need(subprocess.check_output(['git','rev-parse','HEAD^'],cwd=ROOT,text=True).strip()
                 == cfg['source_ec'], 'wrong_parent')
            release = release_for(sha,cfg,entries)
            HOME.mkdir(exist_ok=False)
            write_once(HOME/'release.json',release)
            print('ISSUED',cfg['id'],sha,flush=True)
            return
        release = load(HOME/'release.json')
        need(release_for(release['source_sha'],cfg,entries)==release, 'release_drift')
        if args.advance:
            need(source()==release['source_sha'], 'source_changed')
            advance(release,entries)
        else:
            audit(cfg,release,entries,previous,saved)


if __name__ == '__main__':
    main()
