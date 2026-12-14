"""Read-only independent verification of the Linux ENG evidence on another host.

All gate data, ledgers, tapes and command sequences stay private. Read the
configuration from the accepted Git commit, even on a CRLF checkout.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace

from scripts.certify_m3 import verified_gate2
from scripts.check_m3_gate1 import acceptance_dir, config_hashes, verified_gate1
from scripts.eng_panel import CONTROLLER, PLAN, ROOT, audit_actions, expectation, matrix
from scripts.eng_release import BATCHES, group_tasks, read_group
from scripts.engine_audit import certified_summary, file_digest, require
from scripts.graded_audit import compute_charges, independently_measure
from scripts.read_sealed import open_sealed
from src.m1 import fingerprint
from src.m3_runner import read_record
from design.graded_sampling import initial_points


def blob(sha, name):
    return subprocess.check_output(['git','show',sha+':'+name],cwd=ROOT)


def verify_frozen_gates(sha):
    source=acceptance_dir(ROOT,sha)
    with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as scratch:
        tmp=Path(scratch).resolve()
        paths=subprocess.check_output(
            ['git','ls-tree','-r','--name-only',sha,'--','configs/m3','requirements-m2.txt'],
            cwd=ROOT,text=True).splitlines()
        for name in paths:
            path=tmp/name
            require(path.resolve().is_relative_to(tmp) and
                    (name.startswith('configs/m3/') or name=='requirements-m2.txt'),'source_path')
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(blob(sha,name))
        folder=acceptance_dir(tmp,sha)
        folder.mkdir(parents=True)
        for name in ('gate1.json','gate2.json','profile.json','gate1-run','gate2-run'):
            p=source/name
            require(p.resolve()==p and not any(q.is_symlink() for q in p.rglob('*')),'gate_redirect')
            if p.is_file():
                shutil.copyfile(p,folder/name)
            else:
                shutil.copytree(p,folder/name)
        one=verified_gate1(tmp,sha)
        two=verified_gate2(tmp,sha,one)
        require(one and two,'gates_not_reproducible')
        return dict(gate1_sha256=one,gate2_sha256=two,config_sha256=config_hashes(tmp))


def validate_panel(release, certificate, rows, lengths):
    tasks=matrix()
    require(len(rows)==24 and release['tasks_sha256']==fingerprint(tasks) and
            release['roles']==['engineering_only'] and release['generation_requests']==0 and
            release['formal_sample'] is False,'wrong_eng_release')
    for row,task in zip(rows,tasks.values(),strict=True):
        require(all(row[k]==v for k,v in task.items()) and
                row['source_sha']==release['source_sha'] and
                row['release_sha256']==fingerprint(release) and
                row['formal_sample'] is False and row['generation_requests']==0 and
                row['logical']==expectation(task)['counts'] and
                row['fits']==expectation(task)['fits'] and
                row['ticks']==row['logical']['M']+5*row['logical']['E'] and
                row['initial_design']==fingerprint(initial_points(task['seed'])) and
                row['replay_verified'] is True and row['status']=='completed','eng_result')
    totals={g:sum(row['logical'][g] for row in rows) for g in 'FME'}
    ticks=totals['M']+5*totals['E']
    require(ticks<=84000 and certificate==dict(
        kind='engineering_certificate',status='passed',source_sha=release['source_sha'],
        release_sha256=fingerprint(release),actions_run=release['actions_run'],
        panel_sha256=fingerprint(rows),completed=24,unresolved=0,counts=totals,ticks=ticks,
        C=ticks/5,a0_prefixes=lengths,fits=sum(row['fits'] for row in rows),
        generation_requests=0,formal_sample=False,pilot_dispatched=False),'eng_certificate')
    return fingerprint(certificate)


def verify_cell(path, release, task, row):
    actions=json.loads((path/'commands.json').read_bytes())
    ticket=json.loads((path/'ticket.json').read_bytes())
    require(ticket==dict(release=release,task=task),'eng_ticket')
    with open_sealed(path,row['ledger_sha256']) as (engine,models,result):
        ident=read_record(engine.db,'identity')
        require(ident['identity']==dict(role='engineering',release=release,task=task)
                and ident['aware']==(task['access']=='A1') and ident['seed']==task['seed']
                and engine.spec.name==task['problem'] and engine.budgets==task['budgets']
                and engine.get('initial_points')==row['initial_design'],'eng_identity')
        expected=certified_summary(engine,models,result,expectation(task)['fits'])
        runner=SimpleNamespace(db=engine.db,get=lambda k: read_record(engine.db,k),s=models)
        policy=SimpleNamespace(transport=actions['transport'])
        require(actions==audit_actions(runner,policy,task,expected),'eng_action_replay')
        require(all(row[k]==v for k,v in expected.items()),'eng_readback')
        compute_charges(engine.db)
        return independently_measure(engine,expected)


def read_engineering(sha, deep=True):
    folder=acceptance_dir(ROOT,sha)
    root=folder/'matrix'
    release=json.loads((root/'release.json').read_bytes())
    certificate=json.loads((root/'certificate.json').read_bytes())
    gate=verify_frozen_gates(sha)
    require(release['source_sha']==sha and all(release[k]==v for k,v in gate.items())
            and release['verified_load']==file_digest(folder/'synthetic-wide/report.json'),
            'release_provenance')
    for key,path in [('protocol_sha256',PLAN/'protocol.json'),('schedule_sha256',PLAN/'run_matrix.csv'),
                     ('implementation',CONTROLLER),('metric_sha256',ROOT/'configs/m3/metrics.json')]:
        obj=blob(sha,path.relative_to(ROOT).as_posix())
        require(sha256(obj).hexdigest()==release[key] and
                obj==path.read_bytes().replace(b'\r\n',b'\n'),'accepted_config_changed')
    all_rows,lengths,independent=[],[],[]
    for name in BATCHES:
        tasks=group_tasks(name)
        batch=root/name
        rows,sizes=read_group(batch,tasks,release)
        require(json.loads((batch/'verified.json').read_bytes())==dict(
            batch=name,completed=6,a0_prefixes=sizes,release_sha256=fingerprint(release),
            panel_sha256=fingerprint(rows)),'batch_provenance')
        if deep:
            for row in rows:
                task=tasks[row['task_id']]
                detail=verify_cell(batch/row['task_id'],release,task,row)
                independent.append(detail)
                print('verified',row['task_id'],flush=True)
        all_rows.extend(rows)
        lengths.append(sizes)
    digest=validate_panel(release,certificate,all_rows,lengths)
    info=dict(certificate_sha256=digest,release=release,certificate=certificate,
              cells=all_rows,independent=independent)
    return info


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sha')
    parser.add_argument('--gates-only',action='store_true')
    args=parser.parse_args()
    if args.gates_only:
        print(json.dumps(verify_frozen_gates(args.sha)))
    else:
        info=read_engineering(args.sha)
        dest=acceptance_dir(ROOT,args.sha)/'verified-eng.json'
        if dest.exists():
            require(json.loads(dest.read_bytes())==info,'readback_changed')
        else:
            from scripts.check_m3_gate1 import write_once
            write_once(dest,info)
        print(json.dumps(dict(completed=len(info['cells']),hash=info['certificate_sha256'],
                              max_hv_abs_error=max(r['max_hv_abs_error'] for r in info['independent']))))
