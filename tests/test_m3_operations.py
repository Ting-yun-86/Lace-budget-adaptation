import tempfile
import unittest
from pathlib import Path
from src.m1 import Executor,Unresolved
from src.m2 import Surrogates
from src.m3_operations import Operations
from test_m3_contracts import Backend


class Crash(BaseException): pass


class OperationTests(unittest.TestCase):
    def test_stop_recovery_and_staged_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
            try:
                o=Operations(e,Surrogates(e))
                o.stage(1,dict(operation_id='stop-1',command=dict(type='STOP',reason='strategy_stop'),memory_next={'done':True},rng_next=[1]))
                self.assertEqual(e.db.execute('SELECT count(*) FROM m3_checkpoints').fetchone()[0],0)
                with self.assertRaises(Unresolved): o.advance_short(1,'stop-1')
                def crash(stage):
                    if stage=='after_commit': raise Crash()
                with self.assertRaises(Crash): o.short('stop-1','STOP','strategy_stop',crash)
                count=e.db.execute('SELECT count(*) FROM events').fetchone()[0]
                self.assertEqual(o.short('stop-1','STOP','strategy_stop'),dict(status='stopped'))
                self.assertEqual(count,e.db.execute('SELECT count(*) FROM events').fetchone()[0])
                o.advance_short(1,'stop-1'); o.advance_short(1,'stop-1')
                self.assertEqual(e.db.execute('SELECT count(*) FROM m3_checkpoints').fetchone()[0],1)
                with self.assertRaises(ValueError): o.short('stop-1','STOP','converged')
            finally: e.close()

    def test_short_transaction_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            e=Executor(Path(tmp)/'run',Backend(),dict(F=10,M=10,E=10),require_initialization=False)
            try:
                o=Operations(e,Surrogates(e))
                def crash(stage): raise Crash()
                with self.assertRaises(Crash): o.short('stop','STOP','converged',crash)
                self.assertEqual(e.get('status'),'running')
                self.assertEqual(e.db.execute('SELECT count(*) FROM m3_receipts').fetchone()[0],0)
            finally: e.close()
