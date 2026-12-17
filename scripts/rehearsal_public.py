"""Recompute selection, scores and spending from the redacted rehearsal tables."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import fmean

from design.graded_bridge import rule_id
from design.proposal_space import SEEDS
from design.rehearsal import ARMS, ROLES, grid
from scripts.graded_public import need, read_table
from src.m1 import fingerprint

ROOT = Path(__file__).resolve().parents[1]
STARTS = {rule_id(r) for r in SEEDS}


def check(data, outcome, cfg, protocol):
    cells, rules = data['cells'],data['rules']
    props, usage = data['proposals'], data['usage']
    need(len(usage)==outcome['generation_requests']==6 and len(props)==12
         and len(cells)==outcome['completed']==4*len(rules)<=88 and len(data['paired'])==4
         and outcome['unresolved']==0 and outcome['formal_sample'] is False
         and outcome['formal_test_released'] is False, 'panel_size')
    groups = defaultdict(dict)
    tasks = set()
    for c in cells:
        key = c['arm'],c['role'],c['rule_sha256']
        pair = c['problem'],c['seed']
        need(c['task_id'] not in tasks and key[0] in ARMS and key[1] in ROLES
             and pair in grid(protocol,key[1]) and pair not in groups[key]
             and c['F']==3600 and c['M']==1500 and c['fits']==20
             and 20<=c['E']<=300 and c['C']==300+c['E']
             and c['U']==c['raw_hv']/4 and 0<=c['U']<=1 and c['max_hv_error']<=1e-12,
             'cell')
        tasks.add(c['task_id'])
        groups[key][pair] = c
    totals = {g:sum(r[g] for r in cells) for g in 'FME'}
    need(totals==outcome['counts'] and outcome['fits']==20*len(cells)
         and outcome['ticks']==totals['M']+5*totals['E']==outcome['C']*5<=264000, 'solver_cost')
    order, shape = {}, {}
    for row in rules:
        a,role,h = k = row['arm'],row['role'],row['rule_sha256']
        need(k not in order and k in groups and len(groups[k])==row['n']==4
             and row['public_start']==(h in STARTS) and 0<=row['branches']<=4
             and shape.setdefault(h,row['branches'])==row['branches']
             and row['mean_U']==fmean(r['U'] for r in groups[k].values()), 'rule_score')
        order[k] = (-row['mean_U'],row['branches'],h)
    need(set(order)==set(groups),'unknown_rule')
    for arm in ARMS:
        def ranking(role):
            return {h:s for (a,r,h),s in order.items() if a==arm and r==role}
        dev = ranking('development')
        known = STARTS.copy()
        slots = sorted((q for q in props if q['arm']==arm),key=lambda q:q['slot'])
        need(STARTS<=set(dev) and len(slots)==6, 'starts_or_slots')
        changed = 0
        for i,q in enumerate(slots):
            if i%2==0:
                parents = sorted(known,key=dev.get)[:2]
            h = q['child_sha256']
            p = q['parent_sha256']
            need(p==parents[i%2] and q['slot']==i+1 and q['generation']==i//2+1,
                 'selection')
            if q['status']=='accepted':
                need(h in dev and h not in known and 0<=q['regions']<=160
                     and q['dev_delta_U']==dev[p][0]-dev[h][0], 'edit')
                known.add(h)
                if q['changed']:
                    need(q['regions']>0 and q['first_witness_stage'] in ('M','E') and
                         1<=q['first_witness_t']<=20, 'witness')
                    changed += 1
            else:
                need((q['status']=='invalid' and h is None or
                      q['status']=='duplicate' and h in known and h!=p) and not q['changed']
                     and q['dev_delta_U'] is None, 'spent_slot')
        valid = ranking('mock_validation')
        need(known==set(dev) and set(valid)==set(sorted(dev,key=dev.get)[:2]), 'finalists')
        winner = min(valid,key=valid.get)
        need(set(ranking('mock_test'))=={winner} and outcome['winners'][arm]==winner,
             'delivery')
        arm_verdict = dict(accepted=len(known)-2, changed=changed, delivered_start=winner in STARTS)
        need(outcome['verdict']['by_arm'][arm]==arm_verdict, 'witness_count')
    threshold = protocol['rehearsal']['min_new_rules_changing_selection_per_arm']
    need(outcome['verdict']['passed']==all(outcome['verdict']['by_arm'][a]['changed']>=threshold
                                           for a in ARMS), 'decision')
    results = {}
    for a in ARMS:
        results[a] = groups[a,'mock_test',outcome['winners'][a]]
    for row,k in zip(data['paired'],grid(protocol,'mock_test'),strict=True):
        need((row['problem'],row['seed'])==k and row['delta_U']==row['gpt_U']-row['mutation_U']
             and all(row[a+'_'+key]==results[a][k][key] for a in ARMS for key in ('C','U')),
             'paired_delivery')
    rates = cfg['usd_nano_per_token']
    for i,u in enumerate(usage,1):
        n,cache,out = u['input_tokens'],u['cached_tokens'],u['output_tokens']
        fee = rates['input']*(n-cache)+rates['cached']*cache+rates['output']*out
        need(i==u['slot'] and 0<=cache<=n<=cfg['reserved_input_tokens']
             and 0<=out<=cfg['max_output_tokens'] and fee==u['estimated_usd_nano']
             and fee<=1000*cfg['reserve_per_request_usd_micros'], 'usage')
    need(sum(u['estimated_usd_nano'] for u in usage)==outcome['estimated_usd_nano']
         <=1000*cfg['max_total_usd_micros'], 'money')
    return {a:fmean(c['U'] for c in results[a].values()) for a in ARMS}


def verify(folder):
    cfg = json.loads((ROOT/'configs/graded/rehearsal-v1.json').read_bytes())
    proto = json.loads((ROOT/'docs/experiments/graded-evaluation-v1/protocol.json').read_bytes())
    meta = json.loads((folder/'summary.json').read_bytes())
    data = {}
    for name in ('cells','rules','proposals','usage','paired'):
        data[name] = rows = read_table(folder/(name+'.csv'))
        need(meta['tables'][name]==dict(count=len(rows),sha256=fingerprint(rows)), 'table_'+name)
    result = check(data,meta['decision'],cfg,proto)
    tokens = {k:sum(u[k] for u in data['usage'])
              for k in ('input_tokens','cached_tokens','output_tokens')}
    need(meta['mock_test_mean_U']==result and meta['formal_blocks']==0
         and meta['mock_difference']==result['gpt']-result['mutation']
         and meta['model']==cfg['model'] and meta['tokens']==tokens, 'inconsistent_export')
    return dict(aggregate_checks=True, private_receipts_verified_here=False,
                mock_test_mean_U=result, technical_pass=meta['decision']['verdict']['passed'])


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT/'registry/graded/rehearsal-v1.1')
    print(json.dumps(verify(parser.parse_args().data)))
