import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('validator',ROOT/'scripts/validate_m0.py')
validator=importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)

class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.data={n:json.loads((ROOT/'registry/m0'/f'{n}.json').read_text(encoding='utf-8')) for n in ('sources','evidence','problems','events')}

    def check(self):
        for n,v in self.data.items():
            (self.root/f'{n}.json').write_text(json.dumps(v),encoding='utf-8')
        return validator.validate(self.root)

    def test_registry(self):
        self.assertTrue(self.check())

    def test_duplicate(self):
        self.data['problems'].append(copy.deepcopy(self.data['problems'][0]))
        with self.assertRaises(ValueError): self.check()

    def test_missing_evidence(self):
        self.data['events'][0]['evidence_ids']=['nonexistent']
        with self.assertRaises(ValueError): self.check()

    def test_unseen_claim(self):
        self.data['problems'][0]['unseen_eligible']=True
        with self.assertRaises(ValueError): self.check()

    def test_source_reference(self):
        self.data['evidence'][0]['source_id']='missing'
        with self.assertRaises(ValueError): self.check()
