"""Export a de-identified, complete panel after the independent pilot audit.

Point ordinals, labels, parameters, prompts and per-purchase logs never enter
the publication tables. No missing metric is imputed as a zero.
"""
import csv
from io import StringIO
import json
import math
from statistics import fmean

from scripts.engine_audit import require
from scripts.graded_panel import (PANEL, certified_panel, inputs, load, pilot_matrix)
from src.m1 import fingerprint

ARMS=('G00','G10','G01','G11')


def fraction(n,den):
    return n/den if den else None


def means(values):
    rows=[x for x in values if x is not None]
    return fmean(rows) if rows else None


def summary_rounds(task, trace):
    base={k:task[k] for k in ('task_id','problem','seed','group')}
    arrivals,spent,prior=0,0,set()
    data=[]
    for t,r in enumerate(trace['rounds'],1):
        a=set(r['m_pass'])
        chosen=set(r['e_ids'])
        pool=prior|a
        arrivals+=len(a)
        allowance=14*t-spent
        n=len(pool)
        k=min(allowance,n)
        require(len(r['m_ids'])==len(set(r['m_ids']))==74 and a<=set(r['m_ids'])
                and len(chosen)==len(r['e_ids'])==k and chosen<=pool and r['wait_before']==len(prior)
                and k==r['balance']['k'] and (n>k)==(arrivals>14*t) and r['t']==t,
                'supply_reconciliation')
        changes=None
        if task['group']=='G00':
            other=set(r['shadow_e'])
            require(len(other)==len(r['shadow_e'])==k and other<=pool,'shadow_eligibility')
            changes=len(chosen-other) if k else None
        spent+=k
        require(spent==min(arrivals,14*t) and r['ticks']==120+74*t+5*spent and 0<=r['hits']<=k,
                'purchase_reconciliation')
        def sources(ids):
            count=[0,0,0]
            for key in ids:
                j=key-21-179*(t-1)
                require(0<=j<179,'source_range')
                count[int(j>=45)+int(j>=112)]+=1
            return count
        fields={}
        for label,ids in [('m_buy',r['m_ids']),('m_pass',a)]:
            fields.update({label+'_'+s:v for s,v in zip(('global','boundary','refine'),
                                                          sources(ids),strict=True)})
        data.append(dict(**base,t=t,new_m_pass=len(a),cumulative_m_pass=arrivals,
                         prior_wait=len(prior),pool=n,e_available=allowance,e_buy=k,
                         e_from_wait=len(chosen&prior),e_hit=r['hits'],e_rate=fraction(r['hits'],k),
                         wait_end=n-k,credit_end=allowance-k,strict=int(n>k),
                         shadow_count=changes,shadow_rate=fraction(changes,k) if changes is not None else None,
                         rho=r['rho'][0]/r['rho'][1],fallback=r['generation']['fallback'],
                         feasible=r['feasible'],archive=r['archive_size'],raw_hv=r['raw_hv'],
                         C=r['ticks']/5,**fields))
        prior=pool-chosen
    require(len(data)==20,'round_total')
    return data


def same_until_switch(baseline, alternate):
    """G01 must implement the G00 shadow until their first different purchase."""
    require(baseline['initial_hv']==alternate['initial_hv'],'paired_start')
    for r,s in zip(baseline['rounds'],alternate['rounds'],strict=True):
        require(all(r[k]==s[k] for k in ('t','m_ids','m_pass','wait_before','active','balance'))
                and r['shadow_e']==s['e_ids'],'paired_decision')
        if r['e_ids']!=s['e_ids']:
            return r['t']
        require(all(r[k]==s[k] for k in ('hits','ticks','feasible','raw_hv')),'paired_evidence')
    return None


def cell_metrics(report, trace, receipt, data):
    task=report['task']
    key={k:task[k] for k in ('task_id','problem','seed','group')}
    strict=[r for r in data if r['strict']]
    all_take=[r for r in data if not r['strict'] and r['e_buy']]
    total=lambda k:sum(r[k] for r in data)
    ind=report['independent']
    is_shadow=task['group']=='G00'
    changes=sum(r['shadow_count'] for r in strict) if is_shadow else None
    require(report['logical']['E']==20+total('e_buy') and
            total('e_hit')+ind['initial_feasible_count']==ind['feasible_count']
            and report['raw_hv']==data[-1]['raw_hv'] and report['C']==data[-1]['C']
            and report['initial_hv']==trace['initial_hv'],'cell_consistency')
    return dict(**key,status=report['status'],verified=report['replay_verified'],
                **report['logical'],C=report['C'],fits=report['fits'],steps=report['steps'],
                m_pass=total('new_m_pass'),m_pass_rate=total('new_m_pass')/1480,
                strict_rounds=len(strict),all_selected_rounds=len(all_take),
                empty_rounds=20-len(strict)-len(all_take),waiting=data[-1]['wait_end'],
                unused=data[-1]['credit_end'],e_from_wait=total('e_from_wait'),
                e_hit=total('e_hit'),e_rate=fraction(total('e_hit'),total('e_buy')),
                shadow_rounds=sum(bool(r['shadow_count']) for r in strict) if is_shadow else None,
                strict_swapped=changes,
                strict_shadow_rate=means(x['shadow_rate'] for x in strict),
                full_shadow_rate=means(x['shadow_rate'] for x in all_take),
                initial_feasible=ind['initial_feasible_count'],feasible=ind['feasible_count'],
                inside=ind['in_box'],archive=report['archive_size'],first_feasible_C=report['first_feasible_C'],
                initial_hv=report['initial_hv'],raw_hv=report['raw_hv'],gain=report['raw_hv']-report['initial_hv'],
                max_hv_error=ind['max_hv_abs_error'],elapsed_s=receipt['elapsed_s'],
                fit_s=report['training_s'],policy_cpu_s=report['cpu_s']['policy'],
                prediction_cpu_s=report['cpu_s']['prediction'],fallback=total('fallback'))


def contrast(rows):
    require(set(rows)==set(ARMS),'incomplete_pair')
    out={}
    for measure in ('raw_hv','C','m_pass','e_hit'):
        base,m,e,both=[rows[arm][measure] for arm in ARMS]
        out.update({measure+'_M':m-base,measure+'_E':e-base,
                    measure+'_interaction':math.fsum([both,-m,-e,base]),
                    measure+'_joint':both-base})
    return out


def build(details,receipts):
    cells,curves,pairs,by_seed,tapes=[],[],[],{},{}
    for (r,tr),rec in zip(details,receipts,strict=True):
        task=r['task']
        require(rec['task_id']==task['task_id'],'receipt_order')
        data=summary_rounds(task,tr)
        row=cell_metrics(r,tr,rec,data)
        cells.append(row)
        curves.extend(data)
        seed=(row['problem'],row['seed'])
        by_seed.setdefault(seed,{})[row['group']]=row
        tapes.setdefault(seed,{})[row['group']]=tr
    for (p,s),group in by_seed.items():
        a=tapes[p,s]
        t=same_until_switch(a['G00'],a['G01'])
        pairs.append(dict(problem=p,seed=s,first_E_switch=t,**contrast(group)))
    require((len(cells),len(curves),len(pairs))==(32,640,8),'export_denominators')
    grouped=[]
    for p in dict.fromkeys(r['problem'] for r in cells):
        for g in ARMS:
            rs=[r for r in cells if r['problem']==p and r['group']==g]
            require(len(rs)==4,'arm_size')
            grouped.append(dict(problem=p,group=g,n=4,
                        initial_positive=sum(r['initial_hv']>0 for r in rs),
                        positive=sum(r['raw_hv']>0 for r in rs),
                        gained=sum(r['gain']>0 for r in rs),
                        any_feasible=sum(r['feasible']>0 for r in rs),
                        mean_C=means(r['C'] for r in rs),mean_hv=means(r['raw_hv'] for r in rs),
                        mean_gain=means(r['gain'] for r in rs),
                        strict=sum(r['strict_rounds'] for r in rs),
                        m_pass=sum(r['m_pass'] for r in rs),m_buy=5920,
                        e_hit=sum(r['e_hit'] for r in rs),e_buy=sum(r['E']-20 for r in rs),
                        shadow_changed=sum(r['shadow_rounds'] for r in rs) if g=='G00' else None))
    return dict(cells=cells,rounds=curves,paired=pairs,arms=grouped)


def table(rows):
    buffer=StringIO(newline='')
    writer=csv.DictWriter(buffer,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def save(path,content):
    payload=content.encode('utf-8')
    if path.exists():
        require(path.read_bytes()==payload,'changed_output')
    else:
        with path.open('xb') as f:
            f.write(payload)


def export():
    cfg,protocol=inputs()
    decision,details,receipts=certified_panel(cfg,pilot_matrix(protocol),protocol,deep=False)
    data=build(details,receipts)
    out=PANEL.parent/'pilot-v1.1-summary'
    out.mkdir(exist_ok=True)
    for k,rows in data.items():
        save(out/(k+'.csv'),table(rows))
    raw=load(PANEL/'release.json')
    public=dict(decision=decision,eng=raw['certificate_sha256'],host=raw['host'],
                seeds=protocol['PIL']['seeds'],budget=cfg['budgets'],
                tables={k:dict(count=len(v),sha256=fingerprint(v)) for k,v in data.items()},
                identities=[dict(task_id=r['task']['task_id'],controller=r['policy'],
                                 ledger_sha256=r['ledger_sha256'],decision_sha256=r['decision_sha256'],
                                 initial_design=r['initial_design'],archive_sha256=r['archive_sha256'])
                            for r,tr in details])
    save(out/'summary.json',json.dumps(public,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(decision))
    print(table(data['arms']))


if __name__=='__main__':
    export()
