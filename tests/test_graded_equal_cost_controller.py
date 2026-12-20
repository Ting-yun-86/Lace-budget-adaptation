from unittest import TestCase
from unittest.mock import patch

from design import graded_selector as selector
from design import proposal_space as space
from design.graded_equal_cost import EqualCost, SIZES, TICKS, context, next_ids
from test_graded_controller import Simulation, PLAN_DATA


class Capture(Simulation):
    def __init__(self,policy,mode):
        super().__init__(policy)
        self.ticks=120
        self.events=[]
        self.mode=mode

    def execute(self,cmd,t):
        result=super().execute(cmd,t)
        if cmd['type']=='EVALUATE' and cmd['group']!='F':
            group=cmd['group']
            if group=='M':
                for i,x in enumerate(cmd['points']):
                    point=self.lookup[tuple(x)]
                    if self.mode=='empty':
                        point['values']['M']=[1.]
                    elif self.mode=='full':
                        point['values']['M']=[0.]
                    elif self.mode=='thin':
                        point['values']['M']=[0. if int(point['point_id'][6:])%13==0 else 1.]
            self.ticks+=len(cmd['points'])*(1 if group=='M' else 5)
            self.events.append((self.ticks,group))
        return result


class ExactControlTests(TestCase):
    def test_fixed_cost_without_reordering(self):
        self.assertEqual(sum(SIZES),1480)
        self.assertTrue(all(sum(SIZES[:j])==74*j for j in (5,10,15,20)))
        self.assertLessEqual(max(abs(sum(SIZES[:j])-74*j) for j in range(21)),2)
        for stage,price in [('M',1),('E',5)]:
            order=list(range(1,76))
            for start in range(1450,1515,price):
                done=[]
                while len(done)<len(order):
                    ticks=start+price*len(done)
                    got=next_ids(order,len(done),stage,ticks)
                    self.assertFalse(any(ticks<x<ticks+price*len(got) for x in TICKS))
                    self.assertTrue(0<len(got)<=64)
                    done.extend(got)
                self.assertEqual(done,order)
        with self.assertRaisesRegex(ValueError,'partial_price'):
            next_ids([2],0,'E',1499)
        with self.assertRaisesRegex(ValueError,'piece_identity'):
            next_ids([1,1],0,'M',1499)

    def test_identical_generator_when_counts_coincide(self):
        from design.graded_equal_cost import generate
        from design import graded_sampling as sampler
        points=dict(enumerate(sampler.initial_points(4501),1))
        m={i:1. for i in points}
        e=m.copy()
        for t in range(1,7):
            new=generate(4501,t,points,m,e,[])
            if t in (1,6):
                self.assertEqual(new,sampler.generate(4501,t,points,m,e,[]))
            points.update(new[0])
            m.update({i:1. for i in list(new[0])[:SIZES[t-1]]})
        m.pop(max(m))
        with self.assertRaisesRegex(ValueError,'generation_snapshot'):
            generate(4501,7,points,m,e,[])

    def test_context_uses_the_same_initial_snapshot(self):
        m={i:float(i%3) for i in range(1,21)}
        e={i:float(i%2) for i in m}
        self.assertEqual(context(1,[],m,e),selector._snapshot(1,[(m,e)]))

    def test_receipts_exact_at_low_and_high_yield(self):
        rule=space.encode(space.SEEDS[0])
        ids=set()
        for mode,active in [('empty',False),('thin',True),('full',False),('mixed',True)]:
            with self.subTest(mode=mode):
                policy=EqualCost(PLAN_DATA,4501,rule,active,role='synthetic')
                ids.add(policy.source)
                sim=Capture(policy,mode)
                rounds=sim.run()['rounds']
                self.assertTrue(set(TICKS)<={t for t,_ in sim.events})
                self.assertEqual(tuple(len(r['m_ids']) for r in rounds),SIZES)
                self.assertTrue(1600<=sim.ticks<=3000)
                self.assertEqual(1500+5*(20+sum(len(r['e_ids']) for r in rounds)),sim.ticks)
                self.assertEqual(any(r['rho'][0] for r in rounds),active)
                self.assertTrue(all(len(r['m_pass'])<=SIZES[i] for i,r in enumerate(rounds)))
                if mode=='empty':
                    self.assertEqual(sim.ticks,1600)
                if mode in ('mixed','full'):
                    self.assertEqual(sim.ticks,3000)
        self.assertEqual(len(ids),2)
        with self.assertRaisesRegex(ValueError,'equal_cost_only'):
            EqualCost(PLAN_DATA,4501,rule,True,role='mock_test')

    def test_splitting_does_not_change_a_full_trajectory(self):
        rule=space.encode(space.SEEDS[1])
        p=EqualCost(PLAN_DATA,4502,rule,True,role='synthetic')
        a=Capture(p,'mixed')
        r=a.run()['rounds']
        with patch('design.graded_equal_cost.TICKS',()):
            b=Capture(p,'mixed')
            other=b.run()['rounds']
        self.assertNotEqual(a.events,b.events)
        self.assertEqual(r,other)
