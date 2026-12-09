import tempfile
import unittest
from pathlib import Path
from src.m1 import Executor, Unresolved
from src.m2 import Surrogates
from src.m3_metrics import replay, hypervolume, feedback
from src.m3_operations import Operations
from test_m2 import Backend

class AcceptanceTests(unittest.TestCase):
    def test_resource_refusal_durable_and_payload_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
            try:
                s=Surrogates(e); snap=s.snapshot()
                for i in range(40): s.fit_M(str(i),snap)
                self.assertEqual(s.fit_M('refused',snap)['status'],'resource_limit')
                e.close()
                e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
                s=Surrogates(e)
                self.assertEqual(s.fit_M('refused',snap)['status'],'resource_limit')
                self.assertEqual(s.audit()['fits'],40)
                with self.assertRaises(ValueError): s.fit_E('refused',snap)
            finally: e.close()

    def test_wrong_short_receipt_cannot_advance(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
            try:
                o=Operations(e,Surrogates(e))
                o.stage(1,dict(operation_id='stop',command=dict(type='STOP',reason='converged'),memory_next={},rng_next=[]))
                o.short('stop','STOP','strategy_stop')
                with self.assertRaises(ValueError): o.advance_short(1,'stop')
                self.assertEqual(e.db.execute('SELECT count(*) FROM m3_checkpoints').fetchone()[0],0)
            finally: e.close()

    def test_metric_replay_same_cost_f_and_feedback(self):
        self.assertEqual(hypervolume([], [2,2]),0)
        self.assertEqual(hypervolume([[1,1]], [2,2]),1)
        self.assertEqual(hypervolume([[.5,1.5],[1.5,.5],[1.5,.5],[1.8,1.8],[3,0]],[2,2]),1.25)
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
            try:
                s=Surrogates(e)
                for g in 'MEF': e.execute(g,g,[[.2]])
                e.stop(); result=replay(e)
                self.assertEqual(result['events'][-2]['C'],result['events'][-1]['C'])
                self.assertEqual(result['events'][-2]['HV'],0)
                self.assertGreater(result['events'][-1]['HV'],0)
                self.assertEqual(set(feedback(e,s,'F0')),{'final_hv'})
                self.assertEqual(result['checkpoints'][-1]['HV'],result['final_hv'])
            finally: e.close()
