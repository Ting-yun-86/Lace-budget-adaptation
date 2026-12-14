"""Independent evidence checks shared by ENG and the graded solver."""
from hashlib import sha256
import json
import math
from pathlib import Path

from src.m1 import fingerprint
from src.m3_metrics import replay


def require(ok, why):
    if not ok:
        raise ValueError(why)


def file_digest(path):
    h = sha256()
    with Path(path).open('rb') as f:
        for data in iter(lambda: f.read(1024*1024), b''):
            h.update(data)
    return h.hexdigest()


def settled(accounting):
    logical, physical = accounting['logical'], accounting['physical']
    counts = {}
    for g in 'FME':
        n = logical[g]['settled']
        require(type(n) is int and n >= 20 and logical[g]['reserved']==0
                and physical[g]==dict(known_backend=n, unknown_backend=0, cache_receipts=0),
                'incomplete_' + g)
        counts[g] = n
    require(len(accounting['attempts'])==sum(counts.values())
            and accounting['ticks']==counts['M']+5*counts['E'], 'charge_mismatch')
    return counts


def certified_summary(engine, models, result, expected_fits):
    """Audit a cold, uncached run. Control-arm failures never become numbers."""
    require(result['status']=='completed' and result['Q'] is None, 'nonterminal_result')
    counts = settled(result['accounting'])
    require(all(counts[g]<=engine.budgets[g] for g in 'FME'), 'cap')
    require(models.audit()==dict(evaluation='consistent', training_pending=False,
                                 fits=expected_fits), 'service_audit')
    history = replay(engine)
    require(history['completed'] and history['final_hv']==result['raw_hv'], 'terminal_replay')
    diagnostics = models.diagnostics(post_initialization=True)['groups']
    for g in 'ME':
        d = diagnostics[g]
        require(d['pending']==0 and d['verified']==d['valid_predictions']==counts[g]-20,
                'missing_first_purchase_prediction')
    db = engine.db
    fits = list(db.execute("SELECT state,seconds,steps FROM m2_fits ORDER BY rowid"))
    require(len(fits)==expected_fits and all(row[0]=='registered' and 0<=row[1]<=120
                and row[2] in (0,100) for row in fits), 'fit_resources')
    training_s = math.fsum(row[1] for row in fits)
    steps = sum(row[2] for row in fits)
    require(training_s<=600 and steps<=4000, 'total_fit_resources')
    model_rows = list(db.execute('SELECT id,sha FROM m2_models ORDER BY rowid'))
    require(len(model_rows)==expected_fits, 'registry_count')
    first = json.loads(history['first_feasible']) if history['first_feasible'] else None
    hv = history['final_hv']
    events = history['events']
    require(len(events)>=3 and events[2]['ticks']==120 and
            all(a['ticks']<=b['ticks'] and a['HV']<=b['HV']+1e-13
                for a,b in zip(events,events[1:])), 'curve_invalid')
    absolute = {}
    for c in (30,75,150,225,300):
        affordable = [x for x in events if x['ticks']<=c*5]
        absolute[str(c)] = affordable[-1]['HV'] if affordable else 0.0
    return dict(status='completed', replay_verified=True, logical=counts,
                physical=result['accounting']['physical'], ticks=events[-1]['ticks'],
                C=events[-1]['C'], first_feasible_C=first['ticks']/5 if first else None,
                initial_feasible=bool(first and first['request']=='init-E'),
                initial_hv=events[2]['HV'], raw_hv=hv, Q=None, archive_size=len(engine.archive()),
                archive_sha256=events[-1]['archive_sha256'], curve_sha256=fingerprint(events),
                checkpoints=history['checkpoints'], common_C=absolute,
                fits=expected_fits, steps=steps, training_s=training_s,
                models_sha256=fingerprint(model_rows),
                valid_predictions={g:diagnostics[g]['valid_predictions'] for g in 'ME'})


def status_snapshot(engine):
    """Record only already-accounted quantities even when transactions are open."""
    a = engine.accounting()
    return dict(logical=a['logical'],physical=a['physical'],ticks=a['ticks'])
