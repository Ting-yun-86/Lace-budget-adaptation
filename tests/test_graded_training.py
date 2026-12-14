"""Real CPU M2 fits and one synthetic selector round, independent of any benchmark."""
import json
import math
from pathlib import Path
import random
import tempfile
import unittest

from design.decision_core import Row, grids, ranks
from design.graded_bridge import next_slice
from design.graded_selector import advance, select_e, select_m, select_synthetic_m
from design.proposal_space import SEEDS, encode
from src.m1 import Executor, ProblemSpec
from src.m2 import Surrogates


class SyntheticBackend:
    spec = ProblemSpec("synthetic-graded-training", "v1", dimension=10)

    def evaluate(self, group, x):
        if group == "F":
            return [x[0] + .1*x[2], 1-x[0] + .15*x[1]]
        if group == "M":
            return [x[0] - .8]
        if group == "E":
            return [x[1] - .7]
        raise ValueError(group)


class GradedTrainingTests(unittest.TestCase):
    def test_independent_neural_fits_to_one_synthetic_round(self):
        self.run_round()

    def test_offline_edit_to_one_synthetic_round(self):
        # Same deterministic edit as the API fixture, with no private files in CI.
        self.run_round(encode(dict(SEEDS[1], M=[2, 2, 1, 1, 2, 0])))

    def run_round(self, payload=None):
        root = Path(__file__).resolve().parents[1]
        protocol = json.loads((root / "docs/experiments/graded-evaluation-v1/protocol.json").read_bytes())
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        executor = Executor(Path(tmp) / "synthetic", SyntheticBackend(),
                            dict(F=3600, M=1500, E=300))
        self.addCleanup(executor.close)
        models = Surrogates(executor, seed=73)

        # Stratify x[0] so at most 36 of the 179 fresh points fail M. Hence
        # every 74-point M choice leaves enough candidates to exercise E ranking.
        rng = random.Random(73)
        points = {i: [(j+.5)/size] + [rng.random() for _ in range(9)]
                  for start, size in ((1,20), (21,179))
                  for j, i in enumerate(range(start, start+size))}
        ids = {tuple(x): i for i,x in points.items()}
        executor.initialize([points[i] for i in range(1,21)])
        snapshot = models.snapshot()
        self.assertEqual(len(models.observation_snapshot(snapshot)['rows']), 20)
        keys = {}
        for group, fit in [('M', models.fit_M), ('E', models.fit_E)]:
            result = fit('synthetic-fit-'+group, snapshot)
            self.assertEqual(result['status'], 'registered')
            key = keys[group] = result['model_id']
            model = models.model(key)
            self.assertEqual((model['kind'], model['mode'], model['group']),
                             ('neural', 'independent', group))
            self.assertEqual((model['sample_count'], model['steps']), (20, 100))
            self.assertEqual(model['snapshot'], snapshot)
            self.assertIsNone(model['source_M_id'])
            self.assertTrue(model['weights'])
            models.activate(key)
        self.assertNotEqual(keys['M'], keys['E'])
        self.assertEqual(executor.accounting()['ticks'], 120)

        def observed(group):
            return {ids[tuple(r['point'])]: r['value'] for r in executor.view()['observations']
                    if r['group'] == group}

        initial = tuple({i:y[0] for i,y in observed(g).items()} for g in 'ME')
        fresh = list(range(21,200))
        for j in range(0,179,64):
            reply = executor.execute(f'F-{j}', 'F', [points[i] for i in fresh[j:j+64]])
            self.assertFalse(reply['terminal'])
        self.assertEqual([len(observed(g)) for g in 'FME'], [199,20,20])
        masks = grids(observed('F'), {ids[tuple(p['point'])] for p in executor.archive()})

        def features(group, candidates):
            # Use only active-model predictions and distances to already observed points.
            prior = observed(group)
            xs = [points[i] for i in candidates]
            pred = {g: models.predict(keys[g], xs) for g in ('ME' if group == 'M' else 'E')}
            for values in pred.values():
                self.assertGreater(len(set(values)), 1)
                self.assertTrue(all(map(math.isfinite, values)))
            pm = ranks([-v for v in pred['M']]) if group == 'M' else [0]*len(xs)
            pe = ranks([-v for v in pred['E']])
            boundary = ranks([-abs(v) for v in pred[group]])
            distance = ranks([min(math.dist(x, points[i]) for i in prior) for x in xs])
            return [Row(i, pm[j], pe[j], boundary[j], distance[j], masks[i])
                    for j, i in enumerate(candidates)]

        candidates = features('M', fresh)
        config = dict(role='synthetic', models=keys)
        plan = select_m(protocol, 'G11', 73, 1, candidates, [initial], run_config=config)
        replaced = None
        if payload is not None:
            def replay(edit):
                return select_synthetic_m(protocol, SEEDS[1], edit, 73, 1, candidates,
                                          [initial], run_config=config)
            parent, child = replay(None), replay(payload)
            self.assertEqual(len({parent.binding, child.binding, plan.binding}), 3)
            self.assertEqual(parent.rho, child.rho)
            self.assertEqual(parent.e_leaf, child.e_leaf)
            self.assertNotEqual(parent.m_leaf, child.m_leaf)
            self.assertRaises(ValueError, next_slice, child.checkpoint, parent.binding)
            replaced = len(set(child.m_ids) - set(parent.m_ids))
            plan = child

        def buy(cp):
            values, batches = {}, []
            group = cp['stage']
            while selected := next_slice(cp, plan.binding):
                reply = executor.execute(f"{group}-{cp['committed']}", group,
                                         [points[i] for i in selected])
                self.assertFalse(reply['terminal'])
                received = [ids[tuple(r['point'])] for r in reply['results']]
                cp = advance(cp, plan.binding, received)
                batches.append(len(received))
                values.update((i, r['value'][0]) for i,r in zip(received, reply['results'], strict=True))
            return cp, values, batches

        committed, m, batch_sizes = buy(plan.checkpoint)
        self.assertEqual(batch_sizes, [64,10])
        eligible = sorted(i for i in m if m[i] <= 0)
        decision = select_e(plan, committed, m, features('E', eligible))
        self.assertTrue(decision['balance']['choice'])
        self.assertEqual(len(observed('E')), 20)
        _, e, batch_sizes = buy(decision['checkpoint'])
        self.assertEqual(batch_sizes, [14])
        self.assertTrue(set(e) < set(eligible))
        self.assertEqual(set(decision['waiting_after_commit']), set(eligible)-set(e))
        self.assertEqual([len(observed(g)) for g in 'FME'], [199,94,34])
        self.assertEqual(executor.accounting()['ticks'], 94 + 5*34)
        diagnostics = models.diagnostics(post_initialization=True)['groups']
        for group, count in [('M',74), ('E',14)]:
            self.assertEqual(diagnostics[group]['valid_predictions'], count)
            self.assertEqual(diagnostics[group]['verified'], count)
            self.assertEqual(diagnostics[group]['pending'], 0)
        for group, raw in executor.db.execute('SELECT g, body FROM m2_predictions'):
            item = json.loads(raw)
            if item['reason'] == 'initialization':
                self.assertIsNone(item['model_id'])
                continue
            self.assertEqual(item['model_id'], keys[group])
            self.assertEqual(item['known_mask'], dict(F=True, M=group == 'E', E=False))
        self.assertEqual(models.audit(), dict(evaluation='consistent', training_pending=False, fits=2))
        return replaced
