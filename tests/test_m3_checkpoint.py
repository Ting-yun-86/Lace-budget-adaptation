import json
from pathlib import Path
import tempfile
import unittest
from src.m1 import Executor
from src.m2 import Surrogates
from src.m3_runner import Runner
from src.m3_compute import Compute
from test_m2 import Backend

class CheckpointTests(unittest.TestCase):
    def test_tampered_memory_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=100,M=100,E=100),require_initialization=False)
            try:
                r=Runner(e,Surrogates(e),{'source':'test'},101)
                body=json.loads(e.db.execute("SELECT body FROM m3_run WHERE k='checkpoint'").fetchone()[0])
                body['payload']['seq']=99
                with e.db: e.db.execute("UPDATE m3_run SET body=? WHERE k='checkpoint'",(json.dumps(body),))
                with self.assertRaises(ValueError): r.get('checkpoint')
            finally: e.close()

    def test_unknown_compute_reservation_survives_reopen(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'compute.sqlite'
            db=sqlite3.connect(path); c=Compute(db)
            c.begin('policy','decision-1'); db.close()
            db=sqlite3.connect(path)
            try:
                rows=Compute(db).snapshot()
                self.assertEqual(rows[0][3:], [2.,None,'reserved'])
                from src.m1 import Unresolved
                c=Compute(db); c.begin('prediction','1:1')
                with self.assertRaises(Unresolved): c.begin('prediction','1:2')
            finally: db.close()

    def test_resource_mutation_without_pending_rejected(self):
        from src.m3_fixture import Controller
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=100,M=100,E=100),require_initialization=False)
            try:
                s=Surrogates(e); r=Runner(e,s,{'source':'test'},101)
                r.initialize(Controller())
                e.execute('unauthorized-side-effect','M',[[.1]])
                with self.assertRaisesRegex(ValueError,'resource_mismatch'): r.step(Controller())
            finally: e.close()

    def test_staged_memory_mutation_rejected(self):
        from src.m3_fixture import Controller
        class Crash(BaseException): pass
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=100,M=100,E=100),require_initialization=False)
            try:
                s=Surrogates(e); r=Runner(e,s,{'source':'test'},101); r.initialize(Controller())
                def hook(stage):
                    if stage=='decision_saved': raise Crash()
                with self.assertRaises(Crash): r.step(Controller(),hook)
                row=e.db.execute('SELECT body FROM m3_pending WHERE seq=1').fetchone()[0]
                body=json.loads(row); body['memory_next']={'forged':True}
                with e.db: e.db.execute('UPDATE m3_pending SET body=? WHERE seq=1',(json.dumps(body),))
                with self.assertRaisesRegex(ValueError,'decision_integrity'): r.step(Controller())
                self.assertEqual(s.audit()['fits'],0)
            finally: e.close()

    def test_candidate_failure_and_integrity_failure_are_distinct(self):
        from src.m3_fixture import Controller
        class Invalid(Controller):
            def step(self,*args): return {'type':'HACK'},{}
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ('candidate','integrity'):
                e=Executor(Path(tmp)/mode,Backend(),dict(F=100,M=100,E=100),require_initialization=False)
                try:
                    s=Surrogates(e); r=Runner(e,s,{'source':'test'},101)
                    policy=Invalid() if mode=='candidate' else Controller()
                    r.initialize(policy)
                    if mode=='integrity': e.execute('outside','M',[[.1]])
                    out=r.run(policy)
                    self.assertEqual(out['status'],'algorithm_failed' if mode=='candidate' else 'implementation_error')
                    self.assertEqual(out['U'],0 if mode=='candidate' else None)
                    self.assertIsNone(out['raw_hv'])
                    self.assertEqual(r.run(policy),out)
                finally: e.close()
