import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from design.pilot_gate import evaluate_pilot
from scripts.graded_diagnostics import summarize
from scripts.graded_public import check_panel, read_table
from scripts.graded_report import summary_rounds, table
from test_pilot_gate import config, panel


def fixtures():
    cells, rows = [], []
    for i, c in enumerate(panel()):
        task = {k:c[k] for k in ('problem','seed','group')} | dict(task_id=str(i))
        trace = dict(rounds=[])
        prior = spent = 0
        gain = c['rounds'][-1]['raw_hv']-c['initial_hv']
        for r in c['rounds']:
            t = r['t']
            first = 21+179*(t-1)
            n = len(r['e_selected'])
            spent += n
            trace['rounds'].append(dict(r, m_ids=list(range(first,first+74)),
                wait_before=prior, e_ids=r['e_selected'], balance=dict(k=n),
                ticks=120+74*t+5*spent, hits=int(t==1 and gain>0),feasible=1+int(gain>0),
                generation=dict(fallback=0), rho=[0,1], archive_size=1))
            prior += len(r['m_pass'])-n
        data = summary_rounds(task,trace)
        rows.extend(data)
        yes = task['group']=='G00'
        cells.append(dict(**task, verified=True,status='completed',F=3600,M=1500,E=spent+20,
            fits=20,max_hv_error=0,initial_hv=c['initial_hv'],raw_hv=data[-1]['raw_hv'],
            gain=gain,C=data[-1]['C'],m_pass=spent+prior,waiting=prior,unused=280-spent,
            strict_rounds=sum(r['strict'] for r in data),
            shadow_rounds=sum(bool(r['shadow_count']) for r in data) if yes else None,
            strict_swapped=sum(r['shadow_count'] or 0 for r in data) if yes else None,
            e_hit=int(gain>0),initial_feasible=1,feasible=1+int(gain>0)))
    return cells, rows, task, trace


class PublicAuditTests(unittest.TestCase):
    def test_matches_private_gate_and_protects_zero_denominators(self):
        c, rows, _, _ = fixtures()
        verdict = check_panel(c,rows,config()['PIL'])
        self.assertEqual(verdict,evaluate_pilot(panel(),config()))
        empty = next(r for r in rows if r['e_buy']==0)
        empty['shadow_count'] = 0
        with self.assertRaises(ValueError):
            check_panel(c,rows,config()['PIL'])

    def test_queue_cost_identity_and_switch_violations(self):
        c, rows, _, _ = fixtures()
        for change in (dict(t=2),dict(C=3000),dict(pool=0),dict(e_buy=1),
                       dict(shadow_count=20),dict(strict=0),dict(problem='other')):
            with self.assertRaises(ValueError):
                check_panel(c,[rows[0]|change]+rows[1:],config()['PIL'])

    def test_typed_csv_and_source_accounting(self):
        _, rows, task, trace = fixtures()
        with TemporaryDirectory() as tmp:
            f = Path(tmp)/'table.csv'
            original = [dict(row,task_id='PIL-01') for row in rows[:2]]
            f.write_text(table(original),encoding='utf-8')
            self.assertEqual(read_table(f),original)
        zeros = dict(predicted_pass_verified=0,false_pass=0,constant_fits=10)
        report = dict(task=task,logical=dict(M=1500,E=20),C=320,raw_hv=.2,
                      diagnostics=dict(M=zeros,E=zeros),
                      common_C=dict.fromkeys(['30','75','150','225','300'],.2),
                      checkpoints=[dict(C=c,HV=.2) for c in (60,150,300,450,600)])
        row, by = summarize(report,trace)
        self.assertIsNone(row['E_false_given_verified'])
        self.assertEqual(row['hv_at_C600'],row['hv_at_C300'])
        self.assertEqual(sum(i['selected'] for i in by),1480)
        self.assertEqual(sum(i['generated'] for i in by),3580)
