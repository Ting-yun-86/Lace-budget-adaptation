import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from src.m1 import Executor, ProblemSpec, Unresolved
from src.m2 import Surrogates


class Crash(BaseException): pass


class Backend:
    spec=ProblemSpec('synthetic-m2','v1',dimension=1)
    def __init__(self): self.calls=0; self.constant=None
    def evaluate(self,g,x):
        self.calls+=1
        if g=='F': return [x[0],1-x[0]]
        return [self.constant if self.constant is not None else x[0]-.5]


class M2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.backend=Backend(); self.executors=[]
        self.addCleanup(lambda:[e.close() for e in self.executors])
        self.e,self.s=self.make('one')

    def make(self,name,budgets=None,cache=None,initial=False):
        e=Executor(Path(self.tmp.name)/name,self.backend,budgets or dict(F=100,M=100,E=100),
                   require_initialization=initial,cache=cache)
        self.executors.append(e)
        return e,Surrogates(e,seed=42)

    def constant(self,g='M',value=-1):
        self.backend.constant=value
        self.e.execute('base-'+g,g,[[i/100] for i in range(8)])
        result=self.s.fit('fit-'+g,self.s.snapshot(),g)
        self.backend.constant=None
        return result['model_id']

    def test_masks_and_group_training(self):
        self.e.execute('m','M',[[.1],[.2]])
        self.e.execute('e','E',[[.2],[.3]])
        snap=self.s.observation_snapshot(self.s.snapshot())
        self.assertEqual([r['mask'] for r in snap['rows']],
                         [dict(F=False,M=True,E=False),dict(F=False,M=True,E=True),dict(F=False,M=False,E=True)])
        self.assertNotIn('E',snap['rows'][0]['values'])
        self.assertEqual(self.s.fit_M('fit',self.s.snapshot())['status'],'insufficient_data')

    def test_snapshot_rejects_foreign_and_tampered(self):
        key=self.s.snapshot(); _,other=self.make('other')
        with self.assertRaises(ValueError): other.observation_snapshot(key)
        with self.e.db: self.e.db.execute("UPDATE m2_snapshots SET body='{}'")
        with self.assertRaises(ValueError): self.s.observation_snapshot(key)

    def test_constant_signed_zero_and_not_autoactivated(self):
        key=self.constant(value=0)
        self.assertEqual(self.s.predict(key,[[.8]]),[0])
        self.e.execute('first','M',[[.8]])
        self.assertEqual(self.s.diagnostics()['groups']['M']['valid_predictions'],0)
        self.s.activate(key); self.e.execute('second','M',[[.9]])
        item=self.s.diagnostics()['groups']['M']
        self.assertEqual(item['false_feasible'],1)
        self.assertAlmostEqual(item['false_feasible_cost'],.2)

    def test_dedup_and_denominator(self):
        self.s.activate(self.constant())
        self.e.execute('q','M',[[.4],[.9],[.9]])
        self.e.execute('dup','M',[[.9]])
        item=self.s.diagnostics()['groups']['M']
        self.assertEqual(item['verified'],10)
        self.assertEqual(item['valid_predictions'],2)
        self.assertEqual(item['false_feasible_rate'],.5)
        self.assertEqual(item['coverage'],.2)

    def test_joint_frozen_and_early_disproof(self):
        self.s.activate(self.constant('M')); self.s.activate(self.constant('E'))
        self.e.execute('m','M',[[.9]])
        self.assertEqual(self.s.diagnostics()['joint']['early_disproved_incomplete'],1)
        self.assertIsNone(self.s.diagnostics()['joint']['false_feasible_rate'])
        original=self.e.db.execute('SELECT body FROM m2_joint WHERE x=?',('[0.9]',)).fetchone()[0]
        self.e.execute('e','E',[[.9]])
        self.assertEqual(self.s.diagnostics()['joint']['false_feasible_rate'],1)
        self.assertEqual(original,self.e.db.execute('SELECT body FROM m2_joint WHERE x=?',('[0.9]',)).fetchone()[0])

    def test_prefix_does_not_register_suffix(self):
        e,s=self.make('prefix',dict(F=1,M=1,E=1))
        e.execute('q','M',[[.1],[.2],[.1]])
        self.assertEqual(e.db.execute('SELECT count(*) FROM m2_predictions').fetchone()[0],1)
        self.assertEqual(s.diagnostics()['groups']['M']['verified'],1)

    def test_cache_freezes_before_access(self):
        cache={}; e,s=self.make('cache',cache=cache)
        cache[e.key('M',(.9,))]=[1]
        e.execute('q','M',[[.9]])
        self.assertEqual(self.backend.calls,0)
        self.assertEqual(s.diagnostics()['groups']['M']['verified'],1)
        self.assertEqual(s.diagnostics()['groups']['M']['valid_predictions'],0)
        self.assertEqual(e.accounting()['logical']['M']['settled'],1)

    def test_crash_freezes_and_resume_never_repredicts(self):
        self.s.activate(self.constant())
        def crash(stage):
            if stage=='prepared': raise Crash()
        with self.assertRaises(Crash): self.e.execute('q','M',[[.9]],hook=crash)
        old=self.e.db.execute("SELECT body FROM m2_predictions WHERE request='q'").fetchone()[0]
        with self.assertRaises(Unresolved): self.s.activate(self.constant_id())
        self.e.close(); e,s=self.make('one')
        with patch.object(s,'predict',side_effect=AssertionError('no replay')): e.resume('q')
        self.assertEqual(old,e.db.execute("SELECT body FROM m2_predictions WHERE request='q'").fetchone()[0])
        self.assertEqual(s.diagnostics()['groups']['M']['false_feasible'],1)

    def constant_id(self): return self.e.db.execute('SELECT id FROM m2_models LIMIT 1').fetchone()[0]

    def test_pending_labels_not_training_or_diagnostics(self):
        def crash(stage):
            if stage=='receipt_saved': raise Crash()
        with self.assertRaises(Crash): self.e.execute('q','E',[[.8]],hook=crash)
        with self.assertRaises(Unresolved): self.s.snapshot()
        item=self.s.diagnostics()['groups']['E']
        self.assertEqual(item['verified'],0); self.assertEqual(item['pending'],1)

    def test_prediction_failure_rolls_back_budget(self):
        self.s.activate(self.constant())
        before=self.e.accounting()['logical']
        with patch.object(self.s,'predict',side_effect=ValueError('bad model')):
            with self.assertRaises(ValueError): self.e.execute('q','M',[[.9]])
        self.assertEqual(before,self.e.accounting()['logical'])
        self.assertIsNone(self.e.db.execute("SELECT id FROM commands WHERE id='q'").fetchone())

    def test_feedback_whitelist(self):
        self.e.execute('q','M',[[.9]])
        self.assertEqual(self.s.feedback('F0',.4),dict(final_hv=.4))
        rich=self.s.feedback('F1',.4)
        self.assertEqual(rich['final_hv'],.4)
        self.assertIn('diagnostics',rich); self.assertNotIn('training_loss',rich)

    def test_initialization_not_backfilled(self):
        e,s=self.make('init',initial=True)
        e.initialize([[i/20] for i in range(20)])
        self.assertEqual(s.diagnostics()['groups']['M']['no_prediction'],dict(initialization=20))
        self.assertEqual(s.diagnostics(True)['groups']['M']['verified'],0)
        self.assertEqual(s.audit()['evaluation'],'consistent')

    def test_fit_idempotence_and_model_integrity(self):
        key=self.constant(); snapshot=self.s.model(key)['snapshot']
        self.assertEqual(self.s.fit_M('fit-M',snapshot)['model_id'],key)
        with self.assertRaises(ValueError): self.s.fit_E('fit-M',snapshot)
        with self.e.db: self.e.db.execute("UPDATE m2_models SET body='{}'")
        with self.assertRaises(ValueError): self.s.predict(key,[[.1]])

    def test_fit_quota_counts_insufficient_requests(self):
        snapshot=self.s.snapshot()
        for i in range(40): self.s.fit_M(str(i),snapshot)
        self.assertEqual(self.s.fit_M('excess',snapshot)['status'],'resource_limit')
        self.assertEqual(self.s.audit()['fits'],40)

    def test_unknown_training_requires_explicit_resolution(self):
        with self.e.db:
            self.e.db.execute("INSERT INTO m2_fits VALUES ('interrupted','[]','training',NULL,120,100)")
        with self.assertRaises(Unresolved): self.s.snapshot()
        with self.assertRaises(Unresolved): self.e.execute('q','M',[[.9]])
        self.s.resolve_interrupted_fit('interrupted')
        self.assertEqual(self.e.db.execute('SELECT seconds,steps FROM m2_fits').fetchone(),(120,100))
        self.e.execute('q','M',[[.9]])

    def test_reattach_required_and_legacy_not_backfilled(self):
        self.e.close()
        e=Executor(Path(self.tmp.name)/'one',self.backend,dict(F=100,M=100,E=100),require_initialization=False)
        self.executors.append(e)
        with self.assertRaises(Unresolved): e.execute('q','M',[[.2]])
        Surrogates(e,42); e.execute('q','M',[[.2]])

    def test_neural_transfer_and_rng_isolation(self):
        import torch
        self.e.execute('m','M',[[i/20] for i in range(8)])
        # E-only points: no complete-pair requirement, no label imputation.
        self.e.execute('e','E',[[.5+i/20] for i in range(8)])
        snap=self.s.snapshot(); before=self.backend.calls
        key=self.s.fit_M('mfit',snap)['model_id']
        self.assertIsNotNone(key)
        source=self.s.model(key)
        self.assertEqual(source['steps'],100)
        transfer=self.s.fit_E('efit',snap,'transfer',key)['model_id']
        target=self.s.model(transfer)
        for name in ('0.weight','0.bias','2.weight','2.bias'):
            self.assertEqual(source['weights'][name],target['weights'][name])
        self.assertEqual(target['sample_count'],8)
        state=torch.random.get_rng_state().clone()
        self.assertEqual(len(self.s.predict(transfer,[[.9],[.1]])),2)
        self.assertTrue(torch.equal(state,torch.random.get_rng_state()))
        self.assertEqual(self.backend.calls,before)
        self.assertFalse(self.e.db.execute('SELECT * FROM m2_active').fetchall())
        # Repeated fit uses the same data-derived seed; request name is not a seed input.
        twin=self.s.fit_M('mfit2',snap)['model_id']
        self.assertEqual(source['weights'],self.s.model(twin)['weights'])

    def test_transfer_rejects_constant_source(self):
        key=self.constant()
        self.e.execute('e','E',[[.5+i/20] for i in range(8)])
        with self.assertRaises(ValueError): self.s.fit_E('bad',self.s.snapshot(),'transfer',key)
        self.assertEqual(self.s.audit()['fits'],1)

    def test_timeout_retains_compute_reservation_and_no_model(self):
        self.e.execute('m','M',[[i/20] for i in range(8)])
        context=MagicMock(); reader=MagicMock(); writer=MagicMock()
        context.Pipe.return_value=(reader,writer); reader.poll.return_value=False
        with patch('src.m2.multiprocessing.get_context',return_value=context):
            result=self.s.fit_M('timeout',self.s.snapshot())
        self.assertEqual(result,dict(status='timeout',model_id=None))
        context.Process.return_value.terminate.assert_called()
        self.assertEqual(self.e.db.execute('SELECT steps FROM m2_fits').fetchone()[0],100)
        self.assertEqual(self.s.fit_M('timeout',self.s.snapshot()),result)

    def test_unknown_real_evaluation_does_not_replay(self):
        def crash(stage):
            if stage=='returned': raise Crash()
        with self.assertRaises(Crash): self.e.execute('q','E',[[.9]],hook=crash)
        before=self.backend.calls
        with self.assertRaises(Unresolved): self.e.resume('q')
        self.assertEqual(before,self.backend.calls)
        self.assertEqual(self.s.diagnostics()['groups']['E']['pending'],1)

    def test_budget_blind_same_history_same_model(self):
        self.backend.constant=-1
        e2,s2=self.make('larger',dict(F=200,M=200,E=200))
        points=[[i/100] for i in range(8)]
        self.e.execute('q','M',points); e2.execute('q','M',points)
        a=self.s.fit_M('f',self.s.snapshot())['model_id']
        b=s2.fit_M('f',s2.snapshot())['model_id']
        self.assertEqual(a,b)
        self.assertEqual(self.e.view(),e2.view())
        self.assertNotEqual(self.e.view(True),e2.view(True))

    def test_old_joint_prediction_not_replaced_by_new_active_model(self):
        self.s.activate(self.constant('M')); self.s.activate(self.constant('E'))
        self.e.execute('m','M',[[.9]])
        self.backend.constant=1
        self.e.execute('more','E',[[.1+i/100] for i in range(8)])
        # Manufacture no policy labels: new neural/constant fit is unnecessary here;
        # deactivate E via trusted fixture DB to exercise missing group forecast.
        with self.e.db: self.e.db.execute("DELETE FROM m2_active WHERE g='E'")
        self.e.execute('e','E',[[.9]])
        self.assertEqual(self.s.diagnostics()['joint']['false_feasible'],1)
        body=self.e.db.execute("SELECT body FROM m2_predictions WHERE request='e'").fetchone()[0]
        self.assertIsNone(json.loads(body)['prediction'])


if __name__=='__main__': unittest.main()
