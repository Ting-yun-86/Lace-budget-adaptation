"""Audit immutable acquisition streams at prospectively specified payments."""
import json

from design.graded_equal_cost import SIZES,TARGETS
from scripts.graded_audit import slice_area
from scripts.graded_public import need
from scripts.read_sealed import open_sealed
from src.m3_metrics import replay


def paid_points(folder,summary,seal):
    """Two independent HV constructions and direct receipts at each exact tick."""
    with open_sealed(folder,seal['ledger_sha256']) as (e,_,_):
        result=replay(e)
        need(result['completed'] and result['final_hv']==summary['raw_hv'],'terminal_HV')
        raw=e.db.execute("SELECT response FROM commands WHERE state='committed' ORDER BY rowid")
        seen,found,records={},{},{}
        counts=dict.fromkeys('FME',0)
        error=0.
        for (payload,),event in zip(raw,result['events'],strict=True):
            batch=json.loads(payload)
            g=batch['group']
            for item in batch['results']:
                x=tuple(item['point'])
                obs=seen.setdefault(x,{})
                need(g not in obs and (g=='F' or 'F' in obs) and (g!='E' or 'M' in obs),
                     'purchase_order')
                obs[g]=item['value']
                counts[g]+=1
                if g=='E':
                    need(counts['E']<=20 or obs['M'][0]<=0,'unqualified')
                    if obs['M'][0]<=0 and obs['E'][0]<=0:
                        found[x]=tuple(obs['F'])
            tick=counts['M']+5*counts['E']
            need(tick==event['ticks'],'paid_ticks')
            if tick not in (5*c for c in TARGETS) or g=='F':
                continue
            c=tick//5
            need(c not in records,'repeated_boundary')
            area=slice_area(list(found.values()))
            error=max(error,abs(area-event['HV']))
            records[c]=counts|dict(feasible=len(found),U=event['HV']/4)
        need(tuple(records)==TARGETS and counts==summary['logical'] and error<=1e-12,
             'missing_paid_boundary')
        prior={x['C']:x['HV'] for x in result['checkpoints']}
        need(all(prior[c]==records[c]['U']*4 for c in (150,300)),'checkpoint_drift')
        return records,error


def validate_rounds(trace,on):
    waiting=set()
    passes=spent=strict=hits=0
    need(len(trace['rounds'])==20,'schedule')
    for t,row in enumerate(trace['rounds'],1):
        m=set(row['m_ids'])
        e=set(row['e_ids'])
        new=set(row['m_pass'])
        b=14*t-spent
        pool=waiting|new
        k=min(len(pool),b)
        need(row['t']==t and row['wait_before']==len(waiting) and
             len(m)==len(row['m_ids'])==SIZES[t-1] and
             m<=set(range(21+179*(t-1),21+179*t)) and new<=m and
             e<=pool and len(e)==len(row['e_ids'])==k and
             (row['rho'][0]>0)==(on and len(waiting)<b) and
             row['balance']==dict(b=b,n=len(pool),k=k,waiting=len(pool)-k,credit=b-k,
                                  choice=len(pool)>k),'queue')
        waiting=pool-e
        strict+=int(len(pool)>k)
        passes+=len(new)
        spent+=k
        hits+=row['hits']
        need(spent==min(passes,14*t) and row['ticks']==120+sum(SIZES[:t])+5*spent,'credit')
    return dict(m_pass=passes,strict=strict,e_hit=hits)
