from fractions import Fraction as F
from unittest import TestCase

from design.decision_core import Row,select
from scripts.graded_cross_mechanisms import PUBLIC, compare, static_coverage, verify_counts


class MechanismTests(TestCase):
    def test_overlap_discount_and_fixed_ties(self):
        rows=[Row(1,0,0,0,0,3),Row(2,0,0,0,0,3),Row(3,0,0,0,0,4)]
        w=(0,1,0,0,7,0)
        self.assertEqual(static_coverage(rows,2,w,F(0)),[1,2])
        self.assertEqual(select(rows,2,w),[1,3])
        for order in (rows,rows[::-1]):
            self.assertEqual(compare('E',order,2,w,F(0),[1,3],select),{'E_overlap':1})
            self.assertEqual(compare('E',order,3,w,F(0),[1,2,3],select),{})

    def test_pressure_and_replacement_opposite_regimes(self):
        a=Row(1,0,F(1,3),0,0,0)
        b=Row(2,1,0,0,0,0)
        j=Row(2,1,0,0,0,0,1)
        w=(0,4,0,0,0,4)
        for rho,y,mp,mj in [(F(1,2),b,1,0),(F(0),j,0,1)]:
            actual=select([a,y],1,w,rho)
            self.assertEqual(actual,[2])
            self.assertEqual(compare('M',[a,y],1,w,rho,actual,select),
                             dict(M_pressure=mp,M_replacement=mj,M_overlap=0))
        with self.assertRaisesRegex(ValueError,'incompatible_pressure'):
            compare('M',[a,j],1,w,F(1,2),[2],select)

    def test_public_eligibility_and_rounds(self):
        totals=verify_counts(PUBLIC)
        self.assertEqual(len(totals),4)
        self.assertEqual(sum(r['eligible'] for r in totals[:2]),64*20)
        self.assertEqual(totals[2]['slots'],64*1480)
        self.assertTrue(all(x['affected']<=64 for x in totals))
