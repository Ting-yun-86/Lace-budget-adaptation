import tempfile
import unittest
from pathlib import Path
from src.m1 import Executor,ProblemSpec
from src.m3_contracts import command,json_memory
from src.m3_views import Views
from src.m3_metrics import hypervolume,certified_hv


class Backend:
    spec=ProblemSpec('private-name','private-implementation',dimension=1)
    def evaluate(self,g,x): return [x[0],1-x[0]] if g=='F' else [-1.]


class ContractsTests(unittest.TestCase):
    def test_memory(self):
        original={'x':[1,.5,None]}; copied=json_memory(original)
        copied['x'][0]=2; self.assertEqual(original['x'][0],1)
        for bad in (float('nan'),2**54,{1:2},object(),{'x':'a'*1048576}):
            with self.assertRaises(ValueError): json_memory(bad)
        deep=[]
        for _ in range(34): deep=[deep]
        with self.assertRaises(ValueError): json_memory(deep)

    def test_command_validation(self):
        spec=Backend.spec
        good=dict(type='EVALUATE',group='M',points=[[0],[1]])
        self.assertEqual(command(good,spec)['points'],[[0.],[1.]])
        for bad in (dict(good,request='override'),dict(good,points=[]),dict(good,points=[[True]]),
                    dict(good,points=[[.1],[2]]),dict(good,points=[[0]]*65)):
            with self.assertRaises(ValueError): command(bad,spec)

    def test_hv(self):
        self.assertEqual(hypervolume([], [2,2]),0)
        self.assertEqual(hypervolume([[1,1]], [2,2]),1)
        self.assertEqual(hypervolume([[.5,1.5],[1.5,.5]], [2,2]),1.25)
        self.assertEqual(hypervolume([[1,1],[1,1],[1.5,1.5],[3,0]], [2,2]),1)
        with self.assertRaises(ValueError): hypervolume([[float('nan'),0]],[2,2])

    def test_projection_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            executors=[]
            try:
                views=[]
                for n in (10,20):
                    e=Executor(Path(tmp)/str(n),Backend(),dict(F=n,M=n,E=n),require_initialization=False)
                    executors.append(e); v=Views(e)
                    e.execute('q','M',[[.5]])
                    views.append(v)
                self.assertEqual(views[0].project(),views[1].project())
                self.assertNotEqual(views[0].project(True),views[1].project(True))
                a=views[0].alias('model','walltime-hash-one')
                b=views[1].alias('model','walltime-hash-two')
                self.assertEqual(a,b)
                self.assertEqual(a,views[0].alias('model','walltime-hash-one'))
                self.assertEqual(views[0].resolve('model',a),'walltime-hash-one')
                with self.assertRaises(ValueError): views[0].resolve('model','forged')
                self.assertEqual(certified_hv(executors[0],[2,2]),0)
            finally:
                for e in executors: e.close()
