import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.check_m3_gate1 import verdict
from scripts.run_m3a import missing_gates


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).resolve().parents[1] / 'registry/m3/gate1_f7be99e499d5.json'
        data = json.loads(fixture.read_bytes())
        self.observed = {x['path'].split('/processes/')[1]: x['status'] for x in data['cases']}

    def test_retained_case_contract(self):
        self.assertEqual(verdict(0, self.observed), ('passed', 0, []))
        self.assertEqual(verdict(1, self.observed)[:2], ('failed', 1))

    def test_count_only_or_successful_exit_is_insufficient(self):
        key = next(iter(self.observed))
        del self.observed[key]
        self.assertEqual(verdict(0, self.observed), ('failed', 1, [key]))
        self.assertEqual(verdict(0, self.observed | {'wrong': 'completed'})[:2], ('failed', 1))
        self.assertEqual(verdict(0, self.observed | {key: 'algorithm_failed'})[:2], ('failed', 1))

    def test_historical_and_unbound_evidence_are_not_acceptance(self):
        sha = '1' * 40
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            payload = json.dumps(dict(status='passed', source_sha=sha))
            (path / 'gate2_linux.json').write_text(payload)
            (path / 'gate2_preflight.json').write_text(payload)
            one = path / f'gate1_{sha[:12]}.json'
            one.write_text(payload.replace(sha, sha[:12] + '0' * 28))
            self.assertEqual(missing_gates(path, sha), [1, 2])
            one.write_text(payload)
            folder = path / 'artifacts/m3/acceptance' / sha
            folder.mkdir(parents=True)
            (folder / 'gate1.json').write_text(payload)
            (folder / 'gate2.json').write_text(payload)
            self.assertEqual(missing_gates(path, sha), [1, 2])
