import contextlib,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class InitializationProcessTests(unittest.TestCase):
    def test_initialization_windows(self):
        root=os.environ.get('M3_ACCEPTANCE_ARTIFACTS_ROOT')
        manager=(contextlib.nullcontext(Path(root)/'initialization') if root
                 else tempfile.TemporaryDirectory())
        with manager as tmp:
            for fault in ('prepared','dispatched','returned','receipt_saved','before_commit','before_initialize_checkpoint','after_initialize_checkpoint'):
                with self.subTest(fault=fault):
                    path=Path(tmp)/fault
                    cmd=[sys.executable,str(ROOT/'scripts/m3_initialization_worker.py'),str(path)]
                    a=subprocess.run(cmd+['--fault',fault],capture_output=True,text=True,timeout=20)
                    self.assertEqual(a.returncode,73,a.stderr)
                    b=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
                    self.assertEqual(b.returncode,0,b.stderr)
                    out=json.loads((path/'initialization.json').read_text())
                    if fault in ('dispatched','returned'):
                        self.assertEqual(out['status'],'unresolved')
                        self.assertEqual(out['observations'],{'observations':[]})
                        self.assertEqual(out['backend_calls'],int(fault=='returned'))
                    else:
                        self.assertEqual(out['status'],'ready')
                        self.assertEqual(out['backend_calls'],60)
                        self.assertEqual(len(out['observations']['observations']),60)
