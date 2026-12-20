"""Development-only comparison at exact, prospectively fixed receipt costs.

The controller reuses the original sampling, fitting, observed features, score
interpreter, archive and rollover logic. Integer stage prices are achieved by a
balanced five-round schedule. Splitting a purchase never re-ranks a batch.
"""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import math

from design import decision_core as core, graded_bridge as bridge, graded_controller as base

from design.graded_sampling import D, SOURCES, _canonical, _reflect, _stream, centers

require=core.require
SIZES=(75,75,70,75,75)*4
TARGETS=(150,300,320)
TICKS=tuple(5*b for b in TARGETS)


def generate(seed, t, points, m, e, archive):
    """Versioned copy of graded_sampling.generate, changing only the M count check."""
    if (type(t) is not int or not 1 <= t <= 20 or
            set(points) != set(range(1, 21 + (t-1)*179)) or len(m) != 20+sum(SIZES[:t-1]) or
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


def next_ids(order,done,g,ticks):
    """Return a paid prefix that stops at any forthcoming measurement boundary."""
    require(g in ('M','E') and core.integer(ticks) and core.integer(done) and
            0<=done<len(order) and list(order)==sorted(set(order)),'piece_identity')
    price=5 if g=='E' else 1
    require(ticks%price==0,'partial_price')
    stop=next((b for b in TICKS if b>ticks),3000)
    size=min(64,len(order)-done,(stop-ticks)//price)
    require(size>0,'empty_purchase')
    return order[done:done+size]


def context(t,rounds,m,e):
    require(1<=t<=20 and len(rounds)==t-1 and
            len(m)==20+sum(SIZES[:t-1]) and set(e)<=set(m),'history')
    waiting={i for i in m if m[i]<=0 and i not in e}
    spent=len(e)-20
    require(0<=spent<=14*(t-1) and (not waiting or spent==14*(t-1)),'credit')
    recent=base.histories(rounds,m,e)[max(1,t-3):]
    hits=[v<=0 for _,obs in recent for v in obs.values()]
    values=[v<=0 for obs,_ in recent for v in obs.values()] or [v<=0 for v in m.values()]
    feasible=any(m[i]<=0 and e[i]<=0 for i in e)
    state=dict(feasible=int(feasible),progress=Fraction(t-1,19),
               pass_m=Fraction(1+sum(values),2+len(values)),
               hit_e=Fraction(sum(hits),len(hits)) if hits else Fraction(1,2),
               missing_e=int(not hits))
    return waiting,spent,state,sum(values),len(values)


class EqualCost(base.GradedController):
    def __init__(self,protocol,seed,frozen,pressure,*,role='development'):
        require(type(pressure) is bool and role in ('development','synthetic'),'equal_cost_only')
        super().__init__(protocol,seed,'frozen',role=role,frozen=frozen)
        self.pressure=pressure
        self.source=bridge.binding(self.rule,pressure,dict(
            original=self.source,sizes=list(SIZES),targets=list(TARGETS),
            code=sha256(Path(__file__).read_bytes()).hexdigest()),seed)

    def _new(self, mem, obs, values):
        points, f, m, e = values
        t=mem['t']
        if t%2:
            require(obs['previous']==dict(status='activated') and mem.pop('train_snapshot')==obs['snapshot'],
                    'activation_not_committed')
        require(set(mem['active'])=={'M','E'}, 'no_active_model')
        front = base.archive_ids(f,m,e)
        generated, meta = generate(self.seed,t,points,m,e,front)
        mem.update(fresh=list(generated.values()),generation=meta,phase='buy_F',
                   batch=bridge.checkpoint(self.source,'F',t,list(generated)))
        return base._batch(mem,points)

    def _send(self,mem,values):
        points,_,m,e=values
        payment=mem['payment']
        g=payment['stage']
        ticks=len(m)+5*len(e)
        ids=next_ids(payment['order'],payment['done'],g,ticks)
        require(all(i not in m if g=='M' else i in m and m[i]<=0 and i not in e
                    for i in ids),'eligible')
        payment['pending']=ids
        payment['ticks']=ticks
        return dict(type='EVALUATE',group=g,points=[points[i] for i in ids]),mem

    def step(self,spec,observations,budget,memory,tools,rng):
        if 'payment' not in memory:
            return super().step(spec,observations,budget,memory,tools,rng)
        require(memory['binding']==self.source and budget is None and 'batch' not in memory,
                'cost_binding')
        values=base.unpack(observations)
        _,_,m,e=values
        mem=dict(memory)
        pay=dict(mem['payment'])
        g=pay['stage']
        records=m if g=='M' else e
        ids=pay.pop('pending')
        ticks=pay.pop('ticks')
        prior=20+sum(len(r[g.lower()+'_ids']) for r in mem['rounds'])
        expected=mem['ec_plan']['m_ids'] if g=='M' else mem['open']['e_ids']
        require(mem['phase']=='buy_'+g and pay['order']==expected and
                next_ids(pay['order'],pay['done'],g,ticks)==ids and
                observations['previous']==dict(status='evaluated',group=g,executed_count=len(ids),
                                               terminal=False) and
                len(m)+5*len(e)==ticks+len(ids)*(5 if g=='E' else 1) and
                all(i in records for i in ids) and len(records)==prior+pay['done']+len(ids),
                'payment_receipt')
        pay['done']+=len(ids)
        if pay['done']<len(pay['order']):
            mem['payment']=pay
            return self._send(mem,values)
        del mem['payment']
        mem['phase']='pick_E' if g=='M' else 'close'
        return super().step(spec,observations,budget,mem,tools,rng)

    def _pick_m(self,mem,values,tools):
        points,f,m,e=values
        t=mem['t']
        fresh=list(range(21+179*(t-1),21+179*t))
        require(len(f)==20+179*t and not set(fresh)&set(m) and self.parent is None,'M_snapshot')
        waiting,spent,state,passed,observed=context(t,mem['rounds'],m,e)
        active=mem['active']
        masks=core.grids(f,base.archive_ids(f,m,e))
        pm=base.forecast(tools,active['M'],points,fresh)
        union=sorted(waiting)+fresh
        pe=base.forecast(tools,active['E'],points,union)
        rows=base.features('M',fresh,points,m,pm,pe,masks)
        wm=core.weights(self.rule['M'],'M',state)
        we=core.weights(self.rule['E'],'E',state)
        credit=14*t-spent
        # Pressure keeps the original nominal denominator 74 (=370/5).
        rho=core.pressure(credit,len(waiting),passed,observed) if self.pressure else Fraction(0)
        if wm[5] and len(waiting)>=credit:
            excess=core.competition(fresh,waiting,credit,pe,masks)
            rows=[replace(r,excess=excess[r.key]) for r in rows]
        bought=core.select(rows,SIZES[t-1],wm,rho)
        mem.pop('fresh')
        plan=dict(waiting=sorted(waiting),spent=spent,m_ids=bought,m_leaf=list(wm),
                  e_leaf=list(we),rho=[rho.numerator,rho.denominator],pred=[pe[i] for i in union])
        mem.update(phase='buy_M',ec_plan=plan,payment=dict(stage='M',order=bought,done=0))
        return self._send(mem,values)

    def _pick_e(self,mem,values):
        points,f,m,e=values
        t=mem['t']
        plan=mem.pop('ec_plan')
        ids=list(range(21+179*(t-1),21+179*t))
        require(set(m).intersection(ids)==set(plan['m_ids']) and len(m)==20+sum(SIZES[:t])
                and len(e)==20+plan['spent'],'committed_M')
        arrived=[i for i in plan['m_ids'] if m[i]<=0]
        pool=sorted(plan['waiting']+arrived)
        require(set(pool)=={i for i in m if m[i]<=0 and i not in e},'eligible_pool')
        b=14*t-plan['spent']
        k=min(b,len(pool))
        require(1<=b<=14*t and len(pool)==len(set(pool)),'allowance')
        if k<len(pool):
            pred=dict(zip(plan['waiting']+ids,plan['pred'],strict=True))
            masks=core.grids(f,base.archive_ids(f,m,e))
            rows=base.features('E',pool,points,e,{},pred,masks)
            chosen=core.select(rows,k,plan['e_leaf'])
        else:
            chosen=pool
        balance=dict(b=b,n=len(pool),k=k,waiting=len(pool)-k,credit=b-k,choice=len(pool)>k)
        mem['open']=dict(t=t,m_ids=plan['m_ids'],m_pass=arrived,e_ids=chosen,
                         wait_before=len(plan['waiting']),balance=balance,active=mem['active'],
                         m_leaf=plan['m_leaf'],e_leaf=plan['e_leaf'],rho=plan['rho'],
                         generation=mem.pop('generation'))
        mem['waiting_after']=sorted(set(pool)-set(chosen))
        if not chosen:
            mem['phase']='close'
            return None
        mem.update(phase='buy_E',payment=dict(stage='E',order=chosen,done=0))
        return self._send(mem,values)
