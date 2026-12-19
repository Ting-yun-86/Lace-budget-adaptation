"""Post-hoc purchase diagnostics for a completed, single technical rehearsal.

The default command reads only the public tables. The private export requires
the unchanged local block, its final audit and the original report. It never
advances the experiment, calls an API or writes into the source tree.
"""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import fmean
from typing import NamedTuple

from design.graded_bridge import rule_id
from design.proposal_space import SEEDS
from design.rehearsal import ARMS, PROMPT, grid, schema
from scripts.graded_public import DEFAULT as PILOT, PLAN, ROOT, need, read_table
from scripts import rehearsal_labels as labels
from scripts.rehearsal_public import verify as audit_report
from src.m1 import fingerprint

PUBLIC = ROOT/'registry/graded/rehearsal-v1.1'
STARTS = [rule_id(s) for s in SEEDS]
COSTS = (60, 150, 300, 450, 600)
COLUMNS = ('arm','slot','problem','seed','first_t','stage','pool','bought','replaced')


class Outcome(NamedTuple):
    m_pass: int
    strict: int
    e_total: int
    e_hit: int
    feasible: int
    first_cost: float | None
    curve: tuple


def switch_row(arm, slot, task, probe):
    """Discard ordinal sets after counting the first split of an identical prefix."""
    row = dict(arm=arm, slot=slot, problem=task['problem'], seed=task['seed'])
    if probe is None:
        return row | dict.fromkeys(COLUMNS[4:])
    sets = []
    for name in ('pool','child_ids','parent_ids'):
        ids = set(probe[name])
        need(len(ids)==len(probe[name]),'repeated_ordinal')
        sets.append(ids)
    pool, child, parent = sets
    need(len(child)==len(parent) and child!=parent and (child|parent)<=pool, 'unequal_purchase')
    return row | dict(first_t=probe['t'], stage=probe['stage'], pool=len(pool),
                      bought=len(child), replaced=len(child-parent))


def cells_by_rule(cells):
    initial, index, signatures = {}, {}, {}
    for r in cells:
        pair = r['problem'],r['seed']
        key = (r['arm'],r['role'],r['rule_sha256'],*pair)
        after = r['E']-20
        before = r['feasible']-r['e_hit']
        first = r['first_feasible_C']
        need(all(type(r[k]) is int for k in ('E','m_pass','strict','e_hit','feasible'))
             and 0<=r['m_pass']<=1480 and after==min(280,r['m_pass'])
             and 0<=r['strict']<=20 and (r['m_pass']<=280 or r['strict']>0)
             and 0<=r['e_hit']<=after and 0<=before<=20, 'supply')
        need((r['feasible']==0 and first is None and r['raw_hv']==0) or
             (r['feasible']>0 and first is not None and 24<=first<=r['C']
              and (first==24)==(before>0)), 'first_feasible')
        stamp = before, r['initial_hv']
        need(initial.setdefault(pair, stamp)==stamp and (before or r['initial_hv']==0),
             'initial_mismatch')
        curve = [r['initial_hv']]+[r['hv_at_C%d'%b] for b in COSTS]
        need(0<=curve[0] and all(a<=b+1e-12 for a,b in zip(curve,curve[1:]))
             and curve[-1]==r['raw_hv'] and 0<=r['max_hv_error']<=1e-12
             and all(v==0 for b,v in zip(COSTS,curve[1:]) if first is None or b<first)
             and all(v==r['raw_hv'] for b,v in zip(COSTS,curve[1:]) if b>=r['C']),
             'utility_curve')
        need(isfinite(r['elapsed_s']) and 0<r['training_s']<=r['elapsed_s'], 'timing')
        sig = Outcome(r['m_pass'],r['strict'],r['E'],r['e_hit'],r['feasible'],first,tuple(curve))
        # Paired comparisons exclude clock readings.
        need(key not in index and signatures.setdefault(key[1:],sig)==sig, 'repeated_rule')
        index[key] = sig
    return index


def check_switches(cells, proposals, switches, protocol):
    index = cells_by_rule(cells)
    pairs = grid(protocol,'development')
    positions = {(a,h):i for a in ARMS for i,h in enumerate(STARTS,1)}
    seen, expected = {}, set()
    for row in switches:
        key = tuple(row[k] for k in COLUMNS[:4])
        need(tuple(row)==COLUMNS and key not in seen, 'switch_schema_or_duplicate')
        seen[key] = row
    diagnostics = {}
    for arm in ARMS:
        counts = dict(comparisons=0, switched=0, M=0, E=0, higher=0, tied=0, lower=0,
                      empty_to_feasible=0, feasible_to_empty=0)
        diagnostics[arm] = counts
        for q in proposals:
            if q['arm']!=arm or q['status']!='accepted':
                continue
            positions[arm,q['child_sha256']] = q['slot']+2
            witness = None
            for pair in pairs:
                key = arm,q['slot'],*pair
                expected.add(key)
                need(key in seen, 'missing_switch')
                row = seen[key]
                def values(which):
                    return index[arm,'development',q[which+'_sha256'],*pair]
                child, parent = values('child'),values('parent')
                counts['comparisons'] += 1
                delta = child.curve[-1]-parent.curve[-1]
                counts['higher' if delta>0 else 'lower' if delta<0 else 'tied'] += 1
                counts['empty_to_feasible'] += int(parent.feasible==0<child.feasible)
                counts['feasible_to_empty'] += int(child.feasible==0<parent.feasible)
                if row['stage'] is None:
                    need(all(row[k] is None for k in COLUMNS[4:]) and child==parent,
                         'unchanged_path')
                    continue
                t,stage,n,k,changed = (row[k] for k in COLUMNS[4:])
                need(all(type(v) is int for v in (t,n,k,changed)) and 1<=t<=20
                     and 1<=changed<=min(k,n-k) and
                     ((stage=='M' and n==179 and k==74) or
                      (stage=='E' and 14<=k<=14*t and n<=74*t
                       and min(child.strict,parent.strict)>0)),
                     'switch_bounds')
                if witness is None:
                    witness = stage,t
                need(witness[0]==stage, 'different_edit_trees')
                counts['switched'] += 1
                counts[stage] += 1
            need(q['changed']==(witness is not None) and (witness or (None,None))==
                 (q['first_witness_stage'],q['first_witness_t']), 'witness_mismatch')
    need(set(seen)==expected, 'unexpected_switch')
    for c in cells:
        if c['role']=='development':
            pos = positions[c['arm'],c['rule_sha256']]
            i = pairs.index((c['problem'],c['seed']))+1
            need(c['task_id']=='RHS-%s-D%02d-%d'%(c['arm'][0].upper(),pos,i), 'task_mapping')
    return diagnostics


def paired_block(families, expected, rows):
    """Within one block, average seeds by task, tasks by family, families equally.

    Each element of rows is (task, seed, first utility, second utility). Status
    adjudication is upstream. This reducer must never impute a missing outcome.
    """
    pairs = set(expected)
    need(pairs and len(pairs)==len(expected) and {p for p,_ in pairs}==set(families),
         'paired_design')
    by_problem = defaultdict(list)
    for problem,seed,g,m in rows:
        need((problem,seed) in pairs and all(type(v) in (int,float) and isfinite(v)
             and v>=0 for v in (g,m)), 'invalid_or_duplicate_pair')
        pairs.remove((problem,seed))
        by_problem[problem].append((g,m))
    need(not pairs,'incomplete_pair')
    def means(items):
        return tuple(fmean(x) for x in zip(*items,strict=True))
    by_family = defaultdict(list)
    for problem,values in by_problem.items():
        by_family[families[problem]].append(means(values))
    first,second = means([means(v) for v in by_family.values()])
    return first,second,first-second


def cost_profile(cells, protocol, meta):
    expected = grid(protocol,'mock_test')
    families = {'MW7':'MW','LIRCMOP1':'LIRCMOP'}
    test = {(c['arm'],c['problem'],c['seed']):c for c in cells if c['role']=='mock_test'}
    need(len(test)==len(expected)*2, 'incomplete_delivery')
    result = []
    for cost in COSTS:
        values = []
        for p,s in expected:
            utilities = [test[a,p,s]['hv_at_C%d'%cost]/4 for a in ARMS]
            values.append((p,s,*utilities))
        g,m,d = paired_block(families,expected,values)
        result.append(dict(C=cost, gpt_U=g, mutation_U=m, delta_U=d,
                           higher=sum(x>y for _,_,x,y in values),
                           tied=sum(x==y for _,_,x,y in values),
                           lower=sum(x<y for _,_,x,y in values)))
    need(abs(d-meta['mock_difference'])<=1e-12 and all(
         abs(result[-1][a+'_U']-meta['mock_test_mean_U'][a])<=1e-12 for a in ARMS),
         'terminal_difference')
    return result


def influence(paired, protocol):
    """Post-hoc sensitivity only. Keep equal family weights after each omission."""
    expected = grid(protocol,'mock_test')
    families = {'MW7':'MW','LIRCMOP1':'LIRCMOP'}
    rows = [(r['problem'],r['seed'],r['gpt_U'],r['mutation_U']) for r in paired]
    need(len(expected)==len(rows)==4 and [r[:2] for r in rows]==expected,
         'influence_pairs')
    result = []
    for i,(p,s,g,m) in enumerate(rows):
        subset = rows[:i]+rows[i+1:]
        _,_,delta = paired_block(families,expected[:i]+expected[i+1:],subset)
        result.append(dict(problem=p,seed=s,mean_contribution=(g-m)/4,
                           family_weighted_delta_without_pair=delta))
    return result


def check_finalists(cells, matches, protocol):
    """Equal purchases imply equal aggregate outcomes. The converse need not hold."""
    outcomes = cells_by_rule(cells)
    need(set(matches)==set(ARMS), 'finalist_arms')
    roles = {'development','mock_validation'}
    for arm in ARMS:
        hashes = sorted({h for a,role,h,_,_ in outcomes if a==arm and role=='mock_validation'})
        need(len(hashes)==2 and set(matches[arm])==roles,'finalist_roles')
        for role in roles:
            n = matches[arm][role]
            equal = sum(outcomes[arm,role,hashes[0],p,s]==outcomes[arm,role,hashes[1],p,s]
                        for p,s in grid(protocol,role))
            need(type(n) is int and 0<=n<=equal,'finalist_equality_bound')


def checks(folder, switches, label_counts, finalist_matches):
    audit_report(folder)
    meta = json.loads((folder/'summary.json').read_bytes())
    cfg = json.loads((ROOT/'configs/graded/rehearsal-v1.json').read_bytes())
    protocol = json.loads((PLAN/'protocol.json').read_bytes())
    pilot = json.loads((PILOT/'summary.json').read_bytes())['decision']
    need(meta['pilot_sha256']==fingerprint(pilot) and pilot['verdict']['passed'] is True
         and pilot['source_sha']==cfg['require_pilot_sha']
         and set(meta['decision']['winners'])==set(ARMS)
         and meta['prompt_sha256']==sha256(PROMPT.encode('ascii')).hexdigest()
         and meta['schema_sha256']==fingerprint(schema()) and meta['scoring']==cfg['score']
         and meta['decision']['id']==cfg['id'] and meta['automatic_retries']==0
         and meta['solves_reused']==0 and meta['public_winners']==sum(
             v in STARTS for v in meta['decision']['winners'].values()), 'registration')
    proposals = read_table(folder/'proposals.csv')
    for q in proposals:
        if not q['changed']:
            need(q['first_witness_stage'] is None and q['first_witness_t'] is None,
                 'spurious_witness')
        if q['status']=='accepted' and not q['changed']:
            need(q['dev_delta_U']==0, 'unchanged_utility')
        if q['status']=='invalid':
            need(q['regions'] is None, 'invalid_regions')
    cells = read_table(folder/'cells.csv')
    diag = check_switches(cells, proposals, switches, protocol)
    labels.validate(label_counts,cells)
    check_finalists(cells,finalist_matches,protocol)
    return dict(role='post_hoc_descriptive', formal_blocks=0, by_arm=diag,
                mock_test_by_cost=cost_profile(cells,protocol,meta),
                mock_influence=influence(read_table(folder/'paired.csv'),protocol),
                identical_finalist_paths=finalist_matches,
                decision_sha256=fingerprint(meta['decision']), count=len(switches),
                switches_sha256=fingerprint(switches), labels_sha256=fingerprint(label_counts))


def verify(folder=PUBLIC):
    stored = json.loads((folder/'diagnostics.json').read_bytes())
    result = checks(folder, read_table(folder/'switches.csv'), read_table(folder/'labels.csv'),
                    stored['identical_finalist_paths'])
    need(result==stored,'diagnostic_drift')
    return result


def export():
    from scripts.graded_report import save, table
    from scripts.rehearsal_panel import Block, CFG, HOME, load, pilot
    folder = HOME.parent/'rehearsal-v1.1-summary'
    block = Block(load(CFG), load(pilot.PROTOCOL))
    need(block.run()==load(folder/'summary.json')['decision'], 'unaudited_block')
    rows = []
    for arm in ARMS:
        for q in block.slots[arm]:
            if q['status']=='accepted':
                for report,trace in block.panels[arm]['development'][q['child']]:
                    rows.append(switch_row(arm,q['slot'],report['task'],trace['probe']))
    label_counts, matches = labels.aggregate(block,HOME)
    result = checks(folder, rows, label_counts, matches)
    save(folder/'labels.csv',table(label_counts))
    save(folder/'switches.csv',table(rows) if rows else ','.join(COLUMNS)+'\n')
    save(folder/'diagnostics.json',json.dumps(result,indent=2)+'\n')
    return verify(folder)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--export', action='store_true', help='Private audited data required')
    mode.add_argument('--data', type=Path, default=PUBLIC)
    args = parser.parse_args()
    print(json.dumps(export() if args.export else verify(args.data)))
