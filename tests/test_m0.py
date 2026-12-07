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

    def test_history_reference(self):
        self.data['problems'][0]['history_evidence_ids']=['missing']
        with self.assertRaises(ValueError): self.check()

    def test_m1_requires_structure(self):
        self.data['problems'][0].update(m1_candidate=True,objectives=3)
        with self.assertRaises(ValueError): self.check()

    def test_saved_run_checks(self):
        data=json.loads((ROOT/'registry/m0/raw_checks.json').read_text(encoding='utf-8'))
        self.assertEqual(len(data['repair']),132)
        self.assertTrue(all(r['fingerprint_matches'] and r['evidence_hash_matches'] and r['status']=='valid' for r in data['repair']))
        self.assertEqual(len(data['eoh_preparation']),24)
        self.assertTrue(all(r['identity_matches'] and r['fe_matches'] for r in data['eoh_preparation']))
        self.assertEqual(data['archive']['index_rows'],1021)
        self.assertFalse(data['archive']['missing'] or data['archive']['mismatch'])
