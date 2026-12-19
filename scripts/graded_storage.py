"""Measure closed rehearsal ledgers without creating or retaining an archive.

Run in a separate process. It requires a complete local rehearsal and Python
3.14 with compression.zstd. This is a capacity check, not a backup mechanism.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from scripts.graded_public import need

CHUNK = 1024*1024


def measure(path, expected):
    from compression import zstd
    path = Path(path)
    need(path.is_file() and not path.is_symlink() and path.resolve()==path,'source')
    wal=path.with_suffix(path.suffix+'-wal')
    need(not wal.exists() or wal.stat().st_size==0,'ledger_not_closed')
    compress=zstd.ZstdCompressor(level=3)
    decompress=zstd.ZstdDecompressor()
    original,restored=sha256(),sha256()
    total=verified=compressed=0

    def feed(frame):
        nonlocal verified,compressed
        if frame:
            restored_chunk=decompress.decompress(frame)
            restored.update(restored_chunk)
            verified+=len(restored_chunk)
            compressed+=len(frame)

    with path.open('rb') as f:
        for block in iter(lambda:f.read(CHUNK),b''):
            total+=len(block)
            original.update(block)
            feed(compress.compress(block))
    feed(compress.flush())
    need(decompress.eof and not decompress.unused_data and 0<total==verified==path.stat().st_size
         and original.hexdigest()==restored.hexdigest()==expected,'roundtrip')
    return total,compressed


def inspect_rehearsal():
    from compression import zstd
    from scripts.rehearsal_neighborhood import HOME, frozen_inputs
    from scripts.rehearsal_diagnostics import verify
    from src.m1 import fingerprint
    check=verify()
    release,seals,_=frozen_inputs()
    expected=fingerprint(release)
    total=compressed=0
    need(len(seals)==88 and len({s['ledger_sha256'] for s in seals.values()})==88,'incomplete')
    for key,seal in seals.items():
        need(key==seal['task_id'] and seal['release_sha256']==expected,'seal_changed')
        raw,packed=measure(HOME/key/'ledger.sqlite',seal['ledger_sha256'])
        total+=raw
        compressed+=packed
    return dict(mode='memory_only',sealed=len(seals),raw_bytes=total,zstd_bytes=compressed,
                library=zstd.zstd_version,level=3,chunk=CHUNK,
                decision_sha256=check['decision_sha256'],persistent_archives=0)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-replay',action='store_true',required=True)
    parser.parse_args()
    print(json.dumps(inspect_rehearsal()))
