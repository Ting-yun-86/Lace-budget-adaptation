import unittest
from unittest.mock import patch
from design import graded_sampling as g
from src.m1 import fingerprint


class SamplingTests(unittest.TestCase):
    def setUp(self):
        self.points = dict(enumerate(g.initial_points(3101), 1))
        self.m = {i: (i-8)/40 for i in self.points}
        self.e = {i: (i-5)/40 for i in self.points}

    def test_strata_and_replay(self):
        for seed in [101,202,3101,3102,3103,3104]:
            x = g.initial_points(seed)
            for values in zip(*x):
                self.assertEqual(sorted(int(20*y) for y in values), list(range(20)))
            self.assertEqual(x, g.initial_points(seed))
        self.assertNotEqual(g.initial_points(101), g.initial_points(202))
        self.assertNotEqual(g.stream_seed(101,'training'),g.stream_seed(101,'global'))

    def test_centers_and_reflection(self):
        m, a, b = g.centers(self.points, self.m, self.e, [2,4])
        self.assertEqual(m[:3], [8,7,9])
        self.assertEqual(a,[2,4])
        self.assertEqual(b,[5,4,6,3,7,2,8,1])
        self.assertEqual(g.centers(self.points, self.m, self.e, [])[1], b)
        self.assertEqual(g.centers(self.points, dict.fromkeys(self.points,1), self.e, [])[1],
                         list(range(1,21)))
        for x,v in [(-.25,.25),(1.25,.75),(2.25,.25),(-3.25,.75)]:
            self.assertAlmostEqual(g._reflect(x),v)

    def test_exact_counts_and_order_invariance(self):
        earlier = fingerprint(self.points)
        items, meta = g.generate(3101,1,self.points,self.m,self.e,[1])
        self.assertEqual(list(items),list(range(21,200)))
        self.assertEqual(len(set(map(tuple,(self.points|items).values()))),199)
        self.assertEqual(meta['sources'],[45,67,67])
        self.assertEqual(meta['fallback'],0)
        self.assertEqual(fingerprint(self.points),earlier)
        reversed_points = dict(reversed(list(self.points.items())))
        other, _ = g.generate(3101,1,reversed_points,self.m,self.e,[1])
        self.assertEqual(items,other)
        new, _ = g.generate(3101,1,self.points,self.m,self.e,[3])
        self.assertEqual([items[i] for i in range(21,133)], [new[i] for i in range(21,133)])
        self.assertNotEqual(items[133], new[133])
        self.assertEqual(items[134], new[134])

    def test_invalid_history_and_retry_exhaustion(self):
        for bad in [dict(self.points, extra=[0]*10), self.points|{2:self.points[1]}]:
            self.assertRaises(ValueError, g.generate,3101,1,bad,self.m,self.e,[])
        self.assertRaises(ValueError, g.generate,3101,1,self.points,self.m,self.e,[10])
        self.assertRaises(ValueError, g.generate,3101,1,self.points,self.m,self.e|{21:0},[])
        with patch.object(g.random.Random, 'random', return_value=.25):
            self.assertRaisesRegex(RuntimeError, 'exhausted',g.generate,3101,1,self.points,self.m,self.e,[])
