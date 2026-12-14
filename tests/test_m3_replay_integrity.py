"""Synthetic batch-level replay checks. No benchmark, model or network access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.m1 import Executor, ProblemSpec, Unresolved, encode, fingerprint
from src.m2 import Surrogates
from src.m3_metrics import certified_hv, feedback, hypervolume, replay
from src.m3_runner import Runner


class Backend:
    spec = ProblemSpec('archive-test', 'v1', dimension=1)
    safe_to_repeat = True

    def evaluate(self, group, x):
        if group == 'F':
            if x[0] < .5:
                return [.5, 1.5]
            return [1.5, .5] if x[0] == .5 else [.25, .25]
        return [1.] if group == 'E' and x[0] == 1. else [0.]


class ReplayIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def make(self, name='run', **kwargs):
        budgets = kwargs.pop('budgets', dict(F=10, M=10, E=10))
        e = Executor(self.root / name, Backend(), budgets, require_initialization=False, **kwargs)
        self.addCleanup(e.close)
        return e

    def single(self, name='run'):
        e = self.make(name)
        for group in 'MEF':
            e.execute(group, group, [[0.]])
        e.stop()
        return e

    def edit_event(self, e, request, **fields):
        for seq, body in e.db.execute("SELECT id,body FROM events WHERE kind='committed'"):
            data = json.loads(body)
            if data['request'] == request:
                with e.db:
                    e.db.execute('UPDATE events SET body=? WHERE id=?', (encode(data | fields), seq))
                return
        self.fail('missing test fixture event')

    def test_complete_batches_and_equal_objectives_at_distinct_points(self):
        e = self.make()
        points = [[.5], [0], [.25], [.25], [1]]
        for group in 'MEF':
            e.execute(group, group, points)
        e.execute('dup', 'E', [[.25]])
        for group in 'FEM':
            e.execute(group + '2', group, [[.75]])
        e.stop()
        # Only the final online comparison should need a full archive calculation.
        with patch.object(e, 'archive', wraps=e.archive) as reader:
            result = replay(e)
            reader.assert_called_once()
        events = result['events']
        self.assertEqual([ev['ticks'] for ev in events], [4, 24, 24, 24, 24, 29, 30])
        self.assertEqual([ev['HV'] for ev in events], [0, 0, 1.25, 1.25, 1.25, 1.25, 3.0625])
        self.assertEqual(json.loads(result['first_feasible']), dict(request='F', ticks=24))
        self.assertEqual(events[2]['archive_sha256'], fingerprint([
            dict(point=[0.], F=[.5, 1.5]), dict(point=[.25], F=[.5, 1.5]), dict(point=[.5], F=[1.5, .5])]))
        self.assertEqual(events[3]['archive_sha256'], events[2]['archive_sha256'])
        self.assertEqual(events[-1]['archive_sha256'], fingerprint([dict(point=[.75], F=[.25, .25])]))

    def test_reject_equal_hv_swap_and_coordinate_only_change(self):
        for name, objectives in [('swap', [1.5, .5]), ('same', [.5, 1.5])]:
            with self.subTest(name=name):
                e = self.single(name)
                self.assertEqual(replay(e)['final_hv'], hypervolume([objectives], [2., 2.]))
                self.edit_event(e, 'F', archive=[dict(point=[.5], F=objectives)])
                with self.assertRaisesRegex(ValueError, 'archive_replay_mismatch'):
                    replay(e)
                with self.assertRaisesRegex(ValueError, 'archive_replay_mismatch'):
                    certified_hv(e, [2., 2.])

    def test_reject_missing_middle_batch_with_unchanged_endpoint(self):
        e = self.single()
        with e.db:
            e.db.execute("DELETE FROM events WHERE id=(SELECT id FROM events "
                         "WHERE kind='committed' ORDER BY id LIMIT 1 OFFSET 1)")
        with self.assertRaisesRegex(ValueError, 'commit_sequence_mismatch'):
            replay(e)

    def test_sealed_run_cannot_export_after_equal_hv_swap(self):
        class Stop:
            def initialize(self, *args):
                return {}

            def step(self, *args):
                return dict(type='STOP', reason='strategy_stop'), {}

            def finalize(self, *args):
                return []

        e = self.make()
        service = Surrogates(e)
        for group in 'FME':
            e.execute(group, group, [[0.]])
        runner = Runner(e, service, {'fixture': 'replay-integrity'}, 101)
        self.assertEqual(runner.run(Stop())['raw_hv'], .75)
        self.assertTrue(replay(e)['completed'])
        self.edit_event(e, 'E', archive=[dict(point=[.5], F=[1.5, .5])])
        for arm in ('F0', 'F1'):
            with self.assertRaisesRegex(ValueError, 'archive_replay_mismatch'):
                feedback(e, service, arm)
        self.assertEqual(e.db.execute('SELECT count(*) FROM m2_feedback').fetchone()[0], 0)

    def test_earlier_archive_and_cost_checked_independently(self):
        e = self.single()
        self.edit_event(e, 'E', archive=e.archive())
        with self.assertRaisesRegex(ValueError, 'archive_replay_mismatch'):
            replay(e)
        self.edit_event(e, 'E', archive=[], ticks=5)
        with self.assertRaisesRegex(ValueError, 'cost_replay_mismatch'):
            replay(e)

    def test_first_feasible_request_matters_even_at_same_cost(self):
        e = self.single()
        with e.db:
            e.set('first_feasible', encode(dict(request='E', ticks=6)))
        with self.assertRaisesRegex(ValueError, 'first_feasible_mismatch'):
            replay(e)

    def test_receipt_purchase_observation_and_response_must_agree(self):
        cases = [
            ("UPDATE attempts SET value='[1.5,0.5]' WHERE request='F'", 'purchase_receipt'),
            ("DELETE FROM observations WHERE g='F'", 'purchase_receipt'),
            ("UPDATE commands SET response='{}' WHERE id='M'", 'command_replay'),
            ("UPDATE commands SET prefix='[]' WHERE id='E'", 'command_replay'),
        ]
        for index, (sql, expected) in enumerate(cases):
            with self.subTest(sql=sql):
                e = self.single(str(index))
                with e.db:
                    e.db.execute(sql)
                with self.assertRaisesRegex(ValueError, expected + '_mismatch'):
                    replay(e)

    def test_clipped_prefix_and_cached_repeats(self):
        cache = {}
        for name in ('fresh', 'cached'):
            e = self.make(name, budgets=dict(F=1, M=2, E=1), cache=cache)
            for group in 'ME':
                e.execute(group, group, [[0]])
            e.execute('clipped', 'F', [[0], [0], [.5], [0]])
            result = replay(e)
            self.assertTrue(result['completed'])
            self.assertEqual(result['final_hv'], .75)
            self.assertEqual(result['events'][-1]['ticks'], 6)
            self.assertEqual(json.loads(result['first_feasible']), dict(request='clipped', ticks=6))

    def test_uncommitted_attempt_rejected_without_automatic_reissue(self):
        e = self.make(unknown_replay_limit=1)

        def interrupt(stage):
            if stage == 'returned':
                raise RuntimeError('test interrupt')

        with self.assertRaisesRegex(RuntimeError, 'test interrupt'):
            e.execute('pending', 'E', [[0]], hook=interrupt)
        with self.assertRaises(Unresolved):
            replay(e)
        self.assertEqual(len(e.accounting()['attempts']), 1)
        # The M1 deterministic fixture explicitly authorizes one manual reissue.
        e.replay_unknown('pending')
        e.stop()
        result = replay(e)
        self.assertEqual(result['events'][0]['ticks'], 5)
        self.assertIsNone(result['first_feasible'])
        self.assertEqual(result['final_hv'], 0.)
