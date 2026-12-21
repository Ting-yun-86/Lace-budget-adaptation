"""Secondary descriptive checks on the published EC panel. No solver or ledger access."""

import argparse
import json
from math import fsum
from pathlib import Path
from statistics import fmean

from scripts import graded_equal_cost as ec
from scripts.graded_public import need, read_table


SOURCE = 'b13c77ce67e9332fc771dc0234fddbfd8e588eac'


def composition(pairs):
    """Partition by resource counts at the same price, keeping every pair."""
    need(bool(pairs) and len({r['C'] for r in pairs}) == 1, 'one_price')
    same, different = [], []
    for r in pairs:
        for side in ('on', 'off'):
            need(r['C'] in ec.TARGETS and
                 r['m_' + side] + 5 * r['e_' + side] == 5 * r['C'], 'actual_price')
        group = same if all(r[g + '_on'] == r[g + '_off'] for g in 'fme') else different
        group.append(r['delta'])
    return {name: dict(n=len(group), contribution=fsum(group) / len(pairs))
            for name, group in [('same', same), ('different', different)]}


def timing(rows):
    """Compare fixed spend with individual end states. Ends can cost less than 600."""
    n = len(rows)
    need(n > 0 and all(320 <= r['C'] <= 600 and r['M'] + 5 * r['E'] == 5 * r['C']
                       for r in rows), 'terminal_spend')
    by_320 = later = 0
    for r in rows:
        first = r['first_feasible_C']
        need((first is None or 24 <= first <= r['C']) and
             (first is not None) == (r['feasible'] > 0) and
             (first is not None and first <= 320) == (r['feasible_C320'] > 0), 'success_times')
        by_320 += int(first is not None and first <= 320)
        later += int(first is not None and first > 320)
    return dict(n=n, by_320=by_320, later=later, never=n - by_320 - later,
                paid_total=sum(r['C'] for r in rows), paid_600=sum(r['C'] == 600 for r in rows),
                gain_after_320=fmean(r['U'] - r['U_C320'] for r in rows))


def review(folder=ec.PUBLIC):
    ec.verify(folder)
    summary = json.loads((folder / 'summary.json').read_bytes())
    need(summary['decision']['source_sha'] == SOURCE, 'registration')
    cells = read_table(folder / 'cells.csv')
    pairs = read_table(folder / 'paired.csv')
    blocks = []
    for arm in ec.ARMS:
        for problem in (*ec.PROBLEMS, 'overall'):
            def select(r):
                return r['arm'] == arm and problem in (r['problem'], 'overall')

            subset = [r for r in cells if select(r)]
            on, off = (timing([r for r in subset if r['pressure'] is flag])
                       for flag in (True, False))
            contrasts = {r['C']: r for r in summary['analysis']['contrasts']
                         if r['arm'] == arm and r['problem'] == problem}
            split = {}
            for cost in ec.TARGETS:
                groups = composition([r for r in pairs if select(r) and r['C'] == cost])
                need(groups['same']['n'] == contrasts[cost]['same_counts'] and
                     abs(fsum(v['contribution'] for v in groups.values()) -
                         contrasts[cost]['delta']) <= 1e-12, 'composition')
                split[cost] = groups
            late = on['gain_after_320'] - off['gain_after_320']
            need(abs(contrasts[320]['delta'] + late - contrasts[600]['delta']) <= 1e-12,
                 'late_difference')
            blocks.append(dict(arm=arm, problem=problem, on=on, off=off,
                               gain_difference_after_320=late, composition=split))
    return blocks


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ec.PUBLIC)
    args = parser.parse_args()
    print(json.dumps(review(args.data), indent=2, allow_nan=False))
