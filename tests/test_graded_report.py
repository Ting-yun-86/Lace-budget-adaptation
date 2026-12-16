import csv
from io import StringIO
import unittest

from scripts.graded_report import (ARMS, contrast, same_until_switch, summary_rounds, table)


def synthetic(group):
    rows=[]
    for i in range(1,21):
        ids=list(range(21+179*(i-1),95+179*(i-1)))
        new=ids[:15] if i==1 else ids[:14]
        taken=new[:14]
        rows.append(dict(t=i,active=dict(M='k1',E='k2'),m_ids=ids,m_pass=new,e_ids=taken,
                         shadow_e=new[1:] if i==1 else taken,wait_before=int(i>1),
                         balance=dict(k=14),ticks=120+144*i,hits=0,generation=dict(fallback=0),
                         rho=[0,1],raw_hv=0.,archive_size=0,feasible=0))
    task=dict(problem='fixture',seed=12,task_id='SYN',group=group)
    return task,dict(initial_hv=0.,rounds=rows)


class PilotReportTests(unittest.TestCase):
    def test_strict_rounds_and_counting(self):
        task,trace=synthetic('G00')
        rows=summary_rounds(task,trace)
        self.assertEqual(sum(r['strict'] for r in rows),20)
        self.assertEqual(sum(r['shadow_count'] for r in rows),1)
        self.assertEqual(rows[0]['shadow_rate'],1/14)
        self.assertEqual(rows[-1]['credit_end'],0)
        self.assertEqual(rows[-1]['wait_end'],1)
        self.assertEqual(rows[0]['m_buy_global'],45)
        self.assertEqual(rows[0]['m_buy_boundary'],29)
        self.assertEqual(rows[0]['m_buy_refine'],0)
        other=summary_rounds(task|dict(group='G11'),trace)
        self.assertTrue(all(r['shadow_rate'] is None for r in other))
        csvdata=table(other)
        self.assertEqual(len(list(csv.DictReader(StringIO(csvdata)))),20)
        self.assertNotIn('m_ids',csvdata)
        self.assertNotIn('e_ids',csvdata)
        self.assertNotIn('shadow_e',csvdata)
        self.assertNotIn('None',csvdata)

    def test_first_split_requires_identical_history(self):
        a=synthetic('G00')[1]
        b=synthetic('G01')[1]
        with self.assertRaisesRegex(ValueError,'paired_decision'):
            same_until_switch(a,b)
        b['rounds'][0]['e_ids']=a['rounds'][0]['shadow_e']
        self.assertEqual(same_until_switch(a,b),1)
        a['rounds'][0]['e_ids']=b['rounds'][0]['e_ids']
        self.assertIsNone(same_until_switch(a,b))
        b['rounds'][1]['hits']=1
        with self.assertRaisesRegex(ValueError,'paired_evidence'):
            same_until_switch(a,b)

    def test_no_optimistic_filter_and_correct_effect_direction(self):
        cells={g:dict(raw_hv=v,C=600,m_pass=45,e_hit=1) for g,v in zip(ARMS,[1,.5,0,2])}
        d=contrast(cells)
        self.assertEqual((d['raw_hv_M'],d['raw_hv_E'],d['raw_hv_interaction'],d['raw_hv_joint']),
                         (-.5,-1,2.5,1))
        self.assertEqual(d['C_interaction'],0)
        del cells['G01']
        with self.assertRaisesRegex(ValueError,'incomplete_pair'):
            contrast(cells)

    def test_supply_equation_fails_closed(self):
        for k,v in [('balance',dict(k=13)),('e_ids',[]),('ticks',120),('shadow_e',[]),
                    ('m_ids',list(range(21,94)))]:
            a,b=synthetic('G00')
            b['rounds'][0][k]=v
            with self.assertRaises(ValueError):
                summary_rounds(a,b)
