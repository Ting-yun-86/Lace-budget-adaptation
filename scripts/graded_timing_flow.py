"""Private per-round accounting for GG pressure timing. No evaluator calls."""
from design.graded_equal_cost import SIZES, TARGETS
from design.graded_pressure_timing import SWITCH, enabled
from scripts.graded_public import need


def starts(trace):
    return [120] + [r['ticks'] for r in trace['rounds'][:-1]]


def flow(trace, mode, paid):
    rounds = trace['rounds']
    need(len(rounds) == 20, 'rounds')
    waiting = set()
    spent = strict = hits = eligible = active = 0
    passed = []
    before = starts(trace)
    for t, (r, tick, size) in enumerate(zip(rounds, before, SIZES, strict=True), 1):
        m, new, e = (set(r[k]) for k in ('m_ids', 'm_pass', 'e_ids'))
        pool = waiting | new
        b = 14 * t - spent
        k = min(b, len(pool))
        opportunity = len(waiting) < b
        firing = enabled(mode, tick) and opportunity
        need(r['t'] == t and r['wait_before'] == len(waiting) and
             len(m) == size and sorted(m) == r['m_ids'] and
             m <= set(range(21 + 179*(t-1), 21 + 179*t)) and new <= m and
             len(new) == len(r['m_pass']) and sorted(e) == r['e_ids'] and
             e <= pool and len(e) == k and 0 <= r['hits'] <= k and
             (0 < 2*r['rho'][0] <= r['rho'][1] if firing else r['rho'] == [0, 1]) and
             r['balance'] == dict(b=b, n=len(pool), k=k, waiting=len(pool)-k,
                                  credit=b-k, choice=len(pool)>k), 'purchase_or_pressure')
        if SWITCH <= tick < 1600:
            eligible += int(opportunity)
            active += int(firing)
        passed.extend(i in new for i in r['m_ids'])
        waiting = pool - e
        spent += k
        strict += int(len(pool) > k)
        hits += r['hits']
        need(spent == min(sum(passed), 14*t) and
             r['ticks'] == 120 + len(passed) + 5*spent, 'conservation')
    return dict(m_pass=sum(passed), strict=strict, hits=hits,
                early_rounds=sum(x < SWITCH for x in before),
                eligible_late=eligible, active_late=active,
                **{f'pass_C{c}': sum(passed[:paid[c]['M']-20]) for c in TARGETS})
