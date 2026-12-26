"""Descriptive follow-up to GT-v1 using only verified, de-identified tables."""
import argparse
from itertools import combinations
import json
from math import fsum
from statistics import fmean

from scripts import graded_timing as gt
from scripts.graded_public import need, read_table


def partition(pairs, cost):
    """Attribute a point contrast to mutually exclusive success outcomes."""
    by_status = {k: [] for k in ('on_only', 'off_only', 'both', 'neither')}
    same = []
    for a,b in pairs:
        x,y = (r[f'feasible_C{cost}'] > 0 for r in (a,b))
        status = ('both' if y else 'on_only') if x else ('off_only' if y else 'neither')
        d = a[f'U_C{cost}'] - b[f'U_C{cost}']
        by_status[status].append(d)
        if all(a[f'{k}_C{cost}'] == b[f'{k}_C{cost}'] for k in 'FME'):
            same.append(d)

    def summarize(values):
        return dict(n=len(values), contribution=fsum(values)/len(pairs))

    result = {k:summarize(v) for k,v in by_status.items()}
    return dict(outcomes=result, same_counts=summarize(same))


def interval(pairs, start, end):
    """Classify each side separately by feasibility at the left boundary."""
    need(start < end and start in gt.TARGETS and end in gt.TARGETS, 'interval')
    fresh, existing = [], []
    first = {'on':[], 'off':[]}
    for pair in pairs:
        for r, mode, sign in zip(pair, ('on','off'), (1,-1), strict=True):
            need(mode == r['mode'], 'pair_order')
            hit = r['first_feasible_C']
            gain = r[f'U_C{end}'] - r[f'U_C{start}']
            if r[f'feasible_C{start}']:
                existing.append(sign*gain)
            else:
                fresh.append(sign*gain)
                if hit is not None and start < hit <= end:
                    first[mode].append((r['problem'], r['seed'], hit))
    total = fmean((a[f'U_C{end}']-b[f'U_C{end}']) -
                  (a[f'U_C{start}']-b[f'U_C{start}']) for a,b in pairs)
    need(abs(total-(fsum(fresh)+fsum(existing))/len(pairs)) <= 1e-12, 'increment')
    return dict(total=total, new_success=fsum(fresh)/len(pairs),
                existing=fsum(existing)/len(pairs), first=first)


def sensitivity(rows, seeds, count):
    """Omit the same seed(s) on both problems. These subsets overlap."""
    values = []
    for omitted in combinations(seeds, count):
        kept = [r for r in rows if r['seed'] not in omitted]
        need(len(kept) == (len(seeds)-count)*2, 'omit_by_seed')
        values.append({k:fmean(r[k] for r in kept)
                       for k in ('d150','d300','d320','swing','on_early')})
    return dict(n=len(values), negative_320=sum(v['d320']<0 for v in values),
                reversal=sum(v['d150']>0>v['d320'] for v in values),
                ranges={k:[min(r[k] for r in values),max(r[k] for r in values)]
                        for k in values[0]})


def review(folder=gt.PUBLIC):
    gt.verify(folder)
    cells = read_table(folder/'cells.csv')
    rows = read_table(folder/'paired.csv')
    idx = {(r['cohort'],r['problem'],r['seed'],r['mode']):r for r in cells}
    report = {}
    for g,seeds in gt.COHORTS.items():
        data = [r for r in rows if r['cohort']==g]
        pairs = [(idx[g,r['problem'],r['seed'],'on'],idx[g,r['problem'],r['seed'],'off'])
                 for r in data]
        parts = {c:partition(pairs,c) for c in gt.TARGETS}
        for c, entry in parts.items():
            need(abs(fsum(v['contribution'] for v in entry['outcomes'].values()) -
                     fmean(r[f'd{c}'] for r in data)) < 1e-12, 'decomposition')
        changes = {f'{a}_{b}':interval(pairs,a,b) for a,b in combinations(gt.TARGETS,2)}
        need(all(abs(changes['150_320'][k]-fmean(r[k] for r in data))<1e-12
                 for k in ('new_success','existing')), 'registered_change')
        report[g] = dict(points=parts, changes=changes,
                         omit={k:sensitivity(data,seeds,k) for k in (1,2)})
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(review(), indent=2, allow_nan=False))
