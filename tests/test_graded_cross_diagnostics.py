"""Public FX fixture checks. The original policy and private task store are not needed."""
from unittest import TestCase

from scripts.graded_cross_diagnostics import PROBLEMS, SEEDS, components, describe, omission


class DiagnosticTests(TestCase):
    def test_zero_hv_is_not_a_missing_feasibility_event(self):
        def cell(first,hv):
            return dict(first_feasible_C=first,hv_at_C60=hv)
        absent=cell(None,0)
        late=cell(61,0)
        seen=cell(60,0)
        a=cell(24,1.)
        b=cell(60,2.)
        d=components([(a,seen),(a,late),(absent,b),(late,absent)],60)
        self.assertEqual(d['counts'],dict(both=1,GG_only=1,SS_only=1,neither=1))
        self.assertEqual(d['terms'],dict(both=.0625,GG_only=.0625,SS_only=-.125,neither=0.))
        self.assertEqual(d['delta'],0.)
        with self.assertRaisesRegex(ValueError,'attainment'):
            components([(cell(61,1),a)],60)
        with self.assertRaisesRegex(ValueError,'empty_or_unknown_cost'):
            components([],60)

    def test_remove_seed_across_both_problems(self):
        d={(p,s):float(s==SEEDS[0]) for p in PROBLEMS for s in SEEDS}
        single,seed=omission(d)
        self.assertEqual(single[0]['delta_without'],1/16)
        self.assertEqual(seed[0]['delta_without'],0)
        self.assertAlmostEqual(seed[1]['delta_without'],1/7)
        d.pop((PROBLEMS[0],SEEDS[-1]))
        with self.assertRaisesRegex(ValueError,'unbalanced_panel'):
            omission(d)

    def test_all_public_cost_levels_recomputed(self):
        d=describe()
        self.assertEqual(len(d['breakdown']),15)
        self.assertEqual(len(d['leave_one_seed_out']),8)
        for x in d['breakdown']:
            self.assertEqual(sum(x['counts'].values()),x['n'])
            self.assertEqual(x['terms']['neither'],0.)
            self.assertGreaterEqual(x['terms']['GG_only'],0.)
            self.assertLessEqual(x['terms']['SS_only'],0.)
