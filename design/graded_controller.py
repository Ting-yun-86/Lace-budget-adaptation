"""Trusted 20-round M/E controller. A proposal is validated JSON data only.

The host has the evaluator. This controller sees committed observation views
and requests predictions through the transcript-checked SDK. It has no API
client, objective oracle, model weights, ledger connection or score input.
"""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import math
from pathlib import Path

from design import decision_core as core, graded_bridge as bridge, graded_sampling as sample
from design import graded_selector as selector, proposal_space as space
from src.m1 import fingerprint
from src.m3_contracts import json_memory

require = core.require
PHASES = ('FIT_M','ACTIVATE_M','FIT_E','ACTIVATE_E')


def code_identity():
    return {path.name: sha256(path.read_bytes()).hexdigest() for path in
            (Path(module.__file__) for module in (core,bridge,sample,selector,space))} | {
                'graded_controller.py': sha256(Path(__file__).read_bytes()).hexdigest()}


def unpack(observations):
    """Point aliases coincide with F order in this controller, including the LHS."""
    points, f, m, e = {}, {}, {}, {}
    for i, row in enumerate(observations['points'],1):
        mask = row['mask']
        value = row['values']
        require(row['point_id']==f'point_{i:06d}' and mask['F'] and
                mask=={g:g in value for g in 'FME'} and set(value)<=set('FME') and
                len(value['F'])==2, 'graded_mask')
        points[i] = row['x']
        f[i] = value['F']
        if mask['M']:
            m[i], = value['M']
        if mask['E']:
            e[i], = value['E']
            require(i in m and (i<=20 or m[i]<=0), 'e_without_pass')
    return points, f, m, e


def archive_ids(f,m,e):
    """Keep distinct coordinates with equal F. Lower is better in both axes."""
    feasible = [i for i in e if m[i]<=0 and e[i]<=0]
    ordered = sorted(feasible, key=lambda i:(f[i][0],f[i][1],i))
    best, last = math.inf, None
    ids = []
    for i in ordered:
        if f[i][1]<best or f[i]==last:
            ids.append(i)
            best, last = f[i][1], f[i]
    return sorted(ids)


def histories(rounds, m, e):
    """Resolve each E purchase by its actual round, not by its earlier F date."""
    history = [({i:g[i] for i in range(1,21)}) for g in (m,e)]
    pairs = [tuple(history)]
    for j,item in enumerate(rounds,1):
        require(item['t']==j, 'round_order')
        pairs.append(({i:m[i] for i in item['m_ids']},{i:e[i] for i in item['e_ids']}))
    return pairs


def forecast(tools, handle, points, ids):
    out = {}
    for off in range(0,len(ids),1024):
        chunk = ids[off:off+1024]
        values = tools.predict(handle,[points[i] for i in chunk])
        require(len(chunk)==len(values) and all(math.isfinite(v) for v in values), 'forecast_invalid')
        out.update(zip(chunk,values,strict=True))
    return out


def features(group, ids, points, observed, m_pred, e_pred, masks):
    """Midranks are recomputed on the current stage's eligible set."""
    require(group in ('M','E') and ids and observed and not set(ids)&set(observed), 'feature_pool')
    pm = core.ranks([-m_pred[i] for i in ids]) if group=='M' else [0]*len(ids)
    pe = core.ranks([-e_pred[i] for i in ids])
    values = m_pred if group=='M' else e_pred
    boundary = core.ranks([-abs(values[i]) for i in ids])
    anchors = [points[i] for i in observed]
    distance = core.ranks([min(math.dist(points[i],x) for x in anchors) for i in ids])
    return [core.Row(i,pm[k],pe[k],boundary[k],distance[k],masks[i]) for k,i in enumerate(ids)]


def _pack_plan(plan):
    return dict(binding=plan.binding, t=plan.t, waiting=sorted(plan.waiting),
                spent=plan.spent, m_ids=list(plan.m_ids), m_leaf=list(plan.m_leaf),
                e_leaf=list(plan.e_leaf), rho=[plan.rho.numerator,plan.rho.denominator])


def _unpack_plan(data):
    return selector.MPlan(data['binding'], data['t'], frozenset(data['waiting']),
                          data['spent'], tuple(data['m_ids']), tuple(data['m_leaf']),
                          tuple(data['e_leaf']), Fraction(*data['rho']))


def _batch(mem, points):
    cp = mem['batch']
    indices = bridge.next_slice(cp,cp['binding'])
    require(indices, 'empty_evaluation')
    if cp['stage']=='F':
        offset = 21+179*(cp['t']-1)
        xs = [mem['fresh'][i-offset] for i in indices]
    else:
        xs = [points[i] for i in indices]
    return dict(type='EVALUATE',group=cp['stage'],points=xs), mem


def _accept_batch(mem, previous, values):
    cp = mem['batch']
    group = cp['stage']
    ids = bridge.next_slice(cp,cp['binding'])
    require(previous==dict(status='evaluated',group=group,executed_count=len(ids),terminal=False),
            'fragment_receipt')
    points, _, m, e = values
    if group=='F':
        offset = 21+179*(cp['t']-1)
        require(len(points)==ids[-1] and all(points[i]==mem['fresh'][i-offset] for i in ids),
                'f_receipt_identity')
    else:
        prior = 20 + sum(len(x[group.lower()+'_ids']) for x in mem['rounds'])
        records = m if group=='M' else e
        require(len(records)==prior+cp['committed']+len(ids) and all(i in records for i in ids),
                'label_receipt_identity')
    done = selector.advance(cp,cp['binding'],ids)
    if bridge.next_slice(done,cp['binding']):
        mem['batch'] = done
        return False
    del mem['batch']
    if group=='M':
        mem['committed_m'] = done
    mem['phase'] = {'F':'pick_M','M':'pick_E','E':'close'}[group]
    return True


class GradedController:
    """Only this checked-in interpreter is executable, including in rule search."""

    def __init__(self, protocol, seed, arm, *, role='PIL', frozen=None, parent=None):
        self.protocol = json_memory(protocol)
        self.pil = self.protocol['PIL']
        self.seed, self.arm, self.role = seed,arm,role
        require(role in ('PIL','synthetic','development','mock_validation','mock_test'), 'role')
        if frozen is None:
            require(role in ('PIL','synthetic'), 'fixed_arm_scope')
            mm, ee = self.pil['arms'][arm]
            self.rule = dict(M=self.pil['M'][mm]['leaf'], E=self.pil['E'][ee])
            self.pressure = self.pil['M'][mm]['pressure']
            if role=='PIL':
                require(seed in self.pil['seeds'], 'pilot_seed')
        else:
            require(role!='PIL' and arm=='frozen', 'proposal_scope')
            self.rule = space.decode(frozen)
            self.pressure = self.protocol['rehearsal']['enable_pressure_both_arms']
            require(self.pressure is True, 'common_pressure')
        self.parent = space.decode(parent) if parent is not None else None
        if parent is not None:
            require(role in ('development','synthetic') and frozen is not None, 'comparison_role')
            space.accept(self.parent, frozen)
        self.source = bridge.binding(self.rule,self.pressure,dict(
            implementation=code_identity(),contract=fingerprint(self.protocol),role=role,arm=arm,
            parent=bridge.rule_id(self.parent) if self.parent else None),seed)

    def initialize(self, spec, observations, budget, rng):
        points, f, m, e = unpack(observations)
        require(spec['dimension']==10 and spec['objectives']==2 and spec['cost_ratio']==5
                and budget is None and list(points.values())==sample.initial_points(self.seed)
                and set(f)==set(m)==set(e), 'initial_design')
        return dict(t=1, phase='FIT_M', active={}, rounds=[], binding=self.source, probe=None)

    def _training(self, mem, obs):
        phase = mem['phase']
        group = phase[-1]
        if phase.startswith('FIT'):
            if group=='M':
                mem['train_snapshot']=obs['snapshot']
            else:
                require(obs['snapshot']==mem['train_snapshot'] and obs['previous']==dict(status='activated'),
                        'training_snapshot_drift')
            cmd = dict(type='FIT', group=group, snapshot=mem['train_snapshot'],
                       mode='independent',source=None)
            mem['phase']='ACTIVATE_'+group
        else:
            rec = obs['previous']
            require(rec['status']=='registered' and rec['model'] and
                    any(x['model']==rec['model'] and x['group']==group and x['mode']=='independent'
                        and x['kind'] in ('neural','constant') for x in obs['models']), 'fit_failed')
            mem['active']=mem['active']|{group:rec['model']}
            mem['phase']='FIT_E' if group=='M' else 'new'
            cmd = dict(type='ACTIVATE',model=rec['model'])
        return cmd,mem

    def _new(self, mem, obs, values):
        points, f, m, e = values
        t=mem['t']
        if t%2:
            require(obs['previous']==dict(status='activated') and mem.pop('train_snapshot')==obs['snapshot'],
                    'activation_not_committed')
        require(set(mem['active'])=={'M','E'}, 'no_active_model')
        front = archive_ids(f,m,e)
        generated, meta = sample.generate(self.seed,t,points,m,e,front)
        mem.update(fresh=list(generated.values()),generation=meta,phase='buy_F',
                   batch=bridge.checkpoint(self.source,'F',t,list(generated)))
        return _batch(mem,points)

    def _plan(self, rule, t, rows, history, cfg, e_pred, old_masks):
        if rule is self.rule and self.arm!='frozen':
            return selector.select_m(self.protocol,self.arm,self.seed,t,rows,history,
                                     run_config=cfg,e_pred=e_pred,waiting_masks=old_masks)
        return selector._plan_m(self.pil,'frozen',rule,self.pressure,self.seed,t,rows,
                                history,e_pred,old_masks,cfg)

    def _pick_m(self, mem, values, tools):
        points, f, m, e = values
        t = mem['t']
        ids = list(range(21+179*(t-1),21+179*t))
        require(len(f)==20+179*t and len(m)==20+74*(t-1) and
                len(e)==20+sum(len(z['e_ids']) for z in mem['rounds']), 'm_snapshot')
        waiting = sorted(i for i in m if m[i]<=0 and i not in e)
        history = histories(mem['rounds'],m,e)
        active=mem['active']
        masks = core.grids(f,archive_ids(f,m,e))
        m_pred = forecast(tools,active['M'],points,ids)
        # One E model applied to all fresh and waiting points. Reuse those
        # forecasts for E only until the current M batch commits. Ranks are new.
        union = waiting+ids
        e_pred = forecast(tools,active['E'],points,union)
        rows = features('M',ids,points,m,m_pred,e_pred,masks)
        old_masks = {i:masks[i] for i in waiting}
        cfg = dict(controller=self.source,active=active,round=t)
        plan = self._plan(self.rule,t,rows,history,cfg,e_pred,old_masks)
        require(plan.waiting==set(waiting), 'waiting_history')
        require(plan.m_leaf==core.weights(self.rule['M'],'M',selector._snapshot(t,history)[2]),
                'm_leaf_drift')
        if self.parent is not None and mem['probe'] is None:
            other=self._plan(self.parent,t,rows,history,cfg,e_pred,old_masks)
            if other.m_ids!=plan.m_ids:
                mem['probe']=dict(t=t,stage='M',pool=ids,parent_ids=list(other.m_ids),
                                  child_ids=list(plan.m_ids))
        mem.pop('fresh')
        mem.update(phase='buy_M', plan=_pack_plan(plan), batch=plan.checkpoint,
                   e_cache=[e_pred[i] for i in union])
        return _batch(mem,points)

    def _pick_e(self, mem, values):
        points,f,m,e = values
        t = mem['t']
        plan = _unpack_plan(mem['plan'])
        ids = list(range(21+179*(t-1),21+179*t))
        require(set(m).intersection(ids)==set(plan.m_ids) and
                len(e)==20+plan.spent and plan.t==t, 'm_purchase_set')
        labels = {i:m[i] for i in plan.m_ids}
        arrived = [i for i in plan.m_ids if m[i]<=0]
        pool = sorted(plan.waiting.union(arrived))
        balance = core.service(t,plan.spent,len(plan.waiting),len(arrived))
        preds=dict(zip(sorted(plan.waiting)+ids,mem.pop('e_cache'),strict=True))
        if len(pool)>balance['k']:
            masks = core.grids(f,archive_ids(f,m,e))
            rows = features('E',pool,points,e,{},preds,masks)
        else:
            # All eligible points are taken, so no scoring work or lookup.
            rows = [core.Row(i,0,0,0,0,0) for i in pool]
        cp=mem.pop('committed_m')
        decision = selector.select_e(plan,cp,labels,rows)
        chosen = decision['checkpoint']['ids']
        extra = {}
        history = histories(mem['rounds'],m,e)
        state=selector._snapshot(t,history)[2]
        require(plan.e_leaf==core.weights(self.rule['E'],'E',state),'e_leaf_drift')
        if self.arm=='G00' or (self.parent is not None and mem['probe'] is None):
            alternative = self.pil['E']['adaptive'] if self.arm=='G00' else self.parent['E']
            second = replace(plan,e_leaf=core.weights(alternative,'E',state))
            shadow = selector.select_e(second,cp,labels,rows)['checkpoint']['ids']
            if self.arm=='G00':
                extra['shadow_e']=shadow
            elif shadow!=chosen:
                mem['probe']=dict(t=t,stage='E',pool=pool,parent_ids=shadow,child_ids=chosen)
        mem['open']=dict(t=t,m_ids=list(plan.m_ids),m_pass=arrived,e_ids=chosen,
                         wait_before=len(plan.waiting), balance=balance,active=mem['active'],
                         m_leaf=list(plan.m_leaf),e_leaf=list(plan.e_leaf),rho=mem['plan']['rho'],
                         generation=mem.pop('generation'),**extra)
        mem['waiting_after']=decision['waiting_after_commit']
        del mem['plan']
        if chosen:
            mem.update(phase='buy_E',batch=decision['checkpoint'])
            return _batch(mem,points)
        mem['phase']='close'
        return None

    def _close(self,mem,values):
        _,_,m,e=values
        row=mem.pop('open')
        actual = sorted(i for i in m if m[i]<=0 and i not in e)
        require(actual==mem.pop('waiting_after') and all(i in e for i in row['e_ids']), 'carry_over')
        passed = sum(v<=0 for i,v in m.items() if i>20)
        t=mem['t']
        require(len(e)-20==min(passed,14*t) and len(actual)==max(0,passed-14*t), 'conservation')
        row['hits']=sum(e[i]<=0 for i in row['e_ids'])
        mem['rounds']=mem['rounds']+[row]
        if t==20:
            mem['phase']='sealed_input'
            return dict(type='STOP',reason='strategy_stop'), mem
        mem.update(t=t+1,phase='FIT_M' if t%2==0 else 'new')
        return None

    def step(self,spec,observations,budget,memory,tools,rng):
        require(memory['binding']==self.source and budget is None, 'controller_identity')
        mem = dict(memory)
        if mem['phase'] in PHASES:
            return self._training(mem,observations)
        values=unpack(observations)
        if 'batch' in mem:
            if not _accept_batch(mem,observations['previous'],values):
                return _batch(mem,values[0])
        if mem['phase']=='pick_M':
            return self._pick_m(mem,values,tools)
        if mem['phase']=='pick_E':
            action=self._pick_e(mem,values)
            if action is not None:
                return action
        if mem['phase']=='close':
            action=self._close(mem,values)
            if action is not None:
                return action
        if mem['phase'] in PHASES:
            return self._training(mem,observations)
        require(mem['phase']=='new', 'decision_phase')
        return self._new(mem,observations,values)

    def finalize(self,observations,memory):
        require(memory['phase']=='sealed_input' and len(memory['rounds'])==20 and
                len(observations)==3600, 'incomplete_schedule')
        return []
