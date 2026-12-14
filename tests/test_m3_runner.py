import json
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

class RunnerProcessTests(unittest.TestCase):
    def temporary(self):
        root=os.environ.get('M3_ACCEPTANCE_ARTIFACTS_ROOT')
        if not root: return tempfile.TemporaryDirectory()
        path=Path(root)/self._testMethodName
        path.mkdir(parents=True,exist_ok=False)
        return contextlib.nullcontext(str(path))

    def worker(self,path,*args):
        return subprocess.run([sys.executable,str(ROOT/'scripts/m3_fixture_worker.py'),str(path),*args],
            capture_output=True,text=True,start_new_session=True,env=dict(os.environ,OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONHASHSEED='0'),timeout=120)

    def test_process_crashes_recover_without_duplicate_operations(self):
        with self.temporary() as tmp:
            tmp=Path(tmp)
            baseline=self.worker(tmp/'baseline')
            self.assertEqual(baseline.returncode,0,baseline.stderr)
            expected=json.loads((tmp/'baseline/summary.json').read_text())
            cases=[('before_decision_saved',7),('decision_saved',7),('prepared',7),('receipt_saved',7),
                   ('before_commit',7),('service_committed',7),('before_checkpoint',7),
                   ('after_commit',2),('after_commit',10),('service_committed',1)]
            for i,(fault,seq) in enumerate(cases):
                with self.subTest(fault=fault,seq=seq):
                    path=tmp/f'case-{i}'
                    first=self.worker(path,'--fault',fault,'--seq',str(seq))
                    self.assertEqual(first.returncode,73,first.stderr)
                    second=self.worker(path)
                    self.assertEqual(second.returncode,0,second.stderr)
                    result=json.loads((path/'summary.json').read_text())
                    self.assertEqual(result['backend_calls'],66)
                    self.assertEqual(result['commands'],expected['commands'])
                    self.assertEqual(result['result']['accounting'],expected['result']['accounting'])
                    self.assertEqual(result['checkpoint']['rng'],expected['checkpoint']['rng'])
                    self.assertEqual(result['checkpoint']['memory'],expected['checkpoint']['memory'])
                    self.assertEqual(result['audit']['fits'],3)

    def test_unknown_result_stops_without_retry_or_zero_score(self):
        with self.temporary() as tmp:
            for fault in ('dispatched','returned'):
                path=Path(tmp)/fault
                first=self.worker(path,'--fault',fault)
                self.assertEqual(first.returncode,73,first.stderr)
                before=len((path/'backend_calls.jsonl').read_text().splitlines())
                resumed=self.worker(path)
                self.assertEqual(resumed.returncode,0,resumed.stderr)
                result=json.loads((path/'summary.json').read_text())
                self.assertEqual(result['backend_calls'],before)
                self.assertEqual(result['result']['status'],'unresolved')
                self.assertIsNone(result['result']['raw_hv'])
                self.assertEqual(result['checkpoint']['seq'],6)
                self.assertEqual(result['result']['accounting']['physical']['F']['unknown_backend'],1)

    def test_training_process_group_interruption_preserves_reservation(self):
        with self.temporary() as tmp:
            for fault in ('training_reserved','worker_started'):
                path=Path(tmp)/fault
                first=self.worker(path,'--fault',fault)
                self.assertEqual(first.returncode,73 if os.name=='nt' else -9,first.stderr)
                second=self.worker(path)
                self.assertEqual(second.returncode,0,second.stderr)
                result=json.loads((path/'summary.json').read_text())
                self.assertEqual(result['result']['status'],'unresolved')
                self.assertTrue(result['audit']['training_pending'])
                self.assertEqual(result['audit']['fits'],1)
                self.assertEqual(result['checkpoint']['seq'],0)
                import sqlite3
                with contextlib.closing(sqlite3.connect(path/'ledger.sqlite')) as db:
                    self.assertEqual(db.execute('SELECT seconds,steps FROM m2_fits').fetchone(),(120.,100))

    @unittest.skipUnless(os.environ.get('M3_TEST_ISOLATED')=='1','isolated acceptance explicitly enabled')
    def test_isolated_full_chain_and_receipt_recovery(self):
        with self.temporary() as tmp:
            path=Path(tmp)/'isolated'
            first=self.worker(path,'--isolated','--fault','service_committed')
            self.assertEqual(first.returncode,73,first.stderr)
            second=self.worker(path,'--isolated')
            self.assertEqual(second.returncode,0,second.stderr)
            result=json.loads((path/'summary.json').read_text())
            self.assertEqual(result['result']['status'],'completed')
            self.assertEqual(result['backend_calls'],66)
            self.assertEqual(result['audit']['fits'],3)
            self.assertEqual(result['checkpoint']['state'],'SEALED_COMPLETED')
