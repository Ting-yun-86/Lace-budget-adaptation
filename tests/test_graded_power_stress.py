"""Deterministic checks of the paired-block planning stress test."""
from fractions import Fraction as Q
from itertools import product
from math import prod
from unittest import TestCase

from scripts.graded_power_stress import (GRID, cutoff, exact, laws, mass_units, verify)


class PowerStressTests(TestCase):
    def test_full_grid_preserves_the_mean_and_counts_zero_variance(self):
        study=verify()
        self.assertFalse(study['formal_blocks_fixed'] or study['dispatch_enabled']
                         or study['measured_scores_used'])
        self.assertEqual(len(study['rows']),14)
        for row in study['rows']:
            self.assertEqual([x['blocks'] for x in row['results']],list(GRID))
            if row['label']=='effect':
                self.assertEqual((row['mean'],row['variance']),('1','4'))
            else:
                self.assertEqual(row['mean'],'0')
            for r in row['results']:
                self.assertLessEqual(r['all_zero'],r['unresolved'])
                self.assertAlmostEqual(r['reject'],r['positive']+r['negative'],places=10)
                self.assertAlmostEqual(r['reject']+r['nonreject']+r['unresolved'],1.,places=10)

    def test_known_quantile_and_direct_ordered_enumeration(self):
        lo,hi,s=cutoff(8)
        self.assertAlmostEqual((lo/s)**.5,2.3646242515927844,places=10)
        self.assertEqual(hi-lo,1)
        # For n=5, compare every sequence, using a separately tabulated t critical value.
        p=[Q(1,4),Q(1,4),Q(1,2)]
        x=[Q(-1),Q(0),Q(1)]
        total=constant=Q(0)
        for sample in product(range(3),repeat=5):
            prob=prod(p[i] for i in sample)
            avg=sum(x[i] for i in sample)/5
            se2=sum((x[i]-avg)**2 for i in sample)/20
            if not se2:
                constant+=prob
            elif avg**2 > 2.7764451051977987**2*float(se2):
                total+=prob
        q=exact(5,x,p)
        self.assertEqual((q['reject'],q['unresolved']),(total,constant))

    def test_mirror_laws_exchange_tails_and_keep_all_zero_draws(self):
        for label,_,x,p in laws():
            if label!='skew_null':
                continue
            a=exact(32,x,p)
            b=exact(32,tuple(-v for v in reversed(x)),p[::-1])
            self.assertEqual((a['positive'],a['negative']),(b['negative'],b['positive']))
            self.assertEqual(a['all_zero'],p[1]**32)
        q=exact(8,[Q(-1),Q(0),Q(1)],[Q(0),Q(1),Q(0)])
        self.assertEqual((q['unresolved'],q['reject']),(1,0))

    def test_rejects_invalid_inputs_without_imputation(self):
        for probs in ([Q(-1),Q(0),Q(2)],[Q(1),Q(1),Q(0)],[0,.5,.5]):
            with self.assertRaises(ValueError):
                mass_units(probs)
        for n in (1,True,0,1.5):
            with self.assertRaises(ValueError):
                exact(n,[Q(-1),Q(0),Q(1)],[Q(1,2),Q(0),Q(1,2)])
