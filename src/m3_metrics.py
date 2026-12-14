"""Exact 2-D minimization HV; no automatic reference selection or normalization."""
import json
import math
from itertools import zip_longest

from .m1 import Unresolved, encode, fingerprint


def hypervolume(points,reference):
    def pair(p):
        if len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p):
            raise ValueError('finite_2d_required')
        return tuple(p)
    rx,ry=pair(reference)
    points=sorted(set(pair(p) for p in points))
    height=ry; area=0.
    for x,y in points:
        if x<rx and y<height:
            area+=(rx-x)*(height-y); height=y
    return area


def certified_hv(executor,reference):
    _, hv = _verified_history(executor, reference)
    return hv


def _receipts(executor):
    """Require one saved receipt and one visible observation per logical purchase."""
    rows = executor.db.execute("""
        SELECT p.k, p.g, p.x, p.request, p.state, p.value, a.request, a.value, o.value
        FROM purchases p
        LEFT JOIN attempts a ON a.k = p.k AND a.state = 'receipt_saved'
        LEFT JOIN observations o ON o.k = p.k
    """)
    receipts = {}
    for key, group, x, request, state, value, attempt, saved, observed in rows:
        if (key in receipts or state != 'ready' or request != attempt
                or value != saved or value != observed or key != executor.key(group, json.loads(x))):
            raise ValueError('purchase_receipt_mismatch')
        values = json.loads(saved)
        size = executor.spec.objectives if group == 'F' else executor.spec.constraints_per_group
        if (not isinstance(values, list) or len(values) != size
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in values)):
            raise ValueError('purchase_value_mismatch')
        receipts[key] = request, values
    return receipts


def _extend_archive(front, point, labels):
    """Each point becomes fully observed at most once. Equal F retains distinct x."""
    if len(labels) < 3 or any(v > 0 for g in 'ME' for v in labels[g]):
        return False
    f = labels['F']
    remove = []
    for other, q in front.items():
        if q == f:
            continue
        if q[0] <= f[0] and q[1] <= f[1]:
            return False
        if f[0] <= q[0] and f[1] <= q[1]:
            remove.append(other)
    for other in remove:
        del front[other]
    front[point] = f
    return True


def _check_archive(recorded, expected):
    if (not isinstance(recorded, list) or len(recorded) != len(expected)
            or any(not isinstance(p, dict) or not isinstance(p.get('point'), list) for p in recorded)
            or sorted(recorded, key=lambda p: p['point']) != expected):
        raise ValueError('archive_replay_mismatch')


def _verified_history(executor, reference):
    """Independently replay purchases and strict prefixes in committed batch order."""
    hypervolume([], reference)
    try:
        return _rebuild(executor, reference)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, OverflowError) as error:
        # Malformed persisted rows are trusted-storage faults, not bad decisions.
        if isinstance(error, ValueError) and str(error).endswith('_mismatch'):
            raise
        raise ValueError('ledger_replay_mismatch') from error


def _rebuild(executor, reference):
    if executor.audit() != 'consistent':
        raise Unresolved('ledger_not_complete')
    receipts = _receipts(executor)
    # M1 permits only one outstanding command. Its insertion order must therefore
    # match the committed event stream, including zero-cost and repeated requests.
    commands = executor.db.execute(
        "SELECT id,payload,prefix,cut,response FROM commands WHERE state='committed' ORDER BY rowid")
    commits = executor.db.execute("SELECT id,body FROM events WHERE kind='committed' ORDER BY id")
    labels, front = {}, {}
    archive, events = [], []
    digest, hv = fingerprint(archive), 0.
    used = dict.fromkeys('FME', 0)
    ratio = executor.spec.cost_ratio
    first, terminal, ticks = None, False, 0
    for command, event in zip_longest(commands, commits):
        if command is None or event is None or terminal:
            raise ValueError('commit_sequence_mismatch')
        request, payload, prefix, cut, response = command
        seq, body = event
        record = json.loads(body)
        group, points = json.loads(payload)
        if record.get('request') != request or group not in used or not points:
            raise ValueError('commit_sequence_mismatch')
        changed, results = False, []
        for point in executor.spec.normalize(points):
            values = labels.setdefault(point, {})
            if group not in values:
                if used[group] == executor.budgets[group]:
                    break
                receipt = receipts.pop(executor.key(group, point), None)
                if receipt is None or receipt[0] != request:
                    raise ValueError('purchase_request_mismatch')
                values[group] = receipt[1]
                used[group] += 1
                changed |= _extend_archive(front, point, values)
            results.append(dict(point=point, value=values[group]))
        terminal = len(results) < len(points)
        if (prefix != encode(points[:len(results)]) or cut != terminal
                or record.get('terminal') is not terminal
                or response != encode(dict(group=group, results=results, terminal=terminal))):
            raise ValueError('command_replay_mismatch')
        ticks = used['M'] + ratio * used['E']
        if record.get('ticks') != ticks:
            raise ValueError('cost_replay_mismatch')
        if changed:
            archive = [dict(point=list(x), F=front[x]) for x in sorted(front)]
            digest = fingerprint(archive)
            hv = hypervolume(front.values(), reference)
        _check_archive(record.get('archive'), archive)
        if first is None and front:
            first = encode(dict(request=request, ticks=ticks))
        events.append(dict(event=seq, ticks=ticks, C=ticks / ratio, HV=hv, archive_sha256=digest))
    if receipts or terminal != (executor.get('status') == 'budget_terminated'):
        raise ValueError('commit_sequence_mismatch')
    ledger = executor.accounting()
    if ledger['ticks'] != ticks or any(
            ledger['logical'][g] != dict(settled=used[g], reserved=0) for g in used):
        raise ValueError('cost_replay_mismatch')
    if first != executor.get('first_feasible'):
        raise ValueError('first_feasible_mismatch')
    online = executor.archive()
    _check_archive(online, archive)
    if hypervolume((p['F'] for p in online), reference) != hv:
        raise ValueError('archive_replay_mismatch')
    return events, hv


METRIC_SPEC = dict(version='engineering-m3-v1',reference=[2.,2.],objectives='min,min',
    tolerance=0.,Q=None,cost='C=(NM+5*NE)/5',fractions=[.1,.25,.5,.75,1.],
    ordering='committed event id; whole batch; last event at or below checkpoint',
    outside='zero reference-box contribution',duplicates='deduplicate',
    normal_stop='hold final HV without extra cost',unresolved='no completed curve')


def _completed(executor, online):
    """A stopped evaluator can still be awaiting (or have failed) M3 finalize."""
    if executor.get('status') not in ('stopped', 'budget_terminated'):
        return False
    db = executor.db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m3_run'").fetchone():
        return True  # Standalone M1/M2 ledger.
    from .m3_runner import read_record, terminal_binding
    if read_record(db, 'fault') is not None:
        return False
    cp = read_record(db, 'checkpoint')
    if not cp or cp.get('state') != 'SEALED_COMPLETED':
        return False
    identity = read_record(db, 'identity')
    result = read_record(db, 'result')
    if not identity or cp.get('identity') != identity:
        raise ValueError('terminal_identity_mismatch')
    if not result or result.get('status') != 'completed' or result.get('raw_hv') != online:
        raise ValueError('terminal_result_mismatch')
    accounting = executor.accounting()
    if (result.get('accounting') != accounting
            or cp.get('resources', {}).get('accounting') != accounting):
        raise ValueError('terminal_cost_mismatch')
    if cp.get('terminal_binding') != terminal_binding(executor, identity, result):
        raise ValueError('terminal_binding_mismatch')
    return True


def replay(executor):
    if executor.spec.cost_ratio != 5:
        raise ValueError('engineering_cost_ratio_mismatch')
    events, online = _verified_history(executor, METRIC_SPEC['reference'])
    completed=_completed(executor, online)
    maximum=executor.budgets['E']+executor.budgets['M']/5
    checks=[]
    if completed:
        for f in METRIC_SPEC['fractions']:
            c=maximum*f
            eligible=[e for e in events if e['C']<=c]
            checks.append(dict(C=c,HV=eligible[-1]['HV'] if eligible else 0.))
    return dict(spec=METRIC_SPEC,events=events,checkpoints=checks,final_hv=online if completed else None,
                completed=completed,first_feasible=executor.get('first_feasible'))


def feedback(executor,surrogates,arm):
    """Trusted certification only; there is no policy-supplied HV argument."""
    if surrogates.e is not executor or surrogates.db is not executor.db:
        raise ValueError('feedback_run_mismatch')
    result=replay(executor)
    if not result['completed']:
        raise Unresolved('feedback_requires_completed_run')
    return surrogates._record_feedback(arm,result['final_hv'])
