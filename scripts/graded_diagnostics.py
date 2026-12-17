"""Exploratory pilot summaries. No oracle access or retroactive gate changes.

Only purchased responses inform denominators. A false-pass rate describes
forecasts subsequently verified under the policy, never unseen alternatives.
"""
from scripts.engine_audit import require
from scripts.graded_panel import PANEL, certified_panel, inputs, pilot_matrix
from scripts.graded_report import fraction, save, summary_rounds, table

COSTS = (30,75,150,225,300)
SOURCES = dict(global_draw=('global',45), boundary=('boundary',67), refine=('refine',67))


def summarize(report, trace):
    task = report['task']
    rounds = summary_rounds(task, trace)
    out = {k:task[k] for k in ('task_id','problem','seed','group')}
    def first(key):
        return next((r['t'] for r in rounds if r[key]),None)
    def total(key):
        return sum(r[key] for r in rounds)
    by_source = []
    for name,(key,count) in SOURCES.items():
        buy, passed = total('m_buy_'+key),total('m_pass_'+key)
        require(0<=passed<=buy<=20*count,'source_counts')
        by_source.append(dict(**out,source=name,generated=20*count,selected=buy,passed=passed,
                              select_rate=fraction(buy,20*count),pass_given_selection=fraction(passed,buy)))
    require(sum(r['selected'] for r in by_source)==1480 and
            sum(r['passed'] for r in by_source)==total('new_m_pass'), 'source_balance')
    out.update(first_m_pass_round=first('new_m_pass'), first_competition_round=first('strict'),
               first_e_hit_round=first('e_hit'), rounds_with_arrivals=sum(r['new_m_pass']>0 for r in rounds),
               competitive_e=sum(r['e_buy'] for r in rounds if r['strict']),
               peak_backlog=max(r['wait_end'] for r in rounds),
               peak_unused=max(r['credit_end'] for r in rounds))
    for g in 'ME':
        x = report['diagnostics'][g]
        n, bad = x['predicted_pass_verified'],x['false_pass']
        require(0<=bad<=n<=report['logical'][g]-20 and 0<=x['constant_fits']<=10,
                'verified_only')
        out.update({g+'_predicted_pass_verified':n, g+'_false_pass':bad,
                    g+'_false_given_verified':fraction(bad,n), g+'_constant_fits':x['constant_fits']})
    values = {cost:report['common_C'][str(cost)] for cost in COSTS}
    for c,cp in zip((60,150,300,450,600),report['checkpoints'],strict=True):
        require(cp['C']==c and values.setdefault(c,cp['HV'])==cp['HV'],'overlap')
    previous = 0.
    for cost,value in sorted(values.items()):
        require(previous<=value<=report['raw_hv'] and
                (cost<report['C'] or value==report['raw_hv']), 'common_cost_HV')
        out['hv_at_C'+str(cost)] = value
        previous = value
    return out,by_source


def main():
    cfg,protocol = inputs()
    _,runs,_ = certified_panel(cfg,pilot_matrix(protocol),protocol,deep=False)
    rows,sources = [],[]
    for report,trace in runs:
        row,items = summarize(report,trace)
        rows.append(row)
        sources.extend(items)
    require(len(rows)==32 and len(sources)==96, 'missing_diagnostics')
    out = PANEL.parent/'pilot-v1.1-summary'
    out.mkdir(exist_ok=True)
    save(out/'diagnostics.csv',table(rows))
    save(out/'sources.csv',table(sources))
    print('runs',len(rows),'source rows',len(sources))


if __name__=='__main__':
    main()
