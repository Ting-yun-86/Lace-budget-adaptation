"""Offline capacity scenarios under the registered two-arm scheduling rules.

Inputs are illustrative design sizes. This module neither estimates statistical
power from a single block nor issues a run, reserves funds or reads credentials.
"""
import argparse
from fractions import Fraction
import json
from math import ceil, isfinite
from statistics import median

from scripts.graded_public import ROOT, need, read_table
from scripts.rehearsal_diagnostics import PUBLIC, verify


def plan(blocks, d, v, t, seconds, workers=3):
    """Size full panels, accounting for barriers between selection stages."""
    need(all(type(n) is int and n>0 for n in (blocks,d,v,t,workers)) and workers<=3,
         'positive_grid_or_workers')
    need(seconds and all(type(x) in (int,float) and isfinite(x) and x>0 for x in seconds),
         'durations')
    # Two starts per arm, three generations of two edits each, then 2 and 1 per arm.
    phases = [4*d]*4+[4*v,2*t]
    solves = blocks*sum(phases)
    waves = blocks*sum((n+workers-1)//workers for n in phases)
    p50 = median(seconds)
    p90 = sorted(seconds)[ceil(Fraction(9*len(seconds),10))-1]
    return dict(blocks=blocks, grid=dict(development=d,validation=v,test=t),
                workers=workers, full_phases_per_block=phases, waves=waves,
                max_solves=solves, max_generation_requests=6*blocks,
                max_F=3600*solves, max_M=1500*solves, max_E=300*solves,
                max_C=600*solves, max_fits=20*solves,
                median_s=p50, p90_s=p90, hours_at_median=waves*p50/3600,
                hours_at_p90=waves*p90/3600)


def scenarios(folder=PUBLIC, *, d=4, v=4, t=4, workers=3, blocks=None):
    verify(folder)
    seconds = [r['elapsed_s'] for r in read_table(folder/'cells.csv')]
    cfg = json.loads((ROOT/'configs/graded/rehearsal-v1.json').read_bytes())
    if blocks is None:
        # Pure sensitivity to assumed s/delta. No rehearsal utilities enter the equation.
        ratios = [Fraction(1),Fraction(5,4),Fraction(2),Fraction(3)]
        sizes = [(float(r), ceil((Fraction(14,5)*r)**2)) for r in ratios]
    else:
        sizes = [(None,blocks)]
    rows = []
    for ratio,n in sizes:
        result = plan(n,d,v,t,seconds,workers)
        reserve = result['max_generation_requests']*cfg['reserve_per_request_usd_micros']
        rows.append(dict(assumed_sd_over_delta=ratio, **result,
                         illustrative_reserve_usd_micros=reserve))
    return dict(scenarios_only=True, dispatch_enabled=False, formal_blocks_fixed=False,
                durations_observed=len(seconds), sensitivity=rows)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, help='Optional explicit number of independent blocks')
    parser.add_argument('--development', type=int, default=4)
    parser.add_argument('--validation', type=int, default=4)
    parser.add_argument('--test', type=int, default=4)
    parser.add_argument('--workers', type=int, default=3)
    opts = parser.parse_args()
    print(json.dumps(scenarios(d=opts.development,v=opts.validation,t=opts.test,
                               workers=opts.workers,blocks=opts.blocks), indent=2))
