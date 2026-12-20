from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
import json

from design.proposal_space import SEEDS as STARTS
from scripts import graded_equal_cost as study
from scripts import graded_equal_cost_panel as panel


def empty():
    cells=[]
    for job in study.tasks():
        row=dict(zip(study.FIELDS[:5],job,strict=True))
        row.update(F=3600,M=1500,E=20,C=320.,fits=20,m_pass=0,strict=0,e_hit=0,
                   initial_feasible=0,initial_hv=0.,feasible=0,first_feasible_C=None,
                   U=0.,raw_hv=0.,elapsed_s=9.,training_s=2.,max_hv_error=0.)
        for c in study.TARGETS:
            m=5*c-100
            t=next(i for i in range(1,21) if 20+sum(study.SIZES[:i])>=m)
            for k,v in zip(study.SCOPE,(20+179*t,m,20,0,0.),strict=True):
                row[f'{k}_C{c}']=v
        cells.append(row)
    edges=[dict(problem=p,seed=s,arm=a,first_t=None,replaced=None)
           for p,s in study.grid() for a in study.ARMS]
    return cells,edges


class EqualCostStudyTests(TestCase):
    def test_predeclared_endpoints_and_flags(self):
        cfg=study.config()
        for mutation in (dict(primary_cost=300),dict(pressure=[1,0]),
                         dict(secondary=[]),dict(formal_test_released=True),
                         dict(generation_requests=1),dict(seeds=list(range(4401,4413)))):
            with self.subTest(mutation=mutation),patch.object(study,'CFG') as fake:
                fake.read_bytes.return_value=json.dumps(cfg|mutation).encode()
                with self.assertRaisesRegex(ValueError,'frozen_scope'):
                    study.config()

    def test_paired_mechanism_partition_includes_zeros(self):
        groups=study.split_effect([dict(success_on=a,success_off=b,delta=d)
                     for a,b,d in [(1,0,.5),(0,1,-.25),(1,1,-.125),(0,0,0.),(1,0,0.)]])
        self.assertEqual([r['n'] for r in groups.values()],[2,1,1,1])
        self.assertAlmostEqual(groups['on_only']['contribution'],.1)
        self.assertAlmostEqual(groups['both']['contribution'],-.025)
        self.assertAlmostEqual(sum(x['contribution'] for x in groups.values()),.025)

    def test_first_difference_requires_an_active_switch(self):
        tr=dict(initial_hv=0.,rounds=[dict(t=t,m_ids=[t],e_ids=[],m_pass=[],balance={},
                  wait_before=0,generation={},m_leaf=[],e_leaf=[],rho=[0,1],hits=0,
                  feasible=0,raw_hv=0.,archive_size=0,ticks=120+t) for t in range(1,21)])
        on=deepcopy(tr)
        self.assertEqual(panel.divergence(on,tr),(None,None))
        on['rounds'][3]['m_ids']=[400]
        with self.assertRaisesRegex(ValueError,'inactive_switch'):
            panel.divergence(on,tr)
        on['rounds'][3]['rho']=[1,2]
        self.assertEqual(panel.divergence(on,tr),(4,1))
        on['rounds'][2]['hits']=1
        with self.assertRaisesRegex(ValueError,'same_outcome'):
            panel.divergence(on,tr)

    def test_rejects_hv_gain_without_new_feasible_points(self):
        rows,edges=empty()
        for row in rows[:4]:
            row.update(feasible=1,first_feasible_C=24.,initial_feasible=1,initial_hv=.5,
                       raw_hv=.5,U=.125,feasible_C150=1,feasible_C300=1,feasible_C320=1,
                       U_C150=.125,U_C300=.125,U_C320=.125)
        study.validate(rows,edges)
        rows[0].update(U_C320=.25,U=.25,raw_hv=1.)
        with self.assertRaisesRegex(ValueError,'exact_spend'):
            study.validate(rows,edges)

    def test_registered_grid_and_controller_identity(self):
        cfg=study.config()
        self.assertEqual(cfg['primary_cost'],320)
        jobs=panel.schedule(dict(zip(study.ARMS,STARTS,strict=True)))
        self.assertEqual(len(jobs),len({t['task_id'] for t,_ in jobs}))
        self.assertEqual(len(jobs),96)
        for i in range(0,96,4):
            batch=jobs[i:i+4]
            self.assertEqual(len({t['seed'] for t,_ in batch}),1)
            self.assertEqual(len({t['problem'] for t,_ in batch}),1)
            self.assertEqual(len({t['controller'] for t,_ in batch}),4)
            self.assertTrue(all(t['pressure']==p.pressure for t,p in batch))

    def test_admits_all_empty_and_never_reassigns_zeros(self):
        rows,edges=empty()
        pairs,report=study.analysis(rows,edges)
        self.assertEqual((len(pairs),report['exact_measurements']),(192,288))
        for term in report['primary'].values():
            self.assertEqual((term['neither'],term['delta']),(24,0))
        for r in report['contrasts']:
            self.assertEqual(r['n'],r['tied'])
            self.assertEqual(r['success_on']+r['success_off'],0)
        with self.assertRaisesRegex(ValueError,'panel_size'):
            study.analysis(rows[:-1],edges)

    def test_exact_tick_and_first_feasibility(self):
        rows,edges=empty()
        for change in [dict(M_C320=1499),dict(F_C150=199),dict(U_C150=.1),
                       dict(feasible_C300=1),dict(E_C300=19)]:
            bad=deepcopy(rows)
            bad[0].update(change)
            with self.assertRaisesRegex(ValueError,'exact_spend'):
                study.validate(bad,edges)
        bad=deepcopy(rows)
        bad[0]['pressure']=1
        with self.assertRaisesRegex(ValueError,'cell_order'):
            study.validate(bad,edges)
        edges[0].update(first_t=3,replaced=71)
        with self.assertRaisesRegex(ValueError,'edge'):
            study.validate(rows,edges)

    def test_pair_sign_and_no_post_boundary_credit(self):
        rows,edges=empty()
        off=rows[1]
        off.update(E=21,C=321.,m_pass=1,e_hit=1,feasible=1,first_feasible_C=321.,
                   U=.25,raw_hv=1.)
        edges[0].update(first_t=1,replaced=3)
        _,a=study.analysis(rows,edges)
        self.assertEqual(a['primary']['SS']['delta'],0.)
        last=next(x for x in a['contrasts'] if x['arm']=='SS' and x['problem']=='overall' and x['C']==600)
        self.assertAlmostEqual(last['delta'],-.25/24)
        self.assertEqual((last['lower'],last['success_off']),(1,1))
        edges[0].update(first_t=None,replaced=None)
        with self.assertRaisesRegex(ValueError,'same_actions'):
            study.analysis(rows,edges)
