"""Boundary, coverage and direction checks, with no measured outcomes."""
from fractions import Fraction as Q
from math import isclose, prod
from unittest import TestCase

from scripts.graded_bounded_mean import (GOAL, GAPS, SCALE, TAIL, exact_interval,
                                         interval, minimum_blocks, verify)


class BoundedMeanTests(TestCase):
    def test_endpoints_symmetry_and_empirical_support(self):
        self.assertEqual(interval([1]*10)[1],1.)
        self.assertEqual(interval([-1]*10)[0],-1.)
        for xs in ([0]*16,[.4,-.1,.125],[1,-1,1],[.9]*12):
            lo,hi=interval(xs)
            left,right=interval([-v for v in xs])
            self.assertAlmostEqual(lo,-right)
            self.assertAlmostEqual(hi,-left)
            self.assertLessEqual(lo,sum(xs)/len(xs))
            self.assertGreaterEqual(hi,sum(xs)/len(xs))
            self.assertEqual(lo>0,prod(1+x for x in xs)>40)
            self.assertEqual(hi<0,prod(1-x for x in xs)>40)
        for bad in ([],[True],[1.001],[-2],[float('nan')],[float('inf')],[None]):
            with self.assertRaises(ValueError):
                interval(bad)

    def test_mass_at_extremes_and_exact_cutoff_is_not_a_rejection(self):
        support=(Q(-1),Q(0),Q(1))
        symmetric=(Q(1,2),Q(0),Q(1,2))
        self.assertEqual(exact_interval(6,support,symmetric),(Q(1,64),Q(1,64)))
        self.assertEqual(exact_interval(5,support,symmetric),(0,0))
        self.assertEqual(exact_interval(8,support,(Q(0),Q(1),Q(0))),(0,0))
        # One instance of -3/8 and six of +1 give product 40, exactly the endpoint.
        law=(Q(1,2),Q(0),Q(1,2))
        self.assertEqual(exact_interval(7,(Q(-3,8),Q(0),Q(1)),law)[0],Q(1,128))

    def test_necessary_size_by_mixture_argument(self):
        for delta in GAPS:
            for alpha in (TAIL,2*TAIL):
                n=minimum_blocks(delta,alpha)
                self.assertLess(alpha*(1+delta)**(n-1),GOAL)
                self.assertGreaterEqual(alpha*(1+delta)**n,GOAL)
        self.assertGreater(minimum_blocks(SCALE,2*TAIL),71)

    def test_synthetic_table_is_reproducible_and_not_a_release(self):
        r=verify()
        self.assertFalse(r['dispatch_enabled'] or r['formal_blocks_fixed'])
        self.assertEqual(len(r['rows']),14)
        for case in r['rows']:
            for q in case['results']:
                self.assertTrue(isclose(q['reject'],q['positive']+q['negative'],abs_tol=2e-14))
                if case['label']!='effect':
                    self.assertLessEqual(q['reject'],.05)
