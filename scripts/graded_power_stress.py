"""Synthetic paired-block planning check. No solver, measured scores or model.

Enumerate the entire trinomial count space using integer probability masses.
The critical value is enclosed at high precision. No rejection decision may
depend on truncating that value. This module cannot launch or size a study.
"""
import argparse
from fractions import Fraction as Q
from functools import lru_cache
from hashlib import sha256
import json
from math import comb, lcm
from pathlib import Path

import mpmath as mp

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT/'registry/graded/calibration-stress-v1'
PROTOCOL = ROOT/'docs/experiments/graded-evaluation-v1/protocol.json'
GRID = (8,13,32,71)
AMPLITUDES = (Q(5,2),Q(3),Q(4),Q(5))
ZERO = (Q(0),Q(1,2),Q(4,5))
PLACES = 18


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def mass_units(probs):
    """Return integer weights for the three outcomes and the common denominator."""
    require(len(probs)==3 and all(isinstance(p,Q) and p>=0 for p in probs)
            and sum(probs)==1,'law')
    den = lcm(*(p.denominator for p in probs))
    return tuple(int(p*den) for p in probs),den


def laws():
    """Values expressed in arbitrary units, with the same positive scale for all."""
    for a in AMPLITUDES:
        pminus = (5-a)/(2*a*a)
        pplus = (5+a)/(2*a*a)
        q = pminus+pplus
        require((pplus-pminus)*a==1 and q*a*a==5,'fixed_moments')
        yield 'effect',str(a),(-a,Q(0),a),(pminus,1-q,pplus)
        yield 'balanced_null',str(a),(-a,Q(0),a),(q/2,1-q,q/2)
    for p in ZERO:
        q = 1-p
        yield 'skew_null',str(p),(Q(-9),Q(0),Q(1)),(q/10,p,9*q/10)
        yield 'mirror_null',str(p),(Q(-1),Q(0),Q(9)),(9*q/10,p,q/10)


@lru_cache(None)
def cutoff(n):
    """Bracket squared two-sided 5% critical t via the regularized beta integral."""
    require(type(n) is int and n>=2,'blocks')
    df = n-1
    scale = 10**PLACES
    with mp.workdps(65):
        def above(i):
            x = mp.mpf(df*scale)/(df*scale+i)
            return mp.betainc(mp.mpf(df)/2,mp.mpf('0.5'),0,x,regularized=True)>mp.mpf('0.05')
        lo,hi = 0,scale
        while above(hi):
            hi *= 2
        while hi-lo>1:
            mid=(lo+hi)//2
            if above(mid):
                lo=mid
            else:
                hi=mid
        require(above(lo) and not above(hi),'critical_bracket')
    return lo,hi,scale


def exact(n, values, probs):
    """Mass of each decision. A zero empirical variance remains unresolved."""
    require(type(n) is int and n>=2,'blocks')
    require(len(values)==3 and all(isinstance(v,Q) for v in values)
            and values[0]<values[1]==0<values[2], 'support')
    (a,b,c),den = mass_units(probs)
    scale = lcm(*(v.denominator for v in values))
    x,_,y = (int(v*scale) for v in values)
    lo,hi,precision = cutoff(n)
    pos=neg=constant=ordinary=0
    for i in range(n+1):
        base = comb(n,i)*a**i
        for j in range(n-i+1):
            k = n-i-j
            w = base*comb(n-i,j)*b**j*c**k
            if not w:
                continue
            total = x*i+y*k
            spread = n*(x*x*i+y*y*k)-total**2
            if not spread:
                constant+=w
                continue
            require(spread>0,'negative_variance')
            stat = (n-1)*total**2*precision
            if stat>hi*spread:
                if total>0:
                    pos+=w
                else:
                    neg+=w
            elif stat<lo*spread:
                ordinary+=w
            else:
                raise ArithmeticError('critical precision insufficient')
    mass = den**n
    require(pos+neg+constant+ordinary==mass and constant==a**n+b**n+c**n,'probability_mass')
    return dict(positive=Q(pos,mass),negative=Q(neg,mass),reject=Q(pos+neg,mass),
                nonreject=Q(ordinary,mass),unresolved=Q(constant,mass),all_zero=Q(b**n,mass))


def configuration():
    cfg = json.loads((PANEL/'design.json').read_bytes())
    formal = json.loads(PROTOCOL.read_bytes())['formal']
    require(formal['alpha_two_sided']==.05 and formal['power_target']==.8
            and formal['independent_unit']=='paired full design block','protocol_changed')
    require(cfg['version']=='LACE-calibration-stress-20261219'
            and cfg['role']=='synthetic_design_check' and cfg['formal_sample'] is False
            and cfg['solver_evaluations']==cfg['model_calls']==cfg['calibration_blocks']==0
            and cfg['blocks']==list(GRID) and cfg['critical_value_digits']==PLACES
            and Q(cfg['alpha_two_sided'])==Q(1,20) and Q(cfg['target_power'])==Q(4,5)
            and cfg['alternatives']['amplitudes']==list(map(str,AMPLITUDES))
            and cfg['asymmetric_null']['zero_probabilities']==list(map(str,ZERO))
            and cfg['asymmetric_null']['also_reverse_sign'] is True
            and cfg['primary_grid_size_at_sd_over_delta_2']==32,'spec_changed')
    return sha256(json.dumps(cfg,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def panel():
    digest=configuration()
    results=[]
    for label,param,values,probs in laws():
        mean=sum(v*p for v,p in zip(values,probs,strict=True))
        var=sum((v-mean)**2*p for v,p in zip(values,probs,strict=True))
        require((mean,var)==(1,4) if label=='effect' else mean==0,'moments')
        trials=[]
        for n in GRID:
            scores=exact(n,values,probs)
            trials.append(dict(blocks=n,**{k:round(float(v),12) for k,v in scores.items()}))
        results.append(dict(label=label,parameter=param,values=list(map(str,values)),
                            probabilities=list(map(str,probs)),mean=str(mean),variance=str(var),
                            results=trials))
    return dict(role='synthetic_design_check',design_sha256=digest,
                measured_scores_used=False,formal_blocks_fixed=False,dispatch_enabled=False,
                rows=results)


def verify(path=PANEL/'results.json'):
    stored=json.loads(path.read_bytes())
    require(stored==panel(),'stress_drift')
    return stored


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compute',action='store_true',help='Print full synthetic enumeration')
    args=parser.parse_args()
    if args.compute:
        print(json.dumps(panel(),indent=2))
    else:
        data=verify()
        print(json.dumps(dict(role=data['role'],laws=len(data['rows']),grid=GRID,
                              matches=True,formal_blocks_fixed=False,dispatch_enabled=False)))
