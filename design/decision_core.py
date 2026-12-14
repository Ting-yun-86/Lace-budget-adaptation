"""Pure design components, not an online controller. No model calls or evaluations.

Inputs to pressure() and competition() come from trusted, committed observations.
The caller must create common comparison sets, prefilter eligibility, deduplicate
points and use independent randomness. Only the rule is externally proposed.
"""
from dataclasses import dataclass
from fractions import Fraction
import math
from math import lcm


def require(value, name):
    if not value:
        raise ValueError(name)


def integer(x):
    return type(x) is int and x >= 0


def service(t, spent, waiting, arrivals):
    """spent excludes the 20 initial E purchases. Queue has no expiry."""
    require(all(map(integer, (t, spent, waiting, arrivals))), 'counts')
    require(1 <= t <= 20 and spent <= 14*(t-1) and arrivals <= 74, 'schedule')
    require(waiting + spent <= 74*(t-1) and not (waiting and spent < 14*(t-1)), 'balance')
    b = 14*t - spent
    n = waiting + arrivals
    k = min(n, b)
    return dict(b=b, n=n, k=k, waiting=n-k, credit=b-k, choice=n>b)


def pressure(b, waiting, passed, observed):
    """M priority share in [0,1/2]. Smoothed past yield is a heuristic."""
    require(all(map(integer, (b, waiting, passed, observed))) and passed <= observed, 'history')
    return min(Fraction(1), Fraction(max(0, b-waiting)*(observed+2), 74*(passed+1))) / 2


def ranks(values):
    """Midranks in [0,1], larger raw values rank higher."""
    n = len(values)
    require(n > 0 and all(math.isfinite(v) for v in values), 'values')
    if n == 1:
        return [Fraction(1, 2)]
    order = sorted(range(n), key=values.__getitem__)
    out = [None]*n
    lo = 0
    while lo < n:
        end = lo+1
        while end < n and values[order[lo]] == values[order[end]]:
            end += 1
        r = Fraction(lo+end-1, 2*(n-1))
        for i in order[lo:end]:
            out[i] = r
        lo = end
    return out


def grids(objectives, archive, size=16):
    """All known F keyed by integer acquisition ID. Both objectives minimized."""
    require(integer(size) and 1 <= size <= 16 and objectives, 'grid')
    archive = tuple(archive)
    ids = list(objectives)
    require(all(integer(i) and len(objectives[i]) == 2 for i in ids), 'objectives')
    require(set(archive) <= set(ids), 'archive')
    a, b = [ranks([objectives[i][j] for i in ids]) for j in (0, 1)]
    masks = {}
    for i, u, v in zip(ids, a, b):
        x = math.ceil(size*u-Fraction(1, 2))
        y = math.ceil(size*v-Fraction(1, 2))
        row = (1 << size) - (1 << y)
        masks[i] = sum(row << (size*r) for r in range(x, size))
    used = 0
    for i in archive:
        used |= masks[i]
    return {i: mask & ~used for i, mask in masks.items()}


def competition(new, waiting, b, e_pred, masks):
    """Use a single scale over new plus waiting. Return M-only excess values."""
    new, waiting = list(new), list(waiting)
    both = new + waiting
    require(integer(b) and b > 0 and new and len(set(both)) == len(both), 'pool')
    if len(waiting) < b:
        return {i: Fraction(0) for i in new}
    pe = ranks([-e_pred[i] for i in both])
    peak = max([1]+[masks[i].bit_count() for i in both])
    val = {i: (p+Fraction(masks[i].bit_count(), peak))/2 for i,p in zip(both, pe)}
    threshold = sorted((val[i] for i in waiting), reverse=True)[b-1]
    return {i: max(Fraction(0), val[i]-threshold) for i in new}


FIELDS = ('feasible', 'progress', 'pass_m', 'hit_e', 'missing_e')


def weights(tree, group, state):
    """Untrusted input is plain JSON data. Check both branches before use."""
    require(group in ('M', 'E'), 'group')
    require(set(state) == set(FIELDS) and all(isinstance(s, (int, Fraction)) and
            not isinstance(s, bool) and 0 <= s <= 1 for s in state.values()), 'state')
    count = 0
    def walk(node, depth):
        nonlocal count
        if type(node) is list:
            require(len(node) == 6 and all(map(integer, node)) and sum(node) == 8, 'leaf')
            require(sum(node[:4]) >= 1 and (group == 'M' or node[0] == node[5] == 0), 'mass')
            return tuple(node)
        count += 1
        require(depth < 2 and count <= 2 and type(node) is dict and
                set(node) == {'field', 'quarter', 'lo', 'hi'}, 'branch')
        field = node['field']
        q = node['quarter']
        require(field in FIELDS and integer(q) and q in (1,2,3), 'split')
        require(field not in ('feasible', 'missing_e') or q == 2, 'binary')
        left, right = walk(node['lo'], depth+1), walk(node['hi'], depth+1)
        return left if state[field] < Fraction(q, 4) else right
    return walk(tree, 0)


@dataclass(frozen=True)
class Row:
    key: int
    pm: Fraction
    pe: Fraction
    boundary: Fraction
    distance: Fraction
    mask: int
    excess: Fraction = Fraction(0)


def select(rows, k, w, rho=Fraction(0)):
    """Fixed snapshot. Integer comparison exactly preserves all rational ties.

    w is a validated leaf. Pass rho=0 for stage E and set pm=excess=0.
    The returned order is canonical submission order, not greedy priority.
    """
    require(len(w) == 6 and all(map(integer, w)) and sum(w) == 8 and sum(w[:4]), 'weights')
    require(integer(k) and k <= len(rows), 'count')
    require(isinstance(rho, Fraction) and 0 <= rho <= Fraction(1, 2), 'rho')
    require(len({r.key for r in rows}) == len(rows), 'duplicate')
    for r in rows:
        require(integer(r.key) and integer(r.mask) and r.mask.bit_length() <= 256, 'row')
        require(all(isinstance(v, (int,Fraction)) and not isinstance(v,bool) and 0 <= v <= 1
                    for v in (r.pm,r.pe,r.boundary,r.distance,r.excess)), 'features')
    if k == 0 or k == len(rows):
        return sorted(r.key for r in rows) if k else []
    wm, we, wb, wd, wc, wj = w
    peak = max(1, max(r.mask.bit_count() for r in rows))
    alpha = (1-rho)/8
    base = {r.key: rho*r.pm + alpha*(wm*r.pm + we*r.pe + wb*r.boundary +
             wd*r.distance + wj*r.excess) for r in rows}
    cover = alpha*wc/peak
    scale = lcm(cover.denominator, *(v.denominator for v in base.values()))
    bonus = int(cover*scale)
    pool = {r.key:(int(base[r.key]*scale),r.mask) for r in rows}
    used = 0
    result = []
    for _ in range(k):
        def gain(i):
            fixed, mask = pool[i]
            return fixed + bonus*(mask & ~used).bit_count(), -i
        choice = max(pool, key=gain)
        used |= pool.pop(choice)[1]
        result.append(choice)
    return sorted(result)
