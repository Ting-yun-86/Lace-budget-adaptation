"""File-preserving checks on synthetic byte streams only."""
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

from scripts.graded_storage import CHUNK, measure


class StorageTests(TestCase):
    def test_reversible_multichunk_and_corrupt_digest(self):
        with TemporaryDirectory() as d:
            p=Path(d).resolve()/'dummy.sqlite'
            raw=b'abc'*CHUNK+b'abcdef'
            p.write_bytes(raw)
            digest=sha256(raw).hexdigest()
            size,packed=measure(p,digest)
            self.assertEqual(size,len(raw))
            self.assertTrue(0<packed<size)
            with self.assertRaisesRegex(ValueError,'roundtrip'):
                measure(p,'0'*64)
            self.assertEqual(list(p.parent.iterdir()),[p])
            self.assertEqual(p.read_bytes(),raw)

    def test_reject_open_or_empty_file(self):
        with TemporaryDirectory() as d:
            p=Path(d).resolve()/'dummy.sqlite'
            p.write_bytes(b'')
            with self.assertRaisesRegex(ValueError,'roundtrip'):
                measure(p,sha256(b'').hexdigest())
            p.write_bytes(b'one')
            p.with_suffix('.sqlite-wal').write_bytes(b'not closed')
            with self.assertRaisesRegex(ValueError,'ledger_not_closed'):
                measure(p,sha256(b'one').hexdigest())
