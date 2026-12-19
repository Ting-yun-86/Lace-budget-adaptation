"""Independent numerical checks of the 56 t and 112 bounded scenarios.

Requires NumPy and SciPy. Reads only the public synthetic plan and results.
No distributions are imported from the enumeration code.
"""
import json
from fractions import Fraction as F
from pathlib import Path

import numpy as np
import scipy
from scipy.stats import multinomial, t

PANEL=Path(__file__).resolve().parents[1]/'registry/graded/calibration-stress-v1'


def check():
    plan=json.loads((PANEL/'design.json').read_text(encoding='utf8'))
    result=json.loads((PANEL/'results.json').read_text(encoding='utf8'))
    expected={(typ,p) for typ in ('effect','balanced_null') for p in plan['alternatives']['amplitudes']}
    expected.update((typ,p) for typ in ('skew_null','mirror_null')
                    for p in plan['asymmetric_null']['zero_probabilities'])
    comparisons=evaluated=0
    worst=0.
    for case in result['rows']:
        typ=case['label']
        expected.remove((typ,case['parameter']))
        a=float(F(case['parameter']))
        if typ in ('effect','balanced_null'):
            v=np.array([-a,0,a])
            if typ=='effect':
                p=np.array([.5*(5/a**2-1/a),1-5/a**2,.5*(5/a**2+1/a)])
            else:
                p=np.array([2.5/a**2,1-5/a**2,2.5/a**2])
        else:
            v=np.array([-9,0,1])
            p=np.array([.1*(1-a),a,.9*(1-a)])
            if typ=='mirror_null':
                v,p=-v[::-1],p[::-1]
        for name,x in [('values',v),('probabilities',p)]:
            np.testing.assert_allclose(x,[float(F(s)) for s in case[name]],rtol=0.,atol=1e-14)
        if [row['blocks'] for row in case['results']]!=plan['blocks']:
            raise ValueError('grid')
        for outcome in case['results']:
            n=outcome['blocks']
            triples=np.array([(n-i-j,i,j) for i in range(n+1) for j in range(n+1-i)])
            evaluated+=len(triples)
            probs=multinomial.pmf(triples,n,p)
            if abs(probs.sum()-1)>2e-13:
                raise ArithmeticError('pmf')
            mean=triples@v/n
            se=np.sqrt((((v-mean[:,None])**2)*triples).sum(axis=1)/n/(n-1))
            constant=(triples.max(axis=1)==n)
            np.testing.assert_array_equal(constant,se==0)
            stat=np.divide(mean,se,out=np.zeros_like(se),where=se>0)
            pv=t.sf(abs(stat),n-1)*2
            if np.min(abs(pv-.05))<=1.e-12:
                raise ArithmeticError('critical precision')
            rejected=(pv<.05)&~constant
            checks=dict(positive=(mean>0)&rejected,negative=(mean<0)&rejected,reject=rejected,
                        nonreject=~rejected&~constant,unresolved=constant,all_zero=triples[:,1]==n)
            for k,mask in checks.items():
                diff=abs(float(probs[mask].sum())-outcome[k])
                if not diff<1.e-11:
                    raise ArithmeticError((k,typ,n,diff))
                worst=max(diff,worst)
                comparisons+=1
    if expected:
        raise ValueError('missing_laws')
    bounded=json.loads((PANEL/'bounded.json').read_text(encoding='utf8'))
    second=checks_bounded(result,bounded)
    return dict(checks=comparisons,triples=evaluated,maximum_difference=worst,
                bounded=second,scipy=scipy.__version__)


def checks_bounded(base, alternative):
    """Separate log products and SciPy probabilities, with reversed enumeration."""
    worst=0.
    count=0
    if F(alternative['scale'])!=F(1,32) or F(alternative['tail_level'])!=F(1,40):
        raise ValueError('unexpected level or scale')
    for a,b in zip(base['rows'],alternative['rows'],strict=True):
        if (a['label'],a['parameter'])!=(b['label'],b['parameter']):
            raise ValueError('mismatched laws')
        v=np.array([float(F(x))/32 for x in a['values']])
        p=np.array([float(F(x)) for x in a['probabilities']])
        if [q['blocks'] for q in b['results']]!=[8,13,32,71,128,160,200,256]:
            raise ValueError('bounded grid')
        for result in b['results']:
            n=result['blocks']
            i,j=np.tril_indices(n+1)
            cnt=np.column_stack([j,i-j,n-i])
            masses=multinomial.pmf(cnt,n,p)
            if abs(masses.sum()-1)>1e-12:
                raise ArithmeticError('bounded pmf')
            for sign,field in [(1,'positive'),(-1,'negative')]:
                gap=cnt@np.log1p(sign*v)-np.log(40.)
                if np.min(abs(gap))<=1e-12:
                    raise ArithmeticError('bounded threshold')
                err=abs(float(masses[gap>0].sum())-result[field])
                if not err<1e-11:
                    raise ArithmeticError((field,n,err))
                worst=max(worst,err)
                count+=1
            if abs(result['positive']+result['negative']-result['reject'])>2e-14:
                raise ArithmeticError('bounded tails')
    return dict(tails=count,maximum_difference=worst)


if __name__=='__main__':
    print(json.dumps(check()))
