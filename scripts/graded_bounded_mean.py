"""Exploratory finite-sample contrast for independent, bounded block differences.

The 1/32 scale and count grid are hypothetical. Nothing in this check chooses
a formal endpoint, sample size, experiment, or model. All probabilities below
are evaluated using integer masses and exact comparisons, including ties.
"""
import argparse
from fractions import Fraction as Q
import json
from math import comb, expm1, fsum, isfinite, lcm, log, log1p

from scripts.graded_power_stress import PANEL, laws, mass_units, require

GRID = (8,13,32,71,128,160,200,256)
SCALE = Q(1,32)
GAPS = (Q(1,100),Q(1,50),SCALE,Q(1,20))
TAIL = Q(1,40)
GOAL = Q(4,5)


def interval(values):
    """Two-sided 95% fixed-sample interval. Do not apply to dependent blocks."""
    x=tuple(values)
    require(len(x)>0 and all(type(s) in (int,float) and isfinite(s) and -1<=s<=1
                            for s in x),'bounded_real_blocks')
    def bound(sign):
        if any(sign*s==-1 for s in x):
            return -1.
        return expm1((log(float(TAIL))+fsum(log1p(sign*s) for s in x))/len(x))
    return bound(1),-bound(-1)


def minimum_blocks(gap,alpha):
    """Necessary only for uniform size control over all iid laws on [-1,1]."""
    require(type(gap) is Q and 0<gap<=1 and type(alpha) is Q and 0<alpha<GOAL,
            'gap_or_level')
    # With mean gap, Q0 = (P + gap*point_mass(-1))/(1+gap) has zero mean.
    # Any level-alpha rule satisfies power(P) <= alpha*(1+gap)**n.
    hi=1
    while alpha*(1+gap)**hi<GOAL:
        hi*=2
    lo=0
    while hi-lo>1:
        mid=(lo+hi)//2
        if alpha*(1+gap)**mid>=GOAL:
            hi=mid
        else:
            lo=mid
    return hi


def exact_interval(n,values,probs):
    """Probability that either end excludes zero. No variance is estimated."""
    require(type(n) is int and n>0,'sample_size')
    require(len(values)==3 and all(type(x) is Q for x in values)
            and -1<=values[0]<values[1]==0<values[2]<=1,'support')
    (a,b,c),den=mass_units(probs)
    d=lcm(*(v.denominator for v in values))
    x,_,y=(int(v*d) for v in values)
    # Cancel the neutral factor 1 from each zero observation.
    powers={v:[v**i for i in range(n+1)] for v in (a,b,c,d,d+x,d+y,d-x,d-y)}
    counts=[0,0]
    observed=0
    for i in range(n+1):
        base=comb(n,i)*powers[a][i]
        if not base:
            continue
        choose=1
        for k in range(n-i+1):
            j=n-i-k
            weight=base*choose*powers[b][j]*powers[c][k]
            choose=choose*(n-i-k)//(k+1)
            if not weight:
                continue
            observed+=weight
            threshold=TAIL.denominator*powers[d][i+k]
            big=powers[d+x][i]*powers[d+y][k]*TAIL.numerator>threshold
            small=powers[d-x][i]*powers[d-y][k]*TAIL.numerator>threshold
            require(not (big and small),'overlapping_tails')
            counts[0]+=weight*big
            counts[1]+=weight*small
    require(observed==den**n,'probability_mass')
    return Q(counts[0],observed),Q(counts[1],observed)


def report():
    out=[]
    for label,param,values,probs in laws():
        support=[x*SCALE for x in values]
        rates=[]
        for n in GRID:
            pos,neg=exact_interval(n,support,probs)
            if label!='effect':
                require(max(pos,neg)<=TAIL,'type_I_error')
            else:
                require(pos<=TAIL*(1+SCALE)**n and pos+neg<=2*TAIL*(1+SCALE)**n,
                        'necessary_bound')
            rates.append(dict(blocks=n,positive=round(float(pos),14),negative=round(float(neg),14),
                              reject=round(float(pos+neg),14)))
        out.append(dict(label=label,parameter=param,results=rates))
    limits=[dict(gap=str(d),any_rejection=minimum_blocks(d,2*TAIL),
                 positive_tail=minimum_blocks(d,TAIL)) for d in GAPS]
    return dict(role='exploratory_synthetic_sensitivity',scale=str(SCALE),tail_level=str(TAIL),
                target=str(GOAL),uniform_necessary_lower_bounds=limits,rows=out,
                formal_blocks_fixed=False,dispatch_enabled=False)


def verify(path=PANEL/'bounded.json'):
    result=report()
    require(json.loads(path.read_bytes())==result,'bounded_drift')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compute',action='store_true')
    args=parser.parse_args()
    if args.compute:
        print(json.dumps(report(),indent=2))
    else:
        summary=verify()
        print(json.dumps(dict(role=summary['role'],laws=len(summary['rows']),
                              matches=True,formal_blocks_fixed=False,dispatch_enabled=False)))
