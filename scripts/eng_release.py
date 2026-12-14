"""One-shot ENG integration release. Never starts PIL, generation or formal tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from scripts.certify_m3 import (check_environment, environment, verified_gate2,
                               verify_profile, ROOT)
from scripts.check_m3_gate1 import (acceptance_dir, clean_revision, config_hashes,
                                    digest, verified_gate1, write_once)
from scripts.eng_panel import (CONTROLLER, PLAN, audit_actions, expectation, matrix, run_cell,
                               verify_group)
from scripts.engine_audit import (certified_summary, file_digest, require)
from scripts.certify_m3 import Synthetic
from src.m1 import Executor, fingerprint
from src.m2 import Surrogates
from src.m3_isolated import IsolatedPolicy
from src.m3_runner import Runner
from design.graded_sampling import initial_points, stream_seed

BATCHES = ('eng01','eng02','eng03','eng04')
BRANCH = 'refs/heads/docs/graded-evaluation-plan-v1-20261213'
REPO = 'ting-yun-86/lace-budget-adaptation'
REQUEST = ROOT/'configs/m3/acceptance-request.json'


def current_evidence():
    sha = clean_revision(ROOT)
    one = verified_gate1(ROOT, sha)
    two = verified_gate2(ROOT, sha, one)
    require(one and two, 'acceptance_evidence_required')
    check_environment(environment())
    folder = acceptance_dir(ROOT, sha)
    profile = verify_profile(folder,sha)
    return folder, dict(source_sha=sha, gate1_sha256=one, gate2_sha256=two,
                        image_sha256=profile['image_id'], runtime=environment(),
                        config_sha256=config_hashes(ROOT), implementation=file_digest(CONTROLLER),
                        metric_sha256=digest(ROOT/'configs/m3/metrics.json'),
                        schedule_sha256=digest(PLAN/'run_matrix.csv'),
                        protocol_sha256=digest(PLAN/'protocol.json'),
                        roles=['engineering_only'], generation_requests=0, formal_sample=False)


def check_request(request, release, env):
    """A new push must target the frozen branch and its predeclared predecessor."""
    require(request['mode']=='engineering-integration' and request['matrix'] is True and
            request['pilot'] is False and request['generation'] is False and
            request['count']==24 and request['phase']=='ENG' and
            request['controller_sha256']==release['implementation'] and
            request['run_matrix_sha256']==release['schedule_sha256'] and
            request['protocol_sha256']==release['protocol_sha256'], 'unreleased_matrix')
    require(env.get('GITHUB_EVENT_NAME')=='push' and env.get('GITHUB_REF')==BRANCH and
            env.get('GITHUB_REPOSITORY','').lower()==REPO and env.get('GITHUB_RUN_ATTEMPT')=='1'
            and env.get('GITHUB_SHA')==release['source_sha'] and
            env.get('LACE_PREDECESSOR')==request['parent_sha']
            and request['parent_sha']!=release['source_sha'], 'one_shot_context')


def smoke():
    """One full-length synthetic integration trace after both gates, no benchmark."""
    folder,release = current_evidence()
    target = folder/'synthetic-wide'
    target.mkdir(exist_ok=False)
    seed = 101
    task = dict(seed=seed, access='A0', budgets=dict(F=3600,M=3000,E=600))
    e = Executor(target,Synthetic(),task['budgets'])
    start=time.monotonic()
    try:
        p = IsolatedPolicy(CONTROLLER.read_text(encoding='utf8'))
        s = Surrogates(e,stream_seed(seed,'training'))
        e.initialize(initial_points(seed))
        r = Runner(e,s,dict(release=release,role='synthetic-wide'),seed,False)
        outcome = r.run(p)
        report = certified_summary(e,s,outcome,expectation(task)['fits'])
        audit_actions(r,p,task,report)
    finally:
        e.close()
    summary = {k:report[k] for k in ('status','operations','fits','cpu_s','ticks','logical',
                                     'replay_verified','valid_predictions','clip','calls')}
    summary.update(elapsed=time.monotonic()-start, controller=release['implementation'],
                   role='synthetic_only', source_sha=release['source_sha'],
                   ledger_sha256=file_digest(target/'ledger.sqlite'))
    write_once(target/'report.json',summary)
    print('LACE_LOAD ' + json.dumps(summary,separators=(',',':')),flush=True)


def start():
    folder,release = current_evidence()
    request = json.loads(REQUEST.read_bytes())
    check_request(request, release, os.environ)
    parent = subprocess.check_output(['git','rev-parse','HEAD^'],cwd=ROOT,text=True).strip()
    require(parent==request['parent_sha'], 'source_parent')
    measured = json.loads((folder/'synthetic-wide/report.json').read_bytes())
    require(measured['source_sha']==release['source_sha'] and measured['controller']==release['implementation']
            and measured['status']=='completed' and measured['replay_verified'] is True and
            measured['logical']==dict(F=3600,M=3000,E=600), 'load_check')
    tasks = matrix()
    require(len(tasks)==24, 'panel_size')
    root = folder/'matrix'
    root.mkdir(exist_ok=False)
    release.update(request=request['id'], actions_run=os.environ['GITHUB_RUN_ID'],
                   tasks_sha256=fingerprint(tasks), verified_load=digest(folder/'synthetic-wide/report.json'))
    write_once(root/'release.json',release)
    print('LACE_RELEASE '+json.dumps(release,separators=(',',':')),flush=True)


def pending_panel():
    folder,current = current_evidence()
    check_request(json.loads(REQUEST.read_bytes()),current,os.environ)
    root = folder/'matrix'
    release = json.loads((root/'release.json').read_bytes())
    require(all(release[k]==v for k,v in current.items()) and
            release['tasks_sha256']==fingerprint(matrix()) and
            release['actions_run']==os.environ['GITHUB_RUN_ID'] and
            release['verified_load']==digest(folder/'synthetic-wide/report.json'), 'release_drift')
    return root, release


def read_group(path, tasks, release):
    out, prefixes = [], {}
    require({p.name for p in path.iterdir() if p.is_dir()}==set(tasks), 'group_directories')
    for name,task in tasks.items():
        folder = path/name
        rec = json.loads((folder/'public.json').read_bytes())
        require(all(rec[k]==v for k,v in task.items()) and
                rec['release_sha256']==fingerprint(release) and rec['status']=='completed' and
                rec['replay_verified'] is True and rec['generation_requests']==0 and
                rec['logical']==expectation(task)['counts'] and
                rec['actions_sha256']==file_digest(folder/'commands.json') and
                rec['ledger_sha256']==file_digest(folder/'ledger.sqlite'), 'cell_readback')
        prefixes[name] = json.loads((folder/'commands.json').read_bytes())['prefixes']
        out.append(rec)
    return out,verify_group(out,prefixes)


def group_tasks(name):
    index = BATCHES.index(name)
    return dict(list(matrix().items())[6*index:6*(index+1)])


def run_group(name):
    root,release = pending_panel()
    index = BATCHES.index(name)
    if index:
        require((root/BATCHES[index-1]/'verified.json').is_file(), 'incomplete_prior_batch')
    path = root/name
    path.mkdir(exist_ok=False)
    tasks = group_tasks(name)
    for n,task in tasks.items():
        require(clean_revision(ROOT)==release['source_sha'],'source_drift')
        print('ENG_START',n,flush=True)
        row = run_cell(path/n, release, task)
        print('LACE_ENG_CELL '+json.dumps(row,separators=(',',':')),flush=True)
    read, lengths = read_group(path,tasks,release)
    report = dict(batch=name, completed=len(read), a0_prefixes=lengths,
                  release_sha256=fingerprint(release), panel_sha256=fingerprint(read))
    write_once(path/'verified.json',report)
    print('LACE_ENG_BATCH '+json.dumps(report,separators=(',',':')),flush=True)


def finish():
    root,release = pending_panel()
    all_rows, lengths = [], []
    for name in BATCHES:
        read, sizes = read_group(root/name,group_tasks(name),release)
        report = json.loads((root/name/'verified.json').read_bytes())
        require(report['panel_sha256']==fingerprint(read) and report['a0_prefixes']==sizes,
                'batch_digest')
        lengths.append(sizes)
        all_rows.extend(read)
    totals = {g:sum(row['logical'][g] for row in all_rows) for g in 'FME'}
    ticks = totals['M']+5*totals['E']
    require(ticks==sum(r['ticks'] for r in all_rows) and ticks<=84000 and
            len(all_rows)==len({r['task_id'] for r in all_rows})==24 and
            clean_revision(ROOT)==release['source_sha'], 'panel_accounting')
    result = dict(kind='engineering_certificate', status='passed', source_sha=release['source_sha'],
                  release_sha256=fingerprint(release), actions_run=release['actions_run'],
                  panel_sha256=fingerprint(all_rows), completed=len(all_rows), unresolved=0,
                  counts=totals, ticks=ticks, C=ticks/5, a0_prefixes=lengths,
                  fits=sum(row['fits'] for row in all_rows), generation_requests=0,
                  formal_sample=False, pilot_dispatched=False)
    write_once(root/'certificate.json',result)
    print('LACE_ENGINEERING '+json.dumps(result,separators=(',',':')),flush=True)
