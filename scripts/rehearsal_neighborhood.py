"""Post-hoc first-divergence audit of every single edit of the public starts.

The default is an offline aggregate check. The private path needs eight sealed
development ledgers. It intercepts calls only during isolated read-only replay.
No dispatch, model training, counterfactual labels or alternative utilities.
"""
import argparse
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from design import decision_core as core, graded_selector as selector, proposal_space as space
from design.graded_bridge import rule_id
from scripts.graded_public import PLAN, ROOT, need, read_table
from scripts.rehearsal_diagnostics import PUBLIC, verify
from src.m1 import fingerprint

CLASSES = ('dormant', 'forced', 'same_set', 'switch')
GROUPS = ('M','E')
HOME = ROOT/'artifacts/graded/20261214/RHS-v1.1-20261216'


def catalog(start):
    """Disjoint edit sets here are checked, not assumed by the probability calculation."""
    out = {}
    for group, edits in sorted(space.neighborhood(start).items()):
        for kind, variants in sorted(edits.items()):
            for payload in sorted(variants):
                key = sha256(payload).hexdigest()
                need(key not in out, 'shared_edit_outcome')
                out[key] = (group,kind,space.decode(payload)[group])
    return out


class Prefix:
    """One task. Every child stops at the first difference in the purchased set."""
    def __init__(self, edits):
        self.edits = edits
        self.level = dict.fromkeys(edits,0)
        self.witness = {}
        self.rounds = 0
        self.pending = None

    def compare(self, group, t, state, leaf, pool_size, chosen, choose):
        chosen = frozenset(chosen)
        need(len(chosen)<=pool_size, 'pool_size')
        cache = {}
        for key,(tree,_,node) in self.edits.items():
            if tree!=group or key in self.witness:
                continue
            other = core.weights(node,group,state)
            if other==leaf:
                continue
            if len(chosen) in (0,pool_size):
                self.level[key] = max(1,self.level[key])
                continue
            if other not in cache:
                result = frozenset(choose(other))
                need(len(result)==len(chosen),'changed_budget')
                cache[other] = len(result-chosen)
            changed = cache[other]
            if changed:
                self.level[key] = 3
                self.witness[key] = (t,group,pool_size,len(chosen),changed)
            else:
                self.level[key] = 2

    def replay(self, play):
        # Keep all parent inputs and the returned decisions unchanged. Re-run
        # _plan_m for each distinct M leaf: a changed sixth weight can activate
        # competition even when the original plan did not need excess scores.
        original_m,original_e = selector._plan_m,selector.select_e

        def observe_m(pil,arm,rule,pressure,seed,t,rows,history,e_pred,waiting_masks,run_config):
            need(pressure and self.pending is None and t==self.rounds+1, 'M_order')
            def plan(r):
                return original_m(pil,arm,r,pressure,seed,t,rows,history,e_pred,waiting_masks,run_config)
            base = plan(rule)
            state = selector._snapshot(t,history)[2]
            self.pending = (base,state)
            def choose(leaf):
                return plan(dict(rule,M=list(leaf))).m_ids
            self.compare('M',t,state,base.m_leaf,len(rows),base.m_ids,choose)
            return base

        def observe_e(plan,committed_m,m_values,rows):
            need(self.pending is not None and self.pending[0]==plan,'E_order')
            base = original_e(plan,committed_m,m_values,rows)
            def choose(leaf):
                other = replace(plan,e_leaf=leaf)
                return original_e(other,committed_m,m_values,rows)['checkpoint']['ids']
            self.compare('E',plan.t,self.pending[1],plan.e_leaf,len(rows),
                         base['checkpoint']['ids'],choose)
            self.rounds += 1
            self.pending = None
            return base

        with patch.object(selector,'_plan_m',observe_m), patch.object(selector,'select_e',observe_e):
            play()
        need(self.rounds==20 and self.pending is None,'incomplete_replay')


def stratum_counts(edits, levels):
    need(len(levels)==4 and all(set(v)==set(edits) for v in levels),'development_coverage')
    counts = {}
    for key,(group,kind,_) in edits.items():
        level = max(x[key] for x in levels)
        need(type(level) is int and 0<=level<len(CLASSES),'level')
        counts.setdefault((group,kind),Counter())[CLASSES[level]] += 1
    return [dict(group=g,kind=k,**{name:c[name] for name in CLASSES})
            for (g,k),c in sorted(counts.items())]


def distribution(start, rows):
    """Exact mass under the registered tree, edit-type and outcome draws."""
    options = space.neighborhood(start)
    strata = {(g,k):len(values) for g,kinds in options.items() for k,values in kinds.items()}
    totals = Counter()
    probabilities = {k:Fraction(0) for k in CLASSES}
    for r in rows:
        g,k = r['group'],r['kind']
        need(set(r)=={'group','kind',*CLASSES} and (g,k) in strata and
             all(type(r[c]) is int and r[c]>=0 for c in CLASSES),'invalid_stratum')
        size = strata.pop((g,k))
        need(sum(r[c] for c in CLASSES)==size,'wrong_size')
        for c in CLASSES:
            totals[c] += r[c]
            probabilities[c] += Fraction(r[c], len(options)*len(options[g])*size)
    need(not strata and sum(probabilities.values())==1,'unfinished_distribution')
    return dict(start_sha256=rule_id(start), edits=sum(totals.values()), counts=dict(totals),
                probabilities={k:str(v) for k,v in probabilities.items()}, strata=rows)


def package(tables):
    need(len(tables)==len(space.SEEDS),'number_of_starts')
    return dict(role='post_hoc_development_only', formal_blocks=0, new_solves=0, model_calls=0,
                stages=['development'], start_paths=8, source_decision=verify()['decision_sha256'],
                starts=[distribution(p,rows) for p,rows in zip(space.SEEDS,tables,strict=True)])


def check_public(path=PUBLIC/'neighborhood.json'):
    saved=json.loads(path.read_bytes())
    result=package([r['strata'] for r in saved['starts']])
    need(saved==result,'neighborhood_drift')
    return result


def frozen_inputs():
    from scripts.graded_cell import host_stamp, load
    decision = load(HOME/'decision.json')
    release = load(HOME/'release.json')
    need(decision==load(PUBLIC/'summary.json')['decision'] and decision['completed']==88
         and not decision['formal_sample'] and not decision['formal_test_released']
         and decision['release_sha256']==fingerprint(release) and release['host']==host_stamp(),
         'not_frozen')
    # Only seal metadata are used outside the eight common start paths.
    names = ['RHS-%s-%s%02d-%d'%(arm,role,k,i) for role,n in [('D',4),('V',1),('T',1)]
             for gen in range(n) for arm in 'GM'
             for k in range(2*gen+1,2*gen+(2 if role=='T' else 3)) for i in range(1,5)]
    receipts = {name:load(HOME/name/'seal.json') for name in names}
    need(fingerprint(list(receipts.values()))==decision['receipts_sha256'],'seal_order')
    return release,receipts,load(PLAN/'protocol.json')


def recompute():
    from design.graded_controller import GradedController
    from scripts.graded_cell import read_cell
    release,receipts,protocol = frozen_inputs()
    observed = read_table(PUBLIC/'switches.csv')
    proposals = read_table(PUBLIC/'proposals.csv')
    records = read_table(PUBLIC/'cells.csv')
    tables = []
    checks = 0
    for i,start in enumerate(space.SEEDS,1):
        edits = catalog(start)
        levels = []
        actual = [q for q in proposals if q['generation']==1 and q['parent_sha256']==rule_id(start)]
        need(len(actual)==2 and {q['arm'] for q in actual}=={'gpt','mutation'}
             and all(q['child_sha256'] in edits for q in actual),'first_generation')
        for j in range(1,5):
            key = 'RHS-M-D%02d-%d'%(i,j)
            cell, = [r for r in records if r['task_id']==key]
            task = json.loads((HOME/key/'ticket.json').read_bytes())['task']
            need(cell['role']==task['role']=='development' and task['task_id']==key and
                 cell['rule_sha256']==task['rule']==rule_id(start) and task['parent'] is None
                 and task['seed']==cell['seed'] and task['problem']==cell['problem'],'not_start')
            policy = GradedController(protocol,task['seed'],'frozen',role='development',
                                      frozen=space.encode(start))
            def play():
                _,_,seal = read_cell(HOME/key,release,task,policy,deep=True)
                need(seal==receipts[key],'seal_mismatch')
            audit = Prefix(edits)
            audit.replay(play)
            levels.append(audit.level)
            for q in actual:
                row, = [r for r in observed if r['slot']==q['slot'] and r['arm']==q['arm']
                        and r['problem']==cell['problem'] and r['seed']==cell['seed']]
                expected = tuple(row[k] for k in ('first_t','stage','pool','bought','replaced'))
                expected = expected if row['stage'] else None
                need(audit.witness.get(q['child_sha256'])==expected,'first_divergence')
                checks += 1
            print('Checked public start',i,'task',j,flush=True)
        tables.append(stratum_counts(edits,levels))
    need(checks==16, 'observed_comparisons')
    return package(tables)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-replay',action='store_true')
    args = parser.parse_args()
    if args.private_replay:
        data=recompute()
        path=HOME.parent/'rehearsal-v1.1-summary/neighborhood.json'
        if path.exists():
            need(check_public(path)==data,'private_readback')
        else:
            with path.open('x',encoding='utf8',newline='\n') as f:
                f.write(json.dumps(data,indent=2)+'\n')
            need(check_public(path)==data,'output_verification')
    else:
        data=check_public()
    print(json.dumps([dict(edits=p['edits'],counts=p['counts'],probabilities=p['probabilities'])
                      for p in data['starts']]))
