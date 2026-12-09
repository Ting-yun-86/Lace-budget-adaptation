"""Trusted budget probes; OS-isolated execution remains a separate gate."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from src.m1 import Executor, fingerprint
from src.m2 import Surrogates
from src.m3_runner import Runner
from test_m2 import Backend

class ProbePolicy:
    def initialize(self,spec,obs,budget,rng): return {'i':0}
    def step(self,spec,obs,budget,memory,tools,rng):
        if memory['i']==3: return dict(type='STOP',reason='strategy_stop'),memory
        points=[[rng.random()] for _ in range(4)]
        n=2 if budget is None or budget['E']['total']<300 else 4
        return dict(type='EVALUATE',group='M',points=points[:n]),{'i':memory['i']+1}
    def finalize(self,obs,memory): return []

class BudgetProbeTests(unittest.TestCase):
    def test_same_history_a0_and_affordable_a1(self):
        reports=[]
        with tempfile.TemporaryDirectory() as tmp:
            for aware in (False,True):
                runs=[]
                for budget in (150,300):
                    e=Executor(Path(tmp)/f'{aware}-{budget}',Backend(),dict(F=3600,M=5*budget,E=budget))
                    try:
                        s=Surrogates(e,101); e.initialize([[i/20] for i in range(20)])
                        r=Runner(e,s,{'fixture':'predeclared-2-vs-4-v1'},101,aware)
                        p=ProbePolicy(); r.initialize(p); initial=r.get('checkpoint')
                        while r.step(p): pass
                        r.finalize(p)
                        decisions=[json.loads(b) for (b,) in e.db.execute('SELECT body FROM m3_pending ORDER BY seq')]
                        receipts=[json.loads(b) for (b,) in e.db.execute('SELECT receipt FROM m3_pending ORDER BY seq')]
                        self.assertFalse(any(x.get('terminal') for x in receipts))
                        for d,receipt in zip(decisions[:-1],receipts[:-1]):
                            self.assertEqual(len(d['command']['points']),receipt['executed_count'])
                        runs.append(dict(initial=initial,decisions=decisions,receipts=receipts,accounting=e.accounting()))
                    finally: e.close()
                self.assertEqual(runs[0]['initial']['rng'],runs[1]['initial']['rng'])
                if not aware:
                    self.assertEqual(runs[0]['decisions'],runs[1]['decisions'])
                else:
                    self.assertEqual(len(runs[0]['decisions'][0]['command']['points']),2)
                    self.assertEqual(len(runs[1]['decisions'][0]['command']['points']),4)
                    self.assertEqual(runs[0]['decisions'][0]['command']['points'],runs[1]['decisions'][0]['command']['points'][:2])
                reports.append(dict(aware=aware,runs=runs))
        root=os.environ.get('M3_ACCEPTANCE_ARTIFACTS_ROOT')
        if root:
            path=Path(root)/'budget-probes.json'; path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(reports,indent=2)+'\n')
