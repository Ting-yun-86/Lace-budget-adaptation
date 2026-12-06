import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('trace', Path(__file__).resolve().parents[1] / 'scripts/trace_run.py')
trace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trace)


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for args in [('init',), ('config', 'user.name', 'Test'), ('config', 'user.email', 'test@example.invalid')]:
            subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True)
        (self.root / 'config.json').write_text('{"budget": 10}', encoding='utf-8')
        trace.git(self.root, 'add', 'config.json')
        trace.git(self.root, 'commit', '-m', 'fixture')

    def test_links_and_seals_result(self):
        commit = trace.git(self.root, 'rev-parse', 'HEAD')
        run = trace.start(self.root, 'config.json', 17)
        directory = self.root / 'runs' / run
        (directory / 'result.json').write_text('{"hv": 0}', encoding='utf-8')
        trace.seal(self.root, run, 'completed')
        manifest = json.loads((directory / 'manifest.json').read_text())
        self.assertEqual(manifest['code_commit'], commit)
        self.assertEqual(manifest['seed'], 17)
        self.assertEqual(manifest['files']['result.json'], trace.digest(directory / 'result.json'))
        with self.assertRaises(ValueError):
            trace.seal(self.root, run, 'completed')

    def test_dirty_source_rejected(self):
        (self.root / 'config.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            trace.start(self.root, 'config.json', 1)

    def test_changed_snapshot_rejected(self):
        run = trace.start(self.root, 'config.json', 1)
        (self.root / 'runs' / run / 'config.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            trace.seal(self.root, run, 'unresolved')

    def test_path_escape_rejected(self):
        with self.assertRaises(ValueError):
            trace.seal(self.root, '..', 'completed')


if __name__ == '__main__':
    unittest.main()
