"""Verify a GitHub artifact and restore its authenticated, non-public evidence.

ZIP and CMS checksums are independently obtained from the same-revision Actions
job log. Only the encrypted CMS payload is uploaded. The private key stays local.
"""
import argparse
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from scripts.engine_audit import file_digest, require

ROOT = Path(__file__).resolve().parents[1]


def read_certified_zip(path, archive_hash, sealed, cipher_hash):
    require(file_digest(path) == archive_hash, 'archive_integrity')
    with zipfile.ZipFile(path) as z:
        require(z.namelist() == [sealed.name] and z.infolist()[0].file_size < 512 * 1024**2,
                'unexpected_zip_members')
        with z.open(sealed.name) as src, sealed.open('xb') as dest:
            shutil.copyfileobj(src, dest)
    require(file_digest(sealed) == cipher_hash, 'payload_integrity')


def restore_regular(tarpath, staging, expected):
    total = 0
    paths = set()
    with tarfile.open(tarpath, 'r:*') as archive:
        for item in archive:
            name = PurePosixPath(item.name)
            require(name.is_relative_to(expected) and '..' not in name.parts and
                    re.fullmatch(r'[a-zA-Z0-9./_-]+', item.name)
                    and (item.isdir() or item.isreg()) and not item.issparse(), 'unexpected_member')
            if item.isdir():
                continue
            total += item.size
            require(total <= 5 * 1024**3 and name not in paths and len(paths)<5000, 'artifact_bounds')
            paths.add(name)
            out = staging / name.relative_to(expected)
            require(out.resolve().is_relative_to(staging.resolve()), 'artifact_redirect')
            out.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as src, out.open('xb') as dest:
                shutil.copyfileobj(src, dest)
    require(paths, 'empty_package')
    return len(paths)


def verify_hashes(folder, sha, gates):
    for gate in gates:
        entry = folder / (gate+'.json')
        body = json.loads(entry.read_bytes())
        require(body['source_sha']==sha and body['status']=='passed', 'acceptance_identity')
        prefix = PurePosixPath('artifacts/m3/acceptance') / sha
        for file, h in body['private_artifacts'].items():
            rel = PurePosixPath(file).relative_to(prefix)
            require('..' not in rel.parts and re.fullmatch(r'[a-zA-Z0-9./_-]+',str(rel))
                    and file_digest(folder/rel)==h,'private_evidence_hash')
        if gate=='gate2':
            require(body['gate1_sha256']==file_digest(folder/'gate1.json')
                    and body['profile_sha256']==file_digest(folder/'profile.json'), 'gate_chain')
    return {gate:file_digest(folder / (gate+'.json')) for gate in gates}


def restore(args):
    require(bool(re.fullmatch('[0-9a-f]{40}', args.sha)), 'commit')
    kind = args.name
    partial = getattr(args,'quarantine',False)
    require(not partial or kind!='verification','full_gates_only')
    prefix = PurePosixPath(args.sha)
    dest = ROOT / 'artifacts/m3/acceptance' / args.sha
    if kind!='verification':
        require(re.fullmatch('eng0[1-4]', kind), 'batch')
        prefix = prefix / 'matrix' / kind
        dest = dest / ('quarantine' if partial else 'matrix') / kind
    require(not dest.exists() and dest.resolve()==dest, 'evidence_exists_or_redirected')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as tmp:
        tmp = Path(tmp)
        sealed = tmp / (kind+'.cms')
        read_certified_zip(args.archive,args.zip_sha,sealed,args.cms_sha)
        tar = tmp/'contents.tar'
        cert = ROOT/'configs/m3/ci-recipient.pem'
        subprocess.run([args.openssl,'cms','-decrypt','-binary','-inform','DER',
                        '-in',str(sealed),'-recip',str(cert),'-inkey',str(args.key),
                        '-out',str(tar)],check=True,timeout=240)
        staging = tmp/'files'
        staging.mkdir()
        count = restore_regular(tar,staging,prefix)
        if kind=='verification':
            verified = verify_hashes(staging,args.sha,['gate1','gate2'])
        else:
            verified = {}
            for public in sorted(staging.glob('ENG-*/public.json')):
                rec = json.loads(public.read_bytes())
                require(rec['source_sha']==args.sha and rec['task_id']==public.parent.name and
                        file_digest(public.parent/'ledger.sqlite')==rec['ledger_sha256'] and
                        file_digest(public.parent/'commands.json')==rec['actions_sha256'],
                        'engine_hashes')
                verified[rec['task_id']] = file_digest(public)
            if partial:
                require(len(verified)<6 and not (staging/'verified.json').exists(),
                        'quarantine_incomplete_only')
                require(all(p.name in {'run_catalog.sqlite'} or
                        (p.is_dir() and re.fullmatch(r'ENG-[0-9]{2}',p.name))
                        for p in staging.iterdir()),'unexpected_partial_batch')
            else:
                require(len(verified)==6,'incomplete_batch')
        staging.rename(dest)
    return dict(name=kind, files=count, sha=args.sha, checked=verified,quarantined=partial)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--zip-sha',required=True)
    parser.add_argument('--cms-sha',required=True)
    parser.add_argument('--sha',required=True)
    parser.add_argument('--key',type=Path,required=True)
    parser.add_argument('--name',default='verification')
    parser.add_argument('--openssl',default='openssl')
    parser.add_argument('--quarantine',action='store_true',
                        help='Store an incomplete ENG group outside the certifiable matrix.')
    print(json.dumps(restore(parser.parse_args())))
