"""One-edit neighborhoods shared by the two design arms. No generation calls."""
import hashlib
import json

from design.decision_core import FIELDS, require, weights

SPLITS = [(f, q) for f in FIELDS
          for q in ((2,) if f in ('feasible', 'missing_e') else (1, 2, 3))]
SEEDS = (
    dict(M=[3, 1, 1, 1, 1, 1], E=dict(field='feasible', quarter=2,
         lo=[0, 5, 1, 2, 0, 0], hi=[0, 3, 0, 1, 4, 0])),
    dict(M=[3, 1, 1, 1, 2, 0], E=[0, 4, 1, 1, 2, 0]),
)


def encode(rule):
    require(type(rule) is dict and set(rule) == {'M', 'E'}, 'root')
    for group in ('M', 'E'):
        weights(rule[group], group, dict.fromkeys(FIELDS, 0))
    return json.dumps(rule, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')


def decode(payload):
    require(type(payload) is bytes and 0 < len(payload) <= 4096, 'wire_length')

    def unique(items):
        result = dict(items)
        require(len(result) == len(items), 'duplicate_json_key')
        return result

    def reject(token):
        raise ValueError('numeric_type')

    try:
        rule = json.loads(payload.decode('utf8'), object_pairs_hook=unique,
                          parse_constant=reject, parse_float=reject)
    except RecursionError as exc:
        raise ValueError('depth') from exc
    encode(rule)
    return rule


def transfers(leaf, group):
    slots = range(6) if group == 'M' else range(1, 5)
    for i in slots:
        for j in slots:
            if i != j and leaf[i]:
                new = leaf[:]
                new[i] -= 1
                new[j] += 1
                if sum(new[:4]):
                    yield new


def branches(tree):
    return 0 if isinstance(tree, list) else 1+branches(tree['lo'])+branches(tree['hi'])


def variants(tree, group, allow_split):
    if isinstance(tree, list):
        for alt in transfers(tree, group):
            yield 'transfer', alt
            if allow_split:
                for field, quarter in SPLITS:
                    for lo, hi in ((tree,alt), (alt,tree)):
                        yield 'split', dict(field=field, quarter=quarter, lo=lo, hi=hi)
        return
    for field, quarter in SPLITS:
        if (field, quarter) != (tree['field'], tree['quarter']):
            yield 'condition', dict(tree, field=field, quarter=quarter)
    for edge in ('lo', 'hi'):
        yield 'prune', tree[edge]
        for kind, subtree in variants(tree[edge], group, allow_split):
            yield kind, dict(tree, **{edge: subtree})


def neighborhood(parent):
    """Return canonical bytes, grouped by edited tree and edit type."""
    original = encode(parent)
    out = {}
    for group in ('M','E'):
        tree = parent[group]
        for kind, variant in variants(tree, group, branches(tree)<2):
            key = encode(dict(parent, **{group:variant}))
            if key != original:
                out.setdefault(group, {}).setdefault(kind, set()).add(key)
    return out


def accept(parent, payload):
    """Semantic validation must follow transport and content checks."""
    key = encode(decode(payload))
    available = neighborhood(parent)
    require(any(key in vals for edits in available.values() for vals in edits.values()),
            'not_one_edit')
    return hashlib.sha256(key).hexdigest()


def propose(parent, rng):
    groups = neighborhood(parent)
    choices = groups[rng.choice(sorted(groups))]
    return rng.choice(sorted(choices[rng.choice(sorted(choices))]))
