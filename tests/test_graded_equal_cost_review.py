import csv
import json
from decimal import Decimal
from statistics import mean
from unittest import TestCase

from scripts import graded_equal_cost as ec
from scripts.graded_equal_cost_review import composition, review, timing


class EqualCostPublicTests(TestCase):
    def test_primary_from_csv_decimals(self):
        with (ec.PUBLIC / 'cells.csv').open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        by_id = {(r['problem'], int(r['seed']), r['arm'], r['pressure']): r for r in rows}
        self.assertEqual(len(by_id), 96)
        self.assertEqual(len(rows), 96)
        for r in rows:
            for c in (150, 300, 320):
                self.assertEqual(int(r[f'M_C{c}']) + 5 * int(r[f'E_C{c}']), 5 * c)
        report = json.loads((ec.PUBLIC / 'summary.json').read_bytes(), parse_float=Decimal)
        for arm in ('SS', 'GG'):
            diffs = {}
            for p in ('MW7', 'LIRCMOP1'):
                for s in range(4501, 4513):
                    on, off = (Decimal(by_id[p, s, arm, b]['U_C320']) for b in ('True', 'False'))
                    diffs[p, s] = on - off
            result = report['analysis']['primary'][arm]
            self.assertAlmostEqual(result['delta'], mean(diffs.values()), places=14)
            omit = [mean(v for (_, s), v in diffs.items() if s != i) for i in range(4501, 4513)]
            for actual, expected in zip(result['seed_omission'], (min(omit), max(omit)), strict=True):
                self.assertAlmostEqual(actual, expected, places=14)

    def test_partition_uses_the_full_denominator(self):
        p = dict(C=320, f_on=3600, f_off=3600, m_on=1500, m_off=1500,
                 e_on=20, e_off=20, delta=.25)
        q = p | dict(m_off=1495, e_off=21, delta=-.125)
        self.assertEqual(composition([p, q]), dict(same=dict(n=1, contribution=.125),
                                                 different=dict(n=1, contribution=-.0625)))
        self.assertEqual(composition([p])['different'], dict(n=0, contribution=0.))
        with self.assertRaisesRegex(ValueError, 'actual_price'):
            composition([p | dict(m_on=1499)])
        with self.assertRaisesRegex(ValueError, 'actual_price'):
            composition([p | dict(C=600)])

    def test_late_success_is_distinct_from_zero_utility(self):
        p = dict(C=320, M=1500, E=20, first_feasible_C=None, feasible=0,
                 feasible_C320=0, U=0., U_C320=0.)
        rows = [p, p | dict(first_feasible_C=320, feasible=1, feasible_C320=1),
                p | dict(C=321, E=21, first_feasible_C=321, feasible=1, U=.375)]
        self.assertEqual(timing(rows), dict(n=3, by_320=1, later=1, never=1, paid_total=961,
                                            paid_600=0, gain_after_320=.125))
        with self.assertRaisesRegex(ValueError, 'success_times'):
            timing([p | dict(feasible=1)])

    def test_released_panel(self):
        blocks = review()
        self.assertEqual(len(blocks), 6)
        for b in blocks:
            n = 24 if b['problem'] == 'overall' else 12
            for k in ('on', 'off'):
                self.assertEqual(sum(b[k][v] for v in ('by_320', 'later', 'never')), n)
            for cost in (150, 300, 320):
                self.assertEqual(sum(v['n'] for v in b['composition'][cost].values()), n)
