"""Fail-closed checks for the measured Linux profile and budget controls."""
from copy import deepcopy
from pathlib import Path
import unittest

from scripts import certify_m3 as cert
from scripts import m3_profile as p
from src.m3_isolated import BOOTSTRAP, LIMITS, isolated_command


def panel():
    control = []
    for access in ['A0','A1']:
        for cap in cert.CAPS:
            width = 4 if access=='A1' and cap>=300 else 2
            first = dict(type='EVALUATE',group='M',points=[[j/10] for j in range(width)])
            q = dict(command=first, memory_next={'n':1})
            methods = [q] + [dict(i=i) for i in range(1,7 if access=='A1' else (9 if cap==150 else 10))]
            receipts = [dict(executed_count=width)] + [{} for _ in methods[1:]]
            if access=='A0':
                receipts[8] = dict(terminal=cap==150, executed_count=22 if cap==150 else 53)
            control.append(dict(access=access,cap=cap,initial='same',actions=methods,
                                receipts=receipts, prediction=[1], transport=[], cost={}))
    return control


class Certification(unittest.TestCase):
    def test_denials_and_profile_bootstrap(self):
        source = (cert.ROOT/'configs/m3/budget_probe.py').read_text()
        self.assertEqual(cert.check_language(source),{k:list(cert.DENIED) for k in cert.ENTRIES})
        compile(BOOTSTRAP,'entry','exec')
        compile(LIMITS+p.MEASURE,'profile','exec')
        self.assertEqual(isolated_command('x', BOOTSTRAP)[:-1],
                         isolated_command('x', LIMITS+p.MEASURE)[:-1])
        with self.assertRaises(ValueError):
            p.validate({})
        self.assertEqual(cert.check_hv(),dict(analytic=3,rejected=3))

    def test_probe_counterexamples(self):
        rows = panel()
        self.assertEqual(cert.budget_checks(rows)['a1_uncut_first_width'],[2,4,4])
        for i,key,mut in [(1,'prediction',[9]),(4,'initial','different'),(5,'cap',300)]:
            bad=deepcopy(rows)
            bad[i][key]=mut
            with self.assertRaises(ValueError):
                cert.budget_checks(bad)
        bad=deepcopy(rows)
        bad[1]['actions'][0]['memory_next']['n']=7
        with self.assertRaises(ValueError):
            cert.budget_checks(bad)
        bad=deepcopy(rows)
        bad[3]['receipts'][0]['terminal']=True
        with self.assertRaises(ValueError):
            cert.budget_checks(bad)

    def test_wrong_platform_and_threads(self):
        good = dict(system='Linux', arch='x86_64', python='3.14.10', torch='2.10.0+cpu',
                    threads=dict(OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', PYTHONHASHSEED='0'))
        cert.check_environment(good)
        for key in good:
            with self.assertRaises(ValueError):
                cert.check_environment(good|{key:None})
