"""Exact 2-D minimization HV; no automatic reference selection or normalization."""
import math


def hypervolume(points,reference):
    def pair(p):
        if len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p):
            raise ValueError('finite_2d_required')
        return tuple(p)
    rx,ry=pair(reference)
    points=sorted(set(pair(p) for p in points))
    height=ry; area=0.
    for x,y in points:
        if x<rx and y<height:
            area+=(rx-x)*(height-y); height=y
    return area


def certified_hv(executor,reference):
    executor.audit()
    return hypervolume([p['F'] for p in executor.archive()],reference)


METRIC_SPEC = dict(version='engineering-m3-v1',reference=[2.,2.],objectives='min,min',
    tolerance=0.,Q=None,cost='C=(NM+5*NE)/5',fractions=[.1,.25,.5,.75,1.],
    ordering='committed event id; whole batch; last event at or below checkpoint',
    outside='zero reference-box contribution',duplicates='deduplicate',
    normal_stop='hold final HV without extra cost',unresolved='no completed curve')


def replay(executor):
    import json
    from .m1 import Unresolved
    if executor.audit() != 'consistent': raise Unresolved('ledger_not_complete')
    events=[]
    for seq,body in executor.db.execute("SELECT id,body FROM events WHERE kind='committed' ORDER BY id"):
        b=json.loads(body)
        events.append(dict(event=seq,ticks=b['ticks'],C=b['ticks']/5,
                           HV=hypervolume([p['F'] for p in b['archive']],METRIC_SPEC['reference'])))
    online=certified_hv(executor,METRIC_SPEC['reference'])
    if (events[-1]['HV'] if events else 0.) != online: raise ValueError('archive_replay_mismatch')
    if events and events[-1]['ticks'] != executor.accounting()['ticks']: raise ValueError('cost_replay_mismatch')
    completed=executor.get('status') in ('stopped','budget_terminated')
    maximum=executor.budgets['E']+executor.budgets['M']/5
    checks=[]
    if completed:
        for f in METRIC_SPEC['fractions']:
            c=maximum*f
            eligible=[e for e in events if e['C']<=c]
            checks.append(dict(C=c,HV=eligible[-1]['HV'] if eligible else 0.))
    return dict(spec=METRIC_SPEC,events=events,checkpoints=checks,final_hv=online,
                completed=completed,first_feasible=executor.get('first_feasible'))


def feedback(executor,surrogates,arm):
    """Trusted certification only; there is no policy-supplied HV argument."""
    result=replay(executor)
    if not result['completed']:
        from .m1 import Unresolved
        raise Unresolved('feedback_requires_completed_run')
    return surrogates.feedback(arm,result['final_hv'])
