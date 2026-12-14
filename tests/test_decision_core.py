"""Synthetic checks only. Run with python -B -m unittest discover -s tests from the repository root."""
import random
import unittest
from fractions import Fraction as F
from itertools import combinations
from design.decision_core import (FIELDS, Row, competition, grids, pressure, ranks,
                           select, service, weights)


class TheoryChecks(unittest.TestCase):
    def test_all_reachable_balances(self):
        # All cumulative M counts are reachable: each of the t blocks allows 0..74.
        max_q = max_n = 0
        for t in range(1, 21):
            for prev in range(74*(t-1)+1):
                paid = min(prev, 14*(t-1))
                for a in range(75):
                    r = service(t, paid, prev-paid, a)
                    total = prev+a
                    if (r['waiting']*r['credit'] or paid+r['k'] != min(total,14*t)
                        or r['choice'] != (total > 14*t)
                        or r['waiting'] - r['credit'] != total - 14*t):
                        self.fail((t, prev, a, r))
                    max_q = max(max_q, r['k'])
                    max_n = max(max_n, r['n'])
        self.assertEqual((max_q, max_n), (74, 1214))

    def test_bunching_and_ties(self):
        self.assertEqual(service(1,0,0,0)['k'], 0)
        self.assertFalse(service(1,0,0,14)['choice'])
        self.assertTrue(service(1,0,0,15)['choice'])
        self.assertEqual(service(6,0,0,74)['credit'],10)
        self.assertRaises(ValueError, service, 2,0,1,12)

    def test_pressure(self):
        self.assertEqual(pressure(14,14,0,74),0)
        self.assertEqual(pressure(14,0,0,74),F(1,2))
        self.assertLess(pressure(14,0,48,74),pressure(14,0,14,74))

    def test_ranks_and_grid(self):
        self.assertEqual(ranks([0,1,1,2]), [0,F(1,2),F(1,2),1])
        self.assertEqual(ranks([0]), [F(1,2)])
        self.assertRaises(ValueError, ranks, [float('nan')])
        masks = grids({0:(1,1),1:(2,2),2:(0,0)},[0])
        self.assertEqual([masks[i].bit_count() for i in (0,1,2)], [0,0,192])
        self.assertEqual(grids({0:(0,0)},[])[0].bit_count(),64)
        for i in range(33):
            # Verify the cell-center convention at and between exact bin boundaries.
            cloud = {j:(j, 32-j) for j in range(33)}
            expected = sum(i <= 2*a+1 and 32-i <= 2*b+1 for a in range(16) for b in range(16))
            self.assertEqual(grids(cloud,[])[i].bit_count(),expected)

    def test_competition(self):
        r = competition([1,2],[3],1,{1:-1,2:1,3:0},{1:3,2:2,3:2})
        self.assertEqual(r,{1:F(1,2),2:0})
        self.assertEqual(competition([1,2],[3],2,{},{}),{1:0,2:0})

    def test_tree(self):
        low, high = [0,5,1,2,0,0], [0,3,0,1,4,0]
        tree = dict(field="feasible",quarter=2,lo=low,hi=high)
        state = dict.fromkeys(FIELDS, 0)
        self.assertEqual(weights(tree,'E',state),tuple(low))
        state['feasible'] = 1
        self.assertEqual(weights(tree,'E',state),tuple(high))
        bad = dict(tree,lo=[1,3,0,0,4,0])
        self.assertRaises(ValueError,weights,bad,'E',state)
        self.assertRaises(ValueError,weights,dict(tree,raw=7),'M',state)
        self.assertRaises(ValueError,weights,dict(tree,lo=dict(tree,hi=tree)),'M',state)
        self.assertRaises(ValueError,weights,[True,3,0,0,4,0],'M',state)

    def test_effects_and_canonical_order(self):
        rs = [Row(1,0,1,0,0,3),Row(2,0,F(9,10),0,0,3),Row(3,1,F(1,2),0,0,12)]
        self.assertEqual(select(rs,2,[0,8,0,0,0,0]),[1,2])
        self.assertEqual(select(rs,2,[0,4,0,0,4,0]),[1,3])
        self.assertEqual(select(rs,1,[0,8,0,0,0,0],F(1,2)),[3])
        self.assertEqual(select(rs[::-1],3,[0,8,0,0,0,0]),[1,2,3])
        self.assertEqual(select(rs,0,[0,8,0,0,0,0]),[])
        self.assertRaises(ValueError,select,rs+rs,2,[0,8,0,0,0,0])

    def test_small_set_greedy_bound(self):
        rng = random.Random(1253)
        for _ in range(120):
            items = [Row(i,*(F(rng.randrange(11),10) for _ in range(4)),
                         rng.randrange(256),F(rng.randrange(11),10)) for i in range(7)]
            k = rng.randint(1,5)
            w = [0]*6
            w[rng.randrange(4)] = 1
            for _ in range(7):
                w[rng.randrange(6)] += 1
            rho = F(rng.randrange(6),10)
            peak = max([1]+[r.mask.bit_count() for r in items])
            def score(keys):
                mask = 0
                total = F(0)
                for i in keys:
                    r = items[i]
                    mask |= r.mask
                    total += rho*r.pm + (1-rho)/8*(w[0]*r.pm + w[1]*r.pe +
                              w[2]*r.boundary + w[3]*r.distance + w[5]*r.excess)
                return total + (1-rho)*w[4]*mask.bit_count()/(8*peak)
            best = max(score(c) for c in combinations(range(7),k))
            chosen = select(items,k,w,rho)
            self.assertEqual(chosen,select(items[::-1],k,w,rho))
            self.assertGreaterEqual(score(chosen), (1-(1-F(1,k))**k)*best)


if __name__ == '__main__':
    unittest.main()
