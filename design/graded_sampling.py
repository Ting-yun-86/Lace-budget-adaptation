"""Common independent random streams for the 10-D developer panels.

There are no budget, treatment, outcome, file or wall-clock inputs to a stream.
Each proposal slot owns its stream, so rejection does not move the next slot.
"""
import math
import random

from src.m1 import fingerprint

VERSION = 'graded-lhs-local-v1'
D = 10
SOURCES = (45, 67, 67)


def stream_seed(seed, purpose, *index):
    if type(seed) is not int or not 0 <= seed < 2**53 or not purpose:
        raise ValueError('random_stream')
    return int(fingerprint([VERSION, seed, purpose, *index])[:12], 16)


def _stream(seed, purpose, *indices):
    return random.Random(stream_seed(seed, purpose, *indices))


def initial_points(seed):
    columns = []
    for j in range(D):
        permutation = list(range(20))
        _stream(seed, 'initial-order', j).shuffle(permutation)
        rng = _stream(seed, 'initial-offset', j)
        columns.append([(value+rng.random())/20 for value in permutation])
    points = [list(row) for row in zip(*columns, strict=True)]
    if any(sorted(int(20*v) for v in col) != list(range(20)) for col in columns):
        raise ValueError('lhs_stratum')
    return points


def _canonical(x):
    if len(x) != D or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in x):
        raise ValueError('candidate_domain')
    return tuple(0.0 if v == 0 else float(v) for v in x)


def _reflect(y):
    return 1 - abs(1 - y % 2)


def centers(points, m, e, archive):
    if (not set(e) <= set(m) <= set(points) or len(m) < 20 or
            any(not math.isfinite(x) for x in (*m.values(), *e.values())) or
            any(m[i] > 0 for i in e if i > 20)):
        raise ValueError('ineligible_observation')
    boundary = sorted(m, key=lambda i: (abs(m[i]), i))[:20]
    tested = sorted((i for i in e if m[i] <= 0), key=lambda i: (abs(e[i]), i))[:20]
    front = sorted(archive)
    if len(front) != len(set(front)) or any(i not in e or e[i] > 0 or m[i] > 0 for i in front):
        raise ValueError('archive_without_verified_labels')
    return boundary, front or tested or boundary, tested or front or boundary


def generate(seed, t, points, m, e, archive):
    """Inputs are indexed by the chronological first-F ordinal. Use bought labels only."""
    if (type(t) is not int or not 1 <= t <= 20 or
            set(points) != set(range(1, 21 + (t-1)*179)) or len(m) != 20+(t-1)*74 or
            not set(range(1,21)) <= set(e) or len(e) > 20+14*(t-1)):
        raise ValueError('generation_snapshot')
    known = {i: _canonical(p) for i,p in points.items()}
    occupied = set(known.values())
    if len(occupied) != len(known):
        raise ValueError('duplicate_first_purchase')
    boundary, odd, even = centers(known, m, e, archive)
    sigma = .12 * (.01/.12)**((t-1)/19) / math.sqrt(D)
    created = {}
    fallback = 0
    for source, count in enumerate(SOURCES):
        for slot in range(1, count+1):
            pools = (None, boundary, odd if slot%2 else even)
            centers_rng = _stream(seed, 'center', t, source, slot)
            noise = _stream(seed, 'perturbation' if source else 'global', t, source, slot)
            backup = _stream(seed, 'backup', t, source, slot)
            for attempt in range(64):
                if attempt >= 32 or source == 0:
                    rng = noise if attempt < 32 else backup
                    x = _canonical([rng.random() for _ in range(D)])
                else:
                    center = known[centers_rng.choice(pools[source])]
                    x = _canonical([_reflect(v + sigma*noise.gauss(0, 1)) for v in center])
                if x not in occupied:
                    occupied.add(x)
                    created[len(occupied)] = list(x)
                    fallback += int(attempt >= 32)
                    break
            else:
                raise RuntimeError('candidate_generation_exhausted')
    return created, dict(sources=list(SOURCES), sigma_per_coordinate=sigma, fallback=fallback)
