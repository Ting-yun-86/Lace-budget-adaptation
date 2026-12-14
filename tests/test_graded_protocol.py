"""The human task sheet, machine protocol, registry and executable policy must agree."""
from collections import Counter
import csv
from itertools import product
import json
from pathlib import Path
import unittest

from design.proposal_space import SEEDS
from scripts import graded_gpt

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / 'docs/experiments/graded-evaluation-v1'


class GradedProtocolTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((PLAN / 'protocol.json').read_bytes())
        with (PLAN / 'run_matrix.csv').open(encoding='utf-8-sig', newline='') as f:
            self.rows = list(csv.DictReader(f))

    def test_blocked_matrix_matches_registry_and_caps(self):
        self.assertEqual(Counter(r['phase'] for r in self.rows), {'ENG': 24, 'PIL': 32})
        self.assertEqual(len(set(r['task_id'] for r in self.rows)), 56)
        registry = json.loads((ROOT / 'registry/m3a/planned_tasks.json').read_bytes())
        eng = Counter((r['problem'], r['seed'], r['access'], r['BF'], r['BM'], r['BE'])
                      for r in registry['tasks'])
        self.assertEqual(len(eng), 24)
        pil = self.cfg['PIL']
        expected = set(product(pil['problems'], pil['seeds'], pil['arms']))
        counters, totals = Counter(), Counter()
        for row in self.rows:
            p = row['phase']
            self.assertEqual((row['status'], row['generation_calls'], row['formal_sample']),
                             ('blocked', '0', '0'))
            self.assertTrue(row['task_id'].startswith(p + '-'))
            problem, seed, arm = row['problem'], int(row['seed']), row['group']
            limits = [int(row[k+'_cap']) for k in 'FME']
            self.assertEqual(5 * int(row['C_cap']), limits[1] + 5 * limits[2])
            totals[p] += int(row['C_cap'])
            counters.update(dict(zip('FME', limits)))
            if p == 'ENG':
                eng[problem, seed, row['access'], *limits] -= 1
                self.assertIn(limits, self.cfg['ENG']['limits_F_M_E'])
                self.assertEqual((arm, row['M_rule'], row['E_rule']), ('manual',)*3)
            else:
                expected.remove((problem, seed, arm))
                self.assertEqual(limits, pil['schedule']['limits_F_M_E'])
                self.assertEqual([row['M_rule'], row['E_rule']], pil['arms'][arm])
                self.assertEqual(int(row['rho']), int(pil['M'][row['M_rule']]['pressure']))
        self.assertFalse(any(eng.values()) or expected)
        self.assertEqual(counters, dict(F=201600, M=90000, E=18000))
        self.assertEqual(totals, {p: self.cfg[p]['C_max_total'] for p in ('ENG', 'PIL')})
        self.assertEqual(sum(totals.values()), 36000)

    def test_policy_and_training_schedule(self):
        pil = self.cfg['PIL']
        schedule = pil['schedule']
        self.assertEqual(schedule['refit_both_on_rounds'], list(range(1, 21, 2)))
        per_round = [sum(schedule['F_by_source']), schedule['M'], schedule['E_release']]
        self.assertEqual([schedule['initial_full'] + schedule['rounds']*n for n in per_round],
                         schedule['limits_F_M_E'])
        for mode, rule in zip(('adaptive', 'fixed'), SEEDS):
            self.assertEqual(rule, dict(M=pil['M'][mode]['leaf'], E=pil['E'][mode]))
        self.assertEqual(pil['gate']['min_qualifying_seeds_with_HV_gain'], 1)
        self.assertNotIn('positive_raw_HV_any_normal_run', pil['gate'])

    def test_isolated_probe_and_proposal_budget(self):
        for flag in ('dispatch_enabled', 'formal_test_released', 'batch_generation_enabled'):
            self.assertIs(self.cfg[flag], False)
        probe, body = self.cfg['gpt_probe'], graded_gpt.request_body()
        for field in ('model', 'max_output_tokens', 'store'):
            self.assertEqual(probe[field], body[field])
        self.assertEqual((probe['request_limit'], probe['automatic_retries']), (1, 0))
        self.assertFalse(probe['formal_sample'] or probe['counts_towards_rehearsal'])
        reh = self.cfg['rehearsal']
        seen = set()
        for panel in (self.cfg['ENG']['seeds'], self.cfg['PIL']['seeds'], reh['dev_seeds'],
                      reh['mock_validation_seeds'], reh['mock_test_seeds']):
            self.assertEqual(len(panel), len(set(panel)))
            self.assertTrue(seen.isdisjoint(panel))
            seen.update(panel)
        self.assertEqual(reh['max_generation_requests'], reh['generations'] * reh['proposals_per_generation'])
        self.assertEqual(reh['max_generation_requests'] + reh['common_starts'], reh['slots_per_arm'])
        solves = 2 * len(reh['problems']) * (
            reh['slots_per_arm'] * len(reh['dev_seeds'])
            + reh['finalists_per_arm'] * len(reh['mock_validation_seeds'])
            + reh['deliveries_per_arm'] * len(reh['mock_test_seeds']))
        self.assertEqual((solves, solves * 600), (reh['max_solves'], reh['C_max_total']))
        self.assertEqual(reh['min_new_rules_changing_selection_per_arm'], 1)
        self.assertIsNone(reh['monetary_cap'])
