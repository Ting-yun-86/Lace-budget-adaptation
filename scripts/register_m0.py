"""Inventory supplied local sources without running or importing benchmark code."""
import argparse
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE = {'.git', '.venv', 'venv', '__pycache__', 'node_modules', '.lace-env', '.lace-cache', '.lace-python', '.lace-tools'}
SOURCES = {'eoh': 'EoH', 'nnml': 'NNML', 'nnml_llm': 'NNML-LLM',
           'archive': 'NNML-LLM_archive_20261025', 'old_experiment': '1_R/experiment',
           'old_experiment_v2': '1_R/experiment_v2', 'behavior_audit': '1_R/behavior_audit'}
SELECTED = [('eoh', 'output/README.md'),
            ('eoh', 'output/preparation_20261113/fe2000/manifest.json'),
            ('nnml_llm', 'results/paper/protocol_manifest.json'),
            ('nnml_llm', 'nnml_repro/benchmarks.py'),
            ('old_experiment_v2', 'manifest.json')]

def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

def register(base, output):
    if (output/'status.json').exists():
        raise ValueError('Existing audit must not be overwritten. Use append-only extension or a new versioned output.')
    output.mkdir(parents=True, exist_ok=True)
    sources, inventory, evidence = [], [], []
    for sid, relative in SOURCES.items():
        root = base / relative
        sources.append(dict(id=sid, logical_root=relative, available=root.is_dir(),
                            coverage='inventory_and_selected_review' if root.is_dir() else 'not_supplied',
                            license_status='unknown', external_history='unknown'))
        if root.is_dir():
            scanned = 0
            for current, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in EXCLUDE and not d.startswith('.'))
                for name in sorted(files):
                    p = Path(current)/name
                    if p.suffix.lower() in {'.md', '.json', '.csv', '.py', '.m'}:
                        inventory.append(dict(source_id=sid, path=p.relative_to(root).as_posix(), size=p.stat().st_size,
                                              inspection='metadata_only'))
                        scanned += 1
                        if scanned >= 500:
                            break
                if scanned >= 500:
                    sources[-1]['inventory_limit_reached'] = True
                    break
            sources[-1].setdefault('inventory_limit_reached', False)
    for sid, rel in SELECTED:
        p = base / SOURCES[sid] / rel
        if p.is_file():
            evidence.append(dict(id=f'E{len(evidence)+1}', source_id=sid, path=rel,
                                 sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                                 inspection='content_reviewed', access='local_original_not_published'))
    problems, events = [], []
    counts = (2,2,3,3,2,2,3,3,2,2,2,2,2,3)
    for family in ('MW', 'LIRCMOP'):
        for n in range(1,15):
            pid = f'{family}{n}'
            eoh = pid in {'MW1','MW7','LIRCMOP1','LIRCMOP5'}
            problems.append(dict(id=pid, family=family, implementation_source='nnml_llm',
                implementation_evidence='E4', dimension=10, dimension_basis='historical_protocol_not_formal_freeze',
                objectives=(3 if n>=13 else 2) if family=='LIRCMOP' else None,
                constraints=counts[n-1] if family=='LIRCMOP' else None,
                grouping='all_but_last_MEC_last_EEC; single_constraint_EEC_only',
                independent_evaluation='not_verified_joint_evaluate_in_base_adapter',
                cost_basis='benchmark_cost_model_not_physical_cost_measurement',
                executed='reported_in_historical_index' if eoh else 'unknown',
                results_seen='unknown', design_use='calibration_protocol' if eoh else 'unknown',
                role='development_candidate' if eoh else 'pending',
                unseen_eligible=False, qualification='three_objective_excluded' if family=='LIRCMOP' and n>=13 else 'requires_M1_verification',
                unknowns=['external_history','reference_front_validation','independent_cost_contract']))
            events.append(dict(id=f'{pid}-paper-protocol', problem_id=pid, evidence_ids=['E3'],
                               kind='planned_in_protocol_not_execution_proof', date=None,
                               seeds='see evidence E3', budget='not_normalized'))
            if eoh:
                events.append(dict(id=f'{pid}-calibration', problem_id=pid, evidence_ids=['E1','E2'],
                    kind='calibration_planned_and_execution_reported_by_index', date=None,
                    dimension=10, seeds=[101,202], budget={'original_unit':'FE','value':2000},
                    limitation='raw event logs not individually reconciled'))
    old = base / SOURCES['old_experiment_v2'] / 'manifest.json'
    if old.exists():
        for name in sorted({r['name'] for r in json.loads(old.read_text(encoding='utf-8'))}):
            problems.append(dict(id='legacy-'+name, family=name, role='historical_context',
                executed='unknown', results_seen='unknown', design_use='unknown', unseen_eligible=False,
                qualification='not_admitted_to_heterogeneous_constraint_main_suite'))
            events.append(dict(id='legacy-'+name+'-protocol', problem_id='legacy-'+name,
                               evidence_ids=['E5'], kind='listed_in_legacy_protocol', date=None))
    private_inventory=ROOT/'artifacts/m0'
    private_inventory.mkdir(parents=True,exist_ok=True)
    write(private_inventory/'inventory.json',inventory)
    write(output/'inventory_summary.json',dict(counts={s['id']:sum(i['source_id']==s['id'] for i in inventory) for s in sources},
        inspection='metadata_only', full_inventory='local artifacts/m0/inventory.json; not published',
        sha256=hashlib.sha256((private_inventory/'inventory.json').read_bytes()).hexdigest()))
    for name, value in [('sources',sources),('evidence',evidence),('problems',problems),('events',events)]:
        write(output / (name+'.json'), value)
    write(output/'status.json', dict(schema_version=1, audit_date='2026-12-07',
          registration='partial_evidence_review_complete', history_coverage='incomplete',
          ready_for_M1_M2_design=True, ready_for_formal_split=False, new_optimization_runs=0,
          manual_statement={'date':'2026-12-06','statement':'Other devices/cloud/chats usage cannot currently be confirmed'},
          limits=['inventory is not full content review','historical execution counts not independently reconciled',
                  'external history unknown','source versions pinned by file hashes; repository commits not audited']))
    print(json.dumps({'sources':len(sources),'inventory':len(inventory),'evidence':len(evidence),'problems':len(problems),'events':len(events)}))

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root',required=True,type=Path)
    args=parser.parse_args()
    register(args.source_root, ROOT/'registry/m0')
