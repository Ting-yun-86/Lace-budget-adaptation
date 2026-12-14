"""Read-only diagnostics on normalized, already verified replay records.

The caller binds all evidence to one frozen protocol and one experiment. Only
the caller can authenticate receipts, snapshots, rule hashes and data roles.
Missing or inconsistent evidence raises ValueError. A complete but uninformative
panel returns passed=False. Neither result authorizes dispatch or API access.
All point IDs are one-based ordinals of distinct F purchases within a run.
"""
import json
from itertools import product
from math import isfinite
from pathlib import Path
import re


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _unique_object(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result), "duplicate protocol key")
    return result


def _config(protocol):
    if isinstance(protocol, (str, Path)):
        protocol = json.loads(Path(protocol).read_text(encoding="utf-8-sig"),
                              object_pairs_hook=_unique_object)
    _require(type(protocol) is dict, "protocol object or path required")
    return protocol


def _fields(obj, names):
    _require(type(obj) is dict and set(obj) == set(names.split()),
             f"expected exactly: {names}")


def _integer(value, low, high):
    _require(type(value) is int and low <= value <= high, "integer outside protocol")
    return value


def _list(values, size):
    _require(type(values) is list and len(values) == size, f"expected {size} entries")
    return values


def _panel(cfg):
    problems, seeds = cfg.get("problems"), cfg.get("seeds")
    _require(all(type(p) is str and p for p in _list(problems, 2)), "problem names")
    for seed in _list(seeds, 4):
        _integer(seed, 0, 2**53-1)
    _require(len(set(problems)) == 2 and len(set(seeds)) == 4, "duplicate panel identity")
    return problems, seeds


def _digest(value):
    _require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value), "expected SHA-256")
    return value


def _ids(values, lo, hi):
    _require(type(values) is list, "point list")
    items = {_integer(i, lo, hi) for i in values}
    _require(len(items) == len(values), "duplicate point")
    return items


def _hv(value):
    _require(type(value) in (int, float) and 0 <= value <= 4 and isfinite(value),
             "invalid HV for nonnegative objectives and reference (2,2)")
    return value


def _trajectory(cell, shadow):
    """Reconstruct the queue from new M passes only. No claimed switch flags."""
    pool, spent, strict, switches = set(), 0, 0, 0
    initial = previous = _hv(cell["initial_hv"])
    for t, row in enumerate(_list(cell["rounds"], 20), 1):
        _fields(row, "t m_pass e_selected raw_hv" + (" shadow_e" if shadow else ""))
        _integer(row["t"], t, t)
        last = 20 + 179*t
        arrivals = _ids(row["m_pass"], last-178, last)
        _require(len(arrivals) <= 74, "too many M passes")
        pool.update(arrivals)
        k = min(14*t - spent, len(pool))
        chosen = _ids(row["e_selected"], 21, last)
        _require(len(chosen) == k and chosen <= pool, "E spending or eligibility")
        strict += len(pool) > k
        if shadow:
            other = _ids(row["shadow_e"], 21, last)
            _require(len(other) == k and other <= pool, "invalid G00 shadow")
            switches += len(pool) > k and other != chosen
        hv = _hv(row["raw_hv"])
        _require(hv >= previous and (k or hv == previous), "inconsistent cumulative HV")
        previous = hv
        spent += k
        pool.difference_update(chosen)
    return strict, switches, previous > initial


def evaluate_pilot(records, protocol):
    """Evaluate all 32 PIL cells, in arbitrary cell order, with ordered rounds.

    Every cell: problem, seed, group, status='completed', replay_verified=True,
    initial_design (SHA-256), initial_hv, rounds. Each round: t, m_pass (new
    qualifying F IDs), e_selected (actual IDs), raw_hv (post-round certified
    archive HV), plus shadow_e (adaptive E IDs on the same snapshot) for G00.

    Gain must occur after initialization on a qualifying G00 seed of the same
    problem. Reject a stale protocol that used the any-positive-HV check.
    """
    cfg = _config(protocol).get("PIL")
    _require(type(cfg) is dict and cfg.get("tasks") == 32, "PIL protocol")
    gate, schedule, arms = (cfg.get(k) for k in ("gate", "schedule", "arms"))
    _require(type(schedule) is dict and schedule.get("initial_full") == 20 and
             schedule.get("rounds") == 20 and schedule.get("F_by_source") == [45, 67, 67]
             and schedule.get("M") == 74 and schedule.get("E_release") == 14
             and schedule.get("carry_over") is True, "unsupported PIL schedule")
    _require(type(arms) is dict and set(arms) == {"G00", "G01", "G10", "G11"},
             "PIL groups")
    _require(type(gate) is dict and gate.get("arm") == "G00"
             and gate.get("all_records_resolved") is True and gate.get("shadow_E") == "adaptive"
             and gate.get("raw_reference") == [2, 2]
             and gate.get("gain_if") == "terminal_raw_HV > initial_raw_HV"
             and "positive_raw_HV_any_normal_run" not in gate, "unsupported PIL gate")
    problems, seeds = _panel(cfg)
    n_problems = _integer(gate.get("min_qualifying_problems"), 1, 2)
    n_seeds = _integer(gate.get("min_qualifying_seeds_within_same_problem"), 2, 4)
    n_strict = _integer(gate.get("min_strict_rounds_per_seed"), 4, 20)
    n_change = _integer(gate.get("min_shadow_switch_rounds_per_qualifying_seed"), 1, 20)
    n_gain = _integer(gate.get("min_qualifying_seeds_with_HV_gain"), 1, 4)
    missing = set(product(problems, seeds, arms))
    starts, counts = {}, {}
    for cell in _list(records, 32):
        _fields(cell, "problem seed group status replay_verified initial_design initial_hv rounds")
        p, s, g = cell["problem"], _integer(cell["seed"], 0, 2**53-1), cell["group"]
        _require(type(p) is str and type(g) is str and (p,s,g) in missing,
                 "unexpected or duplicate cell")
        missing.remove((p,s,g))
        _require(cell["status"] == "completed" and cell["replay_verified"] is True,
                 "unresolved or unverified pilot cell")
        start = _digest(cell["initial_design"]), _hv(cell["initial_hv"])
        _require(starts.setdefault((p,s), start) == start, "unpaired initialization")
        result = _trajectory(cell, g == "G00")
        if g == "G00":
            counts[p,s] = result
    _require(not missing, "incomplete panel")
    summary = {}
    for p in problems:
        eligible = [s for s in seeds if counts[p,s][0] >= n_strict and counts[p,s][1] >= n_change]
        gained = [s for s in eligible if counts[p,s][2]]
        summary[p] = dict(qualifying_seeds=eligible, gain_seeds=gained,
                          passed=len(eligible) >= n_seeds and len(gained) >= n_gain)
    return dict(passed=sum(v["passed"] for v in summary.values()) >= n_problems,
                by_problem=summary, dispatch_enabled=False)


def _changed(probe, dev):
    """One parent/child comparison in a trusted, identical development pool."""
    _fields(probe, "problem seed t stage pool parent_ids child_ids")
    t = _integer(probe["t"], 1, 20)
    key = probe["problem"], _integer(probe["seed"], 0, 2**53-1)
    _require(type(key[0]) is str and key in dev, "probe outside development panel")
    last = 20 + 179*t
    pool, parent, child = (_ids(probe[k], 21, last) for k in ("pool", "parent_ids", "child_ids"))
    k = len(parent)
    _require(k == len(child) and parent <= pool and child <= pool, "invalid shadow sets")
    if probe["stage"] == "M":
        _require(pool == set(range(last-178, last+1)) and k == 74, "M probe")
    else:
        old = sum(i <= last-179 for i in pool)
        # Any backlog implies no rolled credit. At most 74 new M passes per round.
        _require(probe["stage"] == "E" and old <= 60*(t-1) and len(pool)-old <= 74
                 and (not old or k == min(14, len(pool))) and
                 min(14, len(pool)) <= k <= min(74, 14*t), "E probe")
    return 0 < k < len(pool) and parent != child


def evaluate_rehearsal(records, protocol):
    """Technical readiness for two independently verified arms (gpt, mutation).

    Each arm: arm, status='completed', ledger_verified=True, isolation_verified=True,
    starts (same two public rule hashes), delivered (selected hash), slots (six
    ordered proposals). Slot: slot (1..6), parent (hash), status, child (hash),
    probe. The upstream verifier must certify one-edit validity and snapshot
    identity. 'invalid' requires null child/probe, 'duplicate' a previously
    seen child and null probe. For 'accepted', probe is null or one same-pool
    development comparison: problem, seed, t, stage (M/E), pool, parent_ids,
    child_ids. Public rule delivery is allowed but reported separately.
    """
    cfg = _config(protocol).get("rehearsal")
    _require(type(cfg) is dict and cfg.get("slots_per_arm") == 8 and
             cfg.get("common_starts") == 2 and cfg.get("generations") == 3 and
             cfg.get("proposals_per_generation") == 2 and cfg.get("edits_per_slot") == 1,
             "unsupported rehearsal protocol")
    _require(cfg.get("comparison") == "child_vs_parent_on_identical_development_snapshot",
             "unsupported rehearsal comparison")
    threshold = _integer(cfg.get("min_new_rules_changing_selection_per_arm"), 1, 6)
    problems, seeds = _list(cfg.get("problems"), 2), _list(cfg.get("dev_seeds"), 2)
    _require(all(type(p) is str and p for p in problems), "rehearsal problems")
    panels = [seeds, _list(cfg.get("mock_validation_seeds"), 2),
              _list(cfg.get("mock_test_seeds"), 2)]
    ids = {_integer(s, 0, 2**53-1) for panel in panels for s in panel}
    dev = set(product(problems, seeds))
    _require(len(dev) == 4 and len(ids) == 6, "invalid rehearsal split")
    starts, results = None, {}
    for arm in _list(records, 2):
        _fields(arm, "arm status ledger_verified isolation_verified starts delivered slots")
        name = arm["arm"]
        _require(name in ("gpt", "mutation") and name not in results, "arm identity")
        _require(arm["status"] == "completed" and arm["ledger_verified"] is True
                 and arm["isolation_verified"] is True, "unverified arm")
        known = {_digest(x) for x in _list(arm["starts"], 2)}
        if starts is None:
            starts = known.copy()
        _require(len(known) == 2 and known == starts, "public starts mismatch")
        accepted = changed = 0
        for i, slot in enumerate(_list(arm["slots"], 6), 1):
            _fields(slot, "slot parent status child probe")
            _integer(slot["slot"], i, i)
            if i % 2:
                available = known.copy()
            parent = _digest(slot["parent"])
            _require(parent in available, "unknown, same-generation or repeated parent")
            available.remove(parent)
            status, child, probe = slot["status"], slot["child"], slot["probe"]
            if status == "invalid":
                _require(child is None and probe is None, "invalid slot evidence")
            elif status == "duplicate":
                _require(_digest(child) in known and child != parent and probe is None,
                         "duplicate slot evidence")
            else:
                _require(status == "accepted" and _digest(child) not in known, "not a valid new rule")
                known.add(child)
                accepted += 1
                if probe is not None:
                    changed += _changed(probe, dev)
        _require(_digest(arm["delivered"]) in known, "unknown delivery")
        results[name] = dict(accepted=accepted, changed=changed,
                             delivered_start=arm["delivered"] in starts)
    return dict(passed=all(v["changed"] >= threshold for v in results.values()),
                by_arm=results, dispatch_enabled=False)
