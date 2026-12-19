"""Public, solver-free reanalysis of a fixed four-way development comparison."""
import argparse
import json
from math import isfinite
from pathlib import Path
from statistics import fmean, median

from scripts.graded_public import ROOT, PLAN, need, read_table
from scripts.rehearsal_diagnostics import PUBLIC as PRIOR, cells_by_rule, verify as previous
from src.m1 import fingerprint

CFG=ROOT/'configs/graded/cross-v1.json'
PUBLIC=ROOT/'registry/graded/cross-v1'
ARMS=('SS','GS','SG','GG')
PROBLEMS=('MW7','LIRCMOP1')
SEEDS=tuple(range(4401,4409))
COSTS=(60,150,300,450,600)
EDGES=(('SS','GS','M'),('SG','GG','M'),('SS','SG','E'),('GS','GG','E'))
FIELDS=('task_id','problem','seed','arm','F','M','E','C','fits','m_pass','strict','e_hit',
        'initial_hv','feasible','first_feasible_C','raw_hv','U','training_s',
        *('hv_at_C%d'%c for c in COSTS),'elapsed_s','max_hv_error')
EDGE_FIELDS=('problem','seed','left','right','stage','first_t','replaced')


def config():
    c=json.loads(CFG.read_bytes())
    proto=json.loads((PLAN/'protocol.json').read_bytes())
    old=proto['rehearsal']
    prior=set(proto['PIL']['seeds'])
    for name in ('dev_seeds','mock_validation_seeds','mock_test_seeds'):
        prior.update(old[name])
    need(not prior.intersection(SEEDS) and c['source_decision']==previous()['decision_sha256']
         and c['id']=='FX-v1-20261219' and c['role']=='development'
         and all(c[k] is False for k in ('formal_sample','formal_test_released','shared_solves',
                                          'reselection'))
         and c['pressure'] is True and c['local_cpu_only'] is True
         and c['arms']==list(ARMS) and c['components']==['M','E']
         and c['symbols']==dict(S='mutation',G='gpt')
         and c['problems']==list(PROBLEMS) and c['seeds']==list(SEEDS)
         and c['costs']==list(COSTS) and c['reference']==[2,2] and c['scale']==4 and c['empty_U']==0
         and c['max_parallel']==3 and c['max_solves']==64 and c['max_C']==38400
         and c['max_F']==230400 and c['max_M']==96000 and c['max_E']==19200
         and c['max_fits']==1280 and c['generation_requests']==c['automatic_retries']
         ==c['replacements']==c['independent_design_blocks']==0,'fixed_development_only')
    return c


def grid():
    return [(p,s) for s in SEEDS for p in PROBLEMS]


def tasks():
    return [('FX-%02d-%s'%(i,a),p,s,a) for i,(p,s) in enumerate(grid(),1) for a in ARMS]


def effects(values):
    need(set(values)==set(ARMS) and all(type(x) in (int,float) and 0<=x<=1
                                      for x in values.values()),'paired_utility')
    ss,gs,sg,gg=(values[k] for k in ARMS)
    m0,m1=gs-ss,gg-sg
    e0,e1=sg-ss,gg-gs
    return dict(delta=gg-ss,M=(m0+m1)/2,E=(e0+e1)/2,interaction=m1-m0,
                M_given_S=m0,M_given_G=m1,E_given_S=e0,E_given_G=e1)


def equal_means(rows):
    need(rows and all(p in PROBLEMS for p,_ in rows),'families')
    buckets=[[v for p,v in rows if p==family] for family in PROBLEMS]
    need(all(buckets),'missing_family')
    return fmean(fmean(b) for b in buckets)


def audit_edges(rows, outcomes):
    expected=[(p,s,a,b,g) for p,s in grid() for a,b,g in EDGES]
    need(len(rows)==len(expected),'edge_count')
    for r,key in zip(rows,expected,strict=True):
        p,s,a,b,g=key
        need(tuple(r)==EDGE_FIELDS and tuple(r[k] for k in EDGE_FIELDS[:5])==key,'edge_id')
        q=r['first_t']
        left=outcomes[a,'development',a,p,s]
        right=outcomes[b,'development',b,p,s]
        if q is None:
            need(r['replaced'] is None and left==right,'unchanged_pair')
        else:
            need(type(q) is int and 1<=q<=20 and type(r['replaced']) is int and
                 1<=r['replaced']<=(74 if g=='M' else min(14*q,74*q//2))
                 and (g=='M' or min(left.strict,right.strict)>0),'first_difference')


def validate(cells,edges):
    need(len(cells)==64,'grid_size')
    for r,key in zip(cells,tasks(),strict=True):
        need(tuple(r)==FIELDS and tuple(r[k] for k in FIELDS[:4])==key,'cell_order')
        need(all(type(r[k]) is int for k in ('F','M','E','fits')) and
             (r['F'],r['M'],r['fits'])==(3600,1500,20) and 20<=r['E']<=300
             and r['C']==300+r['E'] and r['U']==r['raw_hv']/4 and 0<=r['U']<=1
             and all(type(r['hv_at_C%d'%c]) in (float,int) and
                     0<=r['hv_at_C%d'%c]<=4 for c in COSTS)
             and 0<=r['initial_hv']<=4 and isfinite(r['training_s']),'cell_accounting')
    # The four public arm names label distinct private policies. No rule bytes are needed.
    outcomes=cells_by_rule([r|dict(role='development',rule_sha256=r['arm']) for r in cells])
    audit_edges(edges,outcomes)


def analysis(cells,edges):
    validate(cells,edges)
    index={(r['problem'],r['seed'],r['arm']):r for r in cells}
    paired=[]
    for c in COSTS:
        for p,s in grid():
            values={a:index[p,s,a]['hv_at_C%d'%c]/4 for a in ARMS}
            paired.append(dict(problem=p,seed=s,C=c,**values,**effects(values)))
    summaries=[]
    for c in COSTS:
        for problem in (*PROBLEMS,'overall'):
            selected=[x for x in paired if x['C']==c and problem in ('overall',x['problem'])]
            means={k:fmean(x[k] for x in selected) for k in (*ARMS,*effects(dict.fromkeys(ARMS,0)))}
            need(abs(means['M']+means['E']-means['delta'])<1e-12 and
                 abs(means['E_given_G']-means['E_given_S']-means['interaction'])<1e-12,
                 'decomposition')
            summaries.append(dict(C=c,problem=problem,n=len(selected),**means,
                                  higher=sum(x['delta']>0 for x in selected),
                                  tied=sum(x['delta']==0 for x in selected),
                                  lower=sum(x['delta']<0 for x in selected)))
    terminal=[x for x in paired if x['C']==600]
    sensitivity=[dict(problem=row['problem'],seed=row['seed'],
                      delta_without=equal_means([(x['problem'],x['delta']) for x in terminal
                                                  if x is not row])) for row in terminal]
    totals={}
    for a in ARMS:
        rows=[r for r in cells if r['arm']==a]
        first=[r['first_feasible_C'] for r in rows if r['first_feasible_C'] is not None]
        totals[a]=dict(n=len(rows),feasible_runs=len(first),empty=len(rows)-len(first),
                       median_first_if_feasible=median(first) if first else None,
                       **{k:sum(r[k] for r in rows) for k in
                          ('F','M','E','C','fits','strict','m_pass','e_hit','feasible')})
    switching={a+'-'+b:sum(row['first_t'] is not None for row in edges if
                            (row['left'],row['right'])==(a,b)) for a,b,_ in EDGES}
    return paired,dict(role='development',formal_blocks=0,generation_requests=0,reused=0,
                       totals=totals,change_counts=switching,contrasts=summaries,
                       leave_one_pair_out=sensitivity,maximum_HV_error=max(r['max_hv_error'] for r in cells))


def verify(folder=PUBLIC):
    cfg=config()
    meta=json.loads((folder/'summary.json').read_bytes())
    cells,edges,pairs=(read_table(folder/(k+'.csv')) for k in ('cells','edges','paired'))
    actual,stats=analysis(cells,edges)
    d=meta['decision']
    need(pairs==actual and stats==meta['analysis'] and meta['config_sha256']==fingerprint(cfg)
         and meta['tables']==dict(cells=fingerprint(cells),edges=fingerprint(edges),
                                  paired=fingerprint(pairs)), 'aggregate_drift')
    need(d['id']==cfg['id'] and d['role']=='development'
         and d['source_decision']==cfg['source_decision'] and d['completed']==len(cells)==64
         and d['unresolved']==d['generation_requests']==d['formal_blocks']==0
         and d['formal_test_released'] is False and d['formal_sample'] is False
         and all(d[k]==sum(x[k] for x in cells)<=cfg['max_'+k] for k in ('F','M','E','C','fits'))
         and d['C']*5==d['M']+5*d['E'] and d['analysis_sha256']==fingerprint(stats),
         'release_or_totals')
    return dict(aggregate_checks=True,private_receipts_verified_here=False,
                completed=d['completed'],formal_blocks=0,C=d['C'],final=stats['contrasts'][-1])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    print(json.dumps(verify(parser.parse_args().data)))
