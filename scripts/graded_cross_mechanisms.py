"""One-step mechanism checks on sealed FX histories, never substituted outcomes.

Default: check public counts and denominators only. With --private-replay,
rebuild them from all 64 local ledgers without fitting or buying new points.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from fractions import Fraction
import json
from multiprocessing import get_context
from pathlib import Path
from unittest.mock import patch

from design import decision_core as core
from scripts.graded_cross import PROBLEMS, ARMS, PUBLIC, tasks, verify
from scripts.graded_public import need, read_table
from src.m1 import fingerprint

MODES=('M_pressure','M_replacement','M_overlap','E_overlap')


def static_coverage(rows,k,w,rho):
    """Keep initial grid scores fixed, removing only within-batch overlap discount."""
    wm,we,wb,wd,wc,wj=w
    peak=max([1]+[r.mask.bit_count() for r in rows])
    alpha=(1-rho)/8

    def score(r):
        rank=wm*r.pm+we*r.pe+wb*r.boundary+wd*r.distance+wj*r.excess
        return rho*r.pm+alpha*(rank+wc*Fraction(r.mask.bit_count(),peak)),-r.key

    return sorted(r.key for r in sorted(rows,key=score,reverse=True)[:k])


def compare(stage,rows,k,w,rho,observed,select):
    """Return numbers of incoming IDs. Labels and policy parameters never leave."""
    need(stage in ('M','E') and isinstance(rho,Fraction) and type(k) is int and
         0<=k<=len(rows) and len(observed)==len(set(observed))==k,'selection')
    need(stage=='M' or rho==w[0]==w[5]==0,'E_features')
    pool={r.key for r in rows}
    actual=set(observed)
    need(len(pool)==len(rows) and actual<=pool,'source_pool')
    if not 0<k<len(rows):
        return {}
    need(not rho or all(not r.excess for r in rows),'incompatible_pressure')
    proposals={stage+'_overlap':static_coverage(rows,k,w,rho)}
    if stage=='M':
        proposals['M_pressure']=select(rows,k,w,Fraction(0))
        proposals['M_replacement']=select([replace(r,excess=Fraction(0)) for r in rows],k,w,rho)
    out={}
    for mode,alt in proposals.items():
        need(len(alt)==len(set(alt))==k and set(alt)<=pool,'alternative')
        out[mode]=len(set(alt)-actual)
    return out


def replay_one(release,task,policy):
    from scripts.graded_cross_panel import check_one
    original=core.select
    actions=[]
    stats={mode:dict(choices=0,slots=0,eligible=0,changed=0,replaced=0,first_t=None) for mode in MODES}

    def inspect(rows,k,w,rho=Fraction(0)):
        rows=list(rows)
        t=len(actions)//2+1
        stage='ME'[len(actions)%2]
        need(t<=20 and (stage!='M' or (k,len(rows))==(74,179)),'order')
        ids=original(rows,k,w,rho)
        actions.append(tuple(ids))
        for mode,n in compare(stage,rows,k,w,rho,ids,original).items():
            item=stats[mode]
            item['choices']+=1
            item['slots']+=k
            feasible=(mode.endswith('_overlap') or (mode=='M_pressure')==bool(rho))
            need(feasible or not n,'disabled_change')
            item['eligible']+=int(feasible)
            if n:
                item['changed']+=1
                item['replaced']+=n
                if item['first_t'] is None:
                    item['first_t']=t
        return ids

    # Each spawned worker replays exactly one controller at a time. Always
    # return the original decisions, with no effects on later model inputs.
    with patch.object(core,'select',inspect):
        cell,path,seal,_=check_one(release,task,policy,True)
    need(actions==[ids for pair in path for ids in pair] and len(actions)==40,'purchase_replay')
    return cell,seal,dict(task_id=task['task_id'],checks=stats)


def package(folder,rows):
    verify(folder)
    cells=read_table(folder/'cells.csv')
    meta=json.loads((folder/'summary.json').read_bytes())
    need(len(rows)==len(cells)==64 and [r['task_id'] for r in rows]==[x[0] for x in tasks()],'ids')
    report=[]
    for row,c in zip(rows,cells,strict=True):
        need(set(row)=={'task_id','checks'} and set(row['checks'])==set(MODES),'schema')
        for mode,x in row['checks'].items():
            need(set(x)=={'choices','slots','eligible','changed','replaced','first_t'} and
                 all(type(x[k]) is int for k in x if k!='first_t'),'types')
            n,q,k,j,t=(x[f] for f in ('choices','slots','changed','replaced','first_t'))
            need(k<=x['eligible']<=n and (not mode.endswith('_overlap') or x['eligible']==n),
                 'eligible')
            if mode.startswith('M'):
                need((n,q)==(20,1480) and j<=74*k,'M_budget')
            else:
                need(n==c['strict'] and 14*n<=q<=c['E']-20 and (n or not q),'E_budget')
            need(0<=k<=n and 0<=j<=q and ((k==j==0 and t is None) or
                 (0<k<=j and type(t) is int and 1<=t<=21-k)),'count')
            report.append(dict(problem=c['problem'],arm=c['arm'],mode=mode,**x))
        mp,mj=(row['checks'][k] for k in MODES[:2])
        need(mp['eligible']+mj['eligible']==20 and (not mp['first_t'] or
             mp['first_t']!=mj['first_t']),'exclusive_regimes')
    stats=[]
    for problem in (*PROBLEMS,'overall'):
        for arm in (*ARMS,'all'):
            for mode in MODES:
                group=[r for r in report if r['mode']==mode and problem in ('overall',r['problem'])
                       and arm in ('all',r['arm'])]
                stats.append(dict(problem=problem,arm=arm,mode=mode,paths=len(group),
                    affected=sum(r['first_t'] is not None for r in group),
                    **{k:sum(r[k] for r in group) for k in ('choices','slots','eligible','changed','replaced')}))
    return dict(stage='post_hoc_fixed_history',generation_requests=0,additional_solves=0,
                formal_blocks=0,decision_sha256=fingerprint(meta['decision']),rows=rows,summary=stats)


def recompute(folder):
    from scripts.graded_cross_panel import HOME,frozen,release_for,schedule
    from scripts.graded_cross import config
    verify(folder)
    def load(path):
        return json.loads(path.read_bytes())
    d=load(folder/'summary.json')['decision']
    rel=load(HOME/'release.json')
    cfg=config()
    rules=frozen(cfg)
    need(d==load(HOME/'decision.json') and fingerprint(rel)==d['release_sha256'] and
         rel==release_for(d['source_sha'],cfg,rules),'source')
    with ProcessPoolExecutor(max_workers=3,mp_context=get_context('spawn')) as pool:
        jobs=[pool.submit(replay_one,rel,t,p) for t,p in schedule(rules)]
        checked=[job.result() for job in jobs]
    cells,seals,rows=map(list,zip(*checked,strict=True))
    need(cells==read_table(folder/'cells.csv') and fingerprint(seals)==d['receipts_sha256'],
         'signed_paths')
    return package(folder,rows)


def verify_counts(folder):
    data=json.loads((folder/'mechanisms.json').read_bytes())
    need(package(folder,data['rows'])==data,'mechanism_drift')
    return data['summary'][-4:]


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    parser.add_argument('--private-replay',action='store_true')
    args=parser.parse_args()
    result=recompute(args.data) if args.private_replay else verify_counts(args.data)
    print(json.dumps(result,allow_nan=False))
