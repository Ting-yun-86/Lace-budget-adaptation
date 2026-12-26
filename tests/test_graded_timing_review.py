"""Anchor the supplementary cap scan and preserve outcome denominators."""
from unittest import TestCase

from scripts import graded_timing as gt
from scripts import graded_timing_caps as caps
from scripts import graded_timing_review as secondary


class GGSecondaryTests(TestCase):
    def test_whole_batches_and_terminal_hold(self):
        events = [(0,0.), (25,1.), (25,1.), (51,2.), (60,3.)]
        result = caps.completed(events,[4,5,10,11,12,20])
        self.assertEqual(result, {4:(0,0.), 5:(25,.25), 10:(25,.25),
                                  11:(51,.5), 12:(60,.75), 20:(60,.75)})
        for bad in ([], [(11,1.),(10,2.)], [(10,0.),(10,1.)], [(5,1.),(6,.5)]):
            with self.assertRaises(ValueError):
                caps.completed(bad,[2])

    def test_curve_checks_all_registered_costs(self):
        rows = caps.verify()
        cells, _ = caps.source(gt.PUBLIC)
        self.assertEqual(len(rows),422)
        for cost, key in [(150,'ticks_on'),(300,'U_late'),(320,'exact_off')]:
            edited = [r.copy() for r in rows]
            edited[cost-130][key] = 0
            with self.assertRaises(ValueError):
                caps.validate(edited,cells)

    def test_success_cohorts_and_all_omissions(self):
        report = secondary.review()
        for group,n in [('original',65), ('replication',64)]:
            block = report[group]
            for point in block['points'].values():
                self.assertEqual(sum(v['n'] for v in point['outcomes'].values()),24)
            self.assertEqual(block['omit'][1]['negative_320'],12)
            self.assertEqual(block['omit'][2]['n'],66)
            self.assertEqual(block['omit'][2]['negative_320'],n)
            self.assertLess(block['omit'][2]['ranges']['swing'][1],0)
            inc = block['changes']
            self.assertAlmostEqual(inc['150_300']['total']+inc['300_320']['total'],
                                   inc['150_320']['total'])
        self.assertEqual(report['original']['changes']['300_320']['new_success'],0)
        window = report['replication']['changes']['300_320']
        self.assertEqual(window['first'], {'on':[], 'off':[('LIRCMOP1',4602,320),
                                                          ('MW7',4608,306)]})
        self.assertLess(window['new_success'],0)
        self.assertGreater(window['existing'],0)
