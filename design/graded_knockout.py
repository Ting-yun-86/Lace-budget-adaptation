"""One-component ablations for a separate local development experiment.

The registered controllers, proposal grammar and earlier ledger bindings stay
unchanged. There is no entry point for validation, testing or proposal search.
"""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from design import decision_core as core, graded_bridge as bridge, graded_controller as base

MODES=('P0','J0','D0')


def fixed_grid(rows,k,w,rho):
    """Keep every candidate's initial coverage, with no within-batch discount."""
    core.require(0<=k<=len(rows) and isinstance(rho,Fraction),'grid_inputs')
    peak=max([1]+[r.mask.bit_count() for r in rows])
    # Multiply every score by the same positive 8 * peak. Retain exact ties.
    scored=[]
    for r in rows:
        coords=(r.pm,r.pe,r.boundary,r.distance,Fraction(r.mask.bit_count(),peak),r.excess)
        base_part=sum(a*b for a,b in zip(w,coords,strict=True))
        total=peak*(8*rho*r.pm+(1-rho)*base_part)
        scored.append((-total,r.key))
    return sorted(i for _,i in sorted(scored)[:k])


class Ablation(base.GradedController):
    def __init__(self,protocol,seed,frozen,mode,*,role='development'):
        core.require(mode in MODES and role in ('development','synthetic'),'ablation_scope')
        super().__init__(protocol,seed,'frozen',role=role,frozen=frozen)
        self.mode=mode
        self.pressure=mode!='P0'
        self.source=bridge.binding(self.rule,self.pressure,dict(
            baseline=self.source,mode=mode,role=role,
            ablation_sha256=sha256(Path(__file__).read_bytes()).hexdigest()),seed)

    def _plan(self,rule,t,rows,history,cfg,e_pred,old_masks):
        core.require(self.mode in MODES and self.pressure==(self.mode!='P0')
                     and rule is self.rule and self.parent is None,'fixed_intervention')
        plan=super()._plan(rule,t,rows,history,cfg,e_pred,old_masks)
        if self.mode=='P0':
            core.require(plan.rho==0,'pressure_removed')
            return plan
        # _plan_m makes a private copy when attaching the M-only competition
        # terms. Its original rows still contain zero excess for every point.
        core.require(all(r.excess==0 for r in rows),'base_excess')
        if self.mode=='J0':
            ids=core.select(rows,74,plan.m_leaf,plan.rho)
        else:
            b=14*t-plan.spent
            if plan.m_leaf[5] and len(plan.waiting)>=b:
                masks=old_masks|{r.key:r.mask for r in rows}
                bonus=core.competition([r.key for r in rows],plan.waiting,b,e_pred,masks)
                rows=[replace(r,excess=bonus[r.key]) for r in rows]
            core.require(tuple(core.select(rows,74,plan.m_leaf,plan.rho))==plan.m_ids,
                         'competition_snapshot')
            ids=fixed_grid(rows,74,plan.m_leaf,plan.rho)
        return replace(plan,m_ids=tuple(ids))

    def _pick_e(self,mem,values):
        if self.mode!='D0':
            return super()._pick_e(mem,values)
        plan=base._unpack_plan(mem['plan'])
        scores=mem['e_cache']
        # Let the original controller validate the committed M fragments, queue,
        # weights and balance. No purchase has been issued on return from _pick_e.
        draft=super()._pick_e(mem,values)
        row=mem['open']
        if not row['balance']['choice']:
            return draft
        points,f,m,e=values
        pool=sorted(plan.waiting.union(row['m_pass']))
        fresh=list(range(21+179*(plan.t-1),21+179*plan.t))
        preds=dict(zip(sorted(plan.waiting)+fresh,scores,strict=True))
        masks=core.grids(f,base.archive_ids(f,m,e))
        rows=base.features('E',pool,points,e,{},preds,masks)
        k=row['balance']['k']
        core.require(core.select(rows,k,plan.e_leaf)==row['e_ids'] and
                     mem['phase']=='buy_E' and 0<k<len(pool),'E_snapshot')
        chosen=fixed_grid(rows,k,plan.e_leaf,Fraction(0))
        row['e_ids']=chosen
        mem['waiting_after']=sorted(set(pool)-set(chosen))
        mem['batch']=bridge.checkpoint(plan.binding,'E',plan.t,chosen)
        return base._batch(mem,points)
