"""Read an audited design block and export aggregate scores, no raw model content."""
import json
from statistics import fmean

from design import proposal_space as space, rehearsal as design
from scripts.engine_audit import require
from scripts.graded_cell import load
from scripts.graded_report import save, summary_rounds, table
from scripts.rehearsal_panel import Block, CFG, HOME, STARTS, pilot
from src.m1 import fingerprint


def tables(block):
    rules, cells, proposals, costs = [], [], [], []
    for a in design.ARMS:
        for role in design.ROLES:
            for h, rows in block.panels[a][role].items():
                require(len(rows)==4, 'incomplete_panel')
                scores = []
                for r, tr in rows:
                    t = r['task']
                    curve = summary_rounds(t, tr)
                    scores.append(design.utility(r))
                    cells.append(dict(task_id=t['task_id'], role=role, arm=a, rule_sha256=h,
                                      problem=t['problem'], seed=t['seed'], F=r['logical']['F'],
                                      M=r['logical']['M'], E=r['logical']['E'], C=r['C'],
                                      fits=r['fits'], m_pass=sum(i['new_m_pass'] for i in curve),
                                      strict=sum(i['strict'] for i in curve),
                                      e_hit=sum(i['e_hit'] for i in curve), initial_hv=r['initial_hv'],
                                      feasible=r['independent']['feasible_count'],
                                      first_feasible_C=r['first_feasible_C'], raw_hv=r['raw_hv'],
                                      U=scores[-1], training_s=r['training_s'],
                                      **{'hv_at_C%d'%cp['C']:cp['HV'] for cp in r['checkpoints']},
                                      elapsed_s=next(x['elapsed_s'] for x in block.receipts
                                                     if x['task_id']==t['task_id']),
                                      max_hv_error=r['independent']['max_hv_abs_error']))
                rules.append(dict(arm=a, role=role, rule_sha256=h, n=4, mean_U=fmean(scores),
                                  branches=sum(space.branches(t) for t in block.rules[a][h].values()),
                                  public_start=h in STARTS))
        dev = {r['rule_sha256']:r['mean_U'] for r in rules
               if r['arm']==a and r['role']=='development'}
        for prop in block.slots[a]:
            i, q = prop['slot'], prop['probe']
            proposals.append(dict(arm=a, generation=(i+1)//2, slot=i,
                                  parent_sha256=prop['parent'], status=prop['status'],
                                  child_sha256=prop['child'], regions=block.region_counts[a,i],
                                  dev_delta_U=(dev[prop['child']]-dev[prop['parent']]
                                               if prop['status']=='accepted' else None),
                                  changed=q is not None, first_witness_stage=q['stage'] if q else None,
                                  first_witness_t=q['t'] if q else None))
    for c in block.calls:
        costs.append(dict(slot=c['slot'], **c['usage']))
    require(len(cells)==len(block.receipts) and len(costs)==6 and len(proposals)==12,
            'denominators')
    paired = []
    test = {(r['problem'],r['seed'],r['arm']):r for r in cells if r['role']=='mock_test'}
    for p,s in design.grid(block.protocol, 'mock_test'):
        g,m = test[p,s,'gpt'],test[p,s,'mutation']
        paired.append(dict(problem=p, seed=s, gpt_U=g['U'], mutation_U=m['U'],
                           delta_U=g['U']-m['U'], gpt_C=g['C'], mutation_C=m['C']))
    return dict(cells=cells, rules=rules, proposals=proposals, usage=costs, paired=paired)


def main():
    block = Block(load(CFG), load(pilot.PROTOCOL))
    outcome = block.run()
    data = tables(block)
    out = HOME.parent/'rehearsal-v1.1-summary'
    out.mkdir(exist_ok=True)
    for name, rows in data.items():
        save(out/(name+'.csv'), table(rows))
    test = {r['arm']:r['mean_U'] for r in data['rules'] if r['role']=='mock_test'}
    public = dict(decision=outcome, mock_test_mean_U=test,
                  mock_difference=test['gpt']-test['mutation'],
                  formal_blocks=0, model=block.cfg['model'],
                  tokens={k:sum(r[k] for r in data['usage'])
                          for k in ('input_tokens','cached_tokens','output_tokens')},
                  tables={k:dict(count=len(rows),sha256=fingerprint(rows)) for k,rows in data.items()},
                  prompt_sha256=block.release['prompt_sha256'],
                  schema_sha256=block.release['schema_sha256'],
                  pilot_sha256=block.release['pilot_sha256'],
                  scoring=block.cfg['score'], solves_reused=0, automatic_retries=0,
                  public_winners=sum(h in STARTS for h in outcome['winners'].values()))
    save(out/'summary.json',json.dumps(public, indent=2)+'\n')
    print(json.dumps(public))


if __name__=='__main__':
    main()
