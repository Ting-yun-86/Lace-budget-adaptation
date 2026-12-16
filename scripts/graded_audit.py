"""Independent receipt-to-metric check for the two-objective development tasks."""
import json
import math

from scripts.engine_audit import require
from src.m1 import fingerprint
from src.m3_compute import Compute
from src.m3_metrics import replay
from src.m3_runner import read_record


def slice_area(feasible):
    """Integrate vertical strips directly over ALL feasible records, no front."""
    inside = [(u,v) for u,v in feasible if u<2 and v<2]
    edges = sorted({u for u,_ in inside}|{2})
    return math.fsum((right-left)*(2-min(v for u,v in inside if u<=left))
                     for left,right in zip(edges,edges[1:]))


def independently_measure(engine, summary, trace=None):
    """Cross-check reference-box membership, costs and first feasible batch.

    The only numeric inputs are committed purchase responses. Never call the
    backend or rely on an archive's choice of nondominated points for area.
    """
    certified = replay(engine)
    counts = dict.fromkeys('FME',0)
    rows, found = {}, []
    first = None
    max_difference = 0.
    batches = 0
    area = 0.
    record = None
    by_cost = {}
    for receipt, event in zip(engine.db.execute(
            "SELECT response FROM commands WHERE state='committed' ORDER BY rowid"),
            certified['events'],strict=True):
        batch = json.loads(receipt[0])
        g = batch['group']
        size = len(found)
        for p in batch['results']:
            x = tuple(p['point'])
            r = rows.setdefault(x,{})
            require(g not in r and (g=='F' or 'F' in r) and (g!='E' or 'M' in r),
                    'buy_order')
            r[g]=p['value']
            counts[g]+=1
            if g=='E':
                if r['M'][0]<=0 and r['E'][0]<=0:
                    found.append(tuple(r['F']))
                elif trace is not None and counts[g]>20:
                    require(r['M'][0]<=0,'E_ineligible')
        ticks = counts['M']+5*counts['E']
        require(ticks==event['ticks'],'tick_reconciliation')
        if len(found)!=size:
            area=slice_area(found)
            if first is None:
                first=ticks/5
        max_difference=max(max_difference,abs(area-event['HV']))
        batches+=1
        by_cost[ticks]=(len(found),area)
        if batches==3:
            record=dict(initial_feasible_count=len(found),initial_in_box=sum(
                u<2 and v<2 for u,v in found))
    require(record is not None and counts==summary['logical'] and
            first==summary['first_feasible_C'] and ticks==summary['ticks'] and
            abs(area-summary['raw_hv'])<=1e-12 and max_difference<=1e-12,'independent_metric')
    if trace is not None:
        for item in trace['rounds']:
            n,hv=by_cost[item['ticks']]
            require(n==item['feasible'] and abs(hv-item['raw_hv'])<=1e-12,
                    'inconsistent_round')
    return record|dict(batches=batches,feasible_count=len(found),in_box=sum(
        u<2 and v<2 for u,v in found),max_hv_abs_error=max_difference)


def compute_charges(db):
    rows=list(db.execute('SELECT * FROM m3_compute ORDER BY id'))
    require(rows and all(kind in Compute.LIMITS and state=='completed' and
                         0<=value<=allowed<=Compute.LIMITS[kind][0]
                         for _,kind,_,allowed,value,state in rows),'cpu_receipts')
    charges={k:math.fsum(r[4] for r in rows if r[1]==k) for k in Compute.LIMITS}
    require(all(v<=Compute.LIMITS[k][1] for k,v in charges.items()),'cpu_total')
    require(read_record(db,'checkpoint')['resources']['compute']==[list(r) for r in rows],
            'unsealed_cpu')
    return charges


def model_digest(models):
    """Models are compared apart from measured worker CPU time."""
    fitted = []
    charges = models.db.execute('SELECT result,seconds,steps FROM m2_fits ORDER BY rowid')
    registry = models.db.execute('SELECT id FROM m2_models ORDER BY rowid')
    for (key,),(result,seconds,steps) in zip(registry,charges,strict=True):
        row=models.model(key)
        require(json.loads(result)==dict(model_id=key,status='registered'),'fit_id')
        if row['kind']=='constant':
            require(steps==seconds==0 and 'worker_seconds' not in row and
                    'weights' not in row and math.isfinite(row['constant']),'constant_fit')
        else:
            require(row['kind']=='neural' and steps==row.get('steps')==100 and
                    0<=row.pop('worker_seconds',-1)<=120,'worker_duration')
        fitted.append(row)
    return fingerprint(fitted)


def transfer_profile(engine, models):
    """Summaries for investigators. Never a proposal-model prompt."""
    diag = models.diagnostics(post_initialization=True)['groups']
    rows = list(engine.db.execute('SELECT body FROM m2_models ORDER BY rowid'))
    constant = {'M':0,'E':0}
    for body, in rows:
        model=json.loads(body)
        constant[model['group']]+=int(model['kind']=='constant')
    return {g:dict(predicted_pass_verified=diag[g]['predicted_feasible_verified'],
                   false_pass=diag[g]['false_feasible'],constant_fits=constant[g]) for g in 'ME'}
