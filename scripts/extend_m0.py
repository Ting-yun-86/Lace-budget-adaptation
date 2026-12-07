"""Append reviewed historical evidence and verify saved metadata; never run solvers."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter

ROOT=Path(__file__).resolve().parents[1]
REG=ROOT/'registry/m0'

def read(p): return json.loads(p.read_text(encoding='utf-8'))
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def upsert(rows,row):
    for i,old in enumerate(rows):
        if old['id']==row['id']:
            rows[i]=row
            return
    rows.append(row)

REVIEWED=[
 ('R01','eoh','PROJECT_STATE.md','Historical development and calibration results informed method revisions.'),
 ('R02','archive','README.md','Archive lineage; original results remain in active project.'),
 ('R03','archive','original_tree/docs/plan/nnml_llm_findings_and_open_questions_20261006.md','Development MW1/MW4/LIRCMOP1; analyzed validation MW3/MW8/MW11/LIRCMOP6/LIRCMOP8/LIRCMOP14.'),
 ('R04','nnml_llm','docs/REPAIR_FINAL_REPORT_20261018.md','Reported 132 repair runs and interpretation on MW1/MW4/MW11/LIRCMOP1.'),
 ('R05','nnml_llm','README.md','Repair completed; full paper suite status differs from later repair study.'),
 ('R06','nnml','NNML_deep_reading_notes.md','MW and LIRCMOP discussed in literature notes; not proof of execution.'),
 ('R07','old_experiment','复现说明.md','Historical execution and evaluation provenance; not new experiment instructions.'),
 ('R08','old_experiment_v2','results/阶段报告.md','Stage B stopped; formal stage not launched.'),
 ('R09','behavior_audit','审计报告.md','Historical outputs analyzed and future feedback mechanism proposed.'),
 ('R10','eoh','output/preparation_20261113/sources/MW7.m','Two objectives, two constraints, continuous bounds; upstream default D=15.'),
 ('R11','eoh','output/preparation_20261113/sources/LIRCMOP1.m','Two objectives, two constraints, continuous bounds; upstream default D=30.'),
 ('R12','nnml_llm','requirements-paper.txt','Declared versions only, not historical installed-environment attestation.'),
 ('R13','archive','cleanup/file_index.csv','Historical archive index used for integrity checks.')]

def extend(base):
    sources=read(REG/'sources.json'); roots={s['id']:base/s['logical_root'] for s in sources if s['id']!='m0_audit'}
    evidence=read(REG/'evidence.json'); problems=read(REG/'problems.json'); events=read(REG/'events.json')
    for eid,sid,rel,claim in REVIEWED:
        p=roots[sid]/rel
        upsert(evidence,dict(id=eid,source_id=sid,path=rel,sha256=sha(p),inspection='targeted_content_review',
                            supports=claim,access='local_original_not_published'))
    checks={'repair':[], 'eoh_preparation':[], 'archive':{}}
    for folder in sorted((roots['nnml_llm']/'results/research_repair_20261018_science_v2').iterdir()):
        if not folder.is_dir(): continue
        p=folder/'attempt_status.json'
        if not p.exists(): continue
        d=read(p); m=read(folder/'run_manifest.json'); request=read(folder/'request.json')
        blob=folder/'evidence.pkl'
        checks['repair'].append(dict(path=folder.relative_to(roots['nnml_llm']).as_posix(),
             **{k:d.get(k) for k in ('problem','seed','phase','group','status','completed_batches','eec')},
             status_sha256=sha(p),manifest_sha256=sha(folder/'run_manifest.json'),request_sha256=sha(folder/'request.json'),
             fingerprint_matches=d.get('fingerprint')==m.get('fingerprint')==request.get('fingerprint'),
             evidence_hash_matches=blob.exists() and sha(blob)==d.get('evidence_sha256'),
             note='saved evidence bytes hashed; pickle not loaded; performance not recomputed'))
    for budget in (2000,5000,10000):
        runroot=roots['eoh']/f'output/preparation_20261113/fe{budget}'
        for job in read(runroot/'manifest.json')['jobs']:
            folder=runroot/job['id']; p=folder/'result.json'; d=read(p)
            batches=sorted(folder.glob('batch_*.evaluated.json'))
            rows=sum(len(read(b)['f']) for b in batches)
            checks['eoh_preparation'].append(dict(path=p.relative_to(roots['eoh']).as_posix(),sha256=sha(p),
                problem=d['problem'],seed=d['seed'],status=d['status'],fe=d['fe'],evaluated_rows=rows,
                identity_matches=d['problem']==job['problem'] and d['seed']==job['seed'],
                fe_matches=d['fe']==rows==budget,
                evaluated_files_digest=hashlib.sha256('\n'.join(b.name+':'+sha(b) for b in batches).encode()).hexdigest(),
                note='counts saved evaluated rows; not full prepared/unknown-request cost reconciliation'))
    index=roots['archive']/'cleanup/file_index.csv'
    missing=[]; mismatch=[]; count=0
    with index.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            count+=1; p=roots['archive']/'original_tree'/row['relative_path']
            if not p.exists(): missing.append(row['relative_path'])
            elif sha(p)!=row['sha256']: mismatch.append(row['relative_path'])
    checks['archive']=dict(index_rows=count,missing=missing,mismatch=mismatch,
                           note='integrity of indexed files only; contents not all reviewed')
    save(REG/'raw_checks.json',checks)
    upsert(sources,dict(id='m0_audit',logical_root='lace-budget-adaptation',available=True,coverage='derived_checks',license_status='project_generated',external_history='not_applicable'))
    upsert(evidence,dict(id='R14',source_id='m0_audit',path='registry/m0/raw_checks.json',sha256=sha(REG/'raw_checks.json'),
                        inspection='metadata_and_hash_verification',access='public',supports='Saved task metadata, archive file integrity; no score recomputation.'))
    exposed={'MW1','MW4','MW11','LIRCMOP1','MW3','MW8','LIRCMOP6','LIRCMOP8','LIRCMOP14','MW7','LIRCMOP5'}
    repaired={'MW1','MW4','MW11','LIRCMOP1'}
    for p in problems:
        pid=p['id']
        if pid in exposed:
            ids=['R03']
            if pid in repaired: ids+=['R04','R14']
            if pid in {'MW1','MW7','LIRCMOP1','LIRCMOP5'}: ids+=['R01','R14']
            if pid in {'MW7','LIRCMOP5'}: ids.remove('R03')
            p.update(executed='saved_metadata_verified' if pid in repaired|{'MW7','LIRCMOP5'} else 'reported_in_analyzed_history',
                     results_seen='documented_in_analysis_report',design_use='historical_analysis_or_calibration',
                     role='development_candidate',history_evidence_ids=ids)
            if pid=='LIRCMOP14': p['role']='excluded_three_objective'
            upsert(events,dict(id=pid+'-history-followup',problem_id=pid,evidence_ids=ids,
                   kind='execution_and_analysis_history',date=None,qualification='not_unseen_for_new_project'))
        if pid in ('MW7','LIRCMOP1'):
            p.update(objectives=2,constraints=2,variable_type='continuous',bounds=[0,1],
                     structural_evidence='R10' if pid=='MW7' else 'R11',
                     upstream_default_dimension=15 if pid=='MW7' else 30,
                     m1_candidate=True,dimension_choice='explicit D=10 historical configuration; not upstream default')
    for sid in roots:
        s=next(x for x in sources if x['id']==sid)
        s['reviewed_evidence_ids']=[e['id'] for e in evidence if e['source_id']==sid]
        s['coverage']='targeted_content_review_plus_limited_inventory'
    for n,v in [('sources',sources),('evidence',evidence),('problems',problems),('events',events)]: save(REG/(n+'.json'),v)
    status=read(REG/'status.json')
    status.update(registration='targeted_local_history_audit_complete_with_limits',history_coverage='external_and_unreviewed_materials_incomplete',
                  ready_for_M1_implementation=True,ready_for_M1_acceptance=False,
                  m1_candidates=['MW7','LIRCMOP1'],m1_gate='development implementation only; numerical and independent billing acceptance still required',
                  limits=['external viewing and prompt history unknown','all-paper-suite execution not proven',
                          'not all archived contents reviewed','historical total costs not reconciled across studies',
                          'reference fronts and runtime versions require M1 acceptance'])
    save(REG/'status.json',status)
    print(json.dumps(dict(repair_runs=len(checks['repair']),repair_valid=sum(x['status']=='valid' for x in checks['repair']),
          repair_fingerprint_mismatch=sum(not x['fingerprint_matches'] for x in checks['repair']),
          repair_blob_mismatch=sum(not x['evidence_hash_matches'] for x in checks['repair']),
          eoh_runs=len(checks['eoh_preparation']),eoh_fe_mismatch=sum(not x['fe_matches'] for x in checks['eoh_preparation']),
          archive=checks['archive'],evidence=len(evidence),events=len(events))))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--source-root',required=True,type=Path)
    extend(parser.parse_args().source_root)
