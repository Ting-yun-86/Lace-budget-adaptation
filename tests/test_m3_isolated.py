import os,random,unittest
from pathlib import Path
from src.m3_isolated import IsolatedPolicy,validate_source
ROOT=Path(__file__).resolve().parents[1]
class SourceBoundaryTests(unittest.TestCase):
    def test_forbidden_access(self):
        source=(ROOT/'configs/m3/controller.py').read_text()
        for bad in ('import os','open("/etc/passwd")','eval("1")','x=().__class__','import ctypes','import time','import random','globals()'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError): validate_source(bad+'\n'+source)

@unittest.skipUnless(os.environ.get('M3_TEST_ISOLATED')=='1','OS backend acceptance explicitly enabled')
class IsolatedLifecycleTests(unittest.TestCase):
    def test_fresh_entries_and_rng(self):
        source='''state = []
def initialize(spec, observations, budget, rng):
    state.append(1)
    return {"n": len(state), "x": rng.random()}
def step(spec, observations, budget, memory, tools, rng):
    return {"type":"STOP","reason":"strategy_stop"}, {"n":len(state)}
def finalize(observations,memory):
    return []
'''
        p=IsolatedPolicy(source); rng=random.Random(101); expected=random.Random(101)
        result=p.initialize({},[],None,rng)
        self.assertEqual(result,dict(n=1,x=expected.random()))
        self.assertEqual(rng.getstate(),expected.getstate())
        command,memory=p.step({},[],None,result,None,rng)
        self.assertEqual(memory,{'n':0})
        self.assertEqual(p.finalize([],memory),[])
