"""Boundary between frozen policy data and the M3 controller. No model calls."""
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

from design import decision_core as core, proposal_space as rules
from src.m3_contracts import json_memory


def rule_id(rule):
    return sha256(rules.encode(rule)).hexdigest()


def branch_states():
    # One witness per interval cut at 1/4, 1/2 and 3/4. Superset of online states.
    q = (F(0), F(1, 4), F(1, 2), F(3, 4))
    for feasible, progress, passed, (hit, missing) in product(
            (0, 1), q, q, [(x, 0) for x in q] + [(F(1, 2), 1)]):
        yield dict(feasible=feasible, progress=progress, pass_m=passed,
                   hit_e=hit, missing_e=missing)


def changed_regions(parent, child):
    rules.encode(parent)
    rules.encode(child)
    return sum(any(core.weights(parent[g], g, s) != core.weights(child[g], g, s)
                   for g in "ME") for s in branch_states())


def binding(rule, pressure_enabled, run_config, seed):
    """Pass this digest alongside the solver, task and model identities to M3."""
    core.require(type(pressure_enabled) is bool and type(seed) is int, "identity")
    parts = [Path(__file__), Path(core.__file__), Path(rules.__file__)]
    settings = dict(rule=rule_id(rule), pressure=pressure_enabled, seed=seed,
                    config=json_memory(run_config),
                    sources=[sha256(part.read_bytes()).hexdigest() for part in parts])
    return sha256(json.dumps(settings, sort_keys=True, separators=(',', ':'),
                             allow_nan=False).encode()).hexdigest()


def checkpoint(rule_binding, stage, t, selected, committed=0):
    """Keep ephemeral rational features and 256-bit grid masks out of M3 memory."""
    core.require(type(rule_binding) is str and len(rule_binding) == 64
                 and all(c in '0123456789abcdef' for c in rule_binding), "binding")
    core.require(stage in ("F", "M", "E") and type(t) is int and 1 <= t <= 20, "stage")
    ids = list(selected)
    first = 21 if stage == "E" else 21 + (t-1)*179
    core.require(all(type(i) is int and first <= i <= 20+179*t for i in ids)
                 and len(set(ids)) == len(ids), "ids")
    core.require(len(ids) == 179 if stage == 'F' else
                 len(ids) == 74 if stage == 'M' else len(ids) <= min(74,14*t), 'batch')
    core.require(type(committed) is int and 0 <= committed <= len(ids)
                 and (committed == len(ids) or committed % 64 == 0), 'cursor')
    return json_memory(dict(binding=rule_binding, stage=stage, t=t,
                            ids=sorted(ids), committed=committed))


def next_slice(cp, expected_binding):
    """Validate caller's already integrity-checked checkpoint and return next IDs."""
    core.require(cp["binding"] == expected_binding, "changed_policy")
    pos = cp["committed"]
    core.require(checkpoint(expected_binding, cp["stage"], cp["t"], cp["ids"], pos) == cp,
                 "checkpoint")
    return cp["ids"][pos:pos+64]


def synthetic_replay(payload):
    """Only synthetic fixture. No benchmark, archive or feedback is read."""
    parent = rules.SEEDS[1]
    child_hash = rules.accept(parent, payload)
    child = rules.decode(payload)
    rows = [core.Row(1,1,0,0,F(1,2),0), core.Row(2,0,1,1,F(1,2),0)]
    def choose(rule,k):
        leaf = core.weights(rule["M"],"M",next(branch_states()))
        chosen = core.select(rows,k,leaf)
        core.require(chosen == core.select(rows[::-1],k,leaf), "permutation")
        return chosen
    before, after = choose(parent,1), choose(child,1)
    core.require(choose(parent,2) == choose(child,2) == [1,2], "all_select")
    return dict(parent=rule_id(parent), child=child_hash, rule=child,
                changed_regions=changed_regions(parent, child), parent_ids=before,
                child_ids=after, changed=before != after, formal_sample=False,
                dispatch_enabled=False, role="synthetic_only")
