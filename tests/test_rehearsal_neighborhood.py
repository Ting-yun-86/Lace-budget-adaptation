"""Public checks and synthetic counterexamples. No sealed data or solver required."""
from fractions import Fraction
from unittest import TestCase

from design.proposal_space import SEEDS
from design import graded_selector as selector
from scripts.rehearsal_neighborhood import (Prefix, catalog, check_public, distribution,
                                            stratum_counts)


class NeighborhoodTests(TestCase):
    def setUp(self):
        self.state = dict(feasible=0,progress=0,pass_m=0,hit_e=0,missing_e=0)
        self.base = (0,4,1,1,2,0)
        self.other = [0,3,1,2,2,0]

    def test_stop_at_first_change_and_count_shared_leaf_once(self):
        edits = {'a':('E','transfer',self.other),
                 'b':('E','split',dict(field='feasible',quarter=2,lo=self.other,hi=list(self.base))),
                 'c':('E','split',dict(field='feasible',quarter=2,lo=list(self.base),hi=self.other))}
        p = Prefix(edits)
        def skip(_):
            self.fail('no counterfactual action required')
        p.compare('E',1,self.state,self.base,2,[1,2],skip)
        self.assertEqual(p.level,dict(a=1,b=1,c=0))
        p.compare('E',2,self.state,self.base,3,[1,2],lambda _: [2,1])
        self.assertEqual(p.level,dict(a=2,b=2,c=0))
        seen = []
        def changes(w):
            seen.append(w)
            return [1,3]
        p.compare('E',3,self.state,self.base,3,[1,2],changes)
        self.assertEqual(seen,[tuple(self.other)])
        self.assertEqual(p.witness,dict.fromkeys(('a','b'),(3,'E',3,2,1)))
        p.compare('E',4,self.state,self.base,3,[1,2],skip)
        self.assertEqual(p.level,dict(a=3,b=3,c=0))

    def test_reject_changed_cardinality_and_restore_replay_hooks(self):
        p = Prefix({'a':('E','transfer',self.other)})
        with self.assertRaisesRegex(ValueError,'changed_budget'):
            p.compare('E',1,self.state,self.base,4,[1,2],lambda _: [1])
        m,e = selector._plan_m,selector.select_e
        with self.assertRaisesRegex(ValueError,'incomplete_replay'):
            p.replay(lambda: None)
        self.assertIs(selector._plan_m,m)
        self.assertIs(selector.select_e,e)

    def test_probability_uses_registered_draw_not_uniform_over_variants(self):
        start = SEEDS[0]
        edits = catalog(start)
        dormant = dict.fromkeys(edits,0)
        switched = {k:3 if group=='M' else 0 for k,(group,_,_) in edits.items()}
        rows = stratum_counts(edits,[dormant]*3+[switched])
        result = distribution(start,rows)
        self.assertEqual(Fraction(result['probabilities']['switch']),Fraction(1,2))
        self.assertNotEqual(result['counts']['switch']*2,result['edits'])
        for bad in (rows[1:],rows+[rows[0]],[rows[0]|dict(forced=-1)]+rows[1:],
                    [rows[0]|dict(switch=0,dormant=0)]+rows[1:]):
            with self.assertRaises(ValueError):
                distribution(start,bad)
        with self.assertRaises(ValueError):
            stratum_counts(edits,[dormant]*3)

    def test_published_aggregate_and_full_catalog(self):
        report = check_public()
        self.assertEqual((report['formal_blocks'],report['new_solves'],report['model_calls']),(0,0,0))
        for p,start in zip(report['starts'],SEEDS,strict=True):
            self.assertEqual(p['edits'],len(catalog(start)))
            self.assertEqual(sum(Fraction(x) for x in p['probabilities'].values()),1)
            self.assertEqual(sum(p['counts'].values()),p['edits'])
