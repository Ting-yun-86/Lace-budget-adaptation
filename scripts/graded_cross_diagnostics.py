"""Additional descriptive checks on the public FX panel. No new solves or model calls."""
import argparse
import json
from math import fsum
from pathlib import Path
from statistics import fmean

from scripts.graded_cross import ARMS, COSTS, PROBLEMS, PUBLIC, SEEDS, verify
from scripts.graded_public import need, read_table

REGISTERED='cd8bb128cb3063c12a6ea95c44c20c5d075539da'
CATEGORIES=('both','GG_only','SS_only','neither')


def components(pairs, cost):
    """Use authenticated first-feasible costs, including feasible points with zero HV."""
    need(pairs and cost in COSTS,'empty_or_unknown_cost')
    counts=dict.fromkeys(CATEGORIES,0)
    contributions={k:[] for k in CATEGORIES}
    for g,s in pairs:
        def observed(cell):
            first=cell['first_feasible_C']
            hv=cell['hv_at_C%d'%cost]
            attained=first is not None and first<=cost
            need(0<=hv<=4 and (attained or hv==0),'attainment')
            return attained,hv/4

        g1,gu=observed(g)
        s1,su=observed(s)
        name={(True,True):'both',(True,False):'GG_only',
              (False,True):'SS_only',(False,False):'neither'}[g1,s1]
        counts[name]+=1
        contributions[name].append(gu-su)
    terms={k:fsum(vals)/len(pairs) for k,vals in contributions.items()}
    return dict(C=cost,n=len(pairs),counts=counts,terms=terms,delta=fsum(terms.values()))


def omission(differences):
    """Remove both problems for a single seed. Compare with omission of one task."""
    need(set(differences)=={(p,s) for p in PROBLEMS for s in SEEDS},'unbalanced_panel')

    def without(skip):
        return fmean(fmean(differences[p,s] for s in SEEDS if (p,s) not in skip)
                     for p in PROBLEMS)

    singles=[dict(problem=p,seed=s,delta_without=without({(p,s)})) for s in SEEDS
             for p in PROBLEMS]
    paired=[dict(seed=s,delta_without=without({(p,s) for p in PROBLEMS})) for s in SEEDS]
    return singles,paired


def describe(folder=PUBLIC):
    """Run the original verifier before the new diagnostics and recompute the contrasts."""
    verify(folder)
    meta=json.loads((folder/'summary.json').read_bytes())
    need(meta['decision']['source_sha']==REGISTERED,'registered_revision')
    cells=read_table(folder/'cells.csv')
    index={(r['problem'],r['seed'],r['arm']):r for r in cells}
    analysis=meta['analysis']
    out=[]
    for row in analysis['contrasts']:
        cost,which=row['C'],row['problem']
        tasks=[(p,s) for s in SEEDS for p in PROBLEMS if which in ('overall',p)]
        d=components([(index[p,s,'GG'],index[p,s,'SS']) for p,s in tasks],cost)
        v={a:fmean(index[p,s,a]['hv_at_C%d'%cost]/4 for p,s in tasks) for a in ARMS}
        # Compute from the four arm means rather than averaging the task contrasts.
        ss,gs,sg,gg=(v[a] for a in ARMS)
        checks=dict(delta=d['delta'],M=(gg+gs-sg-ss)/2,E=(gg+sg-gs-ss)/2,
                    interaction=(gg+ss)-(gs+sg),**v)
        need(row['n']==d['n'] and all(abs(row[k]-x)<1e-12 for k,x in checks.items()),
             'independent_contrast')
        out.append(dict(problem=which,**d))
    singles,paired=omission({(p,s):index[p,s,'GG']['U']-index[p,s,'SS']['U']
                             for p in PROBLEMS for s in SEEDS})
    need(singles==analysis['leave_one_pair_out'],'sensitivity')
    return dict(role='supplementary_development',formal_blocks=0,
                breakdown=out,leave_one_seed_out=paired)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    print(json.dumps(describe(parser.parse_args().data),indent=2))
