"""Read-only by default. Explicit one-shot integration commands require both gates."""
import argparse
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


def main(argv=()):
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase', choices=['smoke','start','eng01','eng02','eng03','eng04','finish'])
    args = parser.parse_args(argv)
    sha = clean_revision(ROOT)
    missing = missing_gates(ROOT, sha)
    if missing:
        raise SystemExit(f'Gate {missing} not verified for {sha[:12]}: zero matrix tasks dispatched')
    if args.phase is None:
        print('Both Linux gates verified. Read-only check, zero tasks dispatched.')
        return 0
    from scripts import eng_release as release
    if args.phase in release.BATCHES:
        release.run_group(args.phase)
    elif args.phase=='smoke':
        release.smoke()
    elif args.phase=='start':
        release.start()
    else:
        release.finish()
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
