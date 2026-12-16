import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from scripts import graded_panel as panel
from scripts.graded_cell import BUDGETS, host_stamp, identity
from src.m1 import fingerprint


class PilotDispatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg,cls.protocol=panel.inputs()
        cls.tasks=panel.pilot_matrix(cls.protocol)

    def test_original_matrix_and_rotation(self):
        self.assertEqual(len(self.tasks),32)
        self.assertEqual(Counter(t['group'] for t in self.tasks.values()),
                         dict.fromkeys(['G00','G01','G10','G11'],8))
        self.assertEqual(len({(t['problem'],t['seed'],t['group']) for t in self.tasks.values()}),32)
        self.assertEqual(len({t['controller'] for t in self.tasks.values()}),16)
        self.assertEqual(sum(t['budgets']['M'] for t in self.tasks.values()),48000)
        self.assertEqual(sum(t['budgets']['E'] for t in self.tasks.values()),9600)
        for i in range(4):
            groups=[t['group'] for t in list(self.tasks.values())[i::4]]
            self.assertEqual(len(set(groups)),4)
        self.assertTrue(all(t['budgets']==BUDGETS for t in self.tasks.values()))
        self.assertEqual(self.cfg['max_generation_requests'],0)
        self.assertFalse(self.cfg['allow_rehearsal'])

    def test_wrong_execution_roles_budgets_and_task_mapping(self):
        task=self.tasks['PIL-01']
        policy=panel.controller(task,self.protocol)
        r=dict(roles=['PIL'],protocol_sha256=self.cfg['protocol_sha256'],formal_sample=False)
        a=identity(r,task,policy)
        self.assertNotEqual(a,identity(r,self.tasks['PIL-02'],
                                        panel.controller(self.tasks['PIL-02'],self.protocol)))
        for change in [dict(seed=0),dict(group='G01'),dict(controller=''),dict(role='development'),
                       dict(problem='mixed'),dict(budgets=dict(F=3600,M=1500,E=301))]:
            with self.assertRaises(ValueError):
                identity(r,task|change,policy)
        for change in [dict(formal_sample=True),dict(roles=['development']),dict(protocol_sha256='')]:
            with self.assertRaises(ValueError):
                identity(r|change,task,policy)
        self.assertIn('src/m1.py',host_stamp()['implementation'])

    def test_original_issued_schedule_cannot_rerun(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(panel,'PANEL',Path(tmp).resolve()):
            with self.assertRaisesRegex(ValueError,'existing_pilot'):
                panel.issue(self.cfg,self.tasks)
            with self.assertRaises(FileNotFoundError):
                panel.issued(self.cfg,self.tasks,executing=False)
            self.assertEqual(panel.pending({},self.tasks,self.protocol),list(self.tasks))
            (panel.PANEL/'PIL-01').mkdir()
            with self.assertRaisesRegex(ValueError,'unfinished_cell_PIL-01'):
                panel.pending({},self.tasks,self.protocol)

    def test_missing_private_evidence_stops_before_release(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(
                panel,'acceptance_dir',return_value=Path(tmp)),patch.object(panel,'read_engineering') as call:
            with self.assertRaises(FileNotFoundError):
                panel.verify_eng(self.cfg['requires_verified_ENG'])
            call.assert_not_called()

    def test_no_partial_clearing(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(
                panel,'PANEL',Path(tmp)),patch.object(panel,'issued',return_value={}):
            with self.assertRaisesRegex(ValueError,'pilot_incomplete'):
                panel.certified_panel(self.cfg,self.tasks,self.protocol,deep=True)
        for limit,workers in [(33,1),(1,4),(1,0),(0,1)]:
            with self.assertRaisesRegex(ValueError,'capacity'):
                panel.execute(self.cfg,self.tasks,self.protocol,limit,workers)

    def test_effect_of_changed_parameters(self):
        altered=self.protocol|{'revision':'deviated'}
        self.assertNotEqual(fingerprint(self.tasks),fingerprint(panel.pilot_matrix(altered)))
        self.assertEqual(self.tasks['PIL-01']['controller'],self.tasks['PIL-20']['controller'])
