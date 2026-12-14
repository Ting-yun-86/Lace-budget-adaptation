"""One round of PIL selection on anonymous, committed snapshots, without I/O to
an evaluator. The trusted caller constructs group-specific Rows from purchased
F observations. Stored checkpoints contain IDs, never labels or rational ranks.
"""
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
import math
from pathlib import Path

from design import decision_core as core, graded_bridge as bridge, proposal_space as rules


def _labels(values):
    core.require(type(values) is dict and all(core.integer(i)
                 and type(v) in (float, int) and math.isfinite(v)
                 for i, v in values.items()), 'labels')


def _new_ids(t):
    return set(range(21 + (t-1)*179, 21 + t*179))


def _snapshot(t, history):
    """history[0] is the initial purchase, then one committed (M,E) pair per round."""
    core.require(core.integer(t) and 1 <= t <= 20 and len(history) == t, 'history')
    waiting, spent, feasible = set(), 0, False
    for j, (m, e) in enumerate(history):
        _labels(m)
        _labels(e)
        if j == 0:
            core.require(set(m) == set(e) == set(range(1, 21)), 'initial_ids')
            feasible = any(m[i] <= 0 and e[i] <= 0 for i in m)
            continue
        core.require(len(m) == 74 and set(m) <= _new_ids(j), 'history_m')
        arrived = {i for i in m if m[i] <= 0}
        balance = core.service(j, spent, len(waiting), len(arrived))
        waiting.update(arrived)
        core.require(set(e) <= waiting and len(e) == balance['k'], 'history_e')
        waiting.difference_update(e)
        spent += len(e)
        feasible |= any(v <= 0 for v in e.values())
    recent = history[max(1, t-3):]
    hits = [v <= 0 for _, e in recent for v in e.values()]
    passed = [v <= 0 for m, _ in (recent or history[:1]) for v in m.values()]
    state = dict(feasible=int(feasible), progress=Fraction(t-1, 19),
                 pass_m=Fraction(1+sum(passed), 2+len(passed)),
                 hit_e=Fraction(sum(hits), len(hits)) if hits else Fraction(1, 2),
                 missing_e=int(not hits))
    return waiting, spent, state, sum(passed), len(passed)


@dataclass(frozen=True)
class MPlan:
    """Ephemeral selection context. Reconstruct from the same snapshot on recovery."""
    binding: str
    t: int
    waiting: frozenset
    spent: int
    m_ids: tuple
    m_leaf: tuple
    e_leaf: tuple
    rho: Fraction

    @property
    def checkpoint(self):
        return bridge.checkpoint(self.binding, 'M', self.t, self.m_ids)


def select_m(protocol, arm, seed, t, rows, history, *, e_pred=None,
             waiting_masks=None, run_config=None):
    """Freeze both leaves before M. Old masks and E predictions use this snapshot."""
    pil = protocol['PIL']
    expected = {f'G{i}{j}': [m, e] for i, m in enumerate(('fixed', 'adaptive'))
                for j, e in enumerate(('fixed', 'adaptive'))}
    core.require(arm in expected and pil['arms'][arm] == expected[arm], 'arm')
    m_mode, e_mode = pil['arms'][arm]
    m = pil['M'][m_mode]
    core.require(m['pressure'] is (m_mode == 'adaptive'), 'pressure_mode')
    rule = dict(M=m['leaf'], E=pil['E'][e_mode])
    return _plan_m(pil, arm, rule, m['pressure'], seed, t, rows, history,
                   e_pred, waiting_masks, run_config)


def select_synthetic_m(protocol, parent, payload, seed, t, rows, history, *,
                       e_pred=None, waiting_masks=None, run_config=None):
    """Replay an offline edit with pressure on. None selects its unchanged parent.

    Separate identities prevent a fixture, public start or generated rule from
    reusing a PIL checkpoint. No candidate-supplied code or API calls.
    """
    core.require(protocol['rehearsal']['enable_pressure_both_arms'] is True, 'pressure')
    if payload is None:
        rule = parent
    else:
        rules.accept(parent, payload)
        rule = rules.decode(payload)
    config = dict(parent=bridge.rule_id(parent), edit=payload is not None, run=run_config)
    return _plan_m(protocol['PIL'], 'synthetic_only', rule, True, seed, t, rows,
                   history, e_pred, waiting_masks, config)


def _plan_m(pil, arm, rule, pressure, seed, t, rows, history, e_pred,
            waiting_masks, run_config):
    schedule = pil['schedule']
    core.require(all(schedule.get(k) == v for k, v in dict(
        initial_full=20, rounds=20, F_by_source=[45,67,67], M=74, E_release=14,
        batch_max=64, limits_F_M_E=[3600,1500,300]).items())
        and schedule['carry_over'] is True, 'schedule')
    config = dict(pilot=pil, arm=arm, task=run_config,
                  selector_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    binding = bridge.binding(rule, pressure, config, seed)
    waiting, spent, state, passed, observed = _snapshot(t, history)
    rows = list(rows)
    fresh = _new_ids(t)
    core.require(len(rows) == 179 and {r.key for r in rows} == fresh
                 and all(r.excess == 0 for r in rows), 'fresh_m_rows')
    m_leaf = core.weights(rule['M'], 'M', state)
    e_leaf = core.weights(rule['E'], 'E', state)
    b = core.service(t, spent, len(waiting), 0)['b']
    rho = core.pressure(b, len(waiting), passed, observed) if pressure else Fraction(0)
    if m_leaf[5] and len(waiting) >= b:
        _labels(e_pred)
        core.require(set(e_pred) == fresh | waiting, 'combined_predictions')
        core.require(type(waiting_masks) is dict and set(waiting_masks) == waiting
                     and all(core.integer(i) and core.integer(x) and x.bit_length() <= 256
                             for i, x in waiting_masks.items()), 'waiting_masks')
        masks = waiting_masks | {r.key: r.mask for r in rows}
        excess = core.competition(fresh, waiting, b, e_pred, masks)
        rows = [replace(r, excess=excess[r.key]) for r in rows]
    selected = core.select(rows, 74, m_leaf, rho)
    return MPlan(binding, t, frozenset(waiting), spent, tuple(selected), m_leaf, e_leaf, rho)


def advance(checkpoint, binding, receipt_ids):
    """Advance only with the exact next ordered slice of committed IDs."""
    ids = list(receipt_ids)
    expected = bridge.next_slice(checkpoint, binding)
    core.require(ids and all(core.integer(i) for i in ids) and ids == expected, 'receipt')
    return bridge.checkpoint(binding, checkpoint['stage'], checkpoint['t'],
                             checkpoint['ids'], checkpoint['committed'] + len(ids))


def select_e(plan, committed_m, m_values, rows):
    """Select E only after both M receipts. The projected queue applies after E commits."""
    core.require(not bridge.next_slice(committed_m, plan.binding)
                 and committed_m == (plan.checkpoint | {'committed': 74}), 'incomplete_m')
    _labels(m_values)
    core.require(set(m_values) == set(plan.m_ids), 'committed_m_ids')
    arrivals = {i for i in m_values if m_values[i] <= 0}
    eligible = plan.waiting | arrivals
    balance = core.service(plan.t, plan.spent, len(plan.waiting), len(arrivals))
    rows = list(rows)
    core.require(len(rows) == len(eligible) and {r.key for r in rows} == eligible
                 and all(r.pm == r.excess == 0 for r in rows), 'eligible_e_rows')
    selected = core.select(rows, balance['k'], plan.e_leaf)
    return dict(checkpoint=bridge.checkpoint(plan.binding, 'E', plan.t, selected),
                waiting_after_commit=sorted(eligible.difference(selected)), balance=balance)
