"""Diagnose missing gate records. No matrix dispatch is implemented here."""
import sys
from pathlib import Path

if __package__:
    from .check_m3_gate1 import clean_revision, verified_gate1
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.check_m3_gate1 import clean_revision, verified_gate1
from scripts.certify_m3 import verified_gate2


ROOT = Path(__file__).resolve().parents[1]


def missing_gates(repo, sha):
    """Diagnose records only. A preflight is never a Gate 2 certificate."""
    gate1 = verified_gate1(repo, sha)
    if gate1 is None:
        return [1, 2]
    if verified_gate2(repo, sha, gate1) is None:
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
