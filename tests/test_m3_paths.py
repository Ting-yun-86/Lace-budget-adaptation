"""Only synthetic files and mock subprocesses. No Docker, training or dispatch."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import check_m3_gate1 as one, check_m3_gate2 as two, run_m3a


class AcceptancePathTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.sha = '1' * 40
        self.folder = self.repo / 'artifacts/m3/acceptance' / self.sha
        self.gate1 = self.folder / 'gate1.json'
        self.gate2 = self.folder / 'gate2.json'
        (self.repo / 'requirements-m2.txt').write_text('lock')
        configs = self.repo / 'configs/m3'
        configs.mkdir(parents=True)
        (configs / 'example.json').write_text('{}')
        for module in (one, two, run_m3a):
            self.enterContext(patch.object(module, 'ROOT', self.repo))
            self.enterContext(patch.object(module, 'clean_revision', return_value=self.sha))
        for module in (one, two):
            self.enterContext(patch.object(module, 'sys', SimpleNamespace(platform='linux', executable='python')))
        self.enterContext(patch.object(one, 'os', SimpleNamespace(environ={})))
        self.enterContext(patch.object(one, 'subprocess', SimpleNamespace(run=self.fake_regression, STDOUT=-2)))
        self.docker = Mock(return_value=SimpleNamespace(returncode=0, stdout='', stderr=''))
        self.enterContext(patch.object(two, 'subprocess', SimpleNamespace(run=self.docker)))
        self.enterContext(patch('builtins.print'))

    def fake_regression(self, command, cwd, env, stdout, stderr):
        self.assertEqual(cwd, self.repo)
        directory = Path(env['M3_ACCEPTANCE_ARTIFACTS_ROOT'])
        self.assertEqual(directory, self.folder / 'gate1-run/processes')
        stdout.write('simulated regression\nRan 151 tests in 2.00s\n\nOK\n')
        for name in one.INIT:
            path = directory / 'initialization' / name / 'initialization.json'
            path.parent.mkdir(parents=True, exist_ok=False)
            unknown = name in ('dispatched', 'returned')
            one.write_once(path, dict(status='unresolved' if unknown else 'ready',
                                       backend_calls=int(name == 'returned') if unknown else 60,
                                       observations=dict(observations=[] if unknown else [0]*60)))
        cost = {g: dict(settled=0, reserved=0) for g in 'FME'}
        physical = {g: dict(known_backend=0, unknown_backend=0) for g in 'FME'}
        for name, status in one.EXPECTED.items():
            path = directory / name
            path.parent.mkdir(parents=True)
            one.write_once(path, dict(result=dict(status=status, accounting=dict(
                logical=cost, physical=physical)), backend_calls=66 if status == 'completed'
                            else 60 + int('/returned/' in name)))
        return SimpleNamespace(returncode=0)

    def test_full_revision_and_no_skip(self):
        self.assertEqual(one.acceptance_dir(self.repo, self.sha), self.folder)
        for bad in (self.sha[:12], '../registry/m3', 'z'*40):
            with self.assertRaises(ValueError):
                one.acceptance_dir(self.repo, bad)
        with self.assertRaisesRegex(SystemExit, 'Gate 1 evidence'):
            two.main()
        self.docker.assert_not_called()
        self.assertEqual(one.main(), 0)
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha[:12]+'0'*28), [1, 2])
        self.assertFalse((self.repo / 'registry').exists())
        body = self.gate1.read_bytes()
        with self.assertRaisesRegex(SystemExit, 'already exists'):
            one.main()
        with self.assertRaises(FileExistsError):
            one.write_once(self.gate1, {})
        self.assertEqual(body, self.gate1.read_bytes())

    def test_passing_docker_preflight_never_certifies(self):
        self.assertEqual(one.main(), 0)
        self.assertEqual(two.main(), 2)
        self.assertEqual(two.main(), 2)
        self.assertFalse(self.gate2.exists())
        reports = list(self.folder.glob('gate2_preflight_*.json'))
        self.assertEqual(len(reports), 2)
        data = json.loads(reports[0].read_bytes())
        self.assertEqual(data['gate1_sha256'], one.digest(self.gate1))
        self.assertEqual(data['status'], 'blocked')
        self.assertFalse(data['gate3_authorized'])
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [2])
        # Even a renamed preflight with its status flipped must be rejected.
        one.write_once(self.gate2, data | dict(status='passed', gate3_authorized=True))
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [2])

    def test_missing_initialization_and_skips_block_acceptance(self):
        self.assertEqual(one.main(), 0)
        path = self.folder / 'gate1-run/processes/initialization/returned/initialization.json'
        path.write_text('{}')
        self.assertIsNone(one.verified_gate1(self.repo, self.sha))
        log = self.folder / 'gate1-run/tests.log'
        log.write_text('Ran 100 tests in 2.0s\n\nOK (skipped=1)\n')
        with self.assertRaises(ValueError):
            one.test_count(log)

    def test_tampering_and_source_drift(self):
        self.assertEqual(one.main(), 0)
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [2])
        two.clean_revision.side_effect = [self.sha, '2'*40]
        with self.assertRaisesRegex(SystemExit, 'changed'):
            two.main()
        self.assertFalse(list(self.folder.glob('gate2_preflight_*.json')))
        (self.repo / 'configs/m3/example.json').write_text('{"changed":true}')
        self.assertIsNone(one.verified_gate1(self.repo, self.sha))
        (self.repo / 'configs/m3/example.json').write_text('{}')
        (self.folder / 'gate1-run/tests.log').write_text('modified')
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [1, 2])

    def test_gate2_bound_to_gate1_and_no_dispatch(self):
        self.assertEqual(one.main(), 0)
        cert = dict(source_sha=self.sha, kind='gate2_acceptance', status='passed',
                    gate1_sha256=one.digest(self.gate1), gate3_authorized=True)
        for raw in ('{', json.dumps(cert | dict(gate1_sha256='wrong')),
                    json.dumps(cert | dict(source_sha='2'*40)),
                    json.dumps(cert | dict(status='blocked'))):
            self.gate2.write_text(raw)
            self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [2])
        self.gate2.write_text(json.dumps(cert))
        # A string claiming passed and the right parent are insufficient.
        self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [2])
        with patch.object(run_m3a, 'verified_gate2', return_value='3'*64):
            self.assertEqual(run_m3a.missing_gates(self.repo, self.sha), [])
            with patch('scripts.eng_release.start') as start:
                self.assertEqual(run_m3a.main(),0)
                start.assert_not_called()
