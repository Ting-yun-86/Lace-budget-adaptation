import json
from pathlib import Path

def validate(root):
    tables={n:json.loads((root/(n+'.json')).read_text(encoding='utf-8')) for n in ('sources','evidence','problems','events')}
    for name,rows in tables.items():
        ids=[r['id'] for r in rows]
        if len(ids)!=len(set(ids)): raise ValueError('duplicate '+name)
    sources={x['id'] for x in tables['sources']}
    evidence={x['id'] for x in tables['evidence']}
    problems={x['id'] for x in tables['problems']}
    for e in tables['evidence']:
        if e['source_id'] not in sources or len(e['sha256'])!=64: raise ValueError('invalid evidence')
    for e in tables['events']:
        if e['problem_id'] not in problems or not e['evidence_ids'] or not set(e['evidence_ids'])<=evidence:
            raise ValueError('unsupported event')
    for p in tables['problems']:
        if p['unseen_eligible']: raise ValueError('M0 cannot certify unseen eligibility with incomplete history')
        if not set(p.get('history_evidence_ids',[]))<=evidence:
            raise ValueError('unsupported problem history')
        if p.get('m1_candidate') and not (p.get('objectives')==2 and p.get('constraints',0)>=2 and p.get('structural_evidence') in evidence):
            raise ValueError('unsupported M1 candidate')
    return True

if __name__=='__main__':
    validate(Path(__file__).resolve().parents[1]/'registry/m0')
    print('M0 structure checks passed; this does not certify historical completeness.')
