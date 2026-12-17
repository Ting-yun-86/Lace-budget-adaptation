"""Offline consistency check on aggregate public PIL exports. No ledger access.

This cannot authenticate point identities, policies or actions. Those checks
require the separate private audit. No dispatch or API modules are used here.
"""
import argparse
import csv
import json
from pathlib import Path

from src.m1 import fingerprint

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT/'docs/experiments/graded-evaluation-v1'
DEFAULT = ROOT/'registry/graded/pilot-v1.1'


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def typed(value):
    if not value:
        return None
    if value in ('True','False'):
        return value=='True'
    try:
        return json.loads(value)
    except ValueError:
        return value


def read_table(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        need(reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames), 'headers')
        result = []
        for row in reader:
            need(None not in row and None not in row.values(), 'ragged_row')
            result.append({key:typed(v) for key,v in row.items()})
        return result


def check_panel(cells, rounds, cfg):
    expected = {(p,s,g) for p in cfg['problems'] for s in cfg['seeds'] for g in cfg['arms']}
    by_run = {c['task_id']:{} for c in cells}
    need(len(by_run)==len(cells)==cfg['tasks']==32 and len(rounds)==640,'panel_size')
    for r in rounds:
        need(r['task_id'] in by_run and type(r['t']) is int and 1<=r['t']<=20, 'round_key')
        t = by_run[r['task_id']]
        need(r['t'] not in t, 'duplicate_round')
        t[r['t']] = r
    gate = cfg['gate']
    eligible = {p:[] for p in cfg['problems']}
    gain = {p:[] for p in cfg['problems']}
    starts = {}
    for c in cells:
        p,s,g = key = (c['problem'],c['seed'],c['group'])
        need(key in expected and c['status']=='completed' and c['verified'] is True
             and c['F']==3600 and c['M']==1500 and c['fits']==20 and c['max_hv_error']<=1e-12,
             'cell_status')
        expected.remove(key)
        initial = c['initial_hv']
        need(starts.setdefault((p,s),initial)==initial and 0<=initial<=4, 'initial_hv')
        previous = initial
        passed = spent = strict = swaps = changed = hits = 0
        trace = by_run[c['task_id']]
        need(len(trace)==20, 'missing_round')
        for t in range(1,21):
            r = trace[t]
            waiting = passed-spent
            available = 14*t-spent
            new = r['new_m_pass']
            need((r['problem'],r['seed'],r['group'])==key and type(new) is int and
                 0<=new<=74 and r['prior_wait']==waiting and r['pool']==waiting+new and
                 r['e_available']==available,'queue')
            k = min(available,waiting+new)
            passed += new
            spent += k
            choice = passed>14*t
            strict += choice
            need(r['strict']==int(choice) and r['e_buy']==k and r['wait_end']==passed-spent
                 and r['credit_end']==14*t-spent and r['cumulative_m_pass']==passed
                 and 0<=r['e_hit']<=k and r['C']==(120+74*t+5*spent)/5,
                 'release_or_cost')
            hits += r['e_hit']
            n = r['shadow_count']
            if g==gate['arm'] and k:
                need(type(n) is int and 0<=n<=int(choice)*k and r['shadow_rate']==n/k, 'switch')
                swaps += n
                changed += n>0
            else:
                need(n is None and r['shadow_rate'] is None, 'missing_is_not_zero')
            need(previous<=r['raw_hv']<=4 and (r['e_hit'] or r['raw_hv']==previous), 'trajectory')
            previous = r['raw_hv']
        need(c['raw_hv']==previous and c['gain']==previous-initial and c['m_pass']==passed
             and c['E']==20+spent and c['strict_rounds']==strict and c['C']==r['C']
             and c['waiting']==passed-spent and c['unused']==280-spent and c['e_hit']==hits
             and c['feasible']==c['initial_feasible']+hits, 'summary')
        if g==gate['arm']:
            need(changed==c['shadow_rounds'] and swaps==c['strict_swapped'], 'shadow_summary')
            if strict>=gate['min_strict_rounds_per_seed'] and changed>=gate[
                    'min_shadow_switch_rounds_per_qualifying_seed']:
                eligible[p].append(s)
                if previous>initial:
                    gain[p].append(s)
    need(not expected,'incomplete')
    by = {}
    for p in cfg['problems']:
        by[p] = dict(qualifying_seeds=sorted(eligible[p]),gain_seeds=sorted(gain[p]),
                     passed=len(eligible[p])>=gate['min_qualifying_seeds_within_same_problem']
                     and len(gain[p])>=gate['min_qualifying_seeds_with_HV_gain'])
    return dict(passed=sum(x['passed'] for x in by.values())>=gate['min_qualifying_problems'],
                by_problem=by,dispatch_enabled=False)


def verify(folder):
    meta = json.loads((folder/'summary.json').read_bytes())
    cfg = json.loads((PLAN/'protocol.json').read_bytes())['PIL']
    data = {}
    for name,n in dict(cells=32,rounds=640,paired=8,arms=8).items():
        data[name] = rows = read_table(folder/(name+'.csv'))
        need(len(rows)==n and meta['tables'][name]==dict(count=n,sha256=fingerprint(rows)),
             'changed_table_'+name)
    cells = data['cells']
    matrix = {r['task_id']:(r['problem'],r['seed'],r['group'])
              for r in read_table(PLAN/'run_matrix.csv') if r['phase']=='PIL'}
    need(matrix=={r['task_id']:(r['problem'],r['seed'],r['group']) for r in cells}, 'run_matrix')
    decision = meta['decision']
    counts = {g:sum(c[g] for c in cells) for g in 'FME'}
    ticks = counts['M']+5*counts['E']
    verdict = check_panel(cells,data['rounds'],cfg)
    need(verdict==decision['verdict'] and decision['counts']==counts
         and decision['C']==ticks/5<=cfg['C_max_total'] and ticks==decision['ticks']
         and decision['formal_sample'] is False and decision['generation_requests']==0
         and decision['completed']==32 and decision['unresolved']==0 and decision['fits']==640,
         'decision')
    return dict(aggregate_checks=True, raw_ledgers_verified_here=False,
                tasks=32, rounds=640, counts=counts, C=ticks/5, verdict=verdict)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=DEFAULT)
    print(json.dumps(verify(parser.parse_args().data)))
