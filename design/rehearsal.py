"""Frozen design operators. Only numeric aggregates cross the prompt boundary."""
from hashlib import sha256
from itertools import product
import json
import random
from statistics import fmean

from design import proposal_space as space
from design.decision_core import FIELDS, require
from design.graded_bridge import changed_regions, rule_id

ROLES = dict(development='dev_seeds', mock_validation='mock_validation_seeds',
             mock_test='mock_test_seeds')
ARMS = ('gpt', 'mutation')
PROMPT = """Improve this constrained two-objective minimization policy by exactly ONE edit.
Return the complete child as M and E trees. Keep all untouched parts identical.
Maximize mean terminal normalized feasible hypervolume U in [0,1] across two
equally weighted anonymous development tasks. Only true joint passes contribute.
Each of 20 rounds, M buys 74 of 179 new points. M passes wait for a costlier E
test. E buys up to 14 per round with carry. E ranking matters only if strict>0.
Each of the two summaries below averages U over two runs per task. Other totals
exclude initialization. m = M passes out of 2960 tests, strict = competitive E
rounds out of 40, e = actual E tests out of 560, hits = E passes out of e.
'other' is a different leading policy for context. Only edit 'parent'.
Leaf weights in this order: predicted M pass, predicted E pass, boundary
proximity, distance from tested points, incremental objective coverage,
improvement over waiting alternatives. All higher is better. M also rewards
predicted M pass when supply is low. Weights are six nonnegative integers
summing to 8 with positive mass in positions 1-4. E positions 1 and 6 are zero.
A branch uses lo if field < quarter/4, else hi. feasible is any joint pass so
far. progress is fraction of rounds elapsed. pass_m is smoothed recent M pass
rate. hit_e is recent E hit rate or 0.5 if unavailable. missing_e flags this.
feasible and missing_e are binary and require quarter=2. Otherwise use 1,2,3.
Each tree may contain at most two branches total, depth at most two.
Choose one legal edit in just one tree:
- Transfer one unit between two weights of one leaf.
- Replace one leaf by a branch retaining it on one side, with a single unit
  transfer on the other side.
- Change the (field,quarter) pair at one branch, keeping both children.
- Prune one branch to either of its existing children.
Choose an edit likely to change purchases. Do not return reasoning or metadata.
"""


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('ascii')


def schema():
    def obj(**props):
        return dict(type='object', properties=props, required=list(props),
                    additionalProperties=False)

    def ref(key):
        return {'$ref': '#/$defs/'+key}

    def node(k):
        return dict(anyOf=[ref('leaf'), ref(k)])

    def branch(sub):
        return obj(field=dict(type='string', enum=list(FIELDS)),
                   quarter=dict(type='integer', enum=[1, 2, 3]), lo=sub, hi=sub)

    return obj(M=node('tree'), E=node('tree')) | {'$defs': {
        'leaf': dict(type='array', items=dict(type='integer', minimum=0, maximum=8),
                     minItems=6, maxItems=6),
        'stump': branch(ref('leaf')), 'tree': branch(node('stump'))}}


def grid(protocol, role):
    cfg = protocol['rehearsal']
    return list(product(cfg['problems'], cfg[ROLES[role]]))


def utility(report):
    u = report['raw_hv']
    require(report['status']=='completed' and report['replay_verified'] is True
            and report['formal_sample'] is False and report['Q'] is None
            and report['independent']['max_hv_abs_error'] <= 1e-12
            and type(u) in (int, float) and 0 <= u <= 4, 'uncertified_utility')
    return u/4


def ranking(rules, panels):
    """Panels are four already verified results for each eligible rule."""
    def key(h):
        rows = panels[h]
        require(len(rows)==4 and h==rule_id(rules[h]), 'ranking_identity')
        return (-fmean(utility(r) for r, _ in rows),
                sum(space.branches(x) for x in rules[h].values()), h)
    require(len(panels)>=2, 'missing_candidates')
    return sorted(panels, key=key)


def feedback(protocol, rows):
    """Input is a complete, ordered panel returned by read_cell for one rule."""
    groups = [[], []]
    for i, ((p, s), (report, trace)) in enumerate(zip(grid(protocol, 'development'),
                                                      rows, strict=True)):
        task = report['task']
        require(report['role']==task['role']=='development' and task['problem']==p
                and task['seed']==s and task['group']=='frozen' and task['arm']=='gpt'
                and report['generation_requests']==0
                and len(trace['rounds'])==20, 'feedback_role')
        rs = trace['rounds']
        groups[i//2].append((utility(report), rs))
    result = []
    for group in groups:
        rounds = [r for _, rs in group for r in rs]
        m = sum(len(r['m_pass']) for r in rounds)
        e = sum(len(r['e_ids']) for r in rounds)
        hits = sum(r['hits'] for r in rounds)
        strict = sum(int(r['balance']['choice']) for r in rounds)
        require(len(group)==2 and type(hits) is int and 0<=hits<=e<=560
                and e<=m<=2960 and 0<=strict<=40, 'feedback_range')
        result.append(dict(U=round(fmean(u for u, _ in group), 8), m=m, e=e,
                           hits=hits, strict=strict))
    return result


def request(cfg, protocol, parent, own, peer, generation):
    # Round-trip all policy data through the exact grammar. No free-text fields.
    require(type(generation) is int and 1<=generation<=3, 'generation')
    primary = {report['task']['rule'] for report,_ in own}
    other = {report['task']['rule'] for report,_ in peer}
    require(primary=={rule_id(parent)} and len(other)==1 and other!=primary,
            'wrong_or_repeated_leader')
    data = dict(parent=space.decode(space.encode(parent)), generation=generation,
                parent_scores=feedback(protocol, own), other=feedback(protocol, peer))
    prompt = PROMPT+compact(data).decode('ascii')
    body = compact(dict(model=cfg['model'], input=prompt, store=False,
                        service_tier='default', reasoning={'effort':'none'},
                        max_output_tokens=cfg['max_output_tokens'],
                        text={'format':dict(type='json_schema', name='policy_edit_v1',
                                            strict=True, schema=schema())}))
    require(len(body)<=cfg['max_body_bytes'], 'request_size')
    return body


def mutation(parent, seed, slot):
    require(type(slot) is int and 1<=slot<=6, 'slot')
    rng = random.Random(int.from_bytes(sha256(compact([seed, slot])).digest(), 'big'))
    return space.propose(parent, rng)


def classify(parent, payload, seen):
    """Every proposal consumes its slot. No fallback proposals or replacement."""
    if payload is not None:
        try:
            h = space.accept(parent, payload)
        except (ValueError, TypeError, OverflowError, RecursionError):
            pass
        else:
            child = space.decode(payload)
            return dict(status='duplicate' if h in seen else 'accepted', child=h,
                        regions=changed_regions(parent, child)), child
    return dict(status='invalid', child=None, regions=None), None
