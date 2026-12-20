from copy import deepcopy
from unittest import TestCase

from scripts.graded_budget_profiles import integrate,package,panel,verify,OUTPUT
from scripts.graded_knockout import verify as check
import json


class BudgetProfileTests(TestCase):
    def test_discrete_boundary_and_right_continuous_area(self):
        # The purchase at 1500 contributes to the endpoint but not to the prior area.
        path=[(0,0),(120,1),(120,1),(1500,2),(3000,4)]
        self.assertEqual(integrate(path,120),(.25,0.))
        self.assertEqual(integrate(path,1500),(.5,1380*.25/1500))
        self.assertEqual(integrate(path),(1.,(1380*.25+1500*.5)/3000))
        self.assertEqual(integrate([(120,0)]),(0.,0.))
        with self.assertRaisesRegex(ValueError,'curve'):
            integrate([(240,1),(200,1)])
        with self.assertRaisesRegex(ValueError,'curve'):
            integrate([(120,1),(121,0)])
        with self.assertRaisesRegex(ValueError,'limit'):
            integrate(path,0)

    def test_released_ablations_and_pair_partitions(self):
        self.assertEqual(check()['completed'],80)
        stats=verify()
        self.assertEqual([s['group'] for s in stats],['GG-SS','SS-P0','SS-J0','SS-D0','GG-P0','GG-D0'])
        for s in stats:
            self.assertEqual(sum(s[k] for k in ('both','left_only','right_only','neither')),16)
            self.assertAlmostEqual(sum(s['contribution'].values()),s['U'])
            self.assertLessEqual(s['joint_cost'],s['cost'])
            self.assertLessEqual(s['cost'],600)

    def test_rounded_or_mispaired_paths_rejected(self):
        d=json.loads(OUTPUT.read_bytes())
        pairs=panel()
        rows=d['profiles']
        with self.assertRaisesRegex(ValueError,'complete_profiles'):
            package(pairs,rows[:-1],d['matches'])
        with self.assertRaisesRegex(ValueError,'matched_ids'):
            package(pairs,rows,d['matches'][::-1])
        wrong=deepcopy(d['matches'])
        wrong[0]['ticks']-=1
        with self.assertRaisesRegex(ValueError,'matched_cap|equal_endpoints'):
            package(pairs,rows,wrong)
        wrong=deepcopy(d['matches'])
        wrong[0]['left_U']=1.01
        with self.assertRaisesRegex(ValueError,'matched_score'):
            package(pairs,rows,wrong)
