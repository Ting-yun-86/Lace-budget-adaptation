import tempfile
import unittest
from pathlib import Path
from src.m1 import Executor,ProblemSpec,Unresolved,Busy,Benchmark

class Crash(BaseException): pass
class Toy:
    safe_to_repeat=True
    spec=ProblemSpec('toy','v1',dimension=1)
    def __init__(self): self.calls=0
    def evaluate(self,g,x):
        self.calls+=1
        return [x[0],1-x[0]] if g=='F' else [-1.0]

class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.backend=Toy(); self.path=Path(self.tmp.name)/'run'
        self.executors=[]; self.addCleanup(lambda:[e.close() for e in self.executors])
    def make(self,budgets=None,path=None,cache=None):
        e=Executor(path or self.path,self.backend,budgets or dict(F=10,M=10,E=10),cache=cache,require_initialization=False)
        self.executors.append(e); return e
    def test_prefix_duplicate_and_boundary(self):
        e=self.make(dict(F=10,M=10,E=2)); e.execute('a','E',[[0]])
        r=e.execute('b','E',[[0],[.1],[.1],[.2],[0]])
        self.assertEqual(len(r['results']),3); self.assertTrue(r['terminal'])
        self.assertEqual(self.backend.calls,2); self.assertEqual(e.accounting()['logical']['E'],dict(settled=2,reserved=0))
    def test_whole_input_validation(self):
        e=self.make()
        with self.assertRaises(ValueError): e.execute('a','M',[[0],[2]])
        self.assertEqual(self.backend.calls,0); self.assertFalse(e.accounting()['attempts'])
    def test_exact_exhaustion_other_group_and_cache(self):
        e=self.make(dict(F=1,M=1,E=1)); self.assertFalse(e.execute('a','E',[[0]])['terminal'])
        self.assertFalse(e.execute('b','E',[[0]])['terminal'])
        self.assertFalse(e.execute('c','M',[[0]])['terminal'])
        self.assertTrue(e.execute('d','E',[[.1]])['terminal'])
    def test_cross_run_cache_charges(self):
        cache={}; e=self.make(cache=cache); e.execute('a','M',[[0]])
        e2=self.make(dict(F=1,M=1,E=1),Path(self.tmp.name)/'two',cache)
        e2.execute('a','M',[[0]])
        self.assertEqual(self.backend.calls,1); self.assertEqual(e2.accounting()['logical']['M']['settled'],1)
        self.assertTrue(e2.execute('b','M',[[.1]])['terminal'])
    def test_receipt_recovery_does_not_call_backend(self):
        e=self.make()
        def crash(stage):
            if stage=='receipt_saved': raise Crash()
        with self.assertRaises(Crash): e.execute('a','M',[[0]],hook=crash)
        self.assertEqual(e.view()['observations'],[])
        e.close(); e=self.make(); e.resume('a')
        self.assertEqual(self.backend.calls,1); self.assertEqual(len(e.view()['observations']),1)
    def test_unknown_blocks_new_id_and_replay(self):
        e=self.make()
        def crash(stage):
            if stage=='returned': raise Crash()
        with self.assertRaises(Crash): e.execute('a','M',[[0]],hook=crash)
        e.close(); e=self.make()
        with self.assertRaises(Unresolved): e.resume('a')
        with self.assertRaises(Unresolved): e.execute('new','E',[[.1]])
        self.assertEqual(self.backend.calls,1); self.assertEqual(e.accounting()['logical']['M']['reserved'],1)
    def test_idempotence_and_payload(self):
        e=self.make(); first=e.execute('a','M',[[0]])
        self.assertEqual(first,e.execute('a','M',[[0]]))
        with self.assertRaises(ValueError): e.execute('a','M',[[.1]])
        self.assertEqual(self.backend.calls,1)
    def test_archive_and_projection(self):
        e=self.make(); e.execute('a','F',[[0],[.1]]); e.execute('b','M',[[0],[.1]])
        self.assertFalse(e.archive()); self.assertNotIn('budget',e.view()); self.assertIn('budget',e.view(True))
        e.execute('c','E',[[0],[.1]])
        self.assertEqual(len(e.archive()),2); self.assertIn('"ticks":12',e.get('first_feasible'))
    def test_exclusive_owner(self):
        self.make()
        with self.assertRaises(Busy): self.make()
    def test_exact_cache_and_version_identity(self):
        e=self.make(); e.execute('a','M',[[0.0],[-0.0],[1e-15]])
        self.assertEqual(self.backend.calls,2); e.close()
        with self.assertRaises(ValueError): self.make(dict(F=9,M=10,E=10))
    def test_initialization(self):
        e=Executor(self.path,self.backend,dict(F=20,M=20,E=20)); self.executors.append(e)
        with self.assertRaises(ValueError): e.execute('bad','M',[[0]])
        e.initialize([[i/20] for i in range(20)])
        self.assertEqual(len(e.view()['observations']),60)
        self.assertEqual(e.accounting()['ticks'],120)

    def test_prepared_and_precommit_recovery(self):
        for i,stage_to_fail in enumerate(('prepared','before_commit')):
            e=self.make(path=Path(self.tmp.name)/str(i))
            def crash(stage):
                if stage==stage_to_fail: raise Crash()
            with self.assertRaises(Crash): e.execute('a','M',[[0],[.1]],hook=crash)
            self.assertEqual(e.audit(),'interrupted')
            e.close(); e=self.make(path=Path(self.tmp.name)/str(i)); e.resume('a')
            self.assertEqual(e.audit(),'consistent')
            self.assertEqual(len(e.view()['observations']),2)

    def test_configured_replay_preserves_unknown_cost(self):
        e=Executor(self.path,self.backend,dict(F=2,M=2,E=2),require_initialization=False,unknown_replay_limit=1); self.executors.append(e)
        def crash(stage):
            if stage=='returned': raise Crash()
        with self.assertRaises(Crash): e.execute('a','M',[[0]],hook=crash)
        e.replay_unknown('a')
        self.assertEqual(self.backend.calls,2)
        self.assertEqual(e.accounting()['logical']['M']['settled'],1)
        self.assertEqual([a['state'] for a in e.accounting()['attempts']],['unknown','receipt_saved'])
        with self.assertRaises(Unresolved): e.replay_unknown('a')

    def test_cache_and_no_cache_policy_equivalence(self):
        cache={}; first=self.make(cache=cache)
        first.execute('a','M',[[0],[.1]])
        other=self.make(path=Path(self.tmp.name)/'cached',cache=cache)
        other.execute('a','M',[[0],[.1]])
        self.assertEqual(first.view(True),other.view(True))

    def test_invalid_backend_is_implementation_error(self):
        e=self.make(); self.backend.evaluate=lambda g,x:[float('nan')]
        with self.assertRaises(ValueError): e.execute('a','M',[[0]])
        self.assertEqual(e.get('status'),'implementation_error')
        with self.assertRaises(Unresolved): e.resume('a')

    def test_snapshot_and_corruption_detection(self):
        e=self.make(); e.execute('a','M',[[0]])
        snapshot=e.export(); self.assertEqual(snapshot['audit'],'consistent')
        with self.assertRaises(ValueError): e.export()
        with e.db: e.db.execute("UPDATE observations SET value='[999]' ")
        with self.assertRaises(ValueError): e.audit()

    def test_no_purchase_after_unresolved_even_if_other_group_free(self):
        e=self.make()
        def crash(stage):
            if stage=='dispatched': raise Crash()
        with self.assertRaises(Crash): e.execute('a','M',[[0]],hook=crash)
        with self.assertRaises(Unresolved): e.execute('b','F',[[0]])
        self.assertEqual(e.export()['audit'],'unresolved')

    def test_last_budget_serialized(self):
        e=self.make(dict(F=1,M=1,E=1)); e.execute('a','M',[[0]])
        r=e.execute('b','M',[[.1]])
        self.assertEqual(r['results'],[]); self.assertEqual(self.backend.calls,1)

    def test_logical_run_cannot_move_to_new_directory(self):
        e=Executor(self.path,self.backend,dict(F=2,M=2,E=2),logical_run_id='task-1',require_initialization=False)
        self.executors.append(e)
        with self.assertRaises(ValueError):
            Executor(Path(self.tmp.name)/'new',self.backend,dict(F=2,M=2,E=2),logical_run_id='task-1',require_initialization=False)

    def test_cache_mode_frozen_on_resume(self):
        e=self.make(); e.close()
        with self.assertRaises(ValueError): self.make(cache={})

class FormulaTests(unittest.TestCase):
    def test_lircmop_zero(self):
        b=Benchmark('LIRCMOP1'); x=[0]*10
        self.assertEqual(b.evaluate('F',x),[0,6])
        self.assertAlmostEqual(b.evaluate('M',x)[0],.255)
        self.assertAlmostEqual(b.evaluate('E',x)[0],20.205)
    def test_mw7_one(self):
        b=Benchmark('MW7'); x=[1]*10
        self.assertEqual(b.evaluate('F',x),[2.125,0])
        self.assertAlmostEqual(b.evaluate('M',x)[0],2.125**2-1.2**2)
        self.assertAlmostEqual(b.evaluate('E',x)[0],1.15**2-2.125**2)
