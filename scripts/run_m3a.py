"""Diagnose missing gate records. No matrix dispatch is implemented here."""
import json
from pathlib import Path

if __package__:
    from .check_m3_gate1 import acceptance_dir, clean_revision, verified_gate1
else:
    from check_m3_gate1 import acceptance_dir, clean_revision, verified_gate1


ROOT = Path(__file__).resolve().parents[1]


def missing_gates(repo, sha):
    """Diagnose records only. A preflight is never a Gate 2 certificate."""
    gate1 = verified_gate1(repo, sha)
    if gate1 is None:
        return [1, 2]
    path = acceptance_dir(repo, sha) / 'gate2.json'
    try:
        if path.is_symlink():
            return [2]
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return [2]
    if (not isinstance(record, dict) or record.get('kind') != 'gate2_acceptance'
            or record.get('status') != 'passed' or record.get('source_sha') != sha
            or record.get('gate1_sha256') != gate1 or record.get('gate3_authorized') is not True):
        return [2]
    return []


def main():
    sha = clean_revision(ROOT)
    missing = missing_gates(ROOT, sha)
    if missing:
        raise SystemExit(f'Gate {missing} not verified for {sha[:12]}: zero matrix tasks dispatched')
    raise SystemExit('No accepted isolated matrix runner: zero tasks dispatched')


if __name__ == '__main__':
    main()
