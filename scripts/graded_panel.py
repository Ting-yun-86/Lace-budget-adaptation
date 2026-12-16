"""Dispatch the fixed 32-cell development pilot, only after verified ENG."""
import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
from multiprocessing import get_context
from pathlib import Path
import subprocess

from design.graded_controller import GradedController
from design.pilot_gate import evaluate_pilot
from scripts.check_m3_gate1 import acceptance_dir, clean_revision, write_once
from scripts.eng_panel import ROOT, PLAN
from scripts.engine_audit import file_digest, require
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from scripts.graded_replay import pilot_record
from scripts.verify_engineering import blob, read_engineering
from src.m1 import fingerprint

CFG=ROOT/'configs/graded/pilot-v1.json'
PANEL=ROOT/'artifacts/graded/20261214/PIL-v1.1-20261214'
PROTOCOL=PLAN/'protocol.json'
MATRIX=PLAN/'run_matrix.csv'


def inputs():
    cfg,protocol=load(CFG),load(PROTOCOL)
    p=protocol['PIL']
    require(cfg['id']==PANEL.name and cfg['role']==p['role']=='mechanism_only'
            and protocol['revision']=='1.1' and cfg['protocol_sha256']==file_digest(PROTOCOL)
            and cfg['schedule_sha256']==file_digest(MATRIX) and cfg['budgets']==BUDGETS and
            cfg['tasks']==p['tasks']==32 and cfg['rounds']==20 and cfg['training_fits']==640 and
            cfg['max_C']==p['C_max_total']==19200 and cfg['max_generation_requests']==0
            and all(cfg[k] is False for k in ('formal_sample','allow_replacement','allow_rehearsal'))
            and cfg['local_cpu_only'] is True and cfg['max_parallel'] in (1,2,3)
            and cfg['requires_verified_ENG']['count']==24 and cfg['arms']==list(p['arms']),
            'pilot_config')
    return cfg,protocol


def controller(task, protocol):
    return GradedController(protocol,task['seed'],task['group'],role='PIL')


def pilot_matrix(protocol):
    p=protocol['PIL']
    expected=set(product(p['problems'],p['seeds'],p['arms']))
    with MATRIX.open(encoding='utf-8-sig',newline='') as f:
        cells=[r for r in csv.DictReader(f) if r['phase']=='PIL']
    result={}
    for i,row in enumerate(cells,1):
        key=(row['problem'],int(row['seed']),row['group'])
        name=row['task_id']
        require(name=='PIL-%02d'%i and key in expected and
                [row['M_rule'],row['E_rule']]==p['arms'][key[2]] and
                int(row['rho'])==int(row['M_rule']=='adaptive') and row['access']=='common'
                and row['generation_calls']==row['formal_sample']=='0'
                and int(row['C_cap'])==600 and {g:int(row[g+'_cap']) for g in 'FME'}==BUDGETS,
                'pilot_matrix')
        expected.remove(key)
        task=dict(task_id=name,problem=key[0],seed=key[1],group=key[2],
                  budgets=BUDGETS.copy(),role='PIL')
        task['controller']=controller(task,protocol).source
        result[name]=task
    require(len(result)==32 and not expected,'pilot_size')
    return result


def verify_recovery(spec, host):
    path=ROOT/spec['file']
    require(path==ROOT/'registry/graded/recovery_20261214.json' and
            blob(spec['source_sha'],spec['file'])==path.read_bytes().replace(b'\r\n',b'\n'),
            'missing_recovery')
    rec=load(path)
    require(rec['runtime']==host['runtime'] and rec['controller']==host['controller'] and
            rec['status']=='passed' and rec['common']['logical']==BUDGETS and
            rec['common']['decision_sha256']==spec['decision_sha256'] and
            rec['common']['parameters_sha256']==spec['parameter_sha256'] and
            [r['attempts'] for r in rec['runs']]==[4,1,6] and
            all(r['independent']['max_hv_abs_error']<=1e-12 for r in rec['runs']),'recovery_drift')
    return fingerprint(rec)


def verify_eng(spec):
    sha=spec['source_sha']
    report=load(acceptance_dir(ROOT,sha)/'verified-eng.json')
    fresh=read_engineering(sha,deep=False)
    checks=report['independent']
    require(fresh['release']['actions_run']==spec['actions_run'] and
            len(checks)==spec['count']==24 and all(
                r['max_hv_abs_error']<=1e-12 and r['batches']>=3 for r in checks)
            and fresh|dict(independent=checks)==report, 'verified_eng_required')
    return dict(eng_sha=sha,certificate_sha256=report['certificate_sha256'],
                verification_sha256=fingerprint(report))


def release_data(cfg, tasks, source):
    host=host_stamp()
    require(cfg['runtime']==host['runtime'],'runtime_not_frozen')
    require(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==source,
            'source_changed')
    require(subprocess.check_output(['git','rev-parse','@{u}'],cwd=ROOT,text=True).strip()==source,
            'unpublished_source')
    stamp=verify_recovery(cfg['recovery'],host)
    return dict(id=cfg['id'],source_sha=source,host=host,config_sha256=file_digest(CFG),
                launcher_sha256=file_digest(Path(__file__)),recovery_sha256=stamp,
                roles=['PIL'],tasks_sha256=fingerprint(tasks),protocol_sha256=file_digest(PROTOCOL),
                schedule_sha256=file_digest(MATRIX),max_parallel=cfg['max_parallel'],
                max_ticks=96000,generation_requests=0,formal_sample=False,
                **verify_eng(cfg['requires_verified_ENG']))


def issue(cfg,tasks):
    require(PANEL.resolve()==PANEL and not PANEL.exists(),'existing_pilot')
    source=clean_revision(ROOT)
    release=release_data(cfg,tasks,source)
    require(clean_revision(ROOT)==source,'source_drift')
    PANEL.mkdir(parents=True,exist_ok=False)
    write_once(PANEL/'release.json',release)
    print('issued',cfg['id'],fingerprint(release))


def issued(cfg, tasks, *, executing):
    require(PANEL.resolve()==PANEL and PANEL.is_dir(),'no_pilot_release')
    release=load(PANEL/'release.json')
    if executing:
        require(not (PANEL/'decision.json').exists() and
                release==release_data(cfg,tasks,clean_revision(ROOT)),'unreleased_or_changed')
    else:
        require(release['host']==host_stamp() and release['config_sha256']==file_digest(CFG)
                and release['tasks_sha256']==fingerprint(tasks) and
                release['protocol_sha256']==file_digest(PROTOCOL) and
                release['roles']==['PIL'] and release['formal_sample'] is False
                and release['generation_requests']==0,'pilot_source_mismatch')
    require(all(p.name in tasks for p in PANEL.iterdir() if p.is_dir()),'unexpected_directory')
    return release


def worker(release,task,protocol):
    policy=controller(task,protocol)
    return run_cell(PANEL/task['task_id'],release,task,policy)


def pending(release,tasks,protocol):
    waiting=[]
    for name,t in tasks.items():
        folder=PANEL/name
        if not folder.exists():
            waiting.append(name)
        else:
            require((folder/'seal.json').is_file(),'unfinished_cell_'+name)
            read_cell(folder,release,t,controller(t,protocol),deep=False)
    return waiting


def execute(cfg,tasks,protocol,limit,workers):
    require(1<=workers<=cfg['max_parallel'] and 1<=limit<=32,'capacity')
    release=issued(cfg,tasks,executing=True)
    names=pending(release,tasks,protocol)[:limit]
    with ProcessPoolExecutor(max_workers=workers,mp_context=get_context('spawn')) as pool:
        for left in range(0,len(names),workers):
            require(clean_revision(ROOT)==release['source_sha'] and
                    release['launcher_sha256']==file_digest(Path(__file__)),'source_drift')
            group=names[left:left+workers]
            print('PIL_START',*group,flush=True)
            handles=[pool.submit(worker,release,tasks[name],protocol) for name in group]
            for job in handles:
                print('PIL_SEALED',json.dumps(job.result()),flush=True)
    print('newly sealed',len(names))


def certified_panel(cfg,tasks,protocol,*,deep):
    release=issued(cfg,tasks,executing=False)
    require(all((PANEL/name/'seal.json').is_file() for name in tasks),'pilot_incomplete')
    records,details,receipts=[],[],[]
    for name,task in tasks.items():
        report,trace,receipt=read_cell(PANEL/name,release,task,controller(task,protocol),deep=deep)
        records.append(pilot_record(task,report,trace))
        details.append((report,trace))
        receipts.append(receipt)
        if deep:
            print('checked',name,flush=True)
    verdict=evaluate_pilot(records,protocol)
    totals={g:sum(r['logical'][g] for r,_ in details) for g in 'FME'}
    fits=sum(r['fits'] for r,_ in details)
    ticks=sum(r['ticks'] for r,_ in details)
    require(totals['F']==115200 and totals['M']==48000 and totals['E']<=9600 and
            ticks==totals['M']+5*totals['E']<=release['max_ticks'] and
            fits==640 and len({x['ledger_sha256'] for x in receipts})==32,'pilot_totals')
    outcome=dict(id=release['id'],role='mechanism_only',source_sha=release['source_sha'],
                 release_sha256=fingerprint(release),receipts_sha256=fingerprint(receipts),
                 trajectories_sha256=fingerprint(records),completed=32,unresolved=0,
                 counts=totals,ticks=ticks,C=ticks/5,fits=fits,generation_requests=0,
                 formal_sample=False,verdict=verdict)
    file=PANEL/'decision.json'
    if file.exists():
        require(load(file)==outcome,'decision_changed')
    elif deep:
        write_once(file,outcome)
    else:
        raise ValueError('deep_audit_required')
    return outcome,details,receipts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    action=parser.add_mutually_exclusive_group(required=True)
    for name in ('plan','issue','run','audit'):
        action.add_argument('--'+name,action='store_true')
    parser.add_argument('--limit',type=int,default=32)
    parser.add_argument('--workers',type=int,default=2)
    args=parser.parse_args()
    cfg,protocol=inputs()
    tasks=pilot_matrix(protocol)
    if args.plan:
        print(json.dumps(dict(count=len(tasks),tasks_sha256=fingerprint(tasks),released=(
            PANEL/'release.json').is_file(),formal_sample=False,generation_requests=0)))
    elif args.issue:
        issue(cfg,tasks)
    elif args.run:
        execute(cfg,tasks,protocol,args.limit,args.workers)
    else:
        print(json.dumps(certified_panel(cfg,tasks,protocol,deep=True)[0]))


if __name__=='__main__':
    main()
