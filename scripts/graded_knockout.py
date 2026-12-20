"""Public schedule and paired effects for the development-only ablation."""
import argparse
import json
from math import isfinite
from pathlib import Path
from statistics import fmean

from scripts import graded_cross as base
from scripts.graded_cross_mechanisms import verify_counts
from scripts.graded_public import ROOT,need,read_table
from scripts.rehearsal_diagnostics import cells_by_rule
from src.m1 import fingerprint

CFG=ROOT/'configs/graded/knockout-v1.json'
PUBLIC=ROOT/'registry/graded/knockout-v1'
ARMS=('SS','GG')
VARIANTS=('P0','J0','D0')
KEYS={'P0':('M_pressure',),'J0':('M_replacement',),'D0':('M_overlap','E_overlap')}
FIELDS=base.FIELDS+('base_id','variant','first_stage','first_t','replaced')


def prediction(checks,variant):
    """The first M difference in a round precedes the first E difference."""
    items=[(checks[k]['first_t'],k[0]) for k in KEYS[variant] if checks[k]['first_t'] is not None]
    return min(items,key=lambda x:(x[0],x[1]!='M')) if items else (None,None)


def assignment(checks):
    expected=[(name,p,s,a) for name,p,s,a in base.tasks() if a in ARMS]
    need(set(checks)=={r[0] for r in expected},'original_grid')
    groups=[]
    jobs=[]
    for a in ARMS:
        for v in VARIANTS:
            family=[]
            for name,p,s,b in expected:
                if a!=b:
                    continue
                t,g=prediction(checks[name],v)
                family.append(dict(task_id='KO-'+name[3:]+'-'+v,base_id=name,problem=p,seed=s,
                                   arm=a,variant=v,first_t=t,first_stage=g))
            count=sum(t['first_t'] is not None for t in family)
            groups.append(dict(arm=a,variant=v,changed_paths=count,scheduled=16 if count else 0))
            if count:
                jobs.extend(family)
    return groups,jobs


def registration():
    verify_counts(base.PUBLIC)
    meta=json.loads((base.PUBLIC/'summary.json').read_bytes())
    shadow=json.loads((base.PUBLIC/'mechanisms.json').read_bytes())
    controls=read_table(base.PUBLIC/'cells.csv')
    original={r['task_id']:r for r in controls if r['arm'] in ARMS}
    groups,jobs=assignment({r['task_id']:r['checks'] for r in shadow['rows']
                            if r['task_id'] in original})
    cfg=dict(id='KO-v1-20261220',role='development',source_id='FX-v1-20261219',
             arms=list(ARMS),variants=list(VARIANTS),problems=list(base.PROBLEMS),
             seeds=list(base.SEEDS),costs=list(base.COSTS),gate='any_first_change_then_all_16',
             primary='base_minus_disabled_at_C600',reference=[2,2],scale=4,empty_U=0,
             formal_sample=False,formal_test_released=False,independent_design_blocks=0,
             reselection=False,local_cpu_only=True,max_parallel=3,max_solves=len(jobs),
             max_fits=20*len(jobs),max_F=3600*len(jobs),max_M=1500*len(jobs),max_E=300*len(jobs),
             max_C=600*len(jobs),generation_requests=0,automatic_retries=0,replacements=0,
             groups=groups,source_decision=fingerprint(meta['decision']),
             mechanisms_sha256=fingerprint(shadow),schedule_sha256=fingerprint(jobs))
    need(len(jobs)<=96 and len(jobs)==len({t['task_id'] for t in jobs}),'job_identity')
    return cfg,jobs,original


def design():
    cfg,jobs,original=registration()
    need(cfg==json.loads(CFG.read_bytes()),'knockout_registration')
    return cfg,jobs,original


def contrast(rows,original,problem,cost):
    x=[r for r in rows if problem in ('overall',r['problem'])]
    y=[original[r['base_id']] for r in x]
    n=16 if problem=='overall' else 8
    need(len(x)==len(y)==n,'incomplete_comparison')
    field='hv_at_C%d'%cost
    delta=[(on[field]-off[field])/4 for on,off in zip(y,x,strict=True)]
    def attained(r):
        t=r['first_feasible_C']
        return t is not None and t<=cost
    return dict(C=cost,problem=problem,n=n,enabled=fmean(r[field]/4 for r in y),
                disabled=fmean(r[field]/4 for r in x),gain=fmean(delta),
                higher=sum(z>0 for z in delta),tied=sum(z==0 for z in delta),
                lower=sum(z<0 for z in delta),success_enabled=sum(map(attained,y)),
                success_disabled=sum(map(attained,x)))


def analyze(rows,jobs,original,groups):
    need(len(rows)==len(jobs) and rows,'schedule')
    for r,t in zip(rows,jobs,strict=True):
        need(tuple(r)==FIELDS and all(r[k]==v for k,v in t.items()),'prelisted_intervention')
        on=original[t['base_id']]
        need(all(type(r[k]) is int for k in ('F','M','E','fits')) and
             (r['F'],r['M'],r['fits'])==(3600,1500,20) and 20<=r['E']<=300 and
             r['C']==300+r['E'] and r['U']==r['raw_hv']/4 and 0<=r['U']<=1 and
             all(0<=r['hv_at_C%d'%c]<=4 for c in base.COSTS) and
             isfinite(r['training_s']) and r['initial_hv']==on['initial_hv'] and
             r['feasible']-r['e_hit']==on['feasible']-on['e_hit'],'budget_and_pairing')
        if t['first_t'] is None:
            ignore=('task_id','training_s','elapsed_s','max_hv_error')
            need(r['replaced'] is None and all(r[k]==on[k] for k in base.FIELDS if k not in ignore),
                 'unchanged_actions')
        else:
            maximum=74 if t['first_stage']=='M' else min(14*t['first_t'],74*t['first_t']//2)
            need(type(r['replaced']) is int and 1<=r['replaced']<=maximum and
                 (t['first_stage']=='M' or min(r['strict'],on['strict'])>0),'first_split')
    cells_by_rule([r|dict(role='development',rule_sha256=r['arm']+'-'+r['variant']) for r in rows])
    panels=[]
    for spec in groups:
        arm,v=spec['arm'],spec['variant']
        sub=[r for r in rows if r['arm']==arm and r['variant']==v]
        need(len(sub)==spec['scheduled'],'eligible_panel')
        if not sub:
            continue
        control=[original[r['base_id']] for r in sub]
        def totals(part):
            return dict(success=sum(r['feasible']>0 for r in part),
                        **{k:sum(r[k] for r in part) for k in ('M','E','C','m_pass','strict','e_hit')})
        estimates=[contrast(sub,original,p,c) for c in base.COSTS for p in (*base.PROBLEMS,'overall')]
        panels.append(dict(**spec,enabled=totals(control),disabled=totals(sub),
                           first_M=sum(r['first_stage']=='M' for r in sub),
                           first_E=sum(r['first_stage']=='E' for r in sub),contrasts=estimates))
    terminal={(r['arm'],r['variant']):r['contrasts'][-1]['gain'] for r in panels}
    changes={v:terminal['GG',v]-terminal['SS',v] for v in VARIANTS if
             ('SS',v) in terminal and ('GG',v) in terminal}
    return dict(panels=panels,gain_GG_minus_SS=changes,
                maximum_HV_error=max(r['max_hv_error'] for r in rows))


def verify(folder=PUBLIC):
    cfg,jobs,original=design()
    meta=json.loads((folder/'summary.json').read_bytes())
    rows=read_table(folder/'cells.csv')
    stats=analyze(rows,jobs,original,cfg['groups'])
    d=meta['decision']
    need(d['id']==cfg['id'] and d['source_decision']==cfg['source_decision'] and
         d['completed']==len(jobs)==len(rows) and d['formal_sample'] is False and
         d['formal_test_released'] is False and d['role']==cfg['role'] and
         d['generation_requests']==d['unresolved']==d['formal_blocks']==0 and
         d['C']*5==d['M']+d['E']*5 and all(d[k]==sum(r[k] for r in rows)<=cfg['max_'+k]
            for k in ('F','M','E','C','fits')) and
         d['cells_sha256']==fingerprint(rows) and d['analysis_sha256']==fingerprint(stats)
         and meta['analysis']==stats and meta['config_sha256']==fingerprint(cfg),'decision')
    return dict(aggregate_checks=True,completed=len(rows),formal_blocks=0,C=d['C'],
                panels=len(stats['panels']),private_receipts_verified_here=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    parser.add_argument('--design',action='store_true')
    args=parser.parse_args()
    print(json.dumps(design()[0]['groups'] if args.design else verify(args.data)))
