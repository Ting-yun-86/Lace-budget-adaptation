"""Secondary budget diagnostics from the sealed FX and KO development paths.

Only the --private-replay option opens read-only ledgers. No new queries are
issued. Outcomes under a stopped prefix use only fully completed batches.
"""
import argparse
import json
from math import fsum
from statistics import fmean

from scripts import graded_cross as fx, graded_knockout as ko
from scripts.graded_public import need, read_table
from src.m1 import fingerprint

OUTPUT=ko.PUBLIC/'budget-checks.json'
END=3000  # cost units of 1/5


def integrate(events,limit=END):
    """Right-continuous step curve including the last boundary; never interpolate."""
    need(type(limit) is int and 0<limit<=END,'limit')
    prior=0
    value=0.
    area=[]
    for t,h in events:
        need(type(t) is int and prior<=t<=END and 0<=h<=4 and h/4>=value-1e-12,'curve')
        if t>limit:
            break
        area.append((t-prior)*value)
        prior=t
        value=h/4
    area.append((limit-prior)*value)
    return value,fsum(area)/limit


def panel():
    ko.verify()
    rows=read_table(fx.PUBLIC/'cells.csv')
    others=read_table(ko.PUBLIC/'cells.csv')
    key={(r['problem'],r['seed'],r['arm']):r for r in rows}
    tasks={r['task_id']:r for r in rows+others}
    pairs=[('GG-SS',key[p,s,'GG'],key[p,s,'SS']) for p,s in fx.grid()]
    pairs.extend((r['arm']+'-'+r['variant'],tasks[r['base_id']],r) for r in others)
    need(len(pairs)==96 and len(tasks)==144,'coverage')
    return pairs


def ledger_profiles(pairs):
    from scripts.graded_cross_panel import HOME as fxhome
    from scripts.graded_knockout_panel import HOME as kohome
    from scripts.read_sealed import open_sealed
    from src.m3_metrics import replay

    targets={}
    for _,x,y in pairs:
        b=int(5*min(x['C'],y['C']))
        for r in (x,y):
            targets.setdefault(r['task_id'],set()).add(b)
    need(len(targets)==112,'unique_paths')
    data={}
    paths={}
    for home,public in ((fxhome,fx.PUBLIC),(kohome,ko.PUBLIC)):
        rows=read_table(public/'cells.csv')
        d=json.loads((home/'decision.json').read_bytes())
        seals=[json.loads((home/r['task_id']/'seal.json').read_bytes()) for r in rows]
        need(d==json.loads((public/'summary.json').read_bytes())['decision'] and
             fingerprint(seals)==d['receipts_sha256'],'receipts')
        for cell,receipt in zip(rows,seals,strict=True):
            name=cell['task_id']
            if name not in targets:
                continue
            need(receipt['task_id']==name and name not in data,'sealed_task')
            with open_sealed(home/name,receipt['ledger_sha256']) as (e,_,_):
                result=replay(e)
                curve=[(v['ticks'],v['HV']) for v in result['events']]
                first=json.loads(result['first_feasible']) if result['first_feasible'] else None
                amounts=dict.fromkeys('FME',0)
                by_scalar={}
                by_group={}
                raw=e.db.execute("SELECT response FROM commands WHERE state='committed' ORDER BY rowid")
                for (payload,),(t,h) in zip(raw,curve,strict=True):
                    batch=json.loads(payload)
                    amounts[batch['group']]+=len(batch['results'])
                    f,m,q=(amounts[k] for k in 'FME')
                    need(t==m+5*q and (t not in by_scalar or by_scalar[t][-1]==h/4),'tick_ledger')
                    by_scalar[t]=(f,m,q,h/4)
                    by_group[f,m,q]=h/4
                need(all(amounts[k]==cell[k] for k in 'FME'),'path_counts')
                paths[name]=(by_scalar,by_group)
            need(result['completed'] and curve[-1]==(5*cell['C'],cell['raw_hv']) and
                 (first['ticks']/5 if first else None)==cell['first_feasible_C'] and
                 all(integrate(curve,5*b)[0]==cell['hv_at_C%d'%b]/4 for b in fx.COSTS),
                 'published_score')
            u,auc=integrate(curve)
            # Independent summation by each increment's remaining lifetime.
            prev=0.
            terms=[]
            for t,h in curve:
                terms.append((h-prev)*(END-t))
                prev=h
            need(u==cell['U'] and abs(auc-fsum(terms)/(4*END))<1e-12,'area')
            data[name]=dict(task_id=name,auc=auc,
                prefixes=[dict(ticks=b,U=integrate(curve,b)[0]) for b in sorted(targets[name])])
    need(set(data)==set(targets),'missing_profile')
    matches=[]
    for group,x,y in pairs:
        a,b=paths[x['task_id']],paths[y['task_id']]
        t=max(a[0].keys() & b[0].keys())
        # For the stronger match also require equal counts of F, M and E.
        counts=max(a[1].keys() & b[1].keys(),key=lambda z:(z[1]+5*z[2],z[0]))
        matches.append(dict(left=x['task_id'],right=y['task_id'],ticks=t,
                         left_U=a[0][t][-1],right_U=b[0][t][-1],counts=list(counts),
                         same_left_U=a[1][counts],same_right_U=b[1][counts]))
    return list(data.values()),matches


def compare(left,right,profiles,match):
    b=int(5*min(left['C'],right['C']))
    def values(r):
        profile=profiles[r['task_id']]
        auc=profile['auc']
        z=next(x['U'] for x in profile['prefixes'] if x['ticks']==b)
        first=r['first_feasible_C']
        found=first is not None and first<=b/5
        need(0<=z<=r['U']+1e-12 and 0<=auc<=r['U']+1e-12 and
             (b!=5*r['C'] or z==r['U']) and (found or z==0) and
             (first is not None or auc==0),'prefix')
        return z,auc,first if first is not None else 600,int(found)

    need(set(match)=={'left','right','ticks','left_U','right_U','counts','same_left_U','same_right_U'}
         and (match['left'],match['right'])==(left['task_id'],right['task_id']),'matched_ids')
    tick=match['ticks']
    u,v=match['left_U'],match['right_U']
    f0,m0,e0=match['counts']
    t0=m0+5*e0
    need(all(type(l) is int for l in (tick,f0,m0,e0)) and 20<=f0<=3600 and 20<=m0<=1500
         and 20<=e0<=min(left['E'],right['E']) and 120<=t0<=tick<=b,'matched_cap')
    for name,r,w in [('left',left,u),('right',right,v)]:
        z=match['same_'+name+'_U']
        need(0<=z<=w+1e-12 and 0<=w<=r['U']+1e-12 and (t0!=tick or w==z) and
             (tick!=5*r['C'] or w==r['U']) and
             (r['first_feasible_C'] is not None and r['first_feasible_C']<=tick/5 or w==0) and
             (r['first_feasible_C'] is not None and r['first_feasible_C']<=t0/5 or z==0),
             'matched_score')
    if left['C']==right['C']:
        need(t0==tick==b,'equal_endpoints')
    a,c,t,g=values(left)
    x,y,s,f=values(right)
    status=(left['feasible']>0,right['feasible']>0)
    return dict(problem=left['problem'],seed=left['seed'],U=left['U']-right['U'],
                common=a-x,AUC=c-y,first=t-s,common_left=g,common_right=f,
                exact=u-v,strict=match['same_left_U']-match['same_right_U'],
                cost=tick/5,joint_cost=t0/5,early=int(tick<1500),
                exact_left=int((left['first_feasible_C'] or 601)<=tick/5),
                exact_right=int((right['first_feasible_C'] or 601)<=tick/5),
                joint_left=int((left['first_feasible_C'] or 601)<=t0/5),
                joint_right=int((right['first_feasible_C'] or 601)<=t0/5),
                equal=int(left['C']==right['C']),both=int(all(status)),
                left_only=int(status==(True,False)),right_only=int(status==(False,True)),
                neither=int(not any(status)))


def summarize(group,items):
    need(len(items)==16 and [(r['problem'],r['seed']) for r in items]==fx.grid(),'balanced')
    loo=[fmean(r['U'] for r in items if r['seed']!=s) for s in fx.SEEDS]
    exact_loo=[fmean(r['exact'] for r in items if r['seed']!=s) for s in fx.SEEDS]
    status=('both','left_only','right_only','neither')
    weights={k:fsum(r['U'] for r in items if r[k])/16 for k in status}
    need(abs(fsum(weights.values())-fmean(r['U'] for r in items))<1e-12,'partition')
    return dict(group=group,leave_seed_out=[min(loo),max(loo)],contribution=weights,
                exact_leave_seed_out=[min(exact_loo),max(exact_loo)],
                exact_by_problem={p:fmean(r['exact'] for r in items if r['problem']==p) for p in fx.PROBLEMS},
                min_cost=min(r['cost'] for r in items),max_cost=max(r['cost'] for r in items),
                **{k:sum(r[k] for r in items) for k in (*status,'equal','common_left','common_right',
                    'exact_left','exact_right','joint_left','joint_right','early')},
                **{k:fmean(r[k] for r in items) for k in ('U','common','AUC','first','exact','strict','cost','joint_cost')})


def package(pairs,rows,matches):
    unique={}
    expected={}
    for _,x,y in pairs:
        for r in (x,y):
            expected.setdefault(r['task_id'],set()).add(int(5*min(x['C'],y['C'])))
    for row in rows:
        name=row['task_id']
        need(set(row)=={'task_id','auc','prefixes'} and name in expected and name not in unique and
             all(set(x)=={'ticks','U'} for x in row['prefixes']) and
             [x['ticks'] for x in row['prefixes']]==sorted(expected[name]),'curve_id')
        unique[name]=row
    need(set(expected)==set(unique),'complete_profiles')
    groups={}
    for (name,x,y),match in zip(pairs,matches,strict=True):
        groups.setdefault(name,[]).append(compare(x,y,unique,match))
    return dict(role='secondary_development',added_solves=0,model_calls=0,formal_blocks=0,
                summaries=[summarize(k,v) for k,v in groups.items()],profiles=rows,matches=matches)


def verify():
    d=json.loads(OUTPUT.read_bytes())
    need(d==package(panel(),d['profiles'],d['matches']),'profile_drift')
    return d['summaries']


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-replay',action='store_true')
    args=parser.parse_args()
    if args.private_replay:
        p=panel()
        result=package(p,*ledger_profiles(p))
    else:
        result=verify()
    print(json.dumps(result,allow_nan=False))
