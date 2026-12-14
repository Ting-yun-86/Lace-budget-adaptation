"""Query sealed SQLite ledgers without initializing a run or writing to them."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from scripts.engine_audit import file_digest, require
from src.m1 import Executor, ProblemSpec
from src.m2 import Surrogates
from src.m3_runner import read_record


class _ReadOnlyExecutor(Executor):
    def __init__(self, connection, folder):
        self.db = connection
        self.directory = folder
        ident = json.loads(self.get('identity'))
        self.spec = ProblemSpec(**ident['spec'])
        self.budgets = ident['budgets']
        require(not ident['cache_enabled'] and ident['unknown_replay_limit']==0, 'unexpected_modes')


class _ReadOnlyModels(Surrogates):
    def __init__(self, engine):
        self.e, self.db = engine, engine.db
        self.seed = json.loads(engine.get('m2_identity'))['seed']


@contextmanager
def open_sealed(directory, expected_hash=None):
    folder = Path(directory).resolve()
    file = folder/'ledger.sqlite'
    require(not file.is_symlink() and file.is_file(), 'missing_ledger')
    if expected_hash is not None:
        require(file_digest(file)==expected_hash, 'ledger_hash')
    wal = file.with_suffix('.sqlite-wal')
    require(not wal.exists() or wal.stat().st_size==0, 'unclosed_ledger')
    connection = sqlite3.connect(file.as_uri()+'?mode=ro&immutable=1',uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA trusted_schema=OFF')
        cp = read_record(connection,'checkpoint')
        require(cp['state']=='SEALED_COMPLETED' and read_record(connection,'fault') is None,
                'unsealed')
        e = _ReadOnlyExecutor(connection,folder)
        yield e, _ReadOnlyModels(e), read_record(connection,'result')
    finally:
        connection.close()
