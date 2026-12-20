from fractions import Fraction as F
import random
from unittest import TestCase

from design import graded_controller as ctl, proposal_space as space
from design.graded_knockout import Ablation, MODES, fixed_grid
from design.decision_core import Row
from scripts.graded_cross_mechanisms import static_coverage
from test_graded_controller import Simulation, PLAN_DATA


class AblationControllerTests(TestCase):
    def test_independent_fixed_coverage_and_ties(self):
        rng=random.Random(7)
        for n in range(1,21):
            rows=[Row(i,*(F(rng.randrange(4),3) for _ in range(4)),rng.randrange(16),
                      F(rng.randrange(4),3)) for i in range(n)]
            for w in ((0,1,0,0,7,0),(1,1,1,1,2,2)):
                for k in (0,1,n//2,n):
                    for rho in (F(1,2),F(0)):
                        self.assertEqual(fixed_grid(rows[::-1],k,w,rho),static_coverage(rows,k,w,rho))

    def test_development_only_identity(self):
        f=space.encode(space.SEEDS[0])
        base=ctl.GradedController(PLAN_DATA,4401,'frozen',role='development',frozen=f)
        with self.assertRaisesRegex(ValueError,'ablation_scope'):
            Ablation(PLAN_DATA,4401,f,'P0',role='mock_test')
        with self.assertRaisesRegex(ValueError,'ablation_scope'):
            Ablation(PLAN_DATA,4401,f,'unknown')
        policies=[Ablation(PLAN_DATA,4401,f,m) for m in MODES]
        self.assertEqual(len({x.source for x in [base,*policies]}),4)
        self.assertEqual([x.pressure for x in [base,*policies]],[True,False,True,True])
        self.assertTrue(all(p.rule==base.rule for p in policies))

    def test_twenty_rounds_with_gap_and_queue(self):
        f=space.encode(space.SEEDS[1])
        for mode in MODES:
            with self.subTest(mode=mode):
                p=Ablation(PLAN_DATA,4402,f,mode,role='synthetic')
                sim=Simulation(p)
                trace=sim.run()['rounds']
                self.assertEqual(len(trace),20)
                self.assertEqual(sum(len(row['e_ids']) for row in trace),280)
                self.assertEqual(sum(len(row['m_ids']) for row in trace),1480)
                self.assertEqual(any(row['rho'][0] for row in trace),mode!='P0')
                self.assertTrue(any(row['balance']['choice'] for row in trace))
                self.assertTrue(any(row['balance']['k']==0 for row in trace))
                self.assertTrue(all(len(set(r['e_ids']))==len(r['e_ids']) for r in trace))
