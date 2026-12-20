"""Public, solver-free reanalysis of the exact-spend pressure experiment."""
import argparse
import json
from math import fsum, isfinite
from pathlib import Path
from statistics import fmean

from design.graded_equal_cost import SIZES,TARGETS
from scripts import graded_cross as fx, graded_knockout as ko
from scripts.graded_public import ROOT,read_table,need
from src.m1 import fingerprint

CFG=ROOT/'configs/graded/equal-cost-v1.json'
PUBLIC=ROOT/'registry/graded/equal-cost-v1'
SEEDS=tuple(range(4501,4513))
PROBLEMS=fx.PROBLEMS
ARMS=('SS','GG')
SCOPE=('F','M','E','feasible','U')
FIELDS=('task_id','problem','seed','arm','pressure','F','M','E','C','fits',
        'm_pass','strict','e_hit','initial_feasible','initial_hv','feasible',
        'first_feasible_C','U','raw_hv','elapsed_s','training_s','max_hv_error',
        *(f'{name}_C{c}' for c in TARGETS for name in SCOPE))
EDGE_FIELDS=('problem','seed','arm','first_t','replaced')


def config():
    ko.verify()
    c=json.loads(CFG.read_bytes())
    parent=json.loads((ko.PUBLIC/'summary.json').read_bytes())['decision']
    old=json.loads((fx.PLAN/'protocol.json').read_bytes())
    used=set(old['PIL']['seeds'])|set(fx.SEEDS)
    for k in ('dev_seeds','mock_validation_seeds','mock_test_seeds'):
        used.update(old['rehearsal'][k])
    need(used.isdisjoint(SEEDS) and c['source_id']==parent['id'] and
         c['source_ko_analysis']==parent['analysis_sha256'] and
         c['source_fx']==parent['source_decision'] and
         c['source_ko']=='aa822a3230283da9a371c76a3315b276c5a9fa41' and
         c['id']=='EC-v1-20261220' and c['role']=='development' and
         c['arms']==list(ARMS) and c['problems']==list(PROBLEMS) and c['seeds']==list(SEEDS)
         and c['pressure']==[True,False] and all(type(v) is bool for v in c['pressure'])
         and c['M_cycle']*4==list(SIZES)==[75,75,70,75,75]*4
         and c['rounds']==20 and c['initial']==20 and c['F_per_round']==179
         and c['pressure_nominal_batch']==74 and c['E_release']==14 and
         c['exact_costs']==list(TARGETS)==[150,300,320] and c['primary_cost']==320 and
         c['primary']=='U_on_minus_U_off_per_frozen_rule' and c['empty_U']==0 and
         c['secondary']==['feasibility','early_costs','full_trajectory_cap_600',
                          'difference_of_pressure_effects'] and
         c['reference']==[2,2] and c['scale']==4 and c['max_parallel']==3 and c['local_cpu_only'] is True
         and c['formal_sample'] is c['formal_test_released'] is c['reselection'] is False and
         c['generation_requests']==c['automatic_retries']==c['replacements']==c['independent_design_blocks']==0
         and [c['max_'+k] for k in ('solves','fits','F','M','E','C')]==[96,1920,345600,144000,28800,57600],
         'frozen_scope')
    return c


def grid():
    return [(p,s) for s in SEEDS for p in PROBLEMS]


def tasks():
    return [('EC-%02d-%s-%s'%(i,a,'on' if on else 'off'),p,s,a,on)
            for i,(p,s) in enumerate(grid(),1) for a in ARMS for on in (True,False)]


def validate(rows,edges):
    need(len(rows)==96 and len(edges)==48,'panel_size')
    index={}
    starts={}
    for r,job in zip(rows,tasks(),strict=True):
        name,p,s,a,on=job
        need(tuple(r)==FIELDS and tuple(r[k] for k in FIELDS[:5])==job and
             type(r['pressure']) is bool,'cell_order')
        need(all(type(r[k]) is int for k in ('F','M','E','fits','strict','feasible','initial_feasible',
             'm_pass','e_hit')) and (r['F'],r['M'],r['fits'])==(3600,1500,20) and
             0<=r['m_pass']<=1480 and r['E']==20+min(280,r['m_pass']) and r['C']==300+r['E']
             and 0<=r['strict']<=20 and (r['m_pass']<=280 or r['strict']>0) and
             0<=r['initial_feasible']<=20 and 0<=r['e_hit']<=r['E']-20 and
             r['feasible']==r['initial_feasible']+r['e_hit'] and 0<=r['U']==r['raw_hv']/4<=1
             and isfinite(r['elapsed_s']) and 0<r['training_s']<=r['elapsed_s']
             and 0<=r['max_hv_error']<=1e-12,'accounting')
        first=r['first_feasible_C']
        need((not r['feasible'] and first is None and r['U']==0) or
             (r['feasible'] and first is not None and 24<=first<=r['C']
              and (first==24)==bool(r['initial_feasible'])),'first_hit')
        start=(r['initial_feasible'],r['initial_hv'])
        need(starts.setdefault((p,s),start)==start and 0<=start[1]<=4 and
             (start[0] or not start[1]),'start')
        prev=(20,20,20,start[0],start[1]/4)
        for c in TARGETS:
            point=tuple(r[f'{k}_C{c}'] for k in SCOPE)
            f,m,e,n,u=point
            t,rem=divmod(f-20,179)
            end_m=20+sum(SIZES[:t])
            need(all(type(k) is int for k in point[:4]) and rem==0 and 1<=t<=20 and
                 20+sum(SIZES[:t-1])<m<=end_m and 20<=e<=20+14*(t-(m<end_m)) and
                 m+5*e==5*c and all(l<=v<=r[k] for l,v,k in zip(prev[:4],point[:4],SCOPE[:4])) and
                 prev[-1]-1e-12<=u<=r['U']+1e-12 and 0<=u<=1 and
                 (bool(n)==(first is not None and first<=c)) and (n or not u) and
                 n-prev[3]<=e-prev[2] and (n!=prev[3] or u==prev[4])
                 and r['feasible']-n<=r['E']-e and (n!=r['feasible'] or u==r['U'])
                 and (c!=r['C'] or (n,u)==(r['feasible'],r['U'])),
                 'exact_spend')
            prev=point
        index[p,s,a,on]=r
    for edge,(p,s,a) in zip(edges,[(p,s,a) for p,s in grid() for a in ARMS],strict=True):
        need(tuple(edge)==EDGE_FIELDS and tuple(edge[k] for k in EDGE_FIELDS[:3])==(p,s,a),'edge_order')
        t=edge['first_t']
        if t is None:
            x,y=index[p,s,a,True],index[p,s,a,False]
            need(edge['replaced'] is None and all(x[k]==y[k] for k in FIELDS if k not in
                 ('task_id','pressure','training_s','elapsed_s','max_hv_error')),'same_actions')
        else:
            need(type(t) is int and 1<=t<=20 and type(edge['replaced']) is int and
                 1<=edge['replaced']<=SIZES[t-1],'edge')
    return index


def split_effect(pairs):
    """Partition the mean over ALL pairs, retaining both-empty and zero-HV cases."""
    groups={'on_only':(1,0),'off_only':(0,1),'both':(1,1),'neither':(0,0)}
    parts={}
    for label,flags in groups.items():
        rows=[p for p in pairs if (p['success_on'],p['success_off'])==flags]
        parts[label]=dict(n=len(rows),contribution=fsum(r['delta'] for r in rows)/len(pairs))
    need(sum(v['n'] for v in parts.values())==len(pairs) and
         abs(fsum(v['contribution'] for v in parts.values())-fmean(r['delta'] for r in pairs))<1e-12,
         'feasibility_partition')
    return parts


def analysis(rows,edges):
    idx=validate(rows,edges)
    differences=[]
    summaries=[]
    for cost in (*TARGETS,600):
        suffix=f'_C{cost}' if cost<600 else ''
        for p,s in grid():
            for a in ARMS:
                x,y=(idx[p,s,a,on] for on in (True,False))
                u,v=x['U'+suffix],y['U'+suffix]
                hx,hy=int(x['feasible'+suffix]>0),int(y['feasible'+suffix]>0)
                differences.append(dict(problem=p,seed=s,arm=a,C=cost,on=u,off=v,delta=u-v,
                    success_on=hx,success_off=hy,f_on=x['F'+suffix],f_off=y['F'+suffix],
                    m_on=x['M'+suffix],m_off=y['M'+suffix],
                    e_on=x['E'+suffix],e_off=y['E'+suffix]))
        for a in ARMS:
            for problem in (*PROBLEMS,'overall'):
                sub=[r for r in differences if r['C']==cost and r['arm']==a
                     and problem in ('overall',r['problem'])]
                need(len(sub)==(24 if problem=='overall' else 12),'pair_denominator')
                summary=dict(C=cost,arm=a,problem=problem,n=len(sub),
                    **{k:fmean(r[k] for r in sub) for k in ('on','off','delta')},
                    **{k:sum(r[k] for r in sub) for k in
                       ('success_on','success_off','f_on','f_off','m_on','m_off','e_on','e_off')},
                    feasibility=split_effect(sub),
                    same_counts=sum(all(r[g+'_on']==r[g+'_off'] for g in 'fme') for r in sub),
                    higher=sum(r['delta']>0 for r in sub),tied=sum(r['delta']==0 for r in sub),
                    lower=sum(r['delta']<0 for r in sub))
                if cost in TARGETS:
                    need(all(summary['m_'+g]+5*summary['e_'+g]==5*cost*len(sub)
                             for g in ('on','off')),'group_spend')
                summaries.append(summary)
    primary={}
    for a in ARMS:
        chosen=[r for r in differences if r['arm']==a and r['C']==320]
        loo=[fmean(r['delta'] for r in chosen if r['seed']!=seed) for seed in SEEDS]
        primary[a]=dict(delta=fmean(r['delta'] for r in chosen),seed_omission=[min(loo),max(loo)],
                        changed=sum(r['first_t'] is not None for r in edges if r['arm']==a),
                        both=sum(r['success_on']*r['success_off'] for r in chosen),
                        neither=sum(not r['success_on'] and not r['success_off'] for r in chosen))
    results=dict(contrasts=summaries,primary=primary,
                 difference_of_pressure_effects=primary['GG']['delta']-primary['SS']['delta'],
                 exact_measurements=len(rows)*len(TARGETS),
                 maximum_HV_error=max(r['max_hv_error'] for r in rows))
    return differences,results


def verify(folder=PUBLIC):
    cfg=config()
    rows,edges,pairs=[read_table(folder/(k+'.csv')) for k in ('cells','edges','paired')]
    actual,stats=analysis(rows,edges)
    data=json.loads((folder/'summary.json').read_bytes())
    d=data['decision']
    need(data['config_sha256']==fingerprint(cfg) and pairs==actual and stats==data['analysis']
         and fingerprint(actual)==fingerprint(pairs) and fingerprint(stats)==fingerprint(data['analysis'])
         and all(len(d[k])==n and set(d[k])<=set('0123456789abcdef') for k,n in
                 [('source_sha',40),('release_sha256',64),('receipts_sha256',64)])
         and data['tables']==dict(cells=fingerprint(rows),edges=fingerprint(edges),
                                  paired=fingerprint(pairs)) and
         d['id']==cfg['id'] and d['source_ko_analysis']==cfg['source_ko_analysis']
         and d['role']=='development' and d['formal_test_released'] is False and
         d['formal_sample'] is False and d['generation_requests']==d['formal_blocks']==d['unresolved']==0
         and d['completed']==len(rows)==96 and d['analysis_sha256']==fingerprint(stats) and
         all(d[k]==sum(r[k] for r in rows)<=cfg['max_'+k] for k in ('F','M','E','C','fits'))
         and d['C']*5==d['M']+5*d['E'],'decision')
    return dict(aggregate_checks=True,private_receipts_verified_here=False,completed=96,
                formal_blocks=0,exact_measurements=stats['exact_measurements'],C=d['C'],
                primary=stats['primary'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    parser.add_argument('--design',action='store_true')
    args=parser.parse_args()
    print(json.dumps(config() if args.design else verify(args.data)))
