"""Post-hoc identifiability check on *purchased* labels from two exposed tasks.

An interpreter with access to benchmark-specific equations could reconstruct
the signs of these constraints. This module is independent of rule selection.
It never computes a value for a skipped purchase or invokes a problem backend.
"""
from collections import Counter
import json
from math import atan2, isfinite, sin

from scripts.graded_public import need
from src.m1 import fingerprint

GROUPS = ('M','E')
PROBLEMS = ('MW7','LIRCMOP1')
FIELDS = ('problem','group','bought','sign_matches','abs_le_1e_12','equal_zero')


def from_features(problem, group, first_variable, objectives):
    """Use only values available before the purchase, plus public equations."""
    need(problem in PROBLEMS and group in GROUPS,'exposed_tasks_only')
    u,v = objectives
    if problem=='MW7':
        d = u*u+v*v
        wave = sin(4*atan2(v,u))
        return d-(1.2+.4*wave**16)**2 if group=='M' else (1.15-.2*wave**8)**2-d
    residual = u-first_variable if group=='M' else v-(1-first_variable**2)
    return (.5-residual)*(.51-residual)


def count_cell(problem, batches):
    """Inputs are committed command responses in purchase order."""
    counts = {g:Counter() for g in GROUPS}
    points = {}
    for b in batches:
        group = b['group']
        need(group in ('F',*GROUPS),'unknown_group')
        for result in b['results']:
            x = tuple(result['point'])
            values = result['value']
            if group=='F':
                need(x not in points and len(values)==2 and all(map(isfinite, values)), 'F_order')
                points[x] = (tuple(values),set())
                continue
            need(x in points and len(values)==1, 'F_missing')
            f, seen = points[x]
            need(group not in seen and (group=='M' or 'M' in seen), 'purchase_order')
            seen.add(group)
            paid = values[0]
            proxy = from_features(problem,group,x[0],f)
            need(isfinite(paid) and isfinite(proxy), 'nonfinite_value')
            c = counts[group]
            c['bought'] += 1
            c['sign_matches'] += int((paid<=0)==(proxy<=0))
            c['abs_le_1e_12'] += int(abs(paid)<=1e-12)
            c['equal_zero'] += int(paid==0)
    return counts


def committed_path(batches, stamps):
    """Preserve exact batch order and coordinates in memory, export only equality."""
    for batch in batches:
        stamps.append(fingerprint([batch['group'],[r['point'] for r in batch['results']]]))
        yield batch


def aggregate(block, home):
    """Requires previously verified summaries and sealed private ledgers."""
    from scripts.read_sealed import open_sealed
    need((home/'decision.json').is_file() and not block.advance and not block.propose,
         'completed_replay_only')
    results = {(p,g):Counter() for p in PROBLEMS for g in GROUPS}
    paths = {}
    for receipt,summary in zip(block.receipts,block.summaries,strict=True):
        task = summary['task']
        need(task['task_id']==receipt['task_id'] and summary['formal_sample'] is False,
             'task_mismatch')
        with open_sealed(home/task['task_id'],receipt['ledger_sha256']) as (e,_,_):
            commands = e.db.execute("SELECT response FROM commands WHERE state='committed' ORDER BY rowid")
            stamps = []
            batches = committed_path((json.loads(r[0]) for r in commands), stamps)
            counts = count_cell(task['problem'],batches)
            key = (task['arm'],task['role'],task['rule'],task['problem'],task['seed'])
            need(key not in paths and stamps, 'unique_panel_entry')
            paths[key] = fingerprint(stamps)
        for g in GROUPS:
            need(counts[g]['bought']==summary['logical'][g], 'ledger_denominator')
            results[task['problem'],g].update(counts[g])
    rows = [dict(problem=p,group=g,**{k:v[k] for k in FIELDS[2:]}) for (p,g),v in results.items()]
    finalists = {}
    for arm,panels in block.panels.items():
        first,second = panels['mock_validation']
        finalists[arm] = {}
        for role in ('development','mock_validation'):
            pairs = {(r['task']['problem'],r['task']['seed']) for r,_ in panels[role][first]}
            need(len(pairs)==4, 'finalist_grid')
            finalists[arm][role] = sum(paths[arm,role,first,p,s]==paths[arm,role,second,p,s]
                                      for p,s in pairs)
    return rows,finalists


def validate(rows, cells):
    """Only public denominators and ranges are independently recoverable here."""
    totals = {(p,g):sum(c[g] for c in cells if c['problem']==p) for p in PROBLEMS for g in GROUPS}
    for r in rows:
        key = r['problem'],r['group']
        need(tuple(r)==FIELDS and key in totals and all(type(r[k]) is int for k in FIELDS[2:])
             and 0<=r['sign_matches']<=r['bought']==totals.pop(key)
             and 0<=r['equal_zero']<=r['abs_le_1e_12']<=r['bought'], 'label_totals')
    need(not totals, 'incomplete_label_panel')
