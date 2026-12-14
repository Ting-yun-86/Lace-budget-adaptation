"""Synthetic, anonymous inputs only. No solver, training or external calls."""
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import unittest

from design.decision_core import Row
from design.graded_bridge import next_slice
from design.graded_selector import advance, select_e, select_m


PROTOCOL = json.loads((Path(__file__).resolve().parents[1] /
                       'docs/experiments/graded-evaluation-v1/protocol.json').read_bytes())
INITIAL = ({i: 1 for i in range(1, 21)}, {i: -1 for i in range(1, 21)})


def labels(ids, value=0):
    return dict.fromkeys(ids, value)


def rows(ids):
    return [Row(i, 0, 0, 0, 0, 0) for i in ids]


def plan_for(arm='G00', history=(INITIAL,), **kwargs):
    start = 21 + 179*(len(history)-1)
    return select_m(PROTOCOL, arm, 3101, len(history),
                    rows(range(start, start+179)), history, **kwargs)


def finish_m(plan):
    cp = advance(plan.checkpoint, plan.binding, plan.m_ids[:64])
    return advance(cp, plan.binding, plan.m_ids[64:])


class SelectorTests(unittest.TestCase):
    def test_four_arms_and_start_of_round_freeze(self):
        bindings = set()
        for arm in ('G00','G01','G10','G11'):
            plan = plan_for(arm)
            bindings.add(plan.binding)
            self.assertEqual(len(plan.m_ids), 74)
            self.assertEqual(plan.rho, Fraction(int(arm[1]), 2))
            self.assertEqual(plan.m_leaf[-1], int(arm[1]))
            self.assertEqual(plan.e_leaf[1], 4+int(arm[2]))
            self.assertEqual(json.loads(json.dumps(plan.checkpoint)), plan.checkpoint)
        self.assertEqual(len(bindings), 4)
        self.assertEqual(plan_for('G11', [(labels(range(1,21)), INITIAL[1])]).e_leaf[1], 3)
        self.assertNotEqual(plan_for(run_config={'panel':1}).binding,
                            plan_for(run_config={'panel':2}).binding)

    def test_must_finish_64_and_10_before_e(self):
        p = plan_for()
        first = next_slice(p.checkpoint, p.binding)
        self.assertEqual(len(first), 64)
        for invalid in ([], first[:-1], first[::-1], list(p.m_ids)):
            with self.assertRaisesRegex(ValueError, 'receipt'):
                advance(p.checkpoint, p.binding, invalid)
        cp = advance(p.checkpoint, p.binding, first)
        self.assertEqual(len(next_slice(cp, p.binding)), 10)
        with self.assertRaisesRegex(ValueError, 'incomplete_m'):
            select_e(p, cp, labels(p.m_ids), rows(p.m_ids))
        with self.assertRaisesRegex(ValueError, 'changed_policy'):
            advance(cp, plan_for('G01').binding, p.m_ids[64:])
        done = finish_m(p)
        with self.assertRaisesRegex(ValueError, 'receipt'):
            advance(done, p.binding, [])
        with self.assertRaisesRegex(ValueError, 'committed_m_ids'):
            select_e(p, done, labels(p.m_ids[:-1]), [])

    def test_empty_pool_exact_balance_and_failed_m(self):
        p = plan_for()
        cp = finish_m(p)
        m = labels(p.m_ids, 1)
        empty = select_e(p, cp, m, [])
        self.assertEqual(next_slice(empty['checkpoint'], p.binding), [])
        self.assertEqual(empty['balance']['credit'], 14)
        m.update(labels(p.m_ids[:14]))
        eligible = rows(p.m_ids[:14])
        for wrong in (eligible[1:], rows(p.m_ids[:15]), rows(p.m_ids[1:15]),
                      eligible[:-1]+eligible[:1], eligible+[Row(1,0,0,0,0,0)]):
            with self.assertRaisesRegex(ValueError, 'eligible_e_rows'):
                select_e(p, cp, m, wrong)
        out = select_e(p, cp, m, eligible[::-1])
        self.assertEqual(out['checkpoint']['ids'], list(p.m_ids[:14]))
        self.assertFalse(out['balance']['choice'])
        self.assertEqual(out['waiting_after_commit'], [])

    def test_backlog_common_scale_and_inventory(self):
        old = set(range(35,95))
        history = [INITIAL, (labels(range(21,95)), labels(range(21,35), 1))]
        pred = labels(range(200,379), 1) | labels(old, 0)
        pred[378] = -1
        with self.assertRaisesRegex(ValueError, 'combined_predictions'):
            plan_for('G10', history, e_pred=labels(range(200,379)), waiting_masks=labels(old))
        p = plan_for('G10', history, e_pred=pred, waiting_masks=labels(old))
        self.assertEqual(p.waiting, old)
        self.assertEqual(p.rho, 0)
        self.assertIn(378, p.m_ids)
        self.assertNotIn(378, plan_for('G00', history).m_ids)
        labels_m = labels(p.m_ids)
        pool = old | set(p.m_ids)
        done = finish_m(p)
        out = select_e(p, done, labels_m, rows(sorted(pool,reverse=True)))
        self.assertTrue(out['balance']['choice'])
        self.assertEqual(out['checkpoint']['ids'], list(range(35,49)))
        self.assertEqual(set(out['waiting_after_commit']), pool-set(range(35,49)))
        for wrong in (pool - {35}, pool | {21}, pool | {1}):
            with self.assertRaisesRegex(ValueError, 'eligible_e_rows'):
                select_e(p, done, labels_m, rows(wrong))

    def test_rollover_may_require_two_e_slices(self):
        history = [INITIAL] + [(labels(range(21+179*t,95+179*t),1), {}) for t in range(5)]
        p = plan_for('G11', history)
        out = select_e(p, finish_m(p), labels(p.m_ids), rows(p.m_ids))
        self.assertEqual(out['balance']['credit'], 10)
        cp = out['checkpoint']
        for size in (64,10):
            ids = next_slice(cp, p.binding)
            self.assertEqual(len(ids), size)
            cp = advance(cp, p.binding, ids)
        self.assertEqual(next_slice(cp, p.binding), [])

    def test_bad_history_protocol_or_row_ids(self):
        for history in ([INITIAL, (labels(range(21,95)), {})],
                        [INITIAL, (labels(range(21,95),1), {21:0})],
                        [INITIAL, (labels(range(21,94),1), {})],
                        [INITIAL, (labels(range(21,95)), labels(range(21,35))),
                         (labels(range(200,274)), labels(range(21,35)))]):
            with self.assertRaises(ValueError):
                plan_for(history=history)
        for invalid in (range(21,199),range(20,199),[21]*179):
            with self.assertRaisesRegex(ValueError, 'fresh_m_rows'):
                select_m(PROTOCOL, 'G00', 3101, 1, rows(invalid), [INITIAL])
        cfg = deepcopy(PROTOCOL)
        cfg['PIL']['M']['fixed']['pressure'] = True
        with self.assertRaisesRegex(ValueError, 'pressure_mode'):
            select_m(cfg,'G00',3101,1,rows(range(21,200)),[INITIAL])
