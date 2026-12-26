"""Post hoc sensitivity of GG to a spending cap using complete batches only.

The three registered prices are exact. Elsewhere we take the last completed
batch at or below each integer cap. The cap is not a claim of equal spending.
Only private_curves reads sealed development ledgers. No optimizer is invoked.
"""
import argparse
from bisect import bisect_right
import csv
import json
from statistics import fmean
import sys

from scripts import graded_timing as gt
from scripts.graded_public import need, read_table
from src.m1 import fingerprint


CAPS = range(130, 341)
SOURCE = 'ae668bdd5a9cd254b6893d85ac9b64c259aa117b'
FILE = 'cap-sensitivity.csv'


def source(folder):
    gt.verify(folder)
    decision = json.loads((folder / 'summary.json').read_bytes())['decision']
    need(decision['source_sha'] == SOURCE, 'registration')
    return read_table(folder / 'cells.csv'), decision


def completed(events, caps):
    """Return paid ticks and U of whole batches, including the right endpoint."""
    ticks, utilities = [], []
    for t, hv in events:
        need(type(t) is int and 0 <= t <= 3000 and 0 <= hv <= 4 and
             (not ticks or (t >= ticks[-1] and hv/4 >= utilities[-1] - 1e-12 and
                            (t != ticks[-1] or hv/4 == utilities[-1]))), 'curve')
        ticks.append(t)
        utilities.append(hv/4)
    need(ticks, 'missing_events')
    out = {}
    for c in caps:
        need(type(c) is int and 0 <= c <= 600, 'cap')
        i = bisect_right(ticks, 5*c) - 1
        out[c] = (ticks[i], utilities[i]) if i >= 0 else (0, 0.)
    return out


def private_curves(cells, decision):
    from scripts.graded_timing_panel import HOME, old
    from scripts.read_sealed import open_sealed
    from src.m3_metrics import replay

    folders = [(old.HOME if r['reused'] else HOME) / r['task_id'] for r in cells]
    seals = [json.loads((f / 'seal.json').read_bytes()) for f in folders]
    need(decision == json.loads((HOME / 'decision.json').read_bytes()) and
         fingerprint(seals) == decision['receipts_sha256'] and
         len(set(s['ledger_sha256'] for s in seals)) == len(cells) == 192, 'receipts')
    records = {}
    for folder, cell, seal in zip(folders, cells, seals, strict=True):
        need(seal['task_id'] == cell['task_id'] == folder.name, 'identity')
        with open_sealed(folder, seal['ledger_sha256']) as (engine, _, _):
            result = replay(engine)
        first = result['first_feasible']
        events = [(v['ticks'], v['HV']) for v in result['events']]
        need(result['completed'] and events[-1] == (5*cell['C'], 4*cell['U']) and
             (json.loads(first)['ticks']/5 if first else None) == cell['first_feasible_C'],
             'terminal')
        curve = completed(events, CAPS)
        need(all(curve[c] == (5*c, cell[f'U_C{c}']) for c in gt.TARGETS), 'registered')
        records[cell['task_id']] = curve
    return records


def aggregate(cells, curves):
    rows = []
    for group, seeds in gt.COHORTS.items():
        keys = [(p,s) for s in seeds for p in gt.ec.PROBLEMS]
        index = {(r['problem'], r['seed'], r['mode']): curves[r['task_id']]
                 for r in cells if r['cohort'] == group}
        for cap in CAPS:
            row = dict(cohort=group, cap=cap)
            for mode in gt.MODES:
                values = [index[p,s,mode][cap] for p,s in keys]
                row['U_'+mode] = fmean(u for _,u in values)
                row['ticks_'+mode] = sum(t for t,_ in values)
                row['exact_'+mode] = sum(t == cap*5 for t,_ in values)
            delta = {(p,s):index[p,s,'on'][cap][1] - index[p,s,'off'][cap][1] for p,s in keys}
            loo = [fmean(v for (_,s),v in delta.items() if s != drop) for drop in seeds]
            row.update(delta=fmean(delta.values()), loo_min=min(loo), loo_max=max(loo))
            rows.append(row)
    return rows


def build():
    cells, decision = source(gt.PUBLIC)
    return aggregate(cells, private_curves(cells, decision))


def emit(rows, stream):
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)


def validate(rows, cells):
    index = {(r['cohort'],r['cap']): r for r in rows}
    need(len(rows) == len(index) and list(index) == [(g,c) for g in gt.COHORTS for c in CAPS],
         'grid')
    for group, seeds in gt.COHORTS.items():
        paths = {mode:[r for r in cells if r['cohort']==group and r['mode']==mode]
                 for mode in gt.MODES}
        n = len(seeds)*len(gt.ec.PROBLEMS)
        need(all(len(v) == n for v in paths.values()), 'denominator')
        prev = None
        for cap in CAPS:
            row = index[group,cap]
            for mode, subset in paths.items():
                u,t,k = (row[prefix+mode] for prefix in ('U_', 'ticks_', 'exact_'))
                need(type(t) is type(k) is int and 0 <= k <= n and 0 <= u <= 1 and
                     5*cap*k <= t <= 5*cap*n-(n-k) and
                     u <= sum(r['first_feasible_C'] is not None and r['first_feasible_C'] <= cap
                              for r in subset)/n + 1e-12, 'prefix')
                if prev:
                    need(t >= prev['ticks_'+mode] and u >= prev['U_'+mode] - 1e-12, 'order')
                if cap in gt.TARGETS:
                    need(k == n and t == 5*cap*n and
                         u == fmean(r[f'U_C{cap}'] for r in subset), 'paid_anchor')
            if cap <= 150:
                need(all(row[p+a] == row[p+b] for a,b in [('off','late'),('on','early')]
                         for p in ('U_', 'ticks_', 'exact_')), 'shared_prefix')
            need(abs(row['delta'] - (row['U_on'] - row['U_off'])) < 1e-12 and
                 -1 <= row['loo_min'] <= row['delta']+1e-12 and
                 row['delta']-1e-12 <= row['loo_max'] <= 1, 'contrast')
            if cap in gt.TARGETS:
                def effect(drop):
                    def score(mode):
                        return fmean(r[f'U_C{cap}'] for r in paths[mode] if r['seed']!=drop)
                    return score('on') - score('off')
                omitted = [effect(s) for s in seeds]
                need(abs(row['loo_min']-min(omitted)) < 1e-12 and
                     abs(row['loo_max']-max(omitted)) < 1e-12, 'omissions')
            prev = row


def verify(folder=gt.PUBLIC):
    cells, _ = source(folder)
    rows = read_table(folder / FILE)
    validate(rows, cells)
    need(fingerprint(rows) == '616df1991c532af3c777bb74495416d20878dfbfdb3d3811931f1663fae31225', 'published_curve')
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-replay', action='store_true')
    args = parser.parse_args()
    if args.private_replay:
        data = build()
        validate(data, read_table(gt.PUBLIC / 'cells.csv'))
        emit(data, sys.stdout)
    else:
        data = verify()
        print(json.dumps(dict(verified=True, caps=len(CAPS), cohorts=len(gt.COHORTS),
                              rows=len(data), added_solves=0)))
